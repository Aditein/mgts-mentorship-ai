#!/usr/bin/env python3
"""Быстрый сквозной тест REST API МГТС (docs/API_CONTRACT.md) на запущенном сервере.

Проверяет: health · demo5 и 12 параметров · карточку ST-02 и проверенные цитаты · вебхук (принят → дубль → конфликт) ·
импорт Excel (обычный и «грязный») · импорт Word · сброс на 100 пар · очистку ПДн · безопасность настроек
(ключ API никогда не возвращается в GET/PUT).

ВНИМАНИЕ: тест меняет данные сервера (вебхук, импорт Excel) и в конце вызывает POST /api/import/reset-seed,
то есть база возвращается к исходным 100 парам. Заметки и встречи HR, созданные вручную, при сбросе могут пропасть.

Запуск:  python tests/e2e_verify.py [--base-url http://127.0.0.1:8000] [--sample-dir sample_data]
Код выхода: 0 — все проверки PASS или SKIP, 1 — есть FAIL, 2 — сервер недоступен.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PARAM_IDS = ['P1', 'P2', 'P3', 'P4', 'P5', 'P6', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6']
RESULTS = []


class Http:
    def __init__(self, base, timeout=120):
        self.base = base.rstrip('/')
        self.timeout = timeout

    def call(self, method, path, body=None, files=None, fields=None):
        headers = {'Accept': 'application/json'}
        data = None
        if files is not None:
            boundary = '----mgts' + uuid.uuid4().hex
            parts = []
            for k, v in (fields or {}).items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode('utf-8'))
            for k, path_ in files.items():
                name = os.path.basename(path_)
                ctype = {'.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', '.csv': 'text/csv',
                         '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}.get(os.path.splitext(name)[1].lower(), 'application/octet-stream')
                with open(path_, 'rb') as fh:
                    content = fh.read()
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode('utf-8') + content + b'\r\n')
            parts.append(f'--{boundary}--\r\n'.encode('utf-8'))
            data = b''.join(parts)
            headers['Content-Type'] = f'multipart/form-data; boundary={boundary}'
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
            headers['Content-Type'] = 'application/json; charset=utf-8'
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                status = r.status
        except urllib.error.HTTPError as e:
            raw = e.read()
            status = e.code
        ms = (time.perf_counter() - t0) * 1000
        try:
            payload = json.loads(raw.decode('utf-8')) if raw else None
        except ValueError:
            payload = {'_raw': raw[:300].decode('utf-8', 'replace')}
        return status, payload, ms, raw.decode('utf-8', 'replace')


def record(name, status, detail='', ms=None):
    RESULTS.append((name, status, detail, ms))
    mark = {'PASS': 'PASS', 'FAIL': 'FAIL', 'SKIP': 'SKIP'}[status]
    print(f'[{mark}] {name}' + (f' · {ms:.0f} мс' if ms is not None else '') + (f' — {detail}' if detail else ''))


def check(name, cond, detail='', ms=None):
    record(name, 'PASS' if cond else 'FAIL', detail, ms)
    return bool(cond)


def params_ok(analysis):
    ids = [p.get('id') for p in (analysis or {}).get('parameters') or []]
    return ids == PARAM_IDS, ids


def main():
    # консоль Windows (cp1251/cp866) не должна падать на «→» и прочих символах
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description='Сквозной тест API МГТС')
    ap.add_argument('--base-url', default='http://127.0.0.1:8000')
    ap.add_argument('--sample-dir', default=os.path.join(ROOT, 'sample_data'))
    ap.add_argument('--pair', default='ST-03', help='пара для проверки вебхука')
    ap.add_argument('--no-reset', action='store_true', help='не вызывать reset-seed в конце')
    args = ap.parse_args()
    h = Http(args.base_url)
    run = uuid.uuid4().hex[:6]

    # 1. health
    try:
        st, hb, ms, _ = h.call('GET', '/api/health')
    except urllib.error.URLError as e:
        print(f'Сервер {args.base_url} недоступен: {e.reason}. Запустите run_server.ps1')
        return 2
    check('GET /api/health', st == 200 and hb and hb.get('ok') is True and hb.get('engine_mode') in ('offline_rules', 'ollama_local', 'openai_compatible', 'gigachat'),
          f"engine={hb and hb.get('engine_mode')}, pairs={hb and hb.get('pairs_count')}, source={hb and hb.get('dataset_source')}", ms)

    # 2. demo5
    st, d5, ms, _ = h.call('GET', '/api/pairs?mode=demo5')
    pairs = (d5 or {}).get('pairs') or []
    bad = [p.get('id') for p in pairs if not params_ok(p.get('analysis'))[0]]
    check('GET /api/pairs?mode=demo5: 5 пар', st == 200 and len(pairs) == 5, f'пар: {len(pairs)}', ms)
    check('demo5: у каждой пары 12 параметров P1..L6', pairs and not bad, 'без 12 параметров: ' + ', '.join(bad) if bad else 'все пары', None)
    check('demo5: engine_mode и processing_ms в ответе', d5 and d5.get('engine_mode') and d5.get('processing_ms') is not None,
          f"{d5 and d5.get('engine_mode')}, {d5 and d5.get('processing_ms')} мс")

    # 3. карточка ST-02
    st, p2, ms, _ = h.call('GET', '/api/pairs/ST-02')
    a = (p2 or {}).get('analysis') or {}
    ok12, ids = params_ok(a)
    quotes = list(a.get('quotes') or []) + [{'text': p.get('quote'), 'verified': p.get('quote_verified')} for p in a.get('parameters') or [] if p.get('quote')]
    unverified = [q for q in quotes if q.get('verified') is not True]
    check('GET /api/pairs/ST-02: 12 параметров', st == 200 and ok12, ','.join(map(str, ids)), ms)
    check('ST-02: все цитаты verified=true', st == 200 and not unverified, f'цитат: {len(quotes)}, неподтверждённых: {len(unverified)}')
    check('ST-02: причина, действие и вопросы для HR', a.get('cause') in ('overqualified_boredom', 'overload_burnout', 'no_feedback', 'skill_gap', 'none')
          and a.get('hr_action') and 2 <= len(a.get('hr_questions') or []) <= 3, f"cause={a.get('cause')}, вопросов: {len(a.get('hr_questions') or [])}")

    # 4. вебхук: принят → дубль → конфликт
    body = {'pair_id': args.pair, 'role': 'intern', 'month_index': 7, 'month_label': 'Дек', 'score': 4.5,
            'subscores': {'tasks': 4.0, 'feedback': 2.0, 'team': 5.0},
            'comment': f'Команда супер, просто третий месяц делаю одинаковые выгрузки. Проверка {run}, пишите на test.{run}@mgts.ru',
            'submitted_at': '2026-12-20T22:15:00', 'source': 'e2e_verify'}
    st, w1, ms, _ = h.call('POST', '/api/forms/webhook', body)
    pm = (w1 or {}).get('pipeline_ms') or {}
    check('webhook #1: принят', st == 200 and w1 and w1.get('accepted') is True and not w1.get('duplicate'),
          f"conflict={w1 and w1.get('conflict')}, pipeline_ms={pm.get('total')}", ms)
    check('webhook #1: pipeline_ms (ingest, pii, code_features, semantic, total)', all(k in pm for k in ('ingest', 'pii', 'code_features', 'semantic', 'total')), json.dumps(pm, ensure_ascii=False))
    em = f'test.{run}@mgts.ru'
    w1_an = json.dumps(((w1 or {}).get('pair') or {}).get('analysis') or {}, ensure_ascii=False)
    check('webhook #1: email вычищен (scrubbed_comment и анализ)', w1 and em not in (w1.get('scrubbed_comment') or '') and em not in w1_an and (w1.get('pii_redacted') or 0) >= 1,
          f"pii_redacted={w1 and w1.get('pii_redacted')}, scrubbed_comment: {(w1 or {}).get('scrubbed_comment', '')[:70]}")
    st, w2, ms, _ = h.call('POST', '/api/forms/webhook', body)
    check('webhook #2: тот же ответ → дубликат отклонён', st == 200 and w2 and w2.get('duplicate') is True and w2.get('accepted') is False, f'{w2 and {k: w2.get(k) for k in ("accepted", "duplicate", "conflict")}}', ms)
    body3 = dict(body, comment=f'Другой ответ за тот же месяц, проверка {run}', score=3.5)
    st, w3, ms, _ = h.call('POST', '/api/forms/webhook', body3)
    check('webhook #3: другой ответ за месяц → конфликт', st == 200 and w3 and w3.get('conflict') is True, f'{w3 and {k: w3.get(k) for k in ("accepted", "duplicate", "conflict")}}', ms)
    st, ev, ms, _ = h.call('GET', '/api/events')
    evs = ev if isinstance(ev, list) else (ev or {}).get('events') or []
    check('GET /api/events: журнал содержит события', st == 200 and len(evs) > 0, f'событий: {len(evs)}', ms)

    # 5–7. импорт Excel и Word
    sd = args.sample_dir

    def excel(name, fi, fm):
        pi, pmn = os.path.join(sd, fi), os.path.join(sd, fm)
        if not (os.path.isfile(pi) and os.path.isfile(pmn)):
            record(name, 'SKIP', f'нет файлов {fi} / {fm} в {sd}')
            return
        st, r, ms, _ = h.call('POST', '/api/import/excel', files={'interns_file': pi, 'mentors_file': pmn}, fields={'replace_existing': 'true'})
        check(name, st == 200 and r and r.get('ok') is True and (r.get('pairs_loaded') or 0) > 0 and isinstance(r.get('detected_columns'), dict),
              f"pairs={r and r.get('pairs_loaded')}, rows={r and r.get('rows_intern')}/{r and r.get('rows_mentor')}, warnings={len((r or {}).get('warnings') or [])}, "
              f"processing_ms={r and r.get('processing_ms')}" + ('' if st == 200 else f', HTTP {st}'), ms)

    excel('POST /api/import/excel: interns_mock + mentors_mock', 'interns_mock.xlsx', 'mentors_mock.xlsx')
    excel('POST /api/import/excel: «грязные» заголовки messy_*', 'messy_interns.xlsx', 'messy_mentors.xlsx')
    dx = os.path.join(sd, 'surveys_structure.docx')
    if os.path.isfile(dx):
        st, r, ms, _ = h.call('POST', '/api/import/docx', files={'file': dx})
        check('POST /api/import/docx: вопросы стажёра и наставника', st == 200 and r and r.get('ok') is True and r.get('intern_questions') and r.get('mentor_questions'),
              f"стажёр: {len((r or {}).get('intern_questions') or [])}, наставник: {len((r or {}).get('mentor_questions') or [])}, абзацев: {r and r.get('raw_paragraphs_count')}", ms)
    else:
        record('POST /api/import/docx', 'SKIP', f'нет файла surveys_structure.docx в {sd}')

    # 8. очистка ПДн
    text = 'Писал Ивану Петрову на fixture-01@example.invalid и +7 (000) 000-00-03, д.р. 12.05.2003, телеграм @ivan_petrov. Отлично, Аналитика данных в МГТС'
    st, pr, ms, _ = h.call('POST', '/api/pii/test', {'text': text})
    sc = (pr or {}).get('scrubbed') or ''
    leaks = [t for t in ('Ивану', 'Петрову', 'fixture-01@example.invalid', '555-44-33', '12.05.2003', '@ivan_petrov') if t in sc]
    broken = [t for t in ('Отлично', 'Аналитика', 'МГТС') if t not in sc]
    check('POST /api/pii/test: 0 утечек ПДн', st == 200 and not leaks, f"hits={pr and pr.get('hits')}, утечки: {leaks or 'нет'}", ms)
    check('POST /api/pii/test: обычные слова не испорчены', st == 200 and not broken, f'испорчено: {broken or "нет"}')

    # 9. безопасность настроек
    st, s0, ms, _ = h.call('GET', '/api/settings')
    if st != 200 or not isinstance(s0, dict):
        record('GET /api/settings', 'FAIL', f'HTTP {st}')
    else:
        check('GET /api/settings: ключа нет в ответе', 'llm_api_key' not in s0 and 'has_api_key' in s0, f"has_api_key={s0.get('has_api_key')}", ms)
        secret = f'demo-e2e-SECRET-{run}'
        body = {k: v for k, v in s0.items() if k != 'has_api_key'}
        body['llm_api_key'] = secret
        st, put, ms, raw_put = h.call('PUT', '/api/settings', body)
        check('PUT /api/settings с ключом: ключ не возвращается', st == 200 and secret not in raw_put, f'HTTP {st}', ms)
        st, s1, ms, raw_get = h.call('GET', '/api/settings')
        check('GET /api/settings после PUT: только has_api_key=true', st == 200 and secret not in raw_get and 'llm_api_key' not in (s1 or {}) and (s1 or {}).get('has_api_key') is True,
              f"has_api_key={(s1 or {}).get('has_api_key')}", ms)
        st, ev, _, raw_ev = h.call('GET', '/api/events')
        check('GET /api/events: ключ не попал в журнал', secret not in raw_ev)
        restore = {k: v for k, v in s0.items() if k != 'has_api_key'}
        if not s0.get('has_api_key'):
            restore['llm_api_key'] = ''
        st, _, _, _ = h.call('PUT', '/api/settings', restore)
        st2, s2, _, _ = h.call('GET', '/api/settings')
        same = isinstance(s2, dict) and all(s2.get(k) == s0.get(k) for k in s0 if k != 'has_api_key')
        check('Настройки восстановлены после теста', st == 200 and same,
              f"has_api_key: было {s0.get('has_api_key')}, стало {(s2 or {}).get('has_api_key')}")

    # 10. сброс на базовые 100 пар
    if args.no_reset:
        record('POST /api/import/reset-seed', 'SKIP', 'запуск с --no-reset')
    else:
        st, r, ms, _ = h.call('POST', '/api/import/reset-seed', {})
        check('POST /api/import/reset-seed: 100 пар', st == 200 and r and r.get('ok') is True and r.get('pairs_count') == 100, f"pairs_count={r and r.get('pairs_count')}", ms)
        st, hb2, _, _ = h.call('GET', '/api/health')
        check('После сброса: health pairs_count=100, источник seed', hb2 and hb2.get('pairs_count') == 100 and hb2.get('dataset_source') == 'seed',
              f"pairs={hb2 and hb2.get('pairs_count')}, source={hb2 and hb2.get('dataset_source')}")

    n = {s: sum(1 for r in RESULTS if r[1] == s) for s in ('PASS', 'FAIL', 'SKIP')}
    print(f"\nИтого: PASS {n['PASS']} · FAIL {n['FAIL']} · SKIP {n['SKIP']}")
    return 1 if n['FAIL'] else 0


if __name__ == '__main__':
    sys.exit(main())
