#!/usr/bin/env python3
"""Universal blind benchmark runner for holdout_30.json and exam_20.json.

Compares offline_rules and multiple GigaChat models (e.g. GigaChat-2, GigaChat-2-Max)
against a live FastAPI server and writes a clean markdown report + JSON summary.
"""
import argparse
import json
import math
import re
import statistics
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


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


def check_quotes(analysis, haystack):
    quotes = analysis.get("quotes") or []
    total = len(quotes)
    flagged = sum(1 for q in quotes if q.get("verified") is True)
    found = sum(1 for q in quotes if norm_text(q.get("text")) and norm_text(q.get("text")) in haystack)
    return total, flagged, found


def pct(num, den):
    return round(num / den * 100, 1) if den else 0.0


def eval_run(base_url, cases, label, engine_mode, gigachat_model=None):
    with httpx.Client(timeout=httpx.Timeout(60.0, connect=5.0)) as client:
        if engine_mode == "gigachat" and gigachat_model:
            client.put(
                f"{base_url}/api/settings",
                json={"engine_mode": "gigachat", "gigachat_model": gigachat_model},
            ).raise_for_status()
        tp = fp = fn = tn = 0
        st_ok = cause_ok = cause_prob_ok = cause_prob_n = 0
        mask_tp = mask_n = neg_fp = neg_n = healthy_fp = healthy_n = 0
        fallbacks = verified_used = errors = 0
        q_total = q_flag = q_found = 0
        times = []
        rows = []

        for c in cases:
            cid = c["case_id"]
            exp = c["expected"]
            cat = exp.get("category") or c.get("category") or ""
            hay = pair_haystack(c["pair"])
            try:
                r = client.post(
                    f"{base_url}/api/analyze/batch",
                    json={"engine_mode": engine_mode, "cases": [{"case_id": cid, "pair": c["pair"]}]},
                )
                r.raise_for_status()
                a = r.json()["results"][0]["analysis"]
            except Exception as err:
                errors += 1
                rows.append(dict(case_id=cid, category=cat, exp_status=exp["status"], exp_cause=exp["cause"],
                                 pred_status="error", pred_cause="error", ok_status=False, ok_cause=False,
                                 engine="error", ms=0.0, error=str(err)))
                continue

            ms = float(a.get("processing_ms") or 0.0)
            times.append(ms)
            if engine_mode == "gigachat" and a.get("engine_mode") != "gigachat":
                fallbacks += 1
            if any("допроверка" in w.lower() for w in (a.get("data_warnings") or [])):
                verified_used += 1

            pred_st = a["status"]
            pred_cause = a["cause"]
            pred_pos = pred_st in ("risk", "watch")
            exp_pos = exp["status"] in ("risk", "watch")

            if exp_pos and pred_pos:
                tp += 1
            elif not exp_pos and pred_pos:
                fp += 1
            elif exp_pos and not pred_pos:
                fn += 1
            else:
                tn += 1

            ok_st = pred_st == exp["status"]
            ok_c = pred_cause == exp["cause"]
            st_ok += int(ok_st)
            cause_ok += int(ok_c)
            if exp["cause"] != "none":
                cause_prob_n += 1
                cause_prob_ok += int(ok_c)

            if exp.get("polite_masking"):
                mask_n += 1
                l2 = next((p for p in a.get("parameters", []) if p.get("id") == "L2"), {})
                if l2.get("status") in ("watch", "risk"):
                    mask_tp += 1

            if not exp_pos:
                healthy_n += 1
                if pred_pos:
                    healthy_fp += 1
                if "ловушк" in cat.lower() or "отрицан" in cat.lower():
                    neg_n += 1
                    if pred_pos:
                        neg_fp += 1

            qt, qf, qok = check_quotes(a, hay)
            q_total += qt
            q_flag += qf
            q_found += qok

            rows.append(dict(
                case_id=cid, category=cat,
                exp_status=exp["status"], exp_cause=exp["cause"],
                pred_status=pred_st, pred_cause=pred_cause,
                ok_status=ok_st, ok_cause=ok_c,
                engine=a.get("engine_mode"), model=a.get("model_name"),
                ms=round(ms, 1),
            ))
            if engine_mode == "gigachat":
                time.sleep(0.15)

    n = len(cases)
    prec = pct(tp, tp + fp)
    rec = pct(tp, tp + fn)
    f1 = round(2 * prec * rec / (prec + rec), 1) if (prec + rec) else 0.0
    p95_val = round(sorted(times)[max(0, math.ceil(0.95 * len(times)) - 1)], 1) if times else 0.0
    metrics = dict(
        label=label, engine_mode=engine_mode, gigachat_model=gigachat_model, n=n,
        tp=tp, fp=fp, fn=fn, tn=tn,
        precision=prec, recall=rec, f1=f1,
        status_hits=st_ok, status_acc=pct(st_ok, n),
        cause_hits=cause_ok, cause_acc=pct(cause_ok, n),
        cause_prob_hits=cause_prob_ok, cause_prob_n=cause_prob_n, cause_prob_acc=pct(cause_prob_ok, cause_prob_n),
        mask_tp=mask_tp, mask_n=mask_n, mask_recall=pct(mask_tp, mask_n),
        healthy_fp=healthy_fp, healthy_n=healthy_n, healthy_fpr=pct(healthy_fp, healthy_n),
        neg_fp=neg_fp, neg_n=neg_n, neg_fpr=pct(neg_fp, neg_n),
        quotes_total=q_total, quotes_verified_pct=pct(q_flag, q_total) if q_total else 100.0,
        quotes_found_pct=pct(q_found, q_total) if q_total else 100.0,
        fallbacks=fallbacks, verifier_used=verified_used, errors=errors,
        avg_ms=round(statistics.mean(times), 1) if times else 0.0,
        median_ms=round(statistics.median(times), 1) if times else 0.0,
        p95_ms=p95_val,
    )
    misses = [
        f"{r['case_id']}({r['exp_status']}/{r['exp_cause']}->{r['pred_status']}/{r['pred_cause']})"
        for r in rows if not (r["ok_status"] and r["ok_cause"])
    ]
    print(f"\n=== {label} (N={n}) ===", flush=True)
    print(f"  Risk+Watch: Prec={prec:.1f}% | Rec={rec:.1f}% | F1={f1:.1f}% (TP={tp} FP={fp} FN={fn} TN={tn})", flush=True)
    print(f"  Exact status (4-class): {st_ok}/{n} = {metrics['status_acc']:.1f}%", flush=True)
    print(f"  Cause accuracy (all):   {cause_ok}/{n} = {metrics['cause_acc']:.1f}% (problem: {cause_prob_ok}/{cause_prob_n} = {metrics['cause_prob_acc']:.1f}%)", flush=True)
    print(f"  Polite masking recall:  {mask_tp}/{mask_n} = {metrics['mask_recall']:.1f}%", flush=True)
    print(f"  Healthy FPR: {healthy_fp}/{healthy_n} = {metrics['healthy_fpr']:.1f}% | Negation FPR: {neg_fp}/{neg_n} = {metrics['neg_fpr']:.1f}%", flush=True)
    print(f"  Quotes found: {q_found}/{q_total} ({metrics['quotes_found_pct']:.1f}%) | Fallbacks: {fallbacks}/{n} | Verifier: {verified_used}/{n}", flush=True)
    print(f"  Latency: avg={metrics['avg_ms']:.0f} ms | median={metrics['median_ms']:.0f} ms | p95={metrics['p95_ms']:.0f} ms", flush=True)
    print(f"  Mismatches ({len(misses)}): {', '.join(misses) or 'NONE'}", flush=True)
    return metrics, rows


