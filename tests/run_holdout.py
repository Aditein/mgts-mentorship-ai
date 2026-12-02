#!/usr/bin/env python3
"""Независимый слепой holdout-прогон: tests/holdout_30.json -> POST /api/analyze/batch.

Только stdlib + httpx. Метрики считаются отдельно для каждого режима движка.
Результаты: tests/holdout_results.json и docs/HOLDOUT_COMPARISON.md.

Запуск:
    python tests/run_holdout.py --base-url http://127.0.0.1:8000 --modes offline_rules,gigachat
"""
import argparse
import json
import math
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
HOLDOUT_PATH = ROOT / "tests" / "holdout_30.json"
RESULTS_PATH = ROOT / "tests" / "holdout_results.json"
REPORT_PATH = ROOT / "docs" / "HOLDOUT_COMPARISON.md"

STATUSES = ("risk", "watch", "ok", "growth")
CAUSES = ("overqualified_boredom", "overload_burnout", "no_feedback", "skill_gap", "none")
EXPECTED_KEYS = ("status", "risk_positive", "cause", "polite_masking", "pair_alignment", "category")
RISK_STATUSES = {"risk", "watch"}


def load_cases():
    data = json.loads(HOLDOUT_PATH.read_text(encoding="utf-8"))
    cases = data["cases"]
    assert len(cases) == 30, f"Ожидалось 30 кейсов, получено {len(cases)}"
    ids = [c["case_id"] for c in cases]
    assert ids == [f"H{i:02d}" for i in range(1, 31)], f"Нарушена нумерация H01..H30: {ids}"
    for c in cases:
        exp = c["expected"]
        for k in EXPECTED_KEYS:
            assert k in exp, f"{c['case_id']}: нет поля expected.{k}"
        assert exp["status"] in STATUSES
        assert exp["cause"] in CAUSES
        assert exp["risk_positive"] == (exp["status"] in RISK_STATUSES)
        months = c["pair"]["months"]
        assert 3 <= len(months) <= 6, f"{c['case_id']}: месяцев {len(months)}, нужно 3..6"
        for mo in months:
            assert "month_index" in mo and "month_label" in mo
            assert "i" in mo and "m" in mo
    return cases


def norm_text(s):
    s = (s or "").lower().replace("ё", "е")
    return re.sub(r"\s+", " ", s).strip()


def pair_haystack(pair):
    parts = []
    for mo in pair.get("months", []):
        for side in ("i", "m"):
            entry = mo.get(side) or {}
            parts.append(entry.get("t") or "")
            parts.append(entry.get("t_scrubbed") or "")
    return norm_text(" ".join(parts))


def run_mode(client, base_url, mode, cases):
    batch_size = 2 if mode == "gigachat" else 30
    results = {}
    errors = []
    total_batches = math.ceil(len(cases) / batch_size)
    for b in range(total_batches):
        chunk = cases[b * batch_size:(b + 1) * batch_size]
        payload = {"engine_mode": mode,
                   "cases": [{"case_id": c["case_id"], "pair": c["pair"]} for c in chunk]}
        ids = ",".join(c["case_id"] for c in chunk)
        print(f"  [{mode}] батч {b + 1}/{total_batches} ({ids}) ...", flush=True)
        t0 = time.perf_counter()
        try:
            resp = client.post(f"{base_url}/api/analyze/batch", json=payload)
            resp.raise_for_status()
            body = resp.json()
        except Exception as e:
            wall_ms = (time.perf_counter() - t0) * 1000
            msg = f"{type(e).__name__}: {e}"
            print(f"    ОШИБКА батча: {msg}", flush=True)
            for c in chunk:
                errors.append({"case_id": c["case_id"], "error": msg})
                results[c["case_id"]] = {"error": msg, "wall_ms": wall_ms / len(chunk)}
        else:
            wall_ms = (time.perf_counter() - t0) * 1000
            got = {r["case_id"]: r for r in body.get("results", [])}
            for c in chunk:
                r = got.get(c["case_id"])
                if r is None or "analysis" not in r:
                    msg = "кейс отсутствует в ответе сервера"
                    errors.append({"case_id": c["case_id"], "error": msg})
                    results[c["case_id"]] = {"error": msg, "wall_ms": wall_ms / len(chunk)}
                else:
                    r["wall_ms"] = wall_ms / len(chunk)
                    results[c["case_id"]] = r
        if mode == "gigachat" and b < total_batches - 1:
            time.sleep(0.3)
    return results, errors


