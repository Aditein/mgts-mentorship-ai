/**
 * МГТС · Финал хакатона — 1-клик генератор обеих реальных Google Форм + установка вебхук-триггера.
 *
 * Структура форм дословно соответствует Word-анкетам:
 *  - Форма 1 «МГТС — Пульс-опрос стажёра» (doc-1795639920.docx): 3 техполя + 7 шкал 1–5 + 2 открытых вопроса
 *  - Форма 2 «МГТС — Анкета наставника»  (doc-1795639907.docx): 4 техполя + 6 шкал 1–5 (с якорями 1/3/5) + 2 открытых вопроса
 *
 * Быстрый запуск (30 секунд):
 *  1. Откройте https://script.google.com → «Новый проект».
 *  2. Вставьте весь этот файл целиком.
 *  3. Укажите ваш HTTPS-адрес вебхука в DEFAULT_WEBHOOK_URL (например от localhost.run / cloudflared).
 *  4. Выберите функцию `createMgtsFinaleForms` и нажмите «Выполнить» (выдайте разрешения Google Forms + UrlFetch).
 *  5. Скопируйте готовые ссылки для заполнения и редактирования обеих форм из журнала выполнения (Execution log).
 *
 * Если позже URL туннеля сменится, пересоздавать формы НЕ нужно — просто вызовите `updateWebhookUrl('https://...')`.
 */

// === Настройки по умолчанию (можно задать здесь перед нажатием «Выполнить») ===
const DEFAULT_WEBHOOK_URL = 'https://YOUR-TUNNEL-URL/api/forms/webhook';
const DEFAULT_WEBHOOK_SECRET = '';

// === Справочники реальных анкет МГТС ===
const MGTS_INTERN_IDS = ['СТ-001', 'СТ-002', 'СТ-003', 'СТ-004', 'СТ-005', 'СТ-006'];
const MGTS_MENTOR_IDS = ['Н-001', 'Н-002', 'Н-003', 'Н-004', 'Н-005', 'Н-006'];
const MGTS_DEPARTMENTS = [
  'Технический блок',
  'Коммерческий блок',
  'Административный блок',
  'HR-блок',
  'IT',
];
const MGTS_PERIODS = [
  'Месяц 1',
  'Месяц 2',
  'Месяц 3',
  'Месяц 4',
  'Месяц 5',
  'Месяц 6',
  'Месяц 7',
];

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

const MENTOR_SCALES = [
  {
    key: 'Понимание задач и ожиданий',
    question: 'Насколько стажер понимает поставленные задачи и ожидаемый результат?',
    anchor1: 'Часто не понимает задачу и ожидаемый результат даже после пояснений',
    anchor3: 'Понимает типовые задачи; по новым или сложным задачам требуются уточнения',
    anchor5: 'Быстро понимает цель и ожидаемый результат, задает необходимые уточняющие вопросы',
    alias: 'tasks',
  },
  {
    key: 'Качество выполнения задач',
    question: 'Насколько качественно стажер выполняет поставленные задачи?',
    anchor1: 'Результат регулярно требует существенной доработки',
    anchor3: 'Результат в целом соответствует требованиям, возможны отдельные доработки',
    anchor5: 'Стабильно выполняет задачи качественно, результат требует минимальных корректировок',
    alias: null,
  },
  {
    key: 'Самостоятельность',
    question: 'Насколько самостоятельно стажер выполняет поставленные задачи?',
    anchor1: 'Требуется постоянное сопровождение и контроль',
    anchor3: 'Самостоятельно выполняет типовые задачи, обращается за помощью в сложных ситуациях',
    anchor5: 'Самостоятельно организует работу и решает задачи в рамках своей зоны ответственности',
    alias: null,
  },
  {
    key: 'Соблюдение сроков и организация работы',
    question: 'Насколько стажер соблюдает сроки и организует свою работу?',
    anchor1: 'Регулярно нарушает сроки или не сообщает о рисках',
    anchor3: 'В основном соблюдает сроки и сообщает о возникающих сложностях',
    anchor5: 'Стабильно соблюдает сроки, заранее обозначает риски и организует свою работу',
    alias: null,
  },
  {
    key: 'Вовлеченность и инициативность',
    question: 'Насколько стажер вовлечен в работу и проявляет инициативу?',
    anchor1: 'Включается в работу преимущественно после напоминаний',
    anchor3: 'Вовлечен в поставленные задачи и выполняет необходимый объем работы',
    anchor5: 'Проявляет инициативу, предлагает идеи и дополнительные способы решения задач',
    alias: null,
  },
  {
    key: 'Взаимодействие с наставником и командой',
    question: 'Насколько эффективно стажер взаимодействует с наставником и командой?',
    anchor1: 'Возникают регулярные сложности в коммуникации и работе с обратной связью',
    anchor3: 'Корректно взаимодействует с коллегами и воспринимает обратную связь',
    anchor5: 'Конструктивно взаимодействует с командой и использует обратную связь в работе',
    alias: 'team',
  },
];

