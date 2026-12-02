import csv
import io
import json
import re
import zipfile
from itertools import chain, islice
from collections import defaultdict
from statistics import mean
from math import isfinite
from datetime import date, datetime
from pathlib import Path

from docx import Document
from openpyxl import load_workbook
from pydantic import ValidationError

from .schemas import Entry
from .periods import is_relative_label, labels_for, period, relative_index, reporting_period, resolve_periods

ALIASES = {
    'pair_id':'pair_id|pair id|id пары|код пары|пара|ид пары|номер пары|стажировочная пара|ключ связки|pair',
    'intern_id':'intern_id|intern id|id стажера|стажер id|код стажера|номер стажера|табельный стажера|табельный номер стажера|табельный номер|табельный|стажер|код участника|шифр участника|участник|сотрудник|id сотрудника|id респондента|номер участника|фио стажера|фио сотрудника|фио|имя стажера|employee id|employee|trainee|respondent id',
    'mentor_id':'mentor_id|mentorId|id наставника|код наставника|id ментора|код ментора|ментор|куратор|код куратора|наставник|шифр куратора|фио наставника|фио куратора|руководитель|id руководителя|supervisor|manager id|manager|mentor name',
    'dept':'dept|department|team name|подразделение|отдел|департамент|команда|направление|площадка|подразделение направление стажировки|подразделение / направление стажировки|направление стажировки',
    'month_index':'month_index|индекс месяца|индекс периода',
    'month_label':'month_label|month|period|месяц|период|период оценки|период адаптации|период стажировки|отчетный месяц|отчетный период|месяц анкеты|волна опроса|волна|этап|этап адаптации|за какой месяц|month name|reporting period|контрольный период|период контроля|номер контрольной точки',
    'score':'s|score|rating|overall rating|overall score|total score|оценка|общая оценка|общий балл|итог|балл|итоговый балл|сводный балл|оценка в целом|интегральная оценка',
    'comment':'t|text|feedback text|comment|комментарий|комментарий стажера|комментарий наставника|отзыв|текст|свободный ответ|что изменилось|текст отзыва|ваши впечатления',
    'submitted_at':'submitted_at|timestamp|submission date|response date|created at|дата сдачи|дата ответа|дата опроса|дата оценки|дата создания ответа|время отправки ответа|дата|date|отметка времени|дата отправки|время заполнения|время ответа|получено|дата заполнения|дата и время|дата прохождения',
    'survey_open_at':'survey_open_at|open date|дата открытия|начало опроса|анкета открыта',
    'subscores':'subscores|поаспектные оценки',
    'tasks':'tasks|task score|оценка задач|задачи|сложность задач',
    'feedback':'feedback|feedback score|обратная связь|оценка обратной связи|помощь наставника|поддержка наставника',
    'team':'team|team score|команда балл|оценка команды|атмосфера|климат в команде'
}

SURVEY_SCALES = {
    'intern': {
        'понятность задач': 'tasks',
        'поддержка и обратная связь наставника': 'feedback',
        'комфортность нагрузки': None,
        'интерес к задачам': None,
        'профессиональное развитие': None,
        'взаимодействие с командой': 'team',
        'общая удовлетворенность стажировкой': None,
    },
    'mentor': {
        'понимание задач и ожиданий': 'tasks',
        'качество выполнения задач': None,
        'самостоятельность': None,
        'соблюдение сроков и организация работы': None,
        'вовлеченность и инициативность': None,
        'взаимодействие с наставником и командой': 'team',
    },
}
SURVEY_TEXT_FIELDS = {
    'intern': ('Сложности за период', 'Что мешает работать и развиваться'),
    'mentor': ('Комментарий о работе за период', 'Сложности / ситуации для внимания'),
}

