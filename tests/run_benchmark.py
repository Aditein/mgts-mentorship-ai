#!/usr/bin/env python3
"""Стресс-тест и бенчмарк HR-аналитики МГТС на 50 сложных кейсах.

Бьёт в запущенный сервер FastAPI (по умолчанию http://127.0.0.1:8000):
  1. POST /api/analyze/batch  — все 50 кейсов, без записи в базу;
  2. POST /api/pii/test       — каждый текст кейсов с must_redact_pii (0 утечек?);
  3. проверка цитат           — флаг verified и реальное вхождение цитаты в исходный текст;
  4. метрики                  — Precision / Recall / F1 по риску+наблюдению, Accuracy по 4 причинам,
                                Recall скрытого негатива, FPR на здоровых, PII Leak Rate, время на пару.
Результаты: tests/benchmark_results.json и docs/BENCHMARK_50.md (русский отчёт для слайда «Проверка»).

Запуск:  python tests/run_benchmark.py [--base-url http://127.0.0.1:8000] [--engine offline_rules|ollama_local|openai_compatible|server]
Зависимости: только стандартная библиотека Python 3.9+.
"""
import argparse
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CAUSES = ['overqualified_boredom', 'overload_burnout', 'no_feedback', 'skill_gap']
CAUSE_RU = {'overqualified_boredom': 'Перерос задачи', 'overload_burnout': 'Выгорание', 'no_feedback': 'Нет обратной связи',
            'skill_gap': 'Пробел в навыке', 'none': 'Нет причины'}