def predict_masking(analysis):
    for p in analysis.get("parameters", []) or []:
        if p.get("id") == "L2":
            return p.get("status") in RISK_STATUSES
    return False


def quote_stats(analysis, haystack):
    quotes = analysis.get("quotes", []) or []
    total = len(quotes)
    flagged = sum(1 for q in quotes if q.get("verified") is True)
    found = sum(1 for q in quotes if norm_text(q.get("text", "")) and norm_text(q.get("text", "")) in haystack)
    both = sum(1 for q in quotes if q.get("verified") is True
               and norm_text(q.get("text", "")) and norm_text(q.get("text", "")) in haystack)
    return {"total": total, "verified_flag": flagged, "actually_found": found, "flag_and_found": both}


def p95(values):
    if not values:
        return None
    s = sorted(values)
    idx = max(0, math.ceil(0.95 * len(s)) - 1)
    return round(s[idx], 2)


def safe_div(a, b):
    return round(a / b, 4) if b else None


def compute_metrics(cases, results, requested_mode):
    per_case = []
    tp = fp = fn = tn = 0
    status_exact = 0
    cause_all = 0
    cause_problem = 0
    n_problem = 0
    cause_confusion = {c: {"expected": 0, "correct": 0} for c in CAUSES}
    mask_expected = mask_detected = 0
    healthy_n = healthy_fp = 0
    trap_n = trap_fp = 0
    q_total = q_flag = q_found = q_both = 0
    times = []
    fallbacks = 0
    n_errors = 0

    for c in cases:
        cid = c["case_id"]
        exp = c["expected"]
        r = results.get(cid, {})
        analysis = r.get("analysis")
        is_trap = exp["category"].startswith("Ловушка")
        if analysis is None:
            n_errors += 1
            pred_status = "error"
            pred_cause = "error"
            pred_positive = False
            pred_mask = False
            engine = None
            ms = r.get("wall_ms")
            qs = {"total": 0, "verified_flag": 0, "actually_found": 0, "flag_and_found": 0}
        else:
            pred_status = analysis.get("status")
            pred_cause = analysis.get("cause")
            pred_positive = pred_status in RISK_STATUSES
            pred_mask = predict_masking(analysis)
            engine = analysis.get("engine_mode")
            ms = analysis.get("processing_ms")
            if ms is None:
                ms = r.get("wall_ms")
            qs = quote_stats(analysis, pair_haystack(c["pair"]))
            if requested_mode == "gigachat" and engine == "offline_rules":
                fallbacks += 1
        if ms is not None:
            times.append(ms)

        exp_positive = exp["risk_positive"]
        if exp_positive and pred_positive:
            tp += 1
        elif exp_positive and not pred_positive:
            fn += 1
        elif not exp_positive and pred_positive:
            fp += 1
        else:
            tn += 1

        ok_status = pred_status == exp["status"]
        ok_cause = pred_cause == exp["cause"]
        status_exact += int(ok_status)
        cause_all += int(ok_cause)
        cause_confusion[exp["cause"]]["expected"] += 1
        cause_confusion[exp["cause"]]["correct"] += int(ok_cause)
        if exp["cause"] != "none":
            n_problem += 1
            cause_problem += int(ok_cause)
        if exp["polite_masking"]:
            mask_expected += 1
            mask_detected += int(pred_mask)
        if not exp_positive:
            healthy_n += 1
            healthy_fp += int(pred_positive)
            if is_trap:
                trap_n += 1
                trap_fp += int(pred_positive)
        q_total += qs["total"]
        q_flag += qs["verified_flag"]
        q_found += qs["actually_found"]
        q_both += qs["flag_and_found"]

        last_text = ""
        for mo in reversed(c["pair"]["months"]):
            t = (mo.get("i") or {}).get("t") or (mo.get("m") or {}).get("t")
            if t:
                last_text = t
                break

        per_case.append({
            "case_id": cid, "category": exp["category"],
            "expected_status": exp["status"], "predicted_status": pred_status,
            "status_match": ok_status,
            "expected_cause": exp["cause"], "predicted_cause": pred_cause,
            "cause_match": ok_cause,
            "expected_risk_positive": exp_positive, "predicted_risk_positive": pred_positive,
            "expected_masking": exp["polite_masking"], "predicted_masking": pred_mask,
            "expected_alignment": exp["pair_alignment"],
            "predicted_alignment": (analysis or {}).get("pair_alignment"),
            "engine_mode": engine, "processing_ms": ms,
            "quotes": qs, "error": r.get("error"),
            "last_text_excerpt": last_text[:140],
        })

    precision = safe_div(tp, tp + fp)
    recall = safe_div(tp, tp + fn)
    if precision is not None and recall is not None and (precision + recall) > 0:
        f1 = round(2 * precision * recall / (precision + recall), 4)
    elif (tp + fp) > 0 or (tp + fn) > 0:
        f1 = 0.0
    else:
        f1 = None
    metrics = {
        "n_cases": len(cases), "n_errors": n_errors,
        "binary": {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
                   "precision": precision, "recall": recall, "f1": f1},
        "status_exact_accuracy": safe_div(status_exact, len(cases)),
        "status_exact_hits": status_exact,
        "cause_accuracy_all": safe_div(cause_all, len(cases)),
        "cause_accuracy_problem_cases": safe_div(cause_problem, n_problem),
        "cause_per_class_recall": {k: safe_div(v["correct"], v["expected"])
                                   for k, v in cause_confusion.items() if v["expected"]},
        "masking_recall": safe_div(mask_detected, mask_expected),
        "masking_expected": mask_expected, "masking_detected": mask_detected,
        "fpr_healthy": safe_div(healthy_fp, healthy_n),
        "fpr_negation_traps": safe_div(trap_fp, trap_n),
        "healthy_n": healthy_n, "trap_n": trap_n,
        "quotes": {"total": q_total,
                   "verified_flag_pct": safe_div(q_flag, q_total),
                   "actually_found_pct": safe_div(q_found, q_total),
                   "flag_and_found_pct": safe_div(q_both, q_total)},
        "timing_ms": {"mean": round(sum(times) / len(times), 2) if times else None,
                      "p95": p95(times)},
        "fallbacks_to_offline_rules": fallbacks,
    }
    return metrics, per_case