# Google Forms and Yandex Forms can use the full question as the answer key.
SURVEY_QUESTION_TITLES = {
    'Мне понятно, каких результатов от меня ожидают по текущим задачам.': 'Понятность задач',
    'Я получаю достаточно поддержки и обратной связи от наставника.': 'Поддержка и обратная связь наставника',
    'Моя текущая загрузка комфортна и позволяет качественно выполнять задачи.': 'Комфортность нагрузки',
    'Мне интересны задачи, над которыми я работаю.': 'Интерес к задачам',
    'Я чувствую, что в процессе стажировки развиваю полезные для себя навыки.': 'Профессиональное развитие',
    'Мне комфортно взаимодействовать с командой.': 'Взаимодействие с командой',
    'В целом я доволен тем, как проходит моя стажировка.': 'Общая удовлетворенность стажировкой',
    'С какими сложностями вы столкнулись за последний период стажировки?': 'Сложности за период',
    'Есть ли что-то в задачах, взаимодействии с наставником или командой, что сейчас мешает вам эффективно работать и развиваться?': 'Что мешает работать и развиваться',
    'Насколько стажер понимает поставленные задачи и ожидаемый результат?': 'Понимание задач и ожиданий',
    'Насколько качественно стажер выполняет поставленные задачи?': 'Качество выполнения задач',
    'Насколько самостоятельно стажер выполняет поставленные задачи?': 'Самостоятельность',
    'Насколько стажер соблюдает сроки и организует свою работу?': 'Соблюдение сроков и организация работы',
    'Насколько стажер вовлечен в работу и проявляет инициативу?': 'Вовлеченность и инициативность',
    'Насколько эффективно стажер взаимодействует с наставником и командой?': 'Взаимодействие с наставником и командой',
    'Опишите, как стажер проявил себя за последний период: что получилось хорошо и с какими сложностями он столкнулся?': 'Комментарий о работе за период',
    'Есть ли сложности или ситуации, на которые, по вашему мнению, стоит обратить внимание? Если да, кратко опишите.': 'Сложности / ситуации для внимания',
}

BLANK_TOKENS = {'', '-', '—', '–', 'н/д', 'н/о', 'n/a', 'na', 'none', 'null', 'нет данных', 'не применимо'}
LIKERT_MAP = {
    'отлично':5.0,'очень хорошо':5.0,'полностью согласен':5.0,'полностью согласна':5.0,
    'полностью удовлетворен':5.0,'полностью удовлетворена':5.0,'абсолютно согласен':5.0,
    'абсолютно да':5.0,'максимально':5.0,'очень высокий':5.0,'всегда':5.0,
    'strongly agree':5.0,'very satisfied':5.0,'excellent':5.0,'always':5.0,
    'хорошо':4.0,'скорее согласен':4.0,'скорее согласна':4.0,'скорее да':4.0,
    'скорее да чем нет':4.0,'скорее удовлетворен':4.0,'согласен':4.0,'согласна':4.0,
    'удовлетворен':4.0,'высокий':4.0,'часто':4.0,'agree':4.0,'somewhat agree':4.0,
    'satisfied':4.0,'good':4.0,'often':4.0,
    'средне':3.0,'удовлетворительно':3.0,'посредственно':3.0,'нейтрально':3.0,
    'затрудняюсь ответить':3.0,'частично':3.0,'и да и нет':3.0,'нормально':3.0,
    'иногда':3.0,'средний':3.0,'neutral':3.0,'neither agree nor disagree':3.0,
    'average':3.0,'sometimes':3.0,'ok':3.0,
    'скорее не согласен':2.0,'скорее не согласна':2.0,'скорее нет':2.0,
    'скорее нет чем да':2.0,'скорее не удовлетворен':2.0,'не согласен':2.0,
    'не согласна':2.0,'ниже среднего':2.0,'слабо':2.0,'редко':2.0,'низкий':2.0,
    'disagree':2.0,'somewhat disagree':2.0,'dissatisfied':2.0,'poor':2.0,'rarely':2.0,
    'плохо':1.0,'очень плохо':1.0,'неудовлетворительно':1.0,'полностью не согласен':1.0,
    'совершенно не согласен':1.0,'категорически нет':1.0,'никогда':1.0,'крайне плохо':1.0,
    'strongly disagree':1.0,'very dissatisfied':1.0,'terrible':1.0,'never':1.0,
}
YESNO_MAP = {'да':5.0,'yes':5.0,'нет':1.0,'no':1.0}


def key(text):
    return re.sub(r'[^a-zа-я0-9]+',' ',str(text or '').lower().replace('ё','е')).strip()


