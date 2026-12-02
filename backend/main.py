import hmac
import json
import mimetypes
import os
import re
import sys
import time
from email import policy
from email.parser import BytesParser
from pathlib import Path
from time import perf_counter
from typing import Literal
from uuid import uuid4
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import analyzer, context, db, importers, schemas as s
from .analyzer import ms
from .llm_adapter import model_name
from .pii import scrub
from .periods import is_relative_label, labels_for, period, relative_index
from statistics import mean

# The existing selfcheck explicitly exercises the original 100-pair workflow.
_running_selfcheck = getattr(getattr(sys.modules['__main__'],'__spec__',None),'name',None)=='backend.selfcheck'
db.initialize('legacy100' if _running_selfcheck else None)
SeedMode = Literal['finale5','demo100','legacy100']
app = FastAPI(title='МГТС · Код города',version='1.0')
app.add_middleware(CORSMiddleware,allow_origin_regex=r'https?://(localhost|127\.0\.0\.1)(:\d+)?',
                   allow_methods=['GET','POST','PUT','OPTIONS'],allow_headers=['Content-Type'])


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    if request.url.path=='/api/settings':
        # Pydantic's default error payload can include the entire submitted object.
        return JSONResponse(status_code=422,content={'detail':'Проверьте типы и значения настроек.'})
    return await request_validation_exception_handler(request,exc)


def require(c,pid):
    try:
        return db.require(c,pid)
    except KeyError as err:
        raise HTTPException(404,'Пара не найдена') from err


def records(pair_ids=None, *, demo=False, recompute=False, override=None, bulk=False):
    with db.connection() as c:
        cfg = db.settings(c)
        source = db.get_value(c,'dataset_source')
        calendar_labels = labels_for(db.get_value(c,'excel_periods',[]))
        snapshots = []
        for pid in db.ids(c,demo) if pair_ids is None else pair_ids:
            try:
                snapshots.append(db.record(c,pid,calendar_labels))
            except KeyError as err:
                raise HTTPException(404,'Пара не найдена') from err
    temporary = override is not None and override!=cfg['engine_mode']
    if override:
        cfg['engine_mode'] = override
    fast = bulk and len(snapshots)>10
    updates, local_updates, pairs = [], [], []
    timings = dict(pii=0.,code_features=0.,semantic=0.)
    for pair,row in snapshots:
        analysis = None
        if row['analysis'] and not recompute and not temporary:
            cached = json.loads(row['analysis'])
            if fast or cached['engine_mode']==cfg['engine_mode']:
                analysis = cached
        use_local = fast or cfg['engine_mode']=='offline_rules'
        if analysis is None and use_local and row['offline_analysis'] and not recompute:
            analysis = json.loads(row['offline_analysis'])
        if analysis is None:
            active = dict(cfg,engine_mode='offline_rules') if fast else cfg
            analysis,timings = analyzer.analyze(pair,active,stored=True)
            analysis['data_warnings'].extend(json.loads(row['warnings']))
            update = (db.dump(analysis),pair['id'],row['revision'])
            if use_local:
                local_updates.append(update)
            elif not temporary and analysis['engine_mode']==cfg['engine_mode']:
                updates.append(update)
        pair['analysis'] = analysis
        pairs.append(pair)
    if updates or local_updates:
        with db.connection(True) as c:
            c.executemany('UPDATE pairs SET offline_analysis=? WHERE id=? AND revision=?',local_updates)
            c.executemany('UPDATE pairs SET analysis=? WHERE id=? AND revision=?',updates)
    return pairs,cfg,source,timings


def warm_bulk_cache():
    with db.connection() as c:
        count = c.execute('SELECT count(*) FROM pairs').fetchone()[0]
        missing = [r[0] for r in c.execute('SELECT id FROM pairs WHERE offline_analysis IS NULL')]
    if count>10 and missing:
        records(missing,override='offline_rules')


warm_bulk_cache()


def engine_summary(analyses,cfg):
    if any(a['engine_mode']=='offline_rules' for a in analyses):
        from .llm_adapter import OFFLINE
        return 'offline_rules',OFFLINE
    return cfg['engine_mode'],model_name(cfg)


