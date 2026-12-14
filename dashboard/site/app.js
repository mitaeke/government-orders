// Orders won by Indian listed companies: filters, totals, charts and the orders table.

// -- worked-out values ------------------------------------------------------------------------------
dash.calc('scope', {
  inputs: ['orders'],
  title: 'Orders matching the search',
  description: 'Published orders whose company or buyer contains the search text, and only new orders when that box is ticked',
  fn: (orders) => {
    const p = dash.params();
    const q = String(p.q || '').trim().toLowerCase();
    return (orders || []).filter((r) => (!p.new_only || r.new_order === true)
      && (!q || String(r.company || '').toLowerCase().includes(q) || String(r.buyer || '').toLowerCase().includes(q)
        || String(r.buyer_group || '').toLowerCase().includes(q)));
  },
});

dash.calc('view', {
  inputs: ['scope'],
  title: 'Orders in view',
  description: 'Orders matching the search, the section tab, the size band and the no-value box',
  fn: (scope) => {
    const p = dash.params();
    return (scope || []).filter((r) => (!p.section || r.section === p.section)
      && (!p.band || r.size_band === p.band)
      && (p.undisclosed !== false || r.size_band !== 'undisclosed'));
  },
});

dash.calc('by_section', {
  inputs: ['scope'],
  title: 'Orders by section',
  description: 'Orders and disclosed value (stated amounts only) in each section, for the size and search filters in use',
  fn: (scope) => {
    const p = dash.params();
    const rows = (scope || []).filter((r) => (!p.band || r.size_band === p.band)
      && (p.undisclosed !== false || r.size_band !== 'undisclosed'));
    const out = [['all', 'All'], ['government', 'Government'], ['private', 'Other private'],
      ['international', 'International'], ['mixed', 'Mixed / unclassified']]
      .map(([section, label]) => ({ section, label, orders: 0, value_cr: 0 }));
    for (const r of rows) {
      for (const o of out) {
        if (o.section !== 'all' && o.section !== r.section) continue;
        o.orders += 1;
        if (typeof r.value_cr === 'number' && !r.banded) o.value_cr += r.value_cr;
      }
    }
    return out.map((o) => ({ ...o, value_cr: Math.round(o.value_cr * 100) / 100 }));
  },
});

dash.calc('by_band', {
  inputs: ['scope'],
  title: 'Orders by size',
  description: 'Orders in each size band, in ₹ crore (the middle of a range for orders given as one), for the section and search in use',
  fn: (scope) => {
    const p = dash.params();
    const bands = [['lt10', '< 10'], ['10-50', '10–50'], ['50-100', '50–100'], ['100-500', '100–500'],
      ['500-1k', '500–1k'], ['1k-5k', '1k–5k'], ['gt5k', '> 5k'], ['undisclosed', 'No value']];
    const rows = (scope || []).filter((r) => !p.section || r.section === p.section);
    return bands.filter(([band]) => band !== 'undisclosed' || p.undisclosed !== false).map(([band, label]) => {
      const inBand = rows.filter((r) => r.size_band === band);
      const value = inBand.reduce((a, r) => a + (typeof r.value_cr === 'number' && !r.banded ? r.value_cr : 0), 0);
      return { band, label, orders: inBand.length, value_cr: Math.round(value * 100) / 100 };
    });
  },
});

dash.calc('buyers', {
  inputs: ['view'],
  title: 'Largest named buyers',
  description: 'The eight named buyers with the most disclosed value (stated amounts only) among the orders in view',
  fn: (view) => {
    const m = new Map();
    for (const r of view || []) {
      if (!r.buyer_named || !r.buyer_group || typeof r.value_cr !== 'number' || r.banded) continue;
      const o = m.get(r.buyer_group) || { buyer: r.buyer_group, section: r.section, orders: 0, value_cr: 0 };
      o.orders += 1;
      o.value_cr += r.value_cr;
      m.set(r.buyer_group, o);
    }
    return [...m.values()].sort((a, b) => b.value_cr - a.value_cr).slice(0, 8)
      .map((o) => ({ ...o, value_cr: Math.round(o.value_cr * 100) / 100 }));
  },
});

