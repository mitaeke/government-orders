// A small stand-in for the dashboard runtime this page was first written for, so it needs nothing but a
// browser: named datasets, worked-out values (calc), filter state kept in the address (a copied link keeps
// its filters), and drawing functions bound to elements by data-draw.  No libraries; the only network
// request is the page's own data (none at all for the one-file copy, which carries its data inside).
(function () {
  'use strict';
  const NAMES = ['orders', 'coverage', 'status'];
  const datasets = Object.create(null);
  const calcs = Object.create(null);
  const draws = Object.create(null);
  const listeners = [];
  let cache = Object.create(null);
  let params = readHash();

  function readHash() {
    const out = {};
    try {
      new URLSearchParams(location.hash.slice(1)).forEach((v, k) => {
        out[k] = v === 'true' ? true : v === 'false' ? false : v;
      });
    } catch (e) { /* an address the page did not write: start without filters */ }
    return out;
  }

  function writeHash() {
    const q = new URLSearchParams();
    Object.keys(params).sort().forEach((k) => q.set(k, String(params[k])));
    const h = q.toString();
    try {
      history.replaceState(null, '', h ? `#${h}` : `${location.pathname}${location.search}`);
    } catch (e) { /* some browsers refuse this for files opened from disk; the filters still work */ }
  }

  function data(name) {
    if (name in datasets) return datasets[name];
    const c = calcs[name];
    if (!c) return { status: 'error', data: null };
    if (name in cache) return cache[name];
    const ins = c.inputs.map(data);
    let out;
    if (ins.some((d) => d.status === 'loading')) out = { status: 'loading', data: null };
    else if (ins.some((d) => d.status !== 'ok')) out = { status: 'error', data: null };
    else {
      try {
        out = { status: 'ok', data: c.fn(...ins.map((d) => d.data)) };
      } catch (e) {
        console.error(`calc ${name}`, e);
        out = { status: 'error', data: null };
      }
    }
    cache[name] = out;
    return out;
  }

  function runDraw(name) {
    const fn = draws[name];
    document.querySelectorAll(`[data-draw="${name}"]`).forEach((node) => {
      try { fn(node); } catch (e) { console.error(`draw ${name}`, e); }
    });
  }

  function redraw() {
    cache = Object.create(null);
    Object.keys(draws).forEach(runDraw);
    listeners.forEach((fn) => { try { fn(); } catch (e) { console.error(e); } });
  }

  function clean(p) {
    Object.keys(p).forEach((k) => { if (p[k] === '' || p[k] === null || p[k] === undefined) delete p[k]; });
    return p;
  }

  async function load() {
    const embedded = document.getElementById('ow-data');
    try {
      let bundle;
      if (embedded) {
        bundle = JSON.parse(embedded.textContent);
      } else {
        const get = async (n) => {
          const r = await fetch(`data/${n}.json`, { cache: 'no-cache' });
          if (!r.ok) throw new Error(`data/${n}.json: HTTP ${r.status}`);
          return r.json();
        };
        const [orders, coverage, status] = await Promise.all([get('orders'), get('coverage'), get('status').catch(() => null)]);
        bundle = { orders, coverage, status };
      }
      datasets.orders = { status: 'ok', data: bundle.orders.rows };
      datasets.coverage = { status: 'ok', data: bundle.coverage.rows };
      datasets.status = bundle.status ? { status: 'ok', data: [bundle.status] } : { status: 'empty', data: null };
    } catch (e) {
      console.error(e);
      NAMES.forEach((n) => { datasets[n] = { status: 'error', data: null, error: String(e && e.message || e) }; });
    }
    redraw();
  }

  NAMES.forEach((n) => { datasets[n] = { status: 'loading', data: null }; });
  window.dash = {
    colors: ['var(--series-1)'],
    embedded: !!document.getElementById('ow-data'),
    calc(name, def) { calcs[name] = { inputs: def.inputs || [], fn: def.fn }; },
    data,
    params() { return { ...params }; },
    setParams(change) { params = clean({ ...params, ...change }); writeHash(); redraw(); },
    resetParams() { params = {}; writeHash(); redraw(); },
    draw(name, fn) { if (typeof fn === 'function') draws[name] = fn; if (draws[name]) runDraw(name); },
    onData(fn) {
      listeners.push(fn);
      if (NAMES.every((n) => datasets[n].status !== 'loading')) setTimeout(() => { try { fn(); } catch (e) { console.error(e); } }, 0);
    },
  };
  window.addEventListener('hashchange', () => { params = readHash(); redraw(); });
  // start once every script of the page has run (it registers the calcs, drawings and listeners): a script
  // still downloading would otherwise miss a load that ends at once, such as a failed one
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', load);
  else setTimeout(load, 0);
})();
