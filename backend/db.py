import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from .analyzer import calendar, clean_entry, ms
from .pii import scrub
from .schemas import Settings
from .periods import labels_for, period, reporting_period, resolve_periods
from .seed_data import generate_seed

DEFAULT_PATH = Path(__file__).parent/'data'/'mgts.db'
ACTIONS = ('notes','meetings','surveys')
DDL = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pairs(id TEXT PRIMARY KEY,meta TEXT NOT NULL,revision TEXT NOT NULL,
    analysis TEXT, warnings TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS month_entries(pair_id TEXT NOT NULL REFERENCES pairs(id) ON DELETE CASCADE,
    month_index INTEGER NOT NULL,role TEXT NOT NULL,entry TEXT NOT NULL,content_hash TEXT NOT NULL,
    PRIMARY KEY(pair_id,month_index,role));
CREATE TABLE IF NOT EXISTS webhook_idempotency(token TEXT PRIMARY KEY,pair_id TEXT NOT NULL REFERENCES pairs(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,timestamp TEXT NOT NULL,type TEXT NOT NULL,
    message TEXT NOT NULL,processing_ms REAL NOT NULL,details TEXT NOT NULL);
"""
for table in ACTIONS:
    DDL += f"""CREATE TABLE IF NOT EXISTS {table}(id TEXT PRIMARY KEY,
    pair_id TEXT NOT NULL REFERENCES pairs(id) ON DELETE CASCADE, payload TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_{table}_pair ON {table}(pair_id);"""


def path():
    return Path(os.getenv('MGTS_DB_PATH') or DEFAULT_PATH).resolve()


def dump(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False)


@contextmanager
def connection(write=False):
    c = sqlite3.connect(path(),timeout=30,isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()


def load_env():
    env = Path(__file__).resolve().parents[1]/'.env'
    if env.is_file():
        for line in env.read_text(encoding='utf-8-sig').splitlines():
            name, sep, value = line.strip().partition('=')
            name = name.strip()
            if sep and name.isidentifier():
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                    value = value[1:-1]
                os.environ.setdefault(name, value)


def initialize(seed_mode=None):
    load_env()
    seed_mode = seed_mode or os.getenv('MGTS_SEED_MODE') or 'finale5'
    path().parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(path(),timeout=30) as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript(DDL)
    c.close()
    with connection(True) as c:
        if 'offline_analysis' not in {r[1] for r in c.execute('PRAGMA table_info(pairs)')}:
            c.execute('ALTER TABLE pairs ADD COLUMN offline_analysis TEXT')
        if get_value(c,'dataset_source') is None:
            seed(c,seed_mode)
            event(c,'seed','Загружены исходные анкеты',perf_counter(),changes_data=True,mode=seed_mode)
        if get_value(c,'dataset_version') is None:
            event(c,'version_initialized','Включён учёт версии датасета',perf_counter(),changes_data=True)
        version = hashlib.sha256()
        for module in ('pii.py','features_code.py','llm_adapter.py','analyzer.py','schemas.py','periods.py'):
            version.update(Path(__file__).with_name(module).read_bytes())
        if get_value(c,'analysis_version')!=version.hexdigest():
            for row in c.execute('SELECT rowid,entry FROM month_entries').fetchall():
                old = json.loads(row['entry'])
                new = clean_survey_entry(old)
                if new['t'] != old['t'] or new.get('text_fields') != old.get('text_fields'):
                    new['pii_hits'] += old.get('pii_hits',0)
                    c.execute('UPDATE month_entries SET entry=? WHERE rowid=?',(dump(new),row['rowid']))
            c.execute('UPDATE pairs SET analysis=NULL,offline_analysis=NULL,revision=lower(hex(randomblob(16)))')
            put_value(c,'analysis_version',version.hexdigest())


def get_value(c,key,default=None):
    row = c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
    return json.loads(row[0]) if row else default


def put_value(c,key,value):
    c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,dump(value)))


def settings(c):
    result = Settings().model_dump()
    result['gigachat_scope'] = os.getenv('GIGACHAT_SCOPE') or result['gigachat_scope']
    result.update(get_value(c,'configuration',{}))
    for key in ('llm_base_url','llm_model','llm_api_key'):
        result[key] = result.get(key) or os.getenv('MGTS_'+key.upper(),'')
    result['gigachat_auth_key'] = result.get('gigachat_auth_key') or os.getenv('GIGACHAT_AUTH_KEY','')
    result['has_gigachat_key'] = bool(result['gigachat_auth_key'])
    result['has_api_key'] = bool(result['llm_api_key'])
    return result


def public_settings(settings):
    return {k:v for k,v in settings.items() if k not in ('llm_api_key','gigachat_auth_key')}


def event(c,kind,message,start,*,changes_data=False,**details):
    timestamp = datetime.now(timezone.utc).isoformat()
    processing_ms = ms(start)
    cursor = c.execute('INSERT INTO events(timestamp,type,message,processing_ms,details) VALUES(?,?,?,?,?)',
                       (timestamp,kind,message,processing_ms,dump(details)))
    if changes_data:
        revision = get_value(c,'dataset_version',{}).get('revision',0) + 1
        last = dict(id=cursor.lastrowid,timestamp=timestamp,type=kind,message=message,
                    processing_ms=processing_ms,details=details)
        put_value(c,'dataset_version',dict(revision=revision,updated_at=timestamp,last_event=last))


def dataset_version(c):
    return dict(get_value(c,'dataset_version'),pairs_count=c.execute('SELECT count(*) FROM pairs').fetchone()[0])


def invalidate(c,pair_id):
    c.execute('UPDATE pairs SET revision=?,analysis=NULL,offline_analysis=NULL WHERE id=?',(uuid4().hex,pair_id))


def add_pair(c,pair):
    meta = {k:pair[k] for k in ('id','mentorId','dept','kind','intern','mentor')}
    meta['labels'] = {str(m['month_index']):m['month_label'] for m in pair['months']}
    c.execute('INSERT INTO pairs(id,meta,revision) VALUES(?,?,?)',(pair['id'],dump(meta),uuid4().hex))


def new_pair(pair_id, mentor_id='',dept=''):
    return dict(id=pair_id,mentorId=mentor_id,
                dept=dept,kind='imported',intern=dict(g='m',v=0),mentor=dict(g='m',v=1),months=[])


def normalize_pair_id(value, existing=(), *, finale=False):
    value = str(value or '').strip()
    match = re.fullmatch(r'([scс][tт])[\s\-–—]*(\d{1,3})',value,re.I)
    if not match or not 1<=int(match[2])<=999:
        return value
    n = int(match[2])
    official = f'СТ-{n:03d}'
    legacy = f'ST-{n:02d}'
    cyrillic = any(letter in match[1].lower() for letter in 'ст')
    padded = len(match[2])==3 and match[2].startswith('0')
    if value.upper()==legacy and legacy in existing:
        return legacy
    if official in existing:
        return official
    if value in existing:
        return value
    if legacy in existing and not (cyrillic or padded):
        return legacy
    return official if finale or cyrillic or padded or (n>100 and len(match[2])==3) else legacy


def normalize_mentor_id(value, existing=(), *, finale=False):
    value = str(value or '').strip()
    match = re.fullmatch(r'([hnн]|mn)[\s\-–—]*(\d{1,3})',value,re.I)
    if not match or not 1<=int(match[2])<=999:
        return value
    n = int(match[2])
    if match[1].lower()=='mn':
        return value if value in existing else f'MN-{n:02d}'
    official = f'Н-{n:03d}'
    if official in existing:
        return official
    if value in existing:
        return value
    if finale or match[1].lower()=='н' or len(match[2])==3:
        return official
    return f'{match[1].upper()}-{n:02d}'


def fill_pair_metadata(c,pair_id,mentor_id,dept):
    meta = json.loads(require(c,pair_id)['meta'])
    updates = {k:v for k,v in (('dept',dept),('mentorId',mentor_id)) if v and not meta.get(k)}
    if updates:
        meta.update(updates)
        c.execute('UPDATE pairs SET meta=? WHERE id=?',(dump(meta),pair_id))
        invalidate(c,pair_id)
    return bool(updates)


def require(c,pair_id):
    row = c.execute('SELECT * FROM pairs WHERE id=?',(pair_id,)).fetchone()
    if row is None:
        raise KeyError(pair_id)
    return row


def record(c,pair_id,calendar_labels=()):
    row = require(c,pair_id)
    pair = json.loads(row['meta'])
    months = {int(k):dict(month_index=int(k),month_label=v,i=None,m=None) for k,v in pair.pop('labels').items()}
    for k in range(min(months,default=0),min(len(calendar_labels),max(months,default=-1)+1)):
        months.setdefault(k,dict(month_index=k,month_label=calendar_labels[k],i=None,m=None))
    for r in c.execute('SELECT month_index,role,entry FROM month_entries WHERE pair_id=?',(pair_id,)):
        months[r[0]]['i' if r[1]=='intern' else 'm'] = json.loads(r[2])
    pair['months'] = calendar(months.values(),stored=True)
    for table in ACTIONS:
        pair[table] = [json.loads(r[0]) for r in c.execute(
            f'SELECT payload FROM {table} WHERE pair_id=? ORDER BY rowid DESC',(pair_id,))]
    return pair,row


def ids(c,demo=False):
    sql = 'SELECT id FROM pairs ORDER BY '
    if demo:
        sql += "id IN ('ST-01','ST-02','ST-03','ST-04','ST-05') DESC,"
    return [r[0] for r in c.execute(sql+'length(id),id'+(' LIMIT 5' if demo else ''))]


def fingerprint(entry):
    body = {k:entry.get(k) for k in ('s','t','subscores','submitted_at','survey_open_at')}
    body['s'] = float(body['s']) if body['s'] is not None else None
    body['subscores'] = {k:float(v) for k,v in (body['subscores'] or {}).items()} or None
    if entry.get('text_fields'):
        body['text_fields'] = entry['text_fields']
    return hashlib.sha256(json.dumps(body,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def existing_periods(c):
    """Include legacy datasets and periods appended by webhooks since import."""
    prior = {k:tuple(p) for k,p in enumerate(get_value(c,'excel_periods',[]))}
    for row in c.execute('SELECT meta FROM pairs'):
        for k,label in json.loads(row[0])['labels'].items():
            k = int(k)
            if k not in prior and (p:=period(label)):
                prior[k] = p
    if any(not y for y,_ in prior.values()):
        for k,stamp in c.execute("SELECT month_index,json_extract(entry,'$.submitted_at') FROM month_entries"):
            if stamp and k in prior and not prior[k][0]:
                prior[k] = reporting_period(str(prior[k][1]),stamp)
    return prior


def remap_periods(c, prior, periods):
    """Keep old entries and webhook replay keys attached to their real months."""
    resolved = resolve_periods(list(prior.values())+periods)
    slots = {k:periods.index(resolved[p]) for k,p in prior.items()}
    labels = labels_for(periods)
    if all(k==v for k,v in slots.items()) and labels_for(list(prior.values()))==labels[:len(prior)]:
        return
    for row in c.execute('SELECT id,meta FROM pairs').fetchall():
        meta = json.loads(row['meta'])
        meta['labels'] = {str(slots.get(int(k),int(k))):labels[slots[int(k)]] if int(k) in slots else v
                          for k,v in meta['labels'].items()}
        c.execute('UPDATE pairs SET meta=? WHERE id=?',(dump(meta),row['id']))
        invalidate(c,row['id'])
    entries = c.execute('SELECT * FROM month_entries').fetchall()
    c.execute('DELETE FROM month_entries')
    c.executemany('INSERT INTO month_entries VALUES(?,?,?,?,?)',
                  [(pid,slots.get(k,k),role,data,h) for pid,k,role,data,h in entries])
    tokens = c.execute('SELECT token,pair_id FROM webhook_idempotency').fetchall()
    c.execute('DELETE FROM webhook_idempotency')
    for token,pid in tokens:
        key = json.loads(token)
        if key[0]=='content':
            key[2] = slots.get(key[2],key[2])
        c.execute('INSERT INTO webhook_idempotency VALUES(?,?)',(dump(key),pid))


def save_entry(c,pair_id,index,role,entry,digest):
    c.execute('INSERT OR REPLACE INTO month_entries VALUES(?,?,?,?,?)',
              (pair_id,index,role,dump(entry),digest))


def clean_survey_entry(raw):
    texts = raw.get('text_fields')
    if not texts:
        return clean_entry(raw)
    cleaned = {name:scrub(text) for name,text in texts.items()}
    fields = {name:result['scrubbed'] for name,result in cleaned.items()}
    if raw['t']=='\n'.join(texts.values()):
        text = '\n'.join(fields.values())
        return dict(raw,t=text,t_scrubbed=text,text_fields=fields,
                    pii_hits=sum(result['hits'] for result in cleaned.values()))
    return dict(clean_entry(raw),text_fields=fields)


def seed(c,mode='finale5'):
    if mode not in ('finale5', 'demo100', 'legacy100'):
        raise ValueError('MGTS_SEED_MODE должен быть finale5, demo100 или legacy100')
    pairs = generate_seed()
    if mode == 'finale5':
        pairs = pairs[:5]
    c.execute('DELETE FROM pairs')
    for pair in pairs:
        add_pair(c,pair)
        for m in pair['months']:
            for side,role in [('i','intern'),('m','mentor')]:
                if m[side] is not None:
                    save_entry(c,pair['id'],m['month_index'],role,clean_survey_entry(m[side]),fingerprint(m[side]))
    put_value(c,'dataset_source','seed')
    put_value(c,'excel_periods',[])
    return len(pairs)


def ingest(c,pair_id,index,label,role,raw,submission_id=None):
    start = perf_counter()
    row = require(c,pair_id)
    digest = fingerprint(raw)
    slot = [pair_id,index,role]
    content_token = dump(['content',*slot,digest])
    tokens = [content_token]
    if submission_id:
        tokens.append(dump(['submission',submission_id]))
    known = [c.execute('SELECT 1 FROM webhook_idempotency WHERE token=?',(t,)).fetchone() for t in tokens]
    old = c.execute('SELECT entry,content_hash FROM month_entries WHERE pair_id=? AND month_index=? AND role=?',slot).fetchone()
    pii_start = perf_counter()
    entry = clean_survey_entry(raw)
    pii_ms = ms(pii_start)
    duplicate = any(known) or bool(old and old[1]==digest)
    if not known[-1] and (not duplicate or old and old[1]==digest or known[0]):
        c.executemany('INSERT OR IGNORE INTO webhook_idempotency VALUES(?,?)',[(t,pair_id) for t in tokens])
    if duplicate:
        return True,False,entry,pii_ms
    if old:
        # Store a scrubbed previous version and remember its digest on subsequent retries.
        c.execute('INSERT OR IGNORE INTO webhook_idempotency VALUES(?,?)',(dump(['content',*slot,old[1]]),pair_id))
        warning = f'conflict: {role}, {label} — за этот месяц уже была другая анкета.'
        warnings = json.loads(row['warnings'])
        if warning not in warnings:
            c.execute('UPDATE pairs SET warnings=? WHERE id=?',(dump(warnings+[warning]),pair_id))
        event(c,'conflict',warning,start,pair_id=pair_id,month_index=index,previous=json.loads(old[0]))
    meta = json.loads(row['meta'])
    meta['labels'][str(index)] = label or meta['labels'].get(str(index)) or next(m['month_label'] for m in calendar([
        *[dict(month_index=int(k),month_label=v) for k,v in meta['labels'].items()], dict(month_index=index)],stored=True)
        if m['month_index']==index)
    c.execute('UPDATE pairs SET meta=? WHERE id=?',(dump(meta),pair_id))
    save_entry(c,pair_id,index,role,entry,digest)
    invalidate(c,pair_id)
    return False,bool(old),entry,pii_ms