dash.calc('kpis', {
  inputs: ['view'],
  title: 'Totals for the orders in view',
  description: 'Orders, the value of those that state an amount, orders given only as a range, orders without a value, and the government share of the stated value',
  fn: (view) => {
    const rows = view || [];
    const sum = (xs, f) => xs.reduce((a, r) => a + f(r), 0);
    const r2 = (x) => Math.round(x * 100) / 100;
    const amounts = rows.filter((r) => typeof r.value_cr === 'number' && !r.banded);
    const banded = rows.filter((r) => r.banded);
    const disclosed = sum(amounts, (r) => r.value_cr);
    const govt = sum(amounts.filter((r) => r.section === 'government'), (r) => r.value_cr);
    const dates = rows.map((r) => r.date).sort();
    return [{
      orders: rows.length,
      amount_orders: amounts.length,
      disclosed_cr: r2(disclosed),
      banded_orders: banded.length,
      banded_low_cr: r2(sum(banded, (r) => r.value_low_cr || 0)),
      banded_high_cr: r2(sum(banded, (r) => r.value_high_cr || 0)),
      undisclosed_orders: rows.filter((r) => r.size_band === 'undisclosed').length,
      govt_share_pct: disclosed ? Math.round((govt / disclosed) * 1000) / 10 : 0,
      companies: new Set(rows.map((r) => r.company)).size,
      first_date: dates[0] || '',
      last_date: dates[dates.length - 1] || '',
    }];
  },
});

