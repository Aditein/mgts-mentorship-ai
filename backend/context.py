"""Pure-function contextual and cohort analytics layer for MGTS internship overview.

Computes 6 deterministic contextual indicators (A1-A6) strictly as read-only
post-processing on cached PairRecords without mutating analysis.status or risk_score.
"""
from math import exp, lgamma, log
from statistics import mean, median
from time import perf_counter

from .features_code import calculate, has_submission, score, assess_months, questionnaire_mode, sync_latest_light, LIGHT_LABELS
from .llm_adapter import LABELS as CAUSE_LABELS

MIN_PHASE_N = 15
DEPT_MIN_N = 5
MENTOR_MIN_N = 3
EB_PRIOR_M = 10
SMALL_COHORT_N = 3
WAVE_MIN_N = 20

SESSION_CORE = {'янв', 'июн'}
SESSION_SOFT = {'дек', 'май'}
CALENDAR_PREFIXES = {'янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'}

CODE_AXES = [
    ('P1', 'Траектория'),
    ('P2', 'Перекос'),
    ('P3', 'Разрыв пары'),
    ('P4', 'Усыхание'),
    ('P5', 'Копипаст/речь'),
    ('P6', 'Дисциплина'),
]

SEMANTIC_AXES = [
    ('L1', 'Причина риска'),
    ('L2', 'Маскировка'),
    ('L3', 'Остывание'),
    ('L4', 'Слепая зона'),
    ('L5', 'Плато задач'),
    ('L6', 'Риск ухода'),
]

QUIET_FAMILIES = ('P4', 'P5', 'L1', 'L2', 'L3', 'L6')


def _ms(start: float) -> float:
    return round((perf_counter() - start) * 1000, 4)


def _month_prefix(label: str) -> str:
    txt = str(label or '').strip().lower()
    if len(txt) < 3:
        return ''
    pref = txt[:3]
    return pref if pref in CALENDAR_PREFIXES else ''


def _param_map(pair: dict) -> dict[str, dict]:
    return {p['id']: p for p in pair.get('analysis', {}).get('parameters', []) if isinstance(p, dict) and 'id' in p}


def _binom_tail(k: int, n: int, p0: float) -> float:
    """Exact one-sided binomial upper tail P(X >= k), X ~ Binom(n, p0), overflow-safe via log-gamma."""
    if n <= 0 or k <= 0:
        return 1.0
    if k > n:
        return 0.0
    if p0 <= 0.0:
        return 0.0
    if p0 >= 1.0:
        return 1.0
    log_p = log(p0)
    log_q = log(1.0 - p0)
    log_n_fact = lgamma(n + 1)
    total = 0.0
    for j in range(k, n + 1):
        lp = log_n_fact - lgamma(j + 1) - lgamma(n - j + 1) + j * log_p + (n - j) * log_q
        if lp > -745.0:
            total += exp(lp)
    return min(1.0, max(0.0, total))


def _first_active_index(pair: dict) -> int:
    months = pair.get('months') or []
    for m in months:
        if has_submission(m.get('i')) or has_submission(m.get('m')):
            return int(m.get('month_index', 0))
    return int(months[0].get('month_index', 0)) if months else 0


def _last_intern_month(pair: dict) -> dict | None:
    for m in reversed(pair.get('months') or []):
        if has_submission(m.get('i')):
            return m
    return None


def _compute_phases(pairs: list[dict]) -> tuple[dict[str, dict], dict[int, tuple[float, float, int]]]:
    """A1: Internship adaptation phase M1..M6 and robust cohort MAD z-score."""
    phase_scores: dict[int, list[float]] = {}
    raw_info: dict[str, dict] = {}
    for p in pairs:
        pid = p['id']
        first_idx = _first_active_index(p)
        last_m = _last_intern_month(p)
        if not last_m:
            raw_info[pid] = dict(phase=None, score=None, label='')
            continue
        phase = int(last_m.get('month_index', 0)) - first_idx + 1
        sc = score(last_m, 'i')
        raw_info[pid] = dict(phase=phase, score=sc, label=last_m.get('month_label', ''))
        if sc is not None:
            phase_scores.setdefault(phase, []).append(float(sc))

    phase_stats: dict[int, tuple[float, float, int]] = {}
    for ph, vals in phase_scores.items():
        if len(vals) >= MIN_PHASE_N:
            med = median(vals)
            mad = median([abs(v - med) for v in vals])
            spread = max(0.25, 1.4826 * mad)
            phase_stats[ph] = (med, spread, len(vals))

    out: dict[str, dict] = {}
    for pid, info in raw_info.items():
        ph = info['phase']
        sc = info['score']
        if ph is not None and sc is not None and ph in phase_stats:
            med, spread, n_ph = phase_stats[ph]
            z = round((sc - med) / spread, 2)
        else:
            z = None
            n_ph = len(phase_scores.get(ph, [])) if ph is not None else 0
        out[pid] = dict(
            phase=ph,
            z_phase=z,
            below_cohort=z is not None and z <= -2.0,
            phase_n=n_ph,
            last_label=info['label'],
        )
    return out, phase_stats