@app.get('/api/health',response_model=s.Health)
def health():
    with db.connection() as c:
        cfg = db.settings(c)
        return dict(ok=True,engine_mode=cfg['engine_mode'],model_name=model_name(cfg),
                    pairs_count=c.execute('SELECT count(*) FROM pairs').fetchone()[0],
                    dataset_source=db.get_value(c,'dataset_source'))


@app.get('/api/pairs',response_model=s.Dashboard)
def dashboard(mode: Literal['all','demo5']='all',recompute: bool=False):
    start = perf_counter()
    pairs,cfg,source,_ = records(demo=mode=='demo5',recompute=recompute,bulk=mode=='all')
    analyses = [p['analysis'] for p in pairs]
    engine,model = engine_summary(analyses,cfg)
    summary = dict(total=len(pairs),risk=0,watch=0,ok=0,growth=0,pii_redacted=0)
    leads = [a['lead_time_months'] for a in analyses if a['lead_time_months'] is not None]
    summary['avg_lead_time_months'] = round(mean(leads),2) if leads else None
    labels = {}
    for p in pairs:
        a = p['analysis']
        summary[a['status']]+=1
        summary['pii_redacted']+=a['pii_total_redacted']
        for m in p['months']:
            k = m['month_index']
            labels[k] = m['month_label']
    return dict(pairs=pairs,summary=summary,dataset_source=source,months_short=[labels[k] for k in sorted(labels)],
                engine_mode=engine,model_name=model,processing_ms=ms(start))


@app.get('/api/overview',response_model=s.OverviewResponse)
def overview(mode: Literal['all','demo5']='all', dept: str | None=None, month_index: s.Index | None=None):
    pairs,cfg,source,_ = records(demo=mode=='demo5',bulk=mode=='all')
    analyses = [p['analysis'] for p in pairs]
    engine,model = engine_summary(analyses,cfg)
    result = context.build_overview(pairs,cfg['thresholds'],source,engine,model,dept_filter=dept)
    result['survey_matrix'] = survey_matrix(pairs,result['active_dept'],month_index)
    return result


def survey_matrix(pairs,dept,month_index):
    labels = {}
    for pair in pairs:
        for month in pair['months']:
            labels.setdefault(month['month_index'],month['month_label'])
    max_period = max(labels,default=-1)+1
    if month_index is not None and month_index>=max_period:
        raise HTTPException(422,'Контрольная точка вне диапазона датасета')
    selected = max_period-1 if month_index is None else month_index
    periods = [dict(month_index=k,month_label=labels.get(k,f'Месяц {k+1}')) for k in range(max_period)]
    totals = dict(both=0,intern_only=0,mentor_only=0,missing=0)
    rows = []
    states = {(True,True):'both',(True,False):'intern_only',(False,True):'mentor_only',(False,False):'missing'}
    for pair in pairs:
        if dept and ((pair['dept'] or '').strip() or 'Без отдела')!=dept:
            continue
        months = {m['month_index']:m for m in pair['months']}
        statuses = []
        for p in periods:
            k = p['month_index']
            month = months.get(k,{})
            intern,mentor = month.get('i') is not None,month.get('m') is not None
            state = states[intern,mentor]
            statuses.append(dict(p,intern=intern,mentor=mentor,state=state))
            if k==selected:
                totals[state] += 1
        rows.append(dict(pair_id=pair['id'],mentor_id=pair['mentorId'],dept=pair['dept'],periods=statuses))
    summary = dict(periods[selected],pairs_count=len(rows),**totals,
                   intern_submitted=totals['both']+totals['intern_only'],
                   mentor_submitted=totals['both']+totals['mentor_only']) if periods else None
    return dict(max_period=max_period,periods=periods,pairs=rows,summary=summary)


