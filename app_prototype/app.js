/* МГТС · Стажировки — Боевой интерактивный HR-интерфейс (FastAPI + офлайн-резерв) */
(function () {
  'use strict';

  // Данные приходят только с сервера. Встроенный снимок (live_data.js) подгружается лишь по явному
  // действию «Автономный демо-режим» либо когда страница открыта как файл без сервера.
  const emptyBundle = () => ({
    dashboard: { pairs: [], summary: { total: 0, risk: 0, watch: 0, ok: 0, growth: 0 }, months_short: [], dataset_source: 'seed' },
    overview: {}
  });
  const DATA = { all: emptyBundle(), demo5: emptyBundle() };

  const API = {
    live: false,
    mode: 'checking',        // 'checking' | 'live' | 'down' | 'offline'
    checking: true,
    base: '',
    health: null,
    settings: null,
    loadedModes: {},
    revision: null,          // последняя известная ревизия данных на сервере (GET /api/version)
    lastEvent: null,
    busy: 0,                 // число собственных запросов-мутаций в полёте
    polling: false,
    failCount: 0,
    pendingRender: false,
    switching: false
  };

  function resolveApiBase() {
    const q = /[?&]api=([^&#]+)/.exec(window.location.search || '');
    if (q) return decodeURIComponent(q[1]).replace(/\/+$/, '');
    if (window.location.protocol === 'http:' || window.location.protocol === 'https:') {
      const p = (window.location.pathname || '').replace(/\/index\.html$/, '').replace(/\/+$/, '');
      return p;
    }
    return 'http://127.0.0.1:8000';
  }
  API.base = resolveApiBase();

  async function apiFetch(method, path, body, opts) {
    const o = opts || {};
    const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), o.timeout || 45000) : null;
    const init = { method, headers: { Accept: 'application/json' } };
    if (method === 'GET') init.cache = 'no-store';
    if (ctrl) init.signal = ctrl.signal;
    if (typeof FormData !== 'undefined' && body instanceof FormData) {
      init.body = body;
    } else if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    try {
      const resp = await fetch(API.base + path, init);
      const text = await resp.text();
      let payload = null;
      try { payload = text ? JSON.parse(text) : null; } catch (_) { payload = null; }
      if (!resp.ok) {
        const msg = (payload && (payload.detail || payload.message)) || ('Ошибка сервера (' + resp.status + ')');
        throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
      }
      return payload;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  // Собственные изменения (импорт, сброс, заметки HR…) не должны выглядеть как «внешний ответ из формы»:
  // после успешной мутации запоминаем новую ревизию сервера, а опрос в это время не вмешивается.
  async function apiMutate(method, path, body, opts) {
    API.busy++;
    try {
      const res = await apiFetch(method, path, body, opts);
      await syncRevision();
      return res;
    } finally {
      API.busy = Math.max(0, API.busy - 1);
    }
  }

  async function syncRevision() {
    try {
      const v = await apiFetch('GET', '/api/version', undefined, { timeout: 3000 });
      if (v && v.revision != null) { API.revision = v.revision; API.lastEvent = v.last_event || null; }
    } catch (_) { /* ревизия подтянется при следующем опросе */ }
  }

  function serverOrigin() {
    if (API.base && /^https?:\/\//i.test(API.base)) return API.base;
    if (window.location.protocol === 'http:' || window.location.protocol === 'https:') {
      return window.location.origin + (API.base || '');
    }
    return 'http://localhost:8000';
  }

  function webhookUrl() {
    return serverOrigin() + '/api/forms/webhook';
  }

  const STATE = {
    ds: 'all',               // 'all' (сервер) | 'demo5' (только автономный демо-режим)
    view: 'overview',        // 'overview' | 'analytics' | 'pairs' | 'rating' | 'detail' | 'forms' | 'settings'
    prevView: 'pairs',

    // Обзор
    overviewChart: 'health', // 'health' | 'scores' | 'signals'
    overviewMatrix: 'lights',

    // Аналитика
    analyticsMonth: 5,
    analyticsPlaying: false,
    analyticsTimer: null,
    analyticsFilter: 'top10', // 'top10' | 'quiet' | 'growth' | 'all'
    analyticsDept: null,
    analyticsSelectedPair: null,
    signalMode: 'bars',      // 'bars' | 'radar'
    analyticsSignalScope: 'month', // 'month' | 'all'

    // Рейтинг (отдельная вкладка)
    rankEntity: 'interns',   // 'interns' | 'mentors'
    rankDir: 'desc',         // 'desc' (сначала лучшие) | 'asc' (сначала риск)
    rankDept: 'ALL',
    rankSearch: '',
    rankLimit: 25,

    // Пары
    pairsView: 'cards',      // 'cards' | 'table'
    pairsStatus: 'all',      // 'all' | 'risk' | 'watch' | 'quiet' | 'growth' | 'ok' | 'norm'
    pairsDept: 'ALL',
    pairsSearch: '',
    pairsFocus: null,        // { title, pairIds }
    pairsLimit: 18,

    // Досье
    pairId: '',
    detailMonth: 5,
    detailActionTab: 'meeting', // 'meeting' | 'survey' | 'decision'
    techOpen: false,
    reanalyzing: false,

    // Анкеты
    inviteDept: 'IT',
    inviteGenerated: [],     // [{ intern, mentor, dept }] — созданные HR постоянные пары ссылок
    manualTestOpen: false,
    simPairId: '',
    simRole: 'i',
    simMonth: null,          // null = следующая контрольная точка (например, «Месяц 7»)
    simInternScores: [4, 4, 2, 5, 5, 4, 4],
    simMentorScores: [4, 4, 4, 4, 4, 4],
    simText: 'Задач стало заметно больше, к пятнице устаю и не успеваю спокойно разобрать сложные вопросы, хотя в целом команда нравится.',
    simText2: '',
    simRunning: false,
    simStep: 0,
    simResult: null,
    simError: null,
    excelInternFile: null,
    excelMentorFile: null,
    excelFile: null,
    excelReplace: false,
    excelAnalyzing: false,
    excelStep: 0,
    excelDone: null,
    excelError: null,
    excelWarnings: [],
    docxBusy: false,
    docxDone: null,

    // Настройки
    engine: 'offline_rules',
    thrScore: 3.5,
    thrGap: 0.8,
    thrRisk: 55,
    savingSettings: false,
    privacyOn: true,
    privacySample: 'Иван Петров (+7 (000) 000-00-01, fixture-01@example.invalid) помог быстро закрыть выгрузку.',
    serverPiiOut: null,
    serverPiiHits: null
  };

  const STATUS_META = {
    risk:   { key: 'risk',   label: 'Критичный сигнал', short: 'Критичный сигнал', pill: 'pill-risk',   color: '#C2362B', order: 0 },
    watch:  { key: 'watch',  label: 'Зона внимания',    short: 'Зона внимания',    pill: 'pill-watch',  color: '#B4690E', order: 1 },
    ok:     { key: 'ok',     label: 'Стабильно',        short: 'Стабильно',        pill: 'pill-blue',   color: '#008AE0', order: 2 },
    growth: { key: 'growth', label: 'Сильный рост',     short: 'Сильный рост',     pill: 'pill-growth', color: '#147A50', order: 3 }
  };
  // Зелёный светофор исторического месяца (не итоговый статус пары)
  const GREEN_MONTH_META = { key: 'green', label: 'Положительная оценка', short: 'Положительная оценка', pill: 'pill-growth', color: '#147A50', order: 2 };

  const FULL_MONTHS = {
    'Янв': 'Январь', 'Фев': 'Февраль', 'Мар': 'Март', 'Апр': 'Апрель',
    'Май': 'Май', 'Июн': 'Июнь', 'Июл': 'Июль', 'Авг': 'Август',
    'Сен': 'Сентябрь', 'Окт': 'Октябрь', 'Ноя': 'Ноябрь', 'Дек': 'Декабрь'
  };
  const MONTHS_IN = {
    'Янв': 'январе', 'Фев': 'феврале', 'Мар': 'марте', 'Апр': 'апреле',
    'Май': 'мае', 'Июн': 'июне', 'Июл': 'июле', 'Авг': 'августе',
    'Сен': 'сентябре', 'Окт': 'октябре', 'Ноя': 'ноябре', 'Дек': 'декабре'
  };

  const appEl = document.getElementById('app');
  const floatEl = document.getElementById('float-card');
  const toastWrap = document.getElementById('toast-wrap');
  const navCountEl = document.getElementById('nav-count');

  // ---------- Утилиты ----------
  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtNum(v, digits) {
    if (v == null || Number.isNaN(Number(v))) return '—';
    const d = digits == null ? 1 : digits;
    return Number(v).toFixed(d).replace('.', ',');
  }

  function curBundle() {
    return DATA[STATE.ds] || DATA.all;
  }

  function curPairs() {
    return curBundle().dashboard.pairs || [];
  }

  function curOverview() {
    return curBundle().overview;
  }

  function curMonths() {
    return curBundle().dashboard.months_short || [];
  }

  function pairById(id) {
    return curPairs().find(p => p.id === id) || curPairs()[0];
  }

  function pairCtx(id) {
    const map = (curOverview() && curOverview().pair_context) || {};
    return map[id] || {};
  }

  function isQuiet(p) {
    const ctx = pairCtx(p.id);
    if (ctx.quiet_disengagement) return true;
    const fg = (curOverview().focus_groups || []).find(g => g.key === 'quiet');
    return !!(fg && (fg.pair_ids || []).includes(p.id));
  }

  function renderAvatar(person, size) {
    const g = (person && person.g) || 'm';
    const v = (person && person.v != null) ? person.v : 0;
    if (window.Avatars && typeof window.Avatars.render === 'function') {
      return window.Avatars.render(g, v, size);
    }
    return '<span style="display:inline-block;width:' + size + 'px;height:' + size + 'px;border-radius:50%;background:#E6ECF3"></span>';
  }

  function hashOffset(str, salt) {
    let h = salt || 2166136261;
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return ((h >>> 0) % 1000) / 1000 - 0.5;
  }

  // kind: undefined | 'live' (новый ответ из формы) | 'error' | 'ok'
  function showToast(msg, kind) {
    const el = document.createElement('div');
    el.className = 'toast' + (kind ? ' toast-' + kind : '');
    if (kind === 'live') {
      const dot = document.createElement('span');
      dot.className = 'toast-dot';
      el.appendChild(dot);
    }
    el.appendChild(document.createTextNode(msg));
    toastWrap.appendChild(el);
    while (toastWrap.children.length > 4) toastWrap.removeChild(toastWrap.firstChild);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateY(6px)';
      el.style.transition = 'opacity 200ms ease, transform 200ms ease';
      setTimeout(() => el.remove(), 220);
    }, kind === 'live' || kind === 'error' ? 6500 : 2800);
  }

  // ---------- Контрольные точки, светофор, эпизоды ----------
  const LIGHT_META = {
    green:  { label: 'Положительная оценка', order: 2 },
    yellow: { label: 'Зона внимания',        order: 1 },
    red:    { label: 'Критичный сигнал',     order: 0 }
  };

  function lightLabel(light, legend) {
    return (legend && legend[light]) || (LIGHT_META[light] && LIGHT_META[light].label) || 'Нет данных';
  }

  function shortMonth(label) {
    const m = /(\d+)/.exec(String(label || ''));
    return m ? 'М' + m[1] : String(label || '');
  }

  function periodNums(period) {
    return (String(period || '').match(/\d+/g) || []).map(Number);
  }

  function shortPeriod(period) {
    const n = periodNums(period);
    if (!n.length) return String(period || '');
    return n[0] === n[n.length - 1] ? 'М' + n[0] : 'М' + n[0] + '–М' + n[n.length - 1];
  }

  function monthWithYear(label) {
    return FULL_MONTHS[label] ? FULL_MONTHS[label] + ' 2026' : String(label == null ? '' : label);
  }

  function monthsRangeText(months) {
    if (!months.length) return '';
    const first = months[0], last = months[months.length - 1];
    if (FULL_MONTHS[first] && FULL_MONTHS[last]) return FULL_MONTHS[first] + ' — ' + FULL_MONTHS[last] + ' 2026';
    return first + ' — ' + last;
  }

  function pluralPairs(n) {
    const a = Math.abs(n) % 100, b = a % 10;
    if (a > 10 && a < 20) return 'пар';
    if (b === 1) return 'пара';
    if (b >= 2 && b <= 4) return 'пары';
    return 'пар';
  }

  function lastLightOf(analysis) {
    const tl = (analysis && analysis.monthly_traffic_light) || [];
    for (let i = tl.length - 1; i >= 0; i--) if (tl[i] && tl[i].light) return tl[i];
    return null;
  }

  // Запись светофора для месяца с индексом mIdx
  function lightRowFor(pair, mIdx) {
    const tl = ((pair && pair.analysis) || {}).monthly_traffic_light || [];
    if (!tl.length) return null;
    const mi = (((pair && pair.months) || [])[mIdx] || {}).month_index;
    const idx = mi != null ? mi : mIdx;
    return tl.find(t => t && t.month_index === idx) || tl[mIdx] || null;
  }

  // ЕДИНЫЙ статус пары: на последнем месяце (или без месяца) — итоговый статус анализа;
  // на историческом месяце — цвет светофора именно этого месяца.
  function pairStatusInfo(pair, mIdx) {
    const a = (pair && pair.analysis) || {};
    const fin = STATUS_META[a.status] || STATUS_META.ok;
    const last = ((pair && pair.months) || []).length - 1;
    if (mIdx == null || mIdx >= last) return fin;
    const row = lightRowFor(pair, mIdx);
    if (!row) return fin;
    if (row.light === 'red') return STATUS_META.risk;
    if (row.light === 'yellow') return STATUS_META.watch;
    if (row.light === 'green') return GREEN_MONTH_META;
    return fin;
  }

  function pairStatusLabel(pair, mIdx) {
    return pairStatusInfo(pair, mIdx).label;
  }

  function rerenderKeepScroll(fn) {
    const y = window.scrollY;
    fn();
    window.scrollTo({ top: y, behavior: 'instant' });
  }

  function showFloat(html, clientX, clientY) {
    floatEl.innerHTML = html;
    floatEl.hidden = false;
    const w = floatEl.offsetWidth || 280;
    const h = floatEl.offsetHeight || 120;
    const pad = 14;
    let x = clientX + 16;
    let y = clientY - h / 2;
    if (x + w > window.innerWidth - pad) x = clientX - w - 16;
    if (x < pad) x = pad;
    if (y + h > window.innerHeight - pad) y = window.innerHeight - h - pad;
    if (y < pad) y = pad;
    floatEl.style.left = Math.round(x) + 'px';
    floatEl.style.top = Math.round(y) + 'px';
  }

  function hideFloat() {
    floatEl.hidden = true;
  }

  function stopPlayback() {
    if (STATE.analyticsTimer) {
      clearInterval(STATE.analyticsTimer);
      STATE.analyticsTimer = null;
    }
    STATE.analyticsPlaying = false;
  }

  function maskPrivacyHtml(raw) {
    let s = esc(raw);
    if (!STATE.privacyOn) return s;
    // Email
    s = s.replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, '<span class="pii-mark">[ПОЧТА]</span>');
    // Телефоны
    s = s.replace(/(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}/g, '<span class="pii-mark">[ТЕЛЕФОН]</span>');
    // ФИО (2–3 слова с заглавной кириллицы, с безопасными границами)
    s = s.replace(/(?<![А-ЯЁа-яё])[А-ЯЁ][а-яё]{2,}\s+[А-ЯЁ][а-яё]{2,}(?:\s+[А-ЯЁ][а-яё]{3,})?(?![А-ЯЁа-яё])/g, '<span class="pii-mark">[ФИО]</span>');
    return s;
  }

  function maskPrivacyPlain(raw) {
    let s = String(raw || '');
    if (!STATE.privacyOn) return s;
    s = s.replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, '[ПОЧТА]');
    s = s.replace(/(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}/g, '[ТЕЛЕФОН]');
    s = s.replace(/(?<![А-ЯЁа-яё])[А-ЯЁ][а-яё]{2,}\s+[А-ЯЁ][а-яё]{2,}(?:\s+[А-ЯЁ][а-яё]{3,})?(?![А-ЯЁа-яё])/g, '[ФИО]');
    return s;
  }

  function bestQuoteForPair(p) {
    const qs = (p.analysis && p.analysis.quotes) || [];
    const nonTrivial = qs.find(q => q && q.text && q.text.length > 26);
    if (nonTrivial) return nonTrivial.text;
    const months = p.months || [];
    for (let i = months.length - 1; i >= 0; i--) {
      const t = months[i] && months[i].i && (months[i].i.t_scrubbed || months[i].i.t);
      if (t && t.length > 18) return t;
    }
    return (qs[0] && qs[0].text) || 'Комментариев пока немного — пара идёт в штатном режиме.';
  }

  function humanStory(p) {
    const a = p.analysis || {};
    const status = a.status || 'ok';
    const ctx = pairCtx(p.id);
    const iS = a.last_intern_score;
    const mS = a.last_mentor_score;
    const gap = (mS != null && iS != null) ? (Number(mS) - Number(iS)) : 0;
    if (ctx.quiet_disengagement) {
      return 'Оценки стажёра ещё высокие (' + fmtNum(iS) + '), но в комментариях уже появились признаки усталости — важно мягко поговорить до спада.';
    }
    if (status === 'risk') {
      if (a.cause === 'overload_burnout') {
        if (gap >= 0.4) {
          return 'Стажёр устаёт от объёма задач (' + fmtNum(iS) + '), тогда как наставник оценивает прогресс на ' + fmtNum(mS) + ' — стоит помочь с приоритетами.';
        }
        return 'Обе стороны фиксируют спад (' + fmtNum(iS) + ' и ' + fmtNum(mS) + ') из-за накопленной нагрузки и усталости — стоит пересмотреть приоритеты.';
      }
      if (a.cause === 'no_feedback') {
        if (gap >= 0.4) {
          return 'Стажёру не хватает регулярных сверок с наставником (' + fmtNum(iS) + ' против ' + fmtNum(mS) + ') — короткий разбор поможет вернуть опору.';
        }
        return 'Стажёру не хватает регулярных сверок с наставником — короткая встреча поможет вернуть опору и ясность по задачам.';
      }
      if (a.cause === 'skill_gap') {
        if (gap <= -0.5) {
          return 'Стажёр оценивает работу высоко (' + fmtNum(iS) + '), но наставник снизил балл до ' + fmtNum(mS) + ' из-за ошибок и доработок по задачам.';
        }
        return 'В задачах появились пробелы по инструментам — нужен план точечной помощи, чтобы не копить фрустрацию.';
      }
      return 'В паре сработали тревожные сигналы по динамике или текстам анкет — проверьте детали справа.';
    }
    if (status === 'watch') {
      return 'Пока оценки выглядят спокойно, но ответы стали короче или просела динамика — стоит мягко уточнить настрой.';
    }
    if (status === 'growth') {
      return 'Стажёр уверенно берёт сложные задачи, оценки обеих сторон стабильно высокие — сильный результат стажировки.';
    }
    return 'Стажировка идёт ровно и предсказуемо: стажёр и наставник смотрят на прогресс одинаково.';
  }

  function humanCauseShort(p) {
    const a = p.analysis || {};
    if (isQuiet(p)) return 'Тихий уход';
    if (a.cause && a.cause !== 'none' && a.cause_label) return a.cause_label;
    if (a.status === 'growth') return 'Уверенный рост';
    if (a.status === 'ok') return 'Ровный ход';
    return (a.primary_signal && a.primary_signal.short) || 'Сигналы анкет';
  }

  function scoreSeries(pairs, monthIdx) {
    let iSum = 0, iN = 0, mSum = 0, mN = 0;
    for (const p of pairs) {
      const m = p.months && p.months[monthIdx];
      if (!m) continue;
      if (m.i && m.i.s != null) { iSum += Number(m.i.s); iN++; }
      if (m.m && m.m.s != null) { mSum += Number(m.m.s); mN++; }
    }
    return {
      intern: iN ? iSum / iN : null,
      mentor: mN ? mSum / mN : null
    };
  }

  function smoothPath(pts) {
    if (!pts.length) return '';
    if (pts.length === 1) return 'M' + pts[0][0].toFixed(1) + ',' + pts[0][1].toFixed(1);
    let d = 'M' + pts[0][0].toFixed(1) + ',' + pts[0][1].toFixed(1);
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[Math.max(0, i - 1)];
      const p1 = pts[i];
      const p2 = pts[i + 1];
      const p3 = pts[Math.min(pts.length - 1, i + 2)];
      const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
      const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
      const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
      const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
      d += ' C' + cp1x.toFixed(1) + ',' + cp1y.toFixed(1) + ' ' + cp2x.toFixed(1) + ',' + cp2y.toFixed(1) + ' ' + p2[0].toFixed(1) + ',' + p2[1].toFixed(1);
    }
    return d;
  }

  function miniSparkSvg(p) {
    const ms = p.months || [];
    const W = 74, H = 24, pad = 3;
    const xAt = idx => pad + (idx / Math.max(1, ms.length - 1)) * (W - pad * 2);
    const yAt = s => H - pad - ((Math.max(1.5, Math.min(5, s)) - 1.5) / 3.5) * (H - pad * 2);
    const iPts = [], mPts = [];
    ms.forEach((m, idx) => {
      if (m.i && m.i.s != null) iPts.push([xAt(idx), yAt(m.i.s)]);
      if (m.m && m.m.s != null) mPts.push([xAt(idx), yAt(m.m.s)]);
    });
    const lastI = iPts[iPts.length - 1];
    const stCol = (STATUS_META[p.analysis && p.analysis.status] || STATUS_META.ok).color;
    return (
      '<svg width="' + W + '" height="' + H + '" viewBox="0 0 ' + W + ' ' + H + '" aria-hidden="true">' +
        (mPts.length > 1 ? '<path d="' + smoothPath(mPts) + '" fill="none" stroke="#B6C0D0" stroke-width="1.35" stroke-dasharray="2.5 2.5"/>' : '') +
        (iPts.length > 1 ? '<path d="' + smoothPath(iPts) + '" fill="none" stroke="' + stCol + '" stroke-width="2" stroke-linecap="round"/>' : '') +
        (lastI ? '<circle cx="' + lastI[0].toFixed(1) + '" cy="' + lastI[1].toFixed(1) + '" r="2.6" fill="' + stCol + '"/>' : '') +
      '</svg>'
    );
  }

  function animateNumbers(root) {
    const els = root.querySelectorAll('[data-count]');
    els.forEach(el => {
      const target = parseFloat(el.dataset.count);
      const suffix = el.dataset.suffix || '';
      const digits = parseInt(el.dataset.digits || '0', 10);
      if (Number.isNaN(target)) return;
      const start = performance.now();
      const dur = 520;
      function frame(now) {
        const t = Math.min(1, (now - start) / dur);
        const eased = 1 - Math.pow(1 - t, 3);
        const val = target * eased;
        el.textContent = (digits > 0 ? val.toFixed(digits).replace('.', ',') : Math.round(val)) + suffix;
        if (t < 1) requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
    });
  }

  // ---------- Навигация и синхронизация с FastAPI ----------
  function scaleModeNow() {
    return curPairs().length <= 10 ? 'finale5' : 'demo100';
  }

  function syncHeader() {
    document.querySelectorAll('.nav-btn').forEach(btn => {
      const target = btn.dataset.go;
      const active = STATE.view === target || (STATE.view === 'detail' && target === 'pairs');
      btn.classList.toggle('is-active', active);
    });
    const gear = document.getElementById('btn-settings');
    if (gear) gear.classList.toggle('is-active', STATE.view === 'settings');
    const hasData = curPairs().length > 0;
    const scaleNow = scaleModeNow();
    document.querySelectorAll('[data-scale]').forEach(btn => {
      btn.classList.toggle('is-active', hasData && btn.dataset.scale === scaleNow);
      btn.disabled = API.switching;
    });
    if (navCountEl) navCountEl.textContent = String(curPairs().length);
    syncLiveBadge();
  }

  function syncLiveBadge() {
    const badge = document.getElementById('live-badge');
    const txt = document.getElementById('live-text');
    if (!badge || !txt) return;
    badge.classList.toggle('is-down', API.mode === 'down');
    badge.classList.toggle('is-off', API.mode === 'offline' || API.mode === 'checking');
    if (API.mode === 'down') {
      txt.textContent = 'Нет связи';
      badge.title = 'Нет связи с сервером — автообновление приостановлено';
    } else if (API.mode === 'offline') {
      txt.textContent = 'Офлайн';
      badge.title = 'Автономный демо-режим: сервер не подключён, данные не обновляются';
    } else if (API.mode === 'checking') {
      txt.textContent = 'Live';
      badge.title = 'Подключаемся к серверу…';
    } else {
      txt.textContent = 'Live';
      badge.title = 'Автообновление при новых ответах из форм';
    }
  }

  // Баннер состояния соединения: явная ошибка либо плашка автономного режима
  function syncBanner() {
    const el = document.getElementById('conn-banner');
    if (!el) return;
    if (API.mode === 'down') {
      el.hidden = false;
      el.className = 'conn-banner is-down';
      el.innerHTML =
        '<span class="conn-ico" aria-hidden="true">⚠</span>' +
        '<span class="conn-text"><strong>Нет связи с сервером.</strong> ' +
          (curPairs().length ? 'Показаны последние полученные данные — они могут быть неактуальны.' : 'Данные не загружены.') +
        '</span>' +
        '<span class="conn-actions">' +
          '<button type="button" class="btn btn-sm" data-conn="retry">Повторить</button>' +
          '<button type="button" class="btn btn-sm btn-soft" data-conn="offline">Автономный демо-режим</button>' +
        '</span>';
    } else if (API.mode === 'offline') {
      el.hidden = false;
      el.className = 'conn-banner is-offline';
      el.innerHTML =
        '<span class="conn-ico" aria-hidden="true">◌</span>' +
        '<span class="conn-text"><strong>Автономный демо-режим.</strong> Встроенный снимок данных, сервер не подключён — новые ответы из форм не поступают.</span>' +
        '<span class="conn-actions"><button type="button" class="btn btn-sm" data-conn="retry">Подключиться к серверу</button></span>';
    } else {
      el.hidden = true;
      el.innerHTML = '';
    }
  }

  async function loadScriptOnce(src) {
    if (window.MGTS_LIVE) return true;
    return new Promise(resolve => {
      const sc = document.createElement('script');
      sc.src = src;
      sc.onload = () => resolve(true);
      sc.onerror = () => resolve(false);
      document.head.appendChild(sc);
    });
  }

  // Явный переход в автономный режим (только по кнопке или если страница открыта как файл без сервера)
  async function enterOfflineDemo() {
    const ok = await loadScriptOnce('live_data.js');
    if (!ok || !window.MGTS_LIVE) {
      API.mode = 'down';
      syncBanner(); syncHeader(); render();
      showToast('Не удалось открыть автономный снимок данных', 'error');
      return;
    }
    const snap = JSON.parse(JSON.stringify(window.MGTS_LIVE));
    DATA.all = snap.all || emptyBundle();
    DATA.demo5 = snap.demo5 || emptyBundle();
    API.live = false;
    API.mode = 'offline';
    API.checking = false;
    STATE.ds = DATA.demo5.dashboard.pairs.length ? 'demo5' : 'all';
    validateAnalyticsDept(curPairs());
    const first = curPairs()[0];
    STATE.pairId = first ? first.id : '';
    STATE.analyticsMonth = Math.max(0, curMonths().length - 1);
    syncBanner(); syncHeader(); render();
  }

  // Переключатель масштаба: «Демо 5 пар» ↔ «Стресс-тест 100 пар»
  async function switchScale(mode) {
    if (API.switching) return;
    if (API.mode === 'offline') {
      const next = mode === 'finale5' ? 'demo5' : 'all';
      if (!DATA[next].dashboard.pairs.length || next === STATE.ds) return;
      stopPlayback();
      STATE.ds = next;
      resetViewSelections();
      syncHeader(); render();
      showToast('Открыто пар: ' + curPairs().length);
      return;
    }
    if (API.mode !== 'live') { showToast('Нет связи с сервером — переключить набор данных нельзя', 'error'); return; }
    const src = (curBundle().dashboard && curBundle().dashboard.dataset_source) || 'seed';
    const n = curPairs().length;
    if (src === 'seed' && ((mode === 'finale5' && n === 5) || (mode === 'demo100' && n === 100))) {
      showToast(mode === 'finale5' ? 'Уже открыто демо из 5 пар' : 'Уже открыт стресс-тест на 100 пар');
      return;
    }
    if (src === 'excel' && !window.confirm('Загруженные из Excel данные будут заменены набором «' + (mode === 'finale5' ? 'Демо 5 пар' : 'Стресс-тест 100 пар') + '». Продолжить?')) return;
    API.switching = true;
    stopPlayback();
    syncHeader();
    try {
      await apiMutate('POST', '/api/reset-seed?mode=' + encodeURIComponent(mode), undefined, { timeout: 120000 });
      API.loadedModes = {};
      STATE.ds = 'all';
      STATE.excelDone = null; STATE.excelError = null; STATE.excelStep = 0; STATE.excelWarnings = [];
      STATE.excelFile = null; STATE.excelInternFile = null; STATE.excelMentorFile = null;
      await refreshDataset('all', true);
      resetViewSelections();
      showToast(mode === 'finale5'
        ? 'Загружено 5 синтетических пар'
        : 'Загружен стресс-тест: ' + curPairs().length + ' пар', 'ok');
    } catch (err) {
      showToast('Не удалось переключить набор данных: ' + err.message, 'error');
    } finally {
      API.switching = false;
      syncHeader();
      render();
    }
  }

  function resetViewSelections() {
    STATE.pairsFocus = null;
    STATE.pairsDept = 'ALL';
    validateAnalyticsDept(curPairs());
    STATE.analyticsSelectedPair = null;
    STATE.analyticsMonth = Math.max(0, curMonths().length - 1);
    STATE.overviewMatrix = 'lights';
    const first = curPairs()[0];
    STATE.pairId = first ? first.id : '';
    if (STATE.view === 'detail') STATE.view = 'overview';
  }

  async function refreshDataset(mode, silent) {
    if (!API.live) return false;
    const m = mode || STATE.ds;
    try {
      const [dashboard, overview, ver] = await Promise.all([
        apiFetch('GET', '/api/pairs?mode=' + encodeURIComponent(m)),
        apiFetch('GET', '/api/overview?mode=' + encodeURIComponent(m)),
        apiFetch('GET', '/api/version?_=' + Date.now(), undefined, { timeout: 5000 }).catch(() => null)
      ]);
      DATA[m] = { dashboard, overview };
      if (m === STATE.ds) validateAnalyticsDept(curPairs());
      API.loadedModes[m] = true;
      if (ver && ver.revision != null) { API.revision = ver.revision; API.lastEvent = ver.last_event || null; }
      const ms = (dashboard && dashboard.months_short) || [];
      if (ms.length && STATE.analyticsMonth >= ms.length) {
        STATE.analyticsMonth = Math.max(0, ms.length - 1);
      }
      if (dashboard && dashboard.pairs && dashboard.pairs.length) {
        if (!dashboard.pairs.some(p => p.id === STATE.pairId)) {
          STATE.pairId = dashboard.pairs[0].id;
        }
        const curP = dashboard.pairs.find(p => p.id === STATE.pairId);
        if (curP && curP.months && curP.months.length && STATE.detailMonth >= curP.months.length) {
          STATE.detailMonth = Math.max(0, curP.months.length - 1);
        }
      }
      syncHeader();
      if (!silent) render();
      return true;
    } catch (err) {
      if (!silent) showToast('Не удалось обновить срез: ' + err.message, 'error');
      return false;
    }
  }

  async function fetchSettings() {
    if (!API.live) return;
    try {
      const s = await apiFetch('GET', '/api/settings');
      API.settings = s;
      if (s.engine_mode) STATE.engine = s.engine_mode;
      if (s.thresholds) {
        if (s.thresholds.low_score != null) STATE.thrScore = Number(s.thresholds.low_score);
        if (s.thresholds.gap_warn != null) STATE.thrGap = Number(s.thresholds.gap_warn);
      }
      STATE.privacyOn = !!(s.pii_names || s.pii_phones || s.pii_emails);
      if (STATE.view === 'settings') renderSettings();
    } catch (_) { /* оставляем локальные значения */ }
  }

  async function bootLiveApi() {
    API.mode = 'checking';
    syncLiveBadge();
    try {
      const h = await apiFetch('GET', '/api/health', undefined, { timeout: 4000 });
      if (h && h.ok) {
        API.live = true;
        API.health = h;
        STATE.ds = 'all';
        const loaded = await refreshDataset('all', true);
        if (!loaded) throw new Error('Не удалось загрузить данные пар');
        API.mode = 'live';
        API.checking = false;
        API.failCount = 0;
        await fetchSettings();
        STATE.analyticsMonth = Math.max(0, curMonths().length - 1);
        syncHeader(); syncBanner(); render();
        applyHashRoute();
        return;
      }
    } catch (_) { /* сервер недоступен — ниже */ }
    API.live = false;
    API.checking = false;
    if (window.location.protocol === 'file:') {
      // Страница открыта как файл и сервера нет — честный автономный режим с плашкой
      await enterOfflineDemo();
      return;
    }
    API.mode = 'down';
    syncHeader(); syncBanner(); render();
  }

  // Диплинк на досье пары: /#pair=ST-06 или /#pair=ST-06&month=0 (ссылка «Открыть досье» из онлайн-анкеты)
  function parseHashRoute() {
    const raw = (window.location.hash || '').replace(/^#\/?/, '');
    if (!raw || !/(?:^|&)pair=/.test(raw)) return null;
    const params = new URLSearchParams(raw);
    const id = (params.get('pair') || '').trim();
    if (!id) return null;
    const mRaw = params.get('month');
    const month = (mRaw != null && mRaw !== '' && !Number.isNaN(Number(mRaw))) ? parseInt(mRaw, 10) : undefined;
    return { id, month };
  }

  function normPairKey(s) {
    return String(s || '').trim().toUpperCase().replace(/^ST-/, 'СТ-').replace(/^CT-/, 'СТ-');
  }

  async function applyHashRoute() {
    const route = parseHashRoute();
    if (!route) return;
    const want = normPairKey(route.id);
    const findPair = () => curPairs().find(x => x.id === route.id || normPairKey(x.id) === want);
    let p = findPair();
    if (!p && API.live) {
      await refreshDataset(STATE.ds, true);
      p = findPair();
    }
    if (!p) { showToast('Пара ' + route.id + ' не найдена в текущих данных', 'error'); return; }
    go('detail', { pairId: p.id, month: route.month });
  }
  window.addEventListener('hashchange', () => { if (parseHashRoute() && API.mode === 'live') applyHashRoute(); });

  async function retryConnection() {
    API.mode = 'checking';
    syncBanner(); syncLiveBadge();
    render();
    await bootLiveApi();
    if (API.mode === 'live') showToast('Связь с сервером восстановлена', 'ok');
  }

  // ---------- Живое автообновление: опрос GET /api/version раз в 4 секунды ----------
  const POLL_MS = 4000;

  function isTyping() {
    const el = document.activeElement;
    return !!(el && appEl.contains(el) && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) && el.type !== 'checkbox' && el.type !== 'file');
  }

  function rerenderCurrent() {
    if (STATE.view === 'settings') { syncHeader(); return; }
    if (STATE.view === 'forms' && (STATE.excelAnalyzing || STATE.simRunning || STATE.docxBusy)) { syncHeader(); return; }
    if (STATE.view === 'analytics') stopPlayback();
    hideFloat();
    rerenderKeepScroll(() => { syncHeader(); render(); });
  }

  async function pollVersion() {
    if (document.visibilityState !== 'visible') return;
    if (API.polling || API.busy > 0 || API.switching) return;
    if (API.mode !== 'live' && API.mode !== 'down') return;
    API.polling = true;
    try {
      const v = await apiFetch('GET', '/api/version?_=' + Date.now(), undefined, { timeout: 2500 });
      if (!v || v.revision == null) throw new Error('bad version');
      API.failCount = 0;
      if (API.busy > 0 || API.switching) return;
      if (API.mode === 'down') {
        // связь вернулась
        API.live = true;
        API.mode = 'live';
        STATE.ds = 'all';
        await refreshDataset('all', true);
        syncBanner(); syncHeader(); rerenderCurrent();
        showToast('Связь с сервером восстановлена — данные обновлены', 'ok');
        return;
      }
      if (API.revision == null) { API.revision = v.revision; API.lastEvent = v.last_event || null; return; }
      if (v.revision !== API.revision) {
        const prevRev = API.revision;
        const ok = await refreshDataset('all', true);
        if (!ok) return;
        if (API.revision === prevRev) { API.revision = v.revision; API.lastEvent = v.last_event || null; }
        const msg = (v.last_event && v.last_event.message) || 'данные изменены';
        const isForm = !v.last_event || v.last_event.type === 'webhook';
        if (isTyping()) API.pendingRender = true; else rerenderCurrent();
        showToast(isForm
          ? 'Получен новый ответ: ' + msg + ' — дашборд обновлён'
          : 'Данные изменены: ' + msg + ' — дашборд обновлён', 'live');
      }
    } catch (_) {
      API.failCount++;
      if (API.mode === 'live' && API.failCount >= 2) {
        API.mode = 'down';
        syncBanner(); syncHeader();
        if (!curPairs().length) render();
      }
    } finally {
      API.polling = false;
    }
  }

  setInterval(pollVersion, POLL_MS);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') pollVersion(); });
  document.addEventListener('focusout', () => {
    setTimeout(() => {
      if (API.pendingRender && !isTyping()) { API.pendingRender = false; rerenderCurrent(); }
    }, 80);
  });

  function highlightBackendPii(raw) {
    return esc(raw || '').replace(/\[(Имя скрыто|Телефон скрыт|Email скрыт|Дата скрыта|Скрыто: [^\]]{1,32}|ФИО|ТЕЛЕФОН|ПОЧТА)\]/g, '<span class="pii-mark">[$1]</span>');
  }

  function go(view, opts) {
    hideFloat();
    if (view !== 'analytics') stopPlayback();
    if (view === 'detail' && STATE.view !== 'detail') STATE.prevView = STATE.view;
    STATE.view = view;
    if (opts) {
      if (opts.pairId) {
        STATE.pairId = opts.pairId;
        const p = pairById(opts.pairId);
        STATE.detailMonth = Math.max(0, (p && p.months ? p.months.length - 1 : 5));
        STATE.techOpen = false;
      }
      if (opts.month != null && !Number.isNaN(opts.month)) {
        const pp = pairById(STATE.pairId);
        const cap = pp && pp.months && pp.months.length ? pp.months.length - 1 : 5;
        const pos = pp && pp.months ? pp.months.findIndex(m => m && m.month_index === opts.month) : -1;
        STATE.detailMonth = Math.max(0, Math.min(cap, pos >= 0 ? pos : opts.month));
      }
      if (opts.status != null) STATE.pairsStatus = opts.status;
      if (opts.dept != null) STATE.pairsDept = opts.dept;
      if (opts.focus !== undefined) STATE.pairsFocus = opts.focus;
      if (opts.analyticsMonth != null) STATE.analyticsMonth = opts.analyticsMonth;
      if (opts.simPairId) STATE.simPairId = opts.simPairId;
    }
    if (view !== 'detail' && parseHashRoute()) {
      try { history.replaceState(null, '', window.location.pathname + window.location.search); } catch (_) {}
    }
    syncHeader();
    render();
    window.scrollTo({ top: 0, behavior: 'instant' });
  }

  // ---------- Общие блоки уровня программы: опросы, светофор, направления ----------
  const SURVEY_BADGES = {
    both:        { cls: 'sb-both',    txt: '✓ Оба',     tip: 'Сдали и стажёр, и наставник' },
    intern_only: { cls: 'sb-intern',  txt: 'Стажёр',    tip: 'Сдал только стажёр — наставник не сдал' },
    mentor_only: { cls: 'sb-mentor',  txt: 'Наставник', tip: 'Сдал только наставник — стажёр не сдал' },
    missing:     { cls: 'sb-missing', txt: 'Не сдал',   tip: 'Опрос не сдал никто из пары' }
  };
  const MATRIX_LIMIT = 8;

  function overviewCheckpoints(ov, pairs) {
    const survey = ov.survey_matrix || {};
    const labels = new Map((survey.periods || []).map(c => [c.month_index, c.month_label]));
    const surveyByPair = new Map((survey.pairs || []).map(r => [r.pair_id, r.periods]));
    const rows = pairs.map(pair => {
      const months = new Map((pair.months || []).map((m, i) => [m.month_index ?? i, m]));
      const lights = new Map(((pair.analysis || {}).monthly_traffic_light || []).map(t => [t.month_index, t]));
      const submissions = new Map((surveyByPair.get(pair.id) || []).map(c => [c.month_index, c.state]));
      months.forEach((m, index) => {
        if (!labels.has(index)) labels.set(index, m.month_label || 'Месяц ' + (index + 1));
      });
      return { pair, months, lights, submissions };
    });
    if (!labels.size) curMonths().forEach((label, index) => labels.set(index, label));

    const periods = [...labels].sort(([a], [b]) => a - b).map(([index, label]) => ({
      index, label, submitted: { intern: 0, mentor: 0 }, scores: { intern: 0, mentor: 0 },
      scored: { intern: 0, mentor: 0 }, lights: { green: 0, yellow: 0, red: 0, none: 0 }, attention: []
    }));
    rows.forEach(row => {
      row.cells = periods.map(period => {
        const m = row.months.get(period.index) || {};
        const t = row.lights.get(period.index) || {};
        const light = t.light in period.lights ? t.light : 'none';
        const state = row.submissions.get(period.index) ||
          (m.i && m.m ? 'both' : m.i ? 'intern_only' : m.m ? 'mentor_only' : 'missing');
        period.lights[light]++;
        if (light === 'red' || light === 'yellow') period.attention.push(row.pair.id);
        [['intern', m.i, t.score_intern], ['mentor', m.m, t.score_mentor]].forEach(([role, entry, lightScore]) => {
          if (state === 'both' || state === role + '_only') period.submitted[role]++;
          const score = entry?.s ?? lightScore;
          if (score != null && Number.isFinite(Number(score))) {
            period.scores[role] += Number(score);
            period.scored[role]++;
          }
        });
        return { light, state };
      });
      const current = row.cells[row.cells.length - 1];
      row.priority = !current ? 3 : current.light === 'red' ? 0 : current.light === 'yellow' ? 1 : current.state !== 'both' ? 2 : 3;
    });
    return { periods, rows };
  }

  function lightCountsHtml(counts) {
    return [
      ['green', 'зелёных'], ['yellow', 'внимание'], ['red', 'критично']
    ].map(([key, label]) =>
      '<span class="tl-leg-item"><span class="tl-dot tl-' + key + '" aria-hidden="true"></span><b>' + counts[key] + '</b> ' + label + '</span>'
    ).join('');
  }

  function episodeBadgesHtml(a, max) {
    const eps = (a && a.episodes) || [];
    if (!eps.length) return '';
    return eps.slice(-(max || 2)).map(e => {
      const per = shortPeriod(e.period);
      const tip = (e.title || '') + (e.cause ? ' — ' + e.cause : '');
      if (e.resolved) {
        return '<span class="ep-badge ep-ok" title="' + esc(tip) + '">Был эпизод в ' + esc(per) + ' → восстановился' + (e.resolved_in ? ' в ' + esc(shortMonth(e.resolved_in)) : '') + '</span>';
      }
      return '<span class="ep-badge ep-act ep-act-' + esc(e.severity || 'yellow') + '" title="' + esc(tip) + '">Активный эпизод · ' + esc(per) + '</span>';
    }).join('');
  }

  function buildOverviewMatrix(ov, { periods, rows }) {
    if (!periods.length) return '';
    const surveyMode = STATE.overviewMatrix === 'surveys';
    const legend = (ov.program_traffic_light || {}).legend || {};
    const total = rows.length;
    const shown = rows.slice().sort((a, b) => a.priority - b.priority).slice(0, MATRIX_LIMIT);
    const navAttrs = (id, index) => ' data-nav-pair="' + esc(id) + '" data-nav-month="' + index + '"';
    const head = periods.map(({ label }) => '<th scope="col">' + esc(label) + '</th>').join('');
    const body = shown.map(({ pair, cells }) => {
      const columns = cells.map(({ light, state }, i) => {
        const period = periods[i];
        const label = pair.id + ' · ' + period.label + ' — ';
        const nav = navAttrs(pair.id, period.index);
        if (surveyMode) {
          const badge = SURVEY_BADGES[state] || SURVEY_BADGES.missing;
          return '<td><button type="button" class="sbadge ' + badge.cls + '"' + nav + ' title="' + esc(label + badge.tip) + '">' + badge.txt + '</button></td>';
        }
        const tip = esc(label + lightLabel(light, legend));
        return '<td><button type="button" class="tl-cell"' + nav + ' title="' + tip + '" aria-label="' + tip + '"><span class="tl-dot tl-' + light + '"></span></button></td>';
      }).join('');
      return '<tr><th scope="row" class="mx-pair"><button type="button" class="mx-link" data-nav-pair="' + esc(pair.id) + '">' +
        '<b>' + esc(pair.id) + '</b><span class="mx-sub">' + esc(pair.dept || '') + '</span></button></th>' + columns + '</tr>';
    }).join('');

    const sumCells = periods.map(({ label, submitted, lights, attention }) => {
      if (surveyMode) {
        return '<td><div class="mx-survey-total"><span><b>' + submitted.intern + '/' + total + '</b> стажёров</span>' +
          '<span><b>' + submitted.mentor + '/' + total + '</b> наставников</span></div></td>';
      }
      const attrs = attention.length
        ? 'data-tl-focus="' + esc(label) + '" data-tl-ids="' + esc(attention.join(',')) + '"'
        : 'disabled';
      const tip = lights.green + ' зелёных, ' + lights.yellow + ' жёлтых, ' + lights.red + ' красных, ' + lights.none + ' без данных';
      return '<td><button type="button" class="tl-sum-cell" ' + attrs + ' title="' + esc(tip) + '" aria-label="' + esc(label + ' — ' + tip) + '">' +
        '<span class="tl-stack" aria-hidden="true">' +
          [['green', 'g'], ['yellow', 'y'], ['red', 'r'], ['none', 'n']].map(([key, cls]) =>
            lights[key] ? '<i class="tl-seg tl-' + cls + '" style="flex:' + lights[key] + '"></i>' : ''
          ).join('') +
        '</span><span class="tl-nums"><b class="tl-c-g">' + lights.green + '</b><b class="tl-c-y">' + lights.yellow + '</b><b class="tl-c-r">' + lights.red + '</b></span></button></td>';
    }).join('');
    const legendHtml = surveyMode
      ? Object.values(SURVEY_BADGES).map(b => '<span class="sbadge ' + b.cls + '" title="' + esc(b.tip) + '">' + b.txt + '</span>').join('')
      : ['green', 'yellow', 'red', 'none'].map(k => '<span class="tl-leg-item"><span class="tl-dot tl-' + k + '"></span>' + esc(lightLabel(k, legend)) + '</span>').join('');

    return '<section class="card card-pad" id="sec-overview-matrix">' +
      '<div class="card-head"><h2 class="card-title">Пары по контрольным точкам</h2>' +
        '<div class="seg" role="group" aria-label="Режим таблицы">' +
          [['lights', 'Светофор по точкам'], ['surveys', 'Кто сдал / не сдал']].map(([key, label]) => {
            const active = STATE.overviewMatrix === key;
            return '<button type="button" class="seg-btn' + (active ? ' is-active' : '') + '" data-omatrix="' + key + '" aria-pressed="' + active + '">' + label + '</button>';
          }).join('') +
        '</div></div>' +
      '<div class="mx-scroll"><table class="mx-table"><thead><tr><th scope="col" class="mx-pair">Пара</th>' + head +
      '</tr></thead><tbody>' + body + '</tbody><tfoot><tr class="tl-sum"><th scope="row" class="mx-pair"><span class="tl-sum-title">Программа</span><span class="mx-sub">' +
        (surveyMode ? 'Сдали опросы' : 'Пар по цветам светофора') + '</span></th>' + sumCells + '</tr></tfoot></table></div>' +
      '<div class="mx-foot"><div class="mx-legend">' + legendHtml + '</div>' +
        (total > MATRIX_LIMIT ? '<button type="button" class="btn btn-sm btn-soft" data-kpi="all">Открыть все ' + total + ' пар →</button>' : '') +
      '</div></section>';
  }

  function meanOf(vals) {
    const v = vals.filter(x => x != null && Number.isFinite(Number(x))).map(Number);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
  }

  function monthTitle(mIdx) {
    const m = curMonths()[mIdx];
    return FULL_MONTHS[m] || m || ('Месяц ' + (mIdx + 1));
  }

  // Заглушка соединения: показывается вместо экранов, пока нет данных с сервера
  function renderGate() {
    let inner;
    if (API.mode === 'checking') {
      inner =
        '<div class="gate-ico gate-spin" aria-hidden="true"></div>' +
        '<h2 class="gate-title">Подключаемся к серверу…</h2>' +
        '<p class="gate-text">Загружаем пары и аналитику.</p>';
    } else if (API.mode === 'live') {
      inner =
        '<div class="gate-ico" aria-hidden="true">∅</div>' +
        '<h2 class="gate-title">В системе пока нет пар</h2>' +
        '<p class="gate-text">Загрузите демонстрационный набор или выгрузку анкет из Excel.</p>' +
        '<div class="gate-actions">' +
          '<button type="button" class="btn btn-primary" data-scale-go="finale5">Загрузить 5 демо-пар</button>' +
          '<button type="button" class="btn" data-go-view="forms">Перейти к анкетам</button>' +
        '</div>';
    } else {
      inner =
        '<div class="gate-ico gate-err" aria-hidden="true">!</div>' +
        '<h2 class="gate-title">Нет связи с сервером</h2>' +
        '<p class="gate-text">Дашборд показывает только данные с сервера анализа и не подставляет устаревший снимок. Проверьте, что сервер запущен, и повторите попытку.</p>' +
        '<div class="gate-actions">' +
          '<button type="button" class="btn btn-primary" data-conn="retry">Повторить</button>' +
          '<button type="button" class="btn" data-conn="offline">Автономный демо-режим</button>' +
        '</div>';
    }
    appEl.innerHTML = '<div class="wrap view-enter"><section class="card card-pad gate-card">' + inner + '</section></div>';
  }

  function needsGate() {
    if (API.mode === 'checking') return true;
    if (curPairs().length) return false;
    if (API.mode === 'live' && (STATE.view === 'forms' || STATE.view === 'settings')) return false;
    return true;
  }

  // ---------- 1. ОБЗОР ----------
  function renderOverview() {
    const ov = curOverview();
    const pairs = curPairs();
    const months = curMonths();
    const checkpointData = overviewCheckpoints(ov, pairs);
    const current = checkpointData.periods[checkpointData.periods.length - 1];
    const submitted = current?.submitted || { intern: 0, mentor: 0 };
    const nonSubmitted = 2 * pairs.length - submitted.intern - submitted.mentor;
    const avg = role => fmtNum(current?.scored[role] ? current.scores[role] / current.scored[role] : null, 2);
    const blindIds = (ov.focus_groups || []).find(g => g.key === 'blind_spot')?.pair_ids || [];
    const attentionPairs = pairs.filter(p => ['risk', 'watch'].includes(p.analysis?.status));

    const spotlights = [
      { key: 'risk', tone: 'pill-risk', title: 'Требуют внимания HR', ids: attentionPairs.map(p => p.id) },
      { key: 'blind_spot', tone: 'pill-watch', title: 'Расхождение оценок', ids: blindIds },
      { key: 'growth', tone: 'pill-growth', title: 'Сильный результат', ids: pairs.filter(p => p.analysis?.status === 'growth').map(p => p.id) }
    ];
    const pairsById = new Map(pairs.map(p => [p.id, p]));
    const spotHtml = spotlights.map(s => {
      const sample = s.ids.slice(0, 5).map(id => pairsById.get(id)).filter(Boolean);
      const rest = Math.max(0, s.ids.length - sample.length);
      return (
        '<div class="spot-card">' +
          '<div class="spot-top">' +
            '<h3 class="spot-title">' + esc(s.title) + '</h3>' +
            '<span class="pill spot-count ' + s.tone + '">' + s.ids.length + '</span>' +
          '</div>' +
          '<div class="spot-bottom">' +
            '<div class="avatar-stack">' +
              sample.map(p =>
                '<button type="button" class="avatar-chip" data-open-pair="' + esc(p.id) + '" title="' + esc(p.id + ' · ' + p.dept) + '">' +
                  renderAvatar(p.intern, 30) +
                '</button>'
              ).join('') +
              (rest > 0 ? '<span class="avatar-more">+' + rest + '</span>' : '') +
            '</div>' +
            '<button type="button" class="spot-link" data-spot="' + s.key + '" aria-label="' + esc(s.title) + '"' + (s.ids.length ? '' : ' disabled') + '>Смотреть →</button>' +
          '</div>' +
        '</div>'
      );
    }).join('');

    appEl.innerHTML =
      '<div class="wrap view-enter">' +
        '<section class="hero">' +
          '<div class="hero-ribbon" aria-hidden="true"><img src="mgts_banner_ribbon.png" alt=""></div>' +
          '<div class="hero-content">' +
            '<div class="hero-meta"><span class="pulse-dot"></span><span>' + esc(monthsRangeText(months)) + ' · ' + pairs.length + ' ' + pluralPairs(pairs.length) + ' программы</span></div>' +
            '<h1 class="hero-title">Как проходит стажировка прямо сейчас</h1>' +
            '<div class="hero-kpis stagger">' +
              '<div class="hkpi">' +
                '<div class="hkpi-top">Сдача опросов <span>' + esc(current?.label || '') + '</span></div>' +
                '<div class="hkpi-metrics"><span><b>' + submitted.intern + '/' + pairs.length + '</b> стажёров</span><span><b>' + submitted.mentor + '/' + pairs.length + '</b> наставников</span></div>' +
                '<span class="pill ' + (nonSubmitted ? 'pill-watch' : 'pill-ok') + '">' + (nonSubmitted ? 'Не сдали: ' + nonSubmitted : 'Все сдали') + '</span>' +
              '</div>' +
              '<div class="hkpi">' +
                '<div class="hkpi-top">Светофор потока</div>' +
                '<div class="hkpi-lights">' + lightCountsHtml(current?.lights || { green: 0, yellow: 0, red: 0 }) + '</div>' +
              '</div>' +
              '<div class="hkpi">' +
                '<div class="hkpi-top">Средняя оценка</div>' +
                '<div class="hkpi-metrics"><span><b>' + avg('intern') + '</b> стажёр</span><span><b>' + avg('mentor') + '</b> наставник</span></div>' +
              '</div>' +
              '<button type="button" class="hkpi" data-kpi="blind_spot"' + (blindIds.length ? '' : ' disabled') + '>' +
                '<div class="hkpi-top">Расхождение оценок</div>' +
                '<div class="hkpi-val">' + blindIds.length + '</div>' +
              '</button>' +
            '</div>' +
          '</div>' +
        '</section>' +

        '<section class="spot-grid stagger" aria-label="Фокус HR">' + spotHtml + '</section>' +

        '<section class="card card-pad">' +
          '<div class="card-head">' +
            '<div>' +
              '<h2 class="card-title">Динамика программы по контрольным точкам</h2>' +
              '<p class="card-sub">Наведите на любой месяц для деталей или нажмите, чтобы открыть срез в Аналитике</p>' +
            '</div>' +
            '<div class="seg" role="group" aria-label="Показатель графика">' +
              '<button type="button" class="seg-btn ' + (STATE.overviewChart === 'health' ? 'is-active' : '') + '" data-ochart="health">Здоровье потока</button>' +
              '<button type="button" class="seg-btn ' + (STATE.overviewChart === 'scores' ? 'is-active' : '') + '" data-ochart="scores">Оценки пары</button>' +
              '<button type="button" class="seg-btn ' + (STATE.overviewChart === 'signals' ? 'is-active' : '') + '" data-ochart="signals">Сигналы в анкетах</button>' +
            '</div>' +
          '</div>' +
          '<div class="chart-stage" id="overview-chart-stage">' + buildOverviewChartSvg() + '</div>' +
          buildOverviewChartNote() +
        '</section>' +

        buildOverviewMatrix(ov, checkpointData) +
      '</div>';

    animateNumbers(appEl);
    bindOverviewEvents(spotlights);
  }

  function getOverviewChartModel() {
    const ov = curOverview();
    const pairs = curPairs();
    const months = curMonths();
    const mode = STATE.overviewChart;

    if (mode === 'health') {
      const kH = (ov.kpis || []).find(k => k.key === 'health');
      const kR = (ov.kpis || []).find(k => k.key === 'risk');
      const hArr = (kH && kH.spark) || months.map(() => 50);
      const rArr = (kR && kR.spark) || months.map(() => 10);
      return {
        yMin: 0, yMax: 100, ySuffix: '%', ticks: [0, 25, 50, 75, 100],
        series: [
          { name: 'В стабильной зоне', color: '#008AE0', fill: true, values: hArr, unit: '%' },
          { name: 'Пары с риском', color: '#C2362B', dashed: true, values: rArr.map(v => pairs.length ? Math.round((v / pairs.length) * 100) : 0), raw: rArr, unit: '%' }
        ]
      };
    }

    if (mode === 'scores') {
      const iVals = months.map((_, idx) => Number((scoreSeries(pairs, idx).intern || 4.2).toFixed(2)));
      const mVals = months.map((_, idx) => Number((scoreSeries(pairs, idx).mentor || 4.3).toFixed(2)));
      return {
        yMin: 3.4, yMax: 5.0, ySuffix: '', ticks: [3.5, 4.0, 4.5, 5.0],
        series: [
          { name: 'Стажёры', color: '#008AE0', fill: true, values: iVals, unit: '' },
          { name: 'Наставники', color: '#147A50', dashed: true, values: mVals, unit: '' }
        ]
      };
    }

    const ms = ov.monthly_signals || [];
    const maxS = Math.max(10, ...ms.map(m => Math.max(m.p4_p5 || 0, m.p6 || 0, m.p3 || 0)));
    const topY = Math.ceil(maxS / 10) * 10;
    return {
      yMin: 0, yMax: topY, ySuffix: '', ticks: [0, Math.round(topY / 2), topY],
      series: [
        { name: 'Сжатие текста и речи', color: '#008AE0', fill: true, values: ms.map(m => m.p4_p5 || 0), unit: ' пар' },
        { name: 'Сдвиг сроков сдачи', color: '#B4690E', dashed: true, values: ms.map(m => m.p6 || 0), unit: ' пар' }
      ]
    };
  }

  function buildOverviewChartSvg() {
    const months = curMonths();
    const model = getOverviewChartModel();
    const W = 1120, H = 224;
    const padL = 46, padR = 26, padT = 18, padB = 32;
    const innerW = W - padL - padR;
    const innerH = H - padT - padB;
    const xAt = i => padL + (i / Math.max(1, months.length - 1)) * innerW;
    const yAt = v => padT + innerH - ((v - model.yMin) / Math.max(0.01, model.yMax - model.yMin)) * innerH;

    const grid = model.ticks.map(t => {
      const y = yAt(t);
      return (
        '<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + y.toFixed(1) + '" stroke="rgba(18,24,38,0.07)"/>' +
        '<text x="' + (padL - 10) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="end" fill="#7A8396" font-size="11.5">' +
          (STATE.overviewChart === 'scores' ? fmtNum(t, 1) : t + model.ySuffix) +
        '</text>'
      );
    }).join('');

    const paths = model.series.map((s, sIdx) => {
      const pts = s.values.map((v, i) => [xAt(i), yAt(v)]);
      const d = smoothPath(pts);
      const area = s.fill && pts.length > 1
        ? '<path d="' + d + ' L' + pts[pts.length - 1][0].toFixed(1) + ',' + (padT + innerH) + ' L' + pts[0][0].toFixed(1) + ',' + (padT + innerH) + ' Z" fill="url(#ov-grad-' + sIdx + ')"/>'
        : '';
      const dots = pts.map((pt, i) =>
        '<circle class="ov-pt" data-m="' + i + '" cx="' + pt[0].toFixed(1) + '" cy="' + pt[1].toFixed(1) + '" r="4.5" fill="#FFFFFF" stroke="' + s.color + '" stroke-width="2.2"/>'
      ).join('');
      return (
        area +
        '<path class="anim-line" d="' + d + '" fill="none" stroke="' + s.color + '" stroke-width="' + (s.dashed ? '2' : '2.8') + '"' +
          (s.dashed ? ' stroke-dasharray="6 5"' : '') + ' stroke-linecap="round"/>' +
        dots
      );
    }).join('');

    const xLabels = months.map((m, i) =>
      '<text x="' + xAt(i).toFixed(1) + '" y="' + (H - 10) + '" text-anchor="middle" fill="#4A5262" font-size="12.5" font-weight="500">' + esc(FULL_MONTHS[m] || m) + '</text>'
    ).join('');

    const legend = model.series.map(s =>
      '<span style="display:inline-flex;align-items:center;gap:7px;font-size:12.5px;color:var(--ink-2)">' +
        '<span style="width:14px;height:2.5px;border-radius:2px;background:' + s.color + ';' + (s.dashed ? 'opacity:.75' : '') + '"></span>' +
        esc(s.name) +
      '</span>'
    ).join('');

    return (
      '<div style="display:flex;align-items:center;gap:18px;margin-bottom:6px;flex-wrap:wrap">' + legend + '</div>' +
      '<svg id="ov-svg" viewBox="0 0 ' + W + ' ' + H + '" style="width:100%;height:auto;display:block;cursor:pointer" role="img" aria-label="Динамика программы по месяцам">' +
        '<defs>' +
          '<linearGradient id="ov-grad-0" x1="0" y1="0" x2="0" y2="1">' +
            '<stop offset="0%" stop-color="#008AE0" stop-opacity="0.16"/>' +
            '<stop offset="100%" stop-color="#008AE0" stop-opacity="0.0"/>' +
          '</linearGradient>' +
        '</defs>' +
        grid +
        '<line id="ov-cursor" x1="0" y1="' + padT + '" x2="0" y2="' + (padT + innerH) + '" stroke="rgba(0,138,224,0.35)" stroke-width="1.5" stroke-dasharray="3 3" opacity="0"/>' +
        paths +
        xLabels +
      '</svg>'
    );
  }

  function buildOverviewChartNote() {
    const waves = curOverview().waves || [];
    if (STATE.overviewChart === 'signals' && waves.length) {
      const w = waves[0];
      return (
        '<div class="chart-note">' +
          (FULL_MONTHS[w.month_label]
            ? '<span>В ' + esc(MONTHS_IN[w.month_label] || w.month_label) + ' всплеск сдвига сроков (' + w.count + ' из ' + w.total + ' пар) связан с началом сбора и сессией — массовых действий HR не требует.</span>'
            : '<span>В точке «' + esc(w.month_label) + '» всплеск сдвига сроков (' + w.count + ' из ' + w.total + ' пар) — разовая волна, массовых действий HR не требует.</span>') +
          '<button type="button" class="btn btn-sm btn-soft" data-jump-month="' + w.month_index + '">Посмотреть этот месяц →</button>' +
        '</div>'
      );
    }
    return '';
  }

  function bindOverviewEvents(spotlights) {
    appEl.querySelectorAll('[data-kpi]').forEach(btn => {
      btn.addEventListener('click', () => {
        const k = btn.dataset.kpi;
        STATE.pairsSearch = '';
        const g = (curOverview().focus_groups || []).find(x => x.key === k);
        go('pairs', { status: 'all', dept: 'ALL', focus: g ? { title: g.title, pairIds: g.pair_ids } : null });
      });
    });

    appEl.querySelectorAll('[data-omatrix]').forEach(btn => {
      btn.addEventListener('click', () => {
        const mode = btn.dataset.omatrix;
        if (STATE.overviewMatrix === mode) return;
        STATE.overviewMatrix = mode;
        rerenderKeepScroll(renderOverview);
        appEl.querySelector('[data-omatrix="' + mode + '"]').focus({ preventScroll: true });
      });
    });

    appEl.querySelectorAll('[data-ochart]').forEach(btn => {
      btn.addEventListener('click', () => {
        STATE.overviewChart = btn.dataset.ochart;
        renderOverview();
      });
    });

    appEl.querySelectorAll('[data-jump-month]').forEach(btn => {
      btn.addEventListener('click', () => go('analytics', { analyticsMonth: parseInt(btn.dataset.jumpMonth, 10) || 0 }));
    });

    appEl.querySelectorAll('[data-open-pair]').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        go('detail', { pairId: btn.dataset.openPair });
      });
    });

    appEl.querySelectorAll('[data-spot]').forEach(card => {
      card.addEventListener('click', () => {
        const key = card.dataset.spot;
        const sp = spotlights.find(s => s.key === key);
        if (!sp) return;
        STATE.pairsSearch = '';
        go('pairs', { status: 'all', dept: 'ALL', focus: { title: sp.title, pairIds: sp.ids } });
      });
    });

    const svg = document.getElementById('ov-svg');
    if (svg) {
      const months = curMonths();
      const model = getOverviewChartModel();
      const cursor = document.getElementById('ov-cursor');
      const padL = 46, padR = 26, W = 1120;
      const innerW = W - padL - padR;
      let activeIdx = months.length - 1;

      function idxFromEvent(e) {
        const rect = svg.getBoundingClientRect();
        const svgX = ((e.clientX - rect.left) / rect.width) * W;
        const frac = Math.max(0, Math.min(1, (svgX - padL) / innerW));
        return Math.round(frac * (months.length - 1));
      }

      svg.addEventListener('mousemove', e => {
        activeIdx = idxFromEvent(e);
        const x = padL + (activeIdx / Math.max(1, months.length - 1)) * innerW;
        if (cursor) {
          cursor.setAttribute('x1', x.toFixed(1));
          cursor.setAttribute('x2', x.toFixed(1));
          cursor.setAttribute('opacity', '1');
        }
        const mLabel = FULL_MONTHS[months[activeIdx]] || months[activeIdx];
        const rows = model.series.map(s => {
          const val = s.values[activeIdx];
          const txt = STATE.overviewChart === 'scores'
            ? fmtNum(val, 2)
            : (s.raw ? s.raw[activeIdx] + ' пар (' + val + '%)' : val + s.unit);
          return '<div style="display:flex;justify-content:space-between;gap:12px;margin-top:4px">' +
            '<span style="color:var(--ink-2)">' + esc(s.name) + '</span>' +
            '<strong style="color:' + s.color + '">' + esc(txt) + '</strong>' +
          '</div>';
        }).join('');
        showFloat(
          '<div style="font-weight:650;margin-bottom:4px">' + esc(monthWithYear(months[activeIdx])) + '</div>' +
          rows +
          '<div style="margin-top:8px;font-size:11.5px;color:var(--blue)">Нажмите, чтобы открыть разбор месяца →</div>',
          e.clientX, e.clientY
        );
      });

      svg.addEventListener('mouseleave', () => {
        if (cursor) cursor.setAttribute('opacity', '0');
        hideFloat();
      });

      svg.addEventListener('click', () => {
        hideFloat();
        go('analytics', { analyticsMonth: activeIdx });
      });
    }
  }

  // ---------- 2. АНАЛИТИКА (2D-КАРТА ВСЕХ ПАР + ЧИСТЫЙ ВЕКТОР 6 МЕСЯЦЕВ) ----------
  function validateAnalyticsDept(pairs) {
    if (STATE.analyticsDept !== null && !pairs.some(p => p.dept === STATE.analyticsDept)) {
      STATE.analyticsDept = null;
      STATE.analyticsSelectedPair = null;
    }
  }

  function analyticsPairs(pairs) {
    return STATE.analyticsDept === null ? pairs : pairs.filter(p => p.dept === STATE.analyticsDept);
  }

  function visibleMapPairs(pairs) {
    if (STATE.analyticsDept !== null || pairs.length <= 12 || STATE.analyticsFilter === 'all') return pairs;
    if (STATE.analyticsFilter === 'quiet') return pairs.filter(isQuiet);
    if (STATE.analyticsFilter === 'growth') return pairs.filter(p => p.analysis && p.analysis.status === 'growth').slice(0, 10);
    // По умолчанию ('top10'): 10 показательных пар из разных сценариев (слепая зона, открытый спад, тихий уход, строгий наставник, рост)
    const pick = [];
    const take = (fn, n) => {
      for (const p of pairs) {
        if (pick.length >= 10) break;
        if (!pick.includes(p) && fn(p)) { pick.push(p); if (--n <= 0) break; }
      }
    };
    take(p => p.id === 'ST-02' || p.id === 'ST-04' || p.id === 'ST-06', 3);
    take(p => (p.analysis.last_intern_score || 5) < 3.5 && (p.analysis.last_mentor_score || 5) < 3.6, 2);
    take(p => isQuiet(p), 2);
    take(p => (p.analysis.last_intern_score || 0) >= 4.4 && (p.analysis.last_mentor_score || 5) < 3.8, 2);
    take(p => p.analysis.status === 'growth', 1);
    take(() => true, 10);
    return pick;
  }

  function scatterCoords(p, monthIdx) {
    const W = 790, H = 392;
    const padL = 52, padR = 32, padT = 38, padB = 50;
    const m = (p.months && p.months[monthIdx]) || {};
    const row = lightRowFor(p, monthIdx);
    const iScore = Number(m.i?.s ?? row?.score_intern ?? 4);
    const mScore = Number(m.m?.s ?? row?.score_mentor ?? 4);
    const minS = 2.6, maxS = 5.2;
    const jx = hashOffset(p.id, 17) * 0.08;
    const jy = hashOffset(p.id, 91) * 0.08;
    const clampedI = Math.max(minS + 0.1, Math.min(5.06, iScore + jx));
    const clampedM = Math.max(minS + 0.1, Math.min(5.06, mScore + jy));
    const x = padL + ((clampedI - minS) / (maxS - minS)) * (W - padL - padR);
    const y = padT + (H - padT - padB) - ((clampedM - minS) / (maxS - minS)) * (H - padT - padB);
    return { x, y, iScore, mScore };
  }

  function layoutPinCoords(shown, mIdx) {
    const map = {};
    const items = shown.map(p => ({ id: p.id, ...scatterCoords(p, mIdx) }));
    if (items.length <= 16) {
      // Расталкивание меток строго внутри сетки (не касаясь верхнего и нижнего поля подписей зон!)
      for (let iter = 0; iter < 18; iter++) {
        for (let i = 0; i < items.length; i++) {
          for (let j = i + 1; j < items.length; j++) {
            const dx = items[j].x - items[i].x;
            const dy = items[j].y - items[i].y;
            const ox = 54 - Math.abs(dx);
            const oy = 22 - Math.abs(dy);
            if (ox > 0 && oy > 0) {
              if (oy <= ox) {
                const s = (dy === 0 ? (i % 2 ? 1 : -1) : Math.sign(dy)) * (oy / 2 + 0.6);
                items[i].y -= s;
                items[j].y += s;
              } else {
                const s = (dx === 0 ? (i % 2 ? 1 : -1) : Math.sign(dx)) * (ox / 2 + 0.6);
                items[i].x -= s;
                items[j].x += s;
              }
            }
          }
        }
        for (const it of items) {
          it.x = Math.max(76, Math.min(726, it.x));
          it.y = Math.max(54, Math.min(324, it.y));
        }
      }
    }
    for (const it of items) map[it.id] = it;
    return map;
  }

  function renderAnalytics() {
    const allPairs = curPairs();
    validateAnalyticsDept(allPairs);
    const pairs = analyticsPairs(allPairs);
    if (!pairs.some(p => p.id === STATE.analyticsSelectedPair)) STATE.analyticsSelectedPair = null;
    const months = curMonths();
    const mIdx = Math.max(0, Math.min(STATE.analyticsMonth, months.length - 1));
    const shown = visibleMapPairs(pairs);
    const quietCount = pairs.filter(isQuiet).length;
    const filterBtns = STATE.analyticsDept !== null || pairs.length <= 12 ? [] : [
      { key: 'top10', label: 'Топ-10 риска' },
      ...(quietCount ? [{ key: 'quiet', label: 'Тихий уход (' + quietCount + ')' }] : []),
      { key: 'growth', label: 'Сильный рост' },
      { key: 'all', label: 'Все (' + pairs.length + ')' }
    ];
    const departments = [...new Set(allPairs.map(p => p.dept))].sort((a, b) => a.localeCompare(b, 'ru'));

    appEl.innerHTML =
      '<div class="wrap view-enter">' +
        '<div class="timebar" id="an-timebar">' +
          '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
            '<button type="button" class="btn btn-sm ' + (STATE.analyticsPlaying ? 'btn-soft' : 'btn-primary') + '" id="btn-play">' +
              (STATE.analyticsPlaying ? '⏸ Пауза' : '▶ Автообзор') +
            '</button>' +
            '<button type="button" class="btn btn-sm" id="btn-step-prev"' + (mIdx === 0 ? ' disabled' : '') + ' title="Предыдущий месяц">‹</button>' +
            '<div class="month-pills" id="month-pills">' +
              months.map((m, idx) =>
                '<button type="button" class="month-pill ' + (idx === mIdx ? 'is-active' : '') + '" data-m-idx="' + idx + '">' + esc(FULL_MONTHS[m] || m) + '</button>'
              ).join('') +
            '</div>' +
            '<button type="button" class="btn btn-sm" id="btn-step-next"' + (mIdx === months.length - 1 ? ' disabled' : '') + ' title="Следующий месяц">›</button>' +
          '</div>' +
          '<div id="timebar-stat" style="font-size:13px;color:var(--ink-2)">' +
            buildAnalyticsMonthStat(pairs, mIdx) +
          '</div>' +
          (STATE.analyticsDept === null ? '' :
            '<div class="analytics-dept-filter">' +
              '<strong>Отдел: ' + esc(STATE.analyticsDept) + ' (' + pairs.length + ' ' + pluralPairs(pairs.length) + ')</strong>' +
              '<button type="button" class="fpill" id="analytics-clear-dept">Показать все отделы <span aria-hidden="true">✕</span></button>' +
            '</div>') +
          (STATE.analyticsPlaying ? '<div class="timebar-prog" id="timebar-prog"></div>' : '') +
        '</div>' +

        '<section class="card card-pad">' +
          '<div class="card-head" style="margin-bottom:10px">' +
            '<div>' +
              '<h1 class="card-title" style="font-size:17px">Карта движения пар по месяцам</h1>' +
              '<p class="card-sub">Нажмите на любую пару — сразу покажем, куда она движется за все ' + months.length + ' контрольных точек (' + esc(months[0]) + ' → ' + esc(months[months.length - 1]) + '), вне зависимости от выбранного месяца</p>' +
            '</div>' +
          '</div>' +
          (allPairs.length > 12 ? '<div class="analytics-map-filters">' +
            '<div class="filter-pills">' + filterBtns.map(f =>
              '<button type="button" class="fpill ' + (STATE.analyticsFilter === f.key ? 'is-active' : '') + '" data-af="' + f.key + '">' + esc(f.label) + '</button>'
            ).join('') + '</div>' +
            '<select class="select" id="map-dept-sel" aria-label="Отдел в аналитике">' +
              '<option value="">Все отделы</option>' +
              departments.map(dept =>
                '<option value="' + esc(dept) + '"' + (STATE.analyticsDept === dept ? ' selected' : '') + '>' + esc(dept) + '</option>'
              ).join('') +
            '</select>' +
          '</div>' : '') +

          '<div class="map-layout">' +
            '<div class="map-canvas">' +
              buildScatterSvg(pairs, shown, mIdx, months) +
            '</div>' +
            '<aside class="map-guide" id="map-guide">' +
              buildMapGuideHtml(shown, mIdx, months) +
            '</aside>' +
          '</div>' +
        '</section>' +

        '<div class="grid-2" id="an-bottom">' +
          buildAnalyticsBottom(allPairs, pairs, mIdx) +
        '</div>' +
      '</div>';

    bindAnalyticsEvents(months);
  }

  function buildAnalyticsMonthStat(pairs, mIdx) {
    const avg = analyticsMonthScores(pairs, mIdx);
    return '<strong>' + esc(monthTitle(mIdx)) + '</strong> · стажёры <strong>' + fmtNum(avg.intern, 2) +
      '</strong> · наставники <strong>' + fmtNum(avg.mentor, 2) + '</strong>';
  }

  function buildMonthReason(curM, row, light) {
    const scores = fmtNum(curM?.i?.s ?? row?.score_intern) + ' / ' + fmtNum(curM?.m?.s ?? row?.score_mentor);
    const flagged = light === 'red' || light === 'yellow';
    const label = row?.label || curM?.month_label || '';
    const status = ANALYTICS_LIGHTS[light];
    const shortTag = row?.key_items?.[0]?.item || status.label;
    let why = row?.reason || (light === 'none'
      ? 'За этот месяц нет оценок.'
      : 'Оценки за месяц: ' + scores + '.');
    if (why.length > 190) {
      const cut = why.lastIndexOf('. ', 190);
      why = cut > 60 ? why.slice(0, cut + 1) : why.slice(0, 187) + '…';
    }
    const quote = row?.quotes?.[0]?.text || curM?.i?.t_scrubbed || curM?.m?.t_scrubbed || '';
    return {
      title: (label ? label + ' · ' : '') + status.label + (light === 'none' ? '' : ' (' + scores + ')'),
      shortTag, why, quote, step: '',
      status: flagged ? (light === 'red' ? 'risk' : 'watch') : 'ok'
    };
  }

  function buildPairReason(p, curM, mIdx) {
    if (mIdx != null) {
      const row = lightRowFor(p, mIdx);
      const light = analyticsMonthLight(p, mIdx);
      if (row || light === 'none' || mIdx < (p.months || []).length - 1) {
        return buildMonthReason(curM, row, light);
      }
    }
    const a = p.analysis || {};
    const status = a.status || 'ok';
    const quiet = isQuiet(p);
    const iScore = curM && curM.i && curM.i.s != null ? Number(curM.i.s) : Number(a.last_intern_score || 0);
    const mScore = curM && curM.m && curM.m.s != null ? Number(curM.m.s) : Number(a.last_mentor_score || 0);
    const align = a.pair_alignment || 'aligned';
    const psig = a.primary_signal || {};
    const pkey = psig.key || '';

    let title = '';
    let why = '';
    let shortTag = '';

    if (a.cause === 'overload_burnout') {
      title = quiet ? 'Тихий уход: перегрузка' : 'Перегрузка и усталость';
      shortTag = quiet ? 'Тихий уход · перегрузка' : (align === 'blind_spot' ? 'Перегрузка · слепая зона' : 'Перегрузка и спад');
      if (quiet) {
        why = 'Оценки ещё высокие (' + fmtNum(iScore) + ' / ' + fmtNum(mScore) + '), но в текстах уже накопилась усталость и перегруз — риск скрытого выгорания.';
      } else if (align === 'blind_spot' && mScore - iScore >= 0.4) {
        why = 'Стажёр устаёт от объёма задач (' + fmtNum(iScore) + '), а наставник ставит ' + fmtNum(mScore) + ' и не замечает перегруз.';
      } else {
        why = 'Обе стороны фиксируют спад (' + fmtNum(iScore) + ' / ' + fmtNum(mScore) + ') из-за накопленной усталости и плотного потока задач.';
      }
    } else if (a.cause === 'no_feedback') {
      title = quiet ? 'Тихий уход: мало обратной связи' : 'Недостаток обратной связи';
      shortTag = quiet ? 'Тихий уход · мало ОС' : (align === 'blind_spot' ? 'Мало ОС · слепая зона' : 'Нехватка обратной связи');
      if (quiet) {
        why = 'Оценки держатся ровно (' + fmtNum(iScore) + ' / ' + fmtNum(mScore) + '), но в ответах стажёр просит больше контекста и разбора задач.';
      } else if (align === 'blind_spot' && mScore - iScore >= 0.4) {
        why = 'Стажёр остаётся без регулярных сверок (' + fmtNum(iScore) + '), а наставник оценивает прогресс высоко (' + fmtNum(mScore) + ').';
      } else {
        why = 'Паре не хватает регулярных разборов и ясности по ожиданиям — стоит выстроить короткие еженедельные сверки.';
      }
    } else if (a.cause === 'skill_gap') {
      title = align === 'direct_conflict' ? 'Разрыв по качеству задач' : 'Пробел в навыках и инструментах';
      shortTag = align === 'direct_conflict' ? 'Наставник строже · навыки' : 'Пробел по задачам';
      if (align === 'direct_conflict' || iScore - mScore >= 0.5) {
        why = 'Стажёр оценивает себя высоко (' + fmtNum(iScore) + '), но наставник снизил балл до ' + fmtNum(mScore) + ' из-за ошибок и доработок.';
      } else {
        why = 'В рабочих задачах накопились пробелы по инструментам — нужен точечный разбор сложного шага с наставником.';
      }
    } else if (quiet) {
      title = 'Тихий уход при высоких оценках';
      shortTag = 'Тихий уход';
      why = 'Формально оценки ещё высокие (' + fmtNum(iScore) + ' / ' + fmtNum(mScore) + '), но тон и глубина ответов просели — важно поговорить до спада.';
    } else if (status === 'risk' || status === 'watch') {
      if (pkey === 'L1' || (psig.label && psig.label.indexOf('усыхан') >= 0)) {
        title = 'Ответы стали заметно короче';
        shortTag = 'Короткие ответы';
        why = 'При ровных баллах (' + fmtNum(iScore) + ' / ' + fmtNum(mScore) + ') комментарии резко сжались — стажёр теряет вовлечённость и пишет формально.';
      } else if (pkey === 'L3' || (psig.label && psig.label.indexOf('Копипаст') >= 0)) {
        title = 'Формальные отписки в анкетах';
        shortTag = 'Отписки в анкетах';
        why = 'Тексты повторяются из месяца в месяц («всё ок / без изменений») — за вежливостью может скрываться потеря интереса.';
      } else if (align === 'blind_spot' || mScore - iScore >= 0.6) {
        title = 'Слепая зона наставника';
        shortTag = 'Слепая зона';
        why = 'Оценка стажёра (' + fmtNum(iScore) + ') заметно ниже оценки наставника (' + fmtNum(mScore) + ') — наставник не видит трудность.';
      } else if (align === 'direct_conflict' || iScore - mScore >= 0.6) {
        title = 'Наставник оценивает строже';
        shortTag = 'Строгая оценка наставника';
        why = 'Стажёр ставит ' + fmtNum(iScore) + ', а наставник — ' + fmtNum(mScore) + ': нужно сверить критерии и ожидания.';
      } else {
        title = (psig.short && psig.short !== 'Сигналы') ? psig.short : 'Снижение динамики';
        shortTag = title;
        why = 'В анкетах зафиксировано проседание тона или оценок (' + fmtNum(iScore) + ' / ' + fmtNum(mScore) + ') — полезно провести профилактическую сверку.';
      }
    } else if (status === 'growth') {
      title = 'Уверенный рост';
      shortTag = 'Сильный рост';
      why = 'Обе стороны ставят высокие баллы (' + fmtNum(iScore) + ' / ' + fmtNum(mScore) + '), стажёр берёт сложные задачи самостоятельно.';
    } else {
      title = 'Стабильная динамика';
      shortTag = 'Стабильно';
      why = 'Оценки ровные и согласованные (' + fmtNum(iScore) + ' / ' + fmtNum(mScore) + '), тревожных сигналов в анкетах нет.';
    }

    // Берём наиболее доказательную цитату: для риска/наблюдения приоритет у цитаты-триггера из анализа
    const aQuote = a.quotes && a.quotes[0] && a.quotes[0].text;
    const mQuote = curM && curM.i && (curM.i.t_scrubbed || curM.i.t);
    let quote = '';
    if ((status === 'risk' || status === 'watch') && aQuote && aQuote.length > 15) {
      quote = aQuote;
    } else if (mQuote && mQuote.length > 22) {
      quote = mQuote;
    } else {
      quote = bestQuoteForPair(p);
    }

    let step = '';
    if (status === 'risk' || status === 'watch') {
      step = a.hr_action || 'Провести короткую сверку 1-на-1 со стажёром и наставником.';
    } else if (status === 'growth') {
      step = 'Обсудить с руководителем дальнейший трек и расширение зоны ответственности.';
    }

    return { title, shortTag, why, quote, step, status };
  }

  function buildInspectorMiniChart(p, activeIdx) {
    const ms = p.months || [];
    const W = 290, H = 82, padL = 24, padR = 18, padT = 8, padB = 19;
    const xAt = i => padL + (i / Math.max(1, ms.length - 1)) * (W - padL - padR);
    const yAt = s => padT + (H - padT - padB) - ((Math.max(2.5, Math.min(5.0, s)) - 2.5) / 2.5) * (H - padT - padB);
    const iPts = [], mPts = [];
    ms.forEach((m, i) => {
      if (m.i && m.i.s != null) iPts.push({ i, x: xAt(i), y: yAt(m.i.s), s: m.i.s });
      if (m.m && m.m.s != null) mPts.push({ i, x: xAt(i), y: yAt(m.m.s), s: m.m.s });
    });
    const grid = [3, 4, 5].map(v => {
      const y = yAt(v);
      return '<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + y.toFixed(1) + '" stroke="rgba(18,24,38,0.08)"/>' +
        '<text x="' + (padL - 5) + '" y="' + (y + 3.2).toFixed(1) + '" text-anchor="end" fill="#738399" font-size="9">' + v + '</text>';
    }).join('');
    const ax = xAt(Math.min(activeIdx, ms.length - 1));
    return (
      '<svg viewBox="0 0 ' + W + ' ' + H + '" style="width:100%;height:auto;display:block;background:#FFFFFF;border:1px solid var(--line);border-radius:8px;padding:3px 0">' +
        grid +
        '<line x1="' + ax.toFixed(1) + '" y1="' + padT + '" x2="' + ax.toFixed(1) + '" y2="' + (H - padB) + '" stroke="rgba(0,138,224,0.28)" stroke-width="1.5"/>' +
        (mPts.length > 1 ? '<path d="' + smoothPath(mPts.map(x => [x.x, x.y])) + '" fill="none" stroke="#8592A6" stroke-width="1.5"/>' : '') +
        (iPts.length > 1 ? '<path d="' + smoothPath(iPts.map(x => [x.x, x.y])) + '" fill="none" stroke="#008AE0" stroke-width="2.1"/>' : '') +
        mPts.map(x => '<circle cx="' + x.x.toFixed(1) + '" cy="' + x.y.toFixed(1) + '" r="' + (x.i === activeIdx ? '3.5' : '2') + '" fill="#FFFFFF" stroke="#8592A6" stroke-width="1.4"/>').join('') +
        iPts.map(x => '<circle cx="' + x.x.toFixed(1) + '" cy="' + x.y.toFixed(1) + '" r="' + (x.i === activeIdx ? '4' : '2.3') + '" fill="' + (x.i === activeIdx ? '#008AE0' : '#FFFFFF') + '" stroke="#008AE0" stroke-width="1.7"/>').join('') +
        ms.map((m, i) => '<text x="' + xAt(i).toFixed(1) + '" y="' + (H - 5) + '" text-anchor="middle" fill="' + (i === activeIdx ? '#008AE0' : '#738399') + '" font-size="9" font-weight="' + (i === activeIdx ? '700' : '500') + '">' + esc(m.month_label) + '</text>').join('') +
      '</svg>'
    );
  }

  function buildMapGuideHtml(shown, mIdx, months) {
    const mShort = months[mIdx];
    const mFull = FULL_MONTHS[mShort] || mShort;
    const sel = STATE.analyticsSelectedPair ? pairById(STATE.analyticsSelectedPair) : null;

    if (sel) {
      const ms = sel.months || [];
      const curM = ms[mIdx] || {};
      const st = analyticsMonthStatus(sel, mIdx);
      const reason = buildPairReason(sel, curM, mIdx);
      const qShort = reason.quote.length > 105 ? reason.quote.slice(0, 103) + '…' : reason.quote;
      return (
        '<div style="display:flex;flex-direction:column;gap:9px">' +
          '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px">' +
            '<span class="pill ' + st.pill + '">' + esc(st.label) + '</span>' +
            '<button type="button" class="fpill" style="height:24px;font-size:11.5px" id="btn-clear-sel">← Все пары</button>' +
          '</div>' +
          '<div style="display:flex;align-items:center;gap:10px">' +
            '<span class="pair-avatars">' + renderAvatar(sel.intern, 32) + renderAvatar(sel.mentor, 32) + '</span>' +
            '<div style="min-width:0">' +
              '<div style="font-size:15px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">' + esc(sel.id) + ' <span style="font-weight:400;font-size:12px;color:var(--ink-3)">· ' + esc(sel.dept) + '</span></div>' +
              '<div style="font-size:12px;color:var(--ink-2)">Стажёр <strong>' + fmtNum(curM.i && curM.i.s) + '</strong> · Наставник <strong>' + fmtNum(curM.m && curM.m.s) + '</strong></div>' +
            '</div>' +
          '</div>' +
          '<div class="reason-box is-' + esc(reason.status) + '">' +
            '<div class="reason-kicker">Почему так происходит</div>' +
            '<div class="reason-title">' + esc(reason.title) + '</div>' +
            '<p class="reason-why">' + esc(reason.why) + '</p>' +
            (qShort ? '<p class="reason-quote">«' + esc(qShort) + '»</p>' : '') +
            (reason.step ? '<div class="reason-step"><strong>Шаг HR:</strong> ' + esc(reason.step) + '</div>' : '') +
          '</div>' +
          '<div>' +
            buildInspectorMiniChart(sel, mIdx) +
            '<div style="margin-top:4px;font-size:11px;color:var(--ink-3);display:flex;justify-content:space-between">' +
              '<span>Синяя — стажёр · Серая — наставник</span>' +
              '<span>' + esc(months[0]) + '–' + esc(months[months.length - 1]) + '</span>' +
            '</div>' +
          '</div>' +
        '</div>' +
        '<button type="button" class="btn btn-primary btn-sm" id="btn-open-sel" style="width:100%;justify-content:center">Открыть полное досье ' + esc(sel.id) + ' →</button>'
      );
    }

    const listRows = STATE.analyticsDept === null ? shown.slice(0, 7) : shown;
    return (
      '<div>' +
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px">' +
          '<strong style="font-size:15px">Выбранные на карте · ' + esc(mFull) + '</strong>' +
          '<span style="font-size:12px;color:var(--ink-3)">' + shown.length + ' ' + pluralPairs(shown.length) + '</span>' +
        '</div>' +
        '<div class="guide-hint" style="margin-bottom:10px">' +
          '<strong>Нажмите на любую пару</strong> на карте или в списке — сразу покажем <strong>причину</strong>, цитату из анкеты и путь по всем ' + months.length + ' контрольным точкам.' +
        '</div>' +
        '<div class="story-pairs analytics-map-list">' +
          listRows.map(p => {
            const m = (p.months && p.months[mIdx]) || {};
            const st = analyticsMonthStatus(p, mIdx);
            const r = buildPairReason(p, m, mIdx);
            return (
              '<button type="button" class="story-pair-btn" data-guide-pair="' + esc(p.id) + '">' +
                '<div style="display:flex;align-items:center;gap:8px;min-width:0">' +
                  '<span class="dot-s" style="background:' + st.color + ';flex-shrink:0"></span>' +
                  '<div style="min-width:0">' +
                    '<div style="font-weight:650;font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">' + esc(p.id) + ' <span style="font-weight:400;color:var(--ink-3)">· ' + esc(p.dept) + '</span></div>' +
                    '<div class="story-pair-sub">' + esc(r.shortTag) + '</div>' +
                  '</div>' +
                '</div>' +
                '<span style="display:flex;flex-direction:column;align-items:flex-end;gap:1px;white-space:nowrap">' +
                  '<span style="font-size:11.5px;font-weight:700;color:' + st.color + '">' + esc(st.label) + '</span>' +
                  '<span style="font-size:12px;font-weight:650;color:var(--ink-2)">' + fmtNum(m.i && m.i.s) + ' / ' + fmtNum(m.m && m.m.s) + '</span>' +
                '</span>' +
              '</button>'
            );
          }).join('') +
        '</div>' +
      '</div>' +
      '<div style="font-size:11.5px;color:var(--ink-3)">Правее — выше оценка стажёра · Выше — наставника</div>'
    );
  }

  function buildSingleRouteSvg(p, months, activeIdx) {
    if (!p) return '';
    const lastIdx = Math.max(0, (p.months || months).length - 1);
    const pts = months.map((m, i) => ({ i, m, ...scatterCoords(p, i) }));
    const start = pts[0];
    const finish = pts[lastIdx] || pts[pts.length - 1];
    const cur = pts[activeIdx] || finish;
    const col = analyticsMonthStatus(p, activeIdx).color;
    const totalDist = Math.hypot(finish.x - start.x, finish.y - start.y);

    if (totalDist < 28) {
      // Итоговая точка рядом со стартом (либо оценки не менялись, либо пара просела и восстановилась к финалу)
      const scores = (p.months || []).map(m => m.i && m.i.s).filter(x => x != null);
      const dipped = scores.length >= 3 && (Math.max(...scores) - Math.min(...scores)) >= 0.45;
      const note = dipped
        ? 'Восстановилась после спада (' + months[0] + '–' + months[lastIdx] + ')'
        : 'Оценки на месте (' + months[0] + '–' + months[lastIdx] + ')';
      return (
        '<g id="single-route">' +
          '<circle cx="' + cur.x.toFixed(1) + '" cy="' + cur.y.toFixed(1) + '" r="17" fill="' + col + '" fill-opacity="0.11" stroke="' + col + '" stroke-width="1.6"/>' +
          '<circle cx="' + cur.x.toFixed(1) + '" cy="' + cur.y.toFixed(1) + '" r="26" fill="none" stroke="' + col + '" stroke-opacity="0.26" stroke-width="1.2"/>' +
          '<text x="' + cur.x.toFixed(1) + '" y="' + (cur.y + 39).toFixed(1) + '" text-anchor="middle" fill="#58667A" stroke="#FFFFFF" stroke-width="3.5" paint-order="stroke" font-size="10.5" font-weight="600">' + esc(note) + '</text>' +
        '</g>'
      );
    }

    // Одна чистая плавная дуга от первой контрольной точки к последней — без стрелок, без петель на 360° и без ломаных ступенек!
    const mx = (start.x + finish.x) / 2;
    const my = (start.y + finish.y) / 2 - Math.min(26, totalDist * 0.14);
    const d = 'M' + start.x.toFixed(1) + ',' + start.y.toFixed(1) + ' Q' + mx.toFixed(1) + ',' + my.toFixed(1) + ' ' + finish.x.toFixed(1) + ',' + finish.y.toFixed(1);

    return (
      '<g id="single-route">' +
        '<path class="anim-line" d="' + d + '" fill="none" stroke="' + col + '" stroke-width="2.4" stroke-linecap="round"/>' +
        (activeIdx !== 0 ? '<circle cx="' + start.x.toFixed(1) + '" cy="' + start.y.toFixed(1) + '" r="4.2" fill="#FFFFFF" stroke="' + col + '" stroke-width="2"/>' : '') +
        (activeIdx !== lastIdx ? '<circle cx="' + finish.x.toFixed(1) + '" cy="' + finish.y.toFixed(1) + '" r="5.5" fill="' + col + '" stroke="#FFFFFF" stroke-width="1.8"/>' : '') +
        (activeIdx !== 0 ? '<text x="' + start.x.toFixed(1) + '" y="' + (start.y - 10).toFixed(1) + '" text-anchor="middle" fill="#465468" stroke="#FFFFFF" stroke-width="3.5" paint-order="stroke" font-size="10.5" font-weight="650">' + esc(months[0]) + '</text>' : '') +
        (activeIdx !== lastIdx ? '<text x="' + finish.x.toFixed(1) + '" y="' + (finish.y + 18).toFixed(1) + '" text-anchor="middle" fill="' + col + '" stroke="#FFFFFF" stroke-width="3.5" paint-order="stroke" font-size="11" font-weight="750">' + esc(months[lastIdx]) + '</text>' : '') +
      '</g>'
    );
  }

  function buildScatterSvg(pairs, shown, mIdx, months) {
    const W = 790, H = 392;
    const padL = 52, padR = 32, padT = 38, padB = 50;
    const minS = 2.6, maxS = 5.2;
    const xOf = s => padL + ((s - minS) / (maxS - minS)) * (W - padL - padR);
    const yOf = s => padT + (H - padT - padB) - ((s - minS) / (maxS - minS)) * (H - padT - padB);
    const x4 = xOf(4.0), y4 = yOf(4.0);

    const gridTicks = [3.0, 3.5, 4.0, 4.5, 5.0];
    const gridLines = gridTicks.map(v => {
      const gx = xOf(v), gy = yOf(v);
      const isAxis = v === 4.0;
      const lbl = fmtNum(v, 1);
      return (
        '<line x1="' + gx.toFixed(1) + '" y1="' + padT + '" x2="' + gx.toFixed(1) + '" y2="' + (H - padB) + '" stroke="' + (isAxis ? 'rgba(18,24,38,0.22)' : 'rgba(18,24,38,0.06)') + '" stroke-width="' + (isAxis ? '1.2' : '1') + '"/>' +
        '<line x1="' + padL + '" y1="' + gy.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + gy.toFixed(1) + '" stroke="' + (isAxis ? 'rgba(18,24,38,0.22)' : 'rgba(18,24,38,0.06)') + '" stroke-width="' + (isAxis ? '1.2' : '1') + '"/>' +
        '<text x="' + gx.toFixed(1) + '" y="' + (H - padB + 17) + '" text-anchor="middle" fill="' + (isAxis ? '#121A26' : '#738399') + '" font-size="11.5" font-weight="' + (isAxis ? '650' : '400') + '">' + lbl + '</text>' +
        '<text x="' + (padL - 9) + '" y="' + (gy + 4).toFixed(1) + '" text-anchor="end" fill="' + (isAxis ? '#121A26' : '#738399') + '" font-size="11.5" font-weight="' + (isAxis ? '650' : '400') + '">' + lbl + '</text>'
      );
    }).join('');

    const shownSet = new Set(shown.map(p => p.id));
    const labeledMode = shown.length <= 16;
    const coordsMap = layoutPinCoords(shown, mIdx);
    const selPair = STATE.analyticsSelectedPair ? pairById(STATE.analyticsSelectedPair) : null;
    const selCoord = selPair ? (coordsMap[selPair.id] || scatterCoords(selPair, mIdx)) : null;

    // Вся когорта (100 пар) всегда мягко присутствует фоном — виден весь поток сразу, но внимание держат только ключевые подписанные точки!
    const bgDots = pairs.filter(p => !shownSet.has(p.id)).map(p => {
      const c = scatterCoords(p, mIdx);
      const isSel = STATE.analyticsSelectedPair === p.id;
      const col = isSel ? analyticsMonthStatus(p, mIdx).color : '#94A3B8';
      return (
        '<g class="scatter-bg-dot" data-dot-id="' + esc(p.id) + '" style="transform:translate(' + c.x.toFixed(1) + 'px,' + c.y.toFixed(1) + 'px);opacity:' + (isSel ? '1' : '0.28') + '">' +
          '<circle r="' + (isSel ? '7.5' : '3.8') + '" fill="' + col + '" stroke="#FFFFFF" stroke-width="1"/>' +
        '</g>'
      );
    }).join('');

    // Чистые редакционные маркеры (аккуратная цветная точка + лаконичная подпись с белой обводкой, БЕЗ тяжёлых овальных наклеек!)
    const fgNodes = shown.map(p => {
      const isSel = STATE.analyticsSelectedPair === p.id;
      const c = isSel ? scatterCoords(p, mIdx) : (coordsMap[p.id] || scatterCoords(p, mIdx));
      const col = analyticsMonthStatus(p, mIdx).color;
      const isDim = STATE.analyticsSelectedPair && !isSel;

      if (labeledMode) {
        return (
          '<g class="scatter-pin' + (isSel ? ' is-selected' : '') + (isDim ? ' is-dim' : '') + '" data-dot-id="' + esc(p.id) + '" style="transform:translate(' + c.x.toFixed(1) + 'px,' + c.y.toFixed(1) + 'px)">' +
            '<circle class="pin-dot" r="' + (isSel ? '8' : '6.2') + '" fill="' + col + '" stroke="#FFFFFF" stroke-width="2"/>' +
            '<text x="10" y="4" fill="#121A26" stroke="#FFFFFF" stroke-width="3.5" paint-order="stroke" font-size="11.5" font-weight="700">' + esc(p.id) + '</text>' +
          '</g>'
        );
      }

      return (
        '<g class="scatter-pin' + (isSel ? ' is-selected' : '') + (isDim ? ' is-dim' : '') + '" data-dot-id="' + esc(p.id) + '" style="transform:translate(' + c.x.toFixed(1) + 'px,' + c.y.toFixed(1) + 'px)">' +
          '<circle class="pin-dot" r="' + (isSel ? '8' : '5.2') + '" fill="' + col + '" fill-opacity="0.86" stroke="#FFFFFF" stroke-width="1.4"/>' +
        '</g>'
      );
    }).join('');

    return (
      '<svg id="scatter-svg" viewBox="0 0 ' + W + ' ' + H + '" style="width:100%;height:auto;display:block;background:#FFFFFF;border:1px solid var(--line);border-radius:12px" role="img" aria-label="Карта движения пар">' +
        // Деликатная рамка и чистые подписи 4 зон в выделенных полях (НИ ОДНА точка никогда на них не наползёт!)
        '<rect x="' + padL + '" y="' + padT + '" width="' + (W - padL - padR) + '" height="' + (H - padT - padB) + '" fill="#FAFBFD" rx="4"/>' +
        '<rect x="' + padL + '" y="' + padT + '" width="' + (x4 - padL).toFixed(1) + '" height="' + (y4 - padT).toFixed(1) + '" fill="rgba(180, 105, 14, 0.045)"/>' +
        '<rect x="' + padL + '" y="' + y4.toFixed(1) + '" width="' + (x4 - padL).toFixed(1) + '" height="' + (H - padB - y4).toFixed(1) + '" fill="rgba(194, 54, 43, 0.045)"/>' +
        '<rect x="' + x4.toFixed(1) + '" y="' + padT + '" width="' + (W - padR - x4).toFixed(1) + '" height="' + (y4 - padT).toFixed(1) + '" fill="rgba(20, 122, 80, 0.04)"/>' +
        '<rect x="' + x4.toFixed(1) + '" y="' + y4.toFixed(1) + '" width="' + (W - padR - x4).toFixed(1) + '" height="' + (H - padB - y4).toFixed(1) + '" fill="rgba(0, 138, 224, 0.04)"/>' +
        gridLines +
        '<line x1="' + xOf(2.65).toFixed(1) + '" y1="' + yOf(2.65).toFixed(1) + '" x2="' + xOf(5.12).toFixed(1) + '" y2="' + yOf(5.12).toFixed(1) + '" stroke="rgba(18,24,38,0.12)" stroke-width="1"/>' +
        // Подписи 4 зон вынесены СТРОГО в верхний и нижний край (вне зоны точек!)
        '<text x="' + padL + '" y="24" fill="#8A520B" font-size="11.5" font-weight="650">↖ Слепая зона (наставник не видит спад)</text>' +
        '<text x="' + (W - padR) + '" y="24" text-anchor="end" fill="#147A50" font-size="11.5" font-weight="650">↗ Зона стабильности (≥ 4,0)</text>' +
        '<text x="' + padL + '" y="' + (H - 8) + '" fill="#B02F25" font-size="11.5" font-weight="650">↙ Открытый спад</text>' +
        '<text x="' + (W - padR) + '" y="' + (H - 8) + '" text-anchor="end" fill="#006BB3" font-size="11.5" font-weight="650">↘ Наставник оценивает строже</text>' +
        '<text x="' + ((padL + W - padR) / 2).toFixed(1) + '" y="' + (H - 8) + '" text-anchor="middle" fill="#465468" font-size="11.5" font-weight="550">Оценка стажёра →</text>' +
        '<text x="15" y="' + ((padT + H - padB) / 2).toFixed(1) + '" text-anchor="middle" fill="#465468" font-size="11.5" font-weight="550" transform="rotate(-90 15 ' + ((padT + H - padB) / 2).toFixed(1) + ')">Оценка наставника →</text>' +
        bgDots +
        '<g id="route-layer">' + (selPair ? buildSingleRouteSvg(selPair, months, mIdx, selCoord) : '') + '</g>' +
        fgNodes +
      '</svg>'
    );
  }

  function updateScatterPositions() {
    const allPairs = curPairs();
    const pairs = analyticsPairs(allPairs);
    const shown = visibleMapPairs(pairs);
    const months = curMonths();
    const mIdx = Math.max(0, Math.min(STATE.analyticsMonth, months.length - 1));

    document.querySelectorAll('#month-pills .month-pill').forEach(btn => {
      btn.classList.toggle('is-active', parseInt(btn.dataset.mIdx, 10) === mIdx);
    });
    const prevBtn = document.getElementById('btn-step-prev');
    const nextBtn = document.getElementById('btn-step-next');
    if (prevBtn) prevBtn.disabled = mIdx === 0;
    if (nextBtn) nextBtn.disabled = mIdx === months.length - 1;

    const statEl = document.getElementById('timebar-stat');
    if (statEl) {
      statEl.innerHTML = buildAnalyticsMonthStat(pairs, mIdx);
    }
    const playBtn = document.getElementById('btn-play');
    if (playBtn) {
      playBtn.textContent = STATE.analyticsPlaying ? '⏸ Пауза' : '▶ Автообзор';
      playBtn.className = 'btn btn-sm ' + (STATE.analyticsPlaying ? 'btn-soft' : 'btn-primary');
    }
    const tb = document.getElementById('an-timebar');
    if (tb) {
      const oldP = document.getElementById('timebar-prog');
      if (oldP) oldP.remove();
      if (STATE.analyticsPlaying) {
        const bar = document.createElement('div');
        bar.className = 'timebar-prog';
        bar.id = 'timebar-prog';
        tb.appendChild(bar);
      }
    }

    const coordsMap = layoutPinCoords(shown, mIdx);
    const shownSet = new Set(shown.map(p => p.id));

    pairs.forEach(p => {
      const g = document.querySelector('[data-dot-id="' + p.id + '"]');
      if (!g) return;
      const isSel = STATE.analyticsSelectedPair === p.id;
      const c = (isSel || !shownSet.has(p.id)) ? scatterCoords(p, mIdx) : (coordsMap[p.id] || scatterCoords(p, mIdx));
      const isDim = STATE.analyticsSelectedPair && !isSel;
      g.style.transform = 'translate(' + c.x.toFixed(1) + 'px,' + c.y.toFixed(1) + 'px)';
      const dotEl = g.querySelector('circle');
      if (dotEl) dotEl.setAttribute('fill', (shownSet.has(p.id) || isSel) ? analyticsMonthStatus(p, mIdx).color : '#94A3B8');
      if (shownSet.has(p.id)) {
        g.classList.toggle('is-selected', isSel);
        g.classList.toggle('is-dim', !!isDim);
      } else {
        g.style.opacity = isSel ? '1' : '0.28';
      }
    });

    const selPair = STATE.analyticsSelectedPair ? pairById(STATE.analyticsSelectedPair) : null;
    const routeLayer = document.getElementById('route-layer');
    if (routeLayer) {
      routeLayer.innerHTML = selPair ? buildSingleRouteSvg(selPair, months, mIdx) : '';
    }

    const guide = document.getElementById('map-guide');
    if (guide) {
      guide.innerHTML = buildMapGuideHtml(shown, mIdx, months);
      bindMapGuideEvents();
    }

    const bottom = document.getElementById('an-bottom');
    if (bottom) {
      const focusedDept = document.activeElement && document.activeElement.dataset.analyticsDept;
      bottom.innerHTML = buildAnalyticsBottom(allPairs, pairs, mIdx);
      bindAnalyticsBottomEvents();
      if (focusedDept != null) focusAnalyticsDept(focusedDept);
    }
  }

  // ---------- Прозрачные индексы успешности стажёров и качества наставников ----------
  function computeInternRankings(pairs) {
    return pairs.map(p => {
      const a = p.analysis || {};
      const ms = p.months || [];
      const firstI = (ms[0] && ms[0].i && ms[0].i.s != null) ? Number(ms[0].i.s) : (a.avg_intern || 4.0);
      const lastI = a.last_intern_score != null ? Number(a.last_intern_score) : firstI;
      const avgI = a.avg_intern != null ? Number(a.avg_intern) : lastI;
      const delta = lastI - firstI;
      const riskPen = (a.risk_score || 0) * 0.45;
      const growthBonus = a.status === 'growth' ? 5 : (a.status === 'ok' ? 2 : 0);
      const deltaTerm = Math.max(-12, Math.min(9, delta * 7));
      const raw = Math.round(Math.max(12, Math.min(99, (avgI / 5) * 56 + (lastI / 5) * 28 + deltaTerm + growthBonus - riskPen)));

      // Единый статус пары — тот же, что в «Пары», «Досье» и «Аналитика»
      const stInfo = pairStatusInfo(p);
      const badge = stInfo.label;
      const pill = stInfo.pill;
      return {
        pairId: p.id,
        dept: p.dept,
        person: p.intern,
        score: raw,
        lastI,
        delta,
        badge,
        pill,
        detail: 'Оценка ' + fmtNum(lastI) + ' (' + (delta >= 0 ? '+' : '') + fmtNum(delta) + ' за период)'
      };
    });
  }

  function computeMentorRankings(pairs) {
    // Группируем по mentorId: если завтра в Excel у одного наставника 2–3 стажёра, анкеты объединятся автоматически!
    const byMentor = new Map();
    for (const p of pairs) {
      const mid = p.mentorId || ('MN-' + p.id.replace(/\D+/g, ''));
      if (!byMentor.has(mid)) byMentor.set(mid, []);
      byMentor.get(mid).push(p);
    }

    const rows = [];
    for (const [mentorId, list] of byMentor.entries()) {
      let fbSum = 0, fbN = 0, minFb = 5, gapSum = 0, riskCnt = 0, noFbCnt = 0, blindCnt = 0;
      for (const p of list) {
        const a = p.analysis || {};
        if (a.status === 'risk') riskCnt++;
        if (a.cause === 'no_feedback') noFbCnt++;
        const gap = Math.abs(Number(a.gap || 0));
        gapSum += gap;
        if ((Number(a.last_mentor_score || 0) - Number(a.last_intern_score || 0)) >= 0.6) blindCnt++;
        for (const m of (p.months || [])) {
          const fb = m.i && m.i.subscores && m.i.subscores.feedback;
          if (fb != null) {
            const v = Number(fb);
            fbSum += v; fbN++;
            if (v < minFb) minFb = v;
          }
        }
      }
      const avgFb = fbN ? (fbSum / fbN) : (list[0].analysis.avg_intern || 4.2);
      const avgGap = gapSum / list.length;
      const riskRate = riskCnt / list.length;
      const noFbPen = (noFbCnt / list.length) * 26;
      const blindPen = (blindCnt / list.length) * 14;
      const raw = Math.round(Math.max(15, Math.min(99,
        (avgFb / 5) * 64 + Math.max(0, 1 - avgGap / 1.5) * 24 + (1 - riskRate) * 14 - noFbPen - blindPen
      )));

      let rec = 'Стабильное сопровождение';
      let pill = 'pill-blue';
      if (noFbCnt > 0 || minFb <= 2.4 || (list.length >= 2 && riskRate >= 0.5)) {
        rec = 'Рассмотреть смену / разгрузку';
        pill = 'pill-risk';
      } else if (blindCnt > 0 || avgFb < 3.7) {
        rec = 'Нужна сверка ожиданий с HR';
        pill = 'pill-watch';
      } else if (raw >= 85) {
        rec = 'Сильный наставник · эталон';
        pill = 'pill-growth';
      }

      const first = list[0];
      rows.push({
        mentorId,
        pairId: first.id,
        pairIds: list.map(x => x.id),
        load: list.length,
        dept: first.dept,
        person: first.mentor,
        score: raw,
        avgFb,
        minFb: fbN ? minFb : avgFb,
        avgGap,
        rec,
        pill,
        detail: 'ОС от стажёра ' + fmtNum(avgFb, 2) + ' (мин. ' + fmtNum(fbN ? minFb : avgFb, 1) + ') · разрыв ' + fmtNum(avgGap, 1)
      });
    }
    return rows;
  }

  function renderRating() {
    const pairs = curPairs();
    const isMentors = STATE.rankEntity === 'mentors';
    const rawItems = isMentors ? computeMentorRankings(pairs) : computeInternRankings(pairs);
    const maxLoad = isMentors ? Math.max(1, ...rawItems.map(x => x.load)) : 1;
    const depts = Array.from(new Set(pairs.map(p => p.dept))).sort();

    // Базовая сортировка от #1 к последнему для вычисления честного места в программе
    const globalBest = rawItems.slice().sort((a, b) => b.score - a.score);
    const posMap = new Map();
    globalBest.forEach((it, idx) => posMap.set(isMentors ? it.mentorId : it.pairId, idx + 1));

    let list = rawItems.slice();
    if (STATE.rankDept !== 'ALL') list = list.filter(x => x.dept === STATE.rankDept);
    if (STATE.rankSearch.trim()) {
      const q = STATE.rankSearch.trim().toLowerCase();
      list = list.filter(x =>
        (x.pairId || '').toLowerCase().includes(q) ||
        (x.mentorId || '').toLowerCase().includes(q) ||
        (x.dept || '').toLowerCase().includes(q) ||
        (x.rec || x.badge || '').toLowerCase().includes(q)
      );
    }
    list.sort((a, b) => STATE.rankDir === 'desc' ? b.score - a.score : a.score - b.score);

    const podiumItems = list.slice(0, 3);
    const shown = list.slice(0, STATE.rankLimit);
    const remaining = Math.max(0, list.length - shown.length);
    const isRiskMode = STATE.rankDir === 'asc';

    const podiumHtml = podiumItems.length
      ? '<div class="podium-grid stagger">' +
          podiumItems.map((it, idx) => {
            const place = posMap.get(isMentors ? it.mentorId : it.pairId) || (idx + 1);
            const col = it.score >= 80 ? '#147A50' : (it.score >= 60 ? '#008AE0' : (it.score >= 45 ? '#B4690E' : '#C2362B'));
            const title = isMentors ? it.mentorId : it.pairId;
            const sub = isMentors ? (it.pairIds.join(', ') + ' · ' + it.dept) : it.dept;
            const tag = isMentors ? it.rec : it.badge;
            const placeText = isRiskMode ? ('Приоритет #' + (idx + 1)) : ('#' + place + ' в рейтинге');
            return (
              '<button type="button" class="podium-card ' + (idx === 0 && !isRiskMode ? 'is-first' : '') + '" data-rank-open="' + esc(it.pairId) + '">' +
                '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px">' +
                  '<span class="podium-place">' + esc(placeText) + '</span>' +
                  '<span class="pill ' + it.pill + '">' + esc(tag) + '</span>' +
                '</div>' +
                '<div style="display:flex;align-items:center;justify-content:space-between;gap:12px">' +
                  '<div style="display:flex;align-items:center;gap:11px;min-width:0">' +
                    renderAvatar(it.person, 44) +
                    '<div style="min-width:0">' +
                      '<div style="font-size:16px;font-weight:700">' + esc(title) + '</div>' +
                      '<div style="font-size:12.5px;color:var(--ink-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">' + esc(sub) + '</div>' +
                    '</div>' +
                  '</div>' +
                  '<div style="text-align:right">' +
                    '<div class="podium-score" style="color:' + col + '">' + it.score + '</div>' +
                    '<div style="font-size:11px;color:var(--ink-3)">из 100</div>' +
                  '</div>' +
                '</div>' +
                '<div class="rank-bar-track"><div class="rank-bar-fill" style="width:' + it.score + '%;background:' + col + '"></div></div>' +
                '<div style="font-size:12px;color:var(--ink-2)">' + esc(it.detail) + '</div>' +
              '</button>'
            );
          }).join('') +
        '</div>'
      : '';

    const tableHead = isMentors
      ? '<tr><th style="width:68px">Место</th><th>Наставник и стажёр</th><th>Отдел</th><th>Индекс наставника</th><th>Обратная связь</th><th>Разрыв пары</th><th>Рекомендация HR</th></tr>'
      : '<tr><th style="width:68px">Место</th><th>Стажёр</th><th>Отдел</th><th>Индекс успешности</th><th>Оценка и тренд</th><th>Динамика</th><th>Статус</th></tr>';

    const tableRows = shown.map(it => {
      const place = posMap.get(isMentors ? it.mentorId : it.pairId) || 1;
      const col = it.score >= 80 ? '#147A50' : (it.score >= 60 ? '#008AE0' : (it.score >= 45 ? '#B4690E' : '#C2362B'));
      const posCls = place <= 5 ? 'is-top' : (place > rawItems.length - 10 ? 'is-low' : '');
      const pObj = pairById(it.pairId);
      if (isMentors) {
        return (
          '<tr data-rank-open="' + esc(it.pairId) + '">' +
            '<td><span class="rank-badge-pos ' + posCls + '">#' + place + '</span></td>' +
            '<td><div style="display:flex;align-items:center;gap:10px">' + renderAvatar(it.person, 30) + '<div><strong>' + esc(it.mentorId) + '</strong><div style="font-size:11.5px;color:var(--ink-3)">Стажёр: ' + esc(it.pairIds.join(', ')) + '</div></div></div></td>' +
            '<td>' + esc(it.dept) + '</td>' +
            '<td><div class="rank-bar-cell"><strong style="width:26px;color:' + col + '">' + it.score + '</strong><div class="rank-bar-track"><div class="rank-bar-fill" style="width:' + it.score + '%;background:' + col + '"></div></div></div></td>' +
            '<td><strong>' + fmtNum(it.avgFb, 2) + '</strong> <span style="font-size:11.5px;color:var(--ink-3)">(мин. ' + fmtNum(it.minFb, 1) + ')</span></td>' +
            '<td>' + fmtNum(it.avgGap, 1) + '</td>' +
            '<td><span class="pill ' + it.pill + '">' + esc(it.rec) + '</span></td>' +
          '</tr>'
        );
      }
      const deltaStr = (it.delta >= 0 ? '+' : '') + fmtNum(it.delta, 1);
      return (
        '<tr data-rank-open="' + esc(it.pairId) + '">' +
          '<td><span class="rank-badge-pos ' + posCls + '">#' + place + '</span></td>' +
          '<td><div style="display:flex;align-items:center;gap:10px">' + renderAvatar(it.person, 30) + '<strong>' + esc(it.pairId) + '</strong></div></td>' +
          '<td>' + esc(it.dept) + '</td>' +
          '<td><div class="rank-bar-cell"><strong style="width:26px;color:' + col + '">' + it.score + '</strong><div class="rank-bar-track"><div class="rank-bar-fill" style="width:' + it.score + '%;background:' + col + '"></div></div></div></td>' +
          '<td><strong>' + fmtNum(it.lastI, 1) + '</strong> <span style="font-size:12px;color:' + (it.delta < 0 ? 'var(--coral)' : 'var(--sage)') + '">(' + deltaStr + ')</span></td>' +
          '<td>' + (pObj ? miniSparkSvg(pObj) : '') + '</td>' +
          '<td><span class="pill ' + it.pill + '">' + esc(it.badge) + '</span></td>' +
        '</tr>'
      );
    }).join('');

    appEl.innerHTML =
      '<div class="wrap view-enter">' +
        '<div style="display:flex;align-items:flex-end;justify-content:space-between;gap:14px;flex-wrap:wrap;margin-bottom:16px">' +
          '<div>' +
            '<h1 style="margin:0 0 4px;font-size:23px;font-weight:700;letter-spacing:-0.02em">Рейтинг ' + (isMentors ? 'наставников' : 'стажёров') + '</h1>' +
            '<p style="margin:0;font-size:13.5px;color:var(--ink-2)">' +
              (isMentors
                ? 'От сильных наставников к тем, где стоит проверить нагрузку или рассмотреть замену — отделяем фактор наставника от стажёра'
                : 'От лидеров программы к стажёрам, которым сейчас нужна поддержка HR') +
            '</p>' +
          '</div>' +
          '<div class="seg" role="group" aria-label="Рейтинг">' +
            '<button type="button" class="seg-btn ' + (!isMentors ? 'is-active' : '') + '" data-rent="interns">Стажёры (' + pairs.length + ')</button>' +
            '<button type="button" class="seg-btn ' + (isMentors ? 'is-active' : '') + '" data-rent="mentors">Наставники (' + computeMentorRankings(pairs).length + ')</button>' +
          '</div>' +
        '</div>' +

        '<div class="toolbar">' +
          '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">' +
            '<div class="search-box">' +
              '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>' +
              '<input type="search" class="input" id="rank-search" placeholder="Поиск по номеру или отделу…" value="' + esc(STATE.rankSearch) + '">' +
            '</div>' +
            '<div class="seg">' +
              '<button type="button" class="seg-btn ' + (STATE.rankDir === 'desc' ? 'is-active' : '') + '" data-rdir="desc">От лучших к худшим</button>' +
              '<button type="button" class="seg-btn ' + (STATE.rankDir === 'asc' ? 'is-active' : '') + '" data-rdir="asc">Сначала зона риска</button>' +
            '</div>' +
          '</div>' +
          '<select class="select" id="rank-dept" aria-label="Отдел">' +
            '<option value="ALL">Все отделы</option>' +
            depts.map(d => '<option value="' + esc(d) + '"' + (STATE.rankDept === d ? ' selected' : '') + '>' + esc(d) + '</option>').join('') +
          '</select>' +
        '</div>' +

        podiumHtml +

        '<section class="card" style="overflow-x:auto">' +
          '<table class="rank-tbl"><thead>' + tableHead + '</thead><tbody>' +
            (tableRows || '<tr><td colspan="7" style="text-align:center;color:var(--ink-3);padding:24px">По этим условиям записей не найдено.</td></tr>') +
          '</tbody></table>' +
        '</section>' +

        (remaining > 0
          ? '<div style="text-align:center;margin-top:14px"><button type="button" class="btn" id="btn-rank-more">Показать ещё (осталось ' + remaining + ')</button></div>'
          : '') +

        (isMentors
          ? '<div class="card card-pad" style="margin-top:14px;font-size:12.5px;color:var(--ink-2)">' +
              (maxLoad >= 2
                ? '<strong>Групповой фактор наставника активен:</strong> анкеты нескольких стажёров одного наставника объединены автоматически — видно, где проблема системно на стороне наставника.'
                : '<strong>Как работает фактор наставника:</strong> сейчас в срезе 1 наставник = 1 стажёр, поэтому индекс считается по оценке обратной связи от стажёра и слепым зонам. При загрузке ≥2 стажёров на одного наставника анкеты объединяются автоматически, а решение о смене всегда принимает HR после 1-на-1.') +
            '</div>'
          : '') +
      '</div>';

    appEl.querySelectorAll('[data-rent]').forEach(btn => {
      btn.addEventListener('click', () => { STATE.rankEntity = btn.dataset.rent; STATE.rankLimit = 25; renderRating(); });
    });
    appEl.querySelectorAll('[data-rdir]').forEach(btn => {
      btn.addEventListener('click', () => { STATE.rankDir = btn.dataset.rdir; renderRating(); });
    });
    const dSel = document.getElementById('rank-dept');
    if (dSel) dSel.addEventListener('change', () => { STATE.rankDept = dSel.value; renderRating(); });
    const sIn = document.getElementById('rank-search');
    if (sIn) {
      sIn.addEventListener('input', () => {
        STATE.rankSearch = sIn.value;
        const pos = sIn.selectionStart;
        renderRating();
        const next = document.getElementById('rank-search');
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });
    }
    const more = document.getElementById('btn-rank-more');
    if (more) more.addEventListener('click', () => { STATE.rankLimit += 40; renderRating(); });
    appEl.querySelectorAll('[data-rank-open]').forEach(el => {
      el.addEventListener('click', () => go('detail', { pairId: el.dataset.rankOpen }));
    });
  }

  const ANALYTICS_LIGHTS = {
    green: GREEN_MONTH_META,
    yellow: STATUS_META.watch,
    red: STATUS_META.risk,
    none: { label: 'Нет данных', pill: 'pill-neutral', color: '#64748B' }
  };

  function analyticsMonthLight(pair, mIdx) {
    const row = lightRowFor(pair, mIdx);
    if (row && Object.hasOwn(ANALYTICS_LIGHTS, row.light)) return row.light;

    // Старый автономный снимок содержит оценки, но не помесячный светофор.
    const months = pair.months || [];
    const m = months[mIdx] || {};
    const intern = m.i && m.i.s;
    const mentor = m.m && m.m.s;
    const rating = intern ?? mentor;
    if (rating == null) return 'none';
    if (mIdx === months.length - 1 && pair.analysis?.status) {
      if (pair.analysis.status === 'risk') return 'red';
      if (pair.analysis.status === 'watch') return 'yellow';
      return 'green';
    }
    const gapRisk = API.settings?.thresholds?.gap_risk ?? 1.2;
    if (rating <= 2.5) return 'red';
    if (rating <= STATE.thrScore || (intern != null && mentor != null && Math.abs(intern - mentor) >= gapRisk)) return 'yellow';
    return 'green';
  }

  function analyticsMonthStatus(pair, mIdx) {
    return ANALYTICS_LIGHTS[analyticsMonthLight(pair, mIdx)];
  }

  function analyticsMonthScores(pairs, mIdx) {
    const intern = [], mentor = [];
    for (const pair of pairs) {
      const month = pair.months?.[mIdx];
      const row = lightRowFor(pair, mIdx);
      intern.push(month?.i?.s ?? row?.score_intern);
      mentor.push(month?.m?.s ?? row?.score_mentor);
    }
    return { intern: meanOf(intern), mentor: meanOf(mentor) };
  }

  function buildDirectionsCard(pairs, mIdx) {
    const departments = new Map();
    for (const p of pairs) {
      if (!departments.has(p.dept)) departments.set(p.dept, []);
      departments.get(p.dept).push(p);
    }

    const counters = [
      ['green', 'Зелёных'],
      ['yellow', 'Жёлтых'],
      ['red', 'Красных']
    ];
    const cards = [...departments].sort(([a], [b]) => a.localeCompare(b, 'ru')).map(([dept, group]) => {
      const counts = { green: 0, yellow: 0, red: 0, none: 0 };
      group.forEach(p => counts[analyticsMonthLight(p, mIdx)]++);
      const status = ANALYTICS_LIGHTS[counts.red ? 'red' : counts.yellow ? 'yellow' : counts.green ? 'green' : 'none'];
      const active = STATE.analyticsDept === dept;
      const avg = analyticsMonthScores(group, mIdx);
      return (
        '<button type="button" class="dir-card' + (active ? ' is-active' : '') + '" data-analytics-dept="' + esc(dept) + '" aria-pressed="' + active + '">' +
          '<span class="dir-top"><b class="dir-name">' + esc(dept) + '</b><span class="pill ' + status.pill + '">' + esc(status.label) + '</span></span>' +
          '<span class="dir-summary"><span>' + group.length + ' ' + pluralPairs(group.length) + '</span>' +
            '<span class="dir-counts">' + counters.map(([color, label]) =>
              '<span class="dir-count is-' + color + '" title="' + label + '">' +
                '<span class="sr-only">' + label + ': </span>' + counts[color] +
              '</span>'
            ).join('') + '</span>' +
          '</span>' +
          '<span class="dir-scores">' +
            '<span>Стажёры: <b>' + fmtNum(avg.intern, 2) + '</b></span>' +
            '<span>Наставники: <b>' + fmtNum(avg.mentor, 2) + '</b></span>' +
          '</span>' +
        '</button>'
      );
    }).join('');

    return (
      '<section class="card card-pad" id="sec-directions">' +
        '<div class="card-head"><div>' +
          '<h2 class="card-title">Направления стажировки</h2>' +
          '<p class="card-sub">Средние показатели по направлениям за выбранный месяц. Нажмите на отдел, чтобы отфильтровать всю аналитику по нему.</p>' +
        '</div></div>' +
        '<div class="dir-grid">' + cards + '</div>' +
      '</section>'
    );
  }

  const SECOND_Q_COMPLAINT = /не хватает|мешают|(?<!не )мешает|неясн|непонятн|редк|нагрузк|перегруз|ждать|нужно (?:улучшить|снизить|точнее)|нужны регулярн/i;

  // Реальные счётчики по выбранному месяцу mIdx (светофор, разрывы пунктов, низкие пункты, жалобы во 2-м вопросе)
  function monthSignalRows(pairs, mIdx) {
    const red = [], yellow = [], gap = [], low = [], q2 = [];
    pairs.forEach(p => {
      const m = (p.months || [])[mIdx] || {};
      const row = lightRowFor(p, mIdx);
      const light = analyticsMonthLight(p, mIdx);
      if (light === 'red') red.push(p.id);
      else if (light === 'yellow') yellow.push(p.id);
      const i = (m.i && m.i.subscores) || {};
      const mentor = (m.m && m.m.subscores) || {};
      const rawGap = Object.keys(i).some(key => i[key] != null && mentor[key] != null && Math.abs(i[key] - mentor[key]) >= 2);
      if (row?.max_item_gap != null ? row.max_item_gap >= 2 : rawGap) gap.push(p.id);
      const hasLow = [...Object.values(i), ...Object.values(mentor)].some(v => v != null && Number(v) <= 2) ||
        (row?.key_items || []).some(k => k.side !== 'pair' && k.value != null && Number(k.value) <= 2);
      if (hasLow) low.push(p.id);
      const hasQ2 = ['i', 'm'].some(side => {
        const fields = m[side]?.text_fields || {};
        const question = (side === 'i' ? INTERN_TEXT_Q : MENTOR_TEXT_Q)[1];
        const answer = fields[question] ?? Object.values(fields)[1];
        return SECOND_Q_COMPLAINT.test(String(answer ?? ''));
      });
      if (hasQ2) q2.push(p.id);
    });
    return [
      { label: 'Критичный сигнал (красный светофор)', axis: 'Красный', ids: red, color: '#C2362B' },
      { label: 'Зона внимания (жёлтый светофор)', axis: 'Жёлтый', ids: yellow, color: '#B4690E' },
      { label: 'Разрыв оценок по пунктам ≥ 2', axis: 'Разрыв ≥ 2', ids: gap, color: '#C2362B' },
      { label: 'Низкие оценки по пунктам (≤ 2)', axis: 'Оценки ≤ 2', ids: low, color: '#B4690E' },
      { label: 'Жалобы во 2-м вопросе анкеты', axis: 'Жалобы', ids: q2, color: '#008AE0' }
    ];
  }

  // scope 'month' — выбранный месяц; 'all' — пары, у которых сигнал был хотя бы в одном месяце (М1…Мn)
  function scopedSignalRows(pairs, scope, mIdx) {
    if (scope !== 'all') return monthSignalRows(pairs, mIdx);
    const merged = monthSignalRows(pairs, 0).map(s => ({ ...s, ids: new Set() }));
    curMonths().forEach((_, idx) => {
      monthSignalRows(pairs, idx).forEach((s, k) => s.ids.forEach(id => merged[k].ids.add(id)));
    });
    return merged.map(s => ({ ...s, ids: [...s.ids] }));
  }

  const ANALYTICS_ASPECTS = [
    { label: 'Понятность задач', i: ['tasks', 'clarity', 'понятность задач'], m: ['tasks', 'clarity', 'понимание задач и ожиданий'] },
    { label: 'Поддержка и обратная связь', i: ['feedback', 'support', 'поддержка и обратная связь наставника'], m: ['feedback'] },
    { label: 'Комфортность нагрузки', i: ['load', 'комфортность нагрузки'], m: ['load'] },
    { label: 'Интерес к задачам', i: ['interest', 'интерес к задачам'], m: ['interest'] },
    { label: 'Профессиональное развитие', i: ['development', 'профессиональное развитие'], m: ['development'] },
    { label: 'Взаимодействие с командой', i: ['team', 'взаимодействие с командой'], m: ['team', 'comm', 'взаимодействие с наставником и командой'] }
  ];

  // mIdx — индекс месяца или массив индексов (для среднего за весь период)
  function monthAspects(pairs, mIdx) {
    const idxs = Array.isArray(mIdx) ? mIdx : [mIdx];
    const monthlySubscores = side => pairs.flatMap(p => idxs.map(idx => new Map(Object.entries(p.months?.[idx]?.[side]?.subscores || {})
      .map(([key, value]) => [key.trim().toLowerCase(), value]))));
    const interns = monthlySubscores('i');
    const mentors = monthlySubscores('m');
    return ANALYTICS_ASPECTS.map(aspect => {
      const average = (subscores, keys) => meanOf(subscores.map(scores =>
        keys.map(key => scores.get(key)).find(value => value != null)
      ));
      return { label: aspect.label, intern: average(interns, aspect.i), mentor: average(mentors, aspect.m) };
    });
  }

  function buildAnalyticsBottom(allPairs, pairs, mIdx) {
    return buildDirectionsCard(allPairs, mIdx) + buildSignalsCard(pairs, mIdx);
  }

  function buildSignalsCard(pairs, mIdx) {
    const bars = STATE.signalMode === 'bars';
    const monthName = monthTitle(mIdx);
    const total = curMonths().length || 1;
    const allScope = STATE.analyticsSignalScope === 'all';
    const scopeName = allScope ? 'за все ' + total + ' мес.' : monthName;
    const deptSuffix = STATE.analyticsDept !== null ? ' · ' + STATE.analyticsDept : '';
    const signals = scopedSignalRows(pairs, allScope ? 'all' : 'month', mIdx).map(s => ({
      ...s, percent: pairs.length ? 100 * s.ids.length / pairs.length : 0
    }));
    const noSignals = signals.every(s => !s.ids.length);
    let chart;
    if (!bars) {
      chart = buildRadarSvg(pairs, mIdx);
    } else if (noSignals && !allScope) {
      chart =
        '<div class="signals-calm" role="status">' +
          '<span class="signals-calm-text">На ' + esc(monthName) + ' тревожных сигналов нет — все ' + pairs.length + ' ' + pluralPairs(pairs.length) + ' в норме</span>' +
          '<button type="button" class="btn btn-sm btn-soft" data-sigscope="all">Показать сигналы за все ' + total + ' мес. →</button>' +
        '</div>';
    } else {
      chart = signals.map(s => {
        const meta = '<span class="bar-meta"><span>' + esc(s.label) + '</span><strong>' + s.ids.length + ' ' + pluralPairs(s.ids.length) + '</strong></span>';
        const track = '<span class="bar-track"><span class="bar-fill" style="width:' + s.percent + '%;background:' + s.color + '"></span></span>';
        return s.ids.length
          ? '<button type="button" class="bar-row analytics-signal-row" data-sig-ids="' + esc(s.ids.join(',')) + '" data-sig-title="' + esc(s.label + ' · ' + scopeName + deptSuffix) + '">' + meta + track + '</button>'
          : '<div class="bar-row analytics-signal-row">' + meta + track + '</div>';
      }).join('');
    }
    const scopeSeg = bars
      ? '<div class="seg signals-scope" role="group" aria-label="Период анализа сигналов">' +
          '<button type="button" class="seg-btn ' + (!allScope ? 'is-active' : '') + '" data-sigscope="month" aria-pressed="' + !allScope + '">Выбранный месяц</button>' +
          '<button type="button" class="seg-btn ' + (allScope ? 'is-active' : '') + '" data-sigscope="all" aria-pressed="' + allScope + '">За все ' + total + ' мес.</button>' +
        '</div>'
      : '';
    const sub = bars
      ? (allScope
        ? 'Пары, которые хотя бы раз сталкивались с сигналом за все ' + total + ' мес.' + (signals.some(s => s.ids.length) ? ' · нажмите на строку, чтобы открыть пары' : '')
        : esc(monthName) + (noSignals ? '' : ' · нажмите на строку, чтобы открыть пары'))
      : 'Средние оценки стажёров по шкале 1–5 · ' + esc(monthName);

    return (
      '<section class="card card-pad analytics-signals">' +
        '<div class="card-head">' +
          '<div><h3 class="card-title">Сигналы и профиль оценок</h3><p class="card-sub">' + sub + '</p></div>' +
          '<div class="seg">' +
            '<button type="button" class="seg-btn ' + (bars ? 'is-active' : '') + '" data-sigmode="bars" aria-pressed="' + bars + '">Сигналы</button>' +
            '<button type="button" class="seg-btn ' + (!bars ? 'is-active' : '') + '" data-sigmode="radar" aria-pressed="' + !bars + '">Профиль оценок</button>' +
          '</div>' +
        '</div>' +
        scopeSeg +
        chart +
        '<div class="analytics-aspects">' +
          monthAspects(pairs, mIdx).map(a =>
            '<div class="analytics-aspect"><div>' + esc(a.label) + '</div>' +
              '<span title="Стажёры"><span class="sr-only">Стажёры: </span><b>' + fmtNum(a.intern, 2) + '</b></span>' +
              ' <span title="Наставники">/ <span class="sr-only">Наставники: </span>' + fmtNum(a.mentor, 2) + '</span>' +
            '</div>'
          ).join('') +
        '</div>' +
      '</section>'
    );
  }

  const RADAR_SHORT = ['Понятность задач', 'Поддержка', 'Нагрузка', 'Интерес', 'Развитие', 'Команда'];

  // Профиль оценок: средние оценки стажёров 1–5 по аспектам — выбранный месяц (и отдел) против среднего за весь период
  function buildRadarSvg(pairs, mIdx) {
    const allIdx = curMonths().map((_, idx) => idx);
    const cur = monthAspects(pairs, mIdx);
    const base = monthAspects(pairs, allIdx);
    // Берём стажёрскую шкалу; если у набора данных нет какого-то аспекта — ось пропускается (минимум 3 оси)
    const axes = cur.map((a, idx) => ({ label: RADAR_SHORT[idx], full: a.label, cur: a.intern, base: base[idx].intern }))
      .filter(a => a.cur != null || a.base != null);
    const monthName = monthTitle(mIdx);
    const deptName = STATE.analyticsDept !== null ? ' · ' + STATE.analyticsDept : '';

    if (axes.length < 3) {
      const avg = side => meanOf(pairs.map(p => p.months?.[mIdx]?.[side]?.s));
      const avgAll = side => meanOf(pairs.flatMap(p => allIdx.map(idx => p.months?.[idx]?.[side]?.s)));
      return (
        '<div class="radar-fallback">' +
          '<div><span>Стажёры · ' + esc(monthName) + deptName + '</span><b>' + fmtNum(avg('i'), 2) + '</b><small>среднее за период ' + fmtNum(avgAll('i'), 2) + '</small></div>' +
          '<div><span>Наставники · ' + esc(monthName) + deptName + '</span><b>' + fmtNum(avg('m'), 2) + '</b><small>среднее за период ' + fmtNum(avgAll('m'), 2) + '</small></div>' +
        '</div>'
      );
    }

    const n = axes.length;
    const cx = 190, cy = 120, radius = 72;
    const frac = v => Math.max(0, Math.min(1, ((v == null ? 1 : Number(v)) - 1) / 4));
    const pt = (idx, fraction, scale) => {
      const angle = -Math.PI / 2 + idx * 2 * Math.PI / n;
      const r = radius * fraction * (scale || 1);
      return [cx + Math.cos(angle) * r, cy + Math.sin(angle) * r];
    };
    const f1 = v => v.toFixed(1);
    const poly = key => axes.map((a, idx) => pt(idx, frac(a[key])).map(f1).join(',')).join(' ');
    const rings = [2, 3, 4, 5].map(v => {
      const [tx, ty] = pt(0, frac(v));
      return '<polygon points="' + axes.map((_, idx) => pt(idx, frac(v)).map(f1).join(',')).join(' ') + '" fill="none" stroke="rgba(18,24,38,' + (v === 5 ? '0.2' : '0.1') + ')"/>' +
        '<text x="' + f1(tx + 3) + '" y="' + f1(ty + 3) + '" fill="#8A93A3" font-size="8.5">' + v + '</text>';
    }).join('');
    const axisHtml = axes.map((a, idx) => {
      const [x, y] = pt(idx, 1);
      const [lx, ly] = pt(idx, 1, 1.3);
      const cos = Math.cos(-Math.PI / 2 + idx * 2 * Math.PI / n);
      const anchor = Math.abs(cos) < 0.2 ? 'middle' : (cos > 0 ? 'start' : 'end');
      return '<line x1="' + cx + '" y1="' + cy + '" x2="' + f1(x) + '" y2="' + f1(y) + '" stroke="rgba(18,24,38,0.1)"/>' +
        '<text x="' + f1(lx) + '" y="' + f1(ly + 3) + '" text-anchor="' + anchor + '" fill="#4A5262" font-size="11">' + esc(a.label) + '</text>';
    }).join('');
    const valueHtml = axes.map((a, idx) => {
      if (a.cur == null) return '';
      const [vx, vy] = pt(idx, frac(a.cur), 1);
      const [ox, oy] = pt(idx, frac(a.cur) + 0.17);
      return '<circle cx="' + f1(vx) + '" cy="' + f1(vy) + '" r="3" fill="#008AE0" stroke="#fff" stroke-width="1.2"/>' +
        '<text x="' + f1(ox) + '" y="' + f1(oy + 3.5) + '" text-anchor="middle" fill="#006FB4" font-size="10.5" font-weight="700">' + fmtNum(a.cur, 1) + '</text>';
    }).join('');
    const summary = axes.map(a => a.full + ': ' + fmtNum(a.cur, 2) + ' (среднее за период ' + fmtNum(a.base, 2) + ')').join(', ');

    return (
      '<svg class="analytics-radar" viewBox="0 0 380 240" role="img" aria-label="' + esc('Профиль оценок, ' + monthName + deptName + '. ' + summary) + '">' +
        rings + axisHtml +
        '<polygon points="' + poly('base') + '" fill="none" stroke="#8A93A3" stroke-width="1.6" stroke-dasharray="4 3"/>' +
        '<polygon points="' + poly('cur') + '" fill="rgba(0,138,224,0.18)" stroke="#008AE0" stroke-width="2.2" stroke-linejoin="round"/>' +
        valueHtml +
      '</svg>' +
      '<div class="radar-legend">' +
        '<span><i class="radar-dot"></i>' + esc(monthName + deptName) + '</span>' +
        '<span><i class="radar-dash"></i>Среднее за период</span>' +
      '</div>'
    );
  }

  function bindMapGuideEvents() {
    const clearBtn = document.getElementById('btn-clear-sel');
    if (clearBtn) {
      clearBtn.addEventListener('click', () => {
        STATE.analyticsSelectedPair = null;
        updateScatterPositions();
      });
    }
    const openBtn = document.getElementById('btn-open-sel');
    if (openBtn) {
      openBtn.addEventListener('click', () => {
        const id = STATE.analyticsSelectedPair;
        if (!id) return;
        const m = STATE.analyticsMonth;
        go('detail', { pairId: id, month: pairById(id)?.months?.[m]?.month_index ?? m });
      });
    }
    appEl.querySelectorAll('#map-guide [data-guide-pair]').forEach(btn => {
      const id = btn.dataset.guidePair;
      btn.addEventListener('mouseenter', () => {
        const g = document.querySelector('[data-dot-id="' + id + '"]');
        if (g) g.classList.add('is-hi');
      });
      btn.addEventListener('mouseleave', () => {
        const g = document.querySelector('[data-dot-id="' + id + '"]');
        if (g) g.classList.remove('is-hi');
      });
      btn.addEventListener('click', () => {
        STATE.analyticsSelectedPair = (STATE.analyticsSelectedPair === id) ? null : id;
        updateScatterPositions();
      });
    });
  }

  function focusAnalyticsDept(dept) {
    const card = [...appEl.querySelectorAll('[data-analytics-dept]')].find(btn => btn.dataset.analyticsDept === dept);
    if (card) card.focus({ preventScroll: true });
  }

  function setAnalyticsDept(dept) {
    STATE.analyticsDept = dept;
    STATE.analyticsSelectedPair = null;
    hideFloat();
    renderAnalytics();
  }

  function bindAnalyticsBottomEvents() {
    appEl.querySelectorAll('[data-analytics-dept]').forEach(btn => {
      btn.addEventListener('click', () => {
        const dept = btn.dataset.analyticsDept;
        setAnalyticsDept(STATE.analyticsDept === dept ? null : dept);
        focusAnalyticsDept(dept);
      });
    });

    appEl.querySelectorAll('[data-sigmode]').forEach(btn => {
      btn.addEventListener('click', () => {
        STATE.signalMode = btn.dataset.sigmode;
        renderAnalytics();
        appEl.querySelector('[data-sigmode][aria-pressed="true"]')?.focus({ preventScroll: true });
      });
    });

    appEl.querySelectorAll('[data-sigscope]').forEach(btn => {
      btn.addEventListener('click', () => {
        STATE.analyticsSignalScope = btn.dataset.sigscope === 'all' ? 'all' : 'month';
        renderAnalytics();
        appEl.querySelector('.signals-scope [data-sigscope][aria-pressed="true"]')?.focus({ preventScroll: true });
      });
    });

    appEl.querySelectorAll('#an-bottom [data-sig-ids]').forEach(row => {
      row.addEventListener('click', () => {
        const ids = (row.dataset.sigIds || '').split(',').filter(Boolean);
        if (!ids.length) return;
        go('pairs', { status: 'all', dept: 'ALL', focus: { title: row.dataset.sigTitle || 'Сигналы месяца', pairIds: ids } });
      });
    });

  }

  function bindAnalyticsEvents(months) {
    document.getElementById('analytics-clear-dept')?.addEventListener('click', () => {
      setAnalyticsDept(null);
      (document.getElementById('map-dept-sel') || document.querySelector('#month-pills .is-active'))?.focus({ preventScroll: true });
    });

    document.getElementById('map-dept-sel')?.addEventListener('change', e => {
      setAnalyticsDept(e.target.value || null);
      document.getElementById('map-dept-sel')?.focus({ preventScroll: true });
    });

    const playBtn = document.getElementById('btn-play');
    if (playBtn) {
      playBtn.addEventListener('click', () => {
        if (STATE.analyticsPlaying) {
          stopPlayback();
          updateScatterPositions();
        } else {
          STATE.analyticsPlaying = true;
          if (STATE.analyticsMonth >= months.length - 1) STATE.analyticsMonth = 0;
          updateScatterPositions();
          STATE.analyticsTimer = setInterval(() => {
            if (STATE.analyticsMonth < months.length - 1) {
              STATE.analyticsMonth++;
              updateScatterPositions();
            } else {
              stopPlayback();
              updateScatterPositions();
            }
          }, 2600);
        }
      });
    }

    const prevBtn = document.getElementById('btn-step-prev');
    if (prevBtn) {
      prevBtn.addEventListener('click', () => {
        stopPlayback();
        STATE.analyticsMonth = Math.max(0, STATE.analyticsMonth - 1);
        updateScatterPositions();
      });
    }
    const nextBtn = document.getElementById('btn-step-next');
    if (nextBtn) {
      nextBtn.addEventListener('click', () => {
        stopPlayback();
        STATE.analyticsMonth = Math.min(months.length - 1, STATE.analyticsMonth + 1);
        updateScatterPositions();
      });
    }

    appEl.querySelectorAll('#month-pills .month-pill').forEach(btn => {
      btn.addEventListener('click', () => {
        stopPlayback();
        STATE.analyticsMonth = parseInt(btn.dataset.mIdx, 10) || 0;
        updateScatterPositions();
      });
    });

    appEl.querySelectorAll('[data-af]').forEach(btn => {
      btn.addEventListener('click', () => {
        STATE.analyticsFilter = btn.dataset.af;
        STATE.analyticsSelectedPair = null;
        renderAnalytics();
      });
    });

    appEl.querySelectorAll('[data-dot-id]').forEach(dot => {
      const id = dot.dataset.dotId;
      const p = pairById(id);
      if (!p) return;
      dot.addEventListener('mousemove', e => {
        const mIdx = STATE.analyticsMonth;
        const m = (p.months && p.months[mIdx]) || {};
        const st = analyticsMonthStatus(p, mIdx);
        showFloat(
          '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px">' +
            '<div style="display:flex;align-items:center;gap:8px">' +
              '<span class="pair-avatars">' + renderAvatar(p.intern, 24) + renderAvatar(p.mentor, 24) + '</span>' +
              '<div><div style="font-weight:650">' + esc(p.id) + '</div><div style="font-size:11.5px;color:var(--ink-3)">' + esc(p.dept) + '</div></div>' +
            '</div>' +
            '<span class="pill ' + st.pill + '">' + esc(st.label) + '</span>' +
          '</div>' +
          '<div style="font-size:12.5px;color:var(--ink-2)">Стажёр <strong>' + fmtNum(m.i && m.i.s) + '</strong> · Наставник <strong>' + fmtNum(m.m && m.m.s) + '</strong></div>' +
          '<div style="margin-top:5px;font-size:11.5px;color:var(--blue)">Нажмите — покажем маршрут за все месяцы</div>',
          e.clientX, e.clientY
        );
      });
      dot.addEventListener('mouseleave', hideFloat);
      dot.addEventListener('click', () => {
        hideFloat();
        STATE.analyticsSelectedPair = (STATE.analyticsSelectedPair === p.id) ? null : p.id;
        updateScatterPositions();
      });
    });

    bindMapGuideEvents();

    bindAnalyticsBottomEvents();
  }

  // ---------- 3. ПАРЫ (ЖИВЫЕ КАРТОЧКИ С ЛИЦАМИ И ЦИТАТАМИ) ----------
  function filteredPairs() {
    let list = curPairs().slice();
    if (STATE.pairsFocus && Array.isArray(STATE.pairsFocus.pairIds)) {
      const set = new Set(STATE.pairsFocus.pairIds);
      list = list.filter(p => set.has(p.id));
    }
    if (STATE.pairsStatus === 'quiet') {
      list = list.filter(isQuiet);
    } else if (STATE.pairsStatus === 'norm') {
      list = list.filter(p => p.analysis && (p.analysis.status === 'ok' || p.analysis.status === 'growth'));
    } else if (STATE.pairsStatus !== 'all') {
      list = list.filter(p => p.analysis && p.analysis.status === STATE.pairsStatus);
    }
    if (STATE.pairsDept !== 'ALL') {
      list = list.filter(p => p.dept === STATE.pairsDept);
    }
    if (STATE.pairsSearch.trim()) {
      const q = STATE.pairsSearch.trim().toLowerCase();
      list = list.filter(p =>
        (p.id || '').toLowerCase().includes(q) ||
        (p.dept || '').toLowerCase().includes(q) ||
        humanCauseShort(p).toLowerCase().includes(q) ||
        bestQuoteForPair(p).toLowerCase().includes(q)
      );
    }
    list.sort((a, b) => {
      const oa = (STATUS_META[a.analysis && a.analysis.status] || STATUS_META.ok).order;
      const ob = (STATUS_META[b.analysis && b.analysis.status] || STATUS_META.ok).order;
      if (oa !== ob) return oa - ob;
      return (b.analysis.risk_score || 0) - (a.analysis.risk_score || 0);
    });
    return list;
  }

  function renderPairs() {
    const all = curPairs();
    const list = filteredPairs();
    const depts = Array.from(new Set(all.map(p => p.dept))).sort();
    const hasFilter = STATE.pairsFocus || STATE.pairsStatus !== 'all' || STATE.pairsDept !== 'ALL' || STATE.pairsSearch.trim();
    const shown = hasFilter ? list : list.slice(0, STATE.pairsLimit);
    const remaining = Math.max(0, list.length - shown.length);

    const statusPills = [
      { key: 'all', label: 'Все' },
      { key: 'risk', label: 'Критичный сигнал' },
      { key: 'watch', label: 'Зона внимания' },
      { key: 'quiet', label: 'Тихий уход' },
      { key: 'growth', label: 'Сильный рост' },
      { key: 'ok', label: 'Стабильно' }
    ];

    const bodyHtml = !list.length
      ? '<div class="card card-pad" style="text-align:center;color:var(--ink-2)">По этим условиям пар не нашлось. <button type="button" class="btn btn-sm btn-soft" id="btn-reset-empty" style="margin-left:8px">Показать всех</button></div>'
      : (STATE.pairsView === 'cards' ? buildPairsCards(shown) : buildPairsTable(shown));

    appEl.innerHTML =
      '<div class="wrap view-enter">' +
        '<div class="toolbar">' +
          '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">' +
            '<div class="search-box">' +
              '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>' +
              '<input type="search" class="input" id="pairs-search" placeholder="Номер, отдел или фраза…" value="' + esc(STATE.pairsSearch) + '">' +
            '</div>' +
            '<div class="filter-pills">' +
              statusPills.map(s =>
                '<button type="button" class="fpill ' + (STATE.pairsStatus === s.key ? 'is-active' : '') + '" data-pstatus="' + s.key + '">' + esc(s.label) + '</button>'
              ).join('') +
            '</div>' +
          '</div>' +
          '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
            '<select class="select" id="pairs-dept" aria-label="Подразделение">' +
              '<option value="ALL">Все отделы</option>' +
              depts.map(d => '<option value="' + esc(d) + '"' + (STATE.pairsDept === d ? ' selected' : '') + '>' + esc(d) + '</option>').join('') +
            '</select>' +
            '<div class="seg" role="group" aria-label="Вид списка">' +
              '<button type="button" class="seg-btn ' + (STATE.pairsView === 'cards' ? 'is-active' : '') + '" data-pview="cards">Карточки</button>' +
              '<button type="button" class="seg-btn ' + (STATE.pairsView === 'table' ? 'is-active' : '') + '" data-pview="table">Список</button>' +
            '</div>' +
          '</div>' +
        '</div>' +

        (STATE.pairsFocus
          ? '<div class="focus-strip">' +
              '<span>Подборка: <strong>' + esc(STATE.pairsFocus.title) + '</strong> (' + list.length + ' пар)</span>' +
              '<button type="button" class="btn btn-sm" id="btn-clear-focus">Сбросить</button>' +
            '</div>'
          : '') +

        bodyHtml +

        (remaining > 0
          ? '<div style="text-align:center;margin-top:18px">' +
              '<button type="button" class="btn" id="btn-show-more">Показать ещё (осталось ' + remaining + ')</button>' +
            '</div>'
          : '') +
      '</div>';

    bindPairsEvents();
  }

  function trendBadgeHtml(a) {
    const trend = a.trend_vector || {};
    const styles = {
      up: ['↗', 'pill-growth'], recovery: ['↗', 'pill-growth'], stable: ['→', 'pill-blue'],
      down: ['↘', 'pill-risk'], volatile: ['↕', 'pill-watch']
    };
    const [arrow, tone] = styles[trend.direction] || ['', 'pill-neutral'];
    const label = trend.label ? [trend.arrow || arrow, trend.label].filter(Boolean).join(' ') : 'Динамика не определена';
    return '<span class="pill trend-badge ' + (trend.label ? tone : 'pill-neutral') + '" title="' + esc(trend.detail || label) + '">' + esc(label) + '</span>';
  }

  function buildPairsCards(list) {
    return (
      '<div class="pairs-grid">' +
        list.map(p => {
          const a = p.analysis || {};
          const st = pairStatusInfo(p);
          const quote = bestQuoteForPair(p);
          const hasMeeting = p.meetings && p.meetings.length > 0;
          return (
            '<article class="pair-card" role="button" tabindex="0" data-pair-card="' + esc(p.id) + '">' +
              '<div class="pair-card-head">' +
                '<div class="pair-who">' +
                  '<div class="pair-avatars">' + renderAvatar(p.intern, 36) + renderAvatar(p.mentor, 36) + '</div>' +
                  '<div style="min-width:0">' +
                    '<div class="pair-id">' + esc(p.id) + '</div>' +
                    '<div class="pair-dept">' + esc(p.dept) + '</div>' +
                  '</div>' +
                '</div>' +
                '<div class="pair-badges"><span class="pill ' + st.pill + '">' + esc(st.label) + '</span>' + trendBadgeHtml(a) + '</div>' +
              '</div>' +
              '<div class="balance-row">' +
                '<div>Стажёр <strong>' + fmtNum(a.last_intern_score) + '</strong> <span style="color:var(--ink-3)">·</span> Наставник <strong>' + fmtNum(a.last_mentor_score) + '</strong></div>' +
                miniSparkSvg(p) +
              '</div>' +
              '<p class="pair-quote">«' + esc(quote) + '»</p>' +
              '<div class="pair-card-foot">' +
                '<span>' + esc(humanCauseShort(p)) + '</span>' +
                '<span style="display:inline-flex;align-items:center;gap:10px">' +
                  (API.live
                    ? '<button type="button" class="fpill" data-del-pair="' + esc(p.id) + '" title="Удалить пару ' + esc(p.id) + '" style="height:24px;padding:0 8px;font-size:11.5px;color:var(--coral);border-color:rgba(194,54,43,0.24)">Удалить</button>'
                    : '') +
                  (hasMeeting
                    ? '<span style="color:var(--sage);font-weight:600">✓ 1-на-1 назначена</span>'
                    : '<span style="color:var(--blue);font-weight:550">Досье →</span>') +
                '</span>' +
              '</div>' +
            '</article>'
          );
        }).join('') +
      '</div>'
    );
  }

  function buildPairsTable(list) {
    return (
      '<div class="card" style="overflow-x:auto">' +
        '<table class="list-tbl">' +
          '<thead><tr><th>Пара</th><th>Отдел</th><th>Статус</th><th>Стажёр / Наставник</th><th>Динамика</th><th>Главный фокус</th>' + (API.live ? '<th></th>' : '') + '</tr></thead>' +
          '<tbody>' +
            list.map(p => {
              const a = p.analysis || {};
              const st = pairStatusInfo(p);
              return (
                '<tr data-pair-card="' + esc(p.id) + '">' +
                  '<td><div style="display:flex;align-items:center;gap:10px"><span class="pair-avatars">' + renderAvatar(p.intern, 28) + renderAvatar(p.mentor, 28) + '</span><strong>' + esc(p.id) + '</strong></div></td>' +
                  '<td>' + esc(p.dept) + '</td>' +
                  '<td><span class="pill ' + st.pill + '">' + esc(st.label) + '</span></td>' +
                  '<td><strong>' + fmtNum(a.last_intern_score) + '</strong> / ' + fmtNum(a.last_mentor_score) + '</td>' +
                  '<td><div class="pair-table-trend">' + miniSparkSvg(p) + trendBadgeHtml(a) + '</div></td>' +
                  '<td style="color:var(--ink-2)">' + esc(humanCauseShort(p)) + '</td>' +
                  (API.live
                    ? '<td style="text-align:right"><button type="button" class="fpill" data-del-pair="' + esc(p.id) + '" title="Удалить пару ' + esc(p.id) + '" style="height:24px;padding:0 8px;font-size:11.5px;color:var(--coral);border-color:rgba(194,54,43,0.24)">Удалить</button></td>'
                    : '') +
                '</tr>'
              );
            }).join('') +
          '</tbody>' +
        '</table>' +
      '</div>'
    );
  }

  function bindPairsEvents() {
    const searchEl = document.getElementById('pairs-search');
    if (searchEl) {
      searchEl.addEventListener('input', () => {
        STATE.pairsSearch = searchEl.value;
        const pos = searchEl.selectionStart;
        renderPairs();
        const next = document.getElementById('pairs-search');
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });
    }
    appEl.querySelectorAll('[data-pstatus]').forEach(btn => {
      btn.addEventListener('click', () => {
        STATE.pairsStatus = btn.dataset.pstatus;
        renderPairs();
      });
    });
    const deptSel = document.getElementById('pairs-dept');
    if (deptSel) {
      deptSel.addEventListener('change', () => {
        STATE.pairsDept = deptSel.value;
        renderPairs();
      });
    }
    appEl.querySelectorAll('[data-pview]').forEach(btn => {
      btn.addEventListener('click', () => {
        STATE.pairsView = btn.dataset.pview;
        renderPairs();
      });
    });
    const clearBtn = document.getElementById('btn-clear-focus');
    if (clearBtn) {
      clearBtn.addEventListener('click', () => {
        STATE.pairsFocus = null;
        renderPairs();
      });
    }
    const resetEmpty = document.getElementById('btn-reset-empty');
    if (resetEmpty) {
      resetEmpty.addEventListener('click', () => {
        STATE.pairsFocus = null;
        STATE.pairsStatus = 'all';
        STATE.pairsDept = 'ALL';
        STATE.pairsSearch = '';
        renderPairs();
      });
    }
    const moreBtn = document.getElementById('btn-show-more');
    if (moreBtn) {
      moreBtn.addEventListener('click', () => {
        STATE.pairsLimit += 36;
        renderPairs();
      });
    }
    appEl.querySelectorAll('[data-pair-card]').forEach(el => {
      const open = () => go('detail', { pairId: el.dataset.pairCard });
      el.addEventListener('click', e => { if (e.target.closest('[data-del-pair]')) return; open(); });
      el.addEventListener('keydown', e => { if (e.target.closest('[data-del-pair]')) return; if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
    });
  }

  // ---------- 4. ДОСЬЕ ПАРЫ (ДИАЛОГ ПО МЕСЯЦАМ + СРАБОТАВШИЕ СИГНАЛЫ ДЛЯ ПЕРЕПРОВЕРКИ) ----------
  function renderDetail() {
    const list = filteredPairs();
    const p = pairById(STATE.pairId);
    if (!p) return go('pairs');
    const a = p.analysis || {};
    const st = pairStatusInfo(p);
    const months = p.months || [];
    const mIdx = Math.max(0, Math.min(STATE.detailMonth, months.length - 1));
    const curM = months[mIdx] || {};

    const pos = list.findIndex(x => x.id === p.id);
    const prevP = pos > 0 ? list[pos - 1] : null;
    const nextP = pos >= 0 && pos < list.length - 1 ? list[pos + 1] : null;

    const iEmpty = 'В этом месяце стажёр не оставил текстовый комментарий.';
    const mEmpty = 'В этом месяце наставник не оставил текстовый комментарий.';
    const isQuestionnaire = !!((a.item_analysis || {}).questionnaire_mode);
    const nowLight = lastLightOf(a);
    const currentAlerts = redButtonAlerts(a).filter(alert => alert.month_index === (curM.month_index ?? mIdx));
    const mFull = FULL_MONTHS[curM.month_label] || curM.month_label || ('Месяц ' + (mIdx + 1));

    const fbs = months.map(m => m.i && m.i.subscores && m.i.subscores.feedback).filter(x => x != null).map(Number);
    const minFb = fbs.length ? Math.min(...fbs) : null;
    const mentorFactorAlert = (a.cause === 'no_feedback' || (minFb != null && minFb <= 2.4))
      ? 'Фактор наставника (' + (p.mentorId || 'наставник') + '): оценка обратной связи опускалась до ' + fmtNum(minFb != null ? minFb : 2.5) + ' из 5. Стоит проверить загрузку или рассмотреть смену наставника — причина может быть не в стажёре.'
      : null;

    const params = (a.parameters || []).slice();
    const triggeredList = params
      .filter(x => x.status === 'risk' || x.status === 'watch')
      .sort((x, y) => (x.status === 'risk' ? 0 : 1) - (y.status === 'risk' ? 0 : 1));
    const okList = params.filter(x => x.status !== 'risk' && x.status !== 'watch');
    const triggeredCount = triggeredList.length;
    const reason = buildPairReason(p, curM);
    const isLastMonth = mIdx >= months.length - 1;
    const monthLight = lightRowFor(p, mIdx);
    const monthFlag = !!(monthLight && (monthLight.light === 'red' || monthLight.light === 'yellow'));
    const showMonthPanel = !isLastMonth || monthFlag;
    const monthPanelHtml = showMonthPanel ? buildMonthSignalPanel(curM, monthLight, lastLightOf(a), isLastMonth) : '';
    const monthPillTone = monthLight ? (monthLight.light === 'red' ? 'pill-risk' : (monthLight.light === 'yellow' ? 'pill-watch' : 'pill-growth')) : 'pill-neutral';

    appEl.innerHTML =
      '<div class="wrap view-enter">' +
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px;flex-wrap:wrap">' +
          '<button type="button" class="btn btn-sm" id="btn-back-pairs">← Все пары</button>' +
          '<div style="display:flex;align-items:center;gap:6px">' +
            (API.live
              ? '<button type="button" class="btn btn-sm btn-soft" id="btn-reanalyze-pair"' + (STATE.reanalyzing ? ' disabled' : '') + '>' + (STATE.reanalyzing ? 'Пересчёт…' : '↻ Пересчитать') + '</button>' +
                '<button type="button" class="btn btn-sm" id="btn-delete-pair" data-del-pair="' + esc(p.id) + '" style="color:var(--coral);border-color:rgba(194,54,43,0.28)">Удалить пару</button>'
              : '') +
            '<button type="button" class="btn btn-sm" id="btn-prev-pair"' + (prevP ? '' : ' disabled') + '>← Пред.</button>' +
            '<button type="button" class="btn btn-sm" id="btn-next-pair"' + (nextP ? '' : ' disabled') + '>След. →</button>' +
          '</div>' +
        '</div>' +

        '<section class="dossier-hero">' +
          '<div class="dossier-people">' +
            '<div class="dossier-portraits">' + renderAvatar(p.intern, 56) + renderAvatar(p.mentor, 56) + '</div>' +
            '<div>' +
              '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
                '<h1 style="margin:0;font-size:21px;font-weight:700;letter-spacing:-0.02em">Пара ' + esc(p.id) + ' ↔ ' + esc(p.mentorId || 'Наставник') + '</h1>' +
                '<span class="pill ' + st.pill + '">' + esc(st.label) + '</span>' +
                '<span class="pill pill-neutral">' + esc(p.dept) + '</span>' +
                (nowLight ? '<span class="tl-now tl-now-' + esc(nowLight.light) + '"><span class="tl-dot tl-' + esc(nowLight.light) + '"></span>Сейчас: ' + esc(nowLight.light_label || lightLabel(nowLight.light)) + '</span>' : '') +
                trendBadgeHtml(a) +
                (a.lead_time_months > 0 ? '<span class="pill pill-blue">Текст опередил на ' + a.lead_time_months + ' мес.</span>' : '') +
              '</div>' +
              '<p class="dossier-story">' + esc(humanStory(p)) + '</p>' +
              ((a.episodes || []).length ? '<div class="ep-row" style="margin-top:8px">' + episodeBadgesHtml(a, 3) + '</div>' : '') +
            '</div>' +
          '</div>' +
          '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">' +
            '<div style="text-align:right">' +
              '<div style="font-size:11.5px;color:var(--ink-3)">Индекс риска</div>' +
              '<div style="font-size:22px;font-weight:750;letter-spacing:-0.02em;color:' + st.color + '">' + (a.risk_score || 0) + '<span style="font-size:12.5px;font-weight:500;color:var(--ink-3)"> / 100</span></div>' +
            '</div>' +
          '</div>' +
        '</section>' +

        '<div class="dossier-assessment">' +
          buildDetailTrafficCard(a, months, mIdx) +
          buildDiagnosisCard(a) +
        '</div>' +
        buildHeatmapCard(a, months, mIdx) +
        buildMirrorCard(p, a, months, mIdx) +
        buildEvidenceCard(a) +

        '<div class="dossier-grid">' +
          '<div style="display:flex;flex-direction:column;gap:16px">' +
            '<section class="card card-pad">' +
              '<div class="card-head" style="margin-bottom:8px">' +
                '<div>' +
                  '<h2 class="card-title">История общения по контрольным точкам</h2>' +
                  '<p class="card-sub">Нажмите на месяц — ниже обновятся живые слова стажёра и наставника</p>' +
                '</div>' +
                '<div style="display:flex;gap:14px;font-size:12.5px;color:var(--ink-2)">' +
                  '<span><span class="dot-s dot-blue" style="margin-right:5px"></span>Стажёр</span>' +
                  '<span><span class="dot-s" style="background:#7A8396;margin-right:5px"></span>Наставник</span>' +
                '</div>' +
              '</div>' +

              buildPairTimelineSvg(months, mIdx) +

              '<div class="month-pills" style="margin-top:10px">' +
                months.map((m, idx) =>
                  '<button type="button" class="month-pill ' + (idx === mIdx ? 'is-active' : '') + '" data-dm="' + idx + '">' + esc(FULL_MONTHS[m.month_label] || m.month_label) + '</button>'
                ).join('') +
              '</div>' +

              '<div class="dialogue-pair" key="' + mIdx + '">' +
                '<div class="bubble bubble-intern">' +
                  '<div class="bubble-head">' +
                    '<span class="bubble-who">' + renderAvatar(p.intern, 26) + ' Стажёр · ' + esc(mFull) + '</span>' +
                    '<span class="pill pill-blue">' + fmtNum(curM.i && curM.i.s) + ' / 5</span>' +
                  '</div>' +
                  bubbleBody(curM.i, iEmpty, currentAlerts.find(alert => alert.role === 'intern')) +
                  (isQuestionnaire ? '' : renderSubscoresLine(curM.i && curM.i.subscores)) +
                '</div>' +
                '<div class="bubble">' +
                  '<div class="bubble-head">' +
                    '<span class="bubble-who">' + renderAvatar(p.mentor, 26) + ' Наставник · ' + esc(mFull) + '</span>' +
                    '<span class="pill pill-neutral">' + fmtNum(curM.m && curM.m.s) + ' / 5</span>' +
                  '</div>' +
                  bubbleBody(curM.m, mEmpty, currentAlerts.find(alert => alert.role === 'mentor')) +
                  (isQuestionnaire ? '' : renderSubscoresLine(curM.m && curM.m.subscores)) +
                '</div>' +
              '</div>' +
            '</section>' +

            buildDetailActionsCard(p, a) +
          '</div>' +

          '<section class="card card-pad">' +
            '<div class="card-head" style="margin-bottom:10px;flex-wrap:nowrap;align-items:flex-start">' +
              '<div style="min-width:0">' +
                '<h2 class="card-title">Какие сигналы сработали</h2>' +
                '<p class="card-sub">' +
                  (!isLastMonth
                    ? 'Срез выбранной контрольной точки · общий итог программы — на последнем месяце'
                    : (triggeredCount > 0
                      ? 'Можно сразу перепроверить факты и цитаты из анкет'
                      : (monthFlag ? 'Итоговые проверки в норме, но светофор последнего месяца требует внимания' : 'Все ' + params.length + ' проверок в норме — тревожных признаков нет'))) +
                '</p>' +
              '</div>' +
              (showMonthPanel && monthLight
                ? '<span class="pill ' + monthPillTone + '" style="flex-shrink:0;white-space:nowrap">' + esc(lightLabel(monthLight.light)) + '</span>'
                : '<span class="pill ' + (triggeredCount > 0 ? st.pill : 'pill-growth') + '" style="flex-shrink:0;white-space:nowrap">' + triggeredCount + ' из ' + params.length + '</span>') +
            '</div>' +

            (mentorFactorAlert
              ? '<div style="margin-bottom:10px;padding:10px 12px;border-radius:var(--r-sm);background:var(--amber-soft);color:var(--amber);font-size:12.5px;line-height:1.45"><strong>' + esc(mentorFactorAlert) + '</strong></div>'
              : '') +

            monthPanelHtml +

            (!isLastMonth
              ? ''
              : (triggeredCount > 0
                ? '<div class="signals-list">' +
                    triggeredList.map(renderParamRow).join('') +
                  '</div>'
                : (monthFlag
                  ? ''
                  : '<div style="padding:14px 16px;border-radius:var(--r-md);background:var(--sage-soft);color:var(--sage);font-size:13.5px;line-height:1.5">' +
                      '<strong>✓ Все ' + params.length + ' сигналов в норме.</strong> ' + esc(reason.why) +
                    '</div>')
              )) +

            (isLastMonth && reason.step
              ? '<div style="margin-top:12px;padding:10px 12px;border-radius:var(--r-sm);background:var(--blue-soft);border:1px solid var(--blue-line);font-size:12.5px;color:#14448A;line-height:1.45">' +
                  '<strong>Рекомендуемый фокус HR:</strong> ' + esc(reason.step) +
                '</div>'
              : '') +

            (isLastMonth && okList.length > 0
              ? '<div style="margin-top:12px;padding-top:12px;border-top:1px solid var(--line)">' +
                  '<button type="button" id="btn-toggle-tech" style="width:100%;display:flex;align-items:center;justify-content:space-between;background:transparent;border:0;padding:2px 0;text-align:left;cursor:pointer">' +
                    '<span style="font-size:12.5px;font-weight:600;color:var(--ink-2)">Остальные ' + okList.length + ' сигналов (в норме)</span>' +
                    '<span class="fpill" style="height:26px;font-size:11.5px">' + (STATE.techOpen ? 'Свернуть ▲' : 'Показать ▼') + '</span>' +
                  '</button>' +
                  (STATE.techOpen
                    ? '<div class="signals-list" style="margin-top:10px">' + okList.map(renderParamRow).join('') + '</div>'
                    : '') +
                '</div>'
              : '') +
          '</section>' +
        '</div>' +
      '</div>';

    bindDetailEvents(p, prevP, nextP);
  }

  // ---------- Блоки Досье: светофор, тепловая матрица, паттерны, доказательная база ----------
  const ROLE_LABEL = { intern: 'Стажёр', mentor: 'Наставник' };

  function entryFor(months, mIdx) { return months[mIdx] || {}; }

  function selectedLight(a, months, mIdx) {
    const tl = a.monthly_traffic_light || [];
    if (!tl.length) return { tl, sel: null, selIdx: -1 };
    const mi = (months[mIdx] || {}).month_index;
    let sel = mi != null ? tl.find(t => t && t.month_index === mi) : null;
    if (!sel) sel = tl[mIdx] || tl[tl.length - 1];
    return { tl, sel, selIdx: tl.indexOf(sel) };
  }

  function episodeCovers(e, monthNo) {
    const n = periodNums(e.period);
    if (n.length && monthNo >= n[0] && monthNo <= n[n.length - 1]) return true;
    const r = periodNums(e.resolved_in);
    return !!(r.length && r[0] === monthNo);
  }

  function buildEpisodesHtml(a, monthNo) {
    const eps = (a && a.episodes) || [];
    if (!eps.length) {
      return '<div class="ep-empty"><span class="tl-dot tl-green"></span>Эпизодов просадки не было — пара шла без критичных сигналов.</div>';
    }
    return eps.map(e => {
      const sev = e.severity === 'red' ? 'red' : 'yellow';
      const cover = episodeCovers(e, monthNo);
      return (
        '<div class="ep-card ep-' + sev + (cover ? ' is-cover' : '') + '">' +
          '<div class="ep-flow">' +
            '<span class="ep-chip ep-chip-' + sev + '"><span class="tl-dot tl-' + sev + '"></span>' + esc(e.period || 'Эпизод') + '</span>' +
            '<span class="ep-arrow" aria-hidden="true">→</span>' +
            (e.resolved
              ? '<span class="ep-chip ep-chip-green"><span class="tl-dot tl-green"></span>Восстановление' + (e.resolved_in ? ' в ' + esc(e.resolved_in) : '') + '</span>'
              : '<span class="ep-chip ep-chip-open">Эпизод продолжается</span>') +
            (cover ? '<span class="ep-here">выбранный месяц</span>' : '') +
          '</div>' +
          '<div class="ep-title">' + esc(e.title || '') + '</div>' +
          (e.cause ? '<div class="ep-cause">' + esc(e.cause) + '</div>' : '') +
          (e.resolution_note ? '<div class="ep-note">' + esc(e.resolution_note) + '</div>' : '') +
        '</div>'
      );
    }).join('');
  }

  // Плашка «сигналы выбранного месяца» в Досье: цвет, оценки и причины строго этого месяца
  function buildMonthSignalPanel(curM, row, finalRow, isLast) {
    if (!row || !row.light) return '';
    const iS = curM && curM.i && curM.i.s != null ? curM.i.s : row.score_intern;
    const mS = curM && curM.m && curM.m.s != null ? curM.m.s : row.score_mentor;
    const flagged = row.light === 'red' || row.light === 'yellow';
    const lbl = row.label || (curM && curM.month_label) || '';
    const items = (row.key_items || []).map(k => {
      const side = k.side === 'mentor' ? 'Наставник' : 'Стажёр';
      const low = Number(k.value) <= 2;
      return '<span class="ki ' + (low ? 'ki-low' : 'ki-mid') + '"><em>' + side + '</em>' + esc(k.item) + ' <b>' + fmtNum(k.value, 0) + '</b>' +
        (k.prev != null ? '<span class="ki-prev">было ' + fmtNum(k.prev, 0) + '</span>' : '') + '</span>';
    }).join('');
    let note = '';
    if (flagged && !isLast && finalRow) {
      const toLbl = String(finalRow.label || 'последнему месяцу').replace(/^Месяц/, 'Месяцу');
      note = finalRow.light === 'green'
        ? 'К ' + toLbl + ' ситуация стабилизировалась (итог: ' + lightLabel('green') + ')'
        : 'К ' + toLbl + ' сигнал сохраняется (' + lightLabel(finalRow.light) + ')';
    }
    const body = flagged
      ? (row.reason || '')
      : 'Оценки ровные и согласованные, тревожных сигналов в этом месяце нет.';
    return (
      '<div class="tl-panel tl-panel-' + esc(row.light) + '" style="margin-bottom:12px">' +
        '<div class="tl-panel-head">' +
          '<span class="tl-dot tl-big tl-' + esc(row.light) + '"></span>' +
          '<div><div class="tl-panel-title">' + esc(lbl) + ' · ' + esc(lightLabel(row.light)) + ' (' + fmtNum(iS) + ' / ' + fmtNum(mS) + ')</div></div>' +
        '</div>' +
        (body ? '<p class="tl-reason">' + esc(body) + '</p>' : '') +
        (items ? '<div class="ki-row"><span class="ki-title">Ключевые пункты</span>' + items + '</div>' : '') +
        (note ? '<p class="tl-reason" style="margin-top:8px;font-size:12px;color:var(--ink-3)">' + esc(note) + '</p>' : '') +
      '</div>'
    );
  }

  function buildDetailTrafficCard(a, months, mIdx) {
    const { tl, sel, selIdx } = selectedLight(a, months, mIdx);
    if (!tl.length || !sel) return '';
    const legendNote = ['green', 'yellow', 'red'].map(k => '<span class="tl-leg-item"><span class="tl-dot tl-' + k + '"></span>' + esc(lightLabel(k)) + '</span>').join('');
    const pills = tl.map((t, i) =>
      '<button type="button" class="tl-pill tl-pill-' + esc(t.light) + (i === selIdx ? ' is-active' : '') + '" data-dm="' + i + '" title="' + esc((t.label || '') + ' — ' + lightLabel(t.light)) + '">' +
        '<span class="tl-dot tl-' + esc(t.light) + '"></span>' +
        '<span class="tl-pill-name">' + esc(t.label || ('Месяц ' + (i + 1))) + '</span>' +
        '<span class="tl-pill-sc">' + fmtNum(t.score_intern, 1) + ' · ' + fmtNum(t.score_mentor, 1) + '</span>' +
      '</button>'
    ).join('');

    const keyItems = (sel.key_items || []).map(k => {
      const side = k.side === 'mentor' ? 'Наставник' : 'Стажёр';
      const low = Number(k.value) <= 2;
      return (
        '<span class="ki ' + (low ? 'ki-low' : 'ki-mid') + '">' +
          '<em>' + side + '</em>' + esc(k.item) + ' <b>' + fmtNum(k.value, 0) + '</b>' +
          (k.prev != null ? '<span class="ki-prev">было ' + fmtNum(k.prev, 0) + '</span>' : '') +
          (k.persistent ? '<span class="ki-flag">держится</span>' : '') +
        '</span>'
      );
    }).join('');

    const quotes = (sel.quotes || []).map(q =>
      '<blockquote class="q-line"><span class="q-who">' + esc(ROLE_LABEL[q.role] || q.role || '') + (q.month ? ' · ' + esc(q.month) : '') + '</span>«' + esc(q.text) + '»' +
        (q.verified ? '<span class="q-ok" title="Цитата дословно найдена в анкете">✓ из анкеты</span>' : '') +
      '</blockquote>'
    ).join('');

    const monthNo = ((months[mIdx] || {}).month_index != null ? months[mIdx].month_index : mIdx) + 1;

    return (
      '<section class="card card-pad tl-detail" id="sec-detail-traffic">' +
        '<div class="card-head">' +
          '<div>' +
            '<h2 class="card-title">Светофор по контрольным точкам</h2>' +
            '<p class="card-sub">Нажмите на месяц — ниже объяснение именно этой точки: причина, ключевые пункты и цитаты</p>' +
          '</div>' +
          '<div class="tl-legend">' + legendNote + '</div>' +
        '</div>' +
        '<div class="tl-strip" role="tablist" aria-label="Контрольные точки">' + pills + '</div>' +
        '<div class="tl-panel tl-panel-' + esc(sel.light) + '">' +
          '<div class="tl-panel-head">' +
            '<span class="tl-dot tl-big tl-' + esc(sel.light) + '"></span>' +
            '<div><div class="tl-panel-title">' + esc(sel.label || '') + ' · ' + esc(sel.light_label || lightLabel(sel.light)) + '</div>' +
              '<div class="tl-panel-meta">Стажёр <b>' + fmtNum(sel.score_intern, 2) + '</b> · Наставник <b>' + fmtNum(sel.score_mentor, 2) + '</b>' +
                (sel.max_item_gap != null ? ' · макс. расхождение пунктов <b>' + fmtNum(sel.max_item_gap, 1) + '</b>' : '') + '</div>' +
            '</div>' +
          '</div>' +
          (sel.reason ? '<p class="tl-reason">' + esc(sel.reason) + '</p>' : '') +
          (keyItems ? '<div class="ki-row"><span class="ki-title">Ключевые пункты</span>' + keyItems + '</div>' : '') +
          (quotes ? '<div class="q-list">' + quotes + '</div>' : '') +
        '</div>' +
        '<div class="ep-block">' +
          '<h3 class="sub-title">История эпизодов</h3>' +
          buildEpisodesHtml(a, monthNo) +
        '</div>' +
      '</section>'
    );
  }

  function buildDiagnosisCard(a) {
    const diagnosis = a.probable_diagnosis || {};
    if (!diagnosis.title) return '';
    const tones = { risk: 'risk', warn: 'warn', ok: 'ok', accent: 'accent' };
    return '<section class="card card-pad diagnosis-card diagnosis-' + (tones[diagnosis.tone] || 'accent') + '">' +
      '<h2 class="card-title">Предполагаемый диагноз</h2>' +
      '<p class="diagnosis-title">' + esc(diagnosis.title) + '</p>' +
      (diagnosis.recommendation ? '<p class="diagnosis-action"><b>Что сделать:</b> ' + esc(diagnosis.recommendation) + '</p>' : '') +
      '</section>';
  }

  function hmClass(v) {
    if (v == null || Number.isNaN(Number(v))) return 'hm-na';
    const r = Math.round(Number(v));
    if (r >= 5) return 'hm-5';
    if (r === 4) return 'hm-4';
    if (r === 3) return 'hm-3';
    return 'hm-low';
  }

  function fmtItem(v) {
    if (v == null || Number.isNaN(Number(v))) return '—';
    const n = Number(v);
    return Number.isInteger(n) ? String(n) : fmtNum(n, 1);
  }

  // Официальные анкеты МГТС: doc-1795639907.docx и doc-1795639920.docx.
  const MGTS_SCALE = {
    intern: {
      scale: {"1": "совсем не согласен", "2": "скорее не согласен", "3": "частично согласен / частично не согласен", "4": "скорее согласен", "5": "полностью согласен"},
      items: {
        clarity: { label: "Понятность задач", statement: "Мне понятно, каких результатов от меня ожидают по текущим задачам." },
        support: { label: "Поддержка и обратная связь наставника", statement: "Я получаю достаточно поддержки и обратной связи от наставника." },
        load: { label: "Комфортность нагрузки", statement: "Моя текущая загрузка комфортна и позволяет качественно выполнять задачи." },
        interest: { label: "Интерес к задачам", statement: "Мне интересны задачи, над которыми я работаю." },
        development: { label: "Профессиональное развитие", statement: "Я чувствую, что в процессе стажировки развиваю полезные для себя навыки." },
        team: { label: "Взаимодействие с командой", statement: "Мне комфортно взаимодействовать с командой." },
        satisfaction: { label: "Общая удовлетворенность стажировкой", statement: "В целом я доволен тем, как проходит моя стажировка." }
      }
    },
    mentor: {
      clarity: {
        label: "Понимание задач и ожиданий",
        question: "Насколько стажер понимает поставленные задачи и ожидаемый результат?",
        anchors: {
          1: "Часто не понимает задачу и ожидаемый результат даже после пояснений",
          3: "Понимает типовые задачи; по новым или сложным задачам требуются уточнения",
          5: "Быстро понимает цель и ожидаемый результат, задает необходимые уточняющие вопросы"
        }
      },
      quality: {
        label: "Качество выполнения задач",
        question: "Насколько качественно стажер выполняет поставленные задачи?",
        anchors: {
          1: "Результат регулярно требует существенной доработки",
          3: "Результат в целом соответствует требованиям, возможны отдельные доработки",
          5: "Стабильно выполняет задачи качественно, результат требует минимальных корректировок"
        }
      },
      autonomy: {
        label: "Самостоятельность",
        question: "Насколько самостоятельно стажер выполняет поставленные задачи?",
        anchors: {
          1: "Требуется постоянное сопровождение и контроль",
          3: "Самостоятельно выполняет типовые задачи, обращается за помощью в сложных ситуациях",
          5: "Самостоятельно организует работу и решает задачи в рамках своей зоны ответственности"
        }
      },
      deadlines: {
        label: "Соблюдение сроков и организация работы",
        question: "Насколько стажер соблюдает сроки и организует свою работу?",
        anchors: {
          1: "Регулярно нарушает сроки или не сообщает о рисках",
          3: "В основном соблюдает сроки и сообщает о возникающих сложностях",
          5: "Стабильно соблюдает сроки, заранее обозначает риски и организует свою работу"
        }
      },
      engagement: {
        label: "Вовлеченность и инициативность",
        question: "Насколько стажер вовлечен в работу и проявляет инициативу?",
        anchors: {
          1: "Включается в работу преимущественно после напоминаний",
          3: "Вовлечен в поставленные задачи и выполняет необходимый объем работы",
          5: "Проявляет инициативу, предлагает идеи и дополнительные способы решения задач"
        }
      },
      comm: {
        label: "Взаимодействие с наставником и командой",
        question: "Насколько эффективно стажер взаимодействует с наставником и командой?",
        anchors: {
          1: "Возникают регулярные сложности в коммуникации и работе с обратной связью",
          3: "Корректно взаимодействует с коллегами и воспринимает обратную связь",
          5: "Конструктивно взаимодействует с командой и использует обратную связь в работе"
        }
      }
    }
  };

  function heatRows(items, rubrics, side) {
    const isMentor = side === 'mentor';
    const fallback = MGTS_SCALE[side];
    const reference = rubrics[side] || {};
    const referenceItems = isMentor ? reference : reference.items || {};
    const fallbackItems = isMentor ? fallback : fallback.items;
    return Object.keys({ ...fallbackItems, ...items }).map(key => {
      const item = items?.[key] || {};
      const rubric = { ...fallbackItems[key], ...referenceItems[key] };
      const anchors = isMentor
        ? { ...fallbackItems[key]?.anchors, ...rubric.anchors }
        : { ...fallback.scale, ...reference.scale };
      const note = isMentor ? rubric.note || '2 и 4 — промежуточные значения между описанными уровнями.' : '';
      const label = item.label || rubric.label || key;
      const prompt = rubric.question || rubric.statement;
      const anchorLines = Object.entries(anchors).map(([score, meaning]) => score + ' — ' + meaning);
      const tooltip = [label, prompt, ...anchorLines, note].filter(Boolean).join('\n');
      return { key, label, series: item.series || [], prompt, anchors, tooltip: anchorLines.length ? tooltip : rubric.tooltip || label };
    });
  }

  function heatCellTip(row, value, month) {
    const label = row.label + ' · ' + month + ' — ';
    if (value == null) return label + 'нет данных';
    const score = Number(value);
    const meaning = row.anchors[score];
    const low = row.anchors[score - 1], high = row.anchors[score + 1];
    const intermediate = (score === 2 || score === 4) && low && high;
    const description = meaning || (intermediate
      ? 'Промежуточная оценка между ' + (score - 1) + ' и ' + (score + 1) + '.\n' +
        (score - 1) + ' — ' + low + '\n' + (score + 1) + ' — ' + high
      : '');
    return [label + fmtItem(value), row.prompt, description].filter(Boolean).join('\n');
  }

  function buildHeatTable(title, sub, rows, labels, mIdx, mainKey) {
    if (!rows.length) return '';
    const n = Math.max(labels.length, ...rows.map(r => r.series.length));
    const head = Array.from({ length: n }, (_, i) =>
      '<th scope="col"><button type="button" class="hm-mh' + (i === mIdx ? ' is-sel' : '') + '" data-dm="' + i + '" title="' + esc(labels[i] || ('Месяц ' + (i + 1))) + '">' + esc(shortMonth(labels[i] || ('Месяц ' + (i + 1)))) + '</button></th>'
    ).join('');
    const body = rows.map(r => {
      const main = r.key === mainKey;
      const cells = Array.from({ length: n }, (_, i) => {
        const v = r.series[i];
        const tip = heatCellTip(r, v, labels[i] || ('Месяц ' + (i + 1)));
        return '<td><button type="button" class="hm-cell ' + hmClass(v) + (i === mIdx ? ' is-sel' : '') + '" data-dm="' + i + '" title="' + esc(tip) + '">' + fmtItem(v) + '</button></td>';
      }).join('');
      return '<tr' + (main ? ' class="hm-main"' : '') + '><th scope="row" class="hm-label"><span class="hm-rubric" title="' + esc(r.tooltip) + '">' + (main ? '<span class="hm-star" aria-hidden="true">★</span>' : '') + esc(r.label) + '</span></th>' + cells + '</tr>';
    }).join('');
    return (
      '<div class="hm-block">' +
        '<div class="hm-title">' + esc(title) + '</div>' +
        '<div class="hm-sub">' + esc(sub) + '</div>' +
        '<div class="mx-scroll"><table class="hm-table"><thead><tr><th class="hm-label" scope="col"></th>' + head + '</tr></thead><tbody>' + body + '</tbody></table></div>' +
      '</div>'
    );
  }

  function buildHeatmapCard(a, months, mIdx) {
    const ia = a.item_analysis || {};
    if (!ia.questionnaire_mode && !Object.keys(ia.intern_items || {}).length && !Object.keys(ia.mentor_items || {}).length) return '';
    const rubrics = ia.rubrics || {};
    const iRows = heatRows(ia.intern_items, rubrics, 'intern');
    const mRows = heatRows(ia.mentor_items, rubrics, 'mentor');
    const labels = months.map(m => m.month_label);
    const alerts = [];
    const collect = (rows, who) => rows.forEach(r => r.series.forEach((v, i) => {
      if (v != null && Math.round(Number(v)) <= 2) alerts.push({ who, label: r.label, i, v });
    }));
    collect(iRows, 'стажёр');
    collect(mRows, 'наставник');
    const chips = alerts.length
      ? alerts.slice(0, 10).map(x =>
          '<button type="button" class="hm-alert" data-dm="' + x.i + '"><b>' + esc(shortMonth(labels[x.i] || ('Месяц ' + (x.i + 1)))) + '</b> ' + esc(x.label) + ' = ' + fmtItem(x.v) + ' <span>(' + x.who + ')</span></button>'
        ).join('') + (alerts.length > 10 ? '<span class="hm-more">и ещё ' + (alerts.length - 10) + '</span>' : '')
      : '<span class="hm-ok">Оценок 1–2 нет — просадок по пунктам не было</span>';

    return (
      '<section class="card card-pad" id="sec-heatmap">' +
        '<div class="card-head">' +
          '<div>' +
            '<h2 class="card-title">Тепловая матрица: 13 показателей по контрольным точкам</h2>' +
            '<p class="card-sub">7 пунктов пульс-опроса стажёра и 6 пунктов оценки наставника. Нажмите на ячейку или месяц — выберется контрольная точка.</p>' +
          '</div>' +
          '<div class="hm-legend"><span class="hm-sw hm-5">5</span><span class="hm-sw hm-4">4</span><span class="hm-sw hm-3">3</span><span class="hm-sw hm-low">1–2</span></div>' +
        '</div>' +
        '<div class="hm-grid">' +
          buildHeatTable('Пульс-опрос стажёра (7 показателей)', 'Выделена «Общая удовлетворенность стажировкой»', iRows, labels, mIdx, 'satisfaction') +
          buildHeatTable('Оценка наставника (6 показателей)', 'Что наставник видит в работе стажёра', mRows, labels, mIdx, null) +
        '</div>' +
        '<p class="hm-note">Анкеты несимметричны (7 шкал согласия стажёра vs 6 шкал поведения наставника 1/3/5) — система сопоставляет зеркальные пары, а не только средние. Наведите на оценку для официальной расшифровки МГТС.</p>' +
        '<div class="hm-alerts"><span class="hm-alerts-title">Просадки 1–2:</span>' + chips + '</div>' +
      '</section>'
    );
  }

  const PATTERN_HINTS = {
    blocked_potential: 'Стажёр мотивирован и вовлечён, но ему мешает процесс: задачи нечётко поставлены, мало поддержки. Это не вопрос «слабого» стажёра — поможет шаблон постановки задач и регулярные короткие сверки с наставником.',
    isolated_overload: 'Сильный стажёр перегружен точечно — остальные пункты высокие. Это не общий спад: достаточно ограничить число параллельных проектов и сверить приоритеты.',
    task_clarity_without_team_conflict: 'Сбой именно в постановке задач, а не в конфликте с командой. Работать нужно с процессом наставничества, а не с составом команды.',
    growth_ceiling: 'Стажёр высоко оценивает всё, но просит более сложных и ответственных задач — потолок текущей роли. Время обсудить расширение зоны ответственности и дальнейший трек.',
    confirmed_recovery: 'Вмешательство сработало: после эпизода оценки вернулись к норме, и это подтверждено следующим месяцем. Закрепите формат, который помог.'
  };

  function buildPatternCard(pt) {
    const kind = pt.kind === 'positive' ? 'positive' : 'attention';
    const months = (pt.months || []).map(shortMonth).join(', ');
    return (
      '<div class="pt-card pt-' + kind + '">' +
        '<div class="pt-top">' +
          '<span class="pt-ico" aria-hidden="true">' + (kind === 'positive' ? '✓' : '!') + '</span>' +
          '<b class="pt-title">' + esc(pt.title || pt.id) + '</b>' +
          (pt.active_now ? '<span class="pill pill-watch">сейчас активно</span>' : '<span class="pill pill-neutral">в истории</span>') +
        '</div>' +
        (months ? '<div class="pt-months">Контрольные точки: ' + esc(months) + '</div>' : '') +
        (pt.summary ? '<p class="pt-sum">' + esc(pt.summary) + '</p>' : '') +
        '<p class="pt-hint"><b>Для HR:</b> ' + esc(PATTERN_HINTS[pt.id] || 'Обратите внимание на выделенные контрольные точки и сверьте их с цитатами из анкет.') + '</p>' +
      '</div>'
    );
  }

  function buildMirrorTable(gaps, labels, mIdx) {
    if (!gaps.length) return '';
    const n = Math.max(labels.length, ...gaps.map(g => (g.series || []).length));
    const head = Array.from({ length: n }, (_, i) =>
      '<th scope="col"><button type="button" class="hm-mh' + (i === mIdx ? ' is-sel' : '') + '" data-dm="' + i + '">' + esc(shortMonth(labels[i] || ('Месяц ' + (i + 1)))) + '</button></th>'
    ).join('');
    const body = gaps.map(g => {
      const parts = String(g.title || g.id).split('↔');
      const maxGap = Number(g.max_gap) || 0;
      const cells = Array.from({ length: n }, (_, i) => {
        const s = (g.series || [])[i];
        if (!s || s.gap == null || s.intern == null || s.mentor == null) return '<td><span class="mg-cell mg-na" title="Нет оценок одной из сторон">—</span></td>';
        const gap = Number(s.gap) || 0;
        const lvl = s.alert ? 'alert' : (gap >= 1 ? 'warn' : 'ok');
        const isMax = maxGap > 0 && gap === maxGap && (g.max_gap_month === s.label || g.max_gap_month == null);
        const tip = (g.title || '') + ' · ' + (s.label || '') + ': стажёр ' + fmtItem(s.intern) + ', наставник ' + fmtItem(s.mentor) + ', разрыв ' + fmtItem(gap);
        return '<td><button type="button" class="mg-cell mg-' + lvl + (isMax ? ' mg-max' : '') + (i === mIdx ? ' is-sel' : '') + '" data-dm="' + i + '" title="' + esc(tip) + '">' +
          '<b>' + (gap > 0 ? '+' + fmtItem(gap) : '0') + '</b><small>' + fmtItem(s.intern) + ' ↔ ' + fmtItem(s.mentor) + '</small></button></td>';
      }).join('');
      return (
        '<tr>' +
          '<th scope="row" class="mg-label"><span>' + esc((parts[0] || '').trim()) + '</span>' + (parts[1] ? '<span class="mg-arrow">↔</span><span>' + esc(parts[1].trim()) + '</span>' : '') + '</th>' +
          cells +
          '<td class="mg-maxcell">' + (maxGap > 0
            ? '<span class="mg-badge ' + (g.alert ? 'is-alert' : 'is-warn') + '">+' + fmtItem(maxGap) + (g.max_gap_month ? ' · ' + esc(shortMonth(g.max_gap_month)) : '') + '</span>'
            : '<span class="mg-badge is-ok">нет</span>') + '</td>' +
        '</tr>'
      );
    }).join('');
    return (
      '<div class="mx-scroll"><table class="mg-table"><thead><tr><th scope="col" class="mg-label">Сопоставимая пара пунктов (стажёр ↔ наставник)</th>' + head + '<th scope="col" class="mg-maxcell">Макс. разрыв</th></tr></thead><tbody>' + body + '</tbody></table></div>'
    );
  }

  function buildMirrorCard(p, a, months, mIdx) {
    const ia = a.item_analysis || {};
    const gaps = ia.mirror_gaps || [];
    const patterns = ia.patterns || [];
    if (!gaps.length && !patterns.length) return '';
    const labels = months.map(m => m.month_label);
    const sl = ia.straight_lining || {};
    const slI = sl.intern || [], slM = sl.mentor || [];
    const slNote = (slI.length || slM.length)
      ? '<p class="mg-foot">Одинаковые ответы по всем пунктам (потолок шкалы): ' +
          (slI.length ? 'стажёр — ' + esc(slI.map(shortMonth).join(', ')) : '') + (slI.length && slM.length ? '; ' : '') + (slM.length ? 'наставник — ' + esc(slM.map(shortMonth).join(', ')) : '') +
          '. ' + esc(sl.note || 'Это мягкий индикатор низкой информативности, не риск.') + '</p>'
      : '';
    return (
      '<section class="card card-pad" id="sec-mirror">' +
        '<div class="card-head">' +
          '<div>' +
            '<h2 class="card-title">Связи между пунктами и зеркальные расхождения</h2>' +
            '<p class="card-sub">Паттерны-профили из сочетания оценок и сравнение пунктов стажёра и наставника, которые измеряют одно и то же</p>' +
          '</div>' +
        '</div>' +
        '<h3 class="sub-title">Выявленные паттерны</h3>' +
        (patterns.length
          ? '<div class="pt-grid">' + patterns.map(buildPatternCard).join('') + '</div>'
          : '<div class="ep-empty"><span class="tl-dot tl-green"></span>Выраженных паттернов нет — оценки по пунктам не образуют тревожных или особых сочетаний.</div>') +
        (gaps.length
          ? '<h3 class="sub-title" style="margin-top:20px">Зеркальные расхождения стажёр ↔ наставник</h3>' +
            buildMirrorTable(gaps, labels, mIdx) +
            '<p class="mg-foot">Разрыв — модуль разности оценок. Красным отмечен разрыв не ниже порога (обычно 2 балла, для командного взаимодействия — 1); рамкой — максимальный разрыв по строке.</p>'
          : '') +
        slNote +
      '</section>'
    );
  }

  function redButtonAlerts(a) {
    return a.item_analysis?.red_button_alerts || [];
  }

  function priorityBadgeHtml(alert) {
    const txt = String(alert.text || '').toLowerCase();
    const isGrowthReq = /развива|ответственн|самостоятельн|повышенной сложност|аналитическ|более сложн|подключать к|увеличивать самостоятельность|участвовать во встречах/.test(txt) &&
      !/не хватает|меша|нагрузк|перегруз|устал|сложност|проблем|задерж|редк|неясн|повторн|ждать|ждать ответа/.test(txt);
    if (isGrowthReq) {
      return '<span class="pill priority-badge pill-blue" title="Конструктивный запрос на расширение задач">Запрос на развитие</span>';
    }
    return '<span class="pill priority-badge ' + (alert.active ? 'pill-risk' : 'pill-watch') + '" title="' +
      (alert.active ? 'Актуальный ответ во 2-м вопросе' : 'Ответ из предыдущего периода') + '">Приоритет 2-го вопроса</span>';
  }

  function buildEvidenceCard(a) {
    const ev = a.evidence_basis || {};
    const indicators = ev.indicators || [];
    const alerts = redButtonAlerts(a).slice().sort((x, y) => Number(y.active) - Number(x.active) || y.month_index - x.month_index);
    const quotes = (ev.quotes || []).filter(q => !alerts.some(alert =>
      q.role === alert.role && q.month === alert.label && q.text === alert.text
    ));
    const actions = ev.actions || [];
    if (!indicators.length && !quotes.length && !alerts.length && !ev.summary && !actions.length) return '';
    return (
      '<section class="card card-pad" id="sec-evidence">' +
        '<div class="card-head">' +
          '<div>' +
            '<h2 class="card-title">На основании чего сделан вывод AI</h2>' +
            '<p class="card-sub">Прозрачная цепочка: показатели → подтверждённые цитаты → резюме и шаги для HR. Каждая цитата дословно найдена в анкете.</p>' +
          '</div>' +
          '<span class="pill pill-blue">проверяемый вывод</span>' +
        '</div>' +
        '<div class="ev-grid">' +
          '<div class="ev-col">' +
            '<div class="ev-head"><span class="ev-num">1</span>Показатели</div>' +
            (indicators.length ? '<ul class="ev-list">' + indicators.map(t => '<li>' + esc(t) + '</li>').join('') + '</ul>' : '<p class="ev-empty">Показателей, влияющих на вывод, нет.</p>') +
          '</div>' +
          '<div class="ev-col">' +
            '<div class="ev-head"><span class="ev-num">2</span>Подтверждённые цитаты</div>' +
            alerts.map(alert =>
              '<blockquote class="q-line priority-quote"><span class="q-who">' + esc(ROLE_LABEL[alert.role] || alert.role) + ' · ' + esc(alert.label) + '</span>' +
                '<div class="priority-line">' + priorityBadgeHtml(alert) + '<span>' + (alert.active ? 'Актуально' : 'В истории') + '</span></div>' +
                '<div class="tf-q">' + esc(alert.question) + '</div>«' + esc(alert.text) + '»</blockquote>'
            ).join('') +
            (quotes.length
              ? quotes.map(q =>
                  '<blockquote class="q-line"><span class="q-who">' + esc(ROLE_LABEL[q.role] || q.role || '') + (q.month ? ' · ' + esc(q.month) : '') + '</span>«' + esc(q.text) + '»' +
                    (q.verified ? '<span class="q-ok" title="Цитата дословно найдена в анкете">✓ из анкеты</span>' : '') + '</blockquote>'
                ).join('')
              : alerts.length ? '' : '<p class="ev-empty">Цитат, подтверждающих вывод, нет.</p>') +
          '</div>' +
          '<div class="ev-col ev-col-sum">' +
            '<div class="ev-head"><span class="ev-num">3</span>Резюме и шаги HR</div>' +
            (ev.summary ? '<p class="ev-summary">' + esc(ev.summary) + '</p>' : '') +
            (actions.length ? '<ol class="ev-actions">' + actions.map(t => '<li>' + esc(t) + '</li>').join('') + '</ol>' : '') +
          '</div>' +
        '</div>' +
      '</section>'
    );
  }

  // Ответ в диалоге: если пришли два отдельных открытых вопроса — показываем оба с приглушёнными подписями
  function bubbleBody(entry, emptyText, alert) {
    const fields = Object.entries(entry?.text_fields || {}).filter(([, v]) => v != null && String(v).trim());
    const fieldHtml = ([question, answer], priority) =>
      '<div class="tf-block"><div class="tf-q">' + esc(question) + (priority ? priorityBadgeHtml(priority) : '') +
      '</div><p class="bubble-text">«' + esc(answer) + '»</p></div>';
    if (fields.length) {
      const second = alert?.role === 'mentor' ? /ситуаци[а-яё]*\s+для\s+внимания/i : /меша/i;
      let priorityIndex = alert ? fields.findIndex(([question]) => second.test(question)) : -1;
      if (alert && priorityIndex < 0 && fields.length > 1) priorityIndex = 1;
      return fields.map((field, i) => fieldHtml(field, i === priorityIndex ? alert : null)).join('') +
        (alert && priorityIndex < 0 ? fieldHtml([alert.question, alert.text], alert) : '');
    }

    const t = entry && (entry.t_scrubbed || entry.t);
    if (alert) {
      const header = alert.role === 'mentor' ? /сложности\s*\/\s*ситуации\s+для\s+внимания\s*:\s*/i : /что\s+мешает\s+работать\s+и\s+развиваться\s*:\s*/i;
      const raw = String(t || '');
      const split = header.exec(raw);
      const lines = raw.split(/\r?\n/);
      if (split || lines.length > 1) {
        const first = split ? raw.slice(0, split.index).trim() : lines.shift().trim();
        const second = split ? raw.slice(split.index + split[0].length).trim() : lines.shift().trim();
        const tail = split ? '' : lines.join('\n').trim();
        return (first ? '<p class="bubble-text">«' + esc(first) + '»</p>' : '') +
          fieldHtml([alert.question, second || alert.text], alert) +
          (tail ? '<p class="bubble-text">«' + esc(tail) + '»</p>' : '');
      }
      return fieldHtml([alert.question, raw || alert.text], alert);
    }
    return '<p class="bubble-text">«' + esc(t || emptyText) + '»</p>';
  }

  function renderSubscoresLine(sub) {
    if (!sub) return '';
    return (
      '<div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:10px;padding-top:8px;border-top:1px solid var(--line);font-size:11.5px;color:var(--ink-3)">' +
        '<span>Задачи <strong>' + fmtNum(sub.tasks) + '</strong></span>' +
        '<span>Обратная связь <strong>' + fmtNum(sub.feedback) + '</strong></span>' +
        '<span>Команда <strong>' + fmtNum(sub.team) + '</strong></span>' +
      '</div>'
    );
  }

  function renderParamRow(pr) {
    const statusKey = (pr.status === 'risk' || pr.status === 'watch') ? pr.status : 'ok';
    const badge = statusKey === 'risk'
      ? { short: 'Риск', pill: 'pill-risk' }
      : (statusKey === 'watch' ? { short: 'Внимание', pill: 'pill-watch' } : { short: 'Норма', pill: 'pill-neutral' });
    const layerTag = pr.layer === 'llm' ? 'текст' : 'динамика';
    return (
      '<div class="param-row is-' + statusKey + '">' +
        '<div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px;margin-bottom:4px">' +
          '<div style="display:flex;align-items:center;gap:7px;min-width:0">' +
            '<span class="sig-code">' + esc(pr.id) + '</span>' +
            '<strong style="font-size:13px;line-height:1.3">' + esc(pr.title) + '</strong>' +
          '</div>' +
          '<span class="pill ' + badge.pill + '" style="flex-shrink:0">' + esc(badge.short) + '</span>' +
        '</div>' +
        '<div style="font-size:12.5px;color:var(--ink);font-weight:500;line-height:1.4">' + esc(pr.value_text || pr.summary) + '</div>' +
        (pr.summary && pr.value_text && pr.summary !== pr.value_text
          ? '<div style="font-size:12px;color:var(--ink-3);margin-top:2px;line-height:1.38">' + esc(pr.summary) + ' · <span style="opacity:.85">' + layerTag + '</span></div>'
          : '') +
        (pr.quote ? '<div style="margin-top:6px;font-size:12px;color:var(--ink-2);font-style:italic;border-left:2px solid var(--blue-line);padding-left:8px;line-height:1.4">«' + esc(pr.quote) + '»</div>' : '') +
      '</div>'
    );
  }

  function buildPairTimelineSvg(months, activeIdx) {
    const W = 680, H = 196;
    const padL = 36, padR = 24, padT = 18, padB = 30;
    const innerW = W - padL - padR;
    const innerH = H - padT - padB;
    const xAt = i => padL + (i / Math.max(1, months.length - 1)) * innerW;
    const yAt = s => padT + innerH - ((Math.max(1, Math.min(5, s)) - 1) / 4) * innerH;

    const iPts = [], mPts = [];
    months.forEach((m, i) => {
      if (m.i && m.i.s != null) iPts.push({ i, pt: [xAt(i), yAt(m.i.s)], s: m.i.s });
      if (m.m && m.m.s != null) mPts.push({ i, pt: [xAt(i), yAt(m.m.s)], s: m.m.s });
    });

    const grid = [2, 3, 4, 5].map(v => {
      const y = yAt(v);
      return (
        '<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + y.toFixed(1) + '" stroke="rgba(18,24,38,0.07)"/>' +
        '<text x="' + (padL - 8) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="end" fill="#7A8396" font-size="11">' + v + '</text>'
      );
    }).join('');

    const ax = xAt(activeIdx);
    const cols = months.map((m, i) => {
      const cx = xAt(i);
      const cw = innerW / Math.max(1, months.length);
      return '<rect data-dm="' + i + '" x="' + (cx - cw / 2).toFixed(1) + '" y="' + padT + '" width="' + cw.toFixed(1) + '" height="' + innerH + '" fill="transparent" style="cursor:pointer"/>';
    }).join('');

    return (
      '<svg viewBox="0 0 ' + W + ' ' + H + '" style="width:100%;height:auto;display:block">' +
        grid +
        '<rect x="' + (ax - 22).toFixed(1) + '" y="' + padT + '" width="44" height="' + innerH + '" rx="8" fill="rgba(0,138,224,0.08)"/>' +
        (mPts.length > 1 ? '<path d="' + smoothPath(mPts.map(x => x.pt)) + '" fill="none" stroke="#8C96A8" stroke-width="2" stroke-dasharray="5 4"/>' : '') +
        (iPts.length > 1 ? '<path class="anim-line" d="' + smoothPath(iPts.map(x => x.pt)) + '" fill="none" stroke="#008AE0" stroke-width="2.8" stroke-linecap="round"/>' : '') +
        mPts.map(x =>
          '<circle cx="' + x.pt[0].toFixed(1) + '" cy="' + x.pt[1].toFixed(1) + '" r="' + (x.i === activeIdx ? '5.5' : '3.8') + '" fill="#FFFFFF" stroke="#7A8396" stroke-width="2"/>'
        ).join('') +
        iPts.map(x =>
          '<circle cx="' + x.pt[0].toFixed(1) + '" cy="' + x.pt[1].toFixed(1) + '" r="' + (x.i === activeIdx ? '6.5' : '4.5') + '" fill="' + (x.i === activeIdx ? '#008AE0' : '#FFFFFF') + '" stroke="#008AE0" stroke-width="2.4"/>'
        ).join('') +
        months.map((m, i) =>
          '<text x="' + xAt(i).toFixed(1) + '" y="' + (H - 8) + '" text-anchor="middle" fill="' + (i === activeIdx ? '#008AE0' : '#7A8396') + '" font-size="11.5" font-weight="' + (i === activeIdx ? '700' : '500') + '">' + esc(m.month_label) + '</text>'
        ).join('') +
        cols +
      '</svg>'
    );
  }

  function buildDetailActionsCard(p, a) {
    const tab = STATE.detailActionTab || 'meeting';
    const qs = (a.hr_questions && a.hr_questions.length)
      ? a.hr_questions
      : [
          'Как сейчас распределяется нагрузка в течение недели и что забирает больше всего сил?',
          'Достаточно ли регулярных сверок с наставником, чтобы понимать ожидания по задачам?'
        ];
    const meetings = p.meetings || [];
    const surveys = p.surveys || [];
    const notes = p.notes || [];

    let body = '';
    if (tab === 'meeting') {
      body =
        '<div style="display:grid;grid-template-columns:1fr 1fr auto;gap:8px;align-items:center">' +
          '<input type="date" class="input" id="act-meet-date" value="2026-11-27">' +
          '<select class="select" id="act-meet-fmt">' +
            '<option value="intern">1-на-1 со стажёром</option>' +
            '<option value="both">Совместно с наставником</option>' +
          '</select>' +
          '<button type="button" class="btn btn-primary btn-sm" id="btn-act-meet">Назначить</button>' +
        '</div>' +
        '<input type="text" class="input" id="act-meet-agenda" style="margin-top:8px" placeholder="Повестка встречи (необязательно)…" value="' + esc(a.hr_action || '') + '">';
    } else if (tab === 'survey') {
      body =
        '<div style="font-size:12px;color:var(--ink-3);margin-bottom:6px">Короткий дополнительный тест-опрос для ' + esc(p.id) + ' (2 вопроса):</div>' +
        qs.map((q, i) => '<div class="q-item" style="margin-bottom:6px;padding:8px 10px;font-size:12.5px"><span class="q-num">' + (i + 1) + '</span><span>' + esc(q) + '</span></div>').join('') +
        '<div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap">' +
          '<button type="button" class="btn btn-primary btn-sm" id="btn-act-survey">Отправить уточняющий опрос</button>' +
          '<button type="button" class="btn btn-soft btn-sm" id="btn-act-copyq">Скопировать вопросы</button>' +
        '</div>';
    } else {
      body =
        '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px">' +
          '<button type="button" class="fpill" data-quick-note="Рассмотреть смену наставника (' + esc(p.mentorId || 'наставник') + ')">Смена наставника</button>' +
          '<button type="button" class="fpill" data-quick-note="Провести сверку нагрузки и приоритетов с руководителем">Разгрузить задачи</button>' +
          '<button type="button" class="fpill" data-quick-note="Подготовить перевод в штат и оффер">Перевод на оффер</button>' +
        '</div>' +
        '<div style="display:flex;gap:8px">' +
          '<input type="text" class="input" id="act-note-text" placeholder="Зафиксировать решение или заметку HR…">' +
          '<button type="button" class="btn btn-primary btn-sm" id="btn-act-note">Сохранить</button>' +
        '</div>';
    }

    const historyItems = [
      ...meetings.slice(0, 2).map(m => '<div style="padding:7px 10px;border-radius:var(--r-sm);background:var(--sage-soft);color:var(--sage);font-size:12px">✓ Встреча ' + esc(m.date) + (m.withMentor ? ' · с наставником' : ' · 1-на-1') + (m.agenda ? ' — ' + esc(m.agenda) : '') + '</div>'),
      ...surveys.slice(0, 2).map(sv => '<div style="padding:7px 10px;border-radius:var(--r-sm);background:var(--blue-soft);color:#14448A;font-size:12px">✉ Отправлен уточняющий опрос (' + ((sv.qs && sv.qs.length) || 2) + ' вопр.)</div>'),
      ...notes.slice(0, 2).map(nt => '<div style="padding:7px 10px;border-radius:var(--r-sm);background:var(--surface-warm);border:1px solid var(--line);color:var(--ink-2);font-size:12px">• ' + esc(nt.text) + '</div>')
    ];

    return (
      '<section class="card card-pad">' +
        '<div class="card-head" style="margin-bottom:10px">' +
          '<div>' +
            '<h3 class="card-title">Действия HR по паре</h3>' +
            '<p class="card-sub">Опциональные шаги после проверки сигналов — сохраняются в карточке</p>' +
          '</div>' +
        '</div>' +
        '<div class="seg" style="margin-bottom:12px">' +
          '<button type="button" class="seg-btn ' + (tab === 'meeting' ? 'is-active' : '') + '" data-atab="meeting">Встреча 1-на-1</button>' +
          '<button type="button" class="seg-btn ' + (tab === 'survey' ? 'is-active' : '') + '" data-atab="survey">Новый опрос</button>' +
          '<button type="button" class="seg-btn ' + (tab === 'decision' ? 'is-active' : '') + '" data-atab="decision">Смена наставника / решение</button>' +
        '</div>' +
        body +
        (historyItems.length
          ? '<div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--line);display:flex;flex-direction:column;gap:6px">' + historyItems.join('') + '</div>'
          : '') +
      '</section>'
    );
  }

  function bindDetailEvents(p, prevP, nextP) {
    const backBtn = document.getElementById('btn-back-pairs');
    if (backBtn) backBtn.addEventListener('click', () => go(STATE.prevView || 'pairs'));
    if (prevP) document.getElementById('btn-prev-pair').addEventListener('click', () => go('detail', { pairId: prevP.id }));
    if (nextP) document.getElementById('btn-next-pair').addEventListener('click', () => go('detail', { pairId: nextP.id }));

    const reBtn = document.getElementById('btn-reanalyze-pair');
    if (reBtn) {
      reBtn.addEventListener('click', async () => {
        if (STATE.reanalyzing || !API.live) return;
        STATE.reanalyzing = true;
        renderDetail();
        try {
          const updated = await apiMutate('POST', '/api/pairs/' + encodeURIComponent(p.id) + '/reanalyze', {});
          const list = curPairs();
          const idx = list.findIndex(x => x.id === p.id);
          if (idx >= 0 && updated) list[idx] = updated;
          showToast('Пара ' + p.id + ' пересчитана (' + (updated && updated.analysis ? updated.analysis.model_name : 'готово') + ')');
        } catch (err) {
          showToast('Ошибка пересчёта: ' + err.message);
        } finally {
          STATE.reanalyzing = false;
          renderDetail();
        }
      });
    }

    appEl.querySelectorAll('[data-dm]').forEach(el => {
      el.addEventListener('click', () => {
        STATE.detailMonth = parseInt(el.dataset.dm, 10) || 0;
        rerenderKeepScroll(renderDetail);
      });
    });

    appEl.querySelectorAll('[data-atab]').forEach(btn => {
      btn.addEventListener('click', () => {
        STATE.detailActionTab = btn.dataset.atab;
        renderDetail();
      });
    });

    const syncUpdatedPair = updated => {
      if (!updated) return;
      const list = curPairs();
      const idx = list.findIndex(x => x.id === p.id);
      if (idx >= 0) list[idx] = updated;
    };

    const meetBtn = document.getElementById('btn-act-meet');
    if (meetBtn) {
      meetBtn.addEventListener('click', async () => {
        const date = (document.getElementById('act-meet-date') && document.getElementById('act-meet-date').value) || '2026-11-27';
        const withMentor = (document.getElementById('act-meet-fmt') && document.getElementById('act-meet-fmt').value) === 'both';
        const agenda = (document.getElementById('act-meet-agenda') && document.getElementById('act-meet-agenda').value.trim()) || '';
        if (API.live) {
          try {
            const updated = await apiMutate('POST', '/api/pairs/' + encodeURIComponent(p.id) + '/meetings', {
              date, time: '11:00', dur: 30, withMentor, agenda
            });
            syncUpdatedPair(updated);
            showToast('Встреча для ' + p.id + ' запланирована на ' + date);
            renderDetail();
          } catch (err) { showToast('Ошибка сохранения: ' + err.message); }
        } else {
          p.meetings = p.meetings || [];
          p.meetings.unshift({ date, withMentor, agenda });
          showToast('Встреча для ' + p.id + ' запланирована на ' + date);
          renderDetail();
        }
      });
    }

    const surveyBtn = document.getElementById('btn-act-survey');
    if (surveyBtn) {
      surveyBtn.addEventListener('click', async () => {
        const qs = (p.analysis && p.analysis.hr_questions && p.analysis.hr_questions.length)
          ? p.analysis.hr_questions
          : ['Как сейчас распределяется нагрузка в течение недели?', 'Достаточно ли обратной связи от наставника?'];
        if (API.live) {
          try {
            const updated = await apiMutate('POST', '/api/pairs/' + encodeURIComponent(p.id) + '/surveys', { qs, group: 'custom' });
            syncUpdatedPair(updated);
            showToast('Уточняющий опрос отправлен для ' + p.id);
            renderDetail();
          } catch (err) { showToast('Ошибка отправки: ' + err.message); }
        } else {
          p.surveys = p.surveys || [];
          p.surveys.unshift({ qs, status: 'sent' });
          showToast('Уточняющий опрос отправлен для ' + p.id);
          renderDetail();
        }
      });
    }

    const copyQBtn = document.getElementById('btn-act-copyq');
    if (copyQBtn) {
      copyQBtn.addEventListener('click', () => {
        const qs = (p.analysis && p.analysis.hr_questions && p.analysis.hr_questions.length)
          ? p.analysis.hr_questions
          : ['Как сейчас распределяется нагрузка в течение недели?', 'Достаточно ли обратной связи от наставника?'];
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(qs.map((q, i) => (i + 1) + '. ' + q).join('\n')).catch(() => {});
        }
        showToast('Вопросы скопированы');
      });
    }

    appEl.querySelectorAll('[data-quick-note]').forEach(btn => {
      btn.addEventListener('click', () => {
        const inp = document.getElementById('act-note-text');
        if (inp) { inp.value = btn.dataset.quickNote; inp.focus(); }
      });
    });

    const noteBtn = document.getElementById('btn-act-note');
    if (noteBtn) {
      noteBtn.addEventListener('click', async () => {
        const inp = document.getElementById('act-note-text');
        const text = (inp && inp.value || '').trim();
        if (!text) { showToast('Напишите решение или выберите быструю кнопку выше'); return; }
        if (API.live) {
          try {
            const updated = await apiMutate('POST', '/api/pairs/' + encodeURIComponent(p.id) + '/notes', { text });
            syncUpdatedPair(updated);
            showToast('Решение сохранено в досье ' + p.id);
            renderDetail();
          } catch (err) { showToast('Ошибка сохранения: ' + err.message); }
        } else {
          p.notes = p.notes || [];
          p.notes.unshift({ text });
          showToast('Решение сохранено в досье ' + p.id);
          renderDetail();
        }
      });
    }

    const toggleTech = document.getElementById('btn-toggle-tech');
    if (toggleTech) {
      toggleTech.addEventListener('click', () => {
        STATE.techOpen = !STATE.techOpen;
        renderDetail();
      });
    }
  }

  // ---------- 5. АНКЕТЫ (EXCEL + АВТОСБОР ПО ССЫЛКЕ + WORD + ТЕСТ ОДНОЙ ФРАЗЫ В СПОЙЛЕРЕ) ----------
  // Образец выгрузки для следующей контрольной точки «Месяц 7».
  // Часть анкет намеренно не сдана — в матрице опросов видны все четыре статуса.
  const INTERN_ITEMS = [
    'Понятность задач', 'Поддержка и обратная связь наставника', 'Комфортность нагрузки', 'Интерес к задачам',
    'Профессиональное развитие', 'Взаимодействие с командой', 'Общая удовлетворенность стажировкой'
  ];
  const MENTOR_ITEMS = [
    'Понимание задач и ожиданий', 'Качество выполнения задач', 'Самостоятельность',
    'Соблюдение сроков и организация работы', 'Вовлеченность и инициативность', 'Взаимодействие с наставником и командой'
  ];
  const INTERN_TEXT_Q = ['Сложности за период', 'Что мешает работать и развиваться'];
  const MENTOR_TEXT_Q = ['Комментарий о работе за период', 'Сложности / ситуации для внимания'];

  function buildSampleCsvFiles() {
    const internsCsv = [
      ['pair_id', 'mentor_id', 'dept', 'month_label'].concat(INTERN_ITEMS, INTERN_TEXT_Q).join(','),
      'ST-01,MN-01,Технический блок,Месяц 7,5,5,4,5,5,5,5,"Сложностей нет, все задачи понятны.","Ничего не мешает, хочу больше ответственности."',
      'ST-02,MN-02,Коммерческий блок,Месяц 7,4,4,2,5,5,4,4,"Нагрузка выросла из-за нескольких клиентских проектов.","Мешает нехватка времени на обучение."'
    ].join('\n');
    const mentorsCsv = [
      ['pair_id', 'mentor_id', 'dept', 'month_label'].concat(MENTOR_ITEMS, MENTOR_TEXT_Q).join(','),
      'ST-01,MN-01,Технический блок,Месяц 7,5,5,5,5,5,5,"Работает уверенно и самостоятельно.","Нет."',
      'ST-04,MN-04,HR-блок,Месяц 7,4,5,4,4,5,5,"Стабильное качество работы.","Нет."'
    ].join('\n');
    return {
      intern: new File(['﻿' + internsCsv], 'MGTS_Interns_Month7.csv', { type: 'text/csv;charset=utf-8' }),
      mentor: new File(['﻿' + mentorsCsv], 'MGTS_Mentors_Month7.csv', { type: 'text/csv;charset=utf-8' })
    };
  }

  const SIM_PRESETS = [
    {
      label: 'Перегрузка (нагрузка = 2)',
      intern: [5, 5, 2, 5, 5, 5, 4], mentor: [5, 5, 5, 4, 5, 5],
      t1: 'Нагрузка была слишком высокой из-за нескольких проектов одновременно.',
      t2: 'Основная сложность — высокая нагрузка; по задачам и взаимодействию проблем нет.'
    },
    {
      label: 'Мало обратной связи',
      intern: [2, 2, 4, 5, 5, 3, 3], mentor: [4, 4, 2, 3, 5, 3],
      t1: 'Некоторые задачи задерживаются, потому что долго жду уточнений.',
      t2: 'Не хватает регулярной обратной связи от наставника.'
    },
    {
      label: 'Сильный рост',
      intern: [5, 5, 5, 5, 5, 5, 5], mentor: [5, 5, 5, 5, 5, 5],
      t1: 'Самостоятельно закрыл задачу для продакшена, наставник дал подробный разбор.',
      t2: 'Хотелось бы больше аналитических задач и ответственности.'
    }
  ];

  function simContext() {
    const pairs = curPairs();
    const ids = pairs.map(p => p.id);
    const finale = pairs.some(p => /^СТ-/.test(p.id));
    let newId = null;
    if (finale && pairs.length <= 10) {
      const nums = ids.map(id => parseInt((/(\d+)/.exec(id) || [])[1], 10)).filter(n => !Number.isNaN(n));
      const next = (nums.length ? Math.max(...nums) : 0) + 1;
      newId = 'СТ-' + String(next).padStart(3, '0');
    }
    if (!STATE.simPairId || (!ids.includes(STATE.simPairId) && STATE.simPairId !== newId)) STATE.simPairId = ids[0] || newId || '';
    const pair = pairs.find(p => p.id === STATE.simPairId) || null;
    const monthsCount = pair && pair.months ? pair.months.length : 0;
    const monthLabels = [];
    for (let i = 1; i <= Math.max(monthsCount + 1, 1); i++) monthLabels.push('Месяц ' + i);
    const defMonth = 'Месяц ' + (monthsCount + 1);
    const month = (STATE.simMonth && monthLabels.includes(STATE.simMonth)) ? STATE.simMonth : defMonth;
    return { pairs, ids, newId, pair, monthLabels, month };
  }

  function simScaleRow(items, scores, group) {
    return items.map((label, idx) =>
      '<div class="sim-item' + (idx === 6 && group === 'i' ? ' is-main' : '') + '">' +
        '<span class="sim-item-lbl">' + esc(label) + '</span>' +
        '<span class="sim-dots" role="group" aria-label="' + esc(label) + '">' +
          [1, 2, 3, 4, 5].map(v =>
            '<button type="button" class="sim-dot ' + hmClass(v) + (scores[idx] === v ? ' is-on' : '') + '" data-sitem="' + idx + '" data-sval="' + v + '" aria-pressed="' + (scores[idx] === v) + '">' + v + '</button>'
          ).join('') +
        '</span>' +
      '</div>'
    ).join('');
  }

  // Блок 1-клик создания пары постоянных ссылок (стажёр + наставник) и генератор Google Форм
  const INVITE_DEPTS = ['Технический блок', 'Коммерческий блок', 'Административный блок', 'HR-блок', 'IT'];

  function suggestNextPairIds() {
    const allIds = curPairs().map(p => p.id).concat((STATE.inviteGenerated || []).map(x => x.intern));
    const nums = allIds.map(id => parseInt((/(\d+)/.exec(id) || [])[1], 10)).filter(n => !Number.isNaN(n));
    const next = (nums.length && curPairs().length <= 15 ? Math.max(...nums) : 5) + 1;
    const pad = String(next).padStart(3, '0');
    return { intern: 'СТ-' + pad, mentor: 'Н-' + pad };
  }

  function buildPairedFormUrls(item) {
    const origin = serverOrigin();
    const q = new URLSearchParams();
    q.set('pair', item.intern);
    q.set('mentor', item.mentor);
    if (item.dept) q.set('dept', item.dept);
    const qs = '?' + q.toString();
    const prettyQs = '?pair=' + item.intern + '&mentor=' + item.mentor + (item.dept ? '&dept=' + item.dept : '');
    return {
      intern: origin + '/form/intern' + qs,
      mentor: origin + '/form/mentor' + qs,
      internPretty: origin + '/form/intern' + prettyQs,
      mentorPretty: origin + '/form/mentor' + prettyQs
    };
  }

  function formLinksBlock() {
    const origin = serverOrigin();
    const rowCss = 'display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px 12px;border:1px solid var(--line);border-radius:var(--r-md);background:var(--bg-soft,#F6F9FC)';
    const created = STATE.inviteGenerated || [];
    const latest = created.length ? created[0] : null;
    const nextPreview = suggestNextPairIds();

    let linksHtml = '';
    if (latest) {
      const urls = buildPairedFormUrls(latest);
      const rows = [
        ['intern', 'Постоянная ссылка для стажёра (' + latest.intern + ')', urls.intern, urls.internPretty],
        ['mentor', 'Постоянная ссылка для наставника (' + latest.mentor + ')', urls.mentor, urls.mentorPretty]
      ];
      linksHtml =
        '<div style="margin-bottom:10px;padding:10px 12px;border-radius:var(--r-md);background:var(--blue-soft);border:1px solid var(--blue-line);font-size:12.5px;color:#0B4F8A;line-height:1.45">' +
          '<strong>Создана пара ' + esc(latest.intern) + ' ↔ ' + esc(latest.mentor) + ' · ' + esc(latest.dept) + '</strong><br>' +
          'Отправьте ссылки стажёру и наставнику один раз — раз в месяц они открывают ту же ссылку, а форма сама подставляет следующий контрольный месяц (Месяц 1 → 6) и склеивает ответы в одно досье.' +
        '</div>' +
        '<div style="display:flex;flex-direction:column;gap:8px;margin-bottom:10px">' +
          rows.map(([k, title, url, pretty]) =>
            '<div style="' + rowCss + '">' +
              '<div style="flex:1 1 220px;min-width:0"><div style="font-weight:600;font-size:13px">' + esc(title) + '</div>' +
                '<div style="font-family:var(--mono);font-size:11.5px;color:var(--ink-3);overflow-wrap:anywhere">' + esc(pretty) + '</div></div>' +
              '<a class="btn btn-sm btn-primary" style="text-decoration:none" href="' + esc(url) + '" target="_blank" rel="noopener" data-form-open="' + k + '">Открыть ↗</a>' +
              '<button type="button" class="btn btn-sm" data-copy-form="' + esc(url) + '">Копировать</button>' +
            '</div>'
          ).join('') +
        '</div>';
    }

    return '<div class="form-links" style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">' +
      '<div style="font-weight:700;font-size:14px;margin-bottom:2px">Создать постоянные ссылки для новой пары</div>' +
      '<p class="card-sub" style="margin:0 0 10px">Выберите отдел и нажмите одну кнопку — система выдаст постоянную пару ссылок (стажёр + наставник) на все 6 месяцев стажировки.</p>' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px">' +
        '<select class="select" id="inv-dept" aria-label="Отдел для новой пары" style="flex:1 1 180px;height:36px">' +
          INVITE_DEPTS.map(d => '<option value="' + esc(d) + '"' + (d === STATE.inviteDept ? ' selected' : '') + '>' + esc(d) + '</option>').join('') +
        '</select>' +
        '<button type="button" class="btn btn-primary" id="btn-create-pair-links">Создать пару ' + esc(nextPreview.intern) + ' ↔ ' + esc(nextPreview.mentor) + '</button>' +
      '</div>' +
      linksHtml +
      '<div style="' + rowCss + '">' +
        '<div style="flex:1 1 220px;min-width:0"><div style="font-weight:600;font-size:13px">Внешние Google Формы (1-клик генератор)</div>' +
          '<div style="font-size:12px;color:var(--ink-3)">Скрипт с уже прописанным адресом этого сервера — для создания зеркальных Google Форм в 1 клик.</div></div>' +
        '<a class="btn btn-sm" style="text-decoration:none" href="' + esc(origin + '/api/integrations/google-script') + '" download="mgts_create_google_forms.gs">Скачать скрипт Apps Script (.gs)</a>' +
      '</div>' +
    '</div>';
  }

  function renderForms() {
    if (STATE.view !== 'forms') return;
    const sc = simContext();
    const pairs = sc.pairs;
    const dsSource = (curBundle().dashboard && curBundle().dashboard.dataset_source) || 'seed';
    const hasFiles = !!(STATE.excelInternFile || STATE.excelMentorFile || STATE.excelFile);
    const chosenNames = [
      STATE.excelInternFile ? ('Стажёры: ' + STATE.excelInternFile.name) : '',
      STATE.excelMentorFile ? ('Наставники: ' + STATE.excelMentorFile.name) : '',
      (!STATE.excelInternFile && !STATE.excelMentorFile && STATE.excelFile) ? STATE.excelFile.name : ''
    ].filter(Boolean).join(' · ');

    const isIntern = STATE.simRole === 'i';
    const items = isIntern ? INTERN_ITEMS : MENTOR_ITEMS;
    const scores = isIntern ? STATE.simInternScores : STATE.simMentorScores;
    const textQ = isIntern ? INTERN_TEXT_Q : MENTOR_TEXT_Q;
    const meanScore = scores.length ? scores.reduce((x, y) => x + y, 0) / scores.length : 0;
    const pairOptions = pairs.slice(0, 30).map(p => '<option value="' + esc(p.id) + '"' + (p.id === STATE.simPairId ? ' selected' : '') + '>' + esc(p.id + ' · ' + p.dept) + '</option>').join('') +
      (sc.newId ? '<option value="' + esc(sc.newId) + '"' + (sc.newId === STATE.simPairId ? ' selected' : '') + '>' + esc(sc.newId) + ' · новая пара</option>' : '');

    const stepLabels = [
      '1. Приём анкеты и очистка текста от персональных данных',
      '2. Сравнение пунктов с предыдущими точками и ответами наставника',
      '3. Обновление светофора, матрицы и вывода AI в досье'
    ];
    const live = API.mode === 'live';

    appEl.innerHTML =
      '<div class="wrap view-enter">' +
        '<div style="display:flex;align-items:flex-end;justify-content:space-between;gap:12px;margin-bottom:16px;flex-wrap:wrap">' +
          '<div>' +
            '<h1 style="margin:0 0 4px;font-size:22px;font-weight:700;letter-spacing:-0.02em">Загрузка анкет</h1>' +
            '<p style="margin:0;color:var(--ink-2)">Загрузите выгрузку Excel или подключите автосбор по ссылке — пары появятся и пересчитаются автоматически</p>' +
          '</div>' +
          (live
            ? '<div class="seg" role="group" aria-label="Набор данных">' +
                '<button type="button" class="seg-btn' + (scaleModeNow() === 'finale5' ? ' is-active' : '') + '" data-scale-go="finale5" id="btn-preset-finale5">Демо 5 пар</button>' +
                '<button type="button" class="seg-btn' + (scaleModeNow() === 'demo100' ? ' is-active' : '') + '" data-scale-go="demo100" id="btn-preset-demo100">Стресс-тест 100 пар</button>' +
              '</div>'
            : '') +
        '</div>' +

        '<div class="grid-2" style="margin-top:0">' +
          '<section class="card card-pad">' +
            '<div class="card-head">' +
              '<div><h2 class="card-title">Загрузка таблиц Excel (.xlsx / .csv)</h2><p class="card-sub">Контрольные точки вида «Месяц 1…N» или календарные месяцы, разные названия колонок</p></div>' +
            '</div>' +
            '<div class="dropzone" id="excel-drop">' +
              '<div style="font-weight:600;margin-bottom:4px">Шаг 1 · Выберите файлы выгрузки</div>' +
              '<div style="font-size:12.5px;color:var(--ink-3);margin-bottom:12px">Можно загрузить 1 файл стажёров или оба файла (стажёры + наставники)</div>' +
              '<div style="display:flex;justify-content:center;gap:8px;flex-wrap:wrap">' +
                '<label class="btn btn-sm btn-primary" style="cursor:pointer">Стажёры (.xlsx/.csv)<input type="file" id="excel-input" accept=".xlsx,.xls,.csv" multiple hidden></label>' +
                '<label class="btn btn-sm" style="cursor:pointer">Наставники (.xlsx/.csv)<input type="file" id="excel-mentor-input" accept=".xlsx,.xls,.csv" hidden></label>' +
              '</div>' +
              '<div style="margin-top:12px;display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--ink-2)">' +
                '<label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer">' +
                  '<input type="checkbox" id="chk-excel-replace"' + (STATE.excelReplace ? ' checked' : '') + '> Заменить текущий список пар (иначе добавить к существующим)' +
                '</label>' +
              '</div>' +
            '</div>' +

            (hasFiles
              ? '<div style="margin-top:12px;padding:12px 14px;border-radius:var(--r-md);background:var(--surface-warm);border:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">' +
                  '<div style="font-size:13px;min-width:0"><strong>Готово к разбору:</strong> ' + esc(chosenNames) + '</div>' +
                  '<button type="button" class="btn btn-sm btn-primary" id="btn-analyze-excel"' + (STATE.excelAnalyzing ? ' disabled' : '') + '>' +
                    (STATE.excelAnalyzing ? 'Анализируем анкеты…' : 'Проанализировать анкеты →') +
                  '</button>' +
                '</div>'
              : '') +

            (STATE.excelError
              ? '<div class="note-err" style="margin-top:10px"><strong>Загрузка не выполнена.</strong> ' + esc(STATE.excelError) +
                  ((STATE.excelWarnings || []).length > 1
                    ? '<ul class="note-list">' + STATE.excelWarnings.slice(0, 6).map(w => '<li>' + esc(w) + '</li>').join('') + '</ul>'
                    : '') +
                '</div>'
              : '') +

            (STATE.excelStep > 0
              ? '<div class="sim-steps" style="margin-top:10px">' +
                  ['Чтение листов, колонок и контрольных точек', 'Очистка текста от персональных данных и расчёт сигналов', 'Обновление разделов «Обзор», «Аналитика», «Пары» и «Рейтинг»'].map((lbl, idx) => {
                    const cls = STATE.excelStep > idx + 1 ? 'is-done' : (STATE.excelStep === idx + 1 ? 'is-active' : '');
                    const b = STATE.excelStep > idx + 1 ? '✓ Готово' : (STATE.excelStep === idx + 1 ? 'Идёт…' : 'Ожидает');
                    return '<div class="sim-step ' + cls + '"><span>' + esc(lbl) + '</span><strong>' + b + '</strong></div>';
                  }).join('') +
                '</div>'
              : '') +

            (STATE.excelDone
              ? '<div style="margin-top:12px;padding:12px 14px;border-radius:var(--r-md);background:var(--sage-soft);color:var(--sage);font-size:13px">' +
                  '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">' +
                    '<div><strong>✓ Загружено пар: ' + STATE.excelDone.loaded + '</strong> (' + esc(STATE.excelDone.addedIds.slice(0, 6).join(', ')) + (STATE.excelDone.addedIds.length > 6 ? '…' : '') + ')' +
                      (STATE.excelDone.detail ? ' · ' + esc(STATE.excelDone.detail) : '') +
                    '</div>' +
                    '<button type="button" class="btn btn-sm btn-primary" id="btn-open-imported">Открыть эти пары →</button>' +
                  '</div>' +
                  ((STATE.excelWarnings || []).length
                    ? '<div class="note-warn"><strong>Замечания при загрузке (' + STATE.excelWarnings.length + '):</strong><ul class="note-list">' + STATE.excelWarnings.slice(0, 8).map(w => '<li>' + esc(w) + '</li>').join('') + (STATE.excelWarnings.length > 8 ? '<li>…и ещё ' + (STATE.excelWarnings.length - 8) + '</li>' : '') + '</ul></div>'
                    : '') +
                '</div>'
              : '') +
          '</section>' +

          '<div style="display:flex;flex-direction:column;gap:16px">' +
            '<section class="card card-pad">' +
              '<h3 class="card-title" style="margin-bottom:4px">Автосбор из онлайн-анкеты</h3>' +
              '<p class="card-sub" style="margin-bottom:12px">Google Формы и Яндекс.Формы отправляют ответы на вебхук — дашборд обновляется сам, без ручной выгрузки</p>' +
              '<div style="display:flex;gap:8px">' +
                '<input type="text" class="input" readonly value="' + esc(webhookUrl()) + '" style="font-family:var(--mono);font-size:12.5px">' +
                '<button type="button" class="btn btn-sm" id="btn-copy-hook">Скопировать</button>' +
              '</div>' +
              '<p class="card-sub" style="margin-top:10px"><span class="live-dot-inline"></span>Каждые 4 секунды дашборд проверяет новую ревизию данных и перерисовывает открытый экран.</p>' +
              formLinksBlock() +
            '</section>' +

            '<section class="card card-pad">' +
              '<h3 class="card-title" style="margin-bottom:4px">Как работает импорт</h3>' +
              '<p style="margin:0 0 12px;font-size:13px;color:var(--ink-2);line-height:1.55">' +
                '1. Принимаем 1 общий файл или 2 отдельные выгрузки (стажёры + наставники).<br>' +
                '2. Распознаём контрольные точки, обезличиваем ФИО, телефоны и почту, пересчитываем светофор и показатели.<br>' +
                '3. Загруженные пары сразу появляются в разделах <strong>Обзор</strong>, <strong>Аналитика</strong>, <strong>Пары</strong> и <strong>Рейтинг</strong>.' +
              '</p>' +
              '<div style="padding-top:10px;border-top:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">' +
                '<span style="font-size:12px;color:var(--ink-3)">Есть бланк вопросов в Word?</span>' +
                '<label class="btn btn-sm" style="cursor:pointer">' + (STATE.docxBusy ? 'Читаем .docx…' : 'Загрузить бланк .docx') + '<input type="file" id="docx-input" accept=".docx" hidden></label>' +
              '</div>' +
              (STATE.docxDone
                ? '<div style="margin-top:8px;font-size:12.5px;color:var(--sage)">✓ Прочитан бланк <strong>' + esc(STATE.docxDone.filename) + '</strong> (' + (STATE.docxDone.questions_count || 0) + ' вопросов)</div>'
                : '') +
            '</section>' +
          '</div>' +
        '</div>' +

        '<section class="card card-pad" style="margin-top:16px">' +
          '<button type="button" id="btn-toggle-manual" style="width:100%;display:flex;align-items:center;justify-content:space-between;background:transparent;border:0;padding:0;text-align:left;cursor:pointer">' +
            '<div>' +
              '<div class="card-title" style="font-size:15px">Быстрый тест вебхука: отправить ответ формы вручную</div>' +
              '<div class="card-sub">Имитирует ответ из Google/Яндекс Формы: пара, контрольная точка, роль, 7 или 6 оценок и два открытых вопроса</div>' +
            '</div>' +
            '<span class="btn btn-sm">' + (STATE.manualTestOpen ? 'Свернуть ▲' : 'Открыть тест ▼') + '</span>' +
          '</button>' +

          (STATE.manualTestOpen
            ? '<div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">' +
                '<div class="sim-top">' +
                  '<div>' +
                    '<label class="sim-lbl">Пара</label>' +
                    '<select class="select" id="sim-pair" style="width:100%">' + pairOptions + '</select>' +
                  '</div>' +
                  '<div>' +
                    '<label class="sim-lbl">Контрольная точка</label>' +
                    '<select class="select" id="sim-month" style="width:100%">' +
                      sc.monthLabels.map(l => '<option value="' + esc(l) + '"' + (l === sc.month ? ' selected' : '') + '>' + esc(l) + '</option>').join('') +
                    '</select>' +
                  '</div>' +
                  '<div>' +
                    '<label class="sim-lbl">Кто заполняет</label>' +
                    '<div class="seg" style="width:100%">' +
                      '<button type="button" class="seg-btn ' + (isIntern ? 'is-active' : '') + '" data-srole="i" style="flex:1">Стажёр</button>' +
                      '<button type="button" class="seg-btn ' + (!isIntern ? 'is-active' : '') + '" data-srole="m" style="flex:1">Наставник</button>' +
                    '</div>' +
                  '</div>' +
                '</div>' +
                '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin:14px 0 6px;flex-wrap:wrap">' +
                  '<label class="sim-lbl" style="margin:0">' + (isIntern ? 'Пульс-опрос стажёра · 7 оценок (1–5)' : 'Оценка наставника · 6 оценок (1–5)') + ' <span style="color:var(--ink-3)">· среднее ' + fmtNum(meanScore, 2) + '</span></label>' +
                  '<div style="display:flex;gap:5px;flex-wrap:wrap">' +
                    SIM_PRESETS.map((pr, idx) => '<button type="button" class="fpill" style="height:24px;font-size:11.5px;padding:0 9px" data-preset="' + idx + '">' + esc(pr.label) + '</button>').join('') +
                  '</div>' +
                '</div>' +
                '<div class="sim-items">' + simScaleRow(items, scores, STATE.simRole) + '</div>' +
                '<div class="sim-texts">' +
                  '<div><label class="sim-lbl">' + esc(textQ[0]) + '</label><textarea class="textarea" id="sim-text">' + esc(STATE.simText) + '</textarea></div>' +
                  '<div><label class="sim-lbl">' + esc(textQ[1]) + '</label><textarea class="textarea" id="sim-text2">' + esc(STATE.simText2) + '</textarea></div>' +
                '</div>' +
                '<button type="button" class="btn btn-primary" id="btn-run-sim"' + (STATE.simRunning || !live ? ' disabled' : '') + '>' +
                  (STATE.simRunning ? 'Отправляем ответ…' : 'Отправить на вебхук и обновить досье') +
                '</button>' +
                (!live ? '<span style="margin-left:10px;font-size:12.5px;color:var(--ink-3)">Нужно подключение к серверу</span>' : '') +
                (STATE.simError
                  ? '<div class="note-err" style="margin-top:10px">' + esc(STATE.simError) + '</div>'
                  : '') +
                (STATE.simStep > 0
                  ? '<div class="sim-steps">' +
                      stepLabels.map((lbl, idx) => {
                        const st = STATE.simStep > idx + 1 ? 'is-done' : (STATE.simStep === idx + 1 ? 'is-active' : '');
                        const badge = STATE.simStep > idx + 1 ? '✓ Готово' : (STATE.simStep === idx + 1 ? 'Идёт…' : 'Ожидает');
                        return '<div class="sim-step ' + st + '"><span>' + esc(lbl) + '</span><strong>' + badge + '</strong></div>';
                      }).join('') +
                    '</div>'
                  : '') +
                (STATE.simResult
                  ? '<div style="margin-top:14px;padding:13px 15px;border-radius:var(--r-md);background:var(--blue-soft);border:1px solid var(--blue-line);display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">' +
                      '<div style="font-size:13px;color:#14448A"><strong>' + esc(STATE.simResult.pairId) + ' обновлён:</strong> ' + esc(STATE.simResult.verdict) + '</div>' +
                      '<button type="button" class="btn btn-sm btn-primary" id="btn-open-sim">Открыть досье →</button>' +
                    '</div>'
                  : '') +
              '</div>'
            : '') +
        '</section>' +
      '</div>';

    bindFormsEvents();
  }

  function bindFormsEvents() {
    const toggleManual = document.getElementById('btn-toggle-manual');
    if (toggleManual) {
      toggleManual.addEventListener('click', () => {
        STATE.manualTestOpen = !STATE.manualTestOpen;
        renderForms();
      });
    }
    const simPairEl = document.getElementById('sim-pair');
    if (simPairEl) simPairEl.addEventListener('change', e => { STATE.simPairId = e.target.value; STATE.simMonth = null; renderForms(); });
    const simMonthEl = document.getElementById('sim-month');
    if (simMonthEl) simMonthEl.addEventListener('change', e => { STATE.simMonth = e.target.value; });
    appEl.querySelectorAll('[data-srole]').forEach(btn => {
      btn.addEventListener('click', () => { STATE.simRole = btn.dataset.srole; renderForms(); });
    });
    appEl.querySelectorAll('[data-sitem]').forEach(btn => {
      btn.addEventListener('click', () => {
        const arr = STATE.simRole === 'i' ? STATE.simInternScores : STATE.simMentorScores;
        arr[parseInt(btn.dataset.sitem, 10)] = parseInt(btn.dataset.sval, 10);
        renderForms();
      });
    });
    const ta = document.getElementById('sim-text');
    if (ta) ta.addEventListener('input', () => { STATE.simText = ta.value; });
    const ta2 = document.getElementById('sim-text2');
    if (ta2) ta2.addEventListener('input', () => { STATE.simText2 = ta2.value; });
    appEl.querySelectorAll('[data-preset]').forEach(btn => {
      btn.addEventListener('click', () => {
        const pr = SIM_PRESETS[parseInt(btn.dataset.preset, 10)];
        if (!pr) return;
        STATE.simInternScores = pr.intern.slice();
        STATE.simMentorScores = pr.mentor.slice();
        STATE.simText = pr.t1;
        STATE.simText2 = pr.t2;
        renderForms();
      });
    });

    const runSimBtn = document.getElementById('btn-run-sim');
    if (runSimBtn) runSimBtn.addEventListener('click', async () => {
      if (STATE.simRunning || API.mode !== 'live') return;
      const sc = simContext();
      const isIntern = STATE.simRole === 'i';
      const items = isIntern ? INTERN_ITEMS : MENTOR_ITEMS;
      const scores = isIntern ? STATE.simInternScores : STATE.simMentorScores;
      const textQ = isIntern ? INTERN_TEXT_Q : MENTOR_TEXT_Q;
      const monthNo = parseInt((/(\d+)/.exec(sc.month) || [])[1], 10) || 1;
      STATE.simRunning = true;
      STATE.simStep = 1;
      STATE.simResult = null;
      STATE.simError = null;
      renderForms();
      try {
        const subscores = {};
        items.forEach((label, i) => { subscores[label] = scores[i]; });
        const textFields = {};
        if ((STATE.simText || '').trim()) textFields[textQ[0]] = STATE.simText.trim();
        if ((STATE.simText2 || '').trim()) textFields[textQ[1]] = STATE.simText2.trim();
        const body = {
          pair_id: STATE.simPairId,
          role: isIntern ? 'intern' : 'mentor',
          month_index: monthNo - 1,
          month_label: sc.month,
          subscores,
          text_fields: textFields,
          source: 'web_form',
          submission_id: 'ui-' + Date.now()
        };
        if (!sc.pair) {
          const num = (/(\d+)/.exec(STATE.simPairId) || [])[1] || '';
          body.mentor_id = 'Н-' + num;
        }
        STATE.simStep = 2;
        renderForms();
        const res = await apiMutate('POST', '/api/forms/webhook', body);
        STATE.simStep = 3;
        renderForms();
        await refreshDataset(STATE.ds, true);
        const a = (res && res.pair && res.pair.analysis) || {};
        const stLabel = (STATUS_META[a.status] || STATUS_META.ok).label;
        const sentLight = ((a.monthly_traffic_light || []).find(t => t && t.month_index === monthNo - 1)) || null;
        const light = sentLight || lastLightOf(a);
        const verdict = (light ? sc.month + ': ' + (light.light_label || lightLabel(light.light)) + ' · ' : '') + stLabel +
          ' (' + Math.round((res.pipeline_ms && res.pipeline_ms.total) || 0) + ' мс' + (res.pii_redacted ? ', скрыто персональных данных: ' + res.pii_redacted : '') + ')' +
          (res.duplicate ? ' · повторная доставка' : '');
        STATE.simRunning = false;
        STATE.simStep = 4;
        STATE.simResult = { pairId: STATE.simPairId, verdict };
        showToast('Ответ принят вебхуком и добавлен в досье ' + STATE.simPairId, 'ok');
        syncHeader();
        renderForms();
      } catch (err) {
        STATE.simRunning = false;
        STATE.simStep = 0;
        STATE.simError = 'Ошибка приёма анкеты: ' + err.message;
        renderForms();
      }
    });

    const openSim = document.getElementById('btn-open-sim');
    if (openSim) {
      openSim.addEventListener('click', () => go('detail', { pairId: STATE.simResult.pairId }));
    }

    const chkRep = document.getElementById('chk-excel-replace');
    if (chkRep) {
      chkRep.addEventListener('change', e => { STATE.excelReplace = e.target.checked; });
    }

    const resetExcelState = () => {
      STATE.excelStep = 0;
      STATE.excelDone = null;
      STATE.excelError = null;
      STATE.excelWarnings = [];
    };

    const excelInput = document.getElementById('excel-input');
    if (excelInput) {
      excelInput.addEventListener('change', () => {
        const files = Array.from(excelInput.files || []);
        if (!files.length) return;
        if (files.length >= 2) {
          const mentorCand = files.find(f => /настав|mentor|курат/i.test(f.name)) || files[1];
          const internCand = files.find(f => f !== mentorCand) || files[0];
          STATE.excelInternFile = internCand;
          STATE.excelMentorFile = mentorCand;
        } else {
          STATE.excelInternFile = files[0];
          STATE.excelMentorFile = null;
        }
        STATE.excelFile = { name: files.map(f => f.name).join(' + ') };
        resetExcelState();
        renderForms();
      });
    }

    const mentorInput = document.getElementById('excel-mentor-input');
    if (mentorInput) {
      mentorInput.addEventListener('change', () => {
        const f = mentorInput.files && mentorInput.files[0];
        if (!f) return;
        STATE.excelMentorFile = f;
        resetExcelState();
        renderForms();
      });
    }

    const demoExcel = document.getElementById('btn-demo-excel');
    if (demoExcel) {
      demoExcel.addEventListener('click', () => {
        const sample = buildSampleCsvFiles();
        STATE.excelInternFile = sample.intern;
        STATE.excelMentorFile = sample.mentor;
        STATE.excelFile = { name: sample.intern.name + ' + ' + sample.mentor.name };
        resetExcelState();
        renderForms();
      });
    }

    const analyzeExcelBtn = document.getElementById('btn-analyze-excel');
    if (analyzeExcelBtn) {
      analyzeExcelBtn.addEventListener('click', async () => {
        if (STATE.excelAnalyzing) return;
        if (API.mode !== 'live') {
          STATE.excelError = 'Нет связи с сервером — загрузка таблиц недоступна в автономном режиме.';
          showToast(STATE.excelError, 'error');
          renderForms();
          return;
        }
        STATE.excelAnalyzing = true;
        resetExcelState();
        STATE.excelStep = 1;
        renderForms();
        try {
          const fd = new FormData();
          if (STATE.excelInternFile) fd.append('interns_file', STATE.excelInternFile);
          if (STATE.excelMentorFile) fd.append('mentors_file', STATE.excelMentorFile);
          fd.append('replace_existing', STATE.excelReplace ? 'true' : 'false');
          fd.append('preserve_hr_actions', 'true');
          STATE.excelStep = 2;
          renderForms();
          const res = await apiMutate('POST', '/api/import/excel', fd, { timeout: 60000 });
          const warnings = (res && Array.isArray(res.warnings)) ? res.warnings : [];
          STATE.excelWarnings = warnings;
          if (!res || res.ok === false || !(res.pairs_loaded > 0)) {
            STATE.excelAnalyzing = false;
            STATE.excelStep = 0;
            STATE.excelError = warnings[0] || 'Файл прочитан, но ни одной пары загрузить не удалось. Проверьте названия колонок и контрольные точки.';
            showToast('Загрузка не выполнена: ' + STATE.excelError, 'error');
            renderForms();
            return;
          }
          STATE.excelStep = 3;
          renderForms();
          API.loadedModes = {};
          STATE.ds = 'all';
          await refreshDataset('all', true);
          const loadedIds = (res.pairs || []).map(x => x.id);
          STATE.excelAnalyzing = false;
          STATE.excelStep = 4;
          STATE.excelDone = {
            loaded: res.pairs_loaded,
            addedIds: loadedIds,
            detail: 'строк: ' + (res.rows_intern || 0) + ' стажёров / ' + (res.rows_mentor || 0) + ' наставников · ' + Math.round(res.processing_ms || 0) + ' мс'
          };
          showToast('Загружено пар: ' + res.pairs_loaded + ' · строк: ' + (res.rows_intern || 0) + ' + ' + (res.rows_mentor || 0) + (warnings.length ? ' · замечаний: ' + warnings.length : ''), 'ok');
          syncHeader();
          renderForms();
        } catch (err) {
          STATE.excelAnalyzing = false;
          STATE.excelStep = 0;
          STATE.excelError = err.message;
          showToast('Загрузка не выполнена: ' + err.message, 'error');
          renderForms();
        }
      });
    }

    const docxInput = document.getElementById('docx-input');
    if (docxInput) {
      docxInput.addEventListener('change', async () => {
        const f = docxInput.files && docxInput.files[0];
        if (!f) return;
        if (API.mode !== 'live') {
          showToast('Чтение бланка Word доступно только при подключении к серверу', 'error');
          return;
        }
        STATE.docxBusy = true;
        renderForms();
        try {
          const fd = new FormData();
          fd.append('file', f);
          const res = await apiMutate('POST', '/api/import/docx', fd);
          STATE.docxDone = {
            filename: res.filename || f.name,
            questions_count: (res.questions && res.questions.length) || 0
          };
          showToast('Структура анкет из ' + STATE.docxDone.filename + ' загружена', 'ok');
        } catch (err) {
          showToast('Не удалось прочитать Word: ' + err.message, 'error');
        } finally {
          STATE.docxBusy = false;
          renderForms();
        }
      });
    }

    const openImp = document.getElementById('btn-open-imported');
    if (openImp) {
      openImp.addEventListener('click', () => {
        go('pairs', { status: 'all', dept: 'ALL', focus: { title: 'Загружены из таблицы (' + STATE.excelDone.addedIds.length + ')', pairIds: STATE.excelDone.addedIds } });
      });
    }
    const invDept = document.getElementById('inv-dept');
    if (invDept) invDept.addEventListener('change', () => { STATE.inviteDept = invDept.value; });
    const createPairBtn = document.getElementById('btn-create-pair-links');
    if (createPairBtn) {
      createPairBtn.addEventListener('click', () => {
        const next = suggestNextPairIds();
        STATE.inviteGenerated.unshift({ intern: next.intern, mentor: next.mentor, dept: STATE.inviteDept || 'IT' });
        showToast('Созданы постоянные ссылки для пары ' + next.intern + ' ↔ ' + next.mentor + ' (' + STATE.inviteDept + ')', 'ok');
        renderForms();
      });
    }

    appEl.querySelectorAll('[data-copy-form]').forEach(btn => {
      btn.addEventListener('click', () => {
        const url = btn.dataset.copyForm;
        const done = () => showToast('Постоянная ссылка на анкету скопирована');
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(url).then(done, done);
        } else {
          done();
        }
      });
    });
    const copyHook = document.getElementById('btn-copy-hook');
    if (copyHook) {
      copyHook.addEventListener('click', () => {
        const url = webhookUrl();
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(url).catch(() => {});
        }
        showToast('Адрес вебхука скопирован');
      });
    }
  }

  // ---------- 6. НАСТРОЙКИ (ТИХАЯ ШЕСТЕРЁНКА) ----------
  let piiTimer = null;

  function renderSettings() {
    const pairs = curPairs();
    const matched = pairs.filter(p => {
      const a = p.analysis || {};
      const lowScore = (a.last_intern_score || 5) <= STATE.thrScore;
      const bigGap = Math.abs((a.last_mentor_score || 0) - (a.last_intern_score || 0)) >= STATE.thrGap;
      const highRisk = (a.risk_score || 0) >= STATE.thrRisk;
      return lowScore || bigGap || highRisk;
    }).length;

    const hasGiga = !!(API.settings && API.settings.has_gigachat_key);
    const engines = [
      { id: 'gigachat',          name: 'GigaChat-2 + Max',  desc: hasGiga ? 'Ключ подключён · смысловой разбор русских анкет' : 'Точный смысловой разбор русских анкет и скрытых сигналов' },
      { id: 'ollama_local',      name: 'Локальная модель',  desc: 'Работает внутри контура компании без выхода в интернет' },
      { id: 'offline_rules',     name: 'Офлайн-правила',    desc: 'Мгновенный расчёт за миллисекунды, всегда доступен в резерве' },
      { id: 'openai_compatible', name: 'Корпоративный API', desc: 'Подключение к внутреннему шлюзу МГТС / МТС' }
    ];

    const piiPreviewHtml = (API.live && STATE.serverPiiOut != null && STATE.privacyOn)
      ? highlightBackendPii(STATE.serverPiiOut)
      : maskPrivacyHtml(STATE.privacySample);

    appEl.innerHTML =
      '<div class="wrap view-enter">' +
        '<div style="display:flex;align-items:flex-end;justify-content:space-between;gap:12px;margin-bottom:16px;flex-wrap:wrap">' +
          '<div>' +
            '<h1 style="margin:0 0 4px;font-size:22px;font-weight:700;letter-spacing:-0.02em">Настройки анализа</h1>' +
            '<p style="margin:0;color:var(--ink-2)">Выбор движка, пороги тревоги для HR и защита персональных данных в текстах</p>' +
          '</div>' +
          '<span class="pill ' + (API.live ? 'pill-growth' : 'pill-neutral') + '">' +
            (API.live ? 'Сервер подключён · ' + esc((API.health && API.health.model_name) || STATE.engine) : 'Локальный режим браузера') +
          '</span>' +
        '</div>' +

        '<div class="grid-2" style="margin-top:0">' +
          '<section class="card card-pad">' +
            '<h2 class="card-title" style="margin-bottom:12px">Движок анализа текста</h2>' +
            '<div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">' +
              engines.map(e =>
                '<button type="button" data-eng="' + e.id + '" style="text-align:left;padding:13px 14px;border-radius:var(--r-md);border:1.5px solid ' + (STATE.engine === e.id ? 'var(--blue)' : 'var(--line)') + ';background:' + (STATE.engine === e.id ? 'var(--blue-soft)' : 'var(--surface-warm)') + '">' +
                  '<div style="font-weight:650;font-size:13.5px;color:' + (STATE.engine === e.id ? 'var(--blue)' : 'var(--ink)') + '">' + esc(e.name) + '</div>' +
                  '<div style="font-size:12px;color:var(--ink-2);margin-top:4px;line-height:1.4">' + esc(e.desc) + '</div>' +
                '</button>'
              ).join('') +
            '</div>' +
          '</section>' +

          '<section class="card card-pad">' +
            '<div class="card-head" style="margin-bottom:12px">' +
              '<div><h2 class="card-title">Когда поднимать тревогу</h2><p class="card-sub">Настройте строгость — справа сразу видно, сколько пар попадёт в фокус HR</p></div>' +
              '<span class="pill pill-blue" id="thr-preview">' + matched + ' из ' + pairs.length + ' пар</span>' +
            '</div>' +
            '<div class="bar-row">' +
              '<div class="bar-meta"><span>Порог низкой оценки стажёра</span><strong id="v-score">≤ ' + fmtNum(STATE.thrScore) + '</strong></div>' +
              '<input type="range" id="r-score" min="2.5" max="4.5" step="0.1" value="' + STATE.thrScore + '" style="width:100%">' +
            '</div>' +
            '<div class="bar-row">' +
              '<div class="bar-meta"><span>Разрыв между стажёром и наставником</span><strong id="v-gap">≥ ' + fmtNum(STATE.thrGap) + '</strong></div>' +
              '<input type="range" id="r-gap" min="0.3" max="1.5" step="0.1" value="' + STATE.thrGap + '" style="width:100%">' +
            '</div>' +
            '<div class="bar-row">' +
              '<div class="bar-meta"><span>Минимальный индекс внимания</span><strong id="v-risk">≥ ' + STATE.thrRisk + '</strong></div>' +
              '<input type="range" id="r-risk" min="30" max="90" step="5" value="' + STATE.thrRisk + '" style="width:100%">' +
            '</div>' +
            (API.live
              ? '<div style="margin-top:12px;display:flex;justify-content:flex-end">' +
                  '<button type="button" class="btn btn-sm btn-primary" id="btn-save-thr"' + (STATE.savingSettings ? ' disabled' : '') + '>' +
                    (STATE.savingSettings ? 'Пересчитываем…' : 'Применить пороги') +
                  '</button>' +
                '</div>'
              : '') +
          '</section>' +
        '</div>' +

        '<section class="card card-pad" style="margin-top:16px">' +
          '<div class="card-head" style="margin-bottom:10px">' +
            '<div>' +
              '<h2 class="card-title">Приватность комментариев</h2>' +
              '<p class="card-sub">Перед анализом система автоматически заменяет ФИО, телефоны и почту на обезличенные метки</p>' +
            '</div>' +
            '<label style="display:inline-flex;align-items:center;gap:8px;font-size:13px;font-weight:550;cursor:pointer">' +
              '<input type="checkbox" id="chk-privacy"' + (STATE.privacyOn ? ' checked' : '') + '> Обезличивание включено' +
            '</label>' +
          '</div>' +
          '<div class="grid-2" style="margin-top:8px">' +
            '<div>' +
              '<div style="font-size:12px;color:var(--ink-3);margin-bottom:5px">Пример исходного комментария</div>' +
              '<textarea class="textarea" id="priv-in" style="min-height:72px">' + esc(STATE.privacySample) + '</textarea>' +
            '</div>' +
            '<div>' +
              '<div style="font-size:12px;color:var(--ink-3);margin-bottom:5px">Что видит модель анализа' + (STATE.serverPiiHits != null && STATE.privacyOn ? ' (скрыто совпадений: ' + STATE.serverPiiHits + ')' : '') + '</div>' +
              '<div id="priv-out" style="min-height:72px;padding:10px 12px;border-radius:var(--r-sm);border:1px solid var(--line);background:var(--surface-warm);font-size:13.5px;line-height:1.5">' +
                piiPreviewHtml +
              '</div>' +
            '</div>' +
          '</div>' +
        '</section>' +
      '</div>';

    appEl.querySelectorAll('[data-eng]').forEach(btn => {
      btn.addEventListener('click', async () => {
        const nextEng = btn.dataset.eng;
        STATE.engine = nextEng;
        if (API.live) {
          try {
            const s = await apiMutate('PUT', '/api/settings', { engine_mode: nextEng });
            API.settings = s;
            API.health = await apiFetch('GET', '/api/health');
            API.loadedModes = {};
            showToast('Движок переключён на ' + ((API.health && API.health.model_name) || nextEng));
          } catch (err) {
            showToast('Не удалось переключить движок: ' + err.message);
          }
        } else {
          showToast('Активный движок переключён');
        }
        renderSettings();
      });
    });

    const recalc = () => {
      STATE.thrScore = parseFloat(document.getElementById('r-score').value);
      STATE.thrGap = parseFloat(document.getElementById('r-gap').value);
      STATE.thrRisk = parseInt(document.getElementById('r-risk').value, 10);
      document.getElementById('v-score').textContent = '≤ ' + fmtNum(STATE.thrScore);
      document.getElementById('v-gap').textContent = '≥ ' + fmtNum(STATE.thrGap);
      document.getElementById('v-risk').textContent = '≥ ' + STATE.thrRisk;
      const cnt = pairs.filter(p => {
        const a = p.analysis || {};
        return (a.last_intern_score || 5) <= STATE.thrScore ||
          Math.abs((a.last_mentor_score || 0) - (a.last_intern_score || 0)) >= STATE.thrGap ||
          (a.risk_score || 0) >= STATE.thrRisk;
      }).length;
      document.getElementById('thr-preview').textContent = cnt + ' из ' + pairs.length + ' пар';
    };
    ['r-score', 'r-gap', 'r-risk'].forEach(id => {
      document.getElementById(id).addEventListener('input', recalc);
    });

    const saveThrBtn = document.getElementById('btn-save-thr');
    if (saveThrBtn) {
      saveThrBtn.addEventListener('click', async () => {
        if (!API.live || STATE.savingSettings) return;
        STATE.savingSettings = true;
        renderSettings();
        try {
          const gapRisk = Math.min(4.0, Math.max(STATE.thrGap + 0.4, 1.2));
          const s = await apiMutate('PUT', '/api/settings', {
            thresholds: {
              low_score: STATE.thrScore,
              gap_warn: STATE.thrGap,
              gap_risk: Number(gapRisk.toFixed(2))
            }
          });
          API.settings = s;
          API.loadedModes = {};
          await refreshDataset(STATE.ds, true);
          showToast('Пороги сохранены, все пары пересчитаны');
        } catch (err) {
          showToast('Ошибка сохранения порогов: ' + err.message);
        } finally {
          STATE.savingSettings = false;
          renderSettings();
        }
      });
    }

    const runBackendPii = () => {
      if (!API.live || !STATE.privacyOn) return;
      clearTimeout(piiTimer);
      piiTimer = setTimeout(async () => {
        try {
          const res = await apiMutate('POST', '/api/pii/test', { text: STATE.privacySample });
          STATE.serverPiiOut = res.scrubbed;
          STATE.serverPiiHits = res.hits;
          const outEl = document.getElementById('priv-out');
          if (outEl && STATE.privacyOn) outEl.innerHTML = highlightBackendPii(res.scrubbed);
        } catch (_) { /* оставляем локальную подсветку */ }
      }, 220);
    };

    document.getElementById('chk-privacy').addEventListener('change', async e => {
      STATE.privacyOn = e.target.checked;
      STATE.serverPiiOut = null;
      document.getElementById('priv-out').innerHTML = maskPrivacyHtml(STATE.privacySample);
      if (API.live) {
        try {
          const on = STATE.privacyOn;
          API.settings = await apiMutate('PUT', '/api/settings', {
            pii_names: on, pii_phones: on, pii_emails: on, pii_dob: on
          });
          if (on) runBackendPii();
        } catch (_) {}
      }
    });
    document.getElementById('priv-in').addEventListener('input', e => {
      STATE.privacySample = e.target.value;
      STATE.serverPiiOut = null;
      document.getElementById('priv-out').innerHTML = maskPrivacyHtml(STATE.privacySample);
      runBackendPii();
    });

    if (API.live && STATE.privacyOn && STATE.serverPiiOut == null) runBackendPii();
  }

  // ---------- Главный рендер и глобальные слушатели ----------
  function render() {
    if (needsGate()) { hideFloat(); renderGate(); return; }
    switch (STATE.view) {
      case 'overview':  renderOverview(); break;
      case 'analytics': renderAnalytics(); break;
      case 'pairs':     renderPairs(); break;
      case 'rating':    renderRating(); break;
      case 'detail':    renderDetail(); break;
      case 'forms':     renderForms(); break;
      case 'settings':  renderSettings(); break;
      default:          renderOverview(); break;
    }
  }

  document.querySelectorAll('[data-go]').forEach(btn => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.go;
      if (target === 'pairs') {
        go('pairs', { focus: null });
      } else {
        go(target);
      }
    });
  });

  document.querySelectorAll('[data-scale]').forEach(btn => {
    btn.addEventListener('click', () => switchScale(btn.dataset.scale));
  });

  async function deletePairById(pairId) {
    if (!API.live || !pairId) return;
    if (!window.confirm('Удалить пару ' + pairId + ' и все её анкеты? Это действие нельзя отменить.')) return;
    try {
      await apiMutate('DELETE', '/api/pairs/' + encodeURIComponent(pairId));
      STATE.inviteGenerated = (STATE.inviteGenerated || []).filter(x => x.intern !== pairId);
      API.loadedModes = {};
      await refreshDataset(STATE.ds, true);
      showToast('Пара ' + pairId + ' удалена', 'ok');
      if (STATE.view === 'detail' && STATE.pairId === pairId) {
        go('pairs');
      } else {
        syncHeader();
        render();
      }
    } catch (err) {
      showToast('Не удалось удалить пару: ' + err.message, 'error');
    }
  }

  // Делегирование для новых блоков (работает после любого перерисовки экрана)
  document.addEventListener('click', e => {
    const delBtn = e.target.closest('[data-del-pair]');
    if (delBtn) {
      e.preventDefault();
      e.stopPropagation();
      deletePairById(delBtn.dataset.delPair);
      return;
    }
    const conn = e.target.closest('[data-conn]');
    if (conn) {
      if (conn.dataset.conn === 'retry') retryConnection();
      else if (conn.dataset.conn === 'offline') enterOfflineDemo();
      return;
    }
    const sc = e.target.closest('[data-scale-go]');
    if (sc) { switchScale(sc.dataset.scaleGo); return; }
    const gv = e.target.closest('[data-go-view]');
    if (gv) { go(gv.dataset.goView); return; }
    if (!appEl.contains(e.target)) return;
    const navPair = e.target.closest('[data-nav-pair]');
    if (navPair) {
      const mo = navPair.dataset.navMonth;
      go('detail', { pairId: navPair.dataset.navPair, month: mo != null ? parseInt(mo, 10) : undefined });
      return;
    }
    const tlf = e.target.closest('[data-tl-focus]');
    if (tlf) {
      const ids = (tlf.dataset.tlIds || '').split(',').filter(Boolean);
      go('pairs', { status: 'all', dept: 'ALL', focus: { title: 'Требуют внимания · ' + tlf.dataset.tlFocus, pairIds: ids } });
      return;
    }
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && STATE.view === 'detail') go('pairs');
  });

  syncHeader();
  render();
  bootLiveApi();
})();