def fmt_pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def fmt_num(x):
    return "—" if x is None else str(x)


def pick_misses(cases, per_mode):
    """До 5 самых показательных промахов: ложные тревоги на ловушках, пропущенные риски,
    пропущенная маскировка, ошибки причины. Честно, по фактическим ответам."""
    by_id = {c["case_id"]: c for c in cases}
    candidates = []
    seen = set()

    def add(cid, kind, priority):
        if cid in seen:
            return
        seen.add(cid)
        candidates.append((priority, kind, cid))

    ordered_modes = [m for m in ("gigachat", "offline_rules") if m in per_mode]
    for mode in ordered_modes:
        for pc in per_mode[mode]["per_case"]:
            cid = pc["case_id"]
            exp = by_id[cid]["expected"]
            if exp["category"].startswith("Ловушка") and pc["predicted_risk_positive"]:
                add(cid, "Ложная тревога на ловушке отрицания", 0)
    for mode in ordered_modes:
        for pc in per_mode[mode]["per_case"]:
            cid = pc["case_id"]
            if pc["expected_risk_positive"] and not pc["predicted_risk_positive"]:
                add(cid, "Пропущенный риск (ложноотрицательный)", 1)
    for mode in ordered_modes:
        for pc in per_mode[mode]["per_case"]:
            cid = pc["case_id"]
            if pc["expected_masking"] and not pc["predicted_masking"]:
                add(cid, "Не распознана вежливая маскировка", 2)
    for mode in ordered_modes:
        for pc in per_mode[mode]["per_case"]:
            cid = pc["case_id"]
            if pc["expected_risk_positive"] and pc["predicted_risk_positive"] and not pc["cause_match"]:
                add(cid, "Риск найден, но причина неверна", 3)
    candidates.sort(key=lambda x: x[0])
    return candidates[:5]


