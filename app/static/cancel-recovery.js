'use strict';

(function () {
  const el = id => document.getElementById(id);
  const page = el('view-cancel-recovery');
  if (!page) return;

  const endpoint = '/api/cancel-recovery';
  const form = el('cancel-recovery-form');
  const select = el('cancel-recovery-job');
  const layer = el('cancel-recovery-layer');
  const checks = el('cancel-recovery-checks');
  const refreshButton = el('cancel-recovery-refresh');
  const prepareStatus = el('cancel-recovery-prepare-status');
  const preview = el('cancel-recovery-preview');
  const dateFormat = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'});

  let jobs = [];
  let selectedJob = null;
  let loading = false;
  let preparing = false;
  let generatorReady = false;

  function localDownload(value) {
    if (typeof value !== 'string' || !value.startsWith(endpoint + '/')) return null;
    const url = new URL(value, location.origin);
    if (url.origin !== location.origin || !url.pathname.startsWith(endpoint + '/')) return null;
    return url.pathname + url.search;
  }

  function setDownload(id, value) {
    const link = el(id);
    const href = localDownload(value);
    link.hidden = !href;
    if (href) link.href = href;
    else link.removeAttribute('href');
  }

  function formatDate(value) {
    if (!Number.isFinite(value)) return '—';
    const date = new Date(value * 1000);
    return Number.isFinite(date.getTime()) ? dateFormat.format(date) : '—';
  }

  function facts(id, rows) {
    const fields = rows.filter(([, value]) => value !== null && value !== undefined && value !== '');
    el(id).replaceChildren(...fields.map(([name, value]) => {
      const group = document.createElement('div');
      const label = document.createElement('dt');
      const detail = document.createElement('dd');
      label.textContent = name;
      detail.textContent = String(value);
      group.append(label, detail);
      return group;
    }));
  }

  function layerLimit(job) {
    if (!Number.isInteger(job?.layer) || job.layer < 1) return null;
    if (!Number.isInteger(job.total_layers)) return job.layer;
    const limit = Math.min(job.layer, job.total_layers - 1);
    return limit >= 1 ? limit : null;
  }

  function updateAvailability() {
    select.disabled = loading || preparing;
    refreshButton.disabled = loading || preparing;
    checks.disabled = loading || preparing || !generatorReady || !selectedJob?.available || layerLimit(selectedJob) === null;
  }

  function clearPreview() {
    preview.hidden = true;
    setDownload('cancel-recovery-download', null);
  }

  function renderSelection() {
    selectedJob = jobs.find(job => job.id === select.value) || null;
    form.reset();
    clearPreview();
    prepareStatus.textContent = '';

    const workspace = el('cancel-recovery-workspace');
    workspace.hidden = !selectedJob;
    if (!selectedJob) {
      updateAvailability();
      return;
    }

    const job = selectedJob;
    const lastReported = Number.isInteger(job.layer) ? job.layer : '—';
    const layerDisplay = Number.isInteger(job.total_layers) ? lastReported + ' / ' + job.total_layers : lastReported;
    facts('cancel-recovery-facts', [
      ['Sliced file', job.filename],
      ['Plate', job.plate],
      ['Last reported layer', layerDisplay],
      ['Reported progress', Number.isInteger(job.progress) ? job.progress + '%' : null],
      ['Stopped', formatDate(job.stopped_at ?? job.captured_at)]
    ]);
    const frame = el('cancel-recovery-frame-image');
    const frameUrl = localDownload(job.photo_url);
    el('cancel-recovery-frame').hidden = !frameUrl;
    el('cancel-recovery-frame-unavailable').hidden = !!frameUrl;
    if (frameUrl) frame.src = frameUrl;
    else frame.removeAttribute('src');
    setDownload('cancel-recovery-source-download', job.source_url);

    const limit = layerLimit(job);
    const issue = el('cancel-recovery-source-issue');
    issue.textContent = job.issue || (!generatorReady ? 'Install the project dependencies with setup.sh to prepare a continuation.' : !job.available
      ? 'The exact original sliced file is unavailable.'
      : limit === null ? 'The saved layer report does not provide a usable starting point.' : '');
    issue.hidden = !issue.textContent;
    if (limit === null) layer.removeAttribute('max');
    else layer.max = String(limit);
    el('cancel-recovery-layer-note').textContent = limit === null
      ? 'A usable last layer is required to prepare a continuation.'
      : 'Inspect the part in person and enter a layer from 1 to ' + limit + '. The reported layer may be unfinished.';
    updateAvailability();
  }

  async function load() {
    if (loading || preparing) return;
    loading = true;
    updateAvailability();
    const status = el('cancel-recovery-status');
    const previous = selectedJob?.id;
    status.textContent = 'Loading cancelled prints…';
    try {
      const result = await api(endpoint);
      generatorReady = result.generator_available === true;
      el('cancel-recovery-bed-guard-note').hidden = result.bed_guard_enabled !== true;
      jobs = Array.isArray(result.items) ? result.items : [];
      select.replaceChildren(...jobs.map(job => new Option(
        [job.filename || 'Cancelled print', formatDate(job.stopped_at ?? job.captured_at)].join(' · '),
        job.id
      )));
      const requested = new URLSearchParams(location.hash.split('?')[1] || '').get('id');
      const chosen = jobs.find(job => job.id === requested) || jobs.find(job => job.id === previous) || jobs[0];
      if (chosen) select.value = chosen.id;
      renderSelection();
      status.textContent = jobs.length
        ? ''
        : 'No recoverable cancellations recorded. Start a single-plate P1S slice from Printwatch and use its Stop button to save recovery details.';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      loading = false;
      updateAvailability();
    }
  }

  function renderPreview(result) {
    const coverage = Number.isInteger(result.last_completed_layer) && result.total_layers > 0
      ? Math.round(100 * result.last_completed_layer / result.total_layers) + '% of layers' : null;
    facts('cancel-recovery-preview-facts', [
      ['Continuation file', result.filename],
      ['First new layer', result.start_layer],
      ['Original total layers', result.total_layers],
      ['Already printed', coverage],
      ['First layer Z', Number.isFinite(result.start_z) ? result.start_z + ' mm' : null],
      ['Reference Z', Number.isFinite(result.reference_z) ? result.reference_z + ' mm' : null],
      ['Nozzle target', Number.isFinite(result.nozzle_temperature) ? result.nozzle_temperature + ' °C' : null],
      ['Bed target', Number.isFinite(result.bed_temperature) ? result.bed_temperature + ' °C' : null],
      ['File SHA-256', result.sha256]
    ]);
    const summary = el('cancel-recovery-summary');
    const messages = [result.summary, ...(Array.isArray(result.warnings) ? result.warnings : [])]
      .filter(message => typeof message === 'string' && message);
    summary.textContent = messages.join(' ');
    summary.hidden = !summary.textContent;
    const code = el('cancel-recovery-startup-code');
    code.textContent = Array.isArray(result.startup_excerpt)
      ? result.startup_excerpt.join('\n')
      : (result.startup_excerpt || '');
    el('cancel-recovery-startup').hidden = !code.textContent;
    setDownload('cancel-recovery-download', result.download_url);
    preview.hidden = false;
  }

  async function prepare(event) {
    event.preventDefault();
    if (preparing || checks.disabled || !form.reportValidity()) return;
    const job = selectedJob;
    const completedLayer = layer.valueAsNumber;
    if (!Number.isInteger(completedLayer) || completedLayer < 1 || completedLayer > layerLimit(job)) {
      prepareStatus.textContent = 'Enter the last layer you physically verified as complete.';
      return;
    }
    const body = {
      last_completed_layer: completedLayer,
      part_attached: el('cancel-recovery-attached').checked,
      plate_unmoved: el('cancel-recovery-plate-unmoved').checked,
      z_reference_known: el('cancel-recovery-z').checked
    };
    preparing = true;
    clearPreview();
    updateAvailability();
    prepareStatus.textContent = 'Preparing a continuation from the exact saved file…';
    try {
      const result = await api(endpoint + '/' + encodeURIComponent(job.id) + '/prepare', {method: 'POST', body});
      renderPreview(result);
      prepareStatus.textContent = 'Continuation prepared. Review the file before starting from Bambu Studio.';
    } catch (error) {
      prepareStatus.textContent = error.message;
    } finally {
      preparing = false;
      updateAvailability();
    }
  }

  refreshButton.addEventListener('click', load);
  select.addEventListener('change', renderSelection);
  form.addEventListener('input', () => {
    clearPreview();
    prepareStatus.textContent = '';
  });
  form.addEventListener('submit', prepare);

  function route() {
    if (location.hash.split('?')[0] === '#cancel-recovery') load();
  }
  window.addEventListener('hashchange', route);
  window.P1SCancelRecovery = {refresh: route};
  route();
})();
