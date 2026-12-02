"""Independent 100+ Blind Benchmark on the Official 13-Item MGTS Questionnaire Schema."""
import json
from collections import Counter
from pathlib import Path
from backend import analyzer
from backend.schemas import Settings

ROOT = Path(__file__).resolve().parent.parent
BATCHES = [
    ("Codex (OpenAI)", ROOT / ".orchestra" / "blind_batch_codex.json"),
    ("Neon (Google)", ROOT / ".orchestra" / "blind_batch_neon.json"),
    ("Hydrogen (Google)", ROOT / ".orchestra" / "blind_batch_hydrogen.json"),
]


def _normalize_pair(pair: dict) -> dict:
    p = dict(pair)
    p.setdefault("notes", [])
    p.setdefault("meetings", [])
    p.setdefault("surveys", [])
    months = []
    for idx, m in enumerate(p.get("months") or []):
        mm = dict(m)
        mm.setdefault("month_index", idx)
        mm.setdefault("month_label", f"Месяц {idx + 1}")
        for side in ("i", "m"):
            ent = mm.get(side)
            if isinstance(ent, dict):
                e = dict(ent)
                subs = e.get("subscores") or {}
                if e.get("s") is None and subs:
                    vals = [float(v) for v in subs.values() if isinstance(v, (int, float))]
                    if vals:
                        e["s"] = round(sum(vals) / len(vals), 2)
                if not e.get("t") and isinstance(e.get("text_fields"), dict):
                    e["t"] = "\n".join(str(v).strip() for v in e["text_fields"].values() if str(v).strip())
                e.setdefault("t", "")
                mm[side] = e
        months.append(mm)
    p["months"] = months
    return p


def _pred_light(analysis: dict) -> str:
    mtl = analysis.get("monthly_traffic_light") or []
    if mtl and mtl[-1].get("light") in ("green", "yellow", "red"):
        return mtl[-1]["light"]
    st = analysis.get("status", "ok")
    return "red" if st == "risk" else "yellow" if st == "watch" else "green"


def main():
    settings = Settings().model_dump()
    settings["engine_mode"] = "offline_rules"
    all_cases = []
    by_source = {}
    for src, path in BATCHES:
        if not path.exists():
            print(f"[SKIP] Missing {path.name}")
            continue
        items = json.loads(path.read_text(encoding="utf-8"))
        for it in items:
            it["_source"] = src
            all_cases.append(it)
        by_source[src] = {"total": 0, "exact": 0, "bin_tp": 0, "bin_fp": 0, "bin_fn": 0, "bin_tn": 0}

    # Save combined canonical benchmark dataset
    out_dataset = ROOT / "tests" / "blind_100_mgts_schema.json"
    out_dataset.write_text(
        json.dumps([{k: v for k, v in c.items() if k != "_source"} | {"generator": c["_source"]} for c in all_cases], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    conf = Counter()
    mismatches = []
    tot = exact = tp = fp = fn = tn = 0

    for c in all_cases:
        exp = str(c["expected_light"]).lower().strip()
        pair = _normalize_pair(c["pair"])
        analysis, _ = analyzer.analyze(pair, settings, stored=False)
        pred = _pred_light(analysis)
        src = c["_source"]
        tot += 1
        by_source[src]["total"] += 1
        conf[(exp, pred)] += 1
        if pred == exp:
            exact += 1
            by_source[src]["exact"] += 1
        else:
            mismatches.append({
                "case_id": c["case_id"],
                "generator": src,
                "category": c.get("expected_category", ""),
                "expected": exp,
                "predicted": pred,
                "status": analysis.get("status"),
                "risk": analysis.get("risk_score"),
                "diagnosis": (analysis.get("probable_diagnosis") or {}).get("title", ""),
                "reason": (analysis.get("monthly_traffic_light") or [{}])[-1].get("reason", ""),
            })
        exp_pos = exp in ("yellow", "red")
        pred_pos = pred in ("yellow", "red")
        if exp_pos and pred_pos:
            tp += 1; by_source[src]["bin_tp"] += 1
        elif not exp_pos and pred_pos:
            fp += 1; by_source[src]["bin_fp"] += 1
        elif exp_pos and not pred_pos:
            fn += 1; by_source[src]["bin_fn"] += 1
        else:
            tn += 1; by_source[src]["bin_tn"] += 1

    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    bin_acc = (tp + tn) / tot if tot else 0.0
    exact_acc = exact / tot if tot else 0.0

    print(f"=== BLIND 100+ MGTS 13-ITEM BENCHMARK (N={tot}) ===")
    print(f"Binary Risk/Watch Detection: F1={f1*100:.1f}% | Precision={prec*100:.1f}% | Recall={rec*100:.1f}% | Acc={bin_acc*100:.1f}% (TP={tp}, FP={fp}, FN={fn}, TN={tn})")
    print(f"Strict 3-Class Exact Traffic Light (green/yellow/red): {exact}/{tot} ({exact_acc*100:.1f}%)")
    print("Confusion Matrix (expected -> predicted):")
    for e in ("green", "yellow", "red"):
        print(f"  {e:6s} -> green={conf[(e,'green')]:2d} | yellow={conf[(e,'yellow')]:2d} | red={conf[(e,'red')]:2d}")
    print("By Generator:")
    for src, st in by_source.items():
        b_p = st["bin_tp"] / (st["bin_tp"] + st["bin_fp"]) if (st["bin_tp"] + st["bin_fp"]) else 0
        b_r = st["bin_tp"] / (st["bin_tp"] + st["bin_fn"]) if (st["bin_tp"] + st["bin_fn"]) else 0
        b_f1 = 2 * b_p * b_r / (b_p + b_r) if (b_p + b_r) else 0
        print(f"  {src:18s}: exact={st['exact']}/{st['total']} ({st['exact']/max(1,st['total'])*100:.1f}%) | bin_F1={b_f1*100:.1f}% (FP={st['bin_fp']}, FN={st['bin_fn']})")
    print(f"Sample mismatches ({len(mismatches)} total):")
    for m in mismatches[:12]:
        print(" ", m)

    report = {
        "total": tot,
        "exact_3class": exact,
        "exact_3class_pct": round(exact_acc * 100, 1),
        "binary_f1_pct": round(f1 * 100, 1),
        "binary_precision_pct": round(prec * 100, 1),
        "binary_recall_pct": round(rec * 100, 1),
        "binary_accuracy_pct": round(bin_acc * 100, 1),
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "confusion": {f"{e}->{p}": conf[(e, p)] for e in ("green", "yellow", "red") for p in ("green", "yellow", "red")},
        "by_source": by_source,
        "mismatches": mismatches,
    }
    (ROOT / "tests" / "blind_100_mgts_results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
