from statistics import mean
from time import perf_counter
import re

from .features_code import (calculate, completeness, score, drying, discipline, wording, insufficient,
                            strip_headers, item_analysis, sync_latest_light, probable_diagnosis, trend_vector)
from .llm_adapter import semantic, verify_quotes, sentences, LABELS, classify, has_marker, LEAVE, CONCERN
from .pii import scrub
from .periods import period, reporting_period, resolve_periods, labels_for, LABELS as MONTH_LABELS


def ms(start):
    return round((perf_counter()-start)*1000,4)


NEW_FIELDS = ('monthly_traffic_light','episodes','evidence_basis','item_analysis','probable_diagnosis','trend_vector')
FORCE_NEW_FIELDS = False
LIGHT_KEYS = ('month_index','label','light','light_label','score_intern','score_mentor','max_item_gap','reason',
              'key_items','quotes')


def emit_new_fields():
    """New analysis fields are emitted once the response schema declares them (keeps old clients/validators safe)."""
    if FORCE_NEW_FIELDS:
        return True
    from .schemas import Analysis
    return all(name in Analysis.model_fields for name in NEW_FIELDS)


def without_headers(months):
    """Strip glued question headers from legacy stored texts (idempotent, no copy when nothing to strip)."""
    rows = []
    for m in months:
        row = m
        for side in ('i','m'):
            entry = m.get(side)
            if entry and (entry.get('t') or entry.get('t_scrubbed')):
                clean = strip_headers(entry.get('t',''))
                if clean != entry.get('t',''):
                    row = dict(row,**{side:dict(entry,t=clean,t_scrubbed=strip_headers(entry.get('t_scrubbed') or clean))})
        rows.append(row)
    return rows


def clean_entry(entry):
    result = scrub(strip_headers(entry.get('t','')))
    return dict(entry,t=result['scrubbed'],t_scrubbed=result['scrubbed'],pii_hits=result['hits'])


def calendar(months, *, stored=False):
    rows = list(months)
    periods = []
    if not stored:
        for m in rows:
            stamp = (m.get('i') or {}).get('submitted_at') or (m.get('m') or {}).get('submitted_at')
            periods.append(reporting_period(m.get('month_label'),stamp) or (
                period(stamp) if m.get('month_index') is None and not m.get('month_label') else None))
    # Persisted indices are also public webhook slots.
    if rows and not stored and all(periods) and len(set(periods))==len(periods):
        dates = resolve_periods(periods)
        ordered = sorted(zip(periods,rows),key=lambda item:dates[item[0]])
        labels = labels_for([dates[p] for p,_ in ordered])
        return [dict(m,month_index=k,month_label=labels[k]) for k,(_,m) in enumerate(ordered)]
    by_index = {}
    for k,m in enumerate(rows):
        index = m['month_index'] if m.get('month_index') is not None else k
        by_index[index] = dict(m,month_index=index)
    anchor = next(((k,p[1]) for k,m in by_index.items() if (p:=period(m.get('month_label')))),None)
    for k in range(min(by_index,default=0),max(by_index,default=-1)+1):
        m = by_index.setdefault(k,dict(month_index=k,i=None,m=None))
        if not m.get('month_label'):
            m['month_label'] = MONTH_LABELS[(anchor[1]-1+k-anchor[0])%12] if anchor else f'Месяц {k+1}'
    return [by_index[k] for k in sorted(by_index)]


def lead_time(months, thresholds, sentiments):
    peak = None
    for end,m in enumerate(months):
        value = score(m,'i')
        if value is None:
            continue
        peak = value if peak is None else max(value,peak)
        if round(peak-value,3)>=thresholds['decline_drop']:
            break
    else:
        return None
    for k,m in enumerate(months):
        prefix = months[:k+1]
        text = (m.get('i') or {}).get('t','')
        mentor = (m.get('m') or {}).get('t','')
        if (any(classify(text).values()) or has_marker(text,LEAVE)
                or CONCERN.search(mentor.lower())
                or (sentiments[k] is not None and sentiments[k]<-.25)
                or any(p['status'] in ('watch','risk') for p in
                       (drying(prefix,thresholds),discipline(prefix),wording(prefix)))):
            first,last = sorted((k,end))
            dates = [period(row.get('month_label')) for row in months[first:last+1]]
            if all(dates):
                distance = sum((b[0]-a[0])*12+b[1]-a[1] if a[0] and b[0] else
                               (b[1]-a[1])%12 for a,b in zip(dates,dates[1:]))
                return distance if k<=end else -distance
            return months[end]['month_index']-m['month_index']
    return None