def _compute_departments(pairs: list[dict]) -> list[dict]:
    """A3: Department systemic risk check with Empirical Bayes shrinkage + Binomial + Holm-Bonferroni."""
    n_total = len(pairs)
    k_total = sum(1 for p in pairs if p['analysis']['status'] == 'risk')
    p0 = (k_total / n_total) if n_total else 0.0

    buckets: dict[str, list[dict]] = {}
    for p in pairs:
        dept = (p.get('dept') or '').strip() or 'Без отдела'
        buckets.setdefault(dept, []).append(p)

    rows = []
    eligible_idx = []
    for dept, group in buckets.items():
        n_d = len(group)
        k_d = sum(1 for p in group if p['analysis']['status'] == 'risk')
        w_d = sum(1 for p in group if p['analysis']['status'] == 'watch')
        ok_d = sum(1 for p in group if p['analysis']['status'] in ('ok', 'growth'))
        raw_rate = round(k_d / n_d, 4) if n_d else 0.0
        shrunk = round((k_d + EB_PRIOR_M * p0) / (n_d + EB_PRIOR_M), 4) if (n_d + EB_PRIOR_M) else 0.0

        i_scores = [p['analysis']['last_intern_score'] for p in group if p['analysis'].get('last_intern_score') is not None]
        m_scores = [p['analysis']['last_mentor_score'] for p in group if p['analysis'].get('last_mentor_score') is not None]

        # Shared cause among risky pairs (only if >=3 risky and >=60% share one non-'none' cause)
        shared_cause = None
        if k_d >= 3:
            cause_counts: dict[str, int] = {}
            for p in group:
                if p['analysis']['status'] == 'risk':
                    c = p['analysis'].get('cause') or 'none'
                    if c != 'none':
                        cause_counts[c] = cause_counts.get(c, 0) + 1
            if cause_counts:
                top_c, top_n = max(cause_counts.items(), key=lambda item: item[1])
                if top_n / k_d >= 0.6:
                    shared_cause = top_c

        known_dept = dept != 'Без отдела'
        p_raw = round(_binom_tail(k_d, n_d, p0), 4) if (known_dept and n_d >= DEPT_MIN_N) else None
        row = dict(
            dept=dept,
            n=n_d,
            risk=k_d,
            watch=w_d,
            ok=ok_d,
            raw_rate=raw_rate,
            shrunk_rate=shrunk,
            p_value=p_raw,
            p_holm=None,
            flag='insufficient_data' if (not known_dept or n_d < DEPT_MIN_N) else 'ok',
            small_cohort_mode=n_d < SMALL_COHORT_N,
            shared_cause=shared_cause,
            avg_intern=round(mean(i_scores), 2) if i_scores else None,
            avg_mentor=round(mean(m_scores), 2) if m_scores else None,
            pair_ids=[p['id'] for p in group],
        )
        if row['flag'] != 'insufficient_data' and p_raw is not None:
            eligible_idx.append(len(rows))
        rows.append(row)

    # Holm-Bonferroni correction across eligible departments
    m_tests = len(eligible_idx)
    if m_tests:
        ordered = sorted(eligible_idx, key=lambda idx: rows[idx]['p_value'])
        running_max = 0.0
        for rank, idx in enumerate(ordered):
            adj = min(1.0, (m_tests - rank) * rows[idx]['p_value'])
            running_max = max(running_max, adj)
            p_h = round(running_max, 4)
            rows[idx]['p_holm'] = p_h
            if rows[idx]['risk'] >= 3 and p_h <= 0.05 and (rows[idx]['shrunk_rate'] - p0) >= 0.10:
                rows[idx]['flag'] = 'watch'

    rows.sort(key=lambda r: (
        0 if r['flag'] == 'watch' else 1 if r['flag'] == 'ok' else 2,
        -r['shrunk_rate'],
        -r['n'],
        r['dept'],
    ))
    return rows


def _compute_mentors(pairs: list[dict]) -> list[dict]:
    """A4: Mentor load, scoring bias, and response silence (strictly requires load >= 3)."""
    buckets: dict[str, list[dict]] = {}
    for p in pairs:
        mid = (p.get('mentorId') or '').strip()
        if not mid or mid == '—':
            continue
        buckets.setdefault(mid, []).append(p)

    rows = []
    for mid, group in sorted(buckets.items()):
        load = len(group)
        if load < MENTOR_MIN_N:
            rows.append(dict(
                mentor_id=mid,
                load=load,
                bias=None,
                silence=None,
                problem_pairs=0,
                flag='insufficient_data',
                reason='Менее 3 пар у наставника — стиль наставника неотделим от конкретной пары.',
            ))
            continue

        diffs = []
        total_slots = 0
        mentor_missing = 0
        problem_pairs = 0
        for p in group:
            pmap = _param_map(p)
            a = p['analysis']
            if (pmap.get('P3', {}).get('status') in ('watch', 'risk')
                    or a.get('pair_alignment') in ('blind_spot', 'direct_conflict')
                    or a.get('cause') == 'no_feedback'):
                problem_pairs += 1
            for m in p.get('months') or []:
                has_i = has_submission(m.get('i'))
                has_m = has_submission(m.get('m'))
                if has_i or has_m:
                    total_slots += 1
                    if has_i and not has_m:
                        mentor_missing += 1
                si, sm = score(m, 'i'), score(m, 'm')
                if si is not None and sm is not None:
                    diffs.append(sm - si)

        silence = round(mentor_missing / total_slots, 3) if total_slots else 0.0
        bias = round(median(diffs), 2) if diffs else None
        flagged = problem_pairs >= 2 or silence >= 0.4
        rows.append(dict(
            mentor_id=mid,
            load=load,
            bias=bias,
            silence=silence,
            problem_pairs=problem_pairs,
            flag='watch' if flagged else 'ok',
            reason='Системные разрывы или пропуски у нескольких пар наставника.' if flagged else None,
        ))
    return rows


def _is_quiet_disengagement(pair: dict) -> tuple[bool, list[str]]:
    """A5: Strict quiet disengagement — high score (>=4.0), P1 ok/growth, >=2 independent text/signal families."""
    a = pair['analysis']
    last_s = a.get('last_intern_score')
    if last_s is None or last_s < 4.0:
        return False, []
    pmap = _param_map(pair)
    p1_st = pmap.get('P1', {}).get('status')
    if p1_st not in ('ok', 'growth'):
        return False, []
    hits = [fid for fid in QUIET_FAMILIES if pmap.get(fid, {}).get('status') in ('watch', 'risk')]
    return len(hits) >= 2, hits


