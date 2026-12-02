/**
 * Универсальный Google Apps Script для обеих реальных форм МГТС:
 *  - Форма 1: «МГТС — Пульс-опрос стажёра» (doc-1795639920.docx, 7 шкал + 2 открытых вопроса)
 *  - Форма 2: «МГТС — Анкета наставника»  (doc-1795639907.docx, 6 шкал + 2 открытых вопроса)
 *
 * Также сохраняет обратную совместимость с упрощённым форматом полей (pair_id, role, month_index, score, comment).
 *
 * Настройка (1 минута):
 *  1. В Google Форме откройте «⋮» → «Редактор скриптов» (Apps Script) и вставьте этот код.
 *  2. В «Настройки проекта» → «Свойства скрипта» задайте:
 *       WEBHOOK_URL    = https://<ваш-домен>/api/forms/webhook
 *       WEBHOOK_SECRET = (необязательно, если задан MGTS_WEBHOOK_SECRET в .env)
 *       FORM_ROLE      = intern | mentor (необязательно — роль также определяется автоматически по заголовку и вопросам)
 *  3. Выберите `installTrigger` и нажмите «Выполнить».
 */

const MGTS_SPECS = {
  intern: {
    scales: [
      {
        key: 'Понятность задач',
        question: 'Мне понятно, каких результатов от меня ожидают по текущим задачам.',
        alias: 'tasks',
      },
      {
        key: 'Поддержка и обратная связь наставника',
        question: 'Я получаю достаточно поддержки и обратной связи от наставника.',
        alias: 'feedback',
      },
      {
        key: 'Комфортность нагрузки',
        question: 'Моя текущая загрузка комфортна и позволяет качественно выполнять задачи.',
        alias: null,
      },
      {
        key: 'Интерес к задачам',
        question: 'Мне интересны задачи, над которыми я работаю.',
        alias: null,
      },
      {
        key: 'Профессиональное развитие',
        question: 'Я чувствую, что в процессе стажировки развиваю полезные для себя навыки.',
        alias: null,
      },
      {
        key: 'Взаимодействие с командой',
        question: 'Мне комфортно взаимодействовать с командой.',
        alias: 'team',
      },
      {
        key: 'Общая удовлетворенность стажировкой',
        question: 'В целом я доволен тем, как проходит моя стажировка.',
        alias: null,
      },
    ],
    open: [
      {
        key: 'Сложности за период',
        question: 'С какими сложностями вы столкнулись за последний период стажировки?',
      },
      {
        key: 'Что мешает работать и развиваться',
        question: 'Есть ли что-то в задачах, взаимодействии с наставником или командой, что сейчас мешает вам эффективно работать и развиваться?',
      },
    ],
  },
  mentor: {
    scales: [
      {
        key: 'Понимание задач и ожиданий',
        question: 'Насколько стажер понимает поставленные задачи и ожидаемый результат?',
        alias: 'tasks',
      },
      {
        key: 'Качество выполнения задач',
        question: 'Насколько качественно стажер выполняет поставленные задачи?',
        alias: null,
      },
      {
        key: 'Самостоятельность',
        question: 'Насколько самостоятельно стажер выполняет поставленные задачи?',
        alias: null,
      },
      {
        key: 'Соблюдение сроков и организация работы',
        question: 'Насколько стажер соблюдает сроки и организует свою работу?',
        alias: null,
      },
      {
        key: 'Вовлеченность и инициативность',
        question: 'Насколько стажер вовлечен в работу и проявляет инициативу?',
        alias: null,
      },
      {
        key: 'Взаимодействие с наставником и командой',
        question: 'Насколько эффективно стажер взаимодействует с наставником и командой?',
        alias: 'team',
      },
    ],
    open: [
      {
        key: 'Комментарий о работе за период',
        question: 'Опишите, как стажер проявил себя за последний период: что получилось хорошо и с какими сложностями он столкнулся?',
      },
      {
        key: 'Сложности / ситуации для внимания',
        question: 'Есть ли сложности или ситуации, на которые, по вашему мнению, стоит обратить внимание? Если да, кратко опишите.',
      },
    ],
  },
};

function installTrigger() {
  const form = FormApp.getActiveForm();
  ScriptApp.getProjectTriggers().forEach(function(t) {
    if (t.getHandlerFunction() === 'onFormSubmit') {
      ScriptApp.deleteTrigger(t);
    }
  });
  ScriptApp.newTrigger('onFormSubmit').forForm(form).onFormSubmit().create();
  Logger.log('Триггер onFormSubmit установлен для формы: ' + form.getTitle());
}