// -- helpers ------------------------------------------------------------------------------------------
const OW = (window.OW = window.OW || { limit: 50, sort: 'date', open: new Set() });
const nf0 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });
const nf2 = new Intl.NumberFormat('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = (s) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || '');
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]} ${m[1]}` : '—';
};
const maxOf = (xs, f) => xs.reduce((a, x) => Math.max(a, f(x)), -Infinity);
const sumOf = (xs, f) => xs.reduce((a, x) => a + (Number(f(x)) || 0), 0);
const fmt = (kind, v) => {
  if (v === null || v === undefined || v === '') return '—';
  if (kind === 'int') return nf0.format(v);
  if (kind === 'cr') return `₹${nf2.format(v)} Cr`;
  if (kind === 'num') return nf2.format(v);
  if (kind === 'pct') return `${Number(v).toFixed(1)}%`;
  if (kind === 'date') return day(v);
  return String(v);
};
const crShort = (v) => `₹${v >= 100 ? nf0.format(v) : nf2.format(v)} Cr`;
const plural = (n, w) => `${nf0.format(n)} ${w}${n === 1 ? '' : 's'}`;
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
const safeUrl = (u) => (typeof u === 'string' && /^https?:\/\//.test(u) ? u : '');
const color = () => (dash.colors && dash.colors[0]) || 'currentColor';
const MUTED = 'var(--muted-bar)';

function sync() {
  const p = dash.params();
  document.querySelectorAll('.ow-tab').forEach((b) => b.setAttribute('aria-pressed', String((p.section || '') === b.dataset.section)));
  document.querySelectorAll('.ow-chip').forEach((b) => b.setAttribute('aria-pressed', String((p.band || '') === b.dataset.band)));
  document.querySelectorAll('#ow-undisclosed').forEach((c) => { c.checked = p.undisclosed !== false; });
  document.querySelectorAll('#ow-new').forEach((c) => { c.checked = p.new_only === true; });
  document.querySelectorAll('#ow-q').forEach((i) => { if (document.activeElement !== i) i.value = p.q || ''; });
  document.querySelectorAll('#ow-sort').forEach((s) => { s.value = OW.sort; });
}

function setFilter(change) {
  OW.limit = 50;
  dash.setParams(change);
  sync();
}

function tooltip(box) {
  const tip = el('div', 'ow-tip');
  tip.hidden = true;
  box.appendChild(tip);
  return {
    show(target, title, lines) {
      tip.replaceChildren(el('strong', '', title), ...lines.map((l) => { const s = el('span', '', l); s.style.display = 'block'; return s; }));
      tip.hidden = false;
      const b = box.getBoundingClientRect();
      const t = target.getBoundingClientRect();
      const left = Math.max(0, Math.min(t.left - b.left, b.width - tip.offsetWidth));
      const top = t.top - b.top - tip.offsetHeight - 6;
      tip.style.left = `${left}px`;
      tip.style.top = `${top < 0 ? t.bottom - b.top + 6 : top}px`;
    },
    hide() { tip.hidden = true; },
  };
}

function status(box, d, what) {
  if (d.status === 'loading') return false;
  box.classList.remove('dash-skeleton');
  if (d.status !== 'ok') {
    box.replaceChildren(el('p', 'ow-empty', d.status === 'error' ? `The ${what} could not be loaded.` : '—'));
    return false;
  }
  return true;
}

// a list of horizontal bars, each a button
function barList(box, rows, { label, value, valueText, tip, active, onPick, empty }) {
  box.replaceChildren();
  if (!rows.length) { box.appendChild(el('p', 'ow-empty', empty)); return; }
  const max = Math.max(maxOf(rows, value), 0) || 1;
  const list = el('div', 'ow-bars');
  const tt = tooltip(box);
  for (const r of rows) {
    const b = el('button', 'ow-bar-row');
    b.type = 'button';
    b.setAttribute('aria-pressed', String(active(r)));
    b.append(el('span', 'ow-bar-label', label(r)), el('span', 'ow-bar-val', valueText(r)));
    const track = el('span', 'ow-bar-track');
    const bar = el('span', 'ow-bar');
    bar.style.width = `${Math.max(0, (value(r) / max) * 100)}%`;
    const anyActive = rows.some(active);
    bar.style.background = !anyActive || active(r) ? color() : MUTED;
    track.appendChild(bar);
    b.appendChild(track);
    b.addEventListener('click', () => onPick(r));
    b.addEventListener('mouseenter', () => tt.show(b, label(r), tip(r)));
    b.addEventListener('focus', () => tt.show(b, label(r), tip(r)));
    b.addEventListener('mouseleave', () => tt.hide());
    b.addEventListener('blur', () => tt.hide());
    list.appendChild(b);
  }
  box.prepend(list);
}

// -- drawings -------------------------------------------------------------------------------------------
dash.draw('kpi', (node) => {
  const k = dash.data('kpis');
  if (k.status === 'loading') return;
  node.classList.remove('dash-skeleton');
  const row = k.status === 'ok' && Array.isArray(k.data) ? k.data[0] : null;
  node.textContent = row ? fmt(node.dataset.fmt, row[node.dataset.field]) : '—';
});

dash.draw('seccount', (node) => {
  const d = dash.data('by_section');
  const row = d.status === 'ok' && Array.isArray(d.data) ? d.data.find((r) => r.section === node.dataset.sec) : null;
  node.textContent = row ? nf0.format(row.orders) : '—';
});

dash.draw('cov', (node) => {
  const d = dash.data('coverage');
  const metric = (node.dataset.where || '').replace('metric=', '');
  const row = d.status === 'ok' && Array.isArray(d.data) ? d.data.find((r) => r.metric === metric) : null;
  node.textContent = row ? nf0.format(row.value) : '—';
});

dash.draw('chart-sections', (box) => {
  const d = dash.data('by_section');
  if (!status(box, d, 'sections')) return;
  const p = dash.params();
  const rows = d.data.filter((r) => r.section !== 'all');
  const total = sumOf(rows, (r) => r.value_cr) || 0;
  barList(box, rows, {
    label: (r) => r.label,
    value: (r) => r.value_cr,
    valueText: (r) => `${crShort(r.value_cr)} · ${plural(r.orders, 'order')}`,
    tip: (r) => [`${crShort(r.value_cr)} stated value`, plural(r.orders, 'order'),
      total ? `${((r.value_cr / total) * 100).toFixed(1)}% of the stated value in view` : ''].filter(Boolean),
    active: (r) => (p.section || '') === r.section,
    onPick: (r) => setFilter({ section: (p.section || '') === r.section ? '' : r.section }),
    empty: 'No orders match the filters.',
  });
  box.setAttribute('role', 'group');
  box.setAttribute('aria-label', 'Disclosed value by section');
});

dash.draw('chart-buyers', (box) => {
  const d = dash.data('buyers');
  if (!status(box, d, 'buyers')) return;
  const p = dash.params();
  barList(box, d.data, {
    label: (r) => r.buyer,
    value: (r) => r.value_cr,
    valueText: (r) => crShort(r.value_cr),
    tip: (r) => [`${crShort(r.value_cr)} stated value`, plural(r.orders, 'order'),
      { government: 'Government', private: 'Other private', international: 'International', mixed: 'Mixed / unclassified' }[r.section] || ''],
    active: (r) => String(p.q || '').toLowerCase() === String(r.buyer).toLowerCase(),
    onPick: (r) => setFilter({ q: String(p.q || '').toLowerCase() === String(r.buyer).toLowerCase() ? '' : r.buyer }),
    empty: 'No named buyer with a stated value matches the filters.',
  });
  box.setAttribute('role', 'group');
  box.setAttribute('aria-label', 'Largest named buyers by disclosed value');
});

dash.draw('chart-sizes', (box) => {
  const d = dash.data('by_band');
  if (!status(box, d, 'sizes')) return;
  const p = dash.params();
  box.replaceChildren();
  const rows = d.data;
  if (!sumOf(rows, (r) => r.orders)) { box.appendChild(el('p', 'ow-empty', 'No orders match the filters.')); return; }
  const max = Math.max(maxOf(rows, (r) => r.orders), 0) || 1;
  const cols = el('div', 'ow-cols');
  const tt = tooltip(box);
  const anyActive = rows.some((r) => p.band === r.band);
  for (const r of rows) {
    const c = el('button', 'ow-col');
    c.type = 'button';
    c.setAttribute('aria-pressed', String(p.band === r.band));
    c.setAttribute('aria-label', `${r.label === 'No value' ? 'No value given' : `₹${r.label} Cr`}: ${plural(r.orders, 'order')}`);
    const bar = el('div', 'ow-col-bar');
    bar.style.height = `${(r.orders / max) * 140}px`;
    bar.style.background = !anyActive || p.band === r.band ? color() : MUTED;
    c.append(el('div', 'ow-col-n', nf0.format(r.orders)), bar, el('div', 'ow-axis'), el('div', 'ow-col-label', r.label));
    c.addEventListener('click', () => {
      if (r.band === 'undisclosed') return setFilter({ band: '', undisclosed: true });
      return setFilter({ band: p.band === r.band ? '' : r.band });
    });
    const lines = () => [plural(r.orders, 'order'), r.band === 'undisclosed' ? 'value not disclosed' : `${crShort(r.value_cr)} stated value`];
    c.addEventListener('mouseenter', () => tt.show(c, r.label === 'No value' ? 'No value given' : `₹${r.label} Cr`, lines()));
    c.addEventListener('focus', () => tt.show(c, r.label === 'No value' ? 'No value given' : `₹${r.label} Cr`, lines()));
    c.addEventListener('mouseleave', () => tt.hide());
    c.addEventListener('blur', () => tt.hide());
    cols.appendChild(c);
  }
  box.prepend(cols);
  box.setAttribute('role', 'group');
  box.setAttribute('aria-label', 'Orders by size band');
});

function sorted(rows) {
  const out = rows.slice();
  if (OW.sort === 'value') out.sort((a, b) => (b.value_cr ?? -1) - (a.value_cr ?? -1) || (a.date < b.date ? 1 : -1));
  else out.sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : (b.value_cr ?? -1) - (a.value_cr ?? -1)));
  return out;
}

function detailRow(r) {
  const tr = el('tr', 'ow-detail');
  const td = el('td');
  td.colSpan = 7;
  const dl = el('dl', 'ow-dl');
  const add = (k, v) => { if (v === null || v === undefined || v === '') return; dl.append(el('dt', '', k)); const dd = el('dd'); if (v instanceof Node) dd.appendChild(v); else dd.textContent = String(v); dl.append(dd); };
  add('Headline', r.headline);
  add('Value', r.value_evidence ? `${r.value_text} — read from the ${r.value_evidence}` : r.value_text);
  add('Buyer', r.buyer_evidence ? `${r.buyer}${r.buyer_unit ? `, ${r.buyer_unit}` : ''} — read from the ${r.buyer_evidence}` : r.buyer);
  if (!r.buyer_named) add('Note', 'The filing does not name the buyer; this is its description.');
  if (r.govt_linked_pct !== null && r.govt_linked_pct !== undefined) add('Government share', `${r.govt_linked_pct}% held by government bodies`);
  if (r.class_inferred) add('Class', 'Inferred from the name (the buyer is not in the registry yet)');
  add('Received by', r.received_by);
  add('End client', r.end_client);
  add('Place', r.place);
  add('Sector', r.sector ? r.sector.replace(/_/g, ' ') : '');
  add('Schemes', r.schemes);
  add('Size against market cap', r.materiality_pct !== null && r.materiality_pct !== undefined ? `${r.materiality_pct}% of the company's market value before the news` : '');
  add('Share price, first day', r.reaction_t0_pct !== null && r.reaction_t0_pct !== undefined ? `${r.reaction_t0_pct > 0 ? '+' : ''}${r.reaction_t0_pct}% against the index` : '');
  if (r.filings > 1) add('Merged', `${r.filings} filings are one order: ${r.merged_because}`);
  if (r.lag_minutes !== null && r.lag_minutes !== undefined && r.on_bse && r.on_nse) {
    const m = Math.abs(r.lag_minutes);
    add('Who filed first', `${r.lag_minutes < 0 ? 'NSE' : 'BSE'}, ${m < 1 ? 'under a minute' : `${m >= 120 ? `${(m / 60).toFixed(1)} hours` : `${Math.round(m)} minutes`}`} before the other exchange`);
  }
  const links = el('span');
  [['BSE filing', r.bse_url], ['NSE filing', r.nse_url]].forEach(([t, u]) => {
    const href = safeUrl(u);
    if (!href) return;
    const a = el('a', '', `${t} ↗`);
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    if (links.childNodes.length) links.append(document.createTextNode(' · '));
    links.append(a);
  });
  if (links.childNodes.length) add('Filings', links);
  td.appendChild(dl);
  tr.appendChild(td);
  return tr;
}