LOOKUP = {key(alias):field for field,value in ALIASES.items() for alias in value.split('|')}
for field in ALIASES:
    LOOKUP[key(field)] = field
LOOKUP.update({'trainee id':'intern_id','intern':'intern_id','mentor':'mentor_id','division':'dept',
               'submission timestamp':'submitted_at','submitted on':'submitted_at','survey opened':'survey_open_at',
               'overall':'score','comments':'comment','review':'comment','отзыв участника':'comment',
               'код связки':'pair_id','id участника':'intern_id','id куратора':'mentor_id'})
LOOKUP.update({name:'subscores.'+name for scales in SURVEY_SCALES.values() for name in scales})
LOOKUP.update({key(name):'comment.'+name for fields in SURVEY_TEXT_FIELDS.values() for name in fields})
QUESTION_KEYS = {key(title):key(name) for title,name in SURVEY_QUESTION_TITLES.items()}
OFFICIAL_COLUMNS = {name for scales in SURVEY_SCALES.values() for name in scales}
OFFICIAL_COLUMNS.update(key(name) for fields in SURVEY_TEXT_FIELDS.values() for name in fields)


def map_subscores(role, values):
    """Keep original scales and expose the shared dashboard aspects."""
    scales = SURVEY_SCALES[role]
    result = {key(name) if key(name) in scales else name: value for name,value in values.items()}
    for name,value in list(result.items()):
        alias = LOOKUP.get(key(name))
        if alias in ('tasks','feedback','team'):
            result.setdefault(alias,value)
    for name,alias in scales.items():
        if alias and name in result:
            result[alias] = result[name]
    return result


def order_text_fields(role, fields):
    order = {key(name): k for k,name in enumerate(SURVEY_TEXT_FIELDS[role])}
    return dict(sorted(fields.items(),key=lambda item:order.get(key(item[0]),len(order))))


def detected(headers,explicit):
    mapping = {}
    for name in headers:
        k = key(name)
        field = LOOKUP.get(k)
        if not field and k:
            if str(name).lower().startswith(('subscores.','subscore_','subscores_')):
                field = 'subscores.'+re.split(r'[._]',str(name),maxsplit=1)[1]
            elif re.search(r'\b(?:оценк\w*|оцените|оценива\w*|насколько|балл\w*|score|rating)\b',k) or re.search(r'(?:\bот\s*)?\b[01]\s*(?:[-–—]|до)\s*(?:4|5|7|10)\b',str(name),re.I):
                aspect = next((x for x,rx in [('tasks','задач|task'),('feedback','обратн|feedback|поддержк|наставник|ментор'),
                                             ('team','команд|team|коллектив')] if re.search(rx,k)),None)
                field = aspect or ('score' if re.search('общ|итог|overall|в целом',k) else 'subscores.'+k)
            elif '?' in str(name) or re.match(r'^(?:\d+\s+)?(?:что |как |с какими |расскажите |опишите )',k):
                field = 'comment'
        if field=='comment' and field in mapping:
            field = 'comment.'+str(name)
        if field in ('tasks','feedback','team') and field in mapping:
            field = 'subscores.'+k
        if field and field not in mapping:
            mapping[field] = name
    if not isinstance(explicit,dict):
        raise ValueError('mapping_json должен содержать объект сопоставлений')
    for field,column in explicit.items():
        if field=='subscores' and isinstance(column,dict):
            for aspect,head in column.items():
                if head not in headers:
                    raise ValueError(f'Колонка {head} отсутствует')
                mapping['subscores.'+aspect] = head
            continue
        if not isinstance(column,str):
            raise ValueError('Название колонки должно быть строкой')
        if field in headers and column not in headers:
            field,column = column,field
        field = LOOKUP.get(key(field),field)
        if column not in headers or field not in ALIASES and not field.startswith('subscores.'):
            raise ValueError(f'Неизвестное сопоставление {field} → {column}')
        mapping[field] = column
    return mapping


