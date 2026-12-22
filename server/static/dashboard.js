(function () {
  'use strict';

  const PARAMS = {
    ph:          { dec: 2, limits: ['ph_min', 'ph_max'] },
    tds:         { dec: 0, limits: [null, 'tds_max'] },
    turbidity:   { dec: 0, limits: [null, 'turb_max'] },
    temperature: { dec: 1, limits: ['temp_min', 'temp_max'] }
  };

  let limits = null;
  let rangeMinutes = 60;

  function limitText(spec, lim) {
    if (!lim) return '';
    const lo = spec.limits[0] ? lim[spec.limits[0]] : null;
    const hi = spec.limits[1] ? lim[spec.limits[1]] : null;
    if (lo !== null && hi !== null) return 'limits ' + lo + ' to ' + hi;
    if (hi !== null) return 'max ' + hi;
    return '';
  }

  function render(d) {
    if (d.limits) limits = d.limits;
    document.querySelectorAll('.reading').forEach(function (card) {
      const key = card.dataset.param;
      const num = card.querySelector('.num');
      const badge = card.querySelector('.state');
      const limitEl = card.querySelector('.limit');
      if (!d.has_data) { num.textContent = '--'; WQ.setBadge(badge, 'nodata'); return; }
      WQ.setBadge(badge, d.states[key] || 'nodata');
      if (key === 'level') {
        num.textContent = d.values.level_ok ? 'OK' : 'LOW';
      } else {
        num.textContent = WQ.fmt(d.values[key], PARAMS[key].dec);
        limitEl.textContent = limitText(PARAMS[key], d.limits);
      }
    });
  }

  function drawChart(canvas, points, key, lo, hi) {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (!w || !h) return;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const css = getComputedStyle(document.documentElement);
    const color = function (name) { return css.getPropertyValue(name).trim(); };
    ctx.font = '11px system-ui, sans-serif';

    const xs = points.map(function (p) { return Date.parse(p.ts); });
    const ys = points.map(function (p) { return p[key]; });
    const valid = ys.filter(function (v) { return v !== null && v !== undefined; });
    if (valid.length < 2) {
      ctx.fillStyle = color('--muted');
      ctx.textAlign = 'center';
      ctx.fillText('Not enough data yet', w / 2, h / 2);
      return;
    }

    let vmin = Math.min.apply(null, valid);
    let vmax = Math.max.apply(null, valid);
    if (lo !== null) vmin = Math.min(vmin, lo);
    if (hi !== null) vmax = Math.max(vmax, hi);
    if (vmax - vmin < 1e-6) { vmax += 1; vmin -= 1; }
    const dataMin = Math.min.apply(null, valid);
    const margin = (vmax - vmin) * 0.08;
    vmin -= margin;
    vmax += margin;
    // never show a negative axis for values that cannot be negative
    if (vmin < 0 && dataMin >= 0 && (lo === null || lo >= 0)) vmin = 0;

    const padL = 46, padR = 10, padT = 8, padB = 22;
    const x0 = xs[0];
    const span = Math.max(1, xs[xs.length - 1] - x0);
    const X = function (t) { return padL + (t - x0) / span * (w - padL - padR); };
    const Y = function (v) { return padT + (1 - (v - vmin) / (vmax - vmin)) * (h - padT - padB); };

    // allowed band
    const bandTop = Y(hi !== null ? hi : vmax);
    const bandBottom = Y(lo !== null ? lo : vmin);
    ctx.fillStyle = color('--band');
    ctx.fillRect(padL, bandTop, w - padL - padR, bandBottom - bandTop);

    // grid and y labels
    ctx.strokeStyle = color('--grid');
    ctx.fillStyle = color('--muted');
    ctx.lineWidth = 1;
    ctx.textAlign = 'right';
    for (let i = 0; i <= 4; i++) {
      const v = vmin + (vmax - vmin) * i / 4;
      const y = Y(v);
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(w - padR, y); ctx.stroke();
      ctx.fillText(v.toFixed(Math.abs(vmax - vmin) < 5 ? 2 : 0), padL - 6, y + 4);
    }

    // time labels
    const fmtTime = function (t) {
      return new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    };
    ctx.textAlign = 'left';
    ctx.fillText(fmtTime(x0), padL, h - 6);
    ctx.textAlign = 'right';
    ctx.fillText(fmtTime(x0 + span), w - padR, h - 6);

    // limit lines
    ctx.strokeStyle = color('--limit');
    ctx.setLineDash([5, 4]);
    [lo, hi].forEach(function (lim) {
      if (lim === null) return;
      ctx.beginPath(); ctx.moveTo(padL, Y(lim)); ctx.lineTo(w - padR, Y(lim)); ctx.stroke();
    });
    ctx.setLineDash([]);

    // data line (gaps where the sensor had no value)
    ctx.strokeStyle = color('--accent');
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    let pen = false;
    for (let i = 0; i < xs.length; i++) {
      if (ys[i] === null || ys[i] === undefined) { pen = false; continue; }
      if (pen) ctx.lineTo(X(xs[i]), Y(ys[i])); else ctx.moveTo(X(xs[i]), Y(ys[i]));
      pen = true;
    }
    ctx.stroke();
  }

  async function loadHistory() {
    try {
      const data = await WQ.api('/api/history?minutes=' + rangeMinutes);
      document.querySelectorAll('.chart').forEach(function (card) {
        const key = card.dataset.chart;
        const spec = PARAMS[key];
        const lo = limits && spec.limits[0] ? limits[spec.limits[0]] : null;
        const hi = limits && spec.limits[1] ? limits[spec.limits[1]] : null;
        drawChart(card.querySelector('canvas'), data.points, key, lo, hi);
      });
    } catch (e) { /* keep the previous charts */ }
  }

  async function loadAlerts() {
    try {
      const data = await WQ.api('/api/alerts?limit=15');
      const body = document.getElementById('alerts');
      body.replaceChildren();
      if (!data.alerts.length) {
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 4; td.className = 'muted'; td.textContent = 'No alerts recorded.';
        tr.appendChild(td); body.appendChild(tr);
        return;
      }
      data.alerts.forEach(function (a) {
        const tr = document.createElement('tr');
        const time = document.createElement('td'); time.textContent = WQ.localTime(a.ts);
        const param = document.createElement('td'); param.textContent = a.parameter;
        const level = document.createElement('td');
        const badge = document.createElement('span');
        badge.className = 'badge';
        WQ.setBadge(badge, a.level);
        level.appendChild(badge);
        const msg = document.createElement('td'); msg.textContent = a.message;
        tr.append(time, param, level, msg);
        body.appendChild(tr);
      });
    } catch (e) { /* keep the previous table */ }
  }

  const rangeSelect = document.getElementById('range');
  const exportLink = document.getElementById('export');
  function setRange() {
    rangeMinutes = parseInt(rangeSelect.value, 10);
    exportLink.href = '/export.csv?minutes=' + rangeMinutes;
    loadHistory();
  }
  rangeSelect.addEventListener('change', setRange);
  window.addEventListener('resize', loadHistory);

  WQ.poll(render, 2000);
  setRange();
  loadAlerts();
  setInterval(loadHistory, 10000);
  setInterval(loadAlerts, 5000);
})();