dash.draw('rows', (tbody) => {
  const d = dash.data('view');
  if (d.status === 'loading') return;
  if (d.status !== 'ok') {
    const tr = el('tr');
    const td = el('td', 'ow-empty', d.status === 'error' ? 'The orders could not be loaded.' : '—');
    td.colSpan = 7;
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    return;
  }
  const rows = sorted(d.data).slice(0, OW.limit);
  const frag = document.createDocumentFragment();
  if (!rows.length) {
    const tr = el('tr');
    const td = el('td', 'ow-empty', 'No orders match the filters. Reset them to see all.');
    td.colSpan = 7;
    tr.appendChild(td);
    frag.appendChild(tr);
  }
  for (const r of rows) {
    const tr = el('tr', 'ow-row');
    tr.dataset.key = r.key;
    tr.tabIndex = 0;
    tr.setAttribute('aria-expanded', String(OW.open.has(r.key)));
    const buyer = el('td', 'ow-buyer', r.buyer);
    if (!r.buyer_named) buyer.appendChild(el('span', 'ow-tag', 'not named'));
    if (r.govt_linked_pct !== null && r.govt_linked_pct !== undefined) buyer.appendChild(el('span', 'ow-tag', `Govt-linked ${r.govt_linked_pct}%`));
    if (r.class_inferred) buyer.appendChild(el('span', 'ow-tag', 'class inferred'));
    const filed = el('td', 'ow-nowrap', [r.on_bse && 'BSE', r.on_nse && 'NSE', r.xbrl && 'XBRL'].filter(Boolean).join(' · '));
    const stage = el('td', 'ow-nowrap', r.stage);
    if (!r.new_order) stage.appendChild(el('span', 'ow-tag', 'not new'));
    tr.append(el('td', 'ow-nowrap', day(r.date)), el('td', 'ow-co', r.company), buyer, el('td', 'ow-num', r.value_text),
      el('td', 'ow-nowrap', r.section_label), stage, filed);
    const toggle = () => { if (OW.open.has(r.key)) OW.open.delete(r.key); else OW.open.add(r.key); dash.draw('rows'); };
    tr.addEventListener('click', (e) => { if (!(e.target instanceof HTMLAnchorElement)) toggle(); });
    tr.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } });
    frag.appendChild(tr);
    if (OW.open.has(r.key)) frag.appendChild(detailRow(r));
  }
  tbody.replaceChildren(frag);
});

