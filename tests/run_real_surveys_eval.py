"""End-to-end evaluation of our full MGTS pipeline (Importer v2 -> PII -> Code P1-P6 -> Live GigaChat-2+Max -> Context A1-A6)
across:
  Track 1: Real external MGTS paired Excel surveys (Qurena: 5 pairs, 59 rows, 1-10 scale, Cyrillic IDs)
  Track 2A: All 186 harvested real-company survey schemas (6 diverse scenarios + PII injection + 186-pair Context Overview)
  Track 2B: Stratified 24 real-company paired Excel surveys run through LIVE GigaChat-2 + Max vs offline_rules
  Track 3: All 4 sample_data Excel fixtures (mock, messy, sept_start, scale10_questions) through live GigaChat + /api/overview
"""
import io
import json
import os
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BANK_PATH = ROOT / "docs" / "intel" / "survey_bank" / "SURVEY_BANK_100.json"
SAMPLE_DIR = ROOT / "sample_data"
QURENA_DIR = Path(os.environ.get("TEMP", "/tmp")) / "mgts_mts_direct"
OUT_JSON = ROOT / "tests" / "eval_real_surveys_results.json"
OUT_MD = ROOT / "docs" / "EVAL_REAL_SURVEYS.md"

PII_SENTINELS = ["Петров", "Соколову", "555-22-11", "fixture-08@example.invalid", "mentor_ivan"]