def _prefix_history(pairs: list[dict], thresholds: dict) -> dict:
    """A6: Deterministic prefix-by-prefix history (zero future leakage) + Wave Detector."""
    slot_labels: dict[int, str] = {}
    for p in pairs:
        for m in p.get('months') or []:
            idx = int(m.get('month_index', 0))
            if m.get('month_label'):
                slot_labels[idx] = m['month_label']
            elif idx not in slot_labels:
                slot_labels[idx] = f'М{idx + 1}'

    slots = sorted(slot_labels.keys())
    months_short = [slot_labels[idx] for idx in slots]
    if not slots or not pairs:
        return dict(
            slots=slots,
            months_short=months_short,
            monthly_signals=[],
            waves=[],
            mid_code_rates={},
            spark_health=[],
            spark_risk=[],
            spark_avg_intern=[],
            spark_avg_mentor=[],
            spark_quiet_gap=[],
            spark_coverage=[],
            wave_map={},
        )

    fam_shares: dict[str, list[tuple[int, float, int, int, int, int]]] = {f'P{i}': [] for i in range(1, 7)}
    monthly_signals = []
    spark_health = []
    spark_risk = []
    spark_avg_intern = []
    spark_avg_mentor = []
    spark_quiet_gap = []
    spark_coverage = []

    mid_slot_pos = max(0, len(slots) // 2 - 1)
    mid_code_rates: dict[str, tuple[int, int]] = {f'P{i}': (0, 0) for i in range(1, 7)}

    for pos, slot_idx in enumerate(slots):
        label = slot_labels[slot_idx]
        fam_cnt = {f'P{i}': 0 for i in range(1, 7)}
        fam_valid = {f'P{i}': 0 for i in range(1, 7)}
        fam_depts: dict[str, set[str]] = {f'P{i}': set() for i in range(1, 7)}
        fam_short_hist = {f'P{i}': 0 for i in range(1, 7)}

        p4_p5_union = 0
        n_present = 0
        both_cnt = 0
        i_scores = []
        m_scores = []
        risk_proxy_cnt = 0
        healthy_proxy_cnt = 0
        quiet_gap_cnt = 0

        for p in pairs:
            prefix = [m for m in (p.get('months') or []) if int(m.get('month_index', 0)) <= slot_idx]
            cur = next((m for m in prefix if int(m.get('month_index', 0)) == slot_idx), None)
            if cur is None:
                continue
            n_present += 1
            hi = has_submission(cur.get('i'))
            hm = has_submission(cur.get('m'))
            if hi and hm:
                both_cnt += 1
            si, sm = score(cur, 'i'), score(cur, 'm')
            if si is not None:
                i_scores.append(float(si))
            if sm is not None:
                m_scores.append(float(sm))

            params = calculate(prefix, thresholds)
            pmap = {x['id']: x for x in params}
            dept_name = (p.get('dept') or '').strip() or 'Без отдела'

            prior_sub = sum(
                1 for m in prefix[:-1]
                if has_submission(m.get('i')) or has_submission(m.get('m'))
            )

            for pid_code in ('P1', 'P2', 'P3', 'P4', 'P5', 'P6'):
                st = pmap[pid_code]['status']
                if st != 'insufficient_data':
                    fam_valid[pid_code] += 1
                if st in ('watch', 'risk'):
                    fam_cnt[pid_code] += 1
                    fam_depts[pid_code].add(dept_name)
                    if prior_sub <= 1:
                        fam_short_hist[pid_code] += 1

            if pmap['P4']['status'] in ('watch', 'risk') or pmap['P5']['status'] in ('watch', 'risk'):
                p4_p5_union += 1

            core_statuses = [pmap[f'P{k}']['status'] for k in range(1, 6)]
            is_r = any(s == 'risk' for s in core_statuses) or sum(s in ('watch', 'risk') for s in core_statuses) >= 2
            if is_r:
                risk_proxy_cnt += 1
            elif si is None or si >= thresholds.get('low_score', 3.5):
                if not any(s in ('watch', 'risk') for s in core_statuses):
                    healthy_proxy_cnt += 1

            has_gap = si is not None and sm is not None and abs(si - sm) >= thresholds.get('gap_warn', 0.8)
            has_quiet_p = (
                si is not None and si >= 4.0
                and pmap['P1']['status'] in ('ok', 'growth', 'insufficient_data')
                and (pmap['P4']['status'] in ('watch', 'risk') or pmap['P5']['status'] in ('watch', 'risk'))
            )
            if has_gap or has_quiet_p:
                quiet_gap_cnt += 1

        if pos == mid_slot_pos:
            for pid_code in ('P1', 'P2', 'P3', 'P4', 'P5', 'P6'):
                mid_code_rates[pid_code] = (fam_cnt[pid_code], fam_valid[pid_code])

        for pid_code in ('P1', 'P2', 'P3', 'P4', 'P5', 'P6'):
            share = (fam_cnt[pid_code] / n_present) if n_present else 0.0
            fam_shares[pid_code].append((
                slot_idx,
                share,
                fam_cnt[pid_code],
                n_present,
                len(fam_depts[pid_code]),
                fam_short_hist[pid_code],
            ))

        pref = _month_prefix(label)
        monthly_signals.append(dict(
            month_index=slot_idx,
            month_label=label,
            total_pairs=n_present,
            p1=fam_cnt['P1'],
            p3=fam_cnt['P3'],
            p4_p5=p4_p5_union,
            p6=fam_cnt['P6'],
            coverage_pct=round(100.0 * both_cnt / n_present, 1) if n_present else None,
            session_month=pref in SESSION_CORE,
        ))

        spark_health.append(round(100.0 * healthy_proxy_cnt / n_present, 1) if n_present else None)
        spark_risk.append(float(risk_proxy_cnt))
        spark_avg_intern.append(round(mean(i_scores), 2) if i_scores else None)
        spark_avg_mentor.append(round(mean(m_scores), 2) if m_scores else None)
        spark_quiet_gap.append(float(quiet_gap_cnt))
        spark_coverage.append(round(100.0 * both_cnt / n_present, 1) if n_present else None)

    # Causal wave detection across months for each P-family (strictly zero future leakage)
    waves = []
    wave_map: dict[tuple[int, str], dict] = {}
    for pid_code, series in fam_shares.items():
        for pos, (slot_idx, share, cnt, n_pres, n_depts, short_cnt) in enumerate(series):
            if n_pres < WAVE_MIN_N or n_depts < 3 or cnt <= 0:
                continue
            is_short = (short_cnt / cnt) >= 0.5
            triggered = False
            if is_short and share >= 0.25:
                triggered = True
            elif pos >= 2:
                past = [item[1] for item in series[:pos]]
                base = median(past)
                mad = 1.4826 * median([abs(s - base) for s in past])
                if share >= max(0.25, base + 3.0 * max(mad, 0.03)):
                    triggered = True
            if triggered:
                lbl = slot_labels[slot_idx]
                if is_short:
                    msg = (
                        f'Системный всплеск {pid_code} в {lbl} ({cnt} из {n_pres} пар, {round(share * 100)}%): '
                        'артефакт короткой истории (база ≤1 точка), массовых действий HR не требует.'
                    )
                else:
                    msg = (
                        f'Синхронный сдвиг {pid_code} в {lbl} ({cnt} из {n_pres} пар в {n_depts} отделах): '
                        'проверьте общее событие месяца (сессия, отпуска, изменение анкеты).'
                    )
                w_item = dict(
                    month_index=slot_idx,
                    month_label=lbl,
                    family=pid_code,
                    count=cnt,
                    total=n_pres,
                    share=round(share, 3),
                    departments_affected=n_depts,
                    short_history=is_short,
                    message=msg,
                )
                waves.append(w_item)
                wave_map[(slot_idx, pid_code)] = w_item

    return dict(
        slots=slots,
        months_short=months_short,
        monthly_signals=monthly_signals,
        waves=waves,
        mid_code_rates=mid_code_rates,
        spark_health=spark_health,
        spark_risk=spark_risk,
        spark_avg_intern=spark_avg_intern,
        spark_avg_mentor=spark_avg_mentor,
        spark_quiet_gap=spark_quiet_gap,
        spark_coverage=spark_coverage,
        wave_map=wave_map,
    )


def _radar_axes_from_pairs(pairs: list[dict], axis_defs: list[tuple[str, str]], statuses=('watch', 'risk')) -> list[dict]:
    out = []
    for pid_code, label in axis_defs:
        valid = 0
        flagged = 0
        for p in pairs:
            st = _param_map(p).get(pid_code, {}).get('status')
            if st and st != 'insufficient_data':
                valid += 1
                if st in statuses:
                    flagged += 1
        pct = round(100.0 * flagged / valid, 1) if valid else None
        out.append(dict(key=pid_code, label=label, value=pct, count=flagged, total=valid))
    return out


def _aspect_radar(pairs: list[dict], months_short: list[str]) -> dict:
    """Honest Intern vs Mentor comparison radar: uses real subscores if present, else real monthly averages."""
    sub_intern: dict[str, list[float]] = {}
    sub_mentor: dict[str, list[float]] = {}
    sub_labels = {
        'tasks': 'Задачи', 'feedback': 'Обратная связь', 'team': 'Команда',
        'interest': 'Интерес', 'clarity': 'Понятность', 'autonomy': 'Самостоятельность',
        'progress': 'Прогресс', 'speed': 'Оперативность', 'communication': 'Коммуникация',
    }
    for p in pairs:
        for m in p.get('months') or []:
            for side, target in (('i', sub_intern), ('m', sub_mentor)):
                subs = (m.get(side) or {}).get('subscores') or {}
                for k, v in subs.items():
                    if v is not None:
                        target.setdefault(k, []).append(float(v))

    common_keys = [k for k in sub_intern if sub_intern[k]]
    if len(common_keys) >= 3:
        axes = []
        for k in common_keys[:6]:
            iv = round(mean(sub_intern[k]), 2) if sub_intern.get(k) else None
            mv = round(mean(sub_mentor[k]), 2) if sub_mentor.get(k) else None
            axes.append(dict(
                key=k,
                label=sub_labels.get(k, k.capitalize()),
                intern=iv,
                mentor=mv,
                count=len(sub_intern.get(k, [])),
            ))
        return dict(mode='subscores', title='Оценки по аспектам (1–5)', axes=axes)

    # Fallback: honest monthly Intern vs Mentor average scores (1-5)
    by_slot_i: dict[int, list[float]] = {}
    by_slot_m: dict[int, list[float]] = {}
    slot_lbl: dict[int, str] = {}
    for p in pairs:
        for m in p.get('months') or []:
            idx = int(m.get('month_index', 0))
            if m.get('month_label'):
                slot_lbl[idx] = m['month_label']
            si, sm = score(m, 'i'), score(m, 'm')
            if si is not None:
                by_slot_i.setdefault(idx, []).append(float(si))
            if sm is not None:
                by_slot_m.setdefault(idx, []).append(float(sm))
    slots = sorted(set(by_slot_i.keys()) | set(by_slot_m.keys()))[-6:]
    axes = []
    for idx in slots:
        iv = round(mean(by_slot_i[idx]), 2) if by_slot_i.get(idx) else None
        mv = round(mean(by_slot_m[idx]), 2) if by_slot_m.get(idx) else None
        axes.append(dict(
            key=f'M{idx + 1}',
            label=slot_lbl.get(idx, f'М{idx + 1}'),
            intern=iv,
            mentor=mv,
            count=max(len(by_slot_i.get(idx, [])), len(by_slot_m.get(idx, []))),
        ))
    return dict(mode='monthly_scores', title='Стажёры ↔ Наставники по месяцам (1–5)', axes=axes)


def _schema_fields(name: str) -> set[str]:
    """Fields declared by the response schema: new keys are emitted only when the schema allows them."""
    from . import schemas
    model = getattr(schemas, name, None)
    return set(getattr(model, 'model_fields', {}) or {})


def _program_traffic_light(pairs: list[dict], thresholds: dict) -> dict:
    """Traffic-light summary (green / yellow / red) for every checkpoint across all pairs."""
    months: dict[int, dict] = {}
    for p in pairs:
        analysis = p.get('analysis') or {}
        lights = analysis.get('monthly_traffic_light')
        if lights is None:
            history = p.get('months') or []
            lights = assess_months(history, thresholds)
            if not questionnaire_mode(history):
                sync_latest_light(lights, history, analysis.get('status'))
        for row in lights:
            idx = row['month_index']
            slot = months.setdefault(idx, dict(
                month_index=idx, month_label=row['label'], green=0, yellow=0, red=0, none=0,
                red_pair_ids=[], yellow_pair_ids=[]))
            slot[row['light']] += 1
            if row['light'] == 'red':
                slot['red_pair_ids'].append(p['id'])
            elif row['light'] == 'yellow':
                slot['yellow_pair_ids'].append(p['id'])
    rows = []
    for idx in sorted(months):
        slot = months[idx]
        slot['total'] = slot['green'] + slot['yellow'] + slot['red'] + slot['none']
        rows.append(slot)
    answered = [r for r in rows if r['green'] + r['yellow'] + r['red']]
    latest = answered[-1] if answered else None
    return dict(
        legend=dict(green=LIGHT_LABELS['green'], yellow=LIGHT_LABELS['yellow'], red=LIGHT_LABELS['red']),
        months=rows,
        latest_month_index=latest['month_index'] if latest else None,
        summary=(f'{latest["month_label"]}: {latest["green"]} — {LIGHT_LABELS["green"].lower()}, '
                 f'{latest["yellow"]} — {LIGHT_LABELS["yellow"].lower()}, {latest["red"]} — {LIGHT_LABELS["red"].lower()}.'
                 if latest else 'Нет данных по контрольным точкам.'),
    )


def build_overview(
    all_pairs: list[dict],
    thresholds: dict,
    dataset_source: str,
    engine_mode: str,
    model_name: str,
    dept_filter: str | None = None,
) -> dict:
    """Build complete read-only overview payload from cached pairs."""
    start = perf_counter()

    # Global cohort calculations always use the full cohort for fair baselines (A1, A3, A4, A6)
    all_depts = _compute_departments(all_pairs)
    all_mentors = _compute_mentors(all_pairs)
    dept_by_name = {d['dept']: d for d in all_depts}
    mentor_by_id = {m['mentor_id']: m for m in all_mentors}
    phase_map, _ = _compute_phases(all_pairs)

    # Filter view slice if user selected a specific department
    active_dept = (dept_filter or '').strip() or None
    if active_dept and active_dept != 'all':
        pairs = [p for p in all_pairs if ((p.get('dept') or '').strip() or 'Без отдела') == active_dept]
        if not pairs:
            active_dept = None
            pairs = all_pairs
    else:
        active_dept = None
        pairs = all_pairs

    hist = _prefix_history(pairs, thresholds)
    all_hist = hist if active_dept is None else _prefix_history(all_pairs, thresholds)

    n = len(pairs)
    risk_pairs = [p for p in pairs if p['analysis']['status'] == 'risk']
    watch_pairs = [p for p in pairs if p['analysis']['status'] == 'watch']
    ok_pairs = [p for p in pairs if p['analysis']['status'] == 'ok']
    growth_pairs = [p for p in pairs if p['analysis']['status'] == 'growth']
    healthy_cnt = len(ok_pairs) + len(growth_pairs)

    # Pair-level context map (A1-A6 + attribution)
    pair_context: dict[str, dict] = {}
    quiet_ids: list[str] = []
    blind_spot_ids: list[str] = []
    below_cohort_ids: list[str] = []
    coverage_issue_ids: list[str] = []

    for p in pairs:
        pid = p['id']
        a = p['analysis']
        pmap = _param_map(p)
        ph_info = phase_map.get(pid, dict(phase=None, z_phase=None, below_cohort=False, last_label=''))

        # A2 session context (only on confirmed calendar labels)
        last_pref = _month_prefix(ph_info.get('last_label', ''))
        is_session_core = last_pref in SESSION_CORE
        is_session_soft = last_pref in SESSION_SOFT
        session_flag = is_session_core or is_session_soft

        # Check if P4/P6 happened only during a session month
        session_note = None
        if is_session_core and (pmap.get('P4', {}).get('status') in ('watch', 'risk') or pmap.get('P6', {}).get('status') in ('watch', 'risk')):
            session_note = f'Месяц учебной сессии ({ph_info.get("last_label")}) — проверьте учебную нагрузку'
        elif is_session_core:
            session_note = f'Период сессии ({ph_info.get("last_label")})'

        quiet_flag, quiet_hits = _is_quiet_disengagement(p)
        if quiet_flag:
            quiet_ids.append(pid)

        # Blind spot / pair gap (respecting Astra's guard: ignore L4 when insufficient_data)
        l4_st = pmap.get('L4', {}).get('status')
        p3_st = pmap.get('P3', {}).get('status')
        has_pair_gap = (
            p3_st in ('watch', 'risk')
            or (l4_st in ('watch', 'risk') and a.get('pair_alignment') in ('blind_spot', 'direct_conflict'))
        )
        if has_pair_gap:
            blind_spot_ids.append(pid)

        if ph_info.get('below_cohort'):
            below_cohort_ids.append(pid)

        comp = a.get('completeness') or {}
        if (comp.get('intern_only', 0) + comp.get('mentor_only', 0) + comp.get('none', 0)) > 0:
            coverage_issue_ids.append(pid)

        # Attribution level (system_month > department > mentor > pair > ok)
        dept_name = (p.get('dept') or '').strip() or 'Без отдела'
        dept_row = dept_by_name.get(dept_name)
        mentor_row = mentor_by_id.get((p.get('mentorId') or '').strip())

        last_slot = max((int(m.get('month_index', 0)) for m in (p.get('months') or [])), default=-1)
        hit_wave = any(
            (last_slot, fid) in all_hist['wave_map'] and pmap.get(fid, {}).get('status') in ('watch', 'risk')
            for fid in ('P1', 'P2', 'P3', 'P4', 'P5', 'P6')
        )

        if a['status'] in ('ok', 'growth') and not quiet_flag:
            level = 'ok'
            level_label = 'В норме'
        elif hit_wave and a['status'] == 'watch':
            level = 'system_month'
            level_label = 'Системный месяц'
        elif dept_row and dept_row['flag'] == 'watch':
            level = 'department'
            level_label = 'Уровень отдела'
        elif mentor_row and mentor_row['flag'] == 'watch':
            level = 'mentor'
            level_label = 'Уровень наставника'
        else:
            level = 'pair'
            level_label = 'Уровень пары'

        notes_parts = []
        if ph_info['phase'] is not None:
            ph_txt = f'Фаза М{ph_info["phase"]}'
            if ph_info['z_phase'] is not None:
                ph_txt += f' (z={ph_info["z_phase"]:+.1f} к когорте)'
            notes_parts.append(ph_txt)
        if quiet_flag:
            notes_parts.append('тихий уход: оценка ≥4 при сигналах ' + '+'.join(quiet_hits))
        if dept_row:
            if dept_row['flag'] == 'watch':
                notes_parts.append(f'системный фон отдела ({dept_row["risk"]}/{dept_row["n"]})')
            elif dept_row['flag'] == 'ok':
                notes_parts.append('фон отдела в норме')
            else:
                notes_parts.append('отдел: мало данных (n<5)')
        if mentor_row and mentor_row['flag'] == 'watch':
            notes_parts.append(f'нагрузка наставника ({mentor_row["load"]} пар)')
        if session_note:
            notes_parts.append(session_note)

        pair_context[pid] = dict(
            phase=ph_info['phase'],
            z_phase=ph_info['z_phase'],
            below_cohort=bool(ph_info['below_cohort']),
            session_flag=session_flag,
            quiet_disengagement=quiet_flag,
            quiet_signals=quiet_hits,
            level=level,
            level_label=level_label,
            note=' · '.join(notes_parts) if notes_parts else 'Индивидуальный контекст пары',
        )

    # Total completeness coverage across visible pairs
    tot_both = sum((p['analysis'].get('completeness') or {}).get('both', 0) for p in pairs)
    tot_slots = sum(
        sum((p['analysis'].get('completeness') or {}).values())
        for p in pairs
    )
    cov_pct = round(100.0 * tot_both / tot_slots, 1) if tot_slots else None

    i_last_vals = [p['analysis']['last_intern_score'] for p in pairs if p['analysis'].get('last_intern_score') is not None]
    m_last_vals = [p['analysis']['last_mentor_score'] for p in pairs if p['analysis'].get('last_mentor_score') is not None]
    avg_i = round(mean(i_last_vals), 2) if i_last_vals else None
    avg_m = round(mean(m_last_vals), 2) if m_last_vals else None

    leads = [p['analysis']['lead_time_months'] for p in pairs if p['analysis'].get('lead_time_months') is not None]
    avg_lead = round(mean(leads), 1) if leads else None

    # 4 calm executive KPIs with sparklines (matching Screenshot #2 + Astra/Opus honesty)
    health_pct = round(100.0 * healthy_cnt / n, 1) if n else None
    kpis = [
        dict(
            key='health',
            label='Здоровый контур',
            value=health_pct,
            display=f'{round(health_pct)}%' if health_pct is not None else '—',
            unit='%',
            tone='ok' if (health_pct or 0) >= 60 else 'warn',
            badge=f'{healthy_cnt} из {n}' if n else '0',
            sub=f'Рост: {len(growth_pairs)} · Норма: {len(ok_pairs)} · покрытие {cov_pct:g}%' if cov_pct is not None else f'Рост: {len(growth_pairs)} · Норма: {len(ok_pairs)}',
            spark=hist['spark_health'],
            filter_key='norm',
        ),
        dict(
            key='risk',
            label='Выявленные риски',
            value=float(len(risk_pairs)),
            display=str(len(risk_pairs)),
            unit='пар',
            tone='risk' if len(risk_pairs) > 0 else 'ok',
            badge=f'Наблюдение: {len(watch_pairs)}',
            sub=(f'Опережение текста: +{avg_lead:g} мес. (n={len(leads)})' if avg_lead is not None else f'Из {n} пар · требуется 1-на-1'),
            spark=hist['spark_risk'],
            filter_key='risk',
        ),
        dict(
            key='feedback',
            label='Средняя оценка',
            value=avg_i,
            display=(f'{avg_i:.2f}'.replace('.', ',') if avg_i is not None else '—'),
            unit='из 5',
            tone='accent',
            badge=(f'Наставники: {avg_m:.2f}'.replace('.', ',') if avg_m is not None else 'Наставники: —'),
            sub=f'По {len(i_last_vals)} анкетам стажёров · шкала 1–5',
            spark=hist['spark_avg_intern'],
            filter_key='all',
        ),
        dict(
            key='quiet',
            label='«Тихий уход»',
            value=float(len(quiet_ids)),
            display=str(len(quiet_ids)),
            unit='пар',
            tone='warn' if (len(quiet_ids) > 0 or len(blind_spot_ids) > 0) else 'ok',
            badge=f'Разрывы пары: {len(blind_spot_ids)}',
            sub='Оценка ≥ 4,0 при ≥2 скрытых сигналах' + (' · офлайн' if engine_mode == 'offline_rules' else ''),
            spark=hist['spark_quiet_gap'],
            filter_key='quiet',
        ),
    ]

    # Radar 1: Code Signals P1-P6 (current vs mid-program or vs program avg if dept selected)
    code_cur = _radar_axes_from_pairs(pairs, CODE_AXES, ('watch', 'risk'))
    if active_dept:
        other_pairs = [p for p in all_pairs if ((p.get('dept') or '').strip() or 'Без отдела') != active_dept]
        code_base = _radar_axes_from_pairs(other_pairs or all_pairs, CODE_AXES, ('watch', 'risk'))
        code_cur_label = f'Отдел: {active_dept} (n={n})'
        code_base_label = 'Остальная программа'
    else:
        mid_lbl = hist['months_short'][max(0, len(hist['months_short']) // 2 - 1)] if hist['months_short'] else 'Середина'
        code_base = []
        for pid_code, label in CODE_AXES:
            c_m, v_m = hist['mid_code_rates'].get(pid_code, (0, 0))
            code_base.append(dict(key=pid_code, label=label, value=round(100.0 * c_m / v_m, 1) if v_m else None, count=c_m, total=v_m))
        code_cur_label = 'Текущий срез (watch + risk)'
        code_base_label = f'Середина программы ({mid_lbl})'

    # Radar 2: Semantic Signals L1-L6 (all signals watch+risk vs critical risk only, or dept vs program)
    sem_cur = _radar_axes_from_pairs(pairs, SEMANTIC_AXES, ('watch', 'risk'))
    if active_dept:
        other_pairs = [p for p in all_pairs if ((p.get('dept') or '').strip() or 'Без отдела') != active_dept]
        sem_base = _radar_axes_from_pairs(other_pairs or all_pairs, SEMANTIC_AXES, ('watch', 'risk'))
        sem_cur_label = f'Отдел: {active_dept}'
        sem_base_label = 'Остальная программа'
    else:
        sem_base = _radar_axes_from_pairs(pairs, SEMANTIC_AXES, ('risk',))
        sem_cur_label = 'Все сигналы (наблюдение + риск)'
        sem_base_label = 'Критичный уровень (риск)'

    # Cause breakdown on current slice (honest: no fake historical back-painting!)
    cause_order = ['overload_burnout', 'overqualified_boredom', 'no_feedback', 'skill_gap', 'none']
    cause_breakdown = []
    for c_key in cause_order:
        r_ids = [p['id'] for p in risk_pairs if (p['analysis'].get('cause') or 'none') == c_key]
        w_ids = [p['id'] for p in watch_pairs if (p['analysis'].get('cause') or 'none') == c_key]
        if c_key == 'none' and not r_ids and not w_ids:
            continue
        lbl = 'Прочие сигналы кода' if c_key == 'none' else CAUSE_LABELS.get(c_key, c_key)
        cause_breakdown.append(dict(
            key=c_key,
            label=lbl,
            risk=len(r_ids),
            watch=len(w_ids),
            total=len(r_ids) + len(w_ids),
            pair_ids=r_ids + w_ids,
        ))

    # Focus Groups (right top card from Screenshot #2, 1-click drill-down to concrete pairs)
    focus_groups = []
    if quiet_ids:
        focus_groups.append(dict(
            key='quiet',
            title='«Тихий уход» при оценках 4–5',
            count=len(quiet_ids),
            why='Высокий балл, но ≥2 скрытых сигнала в тексте/поведении — классические отчёты это не видят.',
            level='pair',
            pair_ids=quiet_ids,
        ))
    if blind_spot_ids:
        focus_groups.append(dict(
            key='blind_spot',
            title='Слепые зоны и разрыв в паре',
            count=len(blind_spot_ids),
            why='Стажёр и наставник по-разному оценивают прогресс (P3/L4) — нужна сверка ожиданий.',
            level='pair',
            pair_ids=blind_spot_ids,
        ))
    if below_cohort_ids:
        focus_groups.append(dict(
            key='below_cohort',
            title='Ниже когорты по фазе адаптации',
            count=len(below_cohort_ids),
            why='Оценка значимо ниже медианы сверстников в той же фазе (z ≤ −2,0 по MAD).',
            level='pair',
            pair_ids=below_cohort_ids,
        ))
    else:
        # On small slices (e.g. demo5 where n<15), surface top root cause cluster
        top_causes = [c for c in cause_breakdown if c['key'] != 'none' and c['total'] > 0]
        top_causes.sort(key=lambda x: (-x['risk'], -x['total']))
        if top_causes:
            tc = top_causes[0]
            focus_groups.append(dict(
                key='cause:' + tc['key'],
                title=f'Ключевая причина: {tc["label"]}',
                count=tc['total'],
                why=f'Риск: {tc["risk"]}, наблюдение: {tc["watch"]} — приоритет для адресных 1-на-1.',
                level='pair',
                pair_ids=tc['pair_ids'],
            ))
    if coverage_issue_ids and len(focus_groups) < 4:
        focus_groups.append(dict(
            key='coverage',
            title='Неполные анкеты (пропуски сторон)',
            count=len(coverage_issue_ids),
            why='В одном или нескольких месяцах отсутствует анкета стажёра или наставника.',
            level='system_month',
            pair_ids=coverage_issue_ids,
        ))

    # Systemic department & mentor check summary + Program Recommendations (right bottom card from Screenshot #2)
    flagged_depts = [d for d in all_depts if d['flag'] == 'watch']
    flagged_mentors = [m for m in all_mentors if m['flag'] == 'watch']
    min_dept_p = min((d['p_value'] for d in all_depts if d['p_value'] is not None), default=None)

    recommendations = []
    if quiet_ids:
        recommendations.append(dict(
            key='rec_quiet',
            title='Провести мягкие 1-на-1 по «тихому уходу»',
            detail=f'Проверить {len(quiet_ids)} пар с оценками ≥ 4,0 и текстовыми сигналами — до падения оценок.',
            action_label=f'Открыть ({len(quiet_ids)})',
            filter_key='quiet',
            pair_ids=quiet_ids,
        ))
    if blind_spot_ids:
        recommendations.append(dict(
            key='rec_gap',
            title='Сверить ожидания стажёров и наставников',
            detail=f'В {len(blind_spot_ids)} парах выявлен разрыв восприятия (P3/L4) — провести совместный разбор задач.',
            action_label=f'Открыть ({len(blind_spot_ids)})',
            filter_key='blind_spot',
            pair_ids=blind_spot_ids,
        ))
    if flagged_depts:
        fd = flagged_depts[0]
        recommendations.append(dict(
            key='rec_dept',
            title=f'Обсудить системный фон в отделе «{fd["dept"]}»',
            detail=f'Риск у {fd["risk"]} из {fd["n"]} пар (p={fd["p_holm"]:.2f} по Холму) — начните с руководителя отдела.',
            action_label=f'Пары отдела ({fd["n"]})',
            filter_key='dept:' + fd['dept'],
            pair_ids=fd['pair_ids'],
        ))
    elif flagged_mentors:
        fm = flagged_mentors[0]
        recommendations.append(dict(
            key='rec_mentor',
            title=f'Проверить нагрузку наставника {fm["mentor_id"]}',
            detail=f'{fm["load"]} пар в ведении, проблемных: {fm["problem_pairs"]} — обсудите поддержку наставника.',
            action_label='К парам риска',
            filter_key='risk',
            pair_ids=[p['id'] for p in risk_pairs],
        ))
    elif min_dept_p is None:
        recommendations.append(dict(
            key='rec_system',
            title='Малая выборка: смотрите светофор каждой пары',
            detail=f'Для статистического теста нужно не менее {DEPT_MIN_N} пар с указанным отделом. '
                   f'Сфокусируйтесь на {len(risk_pairs)} парах риска и истории эпизодов.',
            action_label=f'Пары риска ({len(risk_pairs)})',
            filter_key='risk',
            pair_ids=[p['id'] for p in risk_pairs],
        ))
    else:
        p_note = f' (мин. p={min_dept_p:.2f} по биномиальному тесту)'
        recommendations.append(dict(
            key='rec_system',
            title='Системных провалов отделов не выявлено',
            detail=f'Отклонения отделов в пределах случайного разброса{p_note}. Сфокусируйте 1-на-1 на {len(risk_pairs)} парах риска.',
            action_label=f'Пары риска ({len(risk_pairs)})',
            filter_key='risk',
            pair_ids=[p['id'] for p in risk_pairs],
        ))

    # Calm 1-line executive headline for regular HR
    parts = [f'В здоровом контуре {healthy_cnt} из {n} пар ({round(health_pct)}%).' if health_pct is not None else 'Нет данных для расчёта.']
    if risk_pairs:
        parts.append(f'{len(risk_pairs)} в зоне риска' + (f', из них {len(quiet_ids)} — скрытый «тихий уход» при оценках ≥4.' if quiet_ids else '.'))
    if flagged_depts:
        parts.append(f'Системный сигнал отдела: {", ".join(d["dept"] for d in flagged_depts)}.')
    elif min_dept_p is not None:
        parts.append('Системных провалов отделов нет.')
    if all_hist['waves']:
        w0 = all_hist['waves'][0]
        parts.append(f'В {w0["month_label"]} распознана техническая волна {w0["family"]} (без массового обзвона).' if w0['short_history'] else f'В {w0["month_label"]} отмечена общая волна {w0["family"]}.')

    mentor_summary = dict(
        total_mentors=len(all_mentors),
        eligible_mentors=sum(1 for m in all_mentors if m['flag'] != 'insufficient_data'),
        flagged_mentors=len(flagged_mentors),
        max_load=max((m['load'] for m in all_mentors), default=0),
        note=(
            'У каждого наставника <3 пар — профиль наставника активируется в пилоте (HRIS / Коралл).'
            if not any(m['flag'] != 'insufficient_data' for m in all_mentors)
            else f'Оценено наставников (≥3 пары): {sum(1 for m in all_mentors if m["flag"] != "insufficient_data")}, с флагом: {len(flagged_mentors)}.'
        ),
    )

    extra = {}
    overview_fields = _schema_fields('OverviewResponse')
    if 'program_traffic_light' in overview_fields:
        extra['program_traffic_light'] = _program_traffic_light(pairs, thresholds)
    if 'small_cohort_mode' in overview_fields:
        extra['small_cohort_mode'] = n < SMALL_COHORT_N or all(d['small_cohort_mode'] for d in all_depts)
    if 'small_cohort_mode' not in _schema_fields('DeptContext'):
        all_depts_out = [{k: v for k, v in d.items() if k != 'small_cohort_mode'} for d in all_depts]
    else:
        all_depts_out = all_depts

    return dict(
        **extra,
        dataset_source=dataset_source,
        engine_mode=engine_mode,
        model_name=model_name,
        total_pairs=n,
        active_dept=active_dept,
        months_short=hist['months_short'],
        headline=' '.join(parts),
        kpis=kpis,
        radar_code=dict(
            title='Профиль сигналов анкет (P1–P6)',
            subtitle='Доля пар с флагом наблюдения/риска, %',
            current_label=code_cur_label,
            baseline_label=code_base_label,
            current=code_cur,
            baseline=code_base,
        ),
        radar_semantic=dict(
            title='Смысловой профиль текстов (L1–L6)',
            subtitle='Режим: ' + ('офлайн-правила (предварительно)' if engine_mode == 'offline_rules' else model_name),
            current_label=sem_cur_label,
            baseline_label=sem_base_label,
            current=sem_cur,
            baseline=sem_base,
        ),
        radar_aspects=_aspect_radar(pairs, hist['months_short']),
        monthly_signals=hist['monthly_signals'],
        cause_breakdown=cause_breakdown,
        waves=all_hist['waves'],
        departments=all_depts_out,
        mentor_summary=mentor_summary,
        focus_groups=focus_groups[:4],
        recommendations=recommendations[:3],
        pair_context=pair_context,
        processing_ms=_ms(start),
    )
