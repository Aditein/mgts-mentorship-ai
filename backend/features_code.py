import re
from datetime import datetime, timedelta, timezone
from statistics import mean, median, pstdev, linear_regression

TITLES = [
    'Траектория оценок и «качели»', 'Перекос внутри одной анкеты', '«Эффект ножниц» в паре',
    'Личное усыхание текста и пустые ответы у обоих', '«Копипаст»-отписки и сдвиг речи «мы → я»',
    'Дисциплина сдачи и пропуски анкет', 'Точная причина проблемы',
    'Скрытый негатив, сарказм и вежливая маскировка', 'Живая тональность текста по месяцам',
    'Конфликт картин мира в паре по смыслу', 'Конкретика и рост сложности задач',
    'Намерение остаться или уйти и шаг для HR'
]
SIDES = {'i':'Стажёр','m':'Наставник'}
MISSING = 'Нет поля в выгрузке'


def parameter(pid, status, value, summary, action='Обсудить на плановой встрече.', **extra):
    k = int(pid[1:])-1
    return dict(id=pid, layer='code' if pid[0]=='P' else 'llm',
                title=TITLES[k if pid[0]=='P' else k+6], status=status, value_text=value,
                summary=summary, quote=None, quote_role=None, quote_verified=True, hr_action=action,
                **extra)


def insufficient(pid, explanation=MISSING):
    return parameter(pid,'insufficient_data','Недостаточно данных',explanation,
                     'Уточнить состав и период выгрузки.', reason=MISSING)


def score(month, side):
    return (month.get(side) or {}).get('s')


def has_submission(entry):
    return entry is not None and (entry.get('s') is not None or bool((entry.get('t') or '').strip()))


def trajectory(months, thresholds):
    last = next((k for k in reversed(range(len(months))) if score(months[k],'i') is not None), -1)
    months = months[:last+1]
    series = [score(m,'i') for m in months]
    if not series or series[-1] is None or sum(v is not None for v in series)<2:
        return insufficient('P1','Для траектории нужны текущая и более ранняя оценки.')
    values = [v for v in series if v is not None]
    deltas = [round(b-a,3) if None not in (a,b) else None for a,b in zip(series,series[1:])]
    streak = 0
    for d in reversed(deltas):
        if d is None or d >= 0:
            break
        streak += 1
    flips = sum(a*b<0 for a,b in zip(deltas,deltas[1:]) if a is not None and b is not None)
    amplitude = round(max(values)-min(values),2)
    drop = round(max(values)-values[-1],2)
    accel = deltas[-1]-deltas[-2] if len(deltas)>=2 and None not in deltas[-2:] else None
    swing = flips>=3 and amplitude>=1.2
    if swing or drop>=thresholds['decline_drop'] and (streak>=2 or drop>=1):
        status = 'risk'
    elif (drop>=thresholds['decline_drop'] or values[-1]<=thresholds['low_score']
          or accel is not None and accel<=-.25 and streak>=2):
        status = 'watch'
    elif values[-1]-values[0]>=.4:
        status = 'growth'
    else:
        status = 'ok'
    acc_text = f'{accel:+.2f}' if accel is not None else 'нет соседних оценок'
    return parameter('P1',status,f'{months[-1]["month_label"]}: {values[0]:g} → {values[-1]:g}; спад от пика {drop:g}',
                     f'Серия спада: {streak} мес. Ускорение: {acc_text}. Смены знака: {flips}, амплитуда {amplitude:g}.',
                     'Сверить с участником, что изменилось после пика оценок.')


def imbalance(months):
    if not months:
        return insufficient('P2')
    candidates = []
    for side in SIDES:
        entry = months[-1][side] or {}
        aspects = entry.get('subscores') or {}
        if len(aspects)<2:
            continue
        weakest = min(aspects,key=aspects.get)
        values = list(aspects.values())
        low, avg, std = min(values), mean(values), pstdev(values)
        high_overall = (entry.get('s') or avg)>=3.8 or avg>=3.8
        severity = 2 if low<=2.5 and high_overall else int(std>=1.2 or max(values)-low>=1.2)
        if len(values)>=5:
            # Full questionnaire: one failing item among otherwise high answers is a point issue (attention),
            # a mild 2-point spread without items <=2.5 is just a profile, not a skew.
            failing = sum(v<=2.5 for v in values)
            spread = max(values)-low
            severity = (2 if failing>=2 and high_overall else 1 if failing>=1 or spread>=3 or std>=1.5 else 0)
        candidates.append((severity,std,side,weakest,low,avg))
    if not candidates:
        return insufficient('P2')
    severity,std,side,aspect,low,avg = max(candidates)
    return parameter('P2',['ok','watch','risk'][severity],f'{SIDES[side]} · {aspect}: {low:g}',
                     f'Минимум {low:g}, среднее по вопросам {avg:.2f}, стандартное отклонение {std:.2f}.',
                     f'Попросить привести пример по аспекту «{aspect}».')


def scissors(months, thresholds):
    last = next((k for k in reversed(range(len(months))) if None not in
                 (score(months[k],'i'),score(months[k],'m'))), -1)
    months = months[:last+1]
    if not months:
        return insufficient('P3','Нужны оценки обеих сторон за один месяц.')
    gap = round(score(months[-1],'i')-score(months[-1],'m'),3)
    points = [(m['month_index'],score(m,'i'),score(m,'m')) for m in months[-4:]
              if None not in (score(m,'i'),score(m,'m'))]
    slopes = [linear_regression([p[0] for p in points],[p[j] for p in points]).slope
              for j in (1,2)] if len(points)>=3 else []
    divergence = bool(slopes and ((slopes[1]-slopes[0]>=.12 and gap<=0 and slopes[0]<-.05)
                           or (slopes[0]-slopes[1]>=.12 and gap>=0 and slopes[1]<-.05)))
    status = ('risk' if abs(gap)>=thresholds['gap_risk'] else
              'watch' if abs(gap)>=thresholds['gap_warn'] or divergence else 'ok')
    trend = (f'Наклоны за {len(points)} мес.: стажёр {slopes[0]:+.2f}, наставник {slopes[1]:+.2f}.'
             if slopes else 'Для сравнения наклонов нужны три совместные оценки.')
    return parameter('P3',status,f'{months[-1]["month_label"]}: разрыв {gap:+.2f}',trend,'Отдельно сверить ожидания стажёра и наставника.')


def drying(months, thresholds):
    evidence, level = [], 0
    for side,name in SIDES.items():
        if not months or not has_submission(months[-1][side]):
            continue
        lengths = [len(m[side]['t'].strip()) if has_submission(m[side]) else None for m in months]
        baseline = [n for n in lengths[:-1] if n is not None]
        empty = 0
        for length in reversed(lengths):
            if length != 0:
                break
            empty += 1
        if not baseline:
            continue
        typical = median(baseline)
        had_text = any(n > 0 for n in baseline)
        drop = max(0,100*(1-lengths[-1]/typical)) if typical else 0
        # A change of a few characters is immaterial for habitually brief respondents.
        shrunk = had_text and typical-lengths[-1]>=12 and drop>=thresholds['dry_drop_pct']
        severe_shrink = typical>=30 and drop>=80
        if had_text:
            level = max(level,2 if empty>=2 or severe_shrink else int(shrunk or empty>0))
        evidence.append(f'{name}: {lengths[-1]} зн., личная медиана {typical:g}, сокращение {drop:.0f}%, пустых подряд {empty}')
    if not evidence:
        return insufficient('P4')
    return parameter('P4',['ok','watch','risk'][level],' · '.join(evidence),
                     'Текущая длина сопоставлена с предыдущими ответами того же человека.',
                     'Уточнить лично, удобно ли давать развёрнутую обратную связь.')