function configureWebhook(webhookUrl, webhookSecret, formRole) {
  const url = String(webhookUrl || '').trim();
  if (!/^https:\/\/.+/.test(url)) {
    throw new Error('Задайте HTTPS-адрес в webhookUrl.');
  }
  const props = PropertiesService.getScriptProperties();
  props.setProperty('WEBHOOK_URL', url);
  if (webhookSecret !== undefined) {
    props.setProperty('WEBHOOK_SECRET', String(webhookSecret).trim());
  }
  if (formRole === 'intern' || formRole === 'mentor') {
    props.setProperty('FORM_ROLE', formRole);
  }
  Logger.log('Конфигурация сохранена: ' + url);
}

function onFormSubmit(event) {
  const props = PropertiesService.getScriptProperties();
  const url = String(props.getProperty('WEBHOOK_URL') || '').trim();
  const secret = String(props.getProperty('WEBHOOK_SECRET') || '').trim();
  if (!/^https:\/\/.+/.test(url)) {
    throw new Error('Задайте HTTPS-адрес в WEBHOOK_URL.');
  }

  const response = event.response;
  const form = event.source || FormApp.getActiveForm();
  const formId = form ? form.getId() : 'unknown_form';
  const itemResponses = response.getItemResponses();

  const role = _resolveRole(props, form ? form.getTitle() : '', itemResponses);
  const spec = MGTS_SPECS[role];

  let pairId = '';
  let mentorId = '';
  let dept = '';
  let rawPeriod = '';
  let explicitMonthIndex = null;
  let explicitScore = null;
  let surveyOpenAt = '';
  let fallbackComment = '';

  const rawSubscores = {};
  const aspectAliases = {};
  const textFields = {};

  itemResponses.forEach(function(itemResp) {
    const title = itemResp.getItem().getTitle().trim();
    const norm = _normUniversal(title);
    const rawVal = itemResp.getResponse();
    const strVal = Array.isArray(rawVal) ? rawVal.join(', ').trim() : String(rawVal || '').trim();
    if (!strVal) return;

    if (norm.indexOf('id наставника') !== -1 || norm === 'mentor id') {
      mentorId = strVal.toUpperCase();
      return;
    }
    if (norm.indexOf('id стажера') !== -1 || norm === 'pair id' || norm === 'intern id') {
      pairId = strVal.toUpperCase();
      return;
    }
    if (norm.indexOf('подразделение') !== -1 || norm.indexOf('направление') !== -1 || norm === 'dept') {
      dept = strVal;
      return;
    }
    if (norm === 'month index' || norm === 'индекс месяца') {
      const idx = parseInt(strVal, 10);
      if (!isNaN(idx) && idx >= 0) explicitMonthIndex = idx;
      return;
    }
    if (norm.indexOf('контрольный период') !== -1 || norm === 'период' || norm === 'month label') {
      rawPeriod = strVal;
      return;
    }
    if (norm === 'survey open at') {
      surveyOpenAt = strVal;
      return;
    }
    if (norm === 'score') {
      const sc = _toNum(strVal);
      if (sc !== null) explicitScore = sc;
      return;
    }
    if (norm === 'tasks' || norm === 'feedback' || norm === 'team') {
      const sc = _toNum(strVal);
      if (sc !== null && sc >= 1 && sc <= 5) aspectAliases[norm] = sc;
      return;
    }
    if (norm === 'comment') {
      fallbackComment = strVal;
      return;
    }

    for (var i = 0; i < spec.scales.length; i++) {
      const s = spec.scales[i];
      const kNorm = _normUniversal(s.key);
      const qNorm = _normUniversal(s.question);
      if (norm === kNorm || norm === qNorm || norm.indexOf(kNorm) !== -1 || norm.indexOf(qNorm) !== -1) {
        const num = _toNum(strVal);
        if (num !== null && num >= 1 && num <= 5) {
          rawSubscores[s.key] = num;
          if (s.alias) aspectAliases[s.alias] = num;
        }
        return;
      }
    }

    for (var j = 0; j < spec.open.length; j++) {
      const q = spec.open[j];
      const kNorm = _normUniversal(q.key);
      const qNorm = _normUniversal(q.question);
      if (norm === kNorm || norm === qNorm || norm.indexOf(kNorm) !== -1 || norm.indexOf(qNorm) !== -1) {
        textFields[q.key] = strVal;
        return;
      }
    }
  });

  if (!pairId) {
    throw new Error('Проверьте обязательное поле формы: ID стажера (pair_id).');
  }

  let monthIndex = explicitMonthIndex;
  let monthLabel = rawPeriod;
  if (rawPeriod) {
    const m = rawPeriod.match(/(\d+)/);
    if (m) {
      const n = parseInt(m[1], 10);
      monthLabel = 'Месяц ' + n;
      if (monthIndex === null) monthIndex = n - 1;
    }
  }
  if (monthIndex === null || monthIndex < 0) {
    throw new Error('Проверьте обязательное поле формы: Контрольный период (month_label / month_index).');
  }
  if (!monthLabel) {
    monthLabel = 'Месяц ' + (monthIndex + 1);
  }

  const scaleVals = Object.keys(rawSubscores).map(function(k) { return rawSubscores[k]; });
  let avgScore = explicitScore;
  if (avgScore === null && scaleVals.length) {
    avgScore = Math.round((scaleVals.reduce(function(a, b) { return a + b; }, 0) / scaleVals.length) * 100) / 100;
  }
  if (avgScore === null) {
    throw new Error('Не найдено ни одной оценки по шкале 1–5.');
  }

  const subscores = {};
  Object.keys(rawSubscores).forEach(function(k) { subscores[k] = rawSubscores[k]; });
  Object.keys(aspectAliases).forEach(function(k) { subscores[k] = aspectAliases[k]; });

  const cleanLines = [];
  spec.open.forEach(function(q) {
    if (textFields[q.key]) cleanLines.push(textFields[q.key]);
  });
  const comment = cleanLines.length ? cleanLines.join('\n') : fallbackComment;

  const entry = {
    submission_id: 'gforms:' + formId + ':' + response.getId(),
    pair_id: pairId,
    role: role,
    month_index: monthIndex,
    month_label: monthLabel,
    score: avgScore,
    comment: comment,
    source: 'google_forms',
    submitted_at: response.getTimestamp().toISOString(),
  };

  if (mentorId) entry.mentor_id = mentorId;
  if (dept) entry.dept = dept;
  if (Object.keys(subscores).length) entry.subscores = subscores;
  if (Object.keys(textFields).length) entry.text_fields = textFields;
  if (surveyOpenAt) entry.survey_open_at = surveyOpenAt;

  const headers = {};
  if (secret) headers['X-Webhook-Secret'] = secret;

  const res = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: headers,
    payload: JSON.stringify(entry),
    muteHttpExceptions: true,
  });

  const code = res.getResponseCode();
  const body = res.getContentText();
  Logger.log('MGTS universal webhook [' + role + ' / ' + pairId + '] HTTP ' + code + ': ' + body);

  if (code < 200 || code >= 300) {
    throw new Error('Ответ вебхука HTTP ' + code + ': ' + body);
  }
  const result = JSON.parse(body);
  if (!(result.accepted || result.duplicate)) {
    throw new Error('Приём анкеты не подтверждён.');
  }
  return result;
}

