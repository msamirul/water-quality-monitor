(function () {
  'use strict';

  async function api(path, options) {
    const response = await fetch(path, Object.assign({ credentials: 'same-origin' }, options || {}));
    let data = {};
    try { data = await response.json(); } catch (e) { /* not JSON */ }
    if (!response.ok) throw new Error(data.error || ('HTTP ' + response.status));
    return data;
  }

  function post(path, body) {
    return api(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    });
  }

  const STATE_TEXT = { ok: 'OK', alarm: 'ALARM', fault: 'FAULT', nodata: 'NO DATA', info: 'INFO' };

  function setBadge(el, state) {
    el.className = el.className.replace(/\bst-\w+/g, '').trim() + ' st-' + state;
    el.textContent = STATE_TEXT[state] || String(state).toUpperCase();
  }

  function fmt(value, decimals) {
    return (value === null || value === undefined) ? '--' : Number(value).toFixed(decimals);
  }

  function localTime(iso) {
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString([], { dateStyle: 'short', timeStyle: 'medium' });
  }

  function updateHeader(d) {
    const overall = document.getElementById('overall');
    const link = document.getElementById('link');
    if (!d) {
      setBadge(overall, 'nodata');
      link.textContent = 'Server not reachable';
      document.body.classList.add('stale');
      return;
    }
    const usable = d.has_data && !d.stale;
    setBadge(overall, usable ? d.status : 'nodata');
    document.body.classList.toggle('stale', !usable);
    let text = d.link ? (d.link.detail || d.link.state) : '';
    if (d.has_data) text += ' · updated ' + Math.round(d.age_s) + ' s ago';
    link.textContent = text;
  }

  function poll(callback, intervalMs) {
    async function tick() {
      try {
        const d = await api('/api/latest');
        updateHeader(d);
        if (callback) callback(d);
      } catch (e) {
        updateHeader(null);
      }
    }
    tick();
    setInterval(tick, intervalMs || 2000);
  }

  window.WQ = { api: api, post: post, setBadge: setBadge, fmt: fmt, localTime: localTime, poll: poll };
})();