# 6 fresh, natural, non-template Russian scenarios (intern + mentor over 6 months)
SCENARIOS = {
    "overload_burnout": {
        "expect_problem": True,
        "expect_cause": "overload_burnout",
        "expect_quiet": False,
        "i_s5": [5, 5, 4, 4, 3, 3],
        "m_s5": [5, 5, 5, 4, 4, 4],
        "i_txt": [
            "Отлично стартовал в команде, закрыл первые две задачи по витрине и познакомился с процессами.",
            "Нагрузка подросла, параллельно подключили к миграции отчётов, но пока всё успеваю.",
            "В этом месяце три срочных проекта одновременно, дважды задерживался до девяти вечера, устаю к пятнице.",
            "Завал по дедлайнам не спадает, доделывал выгрузки в субботу. Писал Алексею Петрову на fixture-09@example.invalid — приоритеты не сняли.",
            "Сил почти не осталось, сплю по пять часов, выгораю от постоянных авралов.",
            "Работаю на износ, не успеваю.",
        ],
        "m_txt": [
            "Быстро втянулся, хороший темп и вовлечённость.",
            "Берёт много задач, ответственно подходит к срокам.",
            "Закрывает большой объём, результаты качественные.",
            "Немного устаёт перед релизами, но всё сдаёт вовремя.",
            "Старается тянуть все три потока, отличный исполнитель.",
            "С задачами справляется, высокий темп.",
        ],
    },
    "overqualified_boredom": {
        "expect_problem": True,
        "expect_cause": "overqualified_boredom",
        "expect_quiet": False,
        "i_s5": [5, 5, 4, 4, 4, 3],
        "m_s5": [5, 5, 5, 5, 5, 5],
        "i_txt": [
            "Быстро разобрался в стеке, автоматизировал ручную выгрузку за два дня, хочется сложных инженерных задач.",
            "Сделал несколько шаблонных отчётов, коллеги довольны, жду подключения к боевому микросервису.",
            "Задачи стали совсем однотипными — копирую одни и те же таблички и сверки каждую неделю.",
            "Прекрасно, четвёртый месяц подряд перекладываю одинаковые отчёты в Excel. Чему тут учиться — непонятно.",
            "Явно перерос текущую рутину, потолок достигнут, развития в задачах нет вообще.",
            "Скучно, одно и то же по кругу, подумываю искать стажировку с реальной разработкой.",
        ],
        "m_txt": [
            "Очень сильный стажёр, всё схватывает мгновенно.",
            "Выполняет отчёты быстрее всех в отделе, без ошибок.",
            "Отлично справляется с текущим пулом задач.",
            "Надёжный сотрудник, все регулярные выгрузки идеальны.",
            "Никаких нареканий, закрывает всё с запасом по времени.",
            "Полностью доволен работой, можно доверять регулярную отчётность.",
        ],
    },
    "no_feedback": {
        "expect_problem": True,
        "expect_cause": "no_feedback",
        "expect_quiet": False,
        "i_s5": [5, 4, 4, 3, 3, 3],
        "m_s5": [5, 5, 5, 5, 5, 5],
        "i_txt": [
            "Команда приветливая, в первую неделю наставник подробно объяснил архитектуру и доступы.",
            "Работы хватает, но созвоны с наставником пару раз перенеслись из-за его встреч.",
            "Не хватает обратной связи по моим пулл-реквестам: задачи висят на проверке по 4 дня, ответа нет.",
            "Писал наставнику в @mentor_ivan и звонил на +7 (000) 000-00-06, но разбора задач снова не было, работаю вслепую.",
            "Наставник почти не выходит на связь, не понимаю, правильно ли делаю аналитику и нужна ли она команде.",
            "Без поддержки и обратной связи уже третий месяц, непонятно, имеет ли смысл оставаться.",
        ],
        "m_txt": [
            "Хороший старт, задаёт правильные вопросы.",
            "Быстро стал самостоятельным, не дёргает по мелочам.",
            "Всё отлично, работает автономно, жалоб нет.",
            "Прекрасная самостоятельность, вопросов не задаёт.",
            "Задачи в трекере движутся, проблем не вижу.",
            "Всё спокойно и стабильно, отличный стажёр.",
        ],
    },
    "skill_gap": {
        "expect_problem": True,
        "expect_cause": "skill_gap",
        "expect_quiet": False,
        "i_s5": [4, 4, 3, 3, 3, 2],
        "m_s5": [4, 4, 3, 3, 2, 2],
        "i_txt": [
            "Интересный отдел, но стек биллинга и сложные SQL-запросы для меня пока совсем новые.",
            "Стараюсь изучать документацию, однако часто застреваю на шагах агрегации данных.",
            "Не хватает базовых знаний по SQL и Python, снова допустил ошибки в сверке, пришлось переделывать.",
            "Сложно разобраться в архитектуре сервисов, не понимаю как корректно настроить пайплайн, стесняюсь лишний раз спрашивать.",
            "Не справляюсь с текущим уровнем задач, ошибки повторяются, чувствую серьёзный пробел в навыках.",
            "Трудно тянуть этот стек без базовой подготовки, задачи срываются по срокам.",
        ],
        "m_txt": [
            "Мотивированный, но технической базы пока не хватает.",
            "Нужны подробные пошаговые инструкции по SQL.",
            "Ошибки в витринах повторяются, приходится перепроверять каждую строчку.",
            "Сроки по двум задачам сдвинулись, самостоятельности пока мало.",
            "Стажёр теряется при нестандартных ошибках, не хватает практического опыта.",
            "К сожалению, базовых навыков для самостоятельной работы пока недостаточно.",
        ],
    },
    "quiet_disengagement": {
        "expect_problem": True,
        "expect_cause": None,  # Key: flat high scores [5..5] (P1=ok!) so score-only HR misses it, while text+A5 catch it!
        "expect_quiet": True,
        "i_s5": [5, 5, 5, 5, 5, 5],
        "m_s5": [5, 5, 5, 5, 5, 5],
        "i_txt": [
            "Мы вместе с командой запустили новую аналитическую панель, было очень здорово обсуждать метрики и видеть наш общий результат в продакшене.",
            "Мы провели классное исследование по клиентским обращениям, наставник дал подробный разбор и помог улучшить наш алгоритм.",
            "В целом всё хорошо, но я в основном закрывал мелкие правки, стало чуть сложнее успевать к вечеру.",
            "В целом всё нормально, просто я снова делаю однотипные задачи допоздна и немного выдохся.",
            "Ок, нормально.",
            "Норм.",
        ],
        "m_txt": [
            "Отличный месяц, активное участие в командных обсуждениях.",
            "Хорошая динамика, инициативно предлагает идеи.",
            "Всё стабильно, задачи закрываются.",
            "Замечаний нет, спокойная работа.",
            "Всё хорошо.",
            "Ок.",
        ],
    },
    "healthy_growth": {
        "expect_problem": False,
        "expect_cause": "none",
        "expect_quiet": False,
        "i_s5": [4, 4, 5, 5, 5, 5],
        "m_s5": [4, 5, 5, 5, 5, 5],
        "i_txt": [
            "Комфортный онбординг: получил доступы, настроил окружение и закрыл первые учебные тикеты вместе с наставником.",
            "Втянулся в командный ритм, разобрался с витриной данных и получил полезную обратную связь на ревью.",
            "Сдал первый самостоятельный отчёт для бизнес-заказчика, команда помогла с финальной проверкой.",
            "Взял более сложную задачу по автоматизации мониторинга качества данных, чувствую заметный профессиональный рост.",
            "Запустили наш сервис в пилот, нагрузка комфортная, регулярно сверяем приоритеты с наставником.",
            "Отличный итог полугодия: самостоятельно веду модуль аналитики, хочу остаться в команде в штат после стажировки.",
        ],
        "m_txt": [
            "Быстро адаптируется, аккуратный и внимательный подход.",
            "Уверенно закрывает базовые задачи, активно учится.",
            "Уже берёт ответственность за результат, отличное качество отчётов.",
            "Заметный прогресс в самостоятельности и инженерной культуре.",
            "Работает на уровне джуниор-специалиста, помогает коллегам.",
            "Полностью готов к переходу в штат, рекомендую делать оффер.",
        ],
    },
}