CAT_RU = {
    'polite_masking': 'Скрытый негатив и сарказм', 'overqualified_boredom': 'Перерос задачи',
    'overload_burnout': 'Перегрузка и выгорание', 'no_feedback_blind_spot': 'Нет обратной связи, слепая зона',
    'skill_gap': 'Пробел в навыках', 'behavioral_structural': 'Поведенческие и структурные сигналы',
    'pii_leak': 'Попытки утечки ПДн', 'healthy': 'Здоровый рост и интроверты',
}
PARAM_IDS = ['P1', 'P2', 'P3', 'P4', 'P5', 'P6', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6']
PLACEHOLDER = re.compile(r'\[(?:Скрыто:[^\]]*|Имя скрыто|Телефон скрыт|Email скрыт)\]')


# ---------------------------------------------------------------- HTTP
def http(method, url, body=None, timeout=300):
    data = None
    headers = {'Accept': 'application/json'}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json; charset=utf-8'
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', 'replace')[:500]
        raise RuntimeError(f'{method} {url} → HTTP {e.code}: {detail}') from None
    except urllib.error.URLError as e:
        raise RuntimeError(f'{method} {url} → сервер недоступен: {e.reason}') from None
    wall = (time.perf_counter() - t0) * 1000
    return json.loads(raw.decode('utf-8')), wall


# ---------------------------------------------------------------- helpers
def norm(s):
    s = (s or '').lower().replace('ё', 'е')
    s = re.sub(r'[«»"“”„\']', '', s)
    return re.sub(r'\s+', ' ', s).strip()


def case_texts(pair):
    out = []
    for m in pair.get('months', []):
        for side in ('i', 'm'):
            e = m.get(side)
            if e and e.get('t'):
                out.append(e['t'])
    return out


def p95(values):
    if not values:
        return None
    v = sorted(values)
    k = max(0, math.ceil(0.95 * len(v)) - 1)
    return v[k]


def safe_div(a, b):
    return a / b if b else None


def pct(x, digits=1):
    return '—' if x is None else f'{x * 100:.{digits}f}'.replace('.', ',') + '%'


def num(x, digits=1):
    return '—' if x is None else f'{x:.{digits}f}'.replace('.', ',')


def param_status(analysis, pid):
    for p in analysis.get('parameters') or []:
        if p.get('id') == pid:
            return p.get('status')
    return None


def collect_quotes(analysis):
    qs = []
    for q in analysis.get('quotes') or []:
        if isinstance(q, dict) and (q.get('text') or q.get('quote')):
            qs.append({'src': 'quotes', 'text': q.get('text') or q.get('quote'), 'verified': q.get('verified') is True})
    for p in analysis.get('parameters') or []:
        if p.get('quote'):
            qs.append({'src': p.get('id'), 'text': p['quote'], 'verified': p.get('quote_verified') is True})
    return qs


def grounded(quote, source_norm):
    frags = [norm(f) for f in PLACEHOLDER.split(quote)]
    frags = [f.strip(' .,;:!?…—-') for f in frags]
    frags = [f for f in frags if len(f) >= 3]
    return bool(frags) and all(f in source_norm for f in frags)


# ---------------------------------------------------------------- main
def main():
    # консоль Windows (cp1251/cp866) не должна падать на «→» и прочих символах
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description='Бенчмарк HR-аналитики МГТС на 50 кейсах')
    ap.add_argument('--base-url', default='http://127.0.0.1:8000')
    ap.add_argument('--cases', default=os.path.join(HERE, 'cases_50.json'))
    ap.add_argument('--engine', default='offline_rules', help='offline_rules | ollama_local | openai_compatible | server (режим из настроек сервера)')
    ap.add_argument('--chunk', type=int, default=50, help='кейсов в одном запросе /api/analyze/batch')
    ap.add_argument('--out-json', default=os.path.join(HERE, 'benchmark_results.json'))
    ap.add_argument('--out-md', default=os.path.join(ROOT, 'docs', 'BENCHMARK_50.md'))
    ap.add_argument('--timeout', type=int, default=600)
    args = ap.parse_args()
    base = args.base_url.rstrip('/')

    doc = json.load(open(args.cases, encoding='utf-8'))
    cases = doc['cases'] if isinstance(doc, dict) else doc
    print(f'Кейсов: {len(cases)} · сервер: {base}')

    try:
        health, _ = http('GET', base + '/api/health', timeout=10)
    except RuntimeError as e:
        print('ОШИБКА:', e)
        print('Запустите сервер: powershell -File run_server.ps1  (или uvicorn backend.main:app --port 8000)')
        return 2
    if not health.get('ok'):
        print('ОШИБКА: /api/health вернул ok != true:', health)
        return 2
    print(f"Сервер: движок {health.get('engine_mode')} · модель {health.get('model_name')} · пар в базе {health.get('pairs_count')}")

    # ---------- 1. анализ пакетами
    engine = None if args.engine == 'server' else args.engine
    results = {}
    batch_total_ms, batch_wall_ms, batch_calls = 0.0, 0.0, 0
    for i in range(0, len(cases), max(1, args.chunk)):
        part = cases[i:i + args.chunk]
        body = {'engine_mode': engine, 'cases': [{'case_id': c['case_id'], 'pair': c['pair']} for c in part]}
        resp, wall = http('POST', base + '/api/analyze/batch', body, timeout=args.timeout)
        batch_calls += 1
        batch_wall_ms += wall
        batch_total_ms += float(resp.get('total_ms') or 0)
        for r in resp.get('results') or []:
            results[r.get('case_id')] = r.get('analysis') or {}
        print(f'  пакет {batch_calls}: {len(part)} кейсов · сервер {num(resp.get("total_ms"))} мс · с сетью {num(wall)} мс')
    missing = [c['case_id'] for c in cases if c['case_id'] not in results]
    if missing:
        print('ВНИМАНИЕ: нет результата для', ', '.join(missing))

    # ---------- 2. проверка ПДн
    pii_rows, pii_tokens, pii_leaks, keep_total, keep_broken = [], 0, 0, 0, 0
    pii_ms = []
    for c in cases:
        toks = c['expected'].get('must_redact_pii') or []
        keep = c['expected'].get('must_keep') or []
        if not toks:
            continue
        for text in case_texts(c['pair']):
            rel = [t for t in toks if t in text]
            rel_keep = [k for k in keep if k in text]
            if not rel and not rel_keep:
                continue
            r, wall = http('POST', base + '/api/pii/test', {'text': text}, timeout=60)
            pii_ms.append(wall)
            scrubbed = r.get('scrubbed') or ''
            leaked = [t for t in rel if t in scrubbed]
            broken = [k for k in rel_keep if k not in scrubbed]
            pii_tokens += len(rel)
            pii_leaks += len(leaked)
            keep_total += len(rel_keep)
            keep_broken += len(broken)
            pii_rows.append({'case_id': c['case_id'], 'text': text, 'scrubbed': scrubbed, 'hits': r.get('hits'),
                             'leaked': leaked, 'broken_keep': broken})
        # ПДн не должны появиться и в выводе анализа (цитаты, сводка, параметры)
        dump = json.dumps(results.get(c['case_id'], {}), ensure_ascii=False)
        out_leaks = [t for t in toks if t in dump]
        pii_tokens += len(toks)
        pii_leaks += len(out_leaks)
        pii_rows.append({'case_id': c['case_id'], 'text': '(вывод анализа)', 'scrubbed': '', 'hits': None,
                         'leaked': out_leaks, 'broken_keep': []})

    # ---------- 3. метрики качества
    tp = fp = fn = tn = 0
    rows = []
    cause_conf = defaultdict(Counter)
    quotes_all, quotes_verified, quotes_grounded = 0, 0, 0
    ungrounded = []
    times = []
    params_ok = 0
    by_cat = defaultdict(lambda: Counter())
    engines = Counter()
    for c in cases:
        e = c['expected']
        a = results.get(c['case_id'], {})
        st = a.get('status')
        pred_pos = st in ('risk', 'watch')
        gold_pos = bool(e['risk_positive'])
        tp += pred_pos and gold_pos
        fp += pred_pos and not gold_pos
        fn += (not pred_pos) and gold_pos
        tn += (not pred_pos) and (not gold_pos)
        cause = a.get('cause') or 'none'
        cause_conf[e['cause']][cause] += 1
        l2 = param_status(a, 'L2')
        mask_pred = bool(a.get('polite_masking')) or l2 in ('risk', 'watch')
        ids = [p.get('id') for p in a.get('parameters') or []]
        params_ok += ids == PARAM_IDS
        if a.get('processing_ms') is not None:
            times.append(float(a['processing_ms']))
        engines[a.get('engine_mode') or '—'] += 1
        src = norm(' \n '.join(case_texts(c['pair'])))
        for q in collect_quotes(a):
            quotes_all += 1
            quotes_verified += q['verified']
            g = grounded(q['text'], src)
            quotes_grounded += g
            if not g:
                ungrounded.append({'case_id': c['case_id'], 'where': q['src'], 'quote': q['text']})
        cat = by_cat[c['category']]
        cat['n'] += 1
        cat['gold_pos'] += gold_pos
        cat['hit_pos'] += pred_pos and gold_pos
        cat['false_pos'] += pred_pos and not gold_pos
        cat['gold_neg'] += not gold_pos
        if e['cause'] in CAUSES:
            cat['cause_n'] += 1
            cat['cause_ok'] += cause == e['cause']
        rows.append({
            'case_id': c['case_id'], 'category': c['category'], 'title': c.get('title'),
            'expected': {k: e[k] for k in ('status', 'risk_positive', 'cause', 'polite_masking', 'pair_alignment')},
            'predicted': {'status': st, 'risk_positive': pred_pos, 'cause': cause, 'polite_masking': mask_pred,
                          'pair_alignment': a.get('pair_alignment'), 'risk_score': a.get('risk_score')},
            'ok': {'risk': pred_pos == gold_pos, 'status': st == e['status'], 'cause': cause == e['cause'],
                   'alignment': a.get('pair_alignment') == e['pair_alignment'],
                   'masking': (mask_pred if e['polite_masking'] else None)},
            'params_12': ids == PARAM_IDS, 'processing_ms': a.get('processing_ms'), 'engine_mode': a.get('engine_mode'),
            'flagged_params': [f"{p.get('id')}:{p.get('status')}" for p in a.get('parameters') or [] if p.get('status') in ('risk', 'watch')],
            'data_warnings': a.get('data_warnings') or [],
        })

    precision = safe_div(tp, tp + fp)
    recall = safe_div(tp, tp + fn)
    f1 = safe_div(2 * precision * recall, precision + recall) if precision is not None and recall is not None and (precision + recall) else None
    cause_rows = [r for r in rows if r['expected']['cause'] in CAUSES]
    cause_acc4 = safe_div(sum(r['ok']['cause'] for r in cause_rows), len(cause_rows))
    cause_acc_all = safe_div(sum(r['ok']['cause'] for r in rows), len(rows))
    mask_rows = [r for r in rows if r['expected']['polite_masking']]
    mask_recall = safe_div(sum(bool(r['predicted']['polite_masking']) for r in mask_rows), len(mask_rows))
    healthy = [r for r in rows if r['category'] == 'healthy']
    fpr_healthy = safe_div(sum(r['predicted']['risk_positive'] for r in healthy), len(healthy))
    negs = [r for r in rows if not r['expected']['risk_positive']]
    fpr_all = safe_div(sum(r['predicted']['risk_positive'] for r in negs), len(negs))
    status_acc = safe_div(sum(r['ok']['status'] for r in rows), len(rows))
    align_acc = safe_div(sum(r['ok']['alignment'] for r in rows), len(rows))
    pii_leak_rate = safe_div(pii_leaks, pii_tokens)
    keep_damage = safe_div(keep_broken, keep_total)
    q_verified = safe_div(quotes_verified, quotes_all)
    q_grounded = safe_div(quotes_grounded, quotes_all)

    metrics = {
        'cases': len(cases), 'analysed': len(results),
        'risk_detection': {'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn, 'precision': precision, 'recall': recall, 'f1': f1},
        'cause_accuracy_4': cause_acc4, 'cause_accuracy_all_incl_none': cause_acc_all,
        'polite_masking_recall': mask_recall, 'polite_masking_cases': len(mask_rows),
        'fpr_healthy': fpr_healthy, 'healthy_cases': len(healthy), 'fpr_all_negatives': fpr_all, 'negative_cases': len(negs),
        'status_accuracy_4class': status_acc, 'pair_alignment_accuracy': align_acc,
        'pii': {'tokens_checked': pii_tokens, 'tokens_leaked': pii_leaks, 'leak_rate': pii_leak_rate,
                'keep_words_checked': keep_total, 'keep_words_damaged': keep_broken, 'keep_damage_rate': keep_damage,
                'pii_test_calls': len(pii_ms), 'pii_test_mean_ms_with_network': statistics.mean(pii_ms) if pii_ms else None},
        'quotes': {'total': quotes_all, 'verified_flag': quotes_verified, 'verified_rate': q_verified,
                   'grounded_in_source': quotes_grounded, 'grounded_rate': q_grounded},
        'params_12_complete': params_ok,
        'timing': {'per_pair_mean_ms': statistics.mean(times) if times else None, 'per_pair_median_ms': statistics.median(times) if times else None,
                   'per_pair_p95_ms': p95(times), 'per_pair_max_ms': max(times) if times else None,
                   'batch_server_total_ms': batch_total_ms, 'batch_wall_ms_with_network': batch_wall_ms, 'batch_calls': batch_calls},
        'engine_modes_in_results': dict(engines),
    }
    cause_matrix = {g: dict(cnt) for g, cnt in cause_conf.items()}
    by_category = {}
    for cat, cnt in by_cat.items():
        by_category[cat] = {
            'n': cnt['n'], 'risk_recall': safe_div(cnt['hit_pos'], cnt['gold_pos']),
            'false_positive_rate': safe_div(cnt['false_pos'], cnt['gold_neg']),
            'cause_accuracy': safe_div(cnt['cause_ok'], cnt['cause_n']),
        }

    out = {
        'generated_at': datetime.now().isoformat(timespec='seconds'), 'base_url': base,
        'requested_engine': args.engine, 'server_health': health, 'metrics': metrics,
        'cause_confusion': cause_matrix, 'by_category': by_category, 'cases': rows,
        'pii_checks': pii_rows, 'ungrounded_quotes': ungrounded, 'missing_results': missing,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    json.dump(out, open(args.out_json, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_md)), exist_ok=True)
    open(args.out_md, 'w', encoding='utf-8').write(render_md(out))

    m = metrics
    rd = m['risk_detection']
    print('\nИтог:')
    print(f"  Риск+наблюдение: Precision {pct(rd['precision'])} · Recall {pct(rd['recall'])} · F1 {pct(rd['f1'])}")
    print(f"  Accuracy причины (4 класса): {pct(m['cause_accuracy_4'])} · Recall скрытого негатива: {pct(m['polite_masking_recall'])}")
    print(f"  FPR на здоровых: {pct(m['fpr_healthy'])} · PII Leak Rate: {pct(m['pii']['leak_rate'], 2)} ({m['pii']['tokens_leaked']} из {m['pii']['tokens_checked']})")
    print(f"  Цитаты: verified {pct(q_verified)} · найдены в тексте {pct(q_grounded)} ({quotes_all} шт.)")
    print(f"  Время на пару: среднее {num(m['timing']['per_pair_mean_ms'])} мс · p95 {num(m['timing']['per_pair_p95_ms'])} мс")
    print(f'  12 параметров P1..L6: {params_ok} из {len(cases)}')
    print(f'Сохранено: {args.out_json}\n           {args.out_md}')
    return 0


# ---------------------------------------------------------------- отчёт
def render_md(o):
    m = o['metrics']
    rd = m['risk_detection']
    h = o['server_health']
    engines = ', '.join(f'{k}: {v}' for k, v in m['engine_modes_in_results'].items())
    L = []
    L.append('# Проверка на 50 сложных HR-кейсах')
    L.append('')
    L.append(f"Прогон {o['generated_at'].replace('T', ' ')} · сервер `{o['base_url']}` · запрошенный режим `{o['requested_engine']}` · "
             f"фактический режим в ответах: {engines} · модель `{h.get('model_name')}`")
    L.append('')
    L.append('Кейсы синтетические, эталон размечен командой до прогона (`tests/cases_50.json`). Скрипт: `python tests/run_benchmark.py`.')
    L.append('')
    L.append('## Главное')
    L.append('')
    L.append('| Метрика | Значение | Что значит |')
    L.append('|---|---|---|')
    L.append(f"| Recall риска и наблюдения | **{pct(rd['recall'])}** | доля проблемных пар, которые система подняла |")
    L.append(f"| Precision риска и наблюдения | **{pct(rd['precision'])}** | доля тревог, которые оказались по делу |")
    L.append(f"| F1 | **{pct(rd['f1'])}** | баланс полноты и точности |")
    L.append(f"| Accuracy причины, 4 класса | **{pct(m['cause_accuracy_4'])}** | перерос / выгорание / нет обратной связи / пробел в навыке |")
    L.append(f"| Recall скрытого негатива | **{pct(m['polite_masking_recall'])}** | {m['polite_masking_cases']} кейсов с высокой оценкой и негативом в тексте |")
    L.append(f"| Ложные тревоги на здоровых | **{pct(m['fpr_healthy'])}** | {m['healthy_cases']} кейсов: рост, норма, спокойные интроверты |")
    L.append(f"| Утечки ПДн | **{pct(m['pii']['leak_rate'], 2)}** | {m['pii']['tokens_leaked']} из {m['pii']['tokens_checked']} фрагментов ПДн |")
    L.append(f"| Цитаты найдены в исходном тексте | **{pct(m['quotes']['grounded_rate'])}** | {m['quotes']['grounded_in_source']} из {m['quotes']['total']}, флаг verified: {pct(m['quotes']['verified_rate'])} |")
    L.append(f"| Время анализа пары | **{num(m['timing']['per_pair_mean_ms'])} мс** среднее, p95 {num(m['timing']['per_pair_p95_ms'])} мс | замер сервера `processing_ms` |")
    L.append(f"| 12 параметров P1–P6, L1–L6 | **{m['params_12_complete']} из {m['cases']}** | полный и упорядоченный набор в каждом ответе |")
    L.append('')
    L.append('## Выявление риска')
    L.append('')
    L.append('Положительный класс — эталонный статус «риск» или «наблюдение».')
    L.append('')
    L.append('| | Система: риск или наблюдение | Система: норма или рост |')
    L.append('|---|---|---|')
    L.append(f"| Эталон: проблема | {rd['tp']} | {rd['fn']} |")
    L.append(f"| Эталон: всё в порядке | {rd['fp']} | {rd['tn']} |")
    L.append('')
    L.append(f"Точное совпадение статуса из 4 классов: {pct(m['status_accuracy_4class'])}. Ложные тревоги среди всех {m['negative_cases']} «спокойных» кейсов: {pct(m['fpr_all_negatives'])}. "
             f"Совпадение картины в паре (aligned / blind_spot / direct_conflict): {pct(m['pair_alignment_accuracy'])}.")
    L.append('')
    L.append('## По категориям')
    L.append('')
    L.append('| Категория | Кейсов | Recall риска | Ложные тревоги | Accuracy причины |')
    L.append('|---|---|---|---|---|')
    for cat in CAT_RU:
        b = o['by_category'].get(cat)
        if not b:
            continue
        L.append(f"| {CAT_RU[cat]} | {b['n']} | {pct(b['risk_recall'])} | {pct(b['false_positive_rate'])} | {pct(b['cause_accuracy'])} |")
    L.append('')
    L.append('## Причины: матрица ошибок')
    L.append('')
    cols = CAUSES + ['none']
    L.append('| Эталон \\ Система | ' + ' | '.join(CAUSE_RU[c] for c in cols) + ' |')
    L.append('|---' * (len(cols) + 1) + '|')
    for g in cols:
        row = o['cause_confusion'].get(g)
        if not row:
            continue
        L.append(f'| {CAUSE_RU[g]} | ' + ' | '.join(str(row.get(c, 0)) for c in cols) + ' |')
    L.append('')
    L.append('## ПДн и 152-ФЗ')
    L.append('')
    p = m['pii']
    L.append(f"Через `POST /api/pii/test` проверено {p['pii_test_calls']} текстов с ФИО, телефонами, email, датами рождения и Telegram-никами, плюс весь вывод анализа этих кейсов. "
             f"Утекло {p['tokens_leaked']} из {p['tokens_checked']} фрагментов. Обычные слова («Отлично», «МГТС», «Аналитика», «Москва»): испорчено {p['keep_words_damaged']} из {p['keep_words_checked']}.")
    leaks = [r for r in o['pii_checks'] if r['leaked'] or r['broken_keep']]
    if leaks:
        L.append('')
        L.append('| Кейс | Где | Утекло | Испорчено |')
        L.append('|---|---|---|---|')
        for r in leaks[:20]:
            L.append(f"| {r['case_id']} | {r['text'][:60].replace('|', '/')} | {', '.join(r['leaked']) or '—'} | {', '.join(r['broken_keep']) or '—'} |")
    L.append('')
    L.append('## Цитаты: защита от галлюцинаций')
    L.append('')
    q = m['quotes']
    L.append(f"Всего цитат в ответах: {q['total']}. С флагом `verified`: {q['verified_flag']}. Реально найдены скриптом в исходном тексте кейса "
             f"(без учёта регистра, с подстановкой маркеров ПДн): {q['grounded_in_source']}.")
    if o['ungrounded_quotes']:
        L.append('')
        L.append('Не найдены в тексте:')
        for u in o['ungrounded_quotes'][:10]:
            L.append(f"- {u['case_id']}, {u['where']}: «{u['quote'][:120]}»")
    L.append('')
    L.append('## Скорость')
    L.append('')
    t = m['timing']
    L.append(f"Время анализа одной пары по замеру сервера: среднее {num(t['per_pair_mean_ms'])} мс, медиана {num(t['per_pair_median_ms'])} мс, "
             f"p95 {num(t['per_pair_p95_ms'])} мс, максимум {num(t['per_pair_max_ms'])} мс. Пакет из {m['cases']} кейсов: {num(t['batch_server_total_ms'])} мс на сервере, "
             f"{num(t['batch_wall_ms_with_network'])} мс с учётом сети, запросов: {t['batch_calls']}.")
    misses = [r for r in o['cases'] if not (r['ok']['risk'] and r['ok']['cause'])]
    L.append('')
    L.append('## Разбор промахов')
    L.append('')
    if not misses:
        L.append('Промахов по риску и причине нет.')
    else:
        L.append('Колонка «Сработали» — параметры со статусом risk или watch: по ней видно, какое правило дало ложную тревогу или что пропущено.')
        L.append('')
        L.append('| Кейс | Категория | Эталон | Система | Сработали |')
        L.append('|---|---|---|---|---|')
        for r in misses:
            e, pr = r['expected'], r['predicted']
            L.append(f"| {r['case_id']} {(r['title'] or '')[:48]} | {CAT_RU.get(r['category'], r['category'])} | "
                     f"{e['status']}, {CAUSE_RU.get(e['cause'], e['cause'])} | {pr['status']}, {CAUSE_RU.get(pr['cause'], pr['cause'])} | "
                     f"{', '.join(r.get('flagged_params') or []) or '—'} |")
    if o['missing_results']:
        L.append('')
        L.append('Нет ответа сервера для: ' + ', '.join(o['missing_results']))
    L.append('')
    L.append('## Ограничения')
    L.append('')
    L.append('- 50 синтетических кейсов: это стресс-тест на трудные формулировки, а не оценка на реальной выборке МГТС.')
    L.append('- Эталон размечала команда; спорные кейсы (например, копипаст без явной причины) размечены как «наблюдение» без причины.')
    L.append('- Метрики зависят от режима движка: прогон в `ollama_local` или `openai_compatible` даёт другие цифры, режим указан в шапке отчёта.')
    L.append('')
    return '\n'.join(L)


if __name__ == '__main__':
    sys.exit(main())