function _normUniversal(str) {
  return String(str || '')
    .toLowerCase()
    .replace(/ё/g, 'е')
    .replace(/[^a-zа-я0-9]+/g, ' ')
    .trim();
}

function _toNum(val) {
  const n = Number(String(val).replace(',', '.').trim());
  return isNaN(n) ? null : n;
}

function _resolveRole(props, formTitle, itemResponses) {
  for (var i = 0; i < itemResponses.length; i++) {
    const t = _normUniversal(itemResponses[i].getItem().getTitle());
    if (t === 'role' || t === 'роль') {
      const v = String(itemResponses[i].getResponse() || '').trim().toLowerCase();
      if (v === 'intern' || v === 'mentor') return v;
      if (v.indexOf('наставник') !== -1) return 'mentor';
      if (v.indexOf('стажер') !== -1) return 'intern';
    }
  }
  const configured = String(props.getProperty('FORM_ROLE') || '').trim().toLowerCase();
  if (configured === 'intern' || configured === 'mentor') return configured;

  const titleNorm = _normUniversal(formTitle);
  if (titleNorm.indexOf('наставник') !== -1) return 'mentor';
  if (titleNorm.indexOf('стажер') !== -1 || titleNorm.indexOf('пульс') !== -1) return 'intern';

  for (var j = 0; j < itemResponses.length; j++) {
    const k = _normUniversal(itemResponses[j].getItem().getTitle());
    if (k.indexOf('id наставника') !== -1 || k.indexOf('понимание задач и ожиданий') !== -1 || k.indexOf('насколько стажер') !== -1) {
      return 'mentor';
    }
  }
  return 'intern';
}