def write_report(path, title, dataset_name, runs):
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    lines = [
        f"# {title}",
        "",
        f"*Сгенерировано {now} скриптом `tests/run_exam.py` по независимому слепому набору `{dataset_name}` ({runs[0][0]['n']} кейсов).*",
        "",
        "## Сводная таблица",
        "",
        "| Метрика | " + " | ".join(m["label"] for m, _ in runs) + " |",
        "|---|" + "|".join("---" for _ in runs) + "|",
    ]
    def row(name, fn):
        lines.append("| " + name + " | " + " | ".join(fn(m) for m, _ in runs) + " |")

    row("**Выявление проблемы (Precision / Recall / F1)**",
        lambda m: f"**{m['precision']:.1f} / {m['recall']:.1f} / {m['f1']:.1f}%**")
    row("**Точное совпадение статуса (4 класса)**",
        lambda m: f"**{m['status_acc']:.1f}%** ({m['status_hits']}/{m['n']})")
    row("**Точность диагноза причины (все кейсы)**",
        lambda m: f"**{m['cause_acc']:.1f}%** ({m['cause_hits']}/{m['n']})")
    row("Точность причины (только проблемные кейсы)",
        lambda m: f"{m['cause_prob_acc']:.1f}% ({m['cause_prob_hits']}/{m['cause_prob_n']})")
    row("Скрытый негатив / маскировка (L2 recall)",
        lambda m: f"{m['mask_recall']:.1f}% ({m['mask_tp']}/{m['mask_n']})")
    row("Ложные тревоги на спокойных парах (FPR)",
        lambda m: f"{m['healthy_fpr']:.1f}% ({m['healthy_fp']}/{m['healthy_n']})")
    row("Ложные тревоги на ловушках отрицаний (FPR)",
        lambda m: f"{m['neg_fpr']:.1f}% ({m['neg_fp']}/{m['neg_n']})" if m["neg_n"] else "—")
    row("Цитаты реально найдены в тексте анкеты",
        lambda m: f"{m['quotes_found_pct']:.1f}% ({m['quotes_total']} цитат)")
    row("Откаты в offline_rules / ошибки",
        lambda m: f"{m['fallbacks']}/{m['n']} откатов, {m['errors']} ош.")
    row("2-ступенчатая допроверка (контролёр)",
        lambda m: f"{m['verifier_used']}/{m['n']}")
    row("Среднее / p95 время анализа пары",
        lambda m: f"{m['avg_ms']:.0f} мс / {m['p95_ms']:.0f} мс")

    lines += [
        "",
        "## Покассовая сверка",
        "",
        "| Кейс | Категория | Ожидание | " + " | ".join(m["label"] for m, _ in runs) + " |",
        "|---|---|---|" + "|".join("---" for _ in runs) + "|",
    ]
    base_rows = runs[0][1]
    for idx, br in enumerate(base_rows):
        cells = []
        for _, rlist in runs:
            r = rlist[idx]
            st_tag = "OK" if r["ok_status"] else "MISS"
            c_part = "" if r["ok_cause"] else f", причина: {r['pred_cause']}"
            cells.append(f"{r['pred_status']} [{st_tag}]{c_part}")
        lines.append(f"| {br['case_id']} | {br['category']} | {br['exp_status']} / {br['exp_cause']} | " + " | ".join(cells) + " |")

    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--json-out", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--models", default="offline_rules,GigaChat-2,GigaChat-2-Max")
    args = ap.parse_args()

    cases = json.loads(Path(args.dataset).read_text(encoding="utf-8"))["cases"]
    runs = []
    for spec in [s.strip() for s in args.models.split(",") if s.strip()]:
        if spec == "offline_rules":
            runs.append(eval_run(args.base_url, cases, "offline_rules", "offline_rules"))
        else:
            runs.append(eval_run(args.base_url, cases, spec, "gigachat", gigachat_model=spec))

    write_report(args.report, args.title, Path(args.dataset).name, runs)
    Path(args.json_out).write_text(
        json.dumps([dict(metrics=m, rows=r) for m, r in runs], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nSaved report: {args.report}", flush=True)


if __name__ == "__main__":
    main()