def wording(months):
    comparisons = []
    shift = []
    benign = 0
    def grams(t):
        return {t[n:n+3] for n in range(len(t)-2)} or {t}
    for side,name in SIDES.items():
        texts = [re.sub(r'\s+',' ',strip_headers((m[side] or {}).get('t','')).lower()).strip() for m in months]
        marks = [(m[side] or {}).get('s') for m in months]
        count = len(texts)
        index_pairs = (list(zip(range(count-3,count-1),range(count-2,count))) if count>=3
                       else list(zip(range(count),range(1,count))))
        # Substantive multi-word repetition check (ignores brief mentor replies like "Хорошо.")
        for ia,ib in index_pairs:
            a,b = texts[ia],texts[ib]
            if not a or not b:
                continue
            if all(x is not None and x>=4.5 for x in (marks[ia],marks[ib])):
                # Routine "no difficulties" boilerplate at top scores is a normal positive absence of issues.
                core_a,core_b = remove_no_problem(a),remove_no_problem(b)
                if len(core_a.split())<3 or len(core_b.split())<3:
                    benign += int(a!=core_a or b!=core_b)
                    continue
                a,b = core_a,core_b
            if len(a)>=18 and len(b)>=18 and len(a.split())>=3 and len(b.split())>=3:
                ga,gb = grams(a),grams(b)
                comparisons.append((len(ga & gb)/len(ga | gb),name))
        # Also catch intern repeating identical 1-2 word stub ("Да."/"Норм.") for 3+ consecutive months
        if side=='i' and len(texts)>=3 and all(texts[-3:]) and not all(
                x is not None and x>=4.5 and is_no_problem(t) for x,t in zip(marks[-3:],texts[-3:])):
            s1 = len(grams(texts[-3]) & grams(texts[-2]))/len(grams(texts[-3]) | grams(texts[-2]))
            s2 = len(grams(texts[-2]) & grams(texts[-1]))/len(grams(texts[-2]) | grams(texts[-1]))
            if s1>=.9 and s2>=.9:
                comparisons.append((min(s1,s2),name))
        def counts(t):
            we = len(re.findall(r'\b(?:мы|нам|нас|нами|наш\w*)\b',t))
            me = len(re.findall(r'\b(?:я|мне|меня|мой|мо[яиёе]|мной|моим\w*)\b',t))
            return we,me
        # Compare aggregated pronoun balance in early baseline vs recent window with min volume guard (>=2 each)
        if len(texts)>=2:
            split = 1 if len(texts)==2 else max(1,len(texts)-2)
            b_we = sum(counts(t)[0] for t in texts[:split])
            b_me = sum(counts(t)[1] for t in texts[:split])
            r_we = sum(counts(t)[0] for t in texts[split:])
            r_me = sum(counts(t)[1] for t in texts[split:])
            if b_we+b_me>=2 and r_we+r_me>=2:
                b_share = b_we/(b_we+b_me)
                r_share = r_we/(r_we+r_me)
                if b_share-r_share>=.45 and r_me>=2:
                    shift.append(name)
    streak_note = straight_lining_note(months)
    if not comparisons and not shift:
        has_any = any((m[s] or {}).get('t','').strip() for m in months for s in SIDES)
        if not has_any:
            return insufficient('P5')
        if benign:
            return parameter('P5','ok','Штатное отсутствие жалоб при высоких оценках · не копипаст',
                             'Повторы касаются фраз «сложностей не было / ничего не мешает» при оценках 4,5–5: это нормальный '
                             'позитивный ответ, а не отписка.'+streak_note,
                             'Попросить описать личный вклад в последнюю совместную задачу.')
        return parameter('P5','ok','Повторы не выявлены · лаконичные ответы',
                         'Сдвиг «мы → я»: не обнаружен.'+streak_note,
                         'Попросить описать личный вклад в последнюю совместную задачу.')
    sim,name = max(comparisons,default=(0,''))
    return parameter('P5','watch' if sim>=.75 or shift else 'ok',f'Сходство {sim:.0%} · {name}' if comparisons else 'Повторы не выявлены',
                     'Сдвиг «мы → я»: '+(', '.join(shift) or 'не обнаружен')+'.'+streak_note,
                     'Попросить описать личный вклад в последнюю совместную задачу.')


def completeness(months):
    counts = dict(both=0, intern_only=0, mentor_only=0, none=0)
    for m in months:
        counts[{(True,True):'both',(True,False):'intern_only',(False,True):'mentor_only',
                (False,False):'none'}[has_submission(m['i']),has_submission(m['m'])]]+=1
    return counts


def discipline(months):
    counts = completeness(months)
    if not months:
        return insufficient('P6')
    late, dated, lag_rise, delay_count = 0,0,0,0
    for side in SIDES:
        lags = []
        for m in months:
            entry = m[side] or {}
            if not entry.get('submitted_at'):
                continue
            submitted = datetime.fromisoformat(str(entry['submitted_at']))
            local_tz = timezone(timedelta(hours=3))
            local = submitted.astimezone(local_tz) if submitted.tzinfo else submitted.replace(tzinfo=local_tz)
            dated += 1
            late += local.hour>=21 or local.weekday()>=5 or local.hour<6
            if entry.get('survey_open_at'):
                opened = datetime.fromisoformat(str(entry['survey_open_at']))
                opened = opened if opened.tzinfo else opened.replace(tzinfo=local_tz)
                lags.append((local-opened).total_seconds()/86400)
                delay_count += 1
        if len(lags)>=2 and lags[-1]>lags[-2] and (len(lags)==2 or lags[-2]>lags[-3]):
            lag_rise = max(lag_rise,lags[-1]-median(lags[:-1]))
    missing = len(months)-counts['both']
    status = 'risk' if counts['none']>=2 else 'watch' if missing or lag_rise>=2 or dated and late/dated>=.65 else 'ok'
    detail = (f'Ночных или выходных сдач: {late} из {dated}. ' if dated else 'Нет дат отправки. ')
    detail += (f'Максимальный рост задержки: {lag_rise:.1f} дн.' if delay_count else 'Нет дат для расчёта задержки.')
    submissions = 2*counts['both']+counts['intern_only']+counts['mentor_only']
    if 0<dated<submissions:
        detail += f' Даты отправки есть у {dated} из {submissions} анкет.'
    if not dated and not missing:
        return parameter('P6','insufficient_data',', '.join(f'{k}: {v}' for k,v in counts.items()),
                         detail+' Обе анкеты есть за все месяцы.',reason=MISSING)
    return parameter('P6',status,', '.join(f'{k}: {v}' for k,v in counts.items()),detail,
                     'Уточнить доступность анкеты и согласовать удобный срок сдачи.')


def calculate(months, thresholds):
    return [trajectory(months, thresholds), imbalance(months), scissors(months, thresholds),
            drying(months, thresholds), wording(months), discipline(months)]


_CONTRAST_RE = re.compile(
    r'(?:отлич|супер|хорош|прекрасн|замечательн|класс|здорово|спасибо|вс[её]\s+ок|не\s+жалу).{0,140}?'
    r'(?:\bно\b|\bпросто\b|\bоднако\b|\bзато\b|\bправда\b|\bхотя\b|\bвидимо\b|\bвроде\b|\bнаверное\b|снова|опять)',
    re.I,
)


def rich_signals(months, code_params):
    """Extra deterministic mathematical features (trends, slopes, gaps, text/subscore dynamics) fed into LLM+arbiter."""
    def _trend(side):
        pts = [(m['month_index'], score(m, side)) for m in months if score(m, side) is not None]
        if not pts:
            return None
        vals = [v for _, v in pts]
        slope = round(linear_regression([p[0] for p in pts], vals).slope, 3) if len(pts) >= 2 else 0.0
        streak = 0
        for a, b in reversed(list(zip(vals, vals[1:]))):
            if b < a:
                streak += 1
            else:
                break
        return dict(
            first=vals[0], last=vals[-1], peak=max(vals),
            delta=round(vals[-1] - vals[0], 2),
            drop_from_peak=round(max(vals) - vals[-1], 2),
            slope=slope, drop_streak=streak,
        )

    gaps = [round(score(m, 'i') - score(m, 'm'), 2) for m in months
            if None not in (score(m, 'i'), score(m, 'm'))]
    gap_dyn = dict(
        series=gaps,
        last_gap=gaps[-1] if gaps else None,
        widening=round(gaps[-1] - gaps[0], 2) if len(gaps) >= 2 else 0.0,
    )

    def _words(entry):
        if not has_submission(entry):
            return None
        return len(re.findall(r'[а-яёa-z0-9]+', (entry.get('t') or '').lower()))

    i_words = [_words(m.get('i')) for m in months]
    m_words = [_words(m.get('m')) for m in months]
    recent_tokens = re.findall(r'[а-яёa-z]{3,}', ' '.join((m.get('i') or {}).get('t', '') for m in months[-2:]).lower())
    ttr = round(len(set(recent_tokens)) / len(recent_tokens), 2) if len(recent_tokens) >= 6 else None

    sub_series = {}
    for m in months:
        for side, prefix in (('i', 'intern'), ('m', 'mentor')):
            for k, v in ((m.get(side) or {}).get('subscores') or {}).items():
                sub_series.setdefault(f'{prefix}.{k}', []).append(v)
    sub_trends = {
        k: dict(series=vs, min=min(vs), delta=round(vs[-1] - vs[0], 2) if len(vs) >= 2 else 0.0)
        for k, vs in sub_series.items()
    }

    contrast_recent = sum(
        1 for m in months[-2:]
        if _CONTRAST_RE.search((m.get('i') or {}).get('t', ''))
    )
    p6 = code_params[5] if len(code_params) > 5 else None
    night_or_delay = bool(p6 and p6['status'] in ('watch', 'risk') and 'Нет дат отправки' not in p6['summary'])
    return dict(
        intern_trend=_trend('i'),
        mentor_trend=_trend('m'),
        gap_dynamics=gap_dyn,
        text_dynamics=dict(intern_words=i_words, mentor_words=m_words, intern_ttr_recent=ttr),
        subscore_trends=sub_trends or None,
        structural_cues=dict(
            contrast_hedging_recent_months=contrast_recent,
            night_or_delay_flag=night_or_delay,
            completeness=completeness(months),
        ),
    )



# ════════════════════════════════════════════════════════════════════════════
# Questionnaire layer: 7 intern items + 6 mentor items, mirror gaps, patterns,
# month-by-month traffic light, episodes and transparent evidence basis.
# ════════════════════════════════════════════════════════════════════════════
_HEADER_RE = re.compile(
    r'(?<![а-яёa-z])(?:сложности\s+за\s+период|что\s+мешает\s+работать\s+и\s+развиваться|'
    r'комментарий\s+о\s+работе\s+за\s+период|сложности\s*/\s*ситуации\s+для\s+внимания)\s*:\s*', re.I)


def strip_headers(text):
    """Remove glued survey-question headers («Что мешает работать и развиваться: …») from free text."""
    cleaned = _HEADER_RE.sub('', text or '')
    return '\n'.join(line.strip() for line in cleaned.splitlines() if line.strip())