def zip_check(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(f.file_size for f in archive.infolist())>96*1024*1024:
            raise ValueError('Распакованный документ превышает 96 МБ')


def tables(filename,data):
    ext = Path(filename).suffix.lower()
    if ext=='.xlsx':
        zip_check(data)
        book = load_workbook(io.BytesIO(data),read_only=True,data_only=True)
        try:
            for sheet in book.worksheets:
                yield sheet.title, iter(sheet.values)
        finally:
            book.close()
    elif ext=='.csv':
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = data.decode('cp1251')
        try:
            dialect = csv.Sniffer().sniff(text[:8192],delimiters=';,\t')
        except csv.Error:
            dialect = csv.excel
        yield '',iter(csv.reader(io.StringIO(text),dialect))
    else:
        raise ValueError('Ожидается файл .xlsx или .csv')


def timestamp(value):
    if value in ('',None):
        return None
    if isinstance(value,datetime):
        return value.isoformat()
    if isinstance(value,date):
        return datetime(value.year,value.month,value.day).isoformat()
    text = re.sub(r'\s*(?:GMT|UTC)\s*[+-]?\d{1,2}(?::?\d{2})?\s*$','',str(value).strip(),flags=re.I)
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).isoformat()
    except ValueError:
        for fmt in ('%d.%m.%Y %H:%M:%S','%d.%m.%Y %H:%M','%d.%m.%Y','%d.%m.%y %H:%M','%d.%m.%y',
                    '%Y/%m/%d %H:%M:%S','%Y/%m/%d %H:%M','%Y/%m/%d','%d/%m/%Y %H:%M:%S','%d/%m/%Y %H:%M','%d/%m/%Y',
                    '%m/%d/%Y %H:%M:%S','%m/%d/%Y %H:%M','%m/%d/%Y'):
            try:
                return datetime.strptime(text,fmt).isoformat()
            except ValueError:
                pass
        raise ValueError('не распознана дата отправки')


def parse_rating(v, allow_yesno=True):
    """Parse numeric, stars, fraction (8/10), prefixed Likert ('4 — скорее да') or text Likert ('Хорошо')."""
    if v is None:
        return None, None
    if isinstance(v,bool):
        return (5.0 if v else 1.0), 5
    if isinstance(v,(int,float)):
        val = float(v)
        if not isfinite(val) or not 0<=val<=10:
            raise ValueError('оценка вне диапазона 0..10')
        return val, None
    raw = str(v).strip()
    if not raw or raw.lower() in BLANK_TOKENS:
        return None, None
    # Star ratings like "★★★★" or "★ ★ ★ ★"
    stars = raw.replace(' ','')
    if stars and re.fullmatch(r'[★⭐]{1,5}',stars):
        return float(len(stars)), 5
    low = key(raw)
    if low in BLANK_TOKENS:
        return None, None
    # Pure number
    m_num = re.fullmatch(r'[-+]?\d+(?:[.,]\d+)?',raw)
    if m_num:
        val = float(raw.replace(',','.'))
        if not isfinite(val) or not 0<=val<=10:
            raise ValueError('оценка вне диапазона 0..10')
        return val, None
    # Fraction like "8/10", "4 из 5", "7 / 10"
    m_frac = re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*(?:/|из|of)\s*(4|5|7|10)\b.*',raw,re.I)
    if m_frac and len(raw)<=35:
        val = float(m_frac[1].replace(',','.'))
        denom = int(m_frac[2])
        if 0<=val<=denom:
            return val, denom
    # Prefixed Likert like "4 — скорее да", "5 (отлично)", "3 - средне" (exclude dates/years!)
    m_pref = re.fullmatch(r'(\d+(?:[.,]\d+)?)(?:\s+[-–—:]\s+|\s*\()[А-ЯЁа-яёA-Za-z].*',raw)
    if m_pref and len(raw)<=55 and not re.search(r'\b(?:19|20)\d{2}\b|январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр',raw,re.I):
        val = float(m_pref[1].replace(',','.'))
        if 0<=val<=10:
            return val, None
    # Exact Russian / English Likert label
    if len(raw)<=50:
        if low in LIKERT_MAP:
            return LIKERT_MAP[low], 5
        if allow_yesno and low in YESNO_MAP:
            return YESNO_MAP[low], 5
    raise ValueError(f'не распознана оценка: {raw[:40]}')


def number(v):
    val, _ = parse_rating(v, allow_yesno=True)
    return val


