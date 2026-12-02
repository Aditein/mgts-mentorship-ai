"""Python port of data.js. RNG calls follow the original order for seed parity."""
import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

MONTHS = ['Май', 'Июн', 'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек', 'Янв', 'Фев', 'Мар', 'Апр']


class Generator:
    def __init__(self, templates):
        self.pool = templates
        self.state = 20261126

    def random(self):
        mask = 0xffffffff
        self.state = (self.state + 0x6D2B79F5) & mask
        a = self.state
        t = ((a ^ (a >> 15)) * (1 | a)) & mask
        t ^= (t + ((t ^ (t >> 7)) * (61 | t))) & mask
        return (t ^ (t >> 14)) / 4294967296

    def rnd(self, a, b):
        return a + self.random() * (b - a)

    def pick(self, items):
        return items[int(self.random() * len(items))]

    def pair(self, n):
        p, rand, rnd, pick = self.pool, self.random, self.rnd, self.pick
        dept = pick(p['DEPTS'])
        topic = pick(p['TOPICS'][dept])
        female, mentor_female = rand() < .5, rand() < .45
        weights = p['ARCHETYPES']
        position = rand() * sum(w for _, w in weights)
        for kind, weight in weights:
            position -= weight
            if position <= 0:
                break

        def fill(template):
            return re.sub(r'\{([^{}|]*)\|([^{}]*)\}', lambda m: m[2 if female else 1],
                          template).replace('{t}', topic)

        def one(pool):
            return fill(pick(p[pool]))

        def sentences(pool, count):
            items = p[pool].copy()
            for i in range(len(items) - 1, 0, -1):
                j = int(rand() * (i + 1))
                items[i], items[j] = items[j], items[i]
            return ' '.join(map(fill, items[:count]))

        base_range, mentor_range = {
            'growth': ((3.5, 4), (-.2, .2)), 'stable': ((4.3, 4.75), (-.2, .15)),
            'mid': ((3.8, 4.2), (-.15, .2)), 'recovery': ((4.1, 4.5), (-.1, .2)),
            'burnout': ((4.4, 4.7), (4.5, 4.8)), 'empty': ((3.9, 4.3), (0, .25)),
            'divergence': ((4.3, 4.6), (4.5, 4.8)), 'alarm': ((4.4, 4.7), (-.1, .15)),
            'low': ((3.9, 4.2), (-.3, 0)), 'mentorConcern': ((4.4, 4.7), (4.2, 4.4))
        }[kind]
        base = rnd(*base_range)
        mb = rnd(*mentor_range)
        if kind not in {'burnout', 'divergence', 'mentorConcern'}:
            mb += base
        empty_from = 4 if kind == 'empty' and rand() < .5 else 5
        months = []
        for k in range(6):
            if kind == 'growth':
                i, m = base + k*rnd(.12,.2), mb + k*rnd(.12,.2)
                ti, tm = sentences('I_POS', 2 if k < 2 else 3), sentences('M_POS', 1+k%2)
            elif kind == 'stable':
                i, m = base+rnd(-.1,.1), mb+rnd(-.1,.1)
                ti = sentences('I_POS', 2 if rand() < .5 else 3)
                tm = one('M_SHORT') if rand() < .3 else sentences('M_POS', 1+int(rand()+.5))
            elif kind == 'mid':
                i, m = base+rnd(-.1,.1), mb+rnd(-.1,.1)
                ti = one('I_NEUTRAL') + (' '+one('I_POS') if rand() < .6 else '')
                tm = sentences('M_NEUTRAL' if rand() < .5 else 'M_POS', 1)
            elif kind == 'recovery':
                dip = rnd(.5,.7) if k in (2,3) else .2 if k == 4 else 0
                i, m = base-dip+(.1 if k == 5 else 0), mb-dip*.5
                ti = (sentences('I_DIFFICULT',2) if k in (2,3) else
                      one('I_RECOVER')+' '+one('I_POS') if k >= 4 else sentences('I_POS',2))
                tm = one('M_NEUTRAL') if k in (2,3) else sentences('M_POS',1)
            elif kind == 'burnout':
                i, m = base-((k-2)*rnd(.15,.22) if k >= 3 else 0), mb+rnd(-.1,.1)
                ti = (sentences('I_POS',3)+' '+one('I_POS') if k < 3 else
                      sentences('I_POS',1)+' '+one('I_ALARM') if k == 3 else one('I_DRY'))
                tm = sentences('M_POS',1) if k < 4 else one('M_SHORT')
            elif kind == 'empty':
                i, m = base+rnd(-.1,.1), mb+rnd(-.1,.1)
                ti = '' if k >= empty_from else one('I_NEUTRAL') if k == empty_from-1 else sentences('I_POS',2)
                tm = one('M_SHORT' if rand() < .5 else 'M_NEUTRAL')
            elif kind == 'divergence':
                i, m = base-k*rnd(.1,.16), mb+rnd(-.05,.1)
                ti = sentences('I_POS',2) if k < 2 else one('I_NOFEEDBACK')+(' '+one('I_NEG') if k > 3 else '')
                tm = sentences('M_POS',1) if k < 3 else one('M_SHORT')
            elif kind == 'alarm':
                i, m = base+rnd(-.08,.08), mb+rnd(-.1,.1)
                ti = sentences('I_POS',2) if k < 5 else ' '.join([one('I_POS'),one('I_ALARM'),one('I_ALARM')])
                tm = sentences('M_POS',1)
            elif kind == 'low':
                i, m = base-k*rnd(.14,.2), mb-k*rnd(.05,.12)
                ti = (one('I_NEUTRAL')+' '+one('I_POS') if k < 2 else
                      one('I_NEG')+' '+one('I_ALARM' if k > 3 else 'I_DIFFICULT'))
                tm = one('M_NEUTRAL' if k < 2 else 'M_CONCERN')
            else:
                i, m = base+rnd(-.08,.08), mb-k*rnd(.12,.18)
                ti = sentences('I_POS',2)
                tm = one('M_NEUTRAL') if k < 2 else sentences('M_CONCERN',2 if k > 3 else 1)
            def entry(score, comment):
                return dict(s=math.floor(min(5,max(1,score))*10+.5)/10, t=comment)
            months.append(dict(i=entry(i,ti), m=entry(m,tm)))
        if rand() < .08:
            e = months[int(rnd(0,4))]['i']
            if e['t']:
                e['t'] += ' '+one('PII_SNIPPETS')
        return dict(id=f'ST-{n:02}', mentorId=f'MN-{n:02}', dept=dept, kind=kind, months=months,
                    intern=dict(g='f' if female else 'm', v=int(rand()*6)),
                    mentor=dict(g='f' if mentor_female else 'm', v=int(rand()*6)))