_NO_PROBLEM_RE = re.compile(
    r'(?:(?:серьезных|серьёзных|существенных|критичных|значимых|особых)\s+(?:сложностей|препятствий|проблем)\s+(?:сейчас\s+)?нет'
    r'|(?:сложностей|проблем|препятствий)(?:\s+за\s+период)?(?:,\s*требующих\s+внимания,?)?\s+(?:не\s+было|нет)'
    r'|ничего\s+(?:существенно\s+)?не\s+мешает(?:\s+(?:работать|работе)(?:\s+и\s+развиваться)?)?'
    r'|без\s+замечаний|замечаний\s+нет|проблем\s+нет|существенных\s+сложностей\s+нет)[.!\s]*', re.I)


def remove_no_problem(text):
    return re.sub(r'\s+',' ',_NO_PROBLEM_RE.sub(' ',text or '')).strip(' .,;')


def is_no_problem(text):
    """True for routine «сложностей не было / ничего не мешает» answers."""
    t = text or ''
    return bool(_NO_PROBLEM_RE.search(t)) and len(remove_no_problem(t).split())<=1


def _norm_key(key):
    return re.sub(r'[^a-zа-я0-9]+',' ',str(key).lower().replace('ё','е')).strip().removeprefix('subscores ').strip()


INTERN_ITEMS = (
    ('clarity','Понятность задач',r'понятност|ясност'),
    ('support','Поддержка и обратная связь наставника',r'поддержк|обратн\w* связ'),
    ('load','Комфортность нагрузки',r'нагрузк|загрузк'),
    ('interest','Интерес к задачам',r'интерес'),
    ('development','Профессиональное развитие',r'развити'),
    ('team','Взаимодействие с командой',r'команд'),
    ('satisfaction','Общая удовлетворенность стажировкой',r'удовлетвор|в целом|общая'),
)
MENTOR_ITEMS = (
    ('clarity','Понимание задач и ожиданий',r'понимани|ожидани'),
    ('quality','Качество выполнения задач',r'качеств'),
    ('autonomy','Самостоятельность',r'самостоятельн'),
    ('deadlines','Соблюдение сроков и организация работы',r'срок|организац'),
    ('engagement','Вовлеченность и инициативность',r'вовлечен|инициатив'),
    ('comm','Взаимодействие с наставником и командой',r'взаимодействи|команд'),
)
# Legacy 3-aspect imports (tasks/feedback/team): used only when no exact Russian item is present.
LEGACY_ITEMS = {'i':{'tasks':'interest','feedback':'support','team':'team'},
                'm':{'tasks':'clarity','feedback':'comm','team':'comm'}}
ITEM_DEFS = {'i':INTERN_ITEMS,'m':MENTOR_ITEMS}
ITEM_LABELS = {side:{c:label for c,label,_ in defs} for side,defs in ITEM_DEFS.items()}

# ---- Official MGTS «Расшифровка шкалы» (novye-dannye/doc-1795639907.docx, doc-1795639920.docx) ---------------------
MENTOR_SCALE_NOTE = '2 и 4 — промежуточные значения между описанными уровнями.'
INTERN_SCALE_ANCHORS = {'1':'совсем не согласен','2':'скорее не согласен','3':'частично согласен / частично не согласен',
                        '4':'скорее согласен','5':'полностью согласен'}
SCALE_ASYMMETRY_NOTE = (
    'Анкеты асимметричны: стажёр отвечает на 7 утверждений по шкале согласия (1 — совсем не согласен … 5 — полностью '
    'согласен), наставник оценивает 6 поведенческих показателей с якорями 1 / 3 / 5 (2 и 4 — промежуточные). '
    'Числа стажёра и наставника сравнимы только по зеркальным парам показателей.')
MENTOR_SCALE_RUBRIC = {
    'clarity':dict(label='Понимание задач и ожиданий',
        question='Насколько стажер понимает поставленные задачи и ожидаемый результат?',
        anchors={'1':'Часто не понимает задачу и ожидаемый результат даже после пояснений',
                 '3':'Понимает типовые задачи; по новым или сложным задачам требуются уточнения',
                 '5':'Быстро понимает цель и ожидаемый результат, задает необходимые уточняющие вопросы'}),
    'quality':dict(label='Качество выполнения задач',
        question='Насколько качественно стажер выполняет поставленные задачи?',
        anchors={'1':'Результат регулярно требует существенной доработки',
                 '3':'Результат в целом соответствует требованиям, возможны отдельные доработки',
                 '5':'Стабильно выполняет задачи качественно, результат требует минимальных корректировок'}),
    'autonomy':dict(label='Самостоятельность',
        question='Насколько самостоятельно стажер выполняет поставленные задачи?',
        anchors={'1':'Требуется постоянное сопровождение и контроль',
                 '3':'Самостоятельно выполняет типовые задачи, обращается за помощью в сложных ситуациях',
                 '5':'Самостоятельно организует работу и решает задачи в рамках своей зоны ответственности'}),
    'deadlines':dict(label='Соблюдение сроков и организация работы',
        question='Насколько стажер соблюдает сроки и организует свою работу?',
        anchors={'1':'Регулярно нарушает сроки или не сообщает о рисках',
                 '3':'В основном соблюдает сроки и сообщает о возникающих сложностях',
                 '5':'Стабильно соблюдает сроки, заранее обозначает риски и организует свою работу'}),
    'engagement':dict(label='Вовлеченность и инициативность',
        question='Насколько стажер вовлечен в работу и проявляет инициативу?',
        anchors={'1':'Включается в работу преимущественно после напоминаний',
                 '3':'Вовлечен в поставленные задачи и выполняет необходимый объем работы',
                 '5':'Проявляет инициативу, предлагает идеи и дополнительные способы решения задач'}),
    'comm':dict(label='Взаимодействие с наставником и командой',
        question='Насколько эффективно стажер взаимодействует с наставником и командой?',
        anchors={'1':'Возникают регулярные сложности в коммуникации и работе с обратной связью',
                 '3':'Корректно взаимодействует с коллегами и воспринимает обратную связь',
                 '5':'Конструктивно взаимодействует с командой и использует обратную связь в работе'}),
}
for _cid,_r in MENTOR_SCALE_RUBRIC.items():
    _r['note'] = MENTOR_SCALE_NOTE
    _r['tooltip'] = (f"{_r['label']} (шкала наставника 1–5): "
                     +'; '.join(f'{k} — {v}' for k,v in _r['anchors'].items())+'. '+MENTOR_SCALE_NOTE)
INTERN_SCALE_RUBRIC = dict(
    scale=INTERN_SCALE_ANCHORS,
    note='Стажёр оценивает степень согласия с утверждением: 1 — совсем не согласен; 2 — скорее не согласен; '
         '3 — частично согласен / частично не согласен; 4 — скорее согласен; 5 — полностью согласен.',
    items={
        'clarity':dict(label='Понятность задач',statement='Мне понятно, каких результатов от меня ожидают по текущим задачам.'),
        'support':dict(label='Поддержка и обратная связь наставника',
                       statement='Я получаю достаточно поддержки и обратной связи от наставника.'),
        'load':dict(label='Комфортность нагрузки',
                    statement='Моя текущая загрузка комфортна и позволяет качественно выполнять задачи.'),
        'interest':dict(label='Интерес к задачам',statement='Мне интересны задачи, над которыми я работаю.'),
        'development':dict(label='Профессиональное развитие',
                           statement='Я чувствую, что в процессе стажировки развиваю полезные для себя навыки.'),
        'team':dict(label='Взаимодействие с командой',statement='Мне комфортно взаимодействовать с командой.'),
        'satisfaction':dict(label='Общая удовлетворенность стажировкой',
                            statement='В целом я доволен тем, как проходит моя стажировка.'),
    })
for _cid,_r in INTERN_SCALE_RUBRIC['items'].items():
    _r['tooltip'] = (f"{_r['label']}: «{_r['statement']}» Шкала согласия: 1 — совсем не согласен … "
                     '5 — полностью согласен.')


def scale_rubrics():
    """Reference of official MGTS scale decoding for UI tooltips (served inside item_analysis['rubrics'])."""
    import copy
    return dict(mentor=copy.deepcopy(MENTOR_SCALE_RUBRIC),intern=copy.deepcopy(INTERN_SCALE_RUBRIC),
                asymmetry_note=SCALE_ASYMMETRY_NOTE)


def rubric_prompt():
    """Compact rubric for LLM system prompts (mentor anchors 1/3/5 + asymmetry note)."""
    rows = '; '.join(f"{r['label']}: 1={r['anchors']['1']} | 3={r['anchors']['3']} | 5={r['anchors']['5']}"
                     for r in MENTOR_SCALE_RUBRIC.values())
    return ('ОФИЦИАЛЬНАЯ РАСШИФРОВКА ШКАЛЫ МГТС. '+SCALE_ASYMMETRY_NOTE+' Якоря наставника (балл: описание), '
            +MENTOR_SCALE_NOTE+' '+rows+'.')


def canon_items(entry, side):
    """{canonical_id: value} for one survey entry (exact Russian keys first, tasks/feedback/team as fallback)."""
    result = {}
    subs = (entry or {}).get('subscores') or {}
    legacy = {}
    for key,value in subs.items():
        if value is None:
            continue
        name = _norm_key(key)
        if name in LEGACY_ITEMS[side]:
            legacy[LEGACY_ITEMS[side][name]] = float(value)
            continue
        for cid,_,rx in ITEM_DEFS[side]:
            if re.search(rx,name):
                result.setdefault(cid,float(value))
                break
    for cid,value in legacy.items():
        result.setdefault(cid,value)
    return result


def _vals(d, ids):
    return [d[c] for c in ids if c in d]


def _avg(values):
    values = [v for v in values if v is not None]
    return sum(values)/len(values) if values else None