def raw_webhook_fields(payload):
    answers = payload.get('namedValues',payload.get('answers',{}))
    if not isinstance(answers,dict):
        raise ValueError('Ожидается объект ответов формы')
    body, scales, texts = {}, {}, {}
    for title,value in {**payload,**answers}.items():
        label = key(title)
        field = LOOKUP.get(QUESTION_KEYS.get(label,label))
        if not field and label in ('роль','тип анкеты','role','source','submission id'):
            field = {'source':'source','submission id':'submission_id'}.get(label,'role')
        if not field:
            continue
        if isinstance(value,list):
            if len(value)>1:
                raise ValueError(f'Для поля «{title}» ожидается один ответ')
            value = value[0] if value else None
        if value is None or value=='':
            continue
        if field.startswith('subscores.') or field in ('tasks','feedback','team'):
            score = number(value)
            if score is not None:
                scales[field.removeprefix('subscores.')] = score
        elif field.startswith('comment.'):
            texts[field.removeprefix('comment.')] = str(value)
        elif field=='intern_id':
            body.setdefault('pair_id',str(value))
        elif field=='score':
            body[field] = number(value)
        elif field in ('submitted_at','survey_open_at'):
            body[field] = timestamp(value)
        elif field!='subscores':
            body[field] = str(value).strip()
    role = key(body.get('role'))
    if role:
        body['role'] = {'стажер':'intern','наставник':'mentor'}.get(role,role)
    else:
        matches = [side for side in SURVEY_SCALES if SURVEY_SCALES[side].keys() & scales.keys()
                   or set(SURVEY_TEXT_FIELDS[side]) & texts.keys()]
        if len(matches)>1:
            raise ValueError('Укажите роль: найдены поля стажёра и наставника')
        body['role'] = matches[0] if matches else ('mentor' if body.get('mentor_id') else 'intern')
    body.update(subscores=scales or None,text_fields=texts)
    return body


def _aspect_field(header, mapping):
    k = key(header)
    if LOOKUP.get(k,'').startswith('subscores.'):
        return LOOKUP[k]
    aspect = next((x for x,rx in [('tasks','задач|task'),('feedback','обратн|feedback|поддержк|наставник|ментор'),
                                  ('team','команд|team|коллектив')] if re.search(rx,k)),None)
    if aspect and aspect not in mapping:
        return aspect
    base = 'subscores.'+(k or str(header))
    if base not in mapping:
        return base
    n = 2
    while f'{base}_{n}' in mapping:
        n += 1
    return f'{base}_{n}'


