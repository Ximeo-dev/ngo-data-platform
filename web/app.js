(() => {
  'use strict';
  const $ = (sel) => document.querySelector(sel);
  const esc = (value) =>
    String(value ?? '').replace(
      /[&<>"']/g,
      (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]
    );
  const number = (n, digits = 0) =>
    new Intl.NumberFormat('ru-RU', { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(
      n
    );
  const money = (kopecks, decimals = false) => number(kopecks / 100, decimals ? 2 : 0) + ' ₽';
  const date = (iso) =>
    new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'Europe/Moscow' }).format(
      new Date(iso)
    );
  const monthLabel = (month) => {
    const txt = new Intl.DateTimeFormat('ru-RU', { month: 'long', year: 'numeric', timeZone: 'UTC' })
      .format(new Date(month + '-15T12:00:00Z'))
      .replace(/\s*г\.$/, '');
    return txt.charAt(0).toUpperCase() + txt.slice(1);
  };
  const timeLabel = (iso) =>
    iso
      ? new Intl.DateTimeFormat('ru-RU', {
          hour: '2-digit',
          minute: '2-digit',
          timeZone: 'Europe/Moscow'
        }).format(new Date(iso))
      : '—';
  const names = {
    data: [
      'Данные для Excel',
      'Данные для Excel',
      'Таблицы и витрины для самостоятельных расчётов',
      'columns'
    ],
    overview: ['Финансовый обзор', 'Обзор фонда', 'Финансы и результаты программ за месяц', 'overview'],
    payments: [
      'Платежи',
      'Реестр платежей',
      'Пожертвования, возвраты и комиссии платёжного кабинета',
      'wallet'
    ],
    programs: ['Программы', 'Программы фонда', 'Расходы и подтверждённая помощь семьям', 'programs'],
    sources: ['Источники', 'Источники данных', 'Состояние подключений и журнал загрузок', 'database'],
    exports: ['Архив отчётов', 'Архив отчётов', 'Месячные отчёты и их сохранённые версии', 'folder']
  };
  const palette = ['#235c43', '#7fa17b', '#b6cb9a', '#d9ad76', '#aa9db9'];
  const currentMonth = () => new Intl.DateTimeFormat('sv-SE', {
    year: 'numeric', month: '2-digit', timeZone: 'Europe/Moscow'
  }).format(new Date());
  const state = { page: 'data', month: currentMonth(), data: null, filters: {}, chart: 'total', token: 0 };
  let updateWorkspace;
  let timer;
  function notify(message) {
    const toast = $('#toast');
    toast.textContent = message;
    toast.classList.add('visible');
    clearTimeout(timer);
    timer = setTimeout(() => toast.classList.remove('visible'), 4400);
  }
  async function api(path, options = {}) {
    const res = await fetch(path, { cache: 'no-store', ...options });
    const result = await res.json();
    if (!res.ok) throw new Error(result.error || 'Ошибка чтения данных');
    return result;
  }
  function navigate(page, filters = {}, month = state.month) {
    const query = new URLSearchParams({ month, ...filters });
    const hash = '#' + page + '?' + query;
    if (location.hash === hash) route();
    else location.hash = hash;
  }
  function closeMenu() {
    $('#sidebar').classList.remove('open');
    $('#backdrop').classList.remove('show');
    $('#menu-button').setAttribute('aria-expanded', 'false');
  }
  function route() {
    const route = location.hash.slice(1).split('?');
    const page = Object.hasOwn(names, route[0]) ? route[0] : 'data';
    const params = new URLSearchParams(route[1] || '');
    const month = params.get('month') || state.month;
    params.delete('month');
    const moved = page !== state.page || month !== state.month;
    Object.assign(state, { page, month, filters: Object.fromEntries(params) });
    if (moved) window.scrollTo(0, 0);
    closeMenu();
    if ($('#reconcile').open) $('#reconcile').close();
    header();
    refresh();
  }
  function header() {
    const [label, title, desc] = names[state.page];
    document.title = title + ' · Рядом';
    $('#crumb').textContent = label;
    $('#page-title').textContent = title;
    $('#page-desc').textContent = desc;
    for (const [target, pages] of [
      ['#nav-main', ['data', 'sources', 'overview', 'payments', 'programs']],
      ['#nav-tools', ['exports']]
    ]) {
      $(target).innerHTML = pages
        .map(
          (key) =>
            '<a class="nav-item ' +
            (state.page === key ? 'active' : '') +
            '" ' +
            (state.page === key ? 'aria-current="page"' : '') +
            ' href="#' +
            key +
            '?month=' +
            encodeURIComponent(state.month) +
            '">' +
            icon(names[key][3], 18) +
            esc(names[key][0]) +
            '</a>'
        )
        .join('');
    }
    const months = state.data?.months || (/^\d{4}-(0[1-9]|1[0-2])$/.test(state.month) ? [state.month] : []);
    const actions = $('#head-actions');
    const picker = ['sources', 'data'].includes(state.page)
      ? ''
      : '<label class="period">' +
        icon('calendar', 16) +
        '<select id="month-select" aria-label="Отчётный месяц">' +
        [...months]
          .reverse()
          .map(
            (m) =>
              '<option value="' +
              esc(m) +
              '" ' +
              (m === state.month ? 'selected' : '') +
              '>' +
              esc(monthLabel(m)) +
              '</option>'
          )
          .join('') +
        '</select>' +
        icon('chevron-down', 13) +
        '</label>';
    actions.innerHTML =
      picker +
      (state.page === 'overview'
        ? '<a class="primary-btn" href="/api/download?month=' +
          encodeURIComponent(state.month) +
          '&amp;format=xlsx" download>' +
          icon('download', 16) +
          ' Скачать отчёт</a>'
        : '');
    $('#month-select')?.addEventListener('change', (e) => navigate(state.page, {}, e.target.value));
  }
  function sideStatus(data) {
    const ok = data.sources.every(s => s.status === 'ok');
    const latest = data.sources.map(s => s.last_success).filter(Boolean).sort().at(-1);
    $('#side-fresh').textContent = ok
      ? 'Последняя загрузка в ' + timeLabel(latest) + ' МСК'
      : 'Есть ошибка загрузки';
    $('.side-status .live-dot').style.background = ok ? '' : '#c88a42';
  }
  async function refresh() {
    const token = ++state.token;
    const root = $('#content');
    root.setAttribute('aria-busy', 'true');
    try {
      const data = await api('/api/snapshot?month=' + encodeURIComponent(state.month));
      if (token !== state.token) return;
      state.data = data;
      sideStatus(data);
      header();
      renderPage();
    } catch (e) {
      if (token !== state.token) return;
      state.data = null;
      updateWorkspace = null;
      root.innerHTML =
        '<section class="load-error"><h2>Не удалось открыть данные</h2><p>' +
        esc(e.message) +
        '</p><button class="outline-btn" id="retry">Повторить</button> <a class="text-btn" href="#overview?month=' + currentMonth() + '">К текущему месяцу</a></section>';
      $('#retry').onclick = refresh;
    } finally {
      if (token === state.token) root.setAttribute('aria-busy', 'false');
    }
  }
  async function refreshLivePayment() {
    const box = $('[data-live-receipt]');
    if (!box || box.dataset.loading) return;
    box.dataset.loading = 'true';
    const status = box.querySelector('[role="status"]');
    try {
      const { month, payment, event_seconds, sources } = await api('/api/live');
      if (!box.isConnected) return;
      sideStatus({ sources });
      for (const dot of document.querySelectorAll('[data-health]')) {
        const failed = sources.find(s => s.id === dot.dataset.health)?.status === 'error';
        dot.classList.toggle('error', failed);
        dot.title = failed ? 'Ошибка последней загрузки' : 'Загружен';
        dot.setAttribute('aria-label', dot.title);
      }
      const line = payment
        ? `${money(payment.amount, true)} · ${date(payment.date)}, ${payment.time.slice(0, 5)} МСК · ${payment.id}`
        : 'Ожидаем первое пожертвование за месяц';
      const message = event_seconds ? line : (payment ? line + '. ' : '') + 'Автогенерация выключена';
      if (message !== status.textContent) status.textContent = message;
      const link = box.querySelector('a');
      link.href = '#payments?month=' + encodeURIComponent(month);
      link.hidden = false;
    } catch {
      if (!box.isConnected) return;
      status.textContent = 'Не удалось проверить поступления';
      $('#side-fresh').textContent = 'Нет связи с сервером';
      $('.side-status .live-dot').style.background = '#c88a42';
    } finally {
      delete box.dataset.loading;
    }
  }
  function renderPage() {
    updateWorkspace = null;
    if (state.page === 'data') window.renderCatalog($('#content'), state.data, { icon, esc, api, refreshLivePayment });
    else if (state.page === 'overview') overview(state.data);
    else
      updateWorkspace = Workspace.render(state.page, state.data, $('#content'), {
        icon,
        esc,
        money,
        date,
        notify,
        navigate,
        refresh,
        api,
        month: state.month,
        filters: state.filters
      });
  }
  function summarize(data) {
    const paid = data.payments.filter((p) => p.status === 'paid' && p.kind === 'payment');
    const refunds = data.payments.filter((p) => p.status === 'paid' && p.kind === 'refund');
    const byChannel = new Map();
    for (const p of paid) byChannel.set(p.channel, (byChannel.get(p.channel) || 0) + p.amount);
    const gross = paid.reduce((s, p) => s + p.amount, 0);
    return {
      net: paid.reduce((s, p) => s + p.amount - p.fee, 0) - refunds.reduce((s, p) => s + p.amount, 0),
      expenses_total: data.expenses.reduce((s, e) => s + e.amount, 0),
      donations: paid.length,
      families: new Set(data.aid.map((a) => a.family_id)).size,
      gross,
      channels: [...byChannel.entries()].sort((a, b) => b[1] - a[1])
    };
  }
  function change(current, previous, positive) {
    if (!previous) return '<span>Нет сравнения за прошлый месяц</span>';
    const diff = ((current - previous) / Math.abs(previous)) * 100;
    if (diff === 0) return '<span class="change neutral">0,0%</span><span>к прошлому месяцу</span>';
    return (
      '<span class="change ' +
      (diff * positive < 0 ? 'neutral' : '') +
      '">' +
      icon(diff < 0 ? 'trend-down' : 'trend-up', 12) +
      (diff > 0 ? '+' : '') +
      number(diff, 1) +
      '%</span><span>к прошлому месяцу</span>'
    );
  }
  function metric(label, key, ico, tone, data, sum, positive, moneyValue) {
    let v = moneyValue ? number(sum[key] / 100, Number.isInteger(sum[key] / 100) ? 0 : 2) : number(sum[key]);
    const art =
      tone === 'featured'
        ? '<svg class="metric-art" viewBox="0 0 120 90" fill="none" aria-hidden="true">' +
          Array.from(
            { length: 11 },
            (_, i) =>
              '<path d="M' +
              (15 + i * 5) +
              ' 94C' +
              (12 + i * 4) +
              ' 45 ' +
              (60 + i * 5) +
              ' 73 ' +
              (128 + i * 3) +
              ' ' +
              (4 + i * 4) +
              '" stroke="currentColor" stroke-width="1"/>'
          ).join('') +
          '</svg>'
        : '';
    return (
      '<article class="metric ' +
      (tone === 'featured' ? 'featured' : '') +
      '">' +
      art +
      '<div class="metric-top">' +
      esc(label) +
      '<span class="metric-icon" data-tone="' +
      tone +
      '">' +
      icon(ico, 17) +
      '</span></div><strong class="metric-value">' +
      v +
      (moneyValue ? ' <small>₽</small>' : '') +
      '</strong><div class="metric-foot">' +
      change(sum[key], data.previous[key], positive) +
      '</div></article>'
    );
  }
  function dailySeries(data) {
    const [y, m] = data.month.split('-').map(Number);
    const days = new Date(Date.UTC(y, m, 0)).getUTCDate();
    const arr = Array.from({ length: days }, (_, i) => ({ day: i + 1, income: 0, expense: 0 }));
    let through = data.today.startsWith(data.month) ? Number(data.today.slice(-2)) : days;
    function dayOf(row) {
      const day = Number(row.date.slice(-2));
      through = Math.max(through, day);
      return arr[day - 1];
    }
    for (const p of data.payments)
      if (p.status === 'paid') dayOf(p).income += p.kind === 'refund' ? -p.amount : p.amount - p.fee;
    for (const e of data.expenses) dayOf(e).expense += e.amount;
    arr.length = through;
    if (state.chart === 'total') {
      for (let i = 1; i < arr.length; i++) {
        arr[i].income += arr[i - 1].income;
        arr[i].expense += arr[i - 1].expense;
      }
    }
    return arr;
  }
  function chart(data, arr) {
    const container = $('.plot-wrap');
    const w = container ? Math.max(240, container.clientWidth - 26) : 580;
    const h = 207,
      left = 50,
      top = 13,
      right = 12,
      base = 178;
    const max = Math.max(100, ...arr.flatMap((v) => [v.income, v.expense]));
    const min = Math.min(0, ...arr.flatMap((v) => [v.income, v.expense]));
    const raw = (max - min) / 4;
    const power = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].find((s) => s * power >= raw) * power;
    const low = Math.floor(min / step) * step,
      high = Math.ceil(max / step) * step;
    const spacing = (w - left - right) / Math.max(1, arr.length - 1);
    const x = (i) => left + (arr.length === 1 ? 0.5 : i) * spacing;
    const y = (n) => base - ((n - low) / (high - low)) * (base - top);
    const path = (key) =>
      arr.map((r, i) => (i ? 'L' : 'M') + x(i).toFixed(2) + ' ' + y(r[key]).toFixed(2)).join('');
    let grid = '';
    for (let n = low; n <= high; n += step) {
      const label =
        Math.abs(n) >= 100000
          ? number(n / 100000, Number.isInteger(n / 100000) ? 0 : 1) + ' тыс.'
          : number(n / 100);
      grid +=
        '<path d="M' +
        left +
        ' ' +
        y(n) +
        'H' +
        (w - right) +
        '" stroke="#e0e6dc" stroke-dasharray="3 4"/><text x="' +
        (left - 9) +
        '" y="' +
        (y(n) + 3.5) +
        '" text-anchor="end">' +
        label +
        '</text>';
    }
    const tickCount = Math.min(arr.length, Math.max(2, Math.floor((w - left - right) / 70) + 1), 7);
    const ticks = Array.from({ length: tickCount }, (_, i) =>
      Math.round(i * (arr.length - 1) / Math.max(1, tickCount - 1))
    );
    const axis = ticks
      .map(
        (i, idx) =>
          '<text x="' +
          x(i) +
          '" y="' +
          (h - 5) +
          '" text-anchor="' +
          (ticks.length === 1 ? 'middle' : idx === ticks.length - 1 ? 'end' : idx === 0 ? 'start' : 'middle') +
          '">' +
          (i === 0 || idx === ticks.length - 1
            ? esc(date(data.month + '-' + String(i + 1).padStart(2, '0')))
            : String(i + 1).padStart(2, '0')) +
          '</text>'
      )
      .join('');
    const hits = arr
      .map(
        (r, i) =>
          '<rect class="plot-hit" tabindex="0" role="button" aria-label="' +
          esc(
            date(data.month + '-' + String(r.day).padStart(2, '0')) +
              ' — поступления ' +
              money(r.income, true) +
              ', расходы ' +
              money(r.expense, true) +
              '. Открыть платежи дня.'
          ) +
          '" data-day="' +
          i +
          '" x="' +
          Math.max(left, x(i) - spacing / 2) +
          '" width="' +
          spacing * (arr.length > 1 && (i === 0 || i === arr.length - 1) ? 0.5 : 1) +
          '" y="' +
          top +
          '" height="' +
          (base - top) +
          '"/>'
      )
      .join('');
    return (
      '<svg class="plot" viewBox="0 0 ' +
      w +
      ' ' +
      h +
      '" preserveAspectRatio="none" aria-label="График поступлений и расходов"><defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#92b78f" stop-opacity=".36"/><stop offset="100%" stop-color="#b3cfa9" stop-opacity=".06"/></linearGradient></defs>' +
      grid +
      '<path d="' +
      path('income') +
      ' L' +
      x(arr.length - 1) +
      ' ' +
      y(0) +
      ' L' +
      left +
      ' ' +
      y(0) +
      ' Z" fill="url(#area)"/><path d="' +
      path('income') +
      '" fill="none" stroke="#2d724b" stroke-width="2.8" vector-effect="non-scaling-stroke" stroke-linejoin="round"/><path d="' +
      path('expense') +
      '" fill="none" stroke="#b89969" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-dasharray="5 4"/><circle cx="' +
      x(arr.length - 1) +
      '" cy="' +
      y(arr.at(-1).income) +
      '" r="3.6" fill="#326e4b" stroke="white" stroke-width="1.5"/>' +
      axis +
      hits +
      '</svg><div class="chart-tip" hidden></div>'
    );
  }
  function channelContent(sum) {
    let offset = 0;
    const arcs = sum.channels
      .map(([, value], i) => {
        const part = sum.gross ? (100 * value) / sum.gross : 0;
        const arc =
          '<circle cx="64" cy="64" r="49" pathLength="100" stroke="' +
          palette[i % palette.length] +
          '" stroke-width="15" fill="none" stroke-dasharray="' +
          Math.max(0, part - 1) +
          ' ' +
          (100 - Math.max(0, part - 1)) +
          '" stroke-dashoffset="' +
          -offset +
          '"/>';
        offset += part;
        return arc;
      })
      .join('');
    return (
      '<div class="ring-wrap"><svg class="ring" viewBox="0 0 128 128" aria-hidden="true"><circle cx="64" cy="64" r="49" fill="none" stroke="#eff3ed" stroke-width="15"/>' +
      arcs +
      '</svg><div class="ring-text"><strong>' +
      number(sum.donations) +
      '</strong><span>платежей</span></div></div><div class="channel-list">' +
      sum.channels
        .map(
          ([name, total], i) =>
            '<button class="channel-row" data-channel="' +
            esc(name) +
            '" title="Открыть пожертвования канала"><i style="background:' +
            palette[i % palette.length] +
            '"></i><span>' +
            esc(name) +
            '</span><strong>' +
            money(total) +
            '</strong><small>' +
            number((total / sum.gross) * 100, 1) +
            '%</small></button>'
        )
        .join('') +
      '</div>'
    );
  }
  function statusTag(p) {
    const code = p.kind === 'refund' ? 'refund' : p.status;
    return (
      '<span class="mini-state ' +
      code +
      '"><i></i>' +
      ({ paid: 'Проведён', pending: 'В обработке', failed: 'Ошибка', refund: 'Возврат' }[code] || esc(code)) +
      '</span>'
    );
  }
  function recent(data) {
    const rows = data.payments
      .slice(0, 5)
      .map(
        (p) =>
          '<tr><td><button class="row-link" data-payment="' +
          esc(p.id) +
          '">' +
          esc(p.id) +
          '</button></td><td>' +
          esc(date(p.date)) +
          '</td><td>' +
          esc(p.program) +
          '</td><td>' +
          esc(p.channel) +
          '</td><td>' +
          statusTag(p) +
          '</td><td><b>' +
          (p.kind === 'refund' ? '−' : '') +
          money(p.amount) +
          '</b></td></tr>'
      )
      .join('');
    return (
      '<section class="dash-card recent"><div class="panel-head"><div><h2>Последние операции</h2></div><button class="text-btn" data-page="payments">Все платежи ' +
      icon('arrow-right', 14) +
      '</button></div><div class="table-scroll"><table class="recent-table"><thead><tr><th>Операция</th><th>Дата</th><th>Программа</th><th>Канал</th><th>Статус</th><th>Сумма</th></tr></thead><tbody>' +
      rows +
      '</tbody></table></div></section>'
    );
  }
  function overview(data) {
    const sum = summarize(data);
    const failed = data.sources.filter((s) => s.status === 'error');
    const arr = dailySeries(data);
    const lastDate = data.month + '-' + String(arr.length).padStart(2, '0');
    $('#page-desc').textContent = data.today.startsWith(data.month)
      ? 'По ' + date(lastDate) + ' включительно · сравнение с итогом за весь прошлый месяц'
      : names.overview[2];
    $('#content').innerHTML =
      (failed.length
        ? '<div class="warning-bar">' +
          icon('alert', 18) +
          '<span>' +
          'Ошибка загрузки.' +
          ' На экране последняя полная версия данных.</span><a href="#sources">К источникам</a></div>'
        : '') +
      '<div class="metrics">' +
      metric('Чистые поступления', 'net', 'wallet', 'featured', data, sum, 1, true) +
      metric('Расходы программ', 'expenses_total', 'arrow-up-right', 'ochre', data, sum, -1, true) +
      metric('Пожертвования', 'donations', 'heart', 'green', data, sum, 1, false) +
      metric('Семьи, получившие помощь', 'families', 'users', 'lilac', data, sum, 1, false) +
      '</div>' +
      '<div class="analytics-grid"><section class="dash-card"><div class="panel-head"><div><h2>Движение средств</h2><div class="panel-sub">Поступления к зачислению и расходы</div></div><div class="segment" role="group" aria-label="Режим графика"><button data-chart="total" class="' +
      (state.chart === 'total' ? 'selected' : '') +
      '" aria-pressed="' +
      (state.chart === 'total') +
      '">Накопительно</button><button data-chart="daily" class="' +
      (state.chart === 'daily' ? 'selected' : '') +
      '" aria-pressed="' +
      (state.chart === 'daily') +
      '">За день</button></div></div><div class="plot-wrap"></div><div class="chart-foot"><span class="legend"><i style="background:#367449"></i>Поступления</span><span class="legend"><i style="background:#b89969"></i>Расходы</span><button class="text-btn" style="margin-left:auto" data-reconcile>Сверить месяц ' +
      icon('chevron-right', 13) +
      '</button></div></section>' +
      '<section class="dash-card"><div class="panel-head"><div><h2>Каналы пожертвований</h2><div class="panel-sub">До комиссий и возвратов</div></div></div><div class="channels-body">' +
      channelContent(sum) +
      '</div></section></div>' +
      recent(data) +
      '<div class="overview-foot"><span>' +
      icon('clock', 14) +
      ' Время загрузок — московское</span><button class="text-btn" data-page="sources">Журнал загрузок ' +
      icon('arrow-right', 14) +
      '</button></div>';
    $('.plot-wrap').innerHTML = chart(data, arr);
    const tip = $('.chart-tip');
    function showTip(el) {
      const r = arr[Number(el.dataset.day)],
        pos = el.getBoundingClientRect(),
        parent = $('.plot-wrap').getBoundingClientRect();
      tip.innerHTML =
        '<b>' +
        esc(date(data.month + '-' + String(r.day).padStart(2, '0'))) +
        '</b><br>Поступления ' +
        money(r.income, true) +
        '<br>Расходы ' +
        money(r.expense, true);
      tip.hidden = false;
      tip.style.left =
        Math.min(Math.max(0, pos.left - parent.left - 40), parent.width - tip.offsetWidth - 5) + 'px';
      tip.style.top = '12px';
    }
    $('#content')
      .querySelectorAll('[data-day]')
      .forEach((el) => {
        el.onpointerenter = el.onfocus = () => showTip(el);
        el.onpointerleave = el.onblur = () => {
          tip.hidden = true;
        };
        el.onkeydown = (e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
          }
        };
      });
  }
  async function reconcile() {
    const dialog = $('#reconcile'),
      body = $('#reconcile-body');
    const month = state.month;
    body.textContent = 'Сверяем операции учебного кабинета с реестром фонда…';
    dialog.showModal();
    try {
      const result = await api('/api/reconcile?month=' + encodeURIComponent(month));
      if (!dialog.open || month !== state.month) return;
      body.innerHTML =
        '<div class="check-title ' +
        (result.ok ? '' : 'diff') +
        '">' +
        icon(result.ok ? 'check-circle' : 'alert', 19) +
        (result.ok ? 'Все показатели совпадают' : 'Есть расхождения') +
        '</div><p>' +
        esc(monthLabel(month)) +
        ' · ' +
        (result.ok
          ? 'В реестре отражены данные учебного платёжного кабинета.'
          : 'Откройте источники и загрузите ожидающие изменения.') +
        '</p><table class="recon-table"><thead><tr><th>Показатель</th><th>Кабинет</th><th>Реестр фонда</th></tr></thead><tbody>' +
        result.rows
          .map(
            (r) =>
              '<tr><td>' +
              esc(r.label) +
              '</td><td>' +
              esc(r.unit === 'money' ? money(r.source, true) : number(r.source)) +
              '</td><td>' +
              esc(r.unit === 'money' ? money(r.published, true) : number(r.published)) +
              '</td></tr>'
          )
          .join('') +
        '</tbody></table>';
    } catch (e) {
      body.textContent = e.message;
    }
  }
  document.querySelectorAll('[data-icon]').forEach((el) => {
    el.innerHTML = icon(el.dataset.icon, el.closest('.breadcrumb') ? 12 : 17);
  });
  $('#content').addEventListener('click', (e) => {
    if (state.page !== 'overview') return;
    const el = e.target.closest('button,[data-day]');
    if (!el) return;
    const d = el.dataset;
    if (d.page) navigate(d.page);
    else if (d.chart) {
      state.chart = d.chart;
      overview(state.data);
      $('#content')
        .querySelector('[data-chart="' + d.chart + '"]')
        .focus({ preventScroll: true });
    } else if (d.payment) navigate('payments', { id: d.payment });
    else if (d.channel) navigate('payments', { channel: d.channel, status: 'paid', kind: 'payment' });
    else if (d.day !== undefined)
      navigate('payments', { date: state.month + '-' + String(Number(d.day) + 1).padStart(2, '0') });
    else if (d.reconcile !== undefined) reconcile();
  });
  $('#close-dialog').onclick = () => $('#reconcile').close();
  $('#reconcile').addEventListener('click', (e) => {
    if (e.target === $('#reconcile')) {
      const b = e.target.getBoundingClientRect();
      if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom)
        e.target.close();
    }
  });
  $('#menu-button').onclick = () => {
    const open = $('#sidebar').classList.toggle('open');
    $('#backdrop').classList.toggle('show', open);
    $('#menu-button').setAttribute('aria-expanded', String(open));
  };
  $('#backdrop').onclick = closeMenu;
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeMenu();
  });
  window.addEventListener('hashchange', route);
  route();
  let resizeTimer;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (state.page === 'overview' && state.data && $('.plot-wrap')) overview(state.data);
    }, 160);
  });
  let checking = false;
  setInterval(async () => {
    if (!document.hidden && state.page === 'data') {
      await refreshLivePayment();
      return;
    }
    if (
      checking ||
      document.hidden ||
      !state.data ||
      document.querySelector('dialog[open]') ||
      $('#content').getAttribute('aria-busy') === 'true' ||
      document.activeElement?.closest('.plot')
    )
      return;
    checking = true;
    const token = state.token,
      page = state.page;
    try {
      const data = await api('/api/snapshot?month=' + encodeURIComponent(state.month));
      if (token !== state.token || page !== state.page || document.querySelector('dialog[open]')) return;
      const changed = data.revision !== state.data.revision || data.runs[0]?.id !== state.data.runs[0]?.id ||
        data.today !== state.data.today;
      sideStatus(data);
      if (changed) {
        const monthsChanged = data.months.join() !== state.data.months.join();
        const repaint = page === 'sources' || data.today !== state.data.today ||
          (page === 'programs'
            ? JSON.stringify([data.expenses, data.aid]) !== JSON.stringify([state.data.expenses, state.data.aid])
            : data.revision !== state.data.revision ||
              data.sources.some((s, i) => s.status !== state.data.sources[i]?.status));
        state.data = data;
        if (monthsChanged) header();
        if (repaint && updateWorkspace) updateWorkspace(data);
        else if (repaint) renderPage();
      }
    } catch {
      if (token !== state.token) return;
      $('#side-fresh').textContent = 'Нет связи с сервером';
      $('.side-status .live-dot').style.background = '#c88a42';
    } finally {
      checking = false;
    }
  }, 6000);
})();