MIRRORS = (
    dict(id='clarity',intern=('clarity',),mentor='clarity',threshold=2,
         title='Понятность задач ↔ Понимание задач и ожиданий'),
    dict(id='load_deadlines',intern=('load',),mentor='deadlines',threshold=2,
         title='Комфортность нагрузки ↔ Соблюдение сроков и организация работы'),
    dict(id='communication',intern=('team',),mentor='comm',threshold=1,
         title='Взаимодействие с командой ↔ Взаимодействие с наставником и командой'),
    dict(id='support_autonomy',intern=('support',),mentor='autonomy',threshold=2,
         title='Поддержка и обратная связь наставника ↔ Самостоятельность'),
    dict(id='engagement',intern=('interest','development'),mentor='engagement',threshold=2,
         title='Интерес / Профессиональное развитие ↔ Вовлеченность и инициативность'),
)

# ---- topics in free text -------------------------------------------------------------------------------
_TOPIC_RE = {
    'load': re.compile(
        r'высок\w+\s+(?:нагрузк|загрузк)|(?:нагрузк|загрузк)\w*\s+(?:была\s+|был[аи]?\s+)?(?:слишком\s+|очень\s+)?(?:высок|выше|больш|велик)'
        r'|параллельн\w+\s+(?:задач|проект)|следить\s+за\s+(?:нагрузк|загрузк)|снизить\s+(?:нагрузк|загрузк)'
        r'|планировать\s+(?:нагрузк|загрузк)|увеличивш\w+\s+(?:количеств|объ[её]м|нагрузк)|нескольких\s+проектов\s+одновременно'
        r'|из-за\s+(?:нагрузк|загрузк)|слишком\s+много\s+(?:задач|проект)|перегруз'),
    'deadlines': re.compile(
        r'срыв\w*\s+срок|перенест\w+\s+срок|пришлось\s+перенест|задерж\w+|не\s+успева|опаздыва|нарушен\w+\s+срок'
        r'|снизил\w+\s+темп|снизился\s+темп|пропущен\w+\s+срок'),
    'clarity': re.compile(
        r'непонятн|неясн|не\s+(?:всегда\s+|сразу\s+|совсем\s+)?(?:сразу\s+)?(?:понят|ясн)|уточнени|уточнят|формулир'
        r'|постановк|приоритет|пояснени|ожидаем\w+\s+результат|переделыв'),
    'feedback': re.compile(
        r'обратн\w+\s+связ|сверк|регулярн\w+\s+(?:связ|встреч)|коротк\w+\s+встреч|связ[ьи]\s+с\s+наставник'
        r'|задать\s+вопрос\s+наставник|ждать\s+ответ|жд[уе]\w*\s+(?:уточнени|ответ)|не\s+хватает\s+(?:возможности|связи)'
        r'|чаще\s+обсуждать|чаще\s+давать|участвовать\s+во\s+встреч'),
}
TOPIC_NAMES = {'load':'нагрузка','deadlines':'сроки и задержки','clarity':'постановка задач и уточнения',
               'feedback':'обратная связь и встречи с наставником'}
_GOOD_CLAUSE = re.compile(
    r'после\s+(?:регулярн|снижени)|стал[аио]?\s+(?:понятнее|лучше|проще|быстрее)|улучш\w+|вернул\w+\s+к\s+комфортн'
    r'|стабильн\w+\s+темп|лучше\s+соблюдать|заметно\s+вырос|стало\s+лучше|сохраня\w+\s+(?:высок|текущ)')
_BUT = re.compile(r'(?<![а-яё])(?:все|всё)\s+ещ[её](?![а-яё])')
_NEG_BEFORE = re.compile(r'(?<![а-яё])(?:нет|без|никаких)\s+(?:\w+\s+){0,2}$|(?<![а-яё])не\s+(?:было|возникало|мешает)\s+(?:\w+\s+){0,2}$')
_NEG_AFTER = re.compile(r'^\s+(?:не\s+(?:был[ои]|возник\w*|замеч\w*)|нет)\b')
_PROBLEM_MARKER = re.compile(
    r'\b(?:сложност|трудност|проблем|жалоб|меша|перегруз|задерж|опаздыва|непонят|неясн|срыв|переделыв)\w*'
    r'|\b(?:выше\s+комфортн|(?:больше|много)\s+параллельн|слишком\s+много|'
    r'(?:нужно|стоит)\s+(?:продолжать\s+)?следить\s+за\s+(?:нагрузк|загрузк)|'
    r'не\s+(?:всегда\s+|сразу\s+)?(?:понят|ясн|успева|хвата))'
    r'|\b(?:пришлось|приходится)\b')
_GROWTH_RE = re.compile(
    r'больше\s+(?:самостоятельн|ответствен|сложн|задач|аналитическ)|принимать\s+решени|повышенн\w+\s+сложности'
    r'|более\s+(?:сложн|ответствен)|увеличивать\s+самостоятельность|подключать\s+к|давать\s+больше'
    r'|готов\s+самостоятельно\s+вести|развиваться\s+в\s+\w+\s+задач|развивать\s+в\s+сторону|к\s+большему\s+числу')
_FIX_RE = re.compile(r'после\s+регулярных\s+встреч|после\s+снижения\s+нагрузки|после\s+(?:введения|внедрения)\s+[\w-]+(?:\s+[\w-]+)?', re.I)


def _sentences(text):
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+|\n+',text or '') if s.strip()]


def problem_topics(text, low_score=False):
    """{topic: [original sentence, …]} of genuine problems named in the text (recovery/negated clauses ignored)."""
    found = {}
    for sentence in _sentences(strip_headers(text)):
        low = sentence.lower().replace('ё','е')
        for clause in re.split(r';|\s(?:но|а|однако)\s',low):
            if _GOOD_CLAUSE.search(clause) and not _BUT.search(clause):
                continue
            if not low_score and not any(
                not (_NEG_BEFORE.search(clause[:match.start()]) or _NEG_AFTER.match(clause[match.end():]))
                for match in _PROBLEM_MARKER.finditer(clause)
            ):
                continue
            for topic,rx in _TOPIC_RE.items():
                for m in rx.finditer(clause):
                    if _NEG_BEFORE.search(clause[:m.start()]):
                        continue
                    if sentence not in found.setdefault(topic,[]):
                        found[topic].append(sentence)
                    break
    return found


def growth_requests(text):
    out = []
    for sentence in _sentences(strip_headers(text)):
        low = sentence.lower().replace('ё','е')
        m = _GROWTH_RE.search(low)
        if m and not _NEG_BEFORE.search(low[:m.start()]):
            out.append(sentence)
    return out


def _quote(role, label, text):
    return dict(role=role,month=label,text=text.strip()[:400])


def _is_straight(entry):
    vals = list(((entry or {}).get('subscores') or {}).values())
    return len(vals)>=5 and len(set(vals))==1


def straight_lining_note(months):
    flagged = [m['month_label'] for m in months for side in SIDES if _is_straight(m.get(side))]
    if len(flagged)<2:
        return ''
    return (f' Straight-lining (все пункты анкеты одинаковы) в {len(flagged)} анкетах — '
            'мягкий индикатор «потолка шкалы», не риск.')


# ---- per-month assessment -------------------------------------------------------------------------------
LIGHT_LABELS = {'green':'Положительная оценка','yellow':'Зона внимания','red':'Критичный сигнал','none':'Нет данных'}
LIGHT_ICON = {'green':'🟢','yellow':'🟡','red':'🔴','none':'⚪'}
STATUS_LIGHT = {'risk':'red','watch':'yellow','ok':'green','growth':'green'}


def sync_latest_light(lights, months, status):
    """Use the overall analysis for the latest submitted checkpoint in legacy questionnaire mode."""
    if not lights or status not in STATUS_LIGHT:
        return
    last = lights[-1]
    if last['light']=='none' and not any(has_submission(months[-1].get(side)) for side in SIDES):
        return
    light = STATUS_LIGHT[status]
    if light!=last['light']:
        last.update(light=light,light_label=LIGHT_LABELS[light],
                    reason=f'Итог анализа пары: «{LIGHT_LABELS[light]}».')


def questionnaire_mode(months):
    """Full MGTS questionnaire present (≥5 intern and ≥4 mentor items recognised in any month)."""
    return any(len(canon_items(m.get('i'),'i'))>=5 and len(canon_items(m.get('m'),'m'))>=4 for m in months)


def _mi(month, k):
    index = month.get('month_index')
    return k if index is None else index


def _entry_text(entry):
    return strip_headers((entry or {}).get('t_scrubbed') or (entry or {}).get('t') or '')


def _mirror_rows(rows):
    result = []
    for mir in MIRRORS:
        series = []
        for row in rows:
            iv = _avg(_vals(row['i'],mir['intern']))
            mv = row['m'].get(mir['mentor'])
            gap = round(mv-iv,2) if iv is not None and mv is not None else None
            series.append(dict(intern=None if iv is None else round(iv,2),mentor=mv,gap=gap,
                               alert=gap is not None and abs(gap)>=mir['threshold']))
        result.append((mir,series))
    return result