def _refine_mapping(headers, mapping, sample_rows, explicit):
    """Data-aware column refinement: reclassify text-in-score and detect numeric/Likert/date/comment columns."""
    pinned = {header for header in headers if key(header) in OFFICIAL_COLUMNS}
    for ef, ec in (explicit or {}).items():
        if ef == 'subscores' and isinstance(ec, dict):
            pinned.update(ec.values())
        else:
            if ef in headers:
                pinned.add(ef)
            if isinstance(ec, str) and ec in headers:
                pinned.add(ec)
    protected = {'pair_id','intern_id','mentor_id','dept','month_index','month_label','submitted_at','survey_open_at','subscores'}
    by_col = {h:[] for h in headers if h}
    for row in sample_rows:
        for h,val in zip(headers,row):
            if h and val not in (None,''):
                s = str(val).strip()
                if s and s.lower() not in BLANK_TOKENS:
                    by_col[h].append(val)
    col_stats = {}
    for h,vals in by_col.items():
        if not vals:
            continue
        ok_r, ok_date, ok_per, long_txt = 0, 0, 0, 0
        for v in vals:
            try:
                rv, _ = parse_rating(v, allow_yesno=True)
                if rv is not None:
                    ok_r += 1
            except ValueError:
                pass
            try:
                if timestamp(v) is not None:
                    ok_date += 1
            except ValueError:
                pass
            if is_relative_label(v):
                try:
                    relative_index(v)
                    ok_per += 1
                except ValueError:
                    pass
            elif reporting_period(str(v), None):
                ok_per += 1
            if isinstance(v,str) and len(v.strip())>=18:
                long_txt += 1
        n = len(vals)
        col_stats[h] = (n, ok_r/n, ok_date/n, ok_per/n, long_txt/n)

    # 1. Reclassify auto-mapped numeric fields whose actual values are free text (avoids float crash!)
    for field, head in list(mapping.items()):
        if head in pinned or field in protected or field=='comment' or field.startswith('comment.'):
            continue
        if field in ('score','tasks','feedback','team') or field.startswith('subscores.'):
            st = col_stats.get(head)
            if st and st[1] < 0.5 and st[4] >= 0.3:
                del mapping[field]
                cfield = 'comment' if 'comment' not in mapping else 'comment.'+head
                mapping[cfield] = head

    # 2. Reclassify auto-mapped comment columns whose actual values are numeric / Likert ratings
    for field, head in list(mapping.items()):
        if head in pinned:
            continue
        if field=='comment' or field.startswith('comment.'):
            st = col_stats.get(head)
            if st and st[1] >= 0.75 and st[2] < 0.5:
                del mapping[field]
                af = _aspect_field(head, mapping)
                if af not in mapping:
                    mapping[af] = head

    # 3. Inspect unmapped columns for missing date/period, ratings, or free-text comments
    mapped_heads = set(mapping.values())
    has_period = any(k in mapping for k in ('submitted_at','month_label','month_index'))
    for head in headers:
        if not head or head in mapped_heads:
            continue
        st = col_stats.get(head)
        if not st:
            continue
        n, r_ratio, d_ratio, p_ratio, t_ratio = st
        if not has_period and d_ratio >= 0.7:
            mapping['submitted_at'] = head
            mapped_heads.add(head)
            has_period = True
            continue
        if not has_period and p_ratio >= 0.7 and r_ratio < 0.5:
            mapping['month_label'] = head
            mapped_heads.add(head)
            has_period = True
            continue
        if r_ratio >= 0.75 and d_ratio < 0.5:
            af = _aspect_field(head, mapping)
            if af not in mapping:
                mapping[af] = head
                mapped_heads.add(head)
            continue
        if t_ratio >= 0.5 and r_ratio < 0.3 and d_ratio < 0.3:
            cfield = 'comment' if 'comment' not in mapping else 'comment.'+head
            if cfield not in mapping:
                mapping[cfield] = head
                mapped_heads.add(head)
    return mapping