const MENTOR_OPEN_QUESTIONS = [
  {
    key: 'Комментарий о работе за период',
    question: 'Опишите, как стажер проявил себя за последний период: что получилось хорошо и с какими сложностями он столкнулся?',
  },
  {
    key: 'Сложности / ситуации для внимания',
    question: 'Есть ли сложности или ситуации, на которые, по вашему мнению, стоит обратить внимание? Если да, кратко опишите.',
  },
];

/**
 * Главная функция: создаёт обе формы МГТС, сохраняет свойства и вешает триггеры onMgtsFormSubmit.
 * Можно запускать напрямую кнопкой «Выполнить» (возьмёт DEFAULT_WEBHOOK_URL) или передать аргументы.
 *
 * @param {string=} webhookUrl HTTPS-адрес POST /api/forms/webhook
 * @param {string=} webhookSecret Необязательный секрет для заголовка X-Webhook-Secret
 */
function createMgtsFinaleForms(webhookUrl, webhookSecret) {
  const props = PropertiesService.getScriptProperties();
  const resolvedUrl = String(
    webhookUrl || props.getProperty('WEBHOOK_URL') || DEFAULT_WEBHOOK_URL
  ).trim();
  const resolvedSecret = String(
    webhookSecret !== undefined
      ? webhookSecret
      : (props.getProperty('WEBHOOK_SECRET') || DEFAULT_WEBHOOK_SECRET)
  ).trim();

  if (!/^https:\/\/.+/.test(resolvedUrl) || resolvedUrl.indexOf('YOUR-TUNNEL-URL') !== -1) {
    throw new Error(
      'Укажите реальный HTTPS-адрес вебхука в DEFAULT_WEBHOOK_URL или передайте webhookUrl в createMgtsFinaleForms(url, secret).'
    );
  }

  // --- Форма 1: Пульс-опрос стажёра ---
  const internForm = FormApp.create('МГТС — Пульс-опрос стажёра');
  internForm.setTitle('МГТС — Пульс-опрос стажёра');
  internForm.setDescription(
    'Ежемесячный пульс-опрос участника программы стажировок ПАО «МГТС».\n' +
    'Пожалуйста, оцените опыт стажировки за контрольный период. Ответы автоматически поступают в аналитический дашборд HR.'
  );
  internForm.setCollectEmail(false);
  internForm.setConfirmationMessage('Спасибо! Ваш пульс-опрос принят и передан в систему аналитики МГТС.');

  internForm.addListItem()
    .setTitle('ID стажера')
    .setHelpText('Уникальный идентификатор стажера')
    .setChoiceValues(MGTS_INTERN_IDS)
    .setRequired(true);

  internForm.addListItem()
    .setTitle('Подразделение / направление стажировки')
    .setHelpText('Блок, в котором проходит стажировка')
    .setChoiceValues(MGTS_DEPARTMENTS)
    .setRequired(true);

  internForm.addListItem()
    .setTitle('Контрольный период')
    .setHelpText('Номер контрольной точки, к которой относится ответ')
    .setChoiceValues(MGTS_PERIODS)
    .setRequired(true);

  internForm.addSectionHeaderItem()
    .setTitle('Количественная оценка опыта стажировки')
    .setHelpText(
      'Оцените, насколько вы согласны с каждым утверждением, по шкале от 1 до 5:\n' +
      '1 — совсем не согласен; 2 — скорее не согласен; 3 — частично согласен / частично не согласен; ' +
      '4 — скорее согласен; 5 — полностью согласен.'
    );

  INTERN_SCALES.forEach(function(item) {
    internForm.addScaleItem()
      .setTitle(item.statement)
      .setHelpText('Показатель: ' + item.key)
      .setBounds(1, 5)
      .setLabels('1 — Совсем не согласен', '5 — Полностью согласен')
      .setRequired(true);
  });

  internForm.addSectionHeaderItem()
    .setTitle('Открытые вопросы')
    .setHelpText('Кратко опишите ключевые моменты за последний контрольный период.');

  INTERN_OPEN_QUESTIONS.forEach(function(item) {
    internForm.addParagraphTextItem()
      .setTitle(item.key)
      .setHelpText(item.question)
      .setRequired(false);
  });

  // --- Форма 2: Анкета наставника ---
  const mentorForm = FormApp.create('МГТС — Анкета наставника');
  mentorForm.setTitle('МГТС — Анкета наставника');
  mentorForm.setDescription(
    'Ежемесячная оценка прохождения стажировки наставником ПАО «МГТС».\n' +
    'Каждый показатель оценивается по шкале от 1 до 5. Оценки 2 и 4 используются как промежуточные значения между описанными уровнями.'
  );
  mentorForm.setCollectEmail(false);
  mentorForm.setConfirmationMessage('Спасибо! Анкета наставника принята и передана в систему аналитики МГТС.');

  mentorForm.addListItem()
    .setTitle('ID наставника')
    .setHelpText('Уникальный идентификатор наставника')
    .setChoiceValues(MGTS_MENTOR_IDS)
    .setRequired(true);

  mentorForm.addListItem()
    .setTitle('ID стажера')
    .setHelpText('Уникальный идентификатор стажера')
    .setChoiceValues(MGTS_INTERN_IDS)
    .setRequired(true);

  mentorForm.addListItem()
    .setTitle('Подразделение / направление стажировки')
    .setHelpText('Блок, в котором проходит стажировка')
    .setChoiceValues(MGTS_DEPARTMENTS)
    .setRequired(true);

  mentorForm.addListItem()
    .setTitle('Контрольный период')
    .setHelpText('Номер контрольной точки, к которой относится ответ')
    .setChoiceValues(MGTS_PERIODS)
    .setRequired(true);

  mentorForm.addSectionHeaderItem()
    .setTitle('Количественная оценка стажера')
    .setHelpText(
      'Каждый показатель оценивается по шкале от 1 до 5.\n' +
      'Оценки 2 и 4 используются как промежуточные значения между описанными уровнями.'
    );

  MENTOR_SCALES.forEach(function(item) {
    mentorForm.addScaleItem()
      .setTitle(item.question)
      .setHelpText(
        'Показатель: ' + item.key + '\n' +
        '1 балл — ' + item.anchor1 + '\n' +
        '3 балла — ' + item.anchor3 + '\n' +
        '5 баллов — ' + item.anchor5
      )
      .setBounds(1, 5)
      .setLabels('1 — Минимальный уровень', '5 — Максимальный уровень')
      .setRequired(true);
  });

  mentorForm.addSectionHeaderItem()
    .setTitle('Открытые вопросы')
    .setHelpText('Оставьте текстовую обратную связь по итогам контрольного периода.');

  MENTOR_OPEN_QUESTIONS.forEach(function(item) {
    mentorForm.addParagraphTextItem()
      .setTitle(item.key)
      .setHelpText(item.question)
      .setRequired(false);
  });

  // --- Сохранение конфигурации и установка триггеров на ОБЕ формы ---
  props.setProperties({
    WEBHOOK_URL: resolvedUrl,
    WEBHOOK_SECRET: resolvedSecret,
    INTERN_FORM_ID: internForm.getId(),
    MENTOR_FORM_ID: mentorForm.getId(),
  });

  ScriptApp.getProjectTriggers().forEach(function(trigger) {
    if (trigger.getHandlerFunction() === 'onMgtsFormSubmit') {
      ScriptApp.deleteTrigger(trigger);
    }
  });
  ScriptApp.newTrigger('onMgtsFormSubmit').forForm(internForm).onFormSubmit().create();
  ScriptApp.newTrigger('onMgtsFormSubmit').forForm(mentorForm).onFormSubmit().create();

  const summary = {
    webhookUrl: resolvedUrl,
    webhookSecretSet: Boolean(resolvedSecret),
    internFormId: internForm.getId(),
    internFillUrl: internForm.getPublishedUrl(),
    internEditUrl: internForm.getEditUrl(),
    mentorFormId: mentorForm.getId(),
    mentorFillUrl: mentorForm.getPublishedUrl(),
    mentorEditUrl: mentorForm.getEditUrl(),
  };

  Logger.log('================================================================');
  Logger.log('Обе Google Формы МГТС созданы и подключены к вебхуку!');
  Logger.log('WEBHOOK_URL: ' + summary.webhookUrl);
  Logger.log('--- ФОРМА 1: МГТС — Пульс-опрос стажёра ---');
  Logger.log('Заполнить:     ' + summary.internFillUrl);
  Logger.log('Редактировать: ' + summary.internEditUrl);
  Logger.log('Form ID:       ' + summary.internFormId);
  Logger.log('--- ФОРМА 2: МГТС — Анкета наставника ---');
  Logger.log('Заполнить:     ' + summary.mentorFillUrl);
  Logger.log('Редактировать: ' + summary.mentorEditUrl);
  Logger.log('Form ID:       ' + summary.mentorFormId);
  Logger.log('================================================================');

  return summary;
}