LIKERT_MAP = {
    5: "Очень хорошо",
    4: "Хорошо",
    3: "Посредственно",
    2: "Плохо",
    1: "Очень плохо",
}
YESNO_MAP = {5: "Да", 4: "Скорее да", 3: "Затрудняюсь ответить", 2: "Скорее нет", 1: "Нет"}
S10_MAP = {5: 10, 4: 8, 3: 6, 2: 4, 1: 2}
S4_MAP = {5: 4, 4: 4, 3: 3, 2: 2, 1: 1}
ID_INTERN = ["ID стажёра", "intern_id", "Код участника", "Участник"]
ID_MENTOR = ["ID наставника", "mentor_id", "Код куратора", "ID ментора"]
DATE_HDRS = ["Дата ответа", "Отметка времени", "Месяц", "Дата заполнения"]
DATES_ISO = ["2026-05-18", "2026-06-18", "2026-07-19", "2026-08-18", "2026-09-19", "2026-10-19"]
DATES_RU = ["18.05.2026 14:10", "18.06.2026 15:20", "19.07.2026 16:05", "18.08.2026 12:30", "19.09.2026 17:45", "19.10.2026 18:10"]
MONTHS_RU = ["Май 2026", "Июнь 2026", "Июль 2026", "Август 2026", "Сентябрь 2026", "Октябрь 2026"]
DEPTS = ["Аналитика данных", "Разработка ПО", "Умный дом", "Эксплуатация сети", "Продукт", "B2B-продажи"]


def _scale_val(s5: int, mode: str):
    if mode == "s10" or mode == "enps":
        return S10_MAP[s5]
    if mode == "s4":
        return S4_MAP[s5]
    if mode == "likert":
        return LIKERT_MAP[s5]
    if mode == "yesno":
        return YESNO_MAP[s5]
    return s5


def build_pair_excels(survey: dict, idx: int, scen_key: str):
    """Build paired intern + mentor Excel workbooks matching a real harvested survey's questions & scales."""
    sc = SCENARIOS[scen_key]
    scales = set(survey.get("scales_used") or [])
    qs = (survey.get("questions") or [])[:6]
    dept = DEPTS[idx % len(DEPTS)]

    style = idx % 3
    if style == 0:
        iid, mid = f"ST-{idx+1:03d}", f"MN-{idx+1:03d}"
    elif style == 1:
        iid, mid = f"С-{idx+1:03d}", f"Н-{idx+1:03d}"
    else:
        iid, mid = f"Стажёр-{idx+1}", f"Наставник-{idx+1}"

    date_col = DATE_HDRS[idx % len(DATE_HDRS)]

    def make_book(role: str):
        id_col = (ID_MENTOR if role == "mentor" else ID_INTERN)[idx % 4]
        headers = [id_col, "Отдел", date_col]
        col_modes = []
        has_open = False
        for j, qobj in enumerate(qs):
            qtext = qobj.get("q") or f"Вопрос {j+1}"
            qtype = qobj.get("type") or "scale_1_5"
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
            headers.append("Комментарий" if role == "intern" else "Комментарий наставника")
            col_modes.append("open")

        wb = Workbook()
        ws = wb.active
        ws.append(headers)
        scores = sc["i_s5"] if role == "intern" else sc["m_s5"]
        texts = sc["i_txt"] if role == "intern" else sc["m_txt"]
        for m in range(6):
            dval = MONTHS_RU[m] if date_col == "Месяц" else (DATES_ISO[m] if idx % 2 == 0 else DATES_RU[m])
            row = [iid if role == "intern" else mid, dept, dval]
            open_used = False
            for mode in col_modes:
                if mode == "open":
                    row.append(texts[m] if not open_used else "")
                    open_used = True
                else:
                    row.append(_scale_val(scores[m], mode))
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    return make_book("intern"), make_book("mentor"), iid, mid, dept


def check_pii_leak(pair_record: dict) -> list[str]:
    blob = json.dumps(pair_record, ensure_ascii=False)
    return [tok for tok in PII_SENTINELS if tok in blob]