def assess_months(months, thresholds=None):
    """Deterministic traffic light for every checkpoint using history up to that month only."""
    thresholds = thresholds or dict(gap_warn=.8,gap_risk=1.2,low_score=3.5)
    rows = [dict(i=canon_items(m.get('i'),'i'),m=canon_items(m.get('m'),'m')) for m in months]
    topics = [
        {side:problem_topics(_entry_text(m.get(side)),
                             any(v<=3 for v in [score(m,side), *row[side].values()] if v is not None))
         for side in SIDES}
        for m,row in zip(months,rows)
    ]
    mirrors = _mirror_rows(rows)
    out = []
    for k,m in enumerate(months):
        ii,mm = rows[k]['i'],rows[k]['m']
        label = m.get('month_label') or f'Месяц {k+1}'
        si,sm = score(m,'i'),score(m,'m')
        si = si if si is not None else _avg(ii.values())
        sm = sm if sm is not None else _avg(mm.values())
        base = dict(month_index=_mi(m,k),label=label,score_intern=si,score_mentor=sm)
        if not ii and not mm and si is None and sm is None:
            out.append(dict(base,light='none',light_label=LIGHT_LABELS['none'],max_item_gap=None,
                            reason=('В полученных анкетах нет оценок.' if any(has_submission(m.get(side)) for side in SIDES)
                                    else 'Анкеты за этот месяц не получены.'),
                            key_items=[],quotes=[],topics=[],aligned=[],flags=[]))
            continue
        prev_i = rows[k-1]['i'] if k else {}
        low_i = [(c,v) for c,v in ii.items() if v<=2]
        low_m = [(c,v) for c,v in mm.items() if v<=2]
        persistent = [c for c,v in low_i if prev_i.get(c,9)<=2]
        mean_i = _avg(ii.values()) if ii else si
        alerts = [(mir,series[k]) for mir,series in mirrors if series[k]['alert']]
        gaps = [abs(series[k]['gap']) for _,series in mirrors if series[k]['gap'] is not None]
        score_gap = abs(si-sm) if None not in (si,sm) else None
        max_gap = max(gaps) if gaps else score_gap
        aligned = [t for t in topics[k]['i'] if t in topics[k]['m']]
        own_topics = sorted(set(topics[k]['i'])|set(topics[k]['m']))
        weak_items = sum(v<=3 for v in ii.values())
        full = len(ii)>=5
        red, yellow = False, False
        if full:
            red = bool(ii.get('satisfaction',5)<=2 and len(low_i)+len(low_m)>=3 or len(persistent)>=2
                       or len(low_i)>=3 or (mean_i is not None and mean_i<3))
            yellow = bool(low_i or low_m or alerts or aligned
                          or weak_items>=3 or (mean_i is not None and mean_i<=3.5))
        else:
            rating = si if si is not None else sm
            red = rating is not None and rating<=2.5
            yellow = bool((rating is not None and rating<=thresholds.get('low_score',3.5))
                          or (score_gap is not None and score_gap>=thresholds.get('gap_risk',1.2)))
        light = 'red' if red else 'yellow' if yellow else 'green'
        key_items = []
        for side,low in (('i',low_i),('m',low_m)):
            for c,v in low:
                prev = rows[k-1][side].get(c) if k else None
                key_items.append(dict(side='intern' if side=='i' else 'mentor',item=ITEM_LABELS[side][c],value=v,prev=prev,
                                      persistent=side=='i' and c in persistent))
        for mir,cell in alerts:
            key_items.append(dict(side='pair',item=mir['title'],value=cell['gap'],intern=cell['intern'],mentor=cell['mentor'],
                                  gap=cell['gap']))
        if not key_items and ii and light!='green':
            c,v = min(ii.items(),key=lambda x:x[1])
            key_items.append(dict(side='intern',item=ITEM_LABELS['i'][c],value=v,prev=prev_i.get(c)))
        quotes = []
        topic_list = aligned or list(topics[k]['i']) or list(topics[k]['m'])
        for role,side in (('intern','i'),('mentor','m')):
            for t in topic_list:
                if topics[k][side].get(t):
                    q = _quote(role,label,topics[k][side][t][0])
                    if q not in quotes:
                        quotes.append(q)
                    break
        growth_i = growth_requests(_entry_text(m.get('i')))
        growth_m = growth_requests(_entry_text(m.get('m')))
        if not quotes:
            for role,gl in (('intern',growth_i),('mentor',growth_m)):
                if gl:
                    quotes.append(_quote(role,label,gl[0]))
        flags = []
        if _is_straight(m.get('i')) or _is_straight(m.get('m')):
            flags.append('straight_lining')
        if growth_i or growth_m:
            flags.append('growth_request')
        parts = []
        if low_i or low_m:
            names = ([f'{ITEM_LABELS["i"][c]} — {v:g} (стажёр)' for c,v in low_i]
                     +[f'{ITEM_LABELS["m"][c]} — {v:g} (наставник)' for c,v in low_m])
            parts.append('Низкие оценки: '+'; '.join(names)+'.')
        if persistent:
            parts.append('Те же пункты были ≤ 2 и в предыдущем месяце — проблема повторяется.')
        for mir,cell in alerts[:2]:
            parts.append(f'Расхождение «{mir["title"]}»: стажёр {cell["intern"]:g}, наставник {cell["mentor"]:g} '
                         f'(разрыв {cell["gap"]:+g}).')
        if aligned:
            parts.append('Обе стороны пишут об одном ('+', '.join(TOPIC_NAMES[t] for t in aligned)
                         +') — проблема подтверждена обеими сторонами.')
        elif light!='green' and own_topics:
            parts.append('В комментариях: '+', '.join(TOPIC_NAMES[t] for t in own_topics)+'.')
        if 'deadlines' in own_topics and light!='green':
            parts.append('Проблема уже влияет на сроки задач.')
        if full and light=='yellow' and not (low_i or low_m or alerts) and weak_items>=3 and mean_i is not None:
            parts.append(f'Средняя оценка стажёра {mean_i:.2f}: несколько пунктов на уровне 3.')
        if not full and not parts:
            if rating is not None and rating<=thresholds.get('low_score',3.5):
                parts.append(f'Низкая оценка ({SIDES["i" if si is not None else "m"].lower()}): {rating:g}/5.')
            elif light=='yellow' and score_gap is not None:
                parts.append(f'Расхождение оценок стажёра и наставника: {score_gap:g} балла.')
        if light=='green':
            parts.append('Показатели в норме'+(f' (стажёр {si:g}, наставник {sm:g})' if None not in (si,sm) else '')
                         +', значимых расхождений нет.')
            if 'growth_request' in flags:
                parts.append('Есть запрос на более самостоятельные или ответственные задачи.')
            if 'straight_lining' in flags:
                parts.append('Все пункты анкеты одинаковы — «потолок шкалы», мягкий индикатор, не риск.')
        out.append(dict(base,light=light,light_label=LIGHT_LABELS[light],
                        max_item_gap=None if max_gap is None else round(max_gap,2),reason=' '.join(parts),
                        key_items=key_items[:5],quotes=quotes[:3],topics=own_topics,aligned=aligned,flags=flags))
    return out


# ---- patterns ---------------------------------------------------------------------------------------------
PATTERN_TITLES = {
    'blocked_potential':'Заблокированный потенциал',
    'isolated_overload':'Точечная перегрузка сильного стажёра',
    'task_clarity_without_team_conflict':'Сбой постановки задач без конфликта в команде',
    'growth_ceiling':'Потолок роста / запрос на ответственность',
    'confirmed_recovery':'Подтверждённая реабилитация после вмешательства',
}


def questionnaire_patterns(months, lights, rows):
    hits = {pid:[] for pid in PATTERN_TITLES}
    growth_count = 0
    for k,m in enumerate(months):
        ii,mm = rows[k]['i'],rows[k]['m']
        label = lights[k]['label']
        gi = growth_requests(_entry_text(m.get('i')))
        gm = growth_requests(_entry_text(m.get('m')))
        growth_count += bool(gi)+bool(gm)
        if not ii and not mm:
            continue
        high = _vals(ii,('interest','development'))+_vals(mm,('engagement',))
        low = _vals(ii,('clarity','support'))+_vals(mm,('autonomy',))
        if high and low and _avg(high)>=4.5 and min(low)<=2.5:
            hits['blocked_potential'].append(dict(label=label,
                summary=f'Интерес / развитие / вовлечённость {_avg(high):.1f} при провале «понятность / поддержка / '
                        f'самостоятельность» (минимум {min(low):g}): мотивация есть, мешает процесс.'))
        if len(ii)>=5 and 'load' in ii:
            prev_load = rows[k-1]['i'].get('load') if k else None
            others = [v for c,v in ii.items() if c!='load']
            if (ii['load']<=2 or prev_load is not None and prev_load-ii['load']>=2) and others and min(others)>=4:
                hits['isolated_overload'].append(dict(label=label,
                    summary=f'Комфортность нагрузки {ii["load"]:g}'+(f' (было {prev_load:g})' if prev_load is not None else '')
                            +f' при остальных пунктах ≥ {min(others):g}: точечная перегрузка, а не общий спад.'))
        triple = _vals(ii,('clarity','support'))+_vals(mm,('autonomy',))
        if len(triple)>=2 and sum(v<=3 for v in triple)>=2 and ii.get('team',0)>=4 and mm.get('comm',4)>=4:
            hits['task_clarity_without_team_conflict'].append(dict(label=label,
                summary='Понятность / поддержка / самостоятельность ≤ 3, но взаимодействие с командой ≥ 4: '
                        'проблема в постановке задач и обратной связи, а не в конфликте.'))
        mean_i = _avg(ii.values())
        if (gi or gm) and growth_count>=2 and mean_i is not None and mean_i>=4.5:
            hits['growth_ceiling'].append(dict(label=label,
                summary='Высокие оценки и повторяющийся запрос на самостоятельные / ответственные / сложные задачи '
                        f'(упоминаний за историю: {growth_count}).'))
        if k and lights[k]['light']=='green' and lights[k-1]['light'] in ('yellow','red') and ii:
            prev = rows[k-1]['i']
            jumps = [(c,ii[c]-prev[c]) for c in ii if c in prev and ii[c]-prev[c]>=1]
            if jumps:
                nxt = lights[k+1] if k+1<len(lights) else None
                confirmed = bool(nxt and nxt['light']=='green'
                                 and (nxt['score_intern'] or 0)>=(lights[k]['score_intern'] or 0)-.2)
                fix = _FIX_RE.search(_entry_text(m.get('i'))+' '+_entry_text(m.get('m')))
                names = ', '.join(f'{ITEM_LABELS["i"][c]} +{d:g}' for c,d in sorted(jumps,key=lambda x:-x[1])[:3])
                tail = ('; динамика следующего месяца подтверждает восстановление.' if confirmed else
                        '; следующего месяца пока нет — восстановление предварительное.' if nxt is None else '.')
                hits['confirmed_recovery'].append(dict(label=label,confirmed=confirmed,
                    summary=f'После эпизода ({lights[k-1]["label"]}) скачок: {names}'
                            +(f'; вмешательство: «{fix[0].lower()}»' if fix else '')+tail))
    result = []
    for pid,items in hits.items():
        if items:
            result.append(dict(id=pid,title=PATTERN_TITLES[pid],months=[h['label'] for h in items],
                               active_now=items[-1]['label']==lights[-1]['label'],summary=items[-1]['summary'],
                               kind='positive' if pid in ('confirmed_recovery','growth_ceiling') else 'attention',
                               details=items))
    return result