/**
 * Обновляет URL вебхука (и опционально секрет) для уже созданных форм, без их пересоздания.
 * Удобно, если локальный туннель перезапустился и выдал новый домен.
 */
function updateWebhookUrl(newUrl, newSecret) {
  const props = PropertiesService.getScriptProperties();
  const url = String(newUrl || DEFAULT_WEBHOOK_URL).trim();
  if (!/^https:\/\/.+/.test(url) || url.indexOf('YOUR-TUNNEL-URL') !== -1) {
    throw new Error('Передайте корректный HTTPS-адрес вебхука.');
  }
  props.setProperty('WEBHOOK_URL', url);
  if (newSecret !== undefined) {
    props.setProperty('WEBHOOK_SECRET', String(newSecret).trim());
  }
  Logger.log('Обновлён WEBHOOK_URL: ' + url);
}

/**
 * Обработчик отправки любой из двух созданных форм МГТС.
 */
function onMgtsFormSubmit(e) {
  if (!e || !e.response) {
    throw new Error('Событие onMgtsFormSubmit вызвано без объекта response.');
  }

  const props = PropertiesService.getScriptProperties();
  const webhookUrl = String(props.getProperty('WEBHOOK_URL') || DEFAULT_WEBHOOK_URL).trim();
  const webhookSecret = String(props.getProperty('WEBHOOK_SECRET') || DEFAULT_WEBHOOK_SECRET).trim();
  if (!/^https:\/\/.+/.test(webhookUrl)) {
    throw new Error('Не задан корректный HTTPS-адрес в свойстве скрипта WEBHOOK_URL.');
  }

  const form = e.source;
  const formId = form ? form.getId() : 'unknown_form';
  const response = e.response;
  const itemResponses = response.getItemResponses();

  const role = _detectFormRole(formId, form ? form.getTitle() : '', itemResponses, props);
  const payload = _buildMgtsPayload(role, formId, response, itemResponses);

  const headers = {};
  if (webhookSecret) {
    headers['X-Webhook-Secret'] = webhookSecret;
  }

  const res = UrlFetchApp.fetch(webhookUrl, {
    method: 'post',
    contentType: 'application/json',
    headers: headers,
    payload: JSON.stringify(payload),
    muteHttpExceptions: true,
  });

  const code = res.getResponseCode();
  let result = null;
  try {
    result = JSON.parse(res.getContentText());
  } catch (_) {
    // Ответ прокси может быть не в формате JSON.
  }
  Logger.log(JSON.stringify({
    http_code: code,
    submission_id: payload.submission_id,
    accepted: result?.accepted === true,
    duplicate: result?.duplicate === true,
    conflict: result?.conflict === true,
  }));

  if (code < 200 || code >= 300) {
    throw new Error('Вебхук вернул HTTP ' + code);
  }
  if (!(result?.accepted || result?.duplicate)) {
    throw new Error('Сервер не подтвердил приём анкеты');
  }
  return result;
}

