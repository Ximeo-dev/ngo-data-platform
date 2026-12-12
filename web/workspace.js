(() => {
  'use strict';

  const statuses = { paid: 'Проведён', pending: 'В обработке', failed: 'Отклонён' };
  const statusTone = { paid: 'good', pending: 'warn', failed: 'bad' };
  const rowsPerPage = 12;

  function latestFirst(records) {
    return [...records].sort(
      (a, b) =>
        String(b.date).localeCompare(String(a.date)) ||
        String(b.time || '').localeCompare(String(a.time || '')) ||
        String(b.id).localeCompare(String(a.id), 'ru', { numeric: true })
    );
  }
  function controls(ctx) {
    const { esc, icon } = ctx.ui;
    function button(action, label, glyph = '', style = '', disabled = false) {
      return `<button type="button" class="ws-btn ${style}" data-action="${esc(action)}" ${disabled ? 'disabled' : ''}>${glyph ? icon(glyph) : ''}${esc(label)}</button>`;
    }
    function iconButton(action, label, glyph, disabled = false) {
      return `<button type="button" class="ws-btn ws-iconbtn" data-action="${esc(action)}" title="${esc(label)}" aria-label="${esc(label)}" ${disabled ? 'disabled' : ''}>${icon(glyph)}</button>`;
    }
    function select(key, label, options, value) {
      return `<select aria-label="${esc(label)}" data-field="${esc(key)}">${options.map(([id, text]) => `<option value="${esc(id)}" ${String(id) === String(value) ? 'selected' : ''}>${esc(text)}</option>`).join('')}</select>`;
    }
    function badge(text, tone) {
      return `<span class="ws-badge ${tone}">${esc(text)}</span>`;
    }
    function empty(title, hint = '') {
      return `<div class="ws-empty"><strong>${esc(title)}</strong>${esc(hint)}</div>`;
    }
    function pager(total, page, size = rowsPerPage) {
      const count = Math.max(1, Math.ceil(total / size));
      const ix = Math.min(Math.max(1, page), count);
      if (count === 1) return '';
      return `<div class="ws-foot"><span>Строки ${(ix - 1) * size + 1}–${Math.min(ix * size, total)} из ${total.toLocaleString('ru-RU')}</span><div class="ws-pager">${iconButton('prev', 'Предыдущая страница', 'chevron-left', ix === 1)}<span>${ix} / ${count}</span>${iconButton('next', 'Следующая страница', 'chevron-right', ix === count)}</div></div>`;
    }
    function table(headers, rows) {
      return `<div class="ws-scroll"><table class="ws-table"><thead><tr>${headers.map(([label, cls = '']) => `<th scope="col" class="${cls}">${esc(label)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
    }
    return { button, iconButton, select, badge, empty, pager, table };
  }
  function unique(list) {
    return [...new Set(list.filter(Boolean))].sort((a, b) => a.localeCompare(b, 'ru'));
  }
  function pairs(list) {
    return list.map((v) => [v, v]);
  }
  function moneyImpact(p) {
    return p.status !== 'paid' ? 0 : p.kind === 'refund' ? -p.amount : p.amount - p.fee;
  }
  function when(iso) {
    if (!iso) return 'Ещё не запускался';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso);
    return new Intl.DateTimeFormat('ru-RU', {
      timeZone: 'Europe/Moscow',
      day: '2-digit',
      month: '2-digit',
      year: '2-digit',
      hour: '2-digit',
      minute: '2-digit'
    }).format(date);
  }
  function periodTitle(month) {
    return new Intl.DateTimeFormat('ru-RU', { timeZone: 'UTC', month: 'long', year: 'numeric' }).format(
      new Date(`${month}-01T12:00:00Z`)
    );
  }
  function modal(ctx, title, content, actions = '') {
    ctx.container.querySelector('.ws-modal[open]')?.close();
    const { esc } = ctx.ui;
    const dlg = document.createElement('dialog');
    dlg.className = 'ws-modal';
    dlg.setAttribute('aria-label', title);
    dlg.innerHTML = `<div class="ws-modal-head"><h2>${esc(title)}</h2>${ctx.c.iconButton('close-modal', 'Закрыть', 'x')}</div><div class="ws-modal-main">${content}</div>${actions ? `<div class="ws-modal-actions">${actions}</div>` : ''}`;
    dlg.addEventListener('close', () => dlg.remove());
    dlg.addEventListener('click', (event) => {
      if (event.target === dlg) {
        const bounds = dlg.getBoundingClientRect();
        if (
          event.clientX < bounds.left ||
          event.clientX > bounds.right ||
          event.clientY < bounds.top ||
          event.clientY > bounds.bottom
        )
          dlg.close();
      }
    });
    ctx.container.append(dlg);
    dlg.showModal();
    return dlg;
  }
  function entries(ctx, list) {
    return `<dl>${list.map(([name, value]) => `<dt>${ctx.ui.esc(name)}</dt><dd>${value}</dd>`).join('')}</dl>`;
  }
  function payLabel(p) {
    return p.kind === 'refund' ? 'Возврат' : p.recurring ? 'Регулярное' : 'Разовое';
  }
  function paymentDetail(ctx, id) {
    const { ui, data, c } = ctx;
    const { esc, money, date } = ui;
    const p = data.payments.find((p) => p.id === id);
    if (!p) return;
    const related = p.original_id && data.payments.some((row) => row.id === p.original_id);
    const info = [
      ['Дата и время', esc([date(p.date), p.time].filter(Boolean).join(' · '))],
      ['Статус', c.badge(statuses[p.status] || p.status, statusTone[p.status] || '')],
      ['Тип операции', esc(payLabel(p))],
      ['Канал', esc(p.channel)],
      ['Программа', esc(p.program)],
      ['Кампания', esc(p.campaign || '—')],
      ['Код донора', esc(p.donor_id || '—')],
      ['Сумма операции', esc(money(p.amount, true))],
      ['Комиссия', esc(money(p.fee, true))],
      ['Вклад в чистые поступления', `<strong>${esc(money(moneyImpact(p), true))}</strong>`]
    ];
    if (p.original_id)
      info.push([
        'Исходный платёж',
        related
          ? `<button type="button" class="ws-link" data-ws-pay="${esc(p.original_id)}">${esc(p.original_id)}</button>`
          : `<a class="ws-link" href="#payments?${new URLSearchParams({ month: p.original_date.slice(0, 7), id: p.original_id })}">${esc(p.original_id)} · ${esc(date(p.original_date))}</a>`
      ]);
    modal(ctx, `Операция ${p.id}`, entries(ctx, info), c.button('close-modal', 'Закрыть'));
  }
  function paymentRows(ctx) {
    const { ui, state, data, c, container } = ctx;
    const { esc, date, money } = ui;
    const { q, channel, program, status, kind, day } = state;
    const needle = q.trim().toLocaleLowerCase('ru');
    const filtered = state.ordered.filter(
      (p) =>
        (!channel || p.channel === channel) &&
        (!program || p.program === program) &&
        (!status || p.status === status) &&
        (!day || p.date === day) &&
        (!kind ||
          kind === p.kind ||
          (p.kind === 'payment' && kind === (p.recurring ? 'recurring' : 'once'))) &&
        (!needle ||
          [p.id, p.donor_id, p.program, p.channel].join(' ').toLocaleLowerCase('ru').includes(needle))
    );
    state.page = Math.min(Math.max(1, state.page), Math.max(1, Math.ceil(filtered.length / rowsPerPage)));
    const records = filtered.slice((state.page - 1) * rowsPerPage, state.page * rowsPerPage);
    const headers = [['Операция'], ['Канал и программа'], ['Тип'], ['Статус'], ['Сумма', 'ws-num']];
    const rows = records
      .map(
        (p) =>
          `<tr data-ws-row="${esc(p.id)}"><td><button type="button" class="ws-link" data-ws-pay="${esc(p.id)}">${esc(p.id)}</button><span class="ws-sub">${esc(date(p.date))}</span></td><td><strong>${esc(p.channel)}</strong><span class="ws-sub">${esc(p.program)}</span></td><td>${esc(payLabel(p))}</td><td>${c.badge(statuses[p.status] || p.status, statusTone[p.status] || '')}</td><td class="ws-num"><strong>${p.kind === 'refund' ? '−' : ''}${esc(money(p.amount, true))}</strong></td></tr>`
      )
      .join('');
    container.querySelector('[data-ws-payment-results]').innerHTML = rows
      ? c.table(headers, rows) + c.pager(filtered.length, state.page)
      : data.payments.length
        ? c.empty('Операции не найдены', 'Измените поисковый запрос или сбросьте фильтры.')
        : c.empty('Платежей за этот месяц пока нет', 'Загруженные операции появятся здесь автоматически.');
    const total = data.payments.length.toLocaleString('ru-RU');
    container.querySelector('[data-ws-count]').textContent =
      filtered.length === data.payments.length
        ? `Всего ${total}`
        : `${filtered.length.toLocaleString('ru-RU')} из ${total}`;
    container.querySelector('[data-action="clear-pay"]').disabled = !(
      needle ||
      channel ||
      program ||
      status ||
      day ||
      kind
    );
  }
  function payments(ctx) {
    const { state, container, data, ui, c } = ctx;
    const { esc, icon } = ui;
    const filters = ui.filters || {};
    Object.assign(state, {
      ordered: data.payments,
      q: filters.id || '',
      channel: filters.channel || '',
      program: filters.program || '',
      status: filters.status || '',
      kind: filters.kind || '',
      day: filters.date || '',
      page: 1
    });
    function render() {
      const channelOpts = unique([...ctx.data.payments.map((p) => p.channel), state.channel]);
      const programOpts = unique([...data.programs.map((p) => p.name), state.program]);
      container.innerHTML = `<section class="ws-card"><div class="ws-card-top"><h2>Операции за месяц</h2><span class="ws-muted" data-ws-count></span></div><div class="ws-filter"><label class="ws-search">${icon('search')}<input type="search" data-field="q" aria-label="Поиск по коду платежа или донора" placeholder="Платёж или донор" value="${esc(state.q)}"></label>${c.select('channel', 'Канал', [['', 'Все каналы'], ...pairs(channelOpts)], state.channel)}${c.select('program', 'Программа', [['', 'Все программы'], ...pairs(programOpts)], state.program)}${c.select('status', 'Статус', [['', 'Все статусы'], ...Object.entries(statuses)], state.status)}${c.select(
        'kind',
        'Тип операции',
        [
          ['', 'Все типы'],
          ['payment', 'Все пожертвования'],
          ['once', 'Разовые'],
          ['recurring', 'Регулярные'],
          ['refund', 'Возвраты']
        ],
        state.kind
      )}${state.day ? c.button('clear-date', ui.date(state.day), 'x') : ''}${c.button('clear-pay', 'Сбросить')}</div><div data-ws-payment-results></div></section>`;
      paymentRows(ctx);
    }
    ctx.update = (next) => {
      ctx.data = next;
      state.ordered = next.payments;
      const select = container.querySelector('[data-field="channel"]');
      const existing = new Set(Array.from(select.options, opt => opt.value));
      for (const channel of unique(next.payments.map(p => p.channel))) {
        if (!existing.has(channel)) select.add(new Option(channel, channel));
      }
      paymentRows(ctx);
    };
    ctx.input = (key, value) => {
      if (key === 'q') {
        state.q = value;
        state.page = 1;
        paymentRows(ctx);
      }
    };
    ctx.change = (key, value) => {
      if (['channel', 'program', 'status', 'kind'].includes(key)) {
        state[key] = value;
        state.page = 1;
        paymentRows(ctx);
      }
    };
    ctx.action = (action) => {
      if (action === 'clear-pay') {
        Object.assign(state, { q: '', channel: '', program: '', status: '', kind: '', day: '', page: 1 });
        render();
      }
      if (action === 'clear-date') {
        state.day = '';
        state.page = 1;
        render();
      }
      if (action === 'next' || action === 'prev') {
        state.page += action === 'next' ? 1 : -1;
        paymentRows(ctx);
      }
    };
    render();
    if (filters.id && data.payments.some((p) => p.id === filters.id)) paymentDetail(ctx, filters.id);
  }
  function programs(ctx) {
    const { state, container, data, ui, c } = ctx;
    const { esc, icon, money, date } = ui;
    Object.assign(state, {
      program: ui.filters?.program || '',
      tab: ui.filters?.tab === 'aid' ? 'aid' : 'expenses',
      page: 1
    });
    let expenses = latestFirst(data.expenses),
      aid = latestFirst(data.aid);
    function factLink(kind, id, label = id) {
      return `<button type="button" class="ws-link" data-fact-kind="${kind}" data-fact-id="${esc(id)}">${esc(label)}</button>`;
    }
    ctx.onFact = (kind, id) => {
      const expense = kind === 'expense';
      const item = (expense ? expenses : aid).find((r) => r.id === id);
      if (!item) return;
      const details = [
        ['Код записи', esc(item.id)],
        ['Дата', esc(date(item.date))],
        ['Программа', esc(item.program)]
      ];
      if (expense) {
        details.push(['Статья расхода', esc(item.category)], ['Сумма', esc(money(item.amount, true))]);
        const linked = aid.filter((a) => a.expense_id === item.id);
        details.push([
          'Факты помощи за этот месяц',
          linked.length
            ? linked.map((a) => factLink('aid', a.id)).join('<br>')
            : 'Нет подтверждений в выбранном месяце'
        ]);
      } else {
        details.push(['Вид помощи', esc(item.service)], ['Код семьи', esc(item.family_id)]);
        if (item.expense_id)
          details.push([
            'Связанный расход',
            expenses.some((e) => e.id === item.expense_id)
              ? factLink('expense', item.expense_id)
              : esc(item.expense_id)
          ]);
      }
      modal(
        ctx,
        expense ? 'Расход программы' : 'Подтверждённая помощь',
        entries(ctx, details),
        c.button('close-modal', 'Закрыть')
      );
    };
    function drawTable() {
      const isExpense = state.tab === 'expenses';
      const records = (isExpense ? expenses : aid).filter(
        (p) => !state.program || p.program === state.program
      );
      const totalPages = Math.max(1, Math.ceil(records.length / rowsPerPage));
      state.page = Math.max(1, Math.min(state.page, totalPages));
      const slice = records.slice((state.page - 1) * rowsPerPage, state.page * rowsPerPage);
      const headers = isExpense
        ? [['Дата'], ['Статья расхода'], ['Программа'], ['Сумма', 'ws-num']]
        : [['Дата'], ['Вид помощи'], ['Программа'], ['Код семьи']];
      const rows = slice
        .map(
          (r) =>
            `<tr><td>${esc(date(r.date))}</td><td>${factLink(isExpense ? 'expense' : 'aid', r.id, isExpense ? r.category : r.service)}<span class="ws-sub">${esc(r.id)}</span></td><td>${esc(r.program)}</td><td class="${isExpense ? 'ws-num' : ''}">${esc(isExpense ? money(r.amount, true) : r.family_id)}</td></tr>`
        )
        .join('');
      container.querySelector('[data-ws-program-results]').innerHTML = rows
        ? c.table(headers, rows) + c.pager(records.length, state.page)
        : c.empty(isExpense ? 'Расходов за период нет' : 'Факты помощи за период отсутствуют');
    }
    function render() {
      const cards = data.programs
        .map((program, i) => {
          const name = program.name;
          const cost = expenses.filter((e) => e.program === name).reduce((s, e) => s + e.amount, 0);
          const facts = aid.filter((a) => a.program === name);
          const families = new Set(facts.map((a) => a.family_id).filter(Boolean));
          return `<button type="button" class="ws-program" aria-pressed="${state.program === name}" data-program="${esc(name)}"><span class="ws-tile-head"><span class="ws-symbol ws-symbol-${i % 3}">${icon(['heart', 'users', 'programs'][i % 3])}</span>${icon(state.program === name ? 'check-circle' : 'chevron-right')}</span><span class="ws-program-copy"><span class="ws-title">${esc(name)}</span><span class="ws-sub">${esc(program.description || '')}</span></span><span class="ws-program-stat"><span class="ws-muted">Расходы</span><strong class="ws-total">${esc(money(cost))}</strong></span><span class="ws-program-details"><span>Фактов помощи <strong>${facts.length}</strong></span><span>Семей <strong>${families.size}</strong></span></span></button>`;
        })
        .join('');
      container.innerHTML = `<div class="ws-programs">${cards}</div><section class="ws-card"><div class="ws-card-top"><div><h2>${esc(state.program || 'Все программы')}</h2>${state.program ? `<button type="button" class="ws-link ws-sub" data-action="all-programs">Показать все программы</button>` : ''}</div><div class="ws-tabs" role="group" aria-label="Раздел программы"><button type="button" class="ws-tab" data-action="tab-expenses" aria-pressed="${state.tab === 'expenses'}">Расходы</button><button type="button" class="ws-tab" data-action="tab-aid" aria-pressed="${state.tab === 'aid'}">Факты помощи</button></div></div><div data-ws-program-results></div></section>`;
      drawTable();
    }
    ctx.update = (next) => {
      expenses = latestFirst(next.expenses);
      aid = latestFirst(next.aid);
      render();
    };
    ctx.onProgram = (name) => {
      state.program = state.program === name ? '' : name;
      state.page = 1;
      render();
    };
    ctx.action = (action) => {
      if (action === 'all-programs') {
        state.program = '';
        state.page = 1;
        render();
      }
      if (action.startsWith('tab-')) {
        state.tab = action.slice(4);
        state.page = 1;
        render();
      }
      if (action === 'next' || action === 'prev') {
        state.page += action === 'next' ? 1 : -1;
        drawTable();
      }
    };
    render();
  }
  const scenarioNames = {
    new: 'Новые пожертвования',
    pending: 'Платёж в обработке',
    refund: 'Возврат платежа',
    correction: 'Исправление операции',
    stage: 'Пакет с автоматической загрузкой',
    failure: 'Сбой соединения'
  };
  async function post(ui, url, payload) {
    return ui.api(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
  }
  function sources(ctx) {
    const { state, container, data, ui, c } = ctx;
    const { esc, icon } = ui;
    state.page = 1;
    const sourcesById = Object.fromEntries(data.sources.map((s) => [s.id, s]));
    const triggerLabels = {
      initial: 'Первичная загрузка',
      manual: 'Вручную',
      schedule: 'По расписанию',
      scheduled: 'По расписанию',
      packet: 'Новая поставка',
      startup: 'При запуске',
      retry: 'Повтор после ошибки'
    };
    let runs = data.runs;
    function journal() {
      state.page = Math.max(1, Math.min(state.page, Math.max(1, Math.ceil(runs.length / rowsPerPage))));
      const slice = runs.slice((state.page - 1) * rowsPerPage, state.page * rowsPerPage);
      const rows = slice
        .map(
          (r) =>
            `<tr><td class="ws-time">${esc(when(r.started_at))}${r.trigger ? `<span class="ws-sub">${esc(triggerLabels[r.trigger] || r.trigger)}</span>` : ''}</td><td><strong>${esc(sourcesById[r.source]?.name || r.source)}</strong><span class="ws-sub">${esc(r.message || '')}</span></td><td>${c.badge(r.status === 'error' ? 'Ошибка' : 'Успешно', r.status === 'error' ? 'bad' : 'good')}</td><td class="ws-num">${esc(r.inserted)}</td><td class="ws-num">${esc(r.updated)}</td></tr>`
        )
        .join('');
      container.querySelector('[data-ws-runs]').innerHTML = rows
        ? c.table(
            [
              ['Начало, МСК'],
              ['Источник и результат'],
              ['Статус'],
              ['Добавлено', 'ws-num'],
              ['Обновлено', 'ws-num']
            ],
            rows
          ) + c.pager(runs.length, state.page)
        : c.empty('Запусков пока нет', 'Запустите загрузку для любого источника.');
    }
    function sourceBadge(source) {
      if (source.status === 'error') return c.badge('Ошибка загрузки', 'bad');
      return c.badge('Доступен', 'good');
    }
    function sourceCard(source) {
      const stats = entries(ctx, [
        ['Строк в платформе', esc(Number(source.rows).toLocaleString('ru-RU'))],
        ['Успешная загрузка', esc(when(source.last_success))]
      ]);
      const failure =
        source.status === 'error'
          ? `<p class="ws-notice warn">${icon('alert')}${esc(source.message || 'Не удалось получить данные источника.')}</p>`
          : '';
      const actions = `<div class="ws-actions">
            <button class="ws-btn" type="button" data-sync-source="${esc(source.id)}">${icon('refresh')}Загрузить сейчас</button>
            <button class="ws-btn ws-plain" type="button" data-event-source="${esc(source.id)}">${icon('plus')}Учебное событие</button>
          </div>`;
      return `<article class="ws-source">
        <div class="ws-source-main"><span class="source-mark" data-source="${esc(source.id)}">${icon(sourceIcon(source.id))}</span>
          <div><h2>${esc(source.name)}</h2><p class="ws-sub">${esc(source.model)} · ${esc(source.format)}</p></div></div>
        <div class="ws-source-state">${sourceBadge(source)}<p class="ws-muted">${esc(source.description)}</p>${failure}</div>
        ${stats}${actions}
      </article>`;
    }
    function render() {
      container.innerHTML = `<div class="ws-sources">${data.sources.map(sourceCard).join('')}</div>
        <div class="ws-notice">${icon('clock')}<span>Новые поставки загружаются при поступлении. ${data.event_seconds ? `Платёжный кабинет и CRM создают учебные записи каждые ${data.event_seconds} с.` : 'Автогенерация выключена.'}</span></div>
        <section class="ws-card">
          <div class="ws-card-top"><h2>Журнал загрузок</h2>${c.button('reload', 'Обновить', 'refresh')}</div>
          <div data-ws-runs></div>
        </section>`;
      journal();
    }
    ctx.update = (next) => {
      if (state.busy) return;
      ctx.data = next;
      runs = next.runs;
      container.querySelector('.ws-sources').innerHTML = next.sources.map(sourceCard).join('');
      journal();
    };
    function eventDialog(source) {
      const scenarios =
        source === 'payments' ? ['new', 'pending', 'refund', 'correction', 'stage', 'failure'] : ['stage'];
      const fields = `<p class="ws-muted">${esc(sourcesById[source]?.name || source)}</p>
        <label>Дата события<input type="date" data-field="event-date" value="${esc(ctx.data.today)}" required></label>
        <label>Учебное событие${c.select(
        'scenario',
        'Учебное событие',
        scenarios.map((s) => [s, source !== 'payments' ? 'Новая поставка из источника' : scenarioNames[s]]),
        scenarios[0]
      )}</label><div data-event-payment></div><p class="ws-muted" data-scenario-help></p>`;
      state.scenario = scenarios[0];
      state.source = source;
      modal(
        ctx,
        'Добавить событие',
        fields,
        c.button('close-modal', 'Отмена') + c.button('apply-event', 'Применить', 'check', 'ws-primary')
      );
      updateEventDialog();
    }
    async function updateEventDialog() {
      const dialog = container.querySelector('dialog[open]');
      const scenario = state.scenario;
      const dateField = dialog.querySelector('[data-field="event-date"]');
      const day = dateField.value;
      const help = dialog.querySelector('[data-scenario-help]');
      const payment = dialog.querySelector('[data-event-payment]');
      const apply = dialog.querySelector('[data-action="apply-event"]');
      payment.replaceChildren();
      apply.disabled = !dateField.validity.valid || !day;
      const hints = {
        new: 'Добавит три проведённых пожертвования за выбранную дату.',
        pending: 'Создаст платёж со статусом «В обработке». Его можно будет провести через «Исправление операции».',
        refund: 'Сумма возврата уменьшит чистые поступления в месяце выбранной даты.',
        correction: 'Проведёт ожидающий платёж выбранного месяца.',
        stage: 'Источник опубликует пакет. После загрузки он появится в журнале.',
        failure: `Пакет останется в источнике. Через ${ctx.data.retry_seconds} с платформа повторит загрузку. Можно загрузить его вручную раньше.`
      };
      help.textContent = hints[scenario];
      if (apply.disabled || !['refund', 'correction'].includes(scenario)) return;
      apply.disabled = true;
      payment.textContent = 'Загружаем подходящие платежи…';
      const current = () => dialog.open && state.scenario === scenario && dateField.value === day;
      try {
        const rows = await ui.api('/api/payment-options?' + new URLSearchParams({ date: day, scenario }));
        if (!current()) return;
        if (!rows.length) {
          payment.textContent = scenario === 'refund'
            ? 'К этой дате нет проведённых платежей, доступных для возврата.'
            : 'К этой дате в выбранном месяце нет платежей в обработке.';
          return;
        }
        const options = rows.map(p => [p.id, p.id + ' · ' + p.date + ' · ' + ui.money(p.amount, true)]);
        payment.innerHTML = '<label>Исходный платёж' + c.select('payment-id', 'Исходный платёж', options, rows[0].id) + '</label>';
        apply.disabled = false;
      } catch (error) {
        if (current()) payment.textContent = error.message;
      }
    }
    async function run(source, scenario) {
      if (state.busy) return;
      state.busy = true;
      const buttons = [...container.querySelectorAll('button:not(:disabled)')];
      buttons.forEach((b) => (b.disabled = true));
      try {
        const staged = scenario === 'stage';
        const result = await post(ui, staged ? '/api/stage' : '/api/sync', {
          source,
          scenario: staged ? 'new' : scenario,
          date: container.querySelector('[data-field="event-date"]')?.value,
          payment_id: container.querySelector('[data-field="payment-id"]')?.value
        });
        container.querySelector('dialog[open]')?.close();
        ui.notify(result.message || (staged ? 'Платёж ожидает загрузки' : 'Загрузка завершена'));
        if (ctx.container.isConnected) await ui.refresh();
      } catch (e) {
        const message = e.message || 'Не удалось выполнить загрузку';
        const help = container.querySelector('dialog[open] [data-scenario-help]');
        if (help) {
          help.textContent = message;
          help.setAttribute('role', 'alert');
        } else ui.notify(message);
      } finally {
        state.busy = false;
        buttons.forEach((b) => (b.disabled = false));
      }
    }
    ctx.onSync = (source) => run(source, 'normal');
    ctx.onEvent = eventDialog;
    ctx.change = (key, value) => {
      if (key === 'scenario') state.scenario = value;
      if (key === 'scenario' || key === 'event-date') updateEventDialog();
    };
    ctx.action = (action) => {
      if (action === 'apply-event') return run(state.source, state.scenario);
      if (action === 'reload') return ui.refresh();
      if (action === 'next' || action === 'prev') {
        state.page += action === 'next' ? 1 : -1;
        journal();
      }
    };
    render();
  }
  function localUrl(url) {
    try {
      const u = new URL(url, location.href);
      return u.origin === location.origin && /^https?:$/.test(u.protocol) ? u.pathname + u.search : '';
    } catch {
      return '';
    }
  }
  function exportsPage(ctx) {
    const { state, container, data, ui, c } = ctx;
    const { esc, icon, money } = ui;
    const month = data.month;
    ctx.update = (next) => {
      const paid = next.payments.filter((p) => p.status === 'paid' && p.kind === 'payment');
      const net = next.payments.reduce((sum, p) => sum + moneyImpact(p), 0);
      container.querySelector('[data-export-net]').textContent = money(net, true);
      container.querySelector('[data-export-count]').textContent = paid.length.toLocaleString('ru-RU');
    };
    Object.assign(state, { items: [], loading: true, busy: false, error: '', page: 1 });
    function history() {
      const target = container.querySelector('[data-ws-versions]');
      if (!target) return;
      if (state.loading) {
        target.innerHTML = c.empty('Загрузка истории…');
        return;
      }
      if (state.error) {
        target.innerHTML = `<div class="ws-empty"><strong>Не удалось загрузить версии</strong><p>${esc(state.error)}</p>${c.button('reload-exports', 'Повторить', 'refresh')}</div>`;
        return;
      }
      state.page = Math.max(
        1,
        Math.min(state.page, Math.max(1, Math.ceil(state.items.length / rowsPerPage)))
      );
      const records = state.items.slice((state.page - 1) * rowsPerPage, state.page * rowsPerPage);
      const rows = records
        .map(
          (r) =>
            `<tr><td><span class="ws-file-label">${icon('file')}<strong>Версия ${esc(r.version)}</strong></span></td><td class="ws-time">${esc(when(r.created_at))}</td><td class="ws-num">${esc(r.donations)}</td><td class="ws-num">${esc(money(r.net, true))}</td><td class="ws-num"><a class="ws-btn" href="${esc(localUrl(r.url))}" download aria-label="Скачать версию ${esc(r.version)} в формате Excel">${icon('download')}Excel</a></td></tr>`
        )
        .join('');
      target.innerHTML = rows
        ? c.table(
            [
              ['Отчёт'],
              ['Сформирован, МСК'],
              ['Пожертвований', 'ws-num'],
              ['Чистые поступления', 'ws-num'],
              ['Файл', 'ws-num']
            ],
            rows
          ) + c.pager(state.items.length, state.page)
        : c.empty(
            'За этот месяц ещё нет сохранённых версий',
            'Нажмите «Сохранить версию», чтобы зафиксировать отчёт.'
          );
    }
    function render() {
      const createButton = c.button('create-export', 'Сохранить версию', 'plus', 'ws-primary', state.busy);
      container.innerHTML = `<section class="ws-card ws-export"><div class="ws-export-top"><div class="ws-symbol">${icon('file')}</div><div><h2>Финансовый отчёт</h2><p class="ws-muted">${esc(periodTitle(month))}</p></div></div><div class="ws-export-kpis"><div><span class="ws-muted">Чистые поступления</span><strong class="ws-total" data-export-net></strong></div><div><span class="ws-muted">Проведено пожертвований</span><strong class="ws-total" data-export-count></strong></div></div><div class="ws-export-actions"><div class="ws-actions">${createButton}<a class="ws-btn" href="/api/download?month=${encodeURIComponent(month)}&amp;format=csv" download>${icon('download')}Скачать CSV</a></div><p class="ws-muted">Сохранённая версия доступна в Excel. CSV содержит текущие операции за месяц.</p></div></section><section class="ws-card"><div class="ws-card-top"><h2>История версий</h2>${c.button('reload-exports', 'Обновить', 'refresh', state.busy)}</div><div data-ws-versions aria-live="polite"></div></section>`;
      ctx.update(data);
      history();
    }
    async function load() {
      state.loading = true;
      state.error = '';
      history();
      const token = ++state.request;
      try {
        const result = await ui.api(`/api/exports?month=${encodeURIComponent(month)}`);
        if (token !== state.request) return;
        state.items = [...result.items].sort((a, b) => Number(b.version) - Number(a.version));
      } catch (e) {
        if (token === state.request) state.error = e.message || 'Ошибка соединения';
      } finally {
        if (token === state.request) {
          state.loading = false;
          history();
        }
      }
    }
    async function save() {
      if (state.busy) return;
      state.busy = true;
      const saveBtn = container.querySelector('[data-action="create-export"]');
      saveBtn.disabled = true;
      saveBtn.textContent = 'Сохранение…';
      try {
        const item = await post(ui, '/api/exports', { month });
        ui.notify(`Версия ${item.version} сохранена`);
        if (container.isConnected) await ui.refresh();
      } catch (e) {
        ui.notify(e.message || 'Не удалось сохранить версию');
      } finally {
        state.busy = false;
        saveBtn.disabled = false;
        saveBtn.innerHTML = `${icon('plus')}Сохранить версию`;
      }
    }
    ctx.action = (action) => {
      if (action === 'reload-exports' && !state.busy) return ui.refresh();
      if (action === 'create-export') return save();
      if (action === 'next' || action === 'prev') {
        state.page += action === 'next' ? 1 : -1;
        history();
      }
    };
    state.request = 0;
    render();
    load();
  }
  function render(page, data, root, ui) {
    const container = document.createElement('div');
    container.className = 'ws';
    const ctx = { page, data, root, container, ui, state: {} };
    ctx.c = controls(ctx);
    root.replaceChildren(container);
    const handle = (fn) => {
      try {
        Promise.resolve(fn()).catch((e) => ui.notify(e.message || 'Не удалось выполнить действие'));
      } catch (e) {
        ui.notify(e.message || 'Не удалось выполнить действие');
      }
    };
    container.addEventListener('click', (e) => {
      const el = e.target.closest(
        '[data-action],[data-ws-pay],[data-ws-row],[data-fact-id],[data-program],[data-sync-source],[data-event-source]'
      );
      if (!el || !container.contains(el)) return;
      const d = el.dataset;
      if (d.action === 'close-modal') {
        el.closest('dialog')?.close();
        return;
      }
      if (d.wsPay || d.wsRow) {
        paymentDetail(ctx, d.wsPay || d.wsRow);
        return;
      }
      if (d.factId) {
        ctx.onFact?.(d.factKind, d.factId);
        return;
      }
      if (d.program !== undefined) {
        ctx.onProgram?.(d.program);
        return;
      }
      if (d.syncSource) {
        handle(() => ctx.onSync?.(d.syncSource));
        return;
      }
      if (d.eventSource) {
        ctx.onEvent?.(d.eventSource);
        return;
      }
      if (d.action) handle(() => ctx.action?.(d.action));
    });
    container.addEventListener('change', (e) => {
      if (e.target.dataset.field) ctx.change?.(e.target.dataset.field, e.target.value);
    });
    container.addEventListener('input', (e) => {
      if (e.target.dataset.field) ctx.input?.(e.target.dataset.field, e.target.value);
    });
    const pages = { payments, programs, sources, exports: exportsPage };
    pages[page]?.(ctx);
    return ctx.update;
  }
  window.Workspace = { render };
})();