def generate_seed():
    templates = json.loads(Path(__file__).with_name('seed_templates.json').read_text('utf-8'))
    generator = Generator(templates)
    pairs = templates['STORY_PAIRS'] + [generator.pair(n) for n in range(6, 101)]
    for n, pair in enumerate(pairs, 1):
        for k, month in enumerate(pair['months']):
            month.update(month_index=k, month_label=MONTHS[k])
            for side in ('i','m'):
                if n in (96,97,98) and k == 4 and (n == 98 or side == ('i' if n == 96 else 'm')):
                    month[side] = None
                    continue
                e = month[side]
                e['source'] = 'seed'
                if n != 5 and n % 9:
                    e['subscores'] = dict(tasks=e['s'], feedback=round(max(1,e['s']-.2),1),
                                          team=min(5,round(e['s']+.2,1)))
                    if n in (2,4) and side == 'i' and k >= 3:
                        e['subscores'] = dict(tasks=4.8, feedback=2.1, team=4.9)
                if n != 5 and n % 11:
                    late = n == 2 and side == 'i'
                    day = 18 + (2*k if late else (n+k)%3)
                    due = date(2026,k+5,day)
                    if not late and due.weekday()>=5:
                        due += timedelta(days=7-due.weekday())
                    e.update(survey_open_at=f'2026-{k+5:02}-17T09:00:00',
                             submitted_at=f'{due.isoformat()}T{22 if late and k>=3 else 14}:15:00')
    return pairs