// === Внутренние утилиты маппинга и нормализации ===

function _normTitle(str) {
  return String(str || '')
    .toLowerCase()
    .replace(/ё/g, 'е')
    .replace(/[^a-zа-я0-9]+/g, ' ')
    .trim();
}

function _parseNumber(val) {
  if (val === null || val === undefined || val === '') return null;
  const n = Number(String(val).replace(',', '.').trim());
  return isNaN(n) ? null : n;
}

function _parsePeriod(rawValue) {
  const raw = String(rawValue || '').trim();
  const match = raw.match(/(\d+)/);
  if (!match) {
    throw new Error('Не удалось распознать контрольный период: "' + raw + '"');
  }
  const num = parseInt(match[1], 10);
  if (num < 1 || num > 240) {
    throw new Error('Номер контрольного периода вне диапазона 1..240: ' + num);
  }
  return {
    month_label: 'Месяц ' + num,
    month_index: num - 1,
  };
}

function _detectFormRole(formId, formTitle, itemResponses, props) {
  if (formId && formId === props.getProperty('MENTOR_FORM_ID')) return 'mentor';
  if (formId && formId === props.getProperty('INTERN_FORM_ID')) return 'intern';

  const normFormTitle = _normTitle(formTitle);
  if (normFormTitle.indexOf('наставник') !== -1) return 'mentor';
  if (normFormTitle.indexOf('стажер') !== -1 || normFormTitle.indexOf('пульс') !== -1) return 'intern';

  for (var i = 0; i < itemResponses.length; i++) {
    const t = _normTitle(itemResponses[i].getItem().getTitle());
    if (t === 'id наставника' || t.indexOf('понимание задач и ожиданий') !== -1 || t.indexOf('насколько стажер') !== -1) {
      return 'mentor';
    }
  }
  return 'intern';
}