# ---- episodes ---------------------------------------------------------------------------------------------
def build_episodes(months, lights, rows, patterns):
    episodes, k = [], 0
    pattern_months = {p['id']:set(p['months']) for p in patterns}
    while k<len(lights):
        if lights[k]['light'] not in ('yellow','red'):
            k += 1
            continue
        start = k
        while k<len(lights) and lights[k]['light'] in ('yellow','red'):
            k += 1
        end = k-1
        window = lights[start:end+1]
        topics = {}
        for x in window:
            for t in x.get('topics',[]):
                topics[t] = topics.get(t,0)+1
        low_ids = {c for r in rows[start:end+1] for c,v in r['i'].items() if v<=3}
        labels = {x['label'] for x in window}
        if (pattern_months.get('isolated_overload',set()) & labels) or ('load' in topics and not low_ids-{'load'}):
            title,cause = 'Разовая перегрузка','Нагрузка выше комфортной: несколько параллельных задач / проектов одновременно.'
        elif topics.get('clarity') or topics.get('feedback') or {'clarity','support'} & low_ids:
            title = 'Сбой постановки задач и обратной связи наставника'
            cause = ('Нечёткая постановка задач и редкая обратная связь — причина в процессе наставничества, '
                     'а не в конфликте с командой.')
            if pattern_months.get('blocked_potential',set()) & labels:
                title += ' при высокой мотивации'
        elif 'load' in topics:
            title,cause = 'Рост нагрузки','Увеличение количества задач и нагрузки.'
        else:
            title,cause = 'Снижение показателей','Падение оценок без явной причины в комментариях.'
        resolved = end<len(lights)-1 and lights[end+1]['light']=='green'
        note = ''
        if resolved:
            nxt = months[end+1]
            fix = _FIX_RE.search(_entry_text(nxt.get('i'))+' '+_entry_text(nxt.get('m')))
            before,after = window[-1]['score_intern'],lights[end+1]['score_intern']
            note = ((f'Эффект вмешательства: {fix[0].lower()} — ' if fix else 'Показатели вернулись к норме — ')
                    +(f'средняя оценка стажёра {before:g} → {after:g}.' if None not in (before,after) else 'оценки выровнялись.'))
        episodes.append(dict(
            period=window[0]['label'] if start==end else f'{window[0]["label"]} – {window[-1]["label"]}',
            severity='red' if any(x['light']=='red' for x in window) else 'yellow',
            title=title,cause=cause,resolved=resolved,
            resolved_in=lights[end+1]['label'] if resolved else None,resolution_note=note,
            _start=window[0]['month_index'],_end=window[-1]['month_index']))
    return episodes


# ---- evidence basis ---------------------------------------------------------------------------------------
_ACTIONS = {
    'load':'Обсудить нагрузку: ограничить число параллельных проектов и согласовать приоритеты.',
    'clarity':'Закрепить шаблон постановки задачи (цель, результат, срок) и регулярные короткие сверки.',
    'feedback':'Назначить регулярные короткие встречи с наставником и канал для быстрых вопросов.',
    'deadlines':'Проверить сроки задач и заранее договариваться о переносах.',
    'growth':'Обсудить более самостоятельные и ответственные задачи, трек развития и следующий шаг после стажировки.',
    'keep':'Сохранить текущий формат работы и продолжать ежемесячный мониторинг.',
}
_SEVERITY_WORD = {'red':'критичный сигнал','yellow':'зона внимания'}


def build_evidence(months, lights, rows, episodes, patterns, mirror_rows):
    if not lights:
        return dict(indicators=[],quotes=[],summary='Данных пока недостаточно для вывода.',actions=[])
    last = lights[-1]
    indicators, quotes, actions = [], [], []
    for item in last['key_items']:
        if item['side']=='pair':
            indicators.append(f'{item["item"]}: стажёр {item["intern"]:g}, наставник {item["mentor"]:g} '
                              f'(разрыв {item["gap"]:+g}) — {last["label"]}.')
        else:
            prev = f', месяцем ранее {item["prev"]:g}' if item.get('prev') is not None else ''
            who = 'стажёр' if item['side']=='intern' else 'наставник'
            indicators.append(f'{item["item"]} ({who}): {item["value"]:g}{prev} — {last["label"]}.')
    for ep in episodes:
        state = f'закрыт в {ep["resolved_in"]}' if ep['resolved'] else 'продолжается'
        indicators.append(f'Эпизод «{ep["title"]}»: {ep["period"]} ({_SEVERITY_WORD[ep["severity"]]}), {state}.')
    for mir,series in mirror_rows:
        past = [(lights[k]['label'],c) for k,c in enumerate(series) if c['alert'] and k<len(lights)-1]
        if past:
            label,c = past[-1]
            indicators.append(f'Ранее: {mir["title"]} — стажёр {c["intern"]:g}, наставник {c["mentor"]:g} '
                              f'(разрыв {c["gap"]:+g}) в {label}.')
    for p in patterns:
        if p['active_now'] or p['id']=='confirmed_recovery':
            indicators.append(f'Паттерн «{p["title"]}»: {p["summary"]}')
    if not indicators:
        mi = _avg([x['score_intern'] for x in lights if x['score_intern'] is not None])
        mm = _avg([x['score_mentor'] for x in lights if x['score_mentor'] is not None])
        if mi is not None and mm is not None:
            indicators.append(f'Средние оценки за период: стажёр {mi:.2f}, наставник {mm:.2f}; '
                              'значимых расхождений между парами пунктов нет.')
    seen = set()
    def push(q):
        key = (q['role'],q['month'],q['text'])
        if key not in seen and len(quotes)<4:
            seen.add(key)
            quotes.append(q)
    for q in last['quotes']:
        push(q)
    for ep in reversed(episodes):
        window = [x for x in lights if ep['_start']<=x['month_index']<=ep['_end']]
        worst = max(window,key=lambda x:(x['light']=='red',len(x['quotes']))) if window else None
        for q in (worst or {}).get('quotes',[])[:2]:
            push(q)
    if any(p['id']=='growth_ceiling' and p['active_now'] for p in patterns):
        for x in reversed(lights):
            for q in x['quotes']:
                if growth_requests(q['text']):
                    push(q)
    state = f'{LIGHT_ICON[last["light"]]} «{last["light_label"]}» ({last["label"]})'
    growth_now = any(p['id']=='growth_ceiling' and p['active_now'] for p in patterns)
    if last['light']=='green':
        past = [e for e in episodes if e['resolved']]
        if past:
            e = past[-1]
            summary = (f'Сейчас {state}. Ранее был эпизод «{e["title"].lower()}» ({e["period"]}), '
                       f'закрыт в {e["resolved_in"]}. {e["resolution_note"]}')
        else:
            summary = f'Сейчас {state}: показатели стабильны, значимых расхождений стажёра и наставника нет.'
        if growth_now:
            summary += ' При этом повторяется запрос на более ответственные задачи — это вопрос роста, а не риска.'
    else:
        summary = f'Сейчас {state}. {last["reason"]}'
        active = [e for e in episodes if not e['resolved']]
        if active:
            summary += f' Эпизод «{active[-1]["title"].lower()}» ({active[-1]["period"]}) ещё не закрыт.'
    topics = set(last.get('topics',[]))
    for e in episodes:
        if not e['resolved']:
            text = (e['title']+' '+e['cause']).lower()
            topics |= {t for t,needle in (('load','нагрузк'),('clarity','постановк'),('feedback','обратная связь')) if needle in text}
    for t in ('load','clarity','feedback','deadlines'):
        if t in topics and last['light']!='green':
            actions.append(_ACTIONS[t])
    if last['light']=='green':
        for e in episodes:
            if not e['resolved']:
                continue
            if 'перегруз' in e['title'].lower() or 'нагрузк' in e['title'].lower():
                actions.append('Закрепить лимит параллельных проектов и раз в месяц сверять нагрузку с наставником.')
            else:
                actions.append('Сохранить формат, который помог (регулярные короткие встречи), закрепить за наставником '
                               'шаблон постановки задач и сверить результат через месяц.')
    if growth_now:
        actions.append(_ACTIONS['growth'])
    if not actions:
        actions.append(_ACTIONS['keep'])
    return dict(indicators=indicators[:8],quotes=quotes,summary=summary,actions=list(dict.fromkeys(actions)))