def build_report(cases, per_mode, base_url, modes):
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    lines = []
    lines.append("# Holdout-проверка: Офлайн-правила vs GigaChat")
    lines.append("")
    lines.append(f"*Сгенерировано {now} скриптом `tests/run_holdout.py` по независимому слепому набору "
                 f"`tests/holdout_30.json` (30 кейсов H01..H30, написан без доступа к коду анализатора). "
                 f"Сервер: `{base_url}`. Режимы: {', '.join(modes)}.*")
    lines.append("")
    lines.append("## Сводная таблица (слайд «Проверка»)")
    lines.append("")
    headers = ["Метрика"] + [f"`{m}`" for m in modes]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("|" + "---|" * len(headers))

    def row(label, fn):
        lines.append("| " + " | ".join([label] + [fn(per_mode[m]["metrics"]) for m in modes]) + " |")

    row("**Точное совпадение статуса (4 класса)**",
        lambda mt: f"**{fmt_pct(mt['status_exact_accuracy'])}** ({mt['status_exact_hits']}/30)")
    row("Выявление проблемы: Precision", lambda mt: fmt_pct(mt["binary"]["precision"]))
    row("Выявление проблемы: Recall", lambda mt: fmt_pct(mt["binary"]["recall"]))
    row("Выявление проблемы: F1", lambda mt: fmt_pct(mt["binary"]["f1"]))
    row("Accuracy причины (все 30 кейсов)", lambda mt: fmt_pct(mt["cause_accuracy_all"]))
    row("Accuracy причины (20 проблемных кейсов)", lambda mt: fmt_pct(mt["cause_accuracy_problem_cases"]))
    row("Recall скрытого негатива (polite_masking)",
        lambda mt: f"{fmt_pct(mt['masking_recall'])} ({mt['masking_detected']}/{mt['masking_expected']})")
    row("FPR на здоровых (10 кейсов)", lambda mt: fmt_pct(mt["fpr_healthy"]))
    row("FPR на ловушках отрицаний (5 кейсов)", lambda mt: fmt_pct(mt["fpr_negation_traps"]))
    row("Цитаты: флаг verified=true", lambda mt: fmt_pct(mt["quotes"]["verified_flag_pct"]))
    row("Цитаты: реально найдены в тексте (независимая проверка)", lambda mt: fmt_pct(mt["quotes"]["actually_found_pct"]))
    row("Среднее время анализа пары, мс", lambda mt: fmt_num(mt["timing_ms"]["mean"]))
    row("p95 времени анализа пары, мс", lambda mt: fmt_num(mt["timing_ms"]["p95"]))
    row("Откаты в offline_rules (запрошен gigachat)", lambda mt: str(mt["fallbacks_to_offline_rules"]))
    row("Ошибки запросов (кейсов без ответа)", lambda mt: str(mt["n_errors"]))
    lines.append("")
    lines.append("> Статус «insufficient_data» и ошибки запросов считаются несовпадением — честный знаменатель всегда 30.")
    lines.append("")

    lines.append("## Покассовая сверка")
    lines.append("")
    header = "| Кейс | Категория | Ожидание | " + " | ".join(f"`{m}`" for m in modes) + " |"
    lines.append(header)
    lines.append("|" + "---|" * (3 + len(modes)))
    for c in cases:
        cid = c["case_id"]
        exp = c["expected"]
        cells = []
        for m in modes:
            pc = next(p for p in per_mode[m]["per_case"] if p["case_id"] == cid)
            mark = "OK" if pc["status_match"] else "MISS"
            cause_mark = "" if pc["cause_match"] else f", причина: {pc['predicted_cause']}"
            cells.append(f"{pc['predicted_status']} [{mark}]{cause_mark}")
        cat = exp["category"]
        lines.append(f"| {cid} | {cat} | {exp['status']} / {exp['cause']} | " + " | ".join(cells) + " |")
    lines.append("")

    misses = pick_misses(cases, per_mode)
    lines.append("## Разбор самых показательных промахов")
    lines.append("")
    if not misses:
        lines.append("Промахов по выбранным категориям не зафиксировано.")
    by_id = {c["case_id"]: c for c in cases}
    for i, (prio, kind, cid) in enumerate(misses, 1):
        c = by_id[cid]
        exp = c["expected"]
        lines.append(f"### {i}. {cid} — {kind}")
        lines.append(f"- **Категория:** {exp['category']}")
        lines.append(f"- **Ожидание:** статус `{exp['status']}`, причина `{exp['cause']}`, "
                     f"маскировка={exp['polite_masking']}, выравнивание `{exp['pair_alignment']}`")
        excerpt = next((p["last_text_excerpt"] for m in modes
                        for p in per_mode[m]["per_case"] if p["case_id"] == cid), "")
        if excerpt:
            lines.append(f"- **Цитата из истории:** «{excerpt}»")
        for m in modes:
            pc = next(p for p in per_mode[m]["per_case"] if p["case_id"] == cid)
            lines.append(f"- `{m}`: статус `{pc['predicted_status']}`, причина `{pc['predicted_cause']}`, "
                         f"маскировка={pc['predicted_masking']}, движок `{pc['engine_mode']}`"
                         + (f", ОШИБКА: {pc['error']}" if pc["error"] else ""))
        lines.append("")

    lines.append("## Честные оговорки")
    lines.append("- Набор написан вслепую: автор не читал `llm_adapter.py`, `features_code.py`, `analyzer.py`, `pii.py` и `cases_50.json`.")
    lines.append("- Ожидания по маскировке детектируются через статус параметра L2 (risk/watch) — это прокси, а не отдельное поле API.")
    lines.append("- Проверка цитат выполняется независимо: нормализованный текст цитаты ищется в исходных комментариях пары (ё→е, регистр, пробелы).")
    lines.append("- Время — `processing_ms` из ответа сервера; при его отсутствии используется настенное время батча, делённое на размер батча.")
    lines.append("- Кейс H30 (mentor_only) намеренно размечен как «ok»: отсутствие анкет стажёра — вопрос дисциплины опросов, а не выгорания; если система поднимает тревогу, это отражено в таблице как несовпадение.")
    lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Слепой holdout-прогон 30 кейсов")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--modes", default="offline_rules,gigachat")
    args = ap.parse_args()
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]

    cases = load_cases()
    print(f"Загружено {len(cases)} кейсов H01..H30, режимы: {modes}")

    per_mode = {}
    with httpx.Client(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
        try:
            h = client.get(f"{args.base_url}/api/health").json()
            print(f"Сервер жив: engine={h.get('engine_mode')}, pairs={h.get('pairs_count')}")
        except Exception as e:
            print(f"ВНИМАНИЕ: /api/health недоступен ({e}). Продолжаю попытку анализа.")
        for mode in modes:
            print(f"\n=== Режим {mode} ===")
            results, errors = run_mode(client, args.base_url, mode, cases)
            metrics, per_case = compute_metrics(cases, results, mode)
            per_mode[mode] = {"metrics": metrics, "per_case": per_case, "request_errors": errors}
            b = metrics["binary"]
            print(f"  Статус 4 класса: {fmt_pct(metrics['status_exact_accuracy'])} | "
                  f"F1: {fmt_pct(b['f1'])} | причина(все): {fmt_pct(metrics['cause_accuracy_all'])} | "
                  f"FPR ловушки: {fmt_pct(metrics['fpr_negation_traps'])} | "
                  f"откаты: {metrics['fallbacks_to_offline_rules']} | ошибки: {metrics['n_errors']}")

    output = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "base_url": args.base_url,
        "holdout_file": str(HOLDOUT_PATH),
        "modes": per_mode,
    }
    RESULTS_PATH.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORT_PATH.write_text(build_report(cases, per_mode, args.base_url, modes), encoding="utf-8")
    print(f"\nСохранено: {RESULTS_PATH}")
    print(f"Отчёт:     {REPORT_PATH}")


if __name__ == "__main__":
    main()