dash.draw('shown', (node) => {
  const d = dash.data('view');
  node.textContent = d.status === 'ok' ? nf0.format(Math.min(OW.limit, d.data.length)) : '—';
});

dash.draw('more', (box) => {
  const d = dash.data('view');
  box.replaceChildren();
  if (d.status !== 'ok' || d.data.length <= OW.limit) return;
  const left = d.data.length - OW.limit;
  const b = el('button', '', `Show ${nf0.format(Math.min(50, left))} more (${nf0.format(left)} not shown)`);
  b.type = 'button';
  b.addEventListener('click', () => { OW.limit += 50; dash.draw('rows'); dash.draw('more'); dash.draw('shown'); });
  box.appendChild(b);
});

// -- how fresh the data is ---------------------------------------------------------------------------------
const istTime = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' });
const when = (iso) => { const d = new Date(iso || ''); return Number.isNaN(d.getTime()) ? '' : `${istTime.format(d)} IST`; };
const STALE_HOURS = 30;
const statusRow = () => { const d = dash.data('status'); return d.status === 'ok' ? d.data[0] : null; };

function alertBox(kind, title, text, link) {
  const box = el('div', `ow-alert ow-alert-${kind}`);
  box.setAttribute('role', kind === 'critical' ? 'alert' : 'status');
  box.append(el('span', 'ow-alert-icon', kind === 'critical' ? '✕' : '!'));
  const body = el('div');
  body.append(el('strong', '', title));
  if (text) body.append(el('span', '', ` ${text}`));
  if (link && safeUrl(link.href)) {
    const a = el('a', '', link.text);
    a.href = link.href; a.target = '_blank'; a.rel = 'noopener noreferrer';
    body.append(document.createTextNode(' '), a);
  }
  box.append(body);
  return box;
}