function _matchScale(normTitle, scaleSpecs) {
  for (var i = 0; i < scaleSpecs.length; i++) {
    const spec = scaleSpecs[i];
    const kNorm = _normTitle(spec.key);
    const qNorm = _normTitle(spec.statement || spec.question);
    if (normTitle === kNorm || normTitle === qNorm ||
        normTitle.indexOf(kNorm) !== -1 || normTitle.indexOf(qNorm) !== -1) {
      return spec;
    }
  }
  return null;
}

function _matchOpenQuestion(normTitle, openSpecs) {
  for (var i = 0; i < openSpecs.length; i++) {
    const spec = openSpecs[i];
    const kNorm = _normTitle(spec.key);
    const qNorm = _normTitle(spec.question);
    if (normTitle === kNorm || normTitle === qNorm ||
        normTitle.indexOf(kNorm) !== -1 || normTitle.indexOf(qNorm) !== -1) {
      return spec;
    }
  }
  return null;
}

function _buildMgtsPayload(role, formId, response, itemResponses) {
  const scaleSpecs = role === 'mentor' ? MENTOR_SCALES : INTERN_SCALES;
  const openSpecs = role === 'mentor' ? MENTOR_OPEN_QUESTIONS : INTERN_OPEN_QUESTIONS;

  let pairId = '';
  let mentorId = '';
  let dept = '';
  let rawPeriod = '';

  const rawSubscores = {};
  const aspectAliases = {};
  const textFields = {};
  const cleanComments = [];

  itemResponses.forEach(function(itemResp) {
    const title = itemResp.getItem().getTitle();
    const norm = _normTitle(title);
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
    if (norm.indexOf('контрольный период') !== -1 || norm === 'период' || norm === 'month label') {
      rawPeriod = strVal;
      return;
    }

    const scaleSpec = _matchScale(norm, scaleSpecs);
    if (scaleSpec) {
      const num = _parseNumber(strVal);
      if (num !== null && num >= 1 && num <= 5) {
        rawSubscores[scaleSpec.key] = num;
        if (scaleSpec.alias) {
          aspectAliases[scaleSpec.alias] = num;
        }
      }
      return;
    }

    const openSpec = _matchOpenQuestion(norm, openSpecs);
    if (openSpec) {
      textFields[openSpec.key] = strVal;
      cleanComments.push(strVal);
      return;
    }
  });

  if (!pairId) {
    throw new Error('В ответе формы отсутствует обязательное поле "ID стажера".');
  }
  if (!rawPeriod) {
    throw new Error('В ответе формы отсутствует обязательное поле "Контрольный период".');
  }

  const period = _parsePeriod(rawPeriod);

  // Средний балл считается строго по 7 (стажёр) или 6 (наставник) исходным шкалам
  const scaleValues = Object.keys(rawSubscores).map(function(k) { return rawSubscores[k]; });
  if (!scaleValues.length) {
    throw new Error('В ответе формы не распознано ни одной числовой оценки (1–5).');
  }
  const avgScore = Math.round(
    (scaleValues.reduce(function(acc, v) { return acc + v; }, 0) / scaleValues.length) * 100
  ) / 100;

  // Сначала точные русские названия показателей, затем сопоставленные аспекты (tasks/feedback/team)
  const subscores = {};
  Object.keys(rawSubscores).forEach(function(k) {
    subscores[k] = rawSubscores[k];
  });
  Object.keys(aspectAliases).forEach(function(alias) {
    subscores[alias] = aspectAliases[alias];
  });

  // Порядок чистых текстовых ответов без префиксов — ровно как в анкете
  const orderedComments = [];
  openSpecs.forEach(function(spec) {
    if (textFields[spec.key]) {
      orderedComments.push(textFields[spec.key]);
    }
  });
  const comment = (orderedComments.length ? orderedComments : cleanComments).join('\n');

  const payload = {
    submission_id: 'gforms:' + formId + ':' + response.getId(),
    pair_id: pairId,
    role: role,
    month_label: period.month_label,
    month_index: period.month_index,
    subscores: subscores,
    score: avgScore,
    text_fields: textFields,
    comment: comment,
    submitted_at: response.getTimestamp().toISOString(),
    source: 'google_forms',
  };

  if (mentorId) payload.mentor_id = mentorId;
  if (dept) payload.dept = dept;

  return payload;
}
