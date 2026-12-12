/* Catalogue of PostgreSQL views made available to employees' workbooks. */
window.renderCatalog = async function (root, snapshot, ui) {
  const { esc, icon, api } = ui;
  const panel = document.createElement('div');
  panel.className = 'catalog-page';
  root.replaceChildren(panel);
  const localMac = /mac/i.test(navigator.platform || navigator.userAgent);
  let mode = localMac ? 'mac' : 'postgres';
  let selected = 'campaign_performance';
  let sequence = 0;
  panel.innerHTML = '<div class="loading">Загружаем каталог PostgreSQL…</div>';
  try {
    const catalog = await api('/api/catalog');
    if (!panel.isConnected) return;
    const tables = catalog.tables;
    function connection() {
      const mac = mode === 'mac';
      const box = panel.querySelector('#connection-detail');
      const localFeeds = ['http://127.0.0.1:8765/odata/', 'http://localhost:8765/odata/'];
      const nativeSupported = !mac || localFeeds.includes(catalog.odata);
      const action = nativeSupported
        ? `<a class="primary-btn" href="/api/workbook?mode=${mode}" download>${icon('download', 16)} Скачать рабочую книгу</a>`
        : `<button type="button" class="primary-btn" data-setup>${icon('link', 16)} Подключить в Excel</button>`;
      const wasOpen = box.querySelector('details')?.open || false;
      const selectedMode = mode;
      const detail = mac
        ? `<p>В Excel нажмите «Данные → Обновить всё», выберите «Базовый» и введите реквизиты для OData.</p>
           <dl><dt>Адрес канала</dt><dd><code>${esc(catalog.odata)}</code></dd></dl>`
        : `<p>В Excel нажмите «Данные → Обновить всё», выберите «База данных» и введите реквизиты для PostgreSQL.</p>
           <dl><dt>Сервер</dt><dd><code>${esc(catalog.server)}</code></dd><dt>База данных</dt><dd><code>${esc(catalog.database)}</code></dd><dt>Схема</dt><dd><code>analytics</code></dd></dl>`;
      box.innerHTML = `<div class="connection-actions">${action}
        <span class="connection-path">${mac ? 'Power Query · OData' : 'Power Query · PostgreSQL'}</span></div>
        <details><summary>Как подключиться</summary>${detail}
        <div class="excel-credentials" aria-live="polite"></div>
        ${nativeSupported ? '' : '<p>Для этого адреса откройте «Данные → Получить данные → Канал OData», укажите адрес выше и выберите таблицы в навигаторе. Сохраните полученную книгу.</p>'}
        ${mac ? '<p>Если Excel запомнил «Анонимный», откройте «Данные → Получить данные → Параметры источников данных» и очистите разрешения для этого канала. При обновлении выберите «Базовый».</p>' : ''}
        </details>`;
      const details = box.querySelector('details');
      const credentials = details.querySelector('.excel-credentials');
      details.addEventListener('toggle', async () => {
        credentials.replaceChildren();
        if (!details.open) return;
        credentials.textContent = 'Загружаем реквизиты…';
        try {
          const value = await api('/api/excel-credentials?mode=' + selectedMode);
          if (!details.open || !details.isConnected) return;
          if (value.message) {
            credentials.textContent = value.message;
            return;
          }
          credentials.innerHTML = `<dl>${[['Логин', value.login], ['Пароль', value.password]].map(([label, text]) =>
            `<dt>${label}</dt><dd><code>${esc(text)}</code><button type="button" class="icon-btn" title="Скопировать ${label.toLowerCase()}" aria-label="Скопировать ${label.toLowerCase()}">${icon('copy', 14)}</button></dd>`).join('')}</dl>`;
          credentials.querySelectorAll('button').forEach(button => {
            button.onclick = async () => {
              const field = button.previousElementSibling;
              try {
                await navigator.clipboard.writeText(field.textContent);
                button.innerHTML = icon('check', 14);
                button.setAttribute('aria-label', 'Скопировано');
              } catch {
                const range = document.createRange();
                range.selectNodeContents(field);
                const selection = window.getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
              }
            };
          });
        } catch (e) {
          if (details.open) credentials.textContent = e.message;
        }
      });
      details.open = wasOpen;
      box.querySelector('.connection-actions :is(a, button)').addEventListener('click', () => {
        details.open = true;
      });
      panel.querySelectorAll('[data-os]').forEach((el) => {
        const active = el.dataset.os === mode;
        el.classList.toggle('selected', active);
        el.setAttribute('aria-pressed', String(active));
      });
    }
    function display(value, type) {
      if (value === null || value === undefined) return '—';
      if (type === 'decimal')
        return Number(value).toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      if (type === 'boolean') return value ? 'Да' : 'Нет';
      if (type === 'date') return new Date(String(value) + 'T12:00:00Z').toLocaleDateString('ru-RU');
      return String(value);
    }
    async function preview() {
      const key = selected,
        current = ++sequence,
        spec = tables[key];
      const previewBox = panel.querySelector('#view-preview');
      panel
        .querySelectorAll('[data-view]')
        .forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === key)));
      previewBox.innerHTML = `<div class="catalog-preview-title"><div><h3>${esc(spec.title)}</h3><code>analytics.${esc(key)}</code></div>
        <div class="catalog-tools"><button class="icon-btn" type="button" data-reload-view title="Обновить предпросмотр" aria-label="Обновить предпросмотр">${icon('refresh', 15)}</button>
        <a class="outline-btn" href="/api/tables/${key}?format=csv" download>${icon('download', 14)} CSV</a></div></div>
        <p class="catalog-desc">${esc(spec.description)}</p><div class="catalog-grain">${icon('list', 14)} ${esc(spec.grain)}</div>
        <div class="catalog-sample" aria-live="polite">Загрузка строк…</div>`;
      const sample = previewBox.querySelector('.catalog-sample');
      try {
        const payload = await api('/api/tables/' + key);
        if (sequence !== current || !sample.isConnected) return;
        sample.innerHTML = `<div class="catalog-scroll" tabindex="0" aria-label="Пример строк представления"><table class="recent-table"><thead><tr>${spec.columns.map((c) => `<th class="${['decimal', 'integer'].includes(c.type) ? 'numeric' : ''}">${esc(c.label)}</th>`).join('')}</tr></thead><tbody>${payload.rows.map((row) => `<tr>${spec.columns.map((c) => `<td class="${['decimal', 'integer'].includes(c.type) ? 'numeric' : ''}">${esc(display(row[c.name], c.type))}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
          <div class="sample-note">Предпросмотр · ${payload.rows.length} строк из PostgreSQL. В Excel и CSV доступны все строки.</div>
          <details class="m-query"><summary>Добавить эту таблицу в свою книгу Excel</summary>
          <p>Откройте пустой запрос Power Query в Excel и вставьте код в расширенный редактор. Выберите «Закрыть и загрузить». При запросе доступа ${mode === 'mac' ? 'выберите «Базовый» и введите реквизиты из раздела «Как подключиться»' : 'выберите «База данных» и введите данные читателя PostgreSQL'}.</p>
          <label>Запрос M · ${mode === 'mac' ? 'Mac, OData' : 'Windows, PostgreSQL'}
          <textarea aria-label="Запрос Power Query" readonly rows="4"></textarea></label>
          <button type="button" class="outline-btn" data-copy-m>Скопировать запрос</button></details>`;
        const details = sample.querySelector('.m-query');
        const text = details.querySelector('textarea');
        details.addEventListener('toggle', async () => {
          if (!details.open || text.value) return;
          try {
            const result = await api('/api/tables/' + key + '?format=m&mode=' + mode);
            text.value = result.query;
          } catch (e) {
            text.placeholder = e.message;
          }
        });
        details.querySelector('button').onclick = async (e) => {
          if (!text.value) return;
          try {
            await navigator.clipboard.writeText(text.value);
            details.querySelector('button').textContent = 'Скопировано';
          } catch {
            text.focus();
            text.select();
          }
        };
      } catch (e) {
        if (sample.isConnected) sample.textContent = e.message;
      }
    }
    const sourceNodes = snapshot.sources.map(source => {
      const problem = source.status === 'error';
      return `<li><a href="#sources"><span class="source-mark" data-source="${esc(source.id)}">${icon(sourceIcon(source.id), 16)}</span>
        <span class="source-name">${esc(source.model)}</span><span class="source-format">${esc(source.format.split(' · ').pop())}</span>
        <span data-health="${esc(source.id)}" class="source-dot${problem ? ' error' : ''}" role="img" aria-label="${problem ? 'Ошибка последней загрузки' : 'Загружен'}" title="${problem ? 'Ошибка последней загрузки' : 'Загружен'}"></span></a></li>`;
    }).join('');
    const summaryViews = ['campaign_performance', 'monthly_finance', 'monthly_channels'];
    const groups = [
      ['Сводные таблицы', summaryViews],
      ['Детальные данные', Object.keys(tables).filter(key => !summaryViews.includes(key))]
    ];
    const viewButtons = groups.map(([name, keys]) =>
      `<h3>${name}</h3>` + keys.map(key =>
        `<button class="view-choice" type="button" data-view="${key}"><span>${esc(tables[key].title)}</span>${icon('arrow-right', 14)}</button>`).join('')
    ).join('');
    const viewOptions = groups.map(([name, keys]) =>
      `<optgroup label="${name}">${keys.map(key => `<option value="${key}">${esc(tables[key].title)}</option>`).join('')}</optgroup>`
    ).join('');
    panel.innerHTML = `<section class="book-card">
      <div class="book-intro"><div class="book-still" aria-hidden="true"><div class="book-cover"><i class="book-ribbon"></i><b>XLSX</b><i class="cover-grid"></i></div></div>
        <div class="book-copy"><h2>Рабочая книга сотрудника</h2>
          <p>Платежи, финансы и кампании в одной книге. Обновляйте таблицы в Excel и ведите свои расчёты на отдельном листе.</p>
          <div class="segment" role="group" aria-label="Версия Excel"><button data-os="mac">Для Mac</button><button data-os="postgres">Для Windows</button></div>
        </div></div>
      <div id="connection-detail"></div></section>
      <section class="collection-card"><div class="collection-title"><h2>Источники фонда</h2><span class="source-count">${snapshot.sources.length}</span></div>
        <ul class="source-list">${sourceNodes}</ul>
        <a class="source-journal" href="#sources">Открыть журнал загрузок ${icon('arrow-right', 16)}</a>
        <div class="live-receipt" data-live-receipt><strong>Последнее учебное пожертвование</strong>
          <span role="status">Проверяем поступления…</span>
          <a class="source-journal" hidden>Платежи текущего месяца ${icon('arrow-right', 16)}</a></div></section>
      <section class="catalog-views"><div class="catalog-heading"><h2>Каталог таблиц</h2><span>${Object.keys(tables).length} представлений · PostgreSQL</span></div>
        <div class="catalog-split"><div class="view-list">${viewButtons}</div>
          <label class="view-picker">Таблица<select aria-label="Таблица для предпросмотра">${viewOptions}</select></label>
          <div id="view-preview"></div></div></section>`;
    panel.querySelector('.view-picker select').addEventListener('change', event => {
      selected = event.target.value;
      preview();
    });
    panel.addEventListener('click', (e) => {
      if (e.target.closest('[data-reload-view]')) {
        preview();
        return;
      }
      const os = e.target.closest('[data-os]'),
        view = e.target.closest('[data-view]');
      if (os) {
        mode = os.dataset.os;
        connection();
        preview();
      }
      if (view) {
        selected = view.dataset.view;
        panel.querySelector('.view-picker select').value = selected;
        preview();
      }
    });
    ui.refreshLivePayment();
    connection();
    await preview();
  } catch (e) {
    panel.textContent = e.message;
  }
};
