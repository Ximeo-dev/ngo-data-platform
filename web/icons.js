(() => {
  const paths = {
    overview:
      '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    chart: '<path d="M4 20V4m0 16h16M8 16v-4m5 4V7m5 9v-6"/>',
    wallet:
      '<path d="M3 8a2 2 0 0 1 2-2l11-3a1 1 0 0 1 1 1v2"/><path d="M20 9V8a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-1"/><path d="M21 10h-5a3 3 0 0 0 0 6h5z"/><path d="M16.5 13h.1"/>',
    programs: '<path d="m3 7 9-4 9 4-9 4-9-4Zm0 5 9 4 9-4M3 17l9 4 9-4"/>',
    database:
      '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v13c0 1.7 3.6 3 8 3s8-1.3 8-3v-13M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    download: '<path d="M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>',
    upload: '<path d="M12 16V4m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>',
    'arrow-right': '<path d="M4 12h16m-6-6 6 6-6 6"/>',
    'arrow-up-right': '<path d="M6 18 18 6M6 6h12v12"/>',
    'arrow-down-left': '<path d="M18 6 6 18m0-12v12h12"/>',
    'chevron-right': '<path d="m9 6 6 6-6 6"/>',
    'chevron-left': '<path d="m15 6-6 6 6 6"/>',
    'chevron-down': '<path d="m6 9 6 6 6-6"/>',
    copy: '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h3"/>',
    check: '<path d="m4 12 5 5L20 6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
    refresh: '<path d="M20 8a8 8 0 0 0-14-2L3 9m0-5v5h5m-4 7a8 8 0 0 0 14 2l3-3m0 5v-5h-5"/>',
    calendar:
      '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18m-14 4h3m3 0h3"/>',
    users:
      '<circle cx="9" cy="8" r="3.3"/><path d="M2.5 20v-1.5A5.5 5.5 0 0 1 8 13h2a5.5 5.5 0 0 1 5.5 5.5V20m.2-15a3.4 3.4 0 0 1 0 6.5m2.8 2.3a5 5 0 0 1 3 4.7V20"/>',
    heart: '<path d="M20.5 5.5a5 5 0 0 0-7 0L12 7l-1.5-1.5a5 5 0 0 0-7 7L12 21l8.5-8.5a5 5 0 0 0 0-7Z"/>',
    'trend-up': '<path d="m3 17 6-6 4 4 8-9m-6 0h6v6"/>',
    'trend-down': '<path d="m3 7 6 6 4-4 8 9m-6 0h6v-6"/>',
    coins:
      '<circle cx="11" cy="12" r="8"/><path d="M11 8v8m-2-2h4m-4-2h3a2 2 0 0 0 0-4h-1m6-4a8 8 0 0 1 2 14"/>',
    search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
    filter: '<path d="M3 6h18M6 12h12m-9 6h6"/>',
    file: '<path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Zm0 0v7h7M8 13h8m-8 4h6"/>',
    alert:
      '<path d="m10.5 4-8 14a1.5 1.5 0 0 0 1.3 2.3h16.4a1.5 1.5 0 0 0 1.3-2.3l-8-14a1.7 1.7 0 0 0-3 0Z"/><path d="M12 9v4m0 3v.1"/>',
    x: '<path d="m6 6 12 12M6 18 18 6"/>',
    plus: '<path d="M12 4v16M4 12h16"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v.1"/>',
    activity: '<path d="M2 12h4l3-8 5 16 3-8h5"/>',
    eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/>',
    link: '<path d="m10 14 4-4m-5 1 3-3m-5 5-1 1a3 3 0 0 0 4 4l3-3m-2-6 3-3a3 3 0 0 1 4 4l-1 1"/>',
    menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
    'check-circle': '<circle cx="12" cy="12" r="9"/><path d="m7.5 12 3 3 6-6"/>',
    undo: '<path d="M3 10h10a7 7 0 0 1 0 14m-5-19-5 5 5 5" transform="translate(0 -2)"/>',
    columns: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16m6-16v16"/>',
    history: '<path d="M3 10a9 9 0 1 1 1 7M3 4v6h6m3-4v6l4 2"/>',
    repeat: '<path d="m17 2 4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4m14-1v2a3 3 0 0 1-3 3H3"/>',
    folder: '<path d="M3 6a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
    list: '<path d="M8 5h12M8 12h12M8 19h12M3 5h.3M3 12h.3M3 19h.3"/>',
    compare: '<path d="M8 4v15m-4-4 4 4 4-4M16 20V5m-4 4 4-4 4 4"/>'
  };
  const sourceSymbols = { payments: 'wallet', programs: 'programs', crm: 'heart', traffic: 'chart' };
  window.sourceIcon = id => sourceSymbols[id] || 'database';
  window.icon = (name, size = 18) =>
    '<svg class="ico" width="' +
    Number(size) +
    '" height="' +
    Number(size) +
    '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    (paths[name] || paths.file) +
    '</svg>';
})();
