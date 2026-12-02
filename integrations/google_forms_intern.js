/**
 * МГТС — Пульс-опрос стажёра (Форма 1, doc-1795639920.docx).
 * Чистый Google Apps Script, привязанный напрямую к Google Форме стажёра (если форма создаётся вручную).
 *
 * Подключение за 1 минуту:
 *  1. В Google Форме откройте меню «⋮» → «Редактор скриптов» (Apps Script) и вставьте этот код.
 *  2. В «Настройки проекта» → «Свойства скрипта» задайте:
 *       WEBHOOK_URL    = https://<ваш-домен>/api/forms/webhook
 *       WEBHOOK_SECRET = (необязательно, если задан MGTS_WEBHOOK_SECRET в .env)
 *  3. Выберите `installTrigger` и нажмите «Выполнить» (выдайте разрешения).
 */

const INTERN_SCALES = [
  {
    key: 'Понятность задач',
    statement: 'Мне понятно, каких результатов от меня ожидают по текущим задачам.',
    alias: 'tasks',
  },
  {
    key: 'Поддержка и обратная связь наставника',
    statement: 'Я получаю достаточно поддержки и обратной связи от наставника.',
    alias: 'feedback',
  },
  {
    key: 'Комфортность нагрузки',
    statement: 'Моя текущая загрузка комфортна и позволяет качественно выполнять задачи.',
    alias: null,
  },
  {
    key: 'Интерес к задачам',
    statement: 'Мне интересны задачи, над которыми я работаю.',
    alias: null,
  },
  {
    key: 'Профессиональное развитие',
    statement: 'Я чувствую, что в процессе стажировки развиваю полезные для себя навыки.',
    alias: null,
  },
  {
    key: 'Взаимодействие с командой',
    statement: 'Мне комфортно взаимодействовать с командой.',
    alias: 'team',
  },
  {
    key: 'Общая удовлетворенность стажировкой',
    statement: 'В целом я доволен тем, как проходит моя стажировка.',
    alias: null,
  },
];

const INTERN_OPEN_QUESTIONS = [
  {
    key: 'Сложности за период',
    question: 'С какими сложностями вы столкнулись за последний период стажировки?',
  },
  {
    key: 'Что мешает работать и развиваться',
    question: 'Есть ли что-то в задачах, взаимодействии с наставником или командой, что сейчас мешает вам эффективно работать и развиваться?',
  },
];

function installTrigger() {
  const form = FormApp.getActiveForm();
  ScriptApp.getProjectTriggers().forEach(function(t) {
    if (t.getHandlerFunction() === 'onFormSubmit') {
      ScriptApp.deleteTrigger(t);
    }
  });
  ScriptApp.newTrigger('onFormSubmit').forForm(form).onFormSubmit().create();
  Logger.log('Триггер onFormSubmit установлен для формы стажёра: ' + form.getTitle());
}

function configureWebhook(webhookUrl, webhookSecret) {
  const url = String(webhookUrl || '').trim();
  if (!/^https:\/\/.+/.test(url)) {
    throw new Error('Задайте корректный HTTPS-адрес в webhookUrl.');
  }
  const props = PropertiesService.getScriptProperties();
  props.setProperty('WEBHOOK_URL', url);
  if (webhookSecret !== undefined) {
    props.setProperty('WEBHOOK_SECRET', String(webhookSecret).trim());
  }
  Logger.log('Сохранён WEBHOOK_URL: ' + url);
}

