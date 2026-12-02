"""python -B -m backend.selfcheck — isolated SQLite, TestClient, disposable LLM stub."""
import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import perf_counter
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT/'sample_data'


def source_parity():
    from .seed_data import generate_seed
    script = "global.window={};require('./app_prototype/data.js');process.stdout.write(JSON.stringify(window.HRData.pairs))"
    reference = json.loads(subprocess.check_output(['node','-e',script],cwd=ROOT))
    answers = 0
    for p,r in zip(generate_seed(),reference,strict=True):
        for k in ('id','mentorId','dept','kind','intern','mentor'):
            assert p[k]==r[k],(p['id'],k)
        for month,old in zip(p['months'],r['months'],strict=True):
            for side in ('i','m'):
                e = month[side]
                if e is not None:
                    assert (e['s'],e['t'])==(old[side]['s'],old[side]['t'])
                    answers+=1
    assert len(reference)==100 and answers==1196
    print('OK seed: 100 pairs, 1196 original answers, 4 intentional missing entries')


@contextmanager
def llm_stub():
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path,self.headers.get('Authorization'),body))
            if body['model']=='unavailable':
                self.send_error(503)
                return
            rows = json.loads(body['messages'][1]['content'])
            result = {
                'cause':'none','pair_alignment':'aligned','retention_intent':'uncertain','offer_readiness':'developing',
                'sentiment_series':[.3]*len(rows),'hr_action':'Обсудить «следующий шаг» и вопросы {команды}.',
                'hr_questions':['Какая задача стала проще?','Что хотите изменить?'],
                'items':[dict(id=f'L{i}',status='ok',value_text='2/4',summary='Указана задача.',
                              evidence=dict(role='intern',month=rows[0]['month'],
                              text='никто не писал такой фразы' if i==2 else rows[0]['intern']['text'][:35]))
                         for i in range(1,7)]}
            del result['items'][3]['summary']
            content = 'Ответ:\n```json\n'+json.dumps(result,ensure_ascii=False)+'\n```'
            data = json.dumps({'choices':[{'message':{'content':content}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1',calls
        finally:
            server.shutdown()
            thread.join()


def run(c):
    from .llm_adapter import verify_quotes
    from . import db
    def call(method,path,**kwargs):
        res = c.request(method,'/api/'+path,**kwargs)
        assert res.status_code==200,(path,res.status_code,res.text[:800])
        return res.json()
    def post(path,body):
        return call('POST',path,json=body)
    def assets(a,b):
        return {k:(v,(FILES/v).read_bytes()) for k,v in [('interns_file',a),('mentors_file',b)]}

    health = call('GET','health')
    assert health['pairs_count']==100 and health['engine_mode']=='offline_rules' and health['dataset_source']=='seed'
    dashboard = call('GET','pairs?mode=demo5')
    assert [p['id'] for p in dashboard['pairs']]==[f'ST-0{k}' for k in range(1,6)]
    p = call('GET','pairs/ST-02')
    a = p['analysis']
    assert a['cause']=='overload_burnout' and a['status']=='risk' and a['processing_ms']>0
    assert [p['id'] for p in a['parameters']]==[f'{s}{i}' for s in 'PL' for i in range(1,7)]
    assert a['quotes'] and a['quotes']==verify_quotes(a['quotes'],p['months'])
    assert all(q['verified'] for q in a['quotes'])
    assert verify_quotes([dict(role='mentor',month='Май',text=p['months'][0]['i']['t'])],p['months'])==[]
    assert call('GET','pairs/ST-05')['analysis']['parameters'][1]['status']=='insufficient_data'
    assert call('GET','pairs/ST-98')['analysis']['completeness']['none']==1
    assert all(c.get(path).headers['content-type'].startswith(mime) for path,mime in [
        ('/','text/html'),('/styles.css','text/css'),('/app.js','application/javascript')])
    assert c.get('/api/missing').status_code==404
    print('OK health, demo5, detail, 12 ordered parameters, verified quotes, static MIME and API routing')

    before_ov = {x['id']:(x['analysis']['status'],x['analysis']['risk_score']) for x in call('GET','pairs?mode=all')['pairs']}
    ov = call('GET','overview?mode=all')
    after_ov = {x['id']:(x['analysis']['status'],x['analysis']['risk_score']) for x in call('GET','pairs?mode=all')['pairs']}
    assert before_ov==after_ov and len(ov['kpis'])==4 and all(len(k['spark'])==len(ov['months_short']) for k in ov['kpis'])
    assert not any(d['flag']=='watch' for d in ov['departments'] if d['n']<5)
    assert all(d['flag']!='watch' for d in ov['departments'])
    assert ov['mentor_summary']['eligible_mentors']==0
    assert any(w['month_label']=='Июн' and w['family']=='P6' and w['short_history'] for w in ov['waves'])
    assert sum(1 for x in ov['pair_context'].values() if x['quiet_disengagement'])==10
    assert call('GET','overview?mode=all')['pair_context']==ov['pair_context']
    ov_demo = call('GET','overview?mode=demo5')
    assert ov_demo['total_pairs']==5 and len(ov_demo['kpis'])==4
    print('OK overview: 4 spark KPIs, zero mutation, dept/mentor guards, June P6 wave, 10 quiet cases, demo5')

    base = dict(pair_id='ST-02',role='intern',month_index=6,month_label='Ноя',score=4.2,comment='Писал Ивану Петрову.')
    first = post('forms/webhook',dict(base,submission_id='test-1'))
    dup = post('forms/webhook',dict(base,submission_id='test-1'))
    conflict = post('forms/webhook',dict(base,comment='Теперь задачи понятнее.',submission_id='test-2'))
    assert first['accepted'] and not first['duplicate'] and first['pii_redacted']==1
    assert dup['duplicate'] and not dup['accepted']
    assert conflict['conflict'] and conflict['accepted']
    assert any('conflict' in w for w in conflict['pair']['analysis']['data_warnings'])
    assert post('forms/webhook',base)['duplicate']
    assert call('GET','pairs/ST-02')['months'][-1]['i']['t']=='Теперь задачи понятнее.'
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _:post('forms/webhook',dict(base,role='mentor')),range(4)))
    assert sum(r['accepted'] for r in responses)==1
    assert any(e['type']=='conflict' and 'previous' in e['details'] for e in call('GET','events')['events'])
    print('OK webhook accepted / duplicate / conflict, history, content replay, concurrent delivery (1/4 accepted)')

    for a_file,b_file,messy in [('interns_mock.xlsx','mentors_mock.xlsx',False),('messy_interns.xlsx','messy_mentors.xlsx',True)]:
        result = call('POST','import/excel',files=assets(a_file,b_file))
        assert result['ok'] and [result[k] for k in ('pairs_loaded','rows_intern','rows_mentor')]==[5,30,30]
        assert set(result['detected_columns'])=={'intern','mentor'}
        assert bool(result['warnings'])==messy
        if messy:
            assert all(p['analysis']['parameters'][1]['status']=='insufficient_data' for p in result['pairs'])
        print('OK',a_file,b_file,'5 pairs, 30+30 rows, warnings',len(result['warnings']))
    csv_file = ('x.csv','X;N;O;T\nA;0;4,2;Успеваю\nA;0;4,2;Успеваю\nA;0;4,1;Новая версия'.encode('utf-8-sig'))
    mapped = call('POST','import/excel',files={'interns_file':csv_file},
                  data={'mapping_json':json.dumps(dict(pair_id='X',month_index='N',score='O',comment='T'))})
    assert mapped['pairs_loaded']==1 and mapped['rows_intern']==2
    assert all(any(word in w for w in mapped['warnings']) for word in ['duplicate','conflict'])
    failed = call('POST','import/excel',files={'mentors_file':('x.csv',b'x,y\n1,2\n')})
    assert not failed['ok'] and call('GET','health')['pairs_count']==1
    doc = call('POST','import/docx',files={'file':('surveys_structure.docx',(FILES/'surveys_structure.docx').read_bytes())})
    assert doc['ok'] and len(doc['intern_questions'])==len(doc['mentor_questions'])==6
    assert call('POST','import/reset-seed')['pairs_count']==100 and call('GET','health')['dataset_source']=='seed'
    print('OK mapped CSV, duplicate/conflict, invalid import preserves dataset, DOCX 6+6 questions, reset to 100')

    raw = 'Писал Ивану Петрову на fixture-04@example.invalid и +7 (000) 000-00-03, д.р. 12.05.2003.'
    red = post('pii/test',{'text':raw})
    assert red['hits']==4 and not any(k in red['scrubbed'] for k in ['Иван','Петров','ivan','916','2003'])
    persons = ['Иванов Иван Иванович','Елена Сергеевна Петрова','Илье Иванову','Льву Толстому','МАРИЯ СМИРНОВА',
               'Алексеем Николаевичем','Д. Соколов','Соколов А. В.','Игорю Кузнецову','Ольге Сергеевне']
    for name in persons:
        assert post('pii/test',{'text':name})['scrubbed']=='[Скрыто: имя]',name
    for clean in ['Отлично, Аналитика данных в МГТС','Основная задача. Яндекс, Москва. Умный дом.']:
        assert post('pii/test',{'text':clean})==dict(scrubbed=clean,hits=0,details=[])
    extra = post('pii/test',{'text':'@demo_user, +49 (30) 12345678, родился 11.09.2000'})
    assert extra['hits']==3 and '2000' not in extra['scrubbed']
    print('OK PII: four contract hits, 10 name forms, international phone, Telegram, DOB, zero tested false positives')

    def case(id,text,mentor='Всё отлично, задачи закрываются.'):
        return dict(case_id=id,pair=dict(months=[dict(i=dict(s=4.5,t=text),m=dict(s=4.7,t=mentor))]))
    cases = [case('сарказм','Прекрасно, третий месяц перекладываю одни и те же таблички.'),
             case('перерос','Я перерос эти задачи, скучно. Хочу самостоятельно спроектировать новый сервис.'),
             case('выгорание','Работы много, я устаю и доделываю задачи вечерами. Нет сил.')]
    result = post('analyze/batch',dict(engine_mode='offline_rules',cases=cases))
    assert [x['analysis']['cause'] for x in result['results']]==['overqualified_boredom','overqualified_boredom','overload_burnout']
    assert result['results'][0]['analysis']['parameters'][7]['status'] in ('risk','watch')
    neg = post('analyze/batch',dict(cases=[case('neg','Не устаю, справляюсь без проблем.')]))['results'][0]['analysis']
    assert neg['cause']=='none'
    print('OK batch: sarcasm, boredom and overload; negated fatigue ignored')

    def metrics(scores,texts,mentors,mentor_scores=None,extra=None):
        months = [dict(i=dict(s=s,t=t,**(extra[k] if extra else {})),
                       m=dict(s=mentor_scores[k] if mentor_scores else 4.5,t=mt))
                  for k,(s,t,mt) in enumerate(zip(scores,texts,mentors,strict=True))]
        item = dict(case_id='metrics',pair=dict(months=months))
        return post('analyze/batch',dict(cases=[item]))['results'][0]['analysis']['parameters']

    wave = metrics([4.8,3.4,4.7,3.3,4.8],['Да.']*5,['Ок.']*5)
    assert wave[0]['status']=='risk' and wave[3]['status']=='ok' and wave[4]['status']=='watch'
    short = metrics([4.7,4.6,4.4,4.3],['Коротко.']*4,
                    ['Разобрали несколько вопросов о подготовке отчёта.']*3+['Да.'])
    assert short[2]['status']=='watch' and short[3]['status'] in ('watch','risk')
    shifted = metrics([4.5,4.5],['Мы собрали отчёт и наша команда его проверила.',
                                   'Я подготовил свой запрос, мне поручили проверку.'],['',''])
    assert shifted[4]['status']=='watch' and 'Стажёр' in shifted[4]['summary']
    timing = metrics([4.5]*3,['Отчёт готов.']*3,['Принято.']*3,extra=[
        dict(submitted_at=f'2026-0{k+5}-{day:02}T21:30:00',survey_open_at=f'2026-0{k+5}-01T09:00:00',
             subscores=dict(tasks=5,team=5,feedback=2)) for k,day in enumerate([2,5,10])])
    assert timing[1]['status']=='risk' and timing[5]['status']=='watch'
    print('OK P1 swings, P2 hidden low aspect, P3 slopes with a small gap, P4 both baselines, P5 copy/pronouns, P6 delay')

    path = 'pairs/ST-02/'
    assert post(path+'notes',dict(text='Обсудить сроки'))['notes'][0]['text']=='Обсудить сроки'
    assert post(path+'meetings',dict(date='2026-11-25',time='11:00',agenda='Приоритеты'))['meetings'][0]['agenda']=='Приоритеты'
    survey = post(path+'surveys',dict(questions=['Какой срок реалистичен?']))['surveys'][0]
    assert post(path+'surveys/'+survey['id']+'/reply',dict(answers=['Следующая пятница']))['surveys'][0]['status']=='answered'
    assert post(path+'chat',dict(question='Почему риск при оценке 4.0?'))['quotes']
    assert post(path+'reanalyze',dict(engine_mode='offline_rules'))['analysis']['processing_ms']>0
    print('OK persisted notes, meeting, survey + reply, factual chat, reanalysis')

    def analysis(text,mentor='Есть прогресс.'):
        return post('analyze/batch',dict(cases=[case('language',text,mentor)]))['results'][0]['analysis']
    negated = analysis('Я не хочу уйти, мне интересно','Пока не готов к офферу')
    assert negated['retention_intent']!='leave' and negated['offer_readiness']=='not_ready' and negated['status']!='risk'
    for text in ('Задачи не нравятся, мне непонятно','Я совсем не очень хорошо справляюсь','Мне неинтересно и некомфортно'):
        assert analysis(text)['sentiment_series'][0]<0,text
    for text in ('По вечерам хожу на курсы SQL, очень нравится','По вечерам не задерживаюсь, без переработок'):
        assert analysis(text)['cause']=='none',text
    assert analysis('Устал, очень устал.')['risk_score']<65
    for text,cause in [('Сил больше нет, работаю на износ','overload_burnout'),
                       ('Делаю всё на автомате','overqualified_boredom'),
                       ('Не видел наставника, без поддержки трудно','no_feedback')]:
        assert analysis(text)['cause']==cause
    assert analysis('Рассматриваю переход в другую компанию')['retention_intent']=='leave'
    months = [dict(month_label=label,i=dict(s=score,t=t),m=dict(s=5,t='Есть прогресс.'))
              for label,score,t in [('Сен',5,'Нет обратной связи.'),('Окт',5,'Есть прогресс.'),('Ноя',4,'Есть прогресс.')]]
    months.append(dict(month_label='Дек',i=None,m=None))
    observed = post('analyze/batch',dict(cases=[dict(case_id='lead',pair=dict(months=months))]))['results'][0]['analysis']
    assert observed['lead_time_months']==2
    for k in (0,2):
        assert observed['parameters'][k]['status']!='insufficient_data' and 'Ноя' in observed['parameters'][k]['value_text']
    assert observed['parameters'][9]['status']=='insufficient_data' and 'неизвестна' in observed['parameters'][9]['summary']
    assert analysis('Работаю вечером над отчётом')['lead_time_months'] is None
    for raw_name in ('Наставник Иван','Писал Ивану','Спросил Игоря','у Ольги','с Сергеем','от Алексея',
                     'ивану петрову','12 мая 2003','родилась 5 марта 2001','t.me/ivan_p','vk.com/test','wa.me/79999999999'):
        assert post('pii/test',{'text':raw_name})['hits']==1,raw_name
    for title in ('читаю роман Толстого','роман Мастер и Маргарита'):
        assert post('pii/test',{'text':title})['scrubbed']==title
    print('OK negation, context, burnout guard, paraphrases, P1/P3 last available, L4 missing mentor, lead 2 months and PII')

    for prefix in ('sept_start','scale10_questions'):
        books = assets(prefix+'_interns.xlsx',prefix+'_mentors.xlsx')
        result = call('POST','import/excel',files=books,data={'preserve_hr_actions':'true'})
        assert (result['pairs_loaded'],result['rows_intern'],result['rows_mentor'])==(1,6,6)
        pair = result['pairs'][0]
        assert pair['notes'][0]['text']=='Обсудить сроки' and pair['meetings'][0]['agenda']=='Приоритеты'
        assert pair['surveys'][0]['answers']==['Следующая пятница']
        assert pair['analysis']['completeness']==dict(both=6,none=0,intern_only=0,mentor_only=0)
        assert [m['month_index'] for m in pair['months']]==list(range(6))
        dashboard = call('GET','pairs')
        assert dashboard['months_short']==['Сен','Окт','Ноя','Дек','Янв','Фев']
        assert dashboard['summary']['avg_lead_time_months']==pair['analysis']['lead_time_months']
        if prefix=='scale10_questions':
            entry = pair['months'][0]['i']
            assert entry['s']==3 and entry['subscores']=={'tasks':1,'feedback':5}
            assert entry['t']=='Что бы вы улучшили?: Планирование задач.\nС какими трудностями столкнулись?: Долго ждали доступ к отчёту.'
            assert any('шкала приведена' in w for w in result['warnings'])
            assert 'Общий балл рассчитан как среднее по вопросам' in result['warnings']
    cleared = call('POST','import/excel',files=books,data={'preserve_hr_actions':'false'})
    assert all(not cleared['pairs'][0][table] for table in db.ACTIONS)
    earlier = 'ID пары;Месяц;Общая оценка (0–10);Комментарий\nST-02;2026-08;0;Нет обратной связи.'
    extended = call('POST','import/excel',files={'interns_file':('early.csv',earlier.encode('utf-8-sig'))},
                    data={'replace_existing':'false'})['pairs'][0]
    assert [m['month_label'] for m in extended['months']]==['Авг','Сен','Окт','Ноя','Дек','Янв','Фев']
    assert extended['months'][0]['i']['s']==1 and extended['months'][1]['i']['s']==3
    again = call('POST','import/excel',files=books,data={'replace_existing':'false'})
    assert again['rows_intern']==again['rows_mentor']==0
    call('POST','import/reset-seed')
    print('OK four Excel fixtures, six real months, normalized aspects, computed score, both questions, HR actions preserved/cleared')

    token = 'test-only-secret'
    call('PUT','settings',json={'thresholds':{'gap_risk':2.2}})
    assert call('PUT','settings',json={'thresholds':{'gap_warn':1.7}})['thresholds']['gap_risk']==2.2
    assert c.put('/api/settings',json={'thresholds':{'gap_warn':2.5}}).status_code==422
    assert call('GET','settings')['thresholds']['gap_warn']==1.7
    cfg = call('PUT','settings',json=dict(llm_api_key=token))
    assert cfg['has_api_key'] and cfg==call('GET','settings')
    assert 'llm_api_key' not in cfg and token not in json.dumps(cfg)
    cfg = call('PUT','settings',json=dict(gigachat_auth_key=token))
    assert cfg['gigachat_model']=='GigaChat-2' and cfg['has_gigachat_key']
    assert 'gigachat_auth_key' not in call('GET','settings') and token not in json.dumps(cfg)
    invalid = c.put('/api/settings',json=dict(gigachat_auth_key={'value':token}))
    assert invalid.status_code==422 and token not in invalid.text
    from . import llm_adapter as llm
    import httpx
    from uuid import UUID
    requests = []
    def handle(request):
        requests.append(str(request.url))
        if str(request.url)==llm.GIGA_OAUTH:
            assert request.headers['Authorization']=='Basic '+token
            assert UUID(request.headers['RqUID']).version==4 and request.headers['Accept']=='application/json'
            assert request.content==b'scope=GIGACHAT_API_PERS'
            return httpx.Response(200,json={'access_token':'test-token-'+str(len(requests))})
        assert str(request.url)==llm.GIGA_CHAT
        payload = json.loads(request.content)
        assert 'response_format' not in payload and payload['model']=='GigaChat-2' and payload['temperature']==.05
        if len(requests)==2:
            return httpx.Response(401)
        assert request.headers['Authorization']=='Bearer test-token-3'
        return httpx.Response(200,json={'choices':[{'message':{'content':'{}'}}]})
    mock_transport = httpx.MockTransport(handle)
    make_client = httpx.Client
    def client(**kwargs):
        assert kwargs['timeout'].read==18 and kwargs['timeout'].connect==4
        assert kwargs['verify']==str(llm.GIGA_CA)
        return make_client(transport=mock_transport)
    with patch.object(llm,'_token_cache',{}), patch.object(llm.httpx,'Client',client):
        for _ in range(2):
            llm.completion(dict(cfg,engine_mode='gigachat',gigachat_auth_key=token),
                           dict(model='GigaChat-2',temperature=.05,messages=[]))
    assert requests==[llm.GIGA_OAUTH,llm.GIGA_CHAT,llm.GIGA_OAUTH,llm.GIGA_CHAT,llm.GIGA_CHAT]
    print('OK GigaChat OAuth, TLS settings, one 401 retry, token reuse and secret redaction')
    with llm_stub() as (url,calls):
        cfg = call('PUT','settings',json=dict(llm_base_url=url,ollama_url=url,llm_model='stub',ollama_model='stub'))
        for mode in ('openai_compatible','ollama_local'):
            ext = post('analyze/batch',dict(engine_mode=mode,cases=[case('PII',raw)]))['results'][0]['analysis']
            assert ext['engine_mode']==mode and ext['model_name']=='stub'
            assert ext['parameters'][7]['quote'] is None and any('цитата' in w for w in ext['data_warnings'])
            assert ext['quotes'] and all(q['verified'] for q in ext['quotes'])
        assert len(calls)==2 and calls[0][1]=='Bearer '+token and calls[1][1] is None
        for route,auth,payload in calls:
            transmitted = payload['messages'][1]['content']
            assert route=='/v1/chat/completions' and not any(x in transmitted for x in ['Иван','Петров','ivan@','916','2003'])
            assert payload['response_format']['type']=='json_object'
        call('PUT','settings',json=dict(engine_mode='openai_compatible'))
        start = perf_counter()
        response = c.get('/api/pairs?mode=all')
        elapsed = (perf_counter()-start)*1000
        cards = response.json()['pairs']
        assert len(calls)==2 and len(cards)==100 and all(p['analysis']['engine_mode']=='offline_rules' for p in cards)
        assert call('GET','pairs/ST-02')['analysis']['engine_mode']=='openai_compatible'
        assert call('GET','pairs/ST-02')['analysis']['status']=='risk' and len(calls)==3
        assert call('GET','pairs?mode=demo5')['engine_mode']=='openai_compatible' and len(calls)==7
        assert call('GET','pairs?mode=all')['pairs'][1]['analysis']['engine_mode']=='openai_compatible' and len(calls)==7
        print(f'OK 100-pair HTTP list {elapsed:.1f} ms, zero remote calls; detail/demo5 use current model cache')
        call('PUT','settings',json=dict(engine_mode='offline_rules'))
        call('PUT','settings',json=dict(llm_model='unavailable',ollama_model='unavailable'))
        for mode in ('openai_compatible','ollama_local'):
            ext = post('analyze/batch',dict(engine_mode=mode,cases=cases[:1]))['results'][0]['analysis']
            assert ext['engine_mode']=='offline_rules' and any('503' in w for w in ext['data_warnings'])
    assert token not in json.dumps(call('GET','events'))
    print('OK settings key hidden, both real HTTP adapter paths, scrubbed request, invented quote discarded, HTTP 503 fallback')
    with db.connection() as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0]=='ok'


def main():
    source_parity()
    data_dir = Path(__file__).parent/'data'
    data_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data_dir) as directory:
        os.environ['MGTS_DB_PATH'] = str(Path(directory)/'selfcheck.db')
        from .main import app
        with TestClient(app) as client:
            run(client)
    print('PASS — temporary database and HTTP stub closed')


if __name__=='__main__':
    main()