def parse_excel(filename, data, role, explicit):
    warnings, pending, result, columns = [], [], [], {}
    limits = defaultdict(list)
    line_count = 0
    errors = []
    for sheet,rows in tables(filename,data):
        preview = list(islice(rows,12))
        candidates = []
        for offset,row in enumerate(preview):
            headers = [str(h).strip() if h is not None else '' for h in row]
            try:
                mapping = detected(headers,explicit)
            except ValueError as err:
                errors.append(err)
                continue
            if mapping.keys() & {'pair_id','intern_id','mentor_id'}:
                candidates.append((len(mapping),-offset,headers,mapping))
        if not candidates:
            continue
        _,negative_offset,headers,mapping = max(candidates,key=lambda x:x[:2])
        offset = -negative_offset
        buffered = list(preview[offset+1:]) + list(islice(rows, 40))
        mapping = _refine_mapping(headers, mapping, buffered, explicit)
        columns.update(mapping)
        aspects_present = any(k in ('tasks','feedback','team','subscores') or k.startswith('subscores.') for k in mapping)
        for field in ('dept','score','comment','submitted_at','survey_open_at'):
            if field not in mapping and not (field=='score' and aspects_present) and not (
                field=='comment' and any(k.startswith('comment.') for k in mapping)
            ):
                warnings.append(f'{role}: нет колонки {field}.')
        if not aspects_present:
            warnings.append(f'{role}: нет поаспектных оценок.')
        for line,row in enumerate(chain(buffered,rows),offset+2):
            line_count += 1
            if line_count>50000:
                raise ValueError('В одном файле поддерживается до 50 000 строк')
            if not any(x not in (None,'') for x in row):
                continue
            where = f'{role}, {sheet}, строка {line}'
            values = dict(zip(headers,row))
            fields = {k:values.get(h) for k,h in mapping.items()}
            try:
                mentor = str(fields.get('mentor_id') or '').strip()
                pid = str(fields.get('pair_id') or fields.get('intern_id') or '').strip()
                if (pid or mentor).lower() in ('итого','среднее','всего','total','average','итого:'):
                    continue
                if not pid and mentor.startswith('MN-'):
                    pid = 'ST-'+mentor[3:]
                if not pid and not mentor:
                    raise ValueError('нет идентификатора')
                dates = {}
                for field in ('submitted_at','survey_open_at'):
                    try:
                        dates[field] = timestamp(fields.get(field))
                    except ValueError:
                        dates[field] = None
                        warnings.append(f'{where}: не распознано {field}.')
                raw_period = fields.get('month_label')
                supplied_index = fields.get('month_index') not in (None,'')
                submitted = datetime.fromisoformat(dates['submitted_at']) if dates['submitted_at'] else None
                period_label = raw_period if raw_period not in (None,'') else sheet
                relative = is_relative_label(period_label)
                actual = None if relative else reporting_period(period_label,submitted)
                if not actual and not supplied_index and raw_period in (None,'') and submitted:
                    actual = None if relative else period(submitted)
                index = relative_index(fields['month_index'],True) if supplied_index else (
                    None if actual else relative_index(period_label))
                aspects = json.loads(fields['subscores']) if fields.get('subscores') else {}
                if not isinstance(aspects,dict):
                    raise ValueError('subscores должен быть объектом')
                scores = {}
                cell_denoms = {}
                raw_score_pairs = [('score', fields.get('score'))]
                raw_score_pairs.extend(('subscores.'+k, v) for k,v in aspects.items())
                for k,v in fields.items():
                    if k in ('tasks','feedback','team') or k.startswith('subscores.'):
                        raw_score_pairs.append(('subscores.'+k.removeprefix('subscores.'), v))
                for sk, sv in raw_score_pairs:
                    try:
                        val, denom = parse_rating(sv, allow_yesno=True)
                    except ValueError as err:
                        val, denom = None, None
                        warnings.append(f'{where}: пропущена ячейка {sk} ({err}).')
                    scores[sk] = val
                    if denom is not None:
                        cell_denoms[sk] = denom
                if 'score' not in scores:
                    scores['score'] = None
                texts = order_text_fields(role,{
                    mapping[k]: str(v).strip() for k,v in fields.items()
                    if (k=='comment' or k.startswith('comment.')) and v is not None and str(v).strip()
                })
                official_text = {key(name) for name in SURVEY_TEXT_FIELDS[role]}
                # Existing generic templates use inline labels to distinguish arbitrary questions.
                legacy_multi = len(texts)>1 and official_text.isdisjoint(map(key,texts))
                comment = '\n'.join(
                    f'{head}: {value}' if legacy_multi else value for head,value in texts.items()
                )
                entry = dict(t=comment,text_fields=texts,source='excel',**dates)
                if not any(v is not None for v in scores.values()) and not comment and not submitted:
                    raise ValueError('нет полей анкеты')
                scales = {}
                for k,v in scores.items():
                    if v is None:
                        continue
                    if not isfinite(v) or not 0<=v<=10:
                        raise ValueError('оценка вне диапазона 0..10')
                    head = str(mapping.get(k,mapping.get(k.removeprefix('subscores.'),k)))
                    scales[k] = head
                    limits[head].append((v, cell_denoms.get(k)))
                pending.append((dict(pair_id=pid,mentor_id=mentor,dept=str(fields.get('dept') or ''),
                                     period=actual,index=index,role=role,entry=entry),scores,scales,where))
            except (ValueError,TypeError) as err:
                warnings.append(f'{where} пропущена: {err}')
    if not columns:
        if errors:
            raise errors[0]
        return [],{},['Нет идентификатора пары, стажёра или наставника.']
    scale_bounds = {}
    for head,pairs_vd in limits.items():
        values = [v for v,_ in pairs_vd]
        denoms = [d for _,d in pairs_vd if d is not None]
        hint = re.search(r'(?:\bот\s*)?\b([01])\s*(?:[-–—]|до)\s*(4|7|10)\b',head,re.I)
        if hint:
            lo, hi = int(hint[1]), int(hint[2])
            scale_bounds[head] = (lo, hi)
            warnings.append(f'{role}: {head} — шкала приведена к 1–5.')
        elif denoms and max(denoms) in (4, 7, 10):
            hi = max(denoms)
            lo = 0 if min(values)==0 else 1
            scale_bounds[head] = (lo, hi)
            warnings.append(f'{role}: {head} — шкала приведена к 1–5.')
        elif max(values)>5 or min(values)==0:
            hi = 10
            lo = 0 if min(values)==0 else 1
            scale_bounds[head] = (lo, hi)
            warnings.append(f'{role}: {head} — шкала приведена к 1–5.')
    for row,scores,scales,where in pending:
        try:
            for k,head in scales.items():
                if head in scale_bounds:
                    lo, hi = scale_bounds[head]
                    scores[k] = round(1+4*(scores[k]-lo)/(hi-lo),2)
            overall = scores.pop('score')
            subs = {k.removeprefix('subscores.'):v for k,v in scores.items() if v is not None}
            if overall is None and subs:
                overall = round(mean(subs.values()),2)
                warnings.append('Общий балл рассчитан как среднее по вопросам')
            row['entry'] = Entry.model_validate(dict(
                row['entry'],s=overall,subscores=map_subscores(row['role'],subs) or None
            )).model_dump(
                mode='json',exclude={'t_scrubbed','pii_hits'})
            result.append(row)
        except ValidationError:
            warnings.append(f'{where} пропущена: значение за пределами схемы')
    index_periods(result)
    return result,columns,list(dict.fromkeys(warnings))