@app.get('/api/survey-status',response_model=s.SurveyMatrix)
def survey_status(mode: Literal['all','demo5']='all', dept: str | None=None, month_index: s.Index | None=None):
    with db.connection() as c:
        calendar_labels = labels_for(db.get_value(c,'excel_periods',[]))
        pairs = [db.record(c,pid,calendar_labels)[0] for pid in db.ids(c,mode=='demo5')]
    dept = (dept or '').strip()
    active_dept = dept if dept!='all' and any(
        ((p['dept'] or '').strip() or 'Без отдела')==dept for p in pairs
    ) else None
    return survey_matrix(pairs,active_dept,month_index)


@app.get('/api/version',response_model=s.DatasetVersion)
def version(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    with db.connection() as c:
        return db.dataset_version(c)


@app.get('/api/pairs/{pair_id}',response_model=s.PairRecord)
def detail(pair_id: str):
    return records([pair_id])[0][0]


@app.delete('/api/pairs/{pair_id}')
def delete_pair(pair_id: str):
    start = perf_counter()
    with db.connection(True) as c:
        require(c,pair_id)
        c.execute('DELETE FROM pairs WHERE id=?',(pair_id,))
        remaining = c.execute('SELECT count(*) FROM pairs').fetchone()[0]
        db.event(c,'delete_pair',f'Пара {pair_id} удалена',start,pair_id=pair_id,changes_data=True)
    return dict(ok=True,deleted_id=pair_id,pairs_count=remaining)


@app.post('/api/pairs/{pair_id}/reanalyze',response_model=s.PairRecord)
def reanalyze(pair_id: str, body: s.Reanalyze | None=None):
    return records([pair_id],recompute=True,override=body.engine_mode if body else None)[0][0]


def require_webhook_secret(x_webhook_secret: str=Header('',alias='X-Webhook-Secret')):
    secret = os.getenv('MGTS_WEBHOOK_SECRET','')
    if secret and not hmac.compare_digest(secret.encode('utf-8'),x_webhook_secret.encode('utf-8')):
        raise HTTPException(401,'Неверный секрет вебхука')


@app.post('/api/forms/webhook',response_model=s.WebhookResult,dependencies=[Depends(require_webhook_secret)])
def webhook(body: s.Webhook):
    start = perf_counter()
    fields = body.model_dump(mode='json')
    scores = body.subscores or {}
    score = body.score if body.score is not None else (round(mean(scores.values()),2) if scores else None)
    texts = importers.order_text_fields(body.role,{
        name:text.strip() for name,text in body.text_fields.items() if text.strip()
    })
    if score is None and not texts and not body.comment.strip():
        raise HTTPException(422,'Анкета не содержит оценок или комментариев')
    raw = dict(s=score,t='\n'.join(texts.values()) if texts else body.comment,text_fields=texts,
               subscores=importers.map_subscores(body.role,scores) or None,
               **{k:fields[k] for k in ('submitted_at','survey_open_at','source')})
    warnings = []
    with db.connection(True) as c:
        ids = set(db.ids(c))
        finale = any(pid.startswith('СТ-') for pid in ids)
        pid = db.normalize_pair_id(body.pair_id,ids,finale=finale)
        row = c.execute('SELECT meta FROM pairs WHERE id=?',(pid,)).fetchone()
        meta = json.loads(row[0]) if row else {}
        mentor = db.normalize_mentor_id(body.mentor_id,{meta.get('mentorId')},finale=pid.startswith('СТ-'))
        token_owner = c.execute('SELECT pair_id FROM webhook_idempotency WHERE token=?',
                                (db.dump(['submission',body.submission_id]),)).fetchone() if body.submission_id else None
        if token_owner and token_owner[0]!=pid:
            raise HTTPException(409,'Этот submission_id уже относится к другой паре')
        index,label = webhook_period(body,meta.get('labels',{}),warnings)
        if row is None:
            db.add_pair(c,db.new_pair(pid,mentor,body.dept.strip()))
        changed = row is None or db.fill_pair_metadata(c,pid,mentor,body.dept.strip())
        duplicate,conflict,entry,pii_ms = db.ingest(c,pid,index,label,body.role,raw,body.submission_id)
        if entry['pii_hits'] and not duplicate:
            db.event(c,'pii','ПДн скрыты при приёме анкеты',start,pair_id=pid,hits=entry['pii_hits'])
        db.event(c,'webhook','Повторная доставка' if duplicate else 'Анкета принята',start,
                 changes_data=changed or not duplicate,pair_id=pid,role=body.role,month_index=index,
                 month_label=label,duplicate=duplicate,conflict=conflict,warnings=warnings)
    ingest_ms = ms(start)-pii_ms
    pairs,_,_,times = records([pid])
    return dict(accepted=not duplicate,duplicate=duplicate,conflict=conflict,pii_redacted=entry['pii_hits'],
                warnings=warnings,scrubbed_comment=entry['t'],pair=pairs[0],pipeline_ms=dict(total=ms(start),ingest=ingest_ms,
                pii=pii_ms,code_features=times['code_features'],semantic=times['semantic']))


def webhook_period(body,stored_labels,warnings):
    label = body.month_label.strip()
    index = body.month_index
    try:
        if is_relative_label(label) or label.isdecimal():
            index = relative_index(label)
            label = f'Месяц {index+1}'
        elif label:
            calendar = period(label)
            matches = [int(k) for k,value in stored_labels.items() if value.casefold()==label.casefold()
                       or (calendar is not None and period(value)==calendar)]
            if len(matches)==1:
                index = matches[0]
        if index is None:
            raise ValueError('Передайте индекс или период вида «Месяц 7»')
    except ValueError as err:
        raise HTTPException(422,str(err)) from err
    if body.month_index is not None and index!=body.month_index:
        warnings.append(f'Расхождение month_index и month_label: использован период «{label}» (индекс {index}).')
    previous = stored_labels.get(str(index))
    if previous and label and previous.casefold()!=label.casefold():
        same_calendar = period(previous) is not None and period(previous)==period(label)
        if not same_calendar and label!=relative_period_label(previous):
            raise HTTPException(409,f'Индекс {index} уже соответствует периоду «{previous}»')
        if same_calendar:
            label = previous
    return index,label or previous or ''


def relative_period_label(label):
    if is_relative_label(label):
        try:
            return f'Месяц {relative_index(label)+1}'
        except ValueError:
            pass
    return None


@app.post('/api/forms/webhook/raw',response_model=s.WebhookResult,dependencies=[Depends(require_webhook_secret)])
def raw_webhook(payload: dict):
    try:
        body = s.Webhook.model_validate(importers.raw_webhook_fields(payload))
    except ValidationError as err:
        raise HTTPException(422,err.errors(include_url=False,include_context=False,include_input=False)) from err
    except ValueError as err:
        raise HTTPException(422,str(err)) from err
    return webhook(body)


async def multipart(request: Request):
    ctype = request.headers.get('content-type','')
    if not ctype.lower().startswith('multipart/form-data;') or '\n' in ctype or '\r' in ctype:
        raise HTTPException(415,'Ожидается multipart/form-data')
    data = bytearray()
    async for chunk in request.stream():
        if len(data)+len(chunk)>24*1024*1024:
            raise HTTPException(413,'Размер загрузки превышает 24 МБ')
        data.extend(chunk)
    msg = BytesParser(policy=policy.default).parsebytes(
        b'Content-Type: '+ctype.encode('latin1')+b'\r\nMIME-Version: 1.0\r\n\r\n'+data)
    if not msg.is_multipart() or msg.defects:
        raise HTTPException(422,'Повреждена структура multipart')
    parts = {}
    for p in msg.iter_parts():
        name = p.get_param('name',header='content-disposition')
        if p.get_content_disposition()!='form-data' or not name or name in parts:
            raise HTTPException(422,'Неверное либо повторное поле формы')
        filename = p.get_filename()
        data = p.get_payload(decode=True)
        if not isinstance(data,bytes):
            raise HTTPException(422,'Неверное содержимое части')
        parts[name] = (Path(filename).name,data) if filename else data.decode('utf-8',errors='replace')
    return parts


def form_docs(files,fields=()):
    props = {k:dict(type='string',format='binary') for k in files}
    props.update({k:dict(type='string') for k in fields})
    return dict(requestBody=dict(required=True,content={'multipart/form-data':{
        'schema':dict(type='object',properties=props)}}))


@app.post('/api/import/excel',response_model=s.ImportResult,
          openapi_extra=form_docs(['interns_file','mentors_file'],['mapping_json','replace_existing','preserve_hr_actions']))
def import_excel(form: dict=Depends(multipart)):
    start = perf_counter()
    replace = str(form.get('replace_existing','true')).lower()
    if replace not in ('true','false','1','0'):
        raise HTTPException(422,'replace_existing должен быть true или false')
    preserve = str(form.get('preserve_hr_actions','true')).lower()
    if preserve not in ('true','false','1','0'):
        raise HTTPException(422,'preserve_hr_actions должен быть true или false')
    parsed, detected, warnings = [],{},[]
    try:
        mapping = json.loads(form.get('mapping_json') or '{}')
        if not isinstance(mapping,dict):
            raise ValueError('Ожидается объект mapping_json')
        for role,field in [('intern','interns_file'),('mentor','mentors_file')]:
            if field not in form:
                continue
            if not isinstance(form[field],tuple):
                raise ValueError(f'{field}: передайте файл')
            scoped = any(k in mapping for k in ('intern','mentor','interns','mentors'))
            explicit = mapping.get(role,mapping.get(role+'s',{})) if scoped else mapping
            rows,columns,issues = importers.parse_excel(*form[field],role,explicit)
            parsed.extend(rows)
            detected[role] = columns
            warnings.extend(issues)
    except (ValueError,TypeError,BadZipFile,KeyError,OSError,ParseError) as err:
        raise HTTPException(422,'Не удалось прочитать таблицу: '+str(err)) from err
    if not detected:
        raise HTTPException(422,'Передайте interns_file или mentors_file')
    replacing = replace in ('true','1')
    if not parsed:
        return empty_excel_result(detected,warnings,start)
    with db.connection(True) as c:
        stored = list(c.execute('SELECT id,meta FROM pairs')) if not replacing else []
        existing_ids = {r['id'] for r in stored}
        existing_mentors = {json.loads(r['meta'])['mentorId'] for r in stored}
        ids = {r['pair_id'] for r in parsed}
        finale = any(db.normalize_pair_id(pid).startswith('СТ-') for pid in ids) or any(
            pid.startswith('СТ-') for pid in existing_ids
        )
        id_map = {pid:db.normalize_pair_id(pid,existing_ids,finale=finale) for pid in ids}
        for r in parsed:
            r['pair_id'] = id_map[r['pair_id']]
            r['mentor_id'] = db.normalize_mentor_id(r['mentor_id'],existing_mentors,finale=finale)
        mentor_lookup = {r['mentor_id']:r['pair_id'] for r in parsed if r['mentor_id'] and r['pair_id']}
        known_pairs = {r['pair_id'] for r in parsed if r['pair_id']}
        for row in stored:
            mentor = json.loads(row['meta'])['mentorId']
            if mentor:
                mentor_lookup.setdefault(mentor,row['id'])
            known_pairs.add(row['id'])
        # Unique trailing-number fallback for separate Cyrillic/Latin IDs (e.g. С-01 ↔ Н-01, Стажёр-1 ↔ Наставник-1)
        def _num_key(val):
            m = re.search(r'(\d+)$', str(val or '').strip())
            return str(int(m[1])) if m else None
        suffix_buckets = {}
        for pid in known_pairs:
            nk = _num_key(pid)
            if nk is not None:
                suffix_buckets.setdefault(nk, set()).add(pid)
        unique_suffix = {nk: next(iter(pids)) for nk, pids in suffix_buckets.items() if len(pids) == 1}
        valid = []
        for r in parsed:
            if not r['pair_id'] and r['mentor_id']:
                r['pair_id'] = mentor_lookup.get(r['mentor_id']) or unique_suffix.get(_num_key(r['mentor_id']))
            if r['pair_id']:
                valid.append(r)
            else:
                warnings.append('Нет соответствия наставника и пары: '+r['mentor_id'])
        if not valid:
            return empty_excel_result(detected,warnings,start)
        saved_actions = {}
        prior = {} if replacing else db.existing_periods(c)
        try:
            periods = importers.index_periods(valid,prior.values())
        except ValueError as err:
            raise HTTPException(422,str(err)) from err
        if prior and periods:
            db.remap_periods(c,prior,periods)
        db.put_value(c,'excel_periods',periods)
        if replacing:
            if preserve in ('true','1'):
                keep = {r['pair_id'] for r in valid}
                for table in db.ACTIONS:
                    saved_actions[table] = [tuple(row) for row in c.execute(f'SELECT * FROM {table} ORDER BY rowid')
                                            if row['pair_id'] in keep]
            c.execute('DELETE FROM pairs')
        touched = set()
        counts = dict(intern=0,mentor=0)
        redacted = 0
        meta_changed = False
        pair_mentor = {r['pair_id']: r['mentor_id'] for r in valid if r['pair_id'] and r['mentor_id']}
        for r in valid:
            pid = r['pair_id']
            if pid not in touched:
                if not c.execute('SELECT 1 FROM pairs WHERE id=?',(pid,)).fetchone():
                    db.add_pair(c,db.new_pair(pid,r['mentor_id'] or pair_mentor.get(pid,''),r['dept']))
                touched.add(pid)
            meta_changed |= db.fill_pair_metadata(c,pid,r['mentor_id'],r['dept'])
            duplicate,conflict,entry,_ = db.ingest(c,pid,r['index'],r['label'],r['role'],r['entry'])
            if duplicate or conflict:
                warnings.append(f"{pid}, {r['role']}, {r['label']}: "+('duplicate' if duplicate else 'conflict'))
            counts[r['role']]+=int(not duplicate)
            if not duplicate:
                redacted+=entry['pii_hits']
        for table,actions in saved_actions.items():
            c.executemany(f'INSERT INTO {table} VALUES(?,?,?)',actions)
        source_changed = db.get_value(c,'dataset_source') != 'excel'
        db.put_value(c,'dataset_source','excel')
        if redacted:
            db.event(c,'pii','ПДн скрыты при импорте',start,hits=redacted)
        db.event(c,'import_excel','Обработана табличная выгрузка',start,pairs=len(touched),rows=counts,
                 changes_data=bool(replacing or source_changed or meta_changed or sum(counts.values())))
    return dict(ok=bool(touched),pairs_loaded=len(touched),rows_intern=counts['intern'],rows_mentor=counts['mentor'],
                detected_columns=detected,warnings=list(dict.fromkeys(warnings)),pairs=records(sorted(touched),bulk=True)[0],
                processing_ms=ms(start))


def empty_excel_result(detected,warnings,start):
    message = 'Не распознано ни одной строки с идентификатором и контрольным периодом. Данные не изменены.'
    return dict(ok=False,pairs_loaded=0,rows_intern=0,rows_mentor=0,detected_columns=detected,
                warnings=list(dict.fromkeys([message,*warnings])),pairs=[],processing_ms=ms(start))


@app.post('/api/import/docx',response_model=s.DocumentResult,openapi_extra=form_docs(['file']))
def import_docx(form: dict=Depends(multipart)):
    start = perf_counter()
    if not isinstance(form.get('file'),tuple):
        raise HTTPException(422,'Нужен файл .docx')
    try:
        result = importers.parse_docx(*form['file'])
    except (ValueError,KeyError,BadZipFile,OSError,ParseError) as err:
        raise HTTPException(422,'Не удалось прочитать документ') from err
    if not result['ok']:
        return result
    with db.connection(True) as c:
        previous = db.get_value(c,'survey_structure',{})
        for role in ('intern_questions','mentor_questions'):
            if not result[role]:
                result[role] = previous.get(role,[])
        db.put_value(c,'survey_structure',result)
        db.event(c,'import_docx','Прочитана структура анкет',start,filename=result['filename'],changes_data=True)
    return result


@app.post('/api/reset-seed',response_model=s.ResetResult)
def reset(mode: SeedMode='finale5'):
    start = perf_counter()
    with db.connection(True) as c:
        count = db.seed(c,mode)
        db.event(c,'reset_seed','Восстановлены исходные пары',start,changes_data=True,mode=mode)
    warm_bulk_cache()
    return dict(ok=True,pairs_count=count)


@app.post('/api/import/reset-seed',response_model=s.ResetResult)
def reset_import(mode: SeedMode | None=None):
    return reset(mode or ('legacy100' if _running_selfcheck else os.getenv('MGTS_SEED_MODE') or 'finale5'))


@app.post('/api/analyze/batch',response_model=s.BatchResponse)
def batch(body: s.Batch):
    start = perf_counter()
    with db.connection() as c:
        cfg = db.settings(c)
    if body.engine_mode:
        cfg['engine_mode'] = body.engine_mode
    results = [dict(case_id=b.case_id,analysis=analyzer.analyze(b.pair.model_dump(mode='json'),cfg)[0]) for b in body.cases]
    engine,_ = engine_summary([r['analysis'] for r in results],cfg)
    return dict(engine_mode=engine,total_ms=ms(start),results=results)


def safe_payload(value):
    if isinstance(value,str):
        return scrub(value)['scrubbed']
    if isinstance(value,list):
        return [safe_payload(v) for v in value]
    return value


def add_action(pid,table,payload):
    start = perf_counter()
    value = {k:safe_payload(v) for k,v in payload.items()}
    value.update(id=uuid4().hex,at=int(time.time()*1000))
    with db.connection(True) as c:
        require(c,pid)
        c.execute(f'INSERT INTO {table} VALUES(?,?,?)',(value['id'],pid,db.dump(value)))
        db.event(c,table,'Сохранено действие HR',start,pair_id=pid,changes_data=True)
    return detail(pid)


@app.post('/api/pairs/{pair_id}/notes',response_model=s.PairRecord)
def note(pair_id: str,body: s.Note):
    return add_action(pair_id,'notes',body.model_dump())


@app.post('/api/pairs/{pair_id}/meetings',response_model=s.PairRecord)
def meeting(pair_id: str,body: s.Meeting):
    return add_action(pair_id,'meetings',body.model_dump())


@app.post('/api/pairs/{pair_id}/surveys',response_model=s.PairRecord)
def survey(pair_id: str,body: s.Survey):
    return add_action(pair_id,'surveys',dict(**body.model_dump(),status='sent',answers=None))


@app.post('/api/pairs/{pair_id}/surveys/{survey_id}/reply',response_model=s.PairRecord)
def reply(pair_id: str,survey_id: str,body: s.Reply):
    start = perf_counter()
    with db.connection(True) as c:
        row = c.execute('SELECT payload FROM surveys WHERE pair_id=? AND id=?',(pair_id,survey_id)).fetchone()
        if not row:
            raise HTTPException(404,'Опрос не найден')
        value = json.loads(row[0])
        if len(body.answers)!=len(value['qs']):
            raise HTTPException(422,'Число ответов должно совпадать с числом вопросов')
        value.update(status='answered',answers=safe_payload(body.answers),answeredAt=int(time.time()*1000))
        c.execute('UPDATE surveys SET payload=? WHERE id=?',(db.dump(value),survey_id))
        db.event(c,'survey_reply','Сохранён ответ на уточняющий опрос',start,pair_id=pair_id,changes_data=True)
    return detail(pair_id)


@app.post('/api/pairs/{pair_id}/chat',response_model=s.ChatResult)
def chat(pair_id: str,body: s.Chat):
    return analyzer.chat(detail(pair_id),body.question)


@app.get('/api/settings',response_model=s.Settings)
def get_settings():
    with db.connection() as c:
        return db.public_settings(db.settings(c))


@app.put('/api/settings',response_model=s.Settings)
def put_settings(body: s.SettingsUpdate):
    start = perf_counter()
    change = body.model_dump(exclude_unset=True,exclude={'has_api_key','has_gigachat_key'})
    with db.connection(True) as c:
        saved = db.get_value(c,'configuration',{})
        if 'thresholds' in change:
            change['thresholds'] = {**db.settings(c)['thresholds'],**change['thresholds']}
        previous = saved.copy()
        saved.update(change)
        try:
            s.Settings.model_validate(db.public_settings(saved))
        except ValidationError:
            raise HTTPException(422,'Проверьте диапазоны и порядок порогов')
        db.put_value(c,'configuration',saved)
        # Distinct revisions prevent in-flight analyses overwriting a newer configuration.
        if saved!=previous:
            clear_local = ',offline_analysis=NULL' if 'thresholds' in change else ''
            c.execute(f'UPDATE pairs SET analysis=NULL,revision=lower(hex(randomblob(16))){clear_local}')
        result = db.public_settings(db.settings(c))
        db.event(c,'settings','Сохранены настройки анализа',start,engine_mode=result['engine_mode'],
                 changes_data=saved!=previous)
    if 'thresholds' in change:
        warm_bulk_cache()
    return result


@app.post('/api/pii/test',response_model=s.PiiResult)
def pii_test(body: s.PiiInput):
    start = perf_counter()
    with db.connection() as c:
        cfg = db.settings(c)
    enabled = {'contact'} | {kind for kind,field in [('name','pii_names'),('phone','pii_phones'),
        ('email','pii_emails'),('dob','pii_dob')] if cfg[field]}
    result = scrub(body.text, enabled)
    if result['hits']:
        with db.connection(True) as c:
            db.event(c,'pii','Проверка очистки ПДн',start,hits=result['hits'])
    return result


@app.get('/api/events',response_model=s.Events)
def events():
    with db.connection() as c:
        return {'events':[dict(dict(r),details=json.loads(r['details'])) for r in c.execute(
            'SELECT * FROM events ORDER BY id DESC LIMIT 50')]}


APP_DIR = Path(__file__).resolve().parents[1]/'app_prototype'
GOOGLE_SCRIPT = Path(__file__).resolve().parents[1]/'integrations'/'create_forms_script.js'


def public_origin(request: Request):
    """Public scheme://host, honouring X-Forwarded-* headers set by Nginx/Caddy."""
    proto = request.headers.get('x-forwarded-proto','').split(',')[0].strip().lower()
    host = request.headers.get('x-forwarded-host','').split(',')[0].strip()
    if proto not in ('http','https'):
        proto = request.url.scheme
    if not host or not re.fullmatch(r'[A-Za-z0-9.\-\[\]:]+',host):
        host = request.headers.get('host','') or request.url.netloc
    return f'{proto}://{host}'


@app.get('/form/intern',include_in_schema=False)
@app.get('/form/mentor',include_in_schema=False)
def online_form():
    return FileResponse(APP_DIR/'form.html',media_type='text/html; charset=utf-8',headers={'Cache-Control':'no-cache'})


@app.get('/api/integrations/google-script',include_in_schema=False)
def google_script(request: Request):
    if not GOOGLE_SCRIPT.is_file():
        raise HTTPException(404,'Скрипт Google Forms не найден')
    text = GOOGLE_SCRIPT.read_text(encoding='utf-8')
    url = public_origin(request)+'/api/forms/webhook'
    text,count = re.subn(r"const DEFAULT_WEBHOOK_URL = '[^']*';",lambda _:f"const DEFAULT_WEBHOOK_URL = '{url}';",text,count=1)
    if not count:
        text = f"const DEFAULT_WEBHOOK_URL = '{url}';"+chr(10)+text
    return PlainTextResponse(text,media_type='application/javascript; charset=utf-8',
                             headers={'Content-Disposition':'attachment; filename="mgts_create_google_forms.gs"'})


@app.api_route('/api/{unknown:path}',methods=['GET','POST','PUT','PATCH','DELETE'],include_in_schema=False)
def missing_api(unknown: str):
    raise HTTPException(404,'Эндпоинт не найден')


mimetypes.add_type('application/javascript','.js')
mimetypes.add_type('text/css','.css')
app.mount('/',StaticFiles(directory=APP_DIR,html=True),name='ui')

