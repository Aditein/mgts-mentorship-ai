"""Stress-test backend.importers + analyzer against all 157 real-world harvested HR surveys."""
import io
import json
import re
import tempfile
from collections import Counter
from pathlib import Path

from openpyxl import Workbook

from backend.importers import parse_excel, parse_docx, index_periods
from backend.analyzer import analyze
from backend.schemas import Settings

ROOT = Path(__file__).resolve().parent.parent
BANK_PATH = ROOT / "docs" / "intel" / "survey_bank" / "SURVEY_BANK_100.json"

LIKERT_RU = [
    ["Очень хорошо", "Хорошо", "Хорошо", "Посредственно", "Плохо", "Плохо"],
    ["Полностью согласен", "Скорее согласен", "Скорее согласен", "Затрудняюсь ответить", "Скорее не согласен", "Полностью не согласен"],
    ["5 — отлично", "4 — хорошо", "4 — скорее да", "3 — средне", "2 — скорее нет", "1 — плохо"],
]
YESNO_RU = ["Да", "Да", "Скорее да", "Скорее нет", "Нет", "Нет"]
SCALE10 = [9, 9, 8, 7, 5, 4]
SCALE5 = [5, 5, 4, 4, 3, 2]
SCALE4 = [4, 4, 3, 3, 2, 1]
ENPS = [10, 9, 8, 7, 5, 3]
COMMENTS_INTERN = [
    "Задачи интересные, команда и наставник помогают быстро влиться.",
    "В целом всё понятно, но вопросы к наставнику стали копиться.",
    "Встречи с наставником переносятся, не хватает обратной связи.",
    "Работаю почти вслепую, ревью висят по несколько дней.",
    "Наставник не отвечает, сижу один без разбора задач и ТЗ.",
    "Нет обратной связи уже третий месяц, не понимаю, стоит ли оставаться.",
]
COMMENTS_MENTOR = [
    "Стажёр быстро влился, задачи выполняет в срок.",
    "Работает стабильно, замечаний нет.",
    "Всё отлично, полностью самостоятелен.",
    "Справляется хорошо, вопросов не задаёт.",
    "Задачи закрывает, проблем не вижу.",
    "Отличный стажёр, всё по плану.",
]

# Realistic diverse column-name variants observed across real Russian/global exports
ID_HEADERS_INTERN = ["ID стажёра", "intern_id", "Код участника", "Табельный номер стажёра", "Участник"]
ID_HEADERS_MENTOR = ["ID наставника", "mentor_id", "Наставник", "Код куратора", "ID ментора"]
DATE_HEADERS = ["Дата ответа", "Отметка времени", "Дата заполнения", "Месяц", "Период оценки", "Timestamp"]
DATES_6M = ["2026-05-18", "2026-06-18", "2026-07-19", "2026-08-18", "2026-09-19", "2026-10-19"]
DATES_RU = ["18.05.2026 14:10", "18.06.2026 15:20", "19.07.2026 16:05", "18.08.2026 12:30", "19.09.2026 17:45", "19.10.2026 22:15"]
MONTHS_RU = ["Май 2026", "Июнь 2026", "Июль 2026", "Август 2026", "Сентябрь 2026", "Октябрь 2026"]


def make_xlsx_for_survey(survey, idx):
    """Build a realistic 6-month Excel workbook matching the survey's real questions & scales."""
    role = "mentor" if survey["role_target"] == "mentor" else "intern"
    scales = set(survey.get("scales_used") or [])
    qs = survey["questions"][:8]

    id_col = (ID_HEADERS_MENTOR if role == "mentor" else ID_HEADERS_INTERN)[idx % 5]
    date_col = DATE_HEADERS[idx % len(DATE_HEADERS)]

    # Use realistic ID styles: English ST/MN, Cyrillic С/Н, plain numeric 01..05
    style = idx % 3
    if style == 0:
        uid = "MN-01" if role == "mentor" else "ST-01"
    elif style == 1:
        uid = "Н-01" if role == "mentor" else "С-01"
    else:
        uid = "Наставник-1" if role == "mentor" else "Стажёр-1"

    headers = [id_col, date_col]
    col_modes = []
    has_open = False
    for j, qobj in enumerate(qs):
        qtext = qobj["q"]
        qtype = qobj["type"]
        headers.append(qtext)
        if qtype == "open_text":
            col_modes.append("open")
            has_open = True
        elif qtype == "enps_0_10" or ("0-10_enps" in scales and j == 0):
            col_modes.append("enps")
        elif qtype == "scale_1_10" or ("1-10" in scales and qtype != "open_text"):
            col_modes.append("s10")
        elif "likert_text" in scales and j % 2 == 0 and "1-5" not in scales:
            col_modes.append("likert")
        elif "yes_no" in scales and qtype == "yes_no_or_likert":
            col_modes.append("yesno")
        elif "1-4_or_1-7" in scales and "1-5" not in scales:
            col_modes.append("s4")
        else:
            col_modes.append("s5")

    if not has_open:
        headers.append("Комментарий" if idx % 2 == 0 else "Ваши пожелания и замечания?")
        col_modes.append("open")

    wb = Workbook()
    ws = wb.active
    ws.title = "Ответы"
    ws.append(headers)
    comments = COMMENTS_MENTOR if role == "mentor" else COMMENTS_INTERN
    for m in range(6):
        if date_col in ("Месяц", "Период оценки"):
            dval = MONTHS_RU[m]
        elif idx % 2 == 0:
            dval = DATES_6M[m]
        else:
            dval = DATES_RU[m]
        row = [uid, dval]
        for j, mode in enumerate(col_modes):
            if mode == "open":
                row.append(comments[m])
            elif mode == "enps":
                row.append(ENPS[m])
            elif mode == "s10":
                row.append(SCALE10[m])
            elif mode == "s4":
                row.append(SCALE4[m])
            elif mode == "likert":
                row.append(LIKERT_RU[(idx + j) % len(LIKERT_RU)][m])
            elif mode == "yesno":
                row.append(YESNO_RU[m])
            else:
                row.append(SCALE5[m])
        ws.append(row)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), role, headers, col_modes