dash.draw('freshness', (node) => {
  const d = dash.data('status');
  if (d.status === 'loading') return;
  node.replaceChildren();
  const st = statusRow();
  if (!st) return;
  const line = el('p', 'ow-updated');
  line.append(document.createTextNode(`${dash.embedded ? 'Copy of the data as of' : 'Updated'} ${when(st.updated_at)}`));
  for (const [name, src] of Object.entries(st.sources || {})) {
    const s = el('span', `ow-src ${src.ok ? 'ow-src-ok' : 'ow-src-bad'}`, `${name.toUpperCase()} ${src.ok ? '✓ reached' : '✕ not reached'}`);
    s.title = src.detail || '';
    line.append(document.createTextNode(' · '), s);
  }
  node.append(line);
  const hours = (Date.now() - new Date(st.updated_at).getTime()) / 36e5;
  if (!dash.embedded && hours > STALE_HOURS) {
    node.append(alertBox('warning', `Not updated for ${hours >= 48 ? `${Math.floor(hours / 24)} days` : `${Math.floor(hours)} hours`}.`,
      'The scheduled update may have stopped; the orders below are as of the time above.', st.run_url ? { href: st.run_url.replace(/\/runs\/\d+$/, ''), text: 'See the update runs ↗' } : null));
  }
  if (!st.ok) {
    // the exchanges that were not reached, in plain words; otherwise the job's own summary
    const bad = Object.values(st.sources || {}).filter((src) => !src.ok).map((src) => src.detail);
    const text = bad.length ? bad.join(' ') : (st.runs || []).filter((r) => !r.ok).map((r) => r.summary).join(' ');
    node.append(alertBox('critical', 'The last update did not finish cleanly.',
      `${text.slice(0, 280)}${text.length > 280 ? '…' : ''} The orders below are as of the last good update; the next run tries again.`,
      st.run_url ? { href: st.run_url, text: 'Details ↗' } : null));
  }
  for (const g of st.gaps || []) {
    node.append(alertBox('warning', `No orders for ${day(g.from)} to ${day(g.to)}.`, 'The update was not running then, and it looks back only 30 days.'));
  }
});