def analyze(pair,settings,*,stored=False):
    start = perf_counter()
    months = pair['months'] if stored else calendar(pair['months'])
    if not stored:
        for m in months:
            for side in ('i','m'):
                if m.get(side) is not None:
                    m[side] = clean_entry(m[side])
    months = without_headers(months)
    times = dict(pii=ms(start))
    step = perf_counter()
    params = calculate(months,settings['thresholds'])
    times['code_features'] = ms(step)
    step = perf_counter()
    result,mode,model,warnings = semantic(months,settings,code_params=params)
    rec_status = result.pop('_recommended_status', None)
    verifier_used = result.pop('_verifier_used', False)
    quotes = []
    for p,candidate in result.pop('items'):
        if p['id']=='L4' and not ((months[-1].get('m') if months else None) or {}).get('t') and (
                not months or score(months[-1],'m') is None):
            p = insufficient('L4','Позиция наставника неизвестна (анкета не сдана).')
            result['pair_alignment'] = 'aligned'
            candidate = None
        if candidate:
            checked = verify_quotes([candidate],months)
            if checked:
                q = checked[0]
                p.update(quote=q['text'],quote_role=q['role'],quote_verified=True)
                if q not in quotes:
                    quotes.append(q)
            else:
                warnings.append(p['id']+': неподтверждённая цитата отброшена.')
        params.append(p)
    times['semantic'] = ms(step)
    cause = result['cause']
    cause_for_label = cause
    # Separate pure survey-collection gaps (P6 without delay/night stress) from HR burnout/crisis signals.
    p6_pure_missing = (
        params[5]['status'] in ('watch','risk')
        and 'Нет дат отправки' in params[5]['summary']
    )
    p6_night_stress = params[5]['status'] in ('watch','risk') and not p6_pure_missing
    score_params = [p for idx,p in enumerate(params) if not (idx==5 and p6_pure_missing)]
    severity = sorted(({'risk':45,'watch':19}.get(p['status'],0) for p in score_params),reverse=True)
    risk = min(100,round(severity[0]+sum(severity[1:])*.35)) if severity else 0
    severe_code_risk = any(params[k]['status']=='risk' for k in (0,1,2,3))
    if severe_code_risk:
        risk = max(55,risk)
    p1_scores = [score(m,'i') for m in months if score(m,'i') is not None]
    p1_drop = round(max(p1_scores)-p1_scores[-1],2) if len(p1_scores)>=2 else 0
    intern_delta = round(p1_scores[-1]-p1_scores[0],2) if len(p1_scores)>=2 else 0.0
    p1_severe = params[0]['status']=='risk' and (
        p1_drop>=0.8 or (p1_scores and p1_scores[-1]<=3.5) or bool(re.search(r'Смены знака: [3-9]',params[0]['summary']))
    )
    hard_code_risk = p1_severe or any(params[k]['status']=='risk' for k in (1,2,3))
    burnout_supported = False
    if cause=='overload_burnout':
        observations = set()
        for m in months[-3:]:
            classify((m.get('i') or {}).get('t',''),observations)
        behavioural = any(params[k]['status'] in ('risk','watch') for k in (0,3,5))
        negative = any(x is not None and x<-.25 for x in result['sentiment_series'][-3:])
        burnout_supported = len(observations)>=2 or (any(observations) and (behavioural or negative))
    if result['retention_intent']=='leave' or (mode=='offline_rules' and burnout_supported):
        risk = max(65,risk)
    if mode=='offline_rules' and cause=='overqualified_boredom' and params[7]['status'] in ('risk','watch'):
        risk = max(55,risk)
    growth = params[0]['status']=='growth' or result['offer_readiness']=='ready'
    status = 'risk' if risk>=55 else 'watch' if risk>=19 else 'growth' if growth else 'ok'
    # Calibrate LLM verdict with asymmetric safety: LLM+arbiter can refine watch vs risk and ok vs growth,
    # while never erasing a severe code-proven crash (P1 severe drop/swing, P2/P3/P4 risk, night burnout, or leave).
    if mode!='offline_rules':
        if cause!='none' and status in ('ok','growth'):
            status = 'watch'
            risk = max(25,risk)
        if rec_status=='risk':
            status = 'risk'
            risk = max(60,risk)
        elif rec_status=='watch':
            l1_risk = (not verifier_used) and params[6]['status']=='risk'
            if not hard_code_risk and result['retention_intent']!='leave' and not l1_risk and not (
                cause=='overload_burnout' and p6_night_stress):
                status = 'watch'
                risk = max(25,min(48,risk))
        elif rec_status in ('ok','growth'):
            if not hard_code_risk and cause=='none' and result['retention_intent']!='leave' and not any(
                params[k]['status'] in ('risk','watch') for k in (0,1,2,3)):
                is_growth = params[0]['status']=='growth' or (
                    rec_status=='growth' and result['offer_readiness']=='ready' and intern_delta>=0.2)
                status = 'growth' if is_growth else 'ok'
                risk = min(15,risk)
    if verifier_used:
        warnings.append('Выполнена 2-ступенчатая допроверка спорного кейса (контролёр LLM).')
    ia, lights, episodes, evidence = item_analysis(months,settings['thresholds'])
    q_mode = ia['questionnaire_mode'] and bool(lights) and lights[-1]['light']!='none'
    arbitrated = False
    if q_mode and mode=='offline_rules' and result['retention_intent']!='leave':
        # Full 7+6-item questionnaire: the item-level traffic light of the latest checkpoint is the arbiter;
        # P/L parameters stay as diagnostics. Data-collection (P4/P6) and leave-intent signals are never downgraded.
        arbitrated = True
        light = lights[-1]['light']
        behavioural = any(params[k]['status'] in ('watch','risk') for k in (3,5))
        if light=='red':
            status,risk = 'risk',max(60,risk)
        elif light=='yellow' or behavioural:
            status,risk = 'watch',max(25,min(48,risk))
        else:
            status,risk = ('growth' if growth else 'ok'),min(risk,12)
        if status in ('ok','growth'):
            cause_for_label = 'none'
    if q_mode and mode=='offline_rules':
        result['hr_action'] = evidence['actions'][0]
    if lights and lights[-1]['score_intern'] is None and lights[-1]['score_mentor'] is not None:
        if lights[-1]['light']=='red':
            status,risk = 'risk',max(60,risk)
        elif lights[-1]['light']=='yellow' and status in ('ok','growth'):
            status,risk = 'watch',max(25,risk)
    if not ia['questionnaire_mode']:
        sync_latest_light(lights,months,status)
    peak = next((p for level in ('risk','watch','growth') for p in params if p['status']==level),None)
    short_map = {
        'P1': 'Рост' if peak and peak['status']=='growth' else 'Спад / качели',
        'P2': 'Перекос', 'P3': 'Разрыв пары', 'P4': 'Сухие ответы',
        'P5': 'Копипаст', 'P6': 'Пропуски', 'L1': 'Риск по тексту',
        'L2': 'Маскировка', 'L3': 'Остывание', 'L4': 'Слепая зона',
        'L5': 'Готов к офферу' if peak and peak['status']=='growth' else 'Плато задач',
        'L6': 'Риск ухода' if peak and peak['status']=='risk' else 'Хочет остаться'
    }
    key,short = {'overload_burnout':('burnout','Перегрузка'),'overqualified_boredom':('boredom','Скука'),
                 'no_feedback':('no_feedback','Нет фидбека'),'skill_gap':('skill_gap','Пробел навыка')
                 }.get(cause_for_label,(peak['id'] if peak else 'stable',short_map.get(peak['id'],'Стабильно') if peak else 'Стабильно'))
    label = LABELS[cause_for_label] if cause_for_label!='none' else (peak['title'] if peak else 'Стабильно')
    i,m = (next((score(row,side) for row in reversed(months) if score(row,side) is not None),None)
           for side in ('i','m'))
    gap = next((round(score(row,'i')-score(row,'m'),2) for row in reversed(months)
                if None not in (score(row,'i'),score(row,'m'))),None)
    def average(side):
        values = [score(x,side) for x in months if score(x,side) is not None]
        return round(mean(values),2) if values else None
    counts = completeness(months)
    warnings.extend(f"{p['id']}: {p['summary']}" for p in params if p['status']=='insufficient_data')
    if counts['both']<len(months):
        warnings.append('В части месяцев отсутствует анкета одной или обеих сторон.')
    if not months or all(x['status']=='insufficient_data' for x in params):
        summary = 'Данных пока недостаточно для вывода о динамике. Уточните состав анкет.'
    else:
        summary = (f'По анкетам стоит проверить гипотезу «{label}». ' if cause_for_label!='none' else '') + (
            peak['summary'] if peak else 'Выраженных сигналов риска в доступных анкетах нет.')
        if q_mode:
            summary = evidence['summary']
    lead = lead_time(months,settings['thresholds'],result['sentiment_series'])
    analysis = dict(**result,lead_time_months=lead, status=status, risk_score=risk, primary_signal=dict(key=key,label=label,short=short),
        cause_label=LABELS[cause],last_intern_score=i,last_mentor_score=m,gap=gap,
        avg_intern=average('i'),avg_mentor=average('m'),completeness=counts,summary=summary,quotes=quotes,
        parameters=params,pii_total_redacted=sum((x.get(side) or {}).get('pii_hits',0) for x in months for side in ('i','m')),
        engine_mode=mode,model_name=model,processing_ms=ms(start),data_warnings=warnings)
    if emit_new_fields():
        def verified(items):
            return verify_quotes([dict(role=q['role'],month=q['month'],text=q['text']) for q in items],months)
        analysis.update(
            monthly_traffic_light=[dict({k:x[k] for k in LIGHT_KEYS if k!='quotes'},quotes=verified(x['quotes']))
                                   for x in lights],
            episodes=[{k:v for k,v in e.items() if not k.startswith('_')} for e in episodes],
            evidence_basis=dict(evidence,quotes=verified(evidence['quotes'])),
            item_analysis=ia,
            probable_diagnosis=probable_diagnosis(months,ia,lights,episodes,cause=cause_for_label,status=status,
                                                  alignment=result['pair_alignment'],actions=evidence['actions']),
            trend_vector=trend_vector(lights,episodes))
    return analysis,times


