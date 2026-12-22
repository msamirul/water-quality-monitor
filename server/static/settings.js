(function () {
  'use strict';

  const LIMIT_KEYS = ['ph_min', 'ph_max', 'tds_max', 'turb_max', 'temp_min', 'temp_max'];
  const CAL_KEYS = ['ph_v7', 'ph_slope', 'tds_factor', 'turb_clear_v'];
  const msg = document.getElementById('msg');

  function show(text, kind) {
    msg.textContent = text;
    msg.className = 'notice ' + (kind || '');
  }

  function fillCalibration(cal) {
    CAL_KEYS.forEach(function (k) {
      document.getElementById('c-' + k).textContent = cal[k];
    });
  }

  async function load() {
    try {
      const s = await WQ.api('/api/settings');
      LIMIT_KEYS.forEach(function (k) { document.getElementById('f-' + k).value = s.limits[k]; });
      fillCalibration(s.calibration);
    } catch (e) {
      show('Could not load settings: ' + e.message, 'error');
    }
  }

  document.getElementById('limits-form').addEventListener('submit', async function (event) {
    event.preventDefault();
    const limits = {};
    LIMIT_KEYS.forEach(function (k) { limits[k] = parseFloat(document.getElementById('f-' + k).value); });
    try {
      await WQ.post('/api/settings', { limits: limits });
      show('Limits saved.', 'success');
    } catch (e) {
      show(e.message, 'error');
    }
  });

  document.querySelectorAll('[data-cal]').forEach(function (button) {
    button.addEventListener('click', async function () {
      const kind = button.dataset.cal;
      if (kind === 'reset' && !window.confirm('Reset all calibration values to the defaults?')) return;
      let body = {};
      if (kind === 'ph') body = { point: parseInt(button.dataset.point, 10) };
      if (kind === 'tds') body = { known_ppm: parseFloat(document.getElementById('known-ppm').value) };
      button.disabled = true;
      try {
        const data = await WQ.post('/api/calibrate/' + kind, body);
        fillCalibration(data.calibration);
        show('Calibration saved.', 'success');
      } catch (e) {
        show(e.message, 'error');
      } finally {
        button.disabled = false;
      }
    });
  });

  WQ.poll(function (d) {
    if (!d.has_data) return;
    document.getElementById('v-ph').textContent = WQ.fmt(d.voltages.ph_v, 3);
    document.getElementById('v-tds').textContent = WQ.fmt(d.voltages.tds_v, 3);
    document.getElementById('v-turb').textContent = WQ.fmt(d.voltages.turb_v, 3);
  }, 1000);

  load();
})();