// status fields in the text (data-field="live_from" or "hand_checked.labels")
dash.draw('st', (node) => {
  const st = statusRow();
  const v = st ? (node.dataset.field || '').split('.').reduce((o, k) => (o && o[k] !== undefined ? o[k] : null), st) : null;
  node.textContent = v === null || v === undefined ? '—' : fmt(node.dataset.fmt || '', v);
});

// -- controls (they only listen, and set states) --------------------------------------------------------
document.querySelectorAll('.ow-tab').forEach((b) => b.addEventListener('click', () => setFilter({ section: b.dataset.section })));
document.querySelectorAll('.ow-chip').forEach((b) => b.addEventListener('click', () => setFilter({ band: b.dataset.band })));
document.querySelectorAll('#ow-undisclosed').forEach((c) => c.addEventListener('change', () => setFilter({ undisclosed: c.checked })));
document.querySelectorAll('#ow-new').forEach((c) => c.addEventListener('change', () => setFilter({ new_only: c.checked })));
document.querySelectorAll('#ow-q').forEach((i) => {
  let t = null;
  i.addEventListener('input', () => { clearTimeout(t); t = setTimeout(() => setFilter({ q: i.value.trim() }), 250); });
});
document.querySelectorAll('#ow-sort').forEach((s) => s.addEventListener('change', () => { OW.sort = s.value; dash.draw('rows'); }));
document.querySelectorAll('#ow-reset').forEach((b) => b.addEventListener('click', () => {
  OW.limit = 50;
  OW.sort = 'date';
  dash.resetParams();
  sync();
  dash.draw('rows');
}));
window.addEventListener('beforeprint', () => { OW.limit = 1e9; dash.draw('rows'); dash.draw('more'); dash.draw('shown'); });
window.addEventListener('afterprint', () => { OW.limit = 50; dash.draw('rows'); dash.draw('more'); dash.draw('shown'); });

dash.onData(() => {
  sync();
  const k = dash.data('kpis');
  const row = k.status === 'ok' && Array.isArray(k.data) ? k.data[0] : null;
  document.querySelectorAll('#tile-banded').forEach((t) => { t.hidden = !row || !row.banded_orders; });
  const st = statusRow();
  document.querySelectorAll('#about-live').forEach((p) => { p.hidden = !st; });
  document.querySelectorAll('#about-archive').forEach((p) => { p.hidden = !(st && st.archive); });
  document.querySelectorAll('#about-eval').forEach((p) => { p.hidden = !(st && st.hand_checked); });
  const d = dash.data('orders');
  document.querySelectorAll('#ow-load-error').forEach((p) => {
    p.hidden = d.status !== 'error';
    if (d.status === 'error') {
      p.textContent = window.location.protocol === 'file:'
        ? 'This page reads its data from the data folder beside it, which a browser does not allow for a page opened from disk. Open orderwatch-dashboard.html instead (it carries its data inside).'
        : `The orders could not be loaded (${d.error || 'unknown error'}).`;
    }
  });
});
sync();