def index_periods(rows, existing=()):
    resolved = resolve_periods([r['period'] for r in rows if r['period']] + list(existing))
    periods = sorted(set(resolved.values()))
    labels = labels_for(periods)
    if len(periods)>240:
        raise ValueError('Более 240 отчётных месяцев')
    for row in rows:
        if row['period']:
            row['index'] = periods.index(resolved[row['period']])
        idx = row['index']
        row['label'] = labels[idx] if row['period'] else f'Месяц {idx+1}'
    return periods


def parse_docx(filename,data):
    if Path(filename).suffix.lower()!='.docx':
        raise ValueError('Ожидается файл .docx')
    zip_check(data)
    doc = Document(io.BytesIO(data))
    from docx.table import Table
    groups = dict(intern_questions=[],mentor_questions=[])
    current = None
    structured = False
    count = 0
    def collect(text,heading=False):
        nonlocal current,count,structured
        text = text.strip()
        if not text:
            return
        count += 1
        lower = key(text)
        title = re.fullmatch(r'структура (?:анкеты|пульс опроса) (стажера|наставника)',lower)
        if title:
            current = 'intern_questions' if title[1]=='стажера' else 'mentor_questions'
            structured = True
            return
        if structured:
            return
        section = re.fullmatch(r'(?:[0-9 ]*|(?:раздел|блок) [0-9 ]*)(?:(?:анкета|вопросы(?: анкеты)?|секция|раздел|блок)(?: для)? )?(?:стажер\w*|наставник\w*|intern|mentor)(?: (?:survey|questions))?',lower)
        if '?' not in text and (section or heading):
            if re.search('стажер|intern',lower) and not re.search('наставник|mentor',lower):
                current = 'intern_questions'
                return
            if re.search('наставник|mentor',lower) and not re.search('стажер|intern',lower):
                current = 'mentor_questions'
                return
            if heading:
                return
        if current:
            groups[current].append(re.sub(r'^\s*\d+[.)]\s*','',text))
    for block in doc.iter_inner_content():
        if isinstance(block,Table):
            if structured:
                rows = [[cell.text.strip() for cell in row.cells] for row in block.rows]
                count += sum(bool(cell) for row in rows for cell in row)
                if rows and len(rows[0])>=2 and key(rows[0][0]) in (
                    'название показателя','название поля в датасете'
                ) and key(rows[0][1]).startswith(('вопрос','утверждение')):
                    groups[current].extend(row[1] for row in rows[1:] if len(row)>=2 and row[1])
                continue
            for row in block.rows:
                for cell in row.cells:
                    collect(cell.text)
        else:
            collect(block.text,block.style.name.startswith(('Heading','Заголовок')))
    return dict(ok=any(groups.values()),filename=filename,raw_paragraphs_count=count,**groups)