# ---- «Красные кнопки HR»: 2-й открытый вопрос каждой анкеты = прямая эскалация / блокер ------------------------
RED_QUESTIONS = {'i':'Что мешает работать и развиваться','m':'Сложности / ситуации для внимания'}
ROLE_NAMES = {'i':'intern','m':'mentor'}
_RED_FIELD_RE = {'i':re.compile(r'меша'),'m':re.compile(r'ситуаци\w*\s+для\s+внимания')}
_RED_HEADER_RE = {'i':re.compile(r'что\s+мешает\s+работать\s+и\s+развиваться\s*:\s*',re.I),
                  'm':re.compile(r'сложности\s*/\s*ситуации\s+для\s+внимания\s*:\s*',re.I)}
_KEEP_FORMAT_RE = re.compile(
    r'ситуаци\w+\s+улучш\w+|(?:можно\s+|стоит\s+|нужно\s+)?сохран\w+\s+(?:текущ\w+\s+)?формат\w*(?:\s+работы)?'
    r'|текущ\w+\s+формат\w*(?:\s+работы)?\s+(?:стоит\s+|можно\s+)?сохран\w+'
    r'|других\s+(?:проблем|сложностей)\s+нет|(?:все|всё)\s+(?:хорошо|отлично)',re.I)
_EMPTY_ANSWER_RE = re.compile(r'^(?:нет|ничего|не\s+(?:указано|заполнено)|n/?a)$',re.I)


def is_boilerplate(text):
    """True for non-answers to the escalation question («ничего не мешает», «критичных сложностей нет», …)."""
    plain = (text or '').lower().replace('ё','е').strip(' .!;,-—–')
    if not plain or _EMPTY_ANSWER_RE.match(plain):
        return True
    for sentence in _sentences(text):
        rest = _KEEP_FORMAT_RE.sub(' ',_NO_PROBLEM_RE.sub(' ',sentence.lower().replace('ё','е')))
        if re.search(r'[а-яa-z0-9]{3,}',rest):
            return False
    return True


def second_answer(entry, side):
    """Text of the 2nd open question (text_fields by name → 2nd text_fields value → header split → 2nd line of t)."""
    from .pii import scrub
    if not entry:
        return ''
    fields = {name:text for name,text in (entry.get('text_fields') or {}).items() if str(text or '').strip()}
    text = ''
    if fields:
        named = next((t for n,t in fields.items() if _RED_FIELD_RE[side].search(_norm_key(n))),None)
        text = named if named is not None else (list(fields.values())[1] if len(fields)>=2 else '')
    else:
        raw = entry.get('t_scrubbed') or entry.get('t') or ''
        split = _RED_HEADER_RE[side].split(raw,maxsplit=1)
        if len(split)==2:
            text = split[1]
        else:
            lines = strip_headers(raw).splitlines()
            text = lines[1] if len(lines)>=2 else ''
    return scrub(strip_headers(text).replace('\n',' ').strip())['scrubbed'].strip()


def _is_recovery_only(low):
    """«стало лучше / после регулярных встреч …» — recovery wording, not a blocker."""
    return bool(_GOOD_CLAUSE.search(low)) and not re.search(r'нужно|стоит|хотел|не\s+хват|мешает|нет\s+(?:обратн|связ)',low)         and not _BUT.search(low)


def _alert_topic(text):
    found = problem_topics(text,low_score=True)
    low = (text or '').lower().replace('ё','е')
    for topic in ('load','clarity','feedback','deadlines'):
        if topic in found or (_TOPIC_RE[topic].search(low) and not _NEG_AFTER.match(low) and not _is_recovery_only(low)):
            return topic
    return 'growth' if growth_requests(text) else 'other'


def red_button_alerts(months):
    """Substantive answers to the 2nd open question — priority «red buttons» for HR (boilerplate filtered out)."""
    last, found = {}, []
    for k,month in enumerate(months):
        for side in SIDES:
            entry = month.get(side)
            if not entry or not (has_submission(entry) or entry.get('text_fields') or entry.get('subscores')):
                continue
            last[side] = k
            text = second_answer(entry,side)
            if text and not is_boilerplate(text):
                found.append((k,side,text))
    return [dict(month_index=_mi(months[k],k),label=months[k].get('month_label') or f'Месяц {k+1}',role=ROLE_NAMES[side],
                 question=RED_QUESTIONS[side],text=text[:400],active=last.get(side)==k,topic=_alert_topic(text))
            for k,side,text in found]


# ---- explicit diagnosis + trend vector --------------------------------------------------------------------------
DIAGNOSES = {
    'overload':('Перегрузка параллельными задачами',
                'Снять часть параллельных задач и перераспределить сроки с наставником'),
    'misalignment':('Недосказанность в паре — разный взгляд на задачи',
                    'Провести совместный 1-на-1 стажёра и наставника и сверить ожидания'),
    'no_feedback':('Неясная постановка задач и редкая обратная связь',
                   'Объяснить критерии готовности задач и ввести короткие регулярные сверки'),
    'skill_gap':('Не хватает технической опоры по новым задачам',
                 'Разобрать сложные шаги с наставником и дать чеклист/примеры'),
    'growth_ceiling':('Мало сложных задач — стажёр перерос текущий уровень',
                      'Дать больше самостоятельных и ответственных задач, обсудить оффер'),
    'recovery':('Адаптация выровнялась после мер HR',
                'Закрепить сработавший формат (встречи / лимит нагрузки) и наметить трек развития'),
    'healthy':('Стажировка идёт уверенно',
               'Поддерживать текущий темп и постепенно расширять зону ответственности'),
}
_DIAG_ORDER = ('overload','misalignment','no_feedback','skill_gap','growth_ceiling','recovery')
_RED_TO_DIAG = {'load':'overload','clarity':'no_feedback','feedback':'no_feedback'}


def _quote_line(alert):
    who = 'Стажёр' if alert['role']=='intern' else 'Наставник'
    return f'{who}, {alert["label"]}, «{alert["question"]}»: «{alert["text"].rstrip(" .")}»'


def probable_diagnosis(months, ia, lights, episodes, *, cause='none', status='ok', alignment='aligned', actions=()):
    """Plain-language «предполагаемый диагноз + что сделать HR» (red-button topics get priority)."""
    live = [k for k,x in enumerate(lights) if x['light']!='none']
    if not live:
        return dict(code='insufficient_data',title='Данных пока недостаточно',tone='accent',
                    recommendation='Дождаться анкет стажёра и наставника и сверить результаты.',
                    detail='В полученных анкетах нет оценок — вывод пока делать не на чем.')
    k = live[-1]
    last = lights[k]
    label = last['label']
    ii = canon_items(months[k].get('i'),'i') if k<len(months) else {}
    mm = canon_items(months[k].get('m'),'m') if k<len(months) else {}
    bad = last['light'] in ('yellow','red')
    text_signal = status in ('watch','risk')
    patterns = {p['id']:p for p in ia.get('patterns',[])}
    active_alerts = [a for a in ia.get('red_button_alerts',[]) if a['active']]
    red_topics = [a['topic'] for a in active_alerts]
    cells = {}
    for mir,series in _mirror_rows([dict(i=canon_items(m.get('i'),'i'),m=canon_items(m.get('m'),'m')) for m in months]):
        if k<len(series) and series[k]['gap'] is not None:
            cells[mir['id']] = series[k]
    facts = {}
    load = ii.get('load')
    if (load is not None and load<=2) or (cause=='overload_burnout' and text_signal) or 'load' in red_topics or (
            'isolated_overload' in patterns and patterns['isolated_overload']['active_now']):
        facts['overload'] = ([f'Комфортность нагрузки у стажёра — {load:g} из 5.'] if load is not None and load<=3 else []) + (
            ['Текст анкет описывает перегрузку и выгорание.'] if cause=='overload_burnout' and text_signal else [])
    wide = [(mid,c) for mid,c in cells.items() if mid in ('clarity','communication') and abs(c['gap'])>=2]
    if wide or (alignment in ('blind_spot','direct_conflict') and text_signal):
        facts['misalignment'] = [f'{mid=="clarity" and "Понятность задач" or "Взаимодействие"}: стажёр {c["intern"]:g}, '
                                 f'наставник {c["mentor"]:g} (разрыв {c["gap"]:+g}).' for mid,c in wide] + (
            ['Стажёр и наставник описывают ситуацию по-разному.'] if alignment in ('blind_spot','direct_conflict') and text_signal else [])
    weak = [(n,ii[c]) for c,n in (('clarity','Понятность задач'),('support','Поддержка и обратная связь')) if c in ii and ii[c]<=(3 if bad else 2)]
    if (cause=='no_feedback' and text_signal) or weak or set(red_topics)&{'clarity','feedback'} or (
            'task_clarity_without_team_conflict' in patterns and patterns['task_clarity_without_team_conflict']['active_now']) or (
            bad and {'clarity','feedback'}&set(last.get('topics',[]))):
        facts['no_feedback'] = [f'{n} — {v:g} из 5.' for n,v in weak]
    if cause=='skill_gap' and text_signal:
        facts['skill_gap'] = ['В анкетах описаны ошибки или нехватка навыков по новым задачам.']
    if ('growth_ceiling' in patterns and patterns['growth_ceiling']['active_now']) or (
            cause=='overqualified_boredom' and text_signal) or 'growth' in red_topics:
        facts['growth_ceiling'] = ['Высокие оценки и повторяющийся запрос на более сложные и ответственные задачи.']
    if 'confirmed_recovery' in patterns and last['light']=='green':
        facts['recovery'] = [patterns['confirmed_recovery']['summary']]
    order = [c for c in dict.fromkeys(_RED_TO_DIAG[t] for t in red_topics if t in _RED_TO_DIAG)]+list(_DIAG_ORDER)
    code = next((c for c in order if c in facts),None)
    tone = 'risk' if last['light']=='red' else 'warn'
    if code is None and (bad or text_signal):
        recommendation = (list(actions) or ['Обсудить ситуацию отдельно со стажёром и наставником и уточнить причины.'])[0]
        return dict(code='attention',title='Есть сигнал, требующий внимания',recommendation=recommendation.rstrip('.'),
                    tone='risk' if status=='risk' or last['light']=='red' else 'warn',
                    detail=f'{label}: {last["reason"]}'.strip())
    if code is None:
        code,tone = 'healthy','ok'
        scores = [f'стажёр {last["score_intern"]:g}' if last['score_intern'] is not None else '',
                  f'наставник {last["score_mentor"]:g}' if last['score_mentor'] is not None else '']
        facts['healthy'] = [f'{label}: 🟢 показатели в норме ({", ".join(s for s in scores if s)}), значимых расхождений нет.'
                            .replace(' ()','')]
    elif code=='recovery':
        tone = 'ok'
    elif code=='growth_ceiling' and not bad:
        tone = 'accent'
    title,recommendation = DIAGNOSES[code]
    detail = [f'{label}: {LIGHT_ICON[last["light"]]} «{last["light_label"]}».'] if code!='healthy' else []
    detail += facts[code]
    first = next((a for a in active_alerts if _RED_TO_DIAG.get(a['topic'],'growth_ceiling' if a['topic']=='growth' else '')==code),None)
    if first:
        detail.append('🔴 Красная кнопка: '+_quote_line(first)+'.')
    if code!='recovery':
        closed = [e for e in episodes if e['resolved']]
        if closed and not bad:
            detail.append(f'Ранее был эпизод «{closed[-1]["title"].lower()}» ({closed[-1]["period"]}), закрыт в {closed[-1]["resolved_in"]}.')
    return dict(code=code,title=title,recommendation=recommendation,detail=' '.join(detail),tone=tone)