function onFormSubmit(e) {
  const props = PropertiesService.getScriptProperties();
  const url = String(props.getProperty('WEBHOOK_URL') || '').trim();
  const secret = String(props.getProperty('WEBHOOK_SECRET') || '').trim();
  if (!/^https:\/\/.+/.test(url)) {
    throw new Error('Задайте HTTPS-адрес в свойстве скрипта WEBHOOK_URL.');
  }

  const response = e.response;
  const formId = e.source ? e.source.getId() : FormApp.getActiveForm().getId();
  const itemResponses = response.getItemResponses();

  let pairId = '';
  let dept = '';
  let rawPeriod = '';
  const rawSubscores = {};
  const aspectAliases = {};
  const textFields = {};

  itemResponses.forEach(function(itemResp) {
    const norm = _normIntern(itemResp.getItem().getTitle());
    const rawVal = itemResp.getResponse();
    const strVal = Array.isArray(rawVal) ? rawVal.join(', ').trim() : String(rawVal || '').trim();
    if (!strVal) return;

    if (norm.indexOf('id стажера') !== -1 || norm === 'pair id' || norm === 'intern id') {
      pairId = strVal.toUpperCase();
      return;
    }
    if (norm.indexOf('подразделение') !== -1 || norm.indexOf('направление') !== -1 || norm === 'dept') {
      dept = strVal;
      return;
    }
    if (norm.indexOf('контрольный период') !== -1 || norm === 'период' || norm === 'month label') {
      rawPeriod = strVal;
      return;
    }

    for (var i = 0; i < INTERN_SCALES.length; i++) {
      const s = INTERN_SCALES[i];
      const kNorm = _normIntern(s.key);
      const qNorm = _normIntern(s.statement);
      if (norm === kNorm || norm === qNorm || norm.indexOf(kNorm) !== -1 || norm.indexOf(qNorm) !== -1) {
        const num = Number(strVal.replace(',', '.'));
        if (!isNaN(num) && num >= 1 && num <= 5) {
          rawSubscores[s.key] = num;
          if (s.alias) aspectAliases[s.alias] = num;
        }
        return;
      }
    }

    for (var j = 0; j < INTERN_OPEN_QUESTIONS.length; j++) {
      const q = INTERN_OPEN_QUESTIONS[j];
      const kNorm = _normIntern(q.key);
      const qNorm = _normIntern(q.question);
      if (norm === kNorm || norm === qNorm || norm.indexOf(kNorm) !== -1 || norm.indexOf(qNorm) !== -1) {
        textFields[q.key] = strVal;
        return;
      }
    }
  });

  if (!pairId) throw new Error('Не заполнено обязательное поле "ID стажера".');
  if (!rawPeriod) throw new Error('Не заполнено обязательное поле "Контрольный период".');

  const pMatch = rawPeriod.match(/(\d+)/);
  if (!pMatch) throw new Error('Не удалось распознать период: "' + rawPeriod + '"');
  const monthNum = parseInt(pMatch[1], 10);

  const vals = Object.keys(rawSubscores).map(function(k) { return rawSubscores[k]; });
  if (!vals.length) throw new Error('В ответе стажёра не найдены числовые шкалы 1–5.');
  const avgScore = Math.round((vals.reduce(function(a, b) { return a + b; }, 0) / vals.length) * 100) / 100;

  const subscores = {};
  Object.keys(rawSubscores).forEach(function(k) { subscores[k] = rawSubscores[k]; });
  Object.keys(aspectAliases).forEach(function(k) { subscores[k] = aspectAliases[k]; });

  const cleanLines = [];
  INTERN_OPEN_QUESTIONS.forEach(function(q) {
    if (textFields[q.key]) cleanLines.push(textFields[q.key]);
  });

  const payload = {
    submission_id: 'gforms:' + formId + ':' + response.getId(),
    pair_id: pairId,
    role: 'intern',
    month_label: 'Месяц ' + monthNum,
    month_index: monthNum - 1,
    subscores: subscores,
    score: avgScore,
    text_fields: textFields,
    comment: cleanLines.join('\n'),
    submitted_at: response.getTimestamp().toISOString(),
    source: 'google_forms',
  };
  if (dept) payload.dept = dept;

  const headers = {};
  if (secret) headers['X-Webhook-Secret'] = secret;

  const res = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: headers,
    payload: JSON.stringify(payload),
    muteHttpExceptions: true,
  });

  const code = res.getResponseCode();
  const body = res.getContentText();
  Logger.log('Intern webhook HTTP ' + code + ': ' + body);
  if (code < 200 || code >= 300) {
    throw new Error('Ответ вебхука HTTP ' + code + ': ' + body);
  }
  const parsed = JSON.parse(body);
  if (!(parsed.accepted || parsed.duplicate)) {
    throw new Error('Приём анкеты стажёра не подтверждён: ' + body);
  }
  return parsed;
}

function _normIntern(str) {
  return String(str || '')
    .toLowerCase()
    .replace(/ё/g, 'е')
    .replace(/[^a-zа-я0-9]+/g, ' ')
    .trim();
}