def run_stress_test():
    surveys = json.loads(BANK_PATH.read_text(encoding="utf-8"))
    cfg = Settings().model_dump()
    cfg["engine_mode"] = "offline_rules"

    stats = Counter()
    failure_reasons = Counter()
    examples_fail = []

    for idx, s in enumerate(surveys):
        xlsx, role, headers, col_modes = make_xlsx_for_survey(s, idx)
        try:
            rows, cols, warns = parse_excel(f"{s['id']}.xlsx", xlsx, role, {})
        except Exception as e:
            stats["crash"] += 1
            failure_reasons[f"exception:{type(e).__name__}"] += 1
            if len(examples_fail) < 12:
                examples_fail.append((s["id"], s["title"][:60], f"CRASH: {e}"))
            continue

        if len(rows) < 6:
            stats["incomplete_rows"] += 1
            w0 = warns[0] if warns else "0 rows"
            # Bucket exact warning root cause
            joined = " | ".join(warns)
            if "Нет идентификатора" in joined:
                failure_reasons["id_col_missed"] += 1
            elif "Не распознан период" in joined:
                failure_reasons["period_or_date_missed"] += 1
            elif "could not convert string to float" in joined:
                failure_reasons["text_likert_or_yesno_float_crash"] += 1
            else:
                failure_reasons[w0[:70]] += 1
            if len(examples_fail) < 15:
                examples_fail.append((s["id"], s["title"][:55], f"rows={len(rows)}/6 | {warns[:3]}"))
            continue

        # Check whether numeric scores AND comment were BOTH extracted cleanly!
        has_score = any(r["entry"].get("s") is not None for r in rows)
        has_text = any(bool((r["entry"].get("t") or "").strip()) for r in rows)
        if not has_score:
            stats["no_score_extracted"] += 1
            failure_reasons["score_cols_missed_or_text_only"] += 1
            if len(examples_fail) < 15:
                examples_fail.append((s["id"], s["title"][:55], f"no_score! cols={list(cols.keys())[:6]}"))
            continue
        if not has_text:
            stats["no_comment_extracted"] += 1
            failure_reasons["comment_col_missed"] += 1
            continue

        # Also run full analyzer on the 6 parsed months!
        months = []
        for m_idx, r in enumerate(rows):
            slot = {"month_index": m_idx, "month_label": r["label"], "i": None, "m": None}
            slot["m" if role == "mentor" else "i"] = r["entry"]
            months.append(slot)
        analysis, _ = analyze({"id": rows[0]["pair_id"], "months": months}, cfg)
        if len(analysis["parameters"]) == 12:
            if role == "intern" and analysis["status"] in ("risk", "watch") and analysis["cause"] == "no_feedback":
                stats["full_pass_exact_diagnosis"] += 1
            else:
                stats["full_pass_imported_and_analyzed"] += 1
        else:
            stats["bad_analysis"] += 1

    # Also test real downloaded Qurena competitor Excel files if present
    q_dir = Path(tempfile.gettempdir()) / "mgts_mts_direct"
    qurena_report = {}
    for fname, role in [("Ответы_стажёров.xlsx", "intern"), ("Ответы_наставников.xlsx", "mentor")]:
        qp = q_dir / fname
        if qp.exists():
            rows, cols, warns = parse_excel(fname, qp.read_bytes(), role, {})
            qurena_report[fname] = {
                "rows": len(rows),
                "has_score": sum(1 for r in rows if r["entry"].get("s") is not None),
                "cols": list(cols.keys()),
                "warnings": warns[:4],
            }

    total = len(surveys)
    passed = stats["full_pass_exact_diagnosis"] + stats["full_pass_imported_and_analyzed"]
    print(f"=== STRESS TEST ON {total} REAL SURVEY SCHEMAS ===")
    print(f"PASSED FULL PIPELINE (6/6 rows + score + comment + 12 params): {passed}/{total} ({passed*100/total:.1f}%)")
    print(f"  - exact intern diagnosis (no_feedback + risk/watch): {stats['full_pass_exact_diagnosis']}")
    print(f"  - mentor/other full pass: {stats['full_pass_imported_and_analyzed']}")
    print("Stats:", dict(stats))
    print("Failure reasons:")
    for k, v in failure_reasons.most_common():
        print(f"  {v:3d}x  {k}")
    print("\nSample failures:")
    for ex in examples_fail[:12]:
        print(" ", ex)
    print("\nQurena real Excel files:")
    for fn, info in qurena_report.items():
        print(f"  {fn}: rows={info['rows']}, scored={info['has_score']}, cols={info['cols']}, warns={info['warnings']}")


if __name__ == "__main__":
    run_stress_test()