TREND_ARROWS = {'up':'↗','recovery':'↗','stable':'→','down':'↘','volatile':'↕'}


def _trend(direction, label, detail):
    return dict(direction=direction,arrow=TREND_ARROWS[direction],label=label,detail=detail)


def trend_vector(lights, episodes=()):
    """Readable trajectory of the pair: ↗ рост / восстановление, → стабильно, ↘ спад, ↕ «качели»."""
    live = [x for x in lights if x['light']!='none']
    series = [x['score_intern'] for x in live if x['score_intern'] is not None]
    who = 'стажёра'
    if len(series)<2:
        series = [x['score_mentor'] for x in live if x['score_mentor'] is not None]
        who = 'наставника'
    if len(series)<2:
        return _trend('stable','Ровная динамика','Пока одна контрольная точка — тренд появится после следующей анкеты.')
    first_v,last_v = series[0],series[-1]
    net,peak = round(last_v-first_v,2),max(series)
    drop = round(peak-last_v,2)
    span = f'Оценка {who}: {first_v:g} → {last_v:g} ({net:+.2f})'
    last_light = live[-1]['light']
    bad_scores = [x['score_intern' if who=='стажёра' else 'score_mentor'] for x in live[:-1] if x['light'] in ('yellow','red')]
    bad_scores = [v for v in bad_scores if v is not None]
    if last_light in ('yellow','red'):
        prev_light = live[-2]['light']
        if prev_light=='green' or series[-1]<=series[-2]:
            return _trend('down','Спад показателей',f'{span}; на последней точке — {LIGHT_ICON[last_light]} «{live[-1]["light_label"]}».')
        return _trend('up','Улучшение, но ещё в зоне внимания',
                      f'{span}; оценки растут, но последняя точка пока {LIGHT_ICON[last_light]}.')
    if net<=-0.4 or drop>=0.4:
        return _trend('down','Спад показателей',f'{span}; спад от пика {peak:g} — {drop:g}.')
    moves = [d for d in (round(b-a,2) for a,b in zip(series,series[1:])) if abs(d)>=0.4]
    if sum(a*b<0 for a,b in zip(moves,moves[1:]))>=2:
        return _trend('volatile','Нестабильно («качели»)',f'{span}; резкие перепады вверх-вниз: '+', '.join(f'{d:+.1f}' for d in moves)+'.')
    if bad_scores and last_v-min(bad_scores)>=0.5:
        ep = next((e for e in reversed(episodes) if e.get('resolved')),None)
        why = f' Эпизод «{ep["title"].lower()}» ({ep["period"]}) закрыт в {ep["resolved_in"]}.' if ep else ''
        return _trend('recovery','Восстановление',f'{span}: после зоны внимания (минимум {min(bad_scores):g}) '
                      f'оценки вернулись в 🟢, +{last_v-min(bad_scores):.1f}.'+why)
    if net>=0.4:
        return _trend('up','Уверенный рост',f'{span}: плавный рост без провалов.')
    if mean(series)>=4.6 and last_v>=4.6:
        return _trend('stable','Стабильно на пике',f'{span}: стабильно высокие оценки (среднее {mean(series):.2f}), спада нет.')
    return _trend('stable','Ровная динамика',f'{span}: заметных изменений нет.')


# ---- public: item_analysis -----------------------------------------------------------------------------
def item_analysis(months, thresholds=None):
    """Full questionnaire layer. Returns (item_analysis, monthly lights, episodes, evidence_basis)."""
    rows = [dict(i=canon_items(m.get('i'),'i'),m=canon_items(m.get('m'),'m')) for m in months]
    lights = assess_months(months,thresholds)
    mirror_rows = _mirror_rows(rows)
    if not lights:
        return (dict(questionnaire_mode=False,intern_items={},mentor_items={},mirror_gaps=[],item_spread={},
                     patterns=[],straight_lining=dict(intern=[],mentor=[],is_risk=False,note=''),
                     rubrics=scale_rubrics(),red_button_alerts=[]),
                [],[],dict(indicators=[],quotes=[],summary='Данных пока недостаточно для вывода.',actions=[]))
    patterns = questionnaire_patterns(months,lights,rows)
    episodes = build_episodes(months,lights,rows,patterns)
    labels = [x['label'] for x in lights]
    def table(side):
        out = {}
        for cid,label,_ in ITEM_DEFS[side]:
            series = [r[side].get(cid) for r in rows]
            if any(v is not None for v in series):
                out[cid] = dict(label=label,series=series)
        return out
    mirror_gaps = []
    for mir,series in mirror_rows:
        real = [(k,c) for k,c in enumerate(series) if c['gap'] is not None]
        if not real:
            continue
        worst = max(real,key=lambda x:abs(x[1]['gap']))
        mirror_gaps.append(dict(
            id=mir['id'],title=mir['title'],threshold=mir['threshold'],
            series=[dict(month_index=_mi(months[k],k),label=labels[k],**c) for k,c in enumerate(series)],
            max_gap=worst[1]['gap'],max_gap_month=labels[worst[0]],
            alert_months=[labels[k] for k,c in real if c['alert']],alert=any(c['alert'] for _,c in real)))
    spread = {}
    for side,name in (('i','intern'),('m','mentor')):
        series = []
        for k,r in enumerate(rows):
            vals = list(r[side].values())
            if len(vals)>=4:
                sp = max(vals)-min(vals)
                series.append(dict(month_index=_mi(months[k],k),label=labels[k],spread=sp,
                                   level='acute' if sp>=3 else 'skew' if sp>=2 else 'even',
                                   weakest=ITEM_LABELS[side][min(r[side],key=r[side].get)]))
            else:
                series.append(None)
        spread[name] = series
    straight = dict(intern=[labels[k] for k,m in enumerate(months) if _is_straight(m.get('i'))],
                    mentor=[labels[k] for k,m in enumerate(months) if _is_straight(m.get('m'))],is_risk=False,
                    note='Все пункты анкеты одинаковы (чаще всего 5/5) — мягкий индикатор «потолка шкалы» '
                         'и низкой информативности, не риск.')
    alerts = red_button_alerts(months)
    ia = dict(questionnaire_mode=questionnaire_mode(months),intern_items=table('i'),mentor_items=table('m'),
              mirror_gaps=mirror_gaps,item_spread=spread,patterns=patterns,straight_lining=straight,
              rubrics=scale_rubrics(),red_button_alerts=alerts)
    evidence = build_evidence(months,lights,rows,episodes,patterns,mirror_rows)
    # Red buttons (2nd open question) outrank everything else in the explanation of the cause.
    live = [a for a in alerts if a['active']]
    if live:
        evidence['indicators'] = ['Красная кнопка HR — '+_quote_line(a)+'.' for a in live][:2]+evidence['indicators']
        evidence['indicators'] = evidence['indicators'][:8]
        front = [dict(role=a['role'],month=a['label'],text=a['text']) for a in live][:2]
        evidence['quotes'] = (front+[q for q in evidence['quotes'] if q not in front])[:4]
    return ia,lights,episodes,evidence