def chat(pair,question):
    start = perf_counter()
    a = pair['analysis']
    q = question.lower()
    match = re.search(r'\b([pl][1-6])\b',q)
    evidence = a['quotes']
    period = next((m for m in reversed(pair['months']) if re.search(
        r'\b'+('ма[йея]' if m['month_label'].lower()=='май' else re.escape(m['month_label'].lower())),
        q)),None)
    if match:
        p = next(p for p in a['parameters'] if p['id']==match[1].upper())
        answer = f"{p['title']}. {p['value_text']}. {p['summary']}"
        evidence = [x for x in evidence if x['text']==p['quote']]
    elif period:
        facts, candidates = [], []
        for side,role,title in [('i','intern','Стажёр'),('m','mentor','Наставник')]:
            entry = period[side]
            rating = (entry or {}).get('s')
            facts.append(f'{title} — '+('анкета отсутствует' if entry is None else
                         'оценка отсутствует' if rating is None else f'{rating:g} из 5'))
            if entry and entry['t'].strip():
                candidates.append(dict(role=role,month=period['month_label'],text=sentences(entry['t'])[0][:350]))
        answer = f"{period['month_label']}. "+'. '.join(facts)+'.'
        evidence = verify_quotes(candidates,[period])
    elif re.search('заметк|сколько встреч|встреч назнач|сколько опрос|опрос отправ',q):
        answer = (f"В карточке пары заметок — {len(pair['notes'])}, встреч — {len(pair['meetings'])}, "
                  f"уточняющих опросов — {len(pair['surveys'])}.")
        evidence = []
    elif re.search('вопрос|спросить|делать|действ|встреч',q):
        answer = a['hr_action']+' '+' '.join(a['hr_questions'])
    elif re.search('остан|уйти|оффер|штат|найм',q):
        answer = ' '.join(a['parameters'][k]['summary'] for k in (10,11))
    elif re.search('сдач|пропуск|дисциплин',q):
        p = a['parameters'][5]
        answer = p['value_text']+'. '+p['summary']
        evidence = []
    elif re.search('наставник|разрыв|ножниц',q):
        answer = a['parameters'][2]['value_text']+'. '+a['parameters'][9]['summary']
        evidence = sorted(evidence,key=lambda item:item['role']!='mentor')
    else:
        s = a['last_intern_score']
        answer = (f'Последняя оценка стажёра — {s:g}. ' if s is not None else '')+a['summary']+' '+a['hr_action']
    evidence = evidence[:2]
    if evidence:
        answer += f" В анкете за {evidence[0]['month']}: «{evidence[0]['text']}»."
    return dict(answer=answer,quotes=evidence,engine_mode='offline_rules',processing_ms=ms(start))