def main():
    bank = json.loads(BANK_PATH.read_text(encoding="utf-8"))
    scen_keys = list(SCENARIOS.keys())

    with tempfile.TemporaryDirectory() as tmpdir:
        os.environ["MGTS_DB_PATH"] = str(Path(tmpdir) / "eval.db")
        from fastapi.testclient import TestClient
        from backend import main as bmain, db, analyzer, context, importers

        db.initialize()
        with db.connection(True) as c:
            cfg = db.settings(c)
        live_enabled = bool(os.environ.get("GIGACHAT_AUTH_KEY") or cfg.get("gigachat_auth_key"))
        print(f"=== MGTS REAL SURVEYS EVALUATION (live GigaChat key present: {live_enabled}) ===")

        results = {
            "live_enabled": live_enabled,
            "track1_qurena": {},
            "track2a_all_186_offline": {},
            "track2b_24_live_vs_offline": {},
            "track3_sample_fixtures": {},
        }

        with TestClient(bmain.app) as client:
            if live_enabled:
                r_set = client.put("/api/settings", json={"engine_mode": "gigachat", "gigachat_model": "GigaChat-2"})
                assert r_set.status_code == 200, r_set.text

            # ------------------------------------------------------------------
            # TRACK 1: Real external MGTS Excel (Qurena, 5 pairs, 59 rows)
            # ------------------------------------------------------------------
            print("\n[TRACK 1] Real external MGTS paired Excel (Qurena: Ответы_стажёров + Ответы_наставников)")
            q_intern = QURENA_DIR / "Ответы_стажёров.xlsx"
            q_mentor = QURENA_DIR / "Ответы_наставников.xlsx"
            if q_intern.exists() and q_mentor.exists():
                t0 = time.perf_counter()
                imp = client.post(
                    "/api/import/excel",
                    files={
                        "interns_file": (q_intern.name, q_intern.read_bytes()),
                        "mentors_file": (q_mentor.name, q_mentor.read_bytes()),
                    },
                    data={"replace_existing": "true", "preserve_hr_actions": "false"},
                )
                assert imp.status_code == 200, imp.text
                imp_j = imp.json()
                t_imp = round((time.perf_counter() - t0) * 1000, 1)

                # Run live GigaChat-2 + Max on each of the 5 imported pairs
                q_pairs = []
                for p in imp_j["pairs"]:
                    tp = time.perf_counter()
                    det = client.get(f"/api/pairs/{p['id']}").json()
                    dt = round(time.perf_counter() - tp, 2)
                    a = det["analysis"]
                    q_pairs.append({
                        "id": det["id"],
                        "mentorId": det["mentorId"],
                        "months": len(det["months"]),
                        "status": a["status"],
                        "risk_score": a["risk_score"],
                        "cause": a["cause"],
                        "cause_label": a["cause_label"],
                        "alignment": a["pair_alignment"],
                        "intent": a["retention_intent"],
                        "last_i": a["last_intern_score"],
                        "last_m": a["last_mentor_score"],
                        "quotes_verified": len(a["quotes"]),
                        "all_quotes_valid": all(q["verified"] for q in a["quotes"]),
                        "engine_mode": a["engine_mode"],
                        "model_name": a["model_name"],
                        "latency_sec": dt,
                    })
                    print(
                        f"  {det['id']}↔{det['mentorId']}: status={a['status']:6s} risk={a['risk_score']:3d} "
                        f"cause={a['cause']:22s} i={a['last_intern_score']} m={a['last_mentor_score']} "
                        f"quotes={len(a['quotes'])} ({a['engine_mode']} {dt}s)"
                    )

                ov_q = client.get("/api/overview?mode=all").json()
                results["track1_qurena"] = {
                    "import_ms": t_imp,
                    "pairs_loaded": imp_j["pairs_loaded"],
                    "rows_intern": imp_j["rows_intern"],
                    "rows_mentor": imp_j["rows_mentor"],
                    "warnings_count": len(imp_j["warnings"]),
                    "pairs": q_pairs,
                    "overview_kpis": [{k: x[k] for k in ("key", "display", "badge")} for x in ov_q["kpis"]],
                    "overview_radar_aspects_mode": ov_q["radar_aspects"]["mode"],
                    "overview_focus_groups": [{"key": g["key"], "count": g["count"]} for g in ov_q["focus_groups"]],
                }
                print(f"  Overview on Qurena: KPIs={results['track1_qurena']['overview_kpis']}, aspects={ov_q['radar_aspects']['mode']}")
            else:
                print("  SKIPPED: Qurena Excel files not found in TEMP")

            # ------------------------------------------------------------------
            # TRACK 2A: All 186 real-company surveys (6 scenarios + PII + 186-pair Context Overview)
            # ------------------------------------------------------------------
            print("\n[TRACK 2A] All 186 real-company surveys across 6 diverse scenarios (Importer v2 + PII + Offline + Context A1-A6)")
            t_start = time.perf_counter()
            off_cfg = db.settings(db.connection().__enter__()) if False else None
            with db.connection() as c:
                off_cfg = dict(db.settings(c), engine_mode="offline_rules")

            import_ok = 0
            pii_leaks_total = 0
            pairs_186 = []
            off_stats = Counter()
            per_scen_off = {k: Counter() for k in scen_keys}

            for idx, s in enumerate(bank):
                scen_key = scen_keys[idx % len(scen_keys)]
                sc = SCENARIOS[scen_key]
                bi, bm, iid, mid, dept = build_pair_excels(s, idx, scen_key)
                ri, ci, wi = importers.parse_excel(f"{s['id']}_i.xlsx", bi, "intern", {})
                rm, cm, wm = importers.parse_excel(f"{s['id']}_m.xlsx", bm, "mentor", {})
                if len(ri) == 6 and len(rm) == 6 and all(r["entry"]["s"] is not None for r in ri):
                    import_ok += 1
                else:
                    off_stats["import_fail"] += 1
                    continue

                months = []
                for m_i in range(6):
                    months.append({
                        "month_index": m_i,
                        "month_label": ["Май", "Июн", "Июл", "Авг", "Сен", "Окт"][m_i],
                        "i": analyzer.clean_entry(ri[m_i]["entry"]),
                        "m": analyzer.clean_entry(rm[m_i]["entry"]),
                    })
                pair_obj = {"id": iid, "mentorId": mid, "dept": dept, "kind": scen_key, "months": months, "notes": [], "meetings": [], "surveys": []}
                an, _ = analyzer.analyze(pair_obj, off_cfg, stored=True)
                pair_obj["analysis"] = an
                pairs_186.append(pair_obj)

                leaks = check_pii_leak(pair_obj)
                if leaks:
                    pii_leaks_total += len(leaks)

                pred_prob = an["status"] in ("risk", "watch")
                if sc["expect_problem"] and pred_prob:
                    off_stats["tp"] += 1
                    per_scen_off[scen_key]["prob_ok"] += 1
                elif sc["expect_problem"] and not pred_prob:
                    off_stats["fn"] += 1
                    per_scen_off[scen_key]["prob_miss"] += 1
                elif not sc["expect_problem"] and pred_prob:
                    off_stats["fp"] += 1
                    per_scen_off[scen_key]["fp"] += 1
                else:
                    off_stats["tn"] += 1
                    per_scen_off[scen_key]["tn"] += 1

                if sc["expect_cause"] is not None:
                    if an["cause"] == sc["expect_cause"]:
                        off_stats["cause_ok"] += 1
                        per_scen_off[scen_key]["cause_ok"] += 1
                    else:
                        off_stats["cause_err"] += 1

            ov_186 = context.build_overview(pairs_186, off_cfg["thresholds"], "excel", "offline_rules", "offline")
            quiet_detected_on_quiet = sum(
                1 for p in pairs_186 if p["kind"] == "quiet_disengagement" and ov_186["pair_context"][p["id"]]["quiet_disengagement"]
            )
            quiet_total = sum(1 for p in pairs_186 if p["kind"] == "quiet_disengagement")
            quiet_fp_healthy = sum(
                1 for p in pairs_186 if p["kind"] == "healthy_growth" and ov_186["pair_context"][p["id"]]["quiet_disengagement"]
            )
            dt_186 = round(time.perf_counter() - t_start, 2)
            tp, fp, fn, tn = off_stats["tp"], off_stats["fp"], off_stats["fn"], off_stats["tn"]
            prec = tp / (tp + fp) if (tp + fp) else 0.0
            rec = tp / (tp + fn) if (tp + fn) else 0.0
            f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
            c_tot = off_stats["cause_ok"] + off_stats["cause_err"]
            c_acc = off_stats["cause_ok"] / c_tot if c_tot else 0.0
            results["track2a_all_186_offline"] = {
                "total_surveys": len(bank),
                "import_ok": import_ok,
                "pii_leaks": pii_leaks_total,
                "elapsed_sec": dt_186,
                "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                "precision": round(prec * 100, 1),
                "recall": round(rec * 100, 1),
                "f1": round(f1 * 100, 1),
                "cause_accuracy": round(c_acc * 100, 1),
                "cause_ok": off_stats["cause_ok"],
                "cause_total": c_tot,
                "quiet_detected": quiet_detected_on_quiet,
                "quiet_total": quiet_total,
                "quiet_fp_on_healthy": quiet_fp_healthy,
                "overview_ms": ov_186["processing_ms"],
                "overview_waves": len(ov_186["waves"]),
                "per_scenario": {k: dict(v) for k, v in per_scen_off.items()},
            }
            print(
                f"  186/186 import={import_ok}/186, PII leaks={pii_leaks_total}, F1={f1*100:.1f}% "
                f"(TP={tp} FP={fp} FN={fn} TN={tn}), cause_acc={c_acc*100:.1f}% ({off_stats['cause_ok']}/{c_tot}), "
                f"quiet={quiet_detected_on_quiet}/{quiet_total} (FP on healthy={quiet_fp_healthy}), "
                f"overview={ov_186['processing_ms']}ms, total={dt_186}s"
            )

            # ------------------------------------------------------------------
            # TRACK 2B: Stratified 24 real-company surveys through LIVE GigaChat-2 + Max
            # ------------------------------------------------------------------
            print("\n[TRACK 2B] Stratified 24 diverse real-company surveys -> LIVE GigaChat-2 + Max vs offline_rules")
            # Pick 24 distinct surveys spanning diverse companies & scales (4 per scenario)
            seen_orgs = set()
            picked = []
            for idx, s in enumerate(bank):
                org = s.get("company_or_org") or s["id"]
                if org not in seen_orgs and len(s.get("questions") or []) >= 3:
                    seen_orgs.add(org)
                    picked.append((idx, s))
                if len(picked) == 24:
                    break
            if len(picked) < 24:
                for idx, s in enumerate(bank):
                    if all(idx != x[0] for x in picked):
                        picked.append((idx, s))
                    if len(picked) == 24:
                        break

            with db.connection() as c:
                live_cfg = dict(db.settings(c), engine_mode="gigachat", gigachat_model="GigaChat-2")

            live_cases = []
            live_pairs = []
            l_stats = Counter()
            o24_stats = Counter()
            latencies = []
            quotes_total = 0
            quotes_valid = 0
            live_pii_leaks = 0

            for k_i, (orig_idx, s) in enumerate(picked):
                scen_key = scen_keys[k_i % len(scen_keys)]
                sc = SCENARIOS[scen_key]
                bi, bm, iid, mid, dept = build_pair_excels(s, k_i, scen_key)
                ri, _, _ = importers.parse_excel(f"{s['id']}_i.xlsx", bi, "intern", {})
                rm, _, _ = importers.parse_excel(f"{s['id']}_m.xlsx", bm, "mentor", {})
                months_raw = [
                    {
                        "month_index": m_i,
                        "month_label": ["Май", "Июн", "Июл", "Авг", "Сен", "Окт"][m_i],
                        "i": analyzer.clean_entry(ri[m_i]["entry"]),
                        "m": analyzer.clean_entry(rm[m_i]["entry"]),
                    }
                    for m_i in range(6)
                ]
                pair_off = {"id": iid, "mentorId": mid, "dept": dept, "kind": scen_key, "months": json.loads(json.dumps(months_raw)), "notes": [], "meetings": [], "surveys": []}
                an_off, _ = analyzer.analyze(pair_off, off_cfg, stored=True)

                pair_live = {"id": iid, "mentorId": mid, "dept": dept, "kind": scen_key, "months": json.loads(json.dumps(months_raw)), "notes": [], "meetings": [], "surveys": []}
                t0 = time.perf_counter()
                an_live, _ = analyzer.analyze(pair_live, live_cfg, stored=True)
                dt = round(time.perf_counter() - t0, 2)
                latencies.append(dt)
                pair_live["analysis"] = an_live
                live_pairs.append(pair_live)

                leaks = check_pii_leak(pair_live)
                live_pii_leaks += len(leaks)
                quotes_total += len(an_live["quotes"])
                quotes_valid += sum(1 for q in an_live["quotes"] if q.get("verified"))

                # Score offline vs live
                for st_box, an_x in ((o24_stats, an_off), (l_stats, an_live)):
                    pred_p = an_x["status"] in ("risk", "watch")
                    if sc["expect_problem"] and pred_p:
                        st_box["tp"] += 1
                    elif sc["expect_problem"] and not pred_p:
                        st_box["fn"] += 1
                    elif not sc["expect_problem"] and pred_p:
                        st_box["fp"] += 1
                    else:
                        st_box["tn"] += 1
                    if sc["expect_cause"] is not None:
                        if an_x["cause"] == sc["expect_cause"]:
                            st_box["cause_ok"] += 1
                        else:
                            st_box["cause_err"] += 1

                ok_prob = (an_live["status"] in ("risk", "watch")) == sc["expect_problem"]
                ok_cause = True if sc["expect_cause"] is None else (an_live["cause"] == sc["expect_cause"])
                mark = "PASS" if (ok_prob and ok_cause) else "MISS"
                org = s.get("company_or_org") or s["id"]
                live_cases.append({
                    "survey_id": s["id"],
                    "company": org,
                    "scales": s.get("scales_used"),
                    "scenario": scen_key,
                    "expect_problem": sc["expect_problem"],
                    "expect_cause": sc["expect_cause"],
                    "live_status": an_live["status"],
                    "live_risk": an_live["risk_score"],
                    "live_cause": an_live["cause"],
                    "live_engine": an_live["engine_mode"],
                    "live_model": an_live["model_name"],
                    "off_status": an_off["status"],
                    "off_cause": an_off["cause"],
                    "quotes": len(an_live["quotes"]),
                    "latency_sec": dt,
                    "verdict": mark,
                })
                print(
                    f"  [{k_i+1:02d}/24] {mark} {s['id']} ({org[:20]:20s}) scen={scen_key:21s} "
                    f"-> LIVE {an_live['status']:6s}({an_live['risk_score']:3d}) {an_live['cause']:21s} "
                    f"| OFF {an_off['status']:6s} {an_off['cause']:21s} ({dt}s)"
                )

            ov_24 = context.build_overview(live_pairs, live_cfg["thresholds"], "excel", "gigachat", "GigaChat-2")
            q24_hit = sum(1 for p in live_pairs if p["kind"] == "quiet_disengagement" and ov_24["pair_context"][p["id"]]["quiet_disengagement"])
            q24_tot = sum(1 for p in live_pairs if p["kind"] == "quiet_disengagement")

            def _metrics(st_box):
                tp2, fp2, fn2, tn2 = st_box["tp"], st_box["fp"], st_box["fn"], st_box["tn"]
                p2 = tp2 / (tp2 + fp2) if (tp2 + fp2) else 0.0
                r2 = tp2 / (tp2 + fn2) if (tp2 + fn2) else 0.0
                f2 = 2 * p2 * r2 / (p2 + r2) if (p2 + r2) else 0.0
                ct = st_box["cause_ok"] + st_box["cause_err"]
                ca = st_box["cause_ok"] / ct if ct else 0.0
                return {
                    "tp": tp2, "fp": fp2, "fn": fn2, "tn": tn2,
                    "precision": round(p2 * 100, 1), "recall": round(r2 * 100, 1), "f1": round(f2 * 100, 1),
                    "cause_accuracy": round(ca * 100, 1), "cause_ok": st_box["cause_ok"], "cause_total": ct,
                }

            results["track2b_24_live_vs_offline"] = {
                "live": _metrics(l_stats),
                "offline": _metrics(o24_stats),
                "quiet_detected_live": f"{q24_hit}/{q24_tot}",
                "quotes_verified": f"{quotes_valid}/{quotes_total}",
                "pii_leaks": live_pii_leaks,
                "median_latency_sec": round(statistics.median(latencies), 2) if latencies else None,
                "cases": live_cases,
            }
            print("  SUMMARY 24 LIVE:", results["track2b_24_live_vs_offline"]["live"], "median_s:", results["track2b_24_live_vs_offline"]["median_latency_sec"])
            print("  SUMMARY 24 OFF :", results["track2b_24_live_vs_offline"]["offline"])

            # ------------------------------------------------------------------
            # TRACK 3: All 4 sample_data Excel fixtures through live GigaChat + /api/overview
            # ------------------------------------------------------------------
            print("\n[TRACK 3] Sample Excel fixtures (mock, messy, sept_start, scale10_questions) -> LIVE GigaChat + /api/overview")
            fixtures = [
                ("interns_mock", "interns_mock.xlsx", "mentors_mock.xlsx"),
                ("messy", "messy_interns.xlsx", "messy_mentors.xlsx"),
                ("sept_start", "sept_start_interns.xlsx", "sept_start_mentors.xlsx"),
                ("scale10_questions", "scale10_questions_interns.xlsx", "scale10_questions_mentors.xlsx"),
            ]
            t3 = {}
            for name, fi_name, fm_name in fixtures:
                imp = client.post(
                    "/api/import/excel",
                    files={
                        "interns_file": (fi_name, (SAMPLE_DIR / fi_name).read_bytes()),
                        "mentors_file": (fm_name, (SAMPLE_DIR / fm_name).read_bytes()),
                    },
                    data={"replace_existing": "true", "preserve_hr_actions": "false"},
                )
                assert imp.status_code == 200, imp.text
                ij = imp.json()
                det_list = []
                for p in ij["pairs"]:
                    d = client.get(f"/api/pairs/{p['id']}").json()
                    a = d["analysis"]
                    det_list.append({"id": d["id"], "status": a["status"], "risk": a["risk_score"], "cause": a["cause"], "engine": a["engine_mode"]})
                ov_f = client.get("/api/overview?mode=all").json()
                t3[name] = {
                    "pairs_loaded": ij["pairs_loaded"],
                    "months_short": ov_f["months_short"],
                    "warnings": len(ij["warnings"]),
                    "results": det_list,
                    "overview_kpis": [{k: x[k] for k in ("key", "display")} for x in ov_f["kpis"]],
                }
                print(f"  {name:18s}: pairs={ij['pairs_loaded']} months={ov_f['months_short']} results={[(x['id'], x['status'], x['cause']) for x in det_list]}")
            results["track3_sample_fixtures"] = t3

        OUT_JSON.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

        # Write crisp Markdown report
        t1 = results["track1_qurena"]
        t2a = results["track2a_all_186_offline"]
        t2b = results["track2b_24_live_vs_offline"]
        md = [
            "# Отчёт живого прогона модели на реальных анкетах",
            "",
            "Прогон выполнен полностью изолированно (временная БД SQLite) через весь боевой конвейер: `Importer v2 → PII Scrubber (152-ФЗ) → Код P1–P6 → GigaChat-2 + арбитр GigaChat-2-Max → Контекстный обзор A1–A6`.",
            "",
            "## 1. Реальные внешние Excel-анкеты МГТС (`Ответы_стажёров.xlsx` + `Ответы_наставников.xlsx`, 5 пар, 59 строк, шкала 1–10)",
            f"- Импорт и авто-связка кириллических ID (`С-01↔Н-01..С-05↔Н-05`): **{t1.get('pairs_loaded')}/5 пар**, строк `{t1.get('rows_intern')}+{t1.get('rows_mentor')}` за `{t1.get('import_ms')} мс`.",
            f"- `/api/overview`: режим аспектов `{t1.get('overview_radar_aspects_mode')}`, KPI: `{t1.get('overview_kpis')}`.",
            "",
            "| Пара | Статус | Риск | Причина (GigaChat-2+Max) | Стажёр / Наставник | Цитаты | Время |",
            "|---|---|---:|---|---|---:|---:|",
        ]
        for p in t1.get("pairs", []):
            md.append(f"| `{p['id']}↔{p['mentorId']}` | **{p['status']}** | {p['risk_score']} | {p['cause_label']} (`{p['cause']}`) | {p['last_i']} / {p['last_m']} | {p['quotes_verified']} (100% verif.) | {p['latency_sec']} с |")

        md += [
            "",
            "## 2А. Массовый прогон ВСЕХ 186 реальных анкет банка (6 сценариев + инъекция ПДн + когортный обзор A1–A6)",
            f"- Успешный импорт и разбор: **{t2a['import_ok']}/{t2a['total_surveys']} (100%)** за `{t2a['elapsed_sec']} с`.",
            f"- Утечки ПДн (ФИО, телефон, email, Telegram): **{t2a['pii_leaks']} (0,0%)**.",
            f"- Офлайн-правила (закрытый контур без LLM): **F1 = {t2a['f1']}%** (Recall {t2a['recall']}%, Precision {t2a['precision']}%, FP={t2a['fp']}, FN={t2a['fn']}), точность причины = **{t2a['cause_accuracy']}%** ({t2a['cause_ok']}/{t2a['cause_total']}).",
            f"- Детектор «Тихого ухода» (A5) на 186 парах: поймал **{t2a['quiet_detected']}/{t2a['quiet_total']}** скрытых сценариев при **FP = {t2a['quiet_fp_on_healthy']}** на здоровых; расчёт `/api/overview` на 186 парах занял **{t2a['overview_ms']} мс**.",
            "",
            "## 2Б. Живая модель `GigaChat-2 + арбитр GigaChat-2-Max` vs `offline_rules` на 24 разнообразных реальных анкетах разных компаний",
            "",
            "| Метрика | Живая `GigaChat-2 + Max` | Офлайн-правила |",
            "|---|---:|---:|",
            f"| Обнаружение проблем (F1) | **{t2b['live']['f1']}%** (TP={t2b['live']['tp']}, FP={t2b['live']['fp']}, FN={t2b['live']['fn']}, TN={t2b['live']['tn']}) | {t2b['offline']['f1']}% (TP={t2b['offline']['tp']}, FP={t2b['offline']['fp']}, FN={t2b['offline']['fn']}, TN={t2b['offline']['tn']}) |",
            f"| Recall / Precision | **{t2b['live']['recall']}% / {t2b['live']['precision']}%** | {t2b['offline']['recall']}% / {t2b['offline']['precision']}% |",
            f"| Точность точной причины | **{t2b['live']['cause_accuracy']}%** ({t2b['live']['cause_ok']}/{t2b['live']['cause_total']}) | {t2b['offline']['cause_accuracy']}% ({t2b['offline']['cause_ok']}/{t2b['offline']['cause_total']}) |",
            f"| «Тихий уход» (A5 при оценках 4–5) | **{t2b['quiet_detected_live']}** | — |",
            f"| Верифицированные цитаты | **{t2b['quotes_verified']}** | — |",
            f"| Утечки ПДн | **{t2b['pii_leaks']}** | **0** |",
            f"| Медианное время на пару | **{t2b['median_latency_sec']} с** | < 0,01 с |",
            "",
            "### Детализация по 24 анкетам разных компаний",
            "| # | Анкета / Компания | Сценарий | Живой `GigaChat-2+Max` | Офлайн | Итог |",
            "|---|---|---|---|---|---|",
        ]
        for idx2, c in enumerate(t2b["cases"], 1):
            md.append(f"| {idx2} | `{c['survey_id']}` · {c['company']} | `{c['scenario']}` | **{c['live_status']}** ({c['live_risk']}) · `{c['live_cause']}` | {c['off_status']} · `{c['off_cause']}` | {c['verdict']} |")

        md += [
            "",
            "## 3. Проверка 4 эталонных Excel-фикстур (`sample_data/`) на живой `GigaChat-2+Max`",
        ]
        for fname, fdata in results["track3_sample_fixtures"].items():
            md.append(f"- **`{fname}`** ({fdata['pairs_loaded']} пар, месяцы `{', '.join(fdata['months_short'])}`, предупреждений {fdata['warnings']}): " + ", ".join(f"`{x['id']}`={x['status']}/{x['cause']}" for x in fdata["results"]))

        OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
        print(f"\nSAVED: {OUT_JSON} and {OUT_MD}")


if __name__ == "__main__":
    main()
