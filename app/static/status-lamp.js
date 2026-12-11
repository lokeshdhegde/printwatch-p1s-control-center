'use strict';

(() => {
  const byId = id => document.getElementById(id);
  const base = '/api/status-lamp';
  const card = byId('rgb-lamp-dashboard');
  const form = byId('rgb-lamp-settings-form');
  const notice = byId('rgb-lamp-settings-status');
  const status = byId('rgb-lamp-state');
  const follow = byId('rgb-lamp-follow');
  const brightness = byId('rgb-lamp-brightness');
  const brightnessValue = byId('rgb-lamp-brightness-value');
  const mode = byId('rgb-lamp-mode');
  const state = byId('rgb-lamp-scene');
  const preset = byId('rgb-lamp-preset');
  const sceneInputs = [...form.querySelectorAll('[data-rgb-scene]')];
  const settingsInputs = [...form.elements].filter(input => input.name && input.name !== 'token');
  const labels = {
    printing: 'Printing', heating: 'Heating / preparing', paused: 'Paused', finished: 'Print complete',
    failed: 'Job stopped / failed', alert: 'Fault detected', blocked: 'Bed needs clearing',
    recovering: 'Power recovery', offline: 'Printer offline', idle: 'Idle',
  };
  let catalog, scenes, lastStatus;
  let saving = false, loading = false, polling = false, dragging = false, quickError = '', revision = 0;
  const active = () => location.hash.slice(1).split('?')[0] || 'monitor';

  function render(activity) {
    lastStatus = activity;
    if (!activity?.controls) return;
    const controls = activity.controls;
    card.hidden = !controls.configured;
    if (saving) return;
    follow.checked = controls.enabled;
    mode.value = controls.lighting_mode;
    if (!dragging) {
      brightness.value = controls.brightness;
      brightnessValue.textContent = controls.brightness + '%';
    }
    const light = controls.lighting_now === 'night' ? 'Night' : 'Day';
    const health = activity.error || (!controls.enabled ? 'Off' : activity.last_success
      ? (labels[activity.last_frame_state] || 'Following printer') : 'Connecting to lamp');
    status.textContent = quickError || health + ' · ' + light + ' · ' + controls.limit + '% max';
  }

  async function save(values, onSuccess, onError) {
    if (saving) return;
    saving = true;
    revision++;
    follow.disabled = brightness.disabled = mode.disabled = true;
    const submit = form.querySelector('[type=submit]');
    submit.disabled = true;
    try {
      const result = await api(base, {method: 'PUT', body: values});
      lastStatus = result.status;
      onSuccess(result);
    } catch (error) {
      onError(error.message);
    } finally {
      saving = false;
      dragging = false;
      follow.disabled = brightness.disabled = mode.disabled = submit.disabled = false;
      render(lastStatus);
    }
  }

  function quickSave(values) {
    quickError = '';
    status.textContent = 'Saving lamp…';
    save(values, () => {}, message => { quickError = message; });
  }

  async function refresh() {
    if (polling || saving || document.hidden || active() !== 'monitor') return;
    polling = true;
    const startedAt = revision;
    try {
      const result = await api(base + '/activity');
      if (startedAt === revision) render(result);
    } catch {
      if (lastStatus?.controls?.configured) status.textContent = 'Lamp status unavailable';
    } finally { polling = false; }
  }

  function read(input) {
    if (input.type === 'checkbox') return input.checked;
    return input.type === 'number' ? input.valueAsNumber : input.value.trim();
  }

  function renderScene() {
    const scene = scenes[state.value];
    for (const input of sceneInputs) input.value = scene[input.dataset.rgbScene];
    for (const field of form.querySelectorAll('[data-rgb-native]')) field.hidden = scene.effect !== 'wled';
  }

  function renderPresets() {
    const choices = catalog.scene_presets?.[state.value] || {};
    preset.replaceChildren(new Option('Choose a preset', ''), ...Object.keys(choices).map(name => new Option(name, name)));
    renderScene();
  }

  function renderController() {
    const esp = form.elements.controller.value === 'esp';
    byId('rgb-lamp-token-field').hidden = !esp;
    byId('rgb-lamp-segment-field').hidden = esp;
    byId('rgb-lamp-master-field').hidden = esp;
    const native = form.querySelector('[data-rgb-scene="effect"] option[value="wled"]');
    if (native) native.disabled = esp;
  }

  function showSettings(settings) {
    for (const input of settingsInputs) {
      if (input.type === 'checkbox') input.checked = settings[input.name];
      else input.value = settings[input.name];
    }
    form.elements.token.value = '';
    form.elements.token.placeholder = settings.has_token ? 'Saved · leave blank to keep it' : 'Firmware token';
    scenes = structuredClone(settings.scenes);
    renderController();
    renderPresets();
  }

  async function loadSettings() {
    if (catalog || loading || active() !== 'settings') return;
    loading = true;
    try {
      catalog = await api(base);
      state.replaceChildren(...Object.entries(catalog.states).map(([key, label]) => new Option(label, key)));
      form.querySelector('[data-rgb-scene="effect"]').replaceChildren(
        ...Object.entries(catalog.effects).map(([key, label]) => new Option(label, key)));
      showSettings(catalog.settings);
      form.hidden = false;
      notice.textContent = catalog.settings.host ? '' : 'Enter your controller address to set up the lamp.';
    } catch (error) {
      notice.textContent = error.message;
    } finally { loading = false; }
  }

  function onView() {
    if (active() === 'settings') {
      loadSettings();
      if (new URLSearchParams(location.hash.split('?')[1]).get('focus') === 'rgb-lamp') {
        requestAnimationFrame(() => byId('rgb-lamp').scrollIntoView({block: 'start'}));
      }
    } else refresh();
  }

  follow.addEventListener('change', () => quickSave({enabled: follow.checked}));
  mode.addEventListener('change', () => quickSave({lighting_mode: mode.value}));
  brightness.addEventListener('input', () => {
    dragging = true;
    brightnessValue.textContent = brightness.value + '%';
  });
  brightness.addEventListener('change', () => quickSave({brightness_limit: brightness.valueAsNumber}));
  brightness.addEventListener('blur', () => { dragging = false; });
  state.addEventListener('change', renderPresets);
  form.elements.controller.addEventListener('change', renderController);
  preset.addEventListener('change', () => {
    Object.assign(scenes[state.value], catalog.scene_presets?.[state.value]?.[preset.value] || {});
    renderScene();
  });
  for (const input of sceneInputs) input.addEventListener('input', () => {
    if (!input.validity.valid) return;
    scenes[state.value][input.dataset.rgbScene] = read(input);
    if (input.dataset.rgbScene === 'effect') renderScene();
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    const values = Object.fromEntries(settingsInputs.map(input => [input.name, read(input)]));
    const token = form.elements.token.value.trim();
    if (token) values.token = token;
    values.scenes = scenes;
    notice.textContent = 'Saving…';
    save(values, result => {
      showSettings(result.settings);
      notice.textContent = 'Lamp settings saved.';
    }, message => { notice.textContent = message; });
  });
  byId('rgb-lamp-check').addEventListener('click', async event => {
    const button = event.currentTarget;
    button.disabled = true;
    notice.textContent = 'Checking the saved controller…';
    try {
      const result = await api(base + '/inspect', {method: 'POST'});
      notice.textContent = result.device + ' connected · ' + result.pixels + ' LEDs';
    } catch (error) { notice.textContent = error.message; }
    finally { button.disabled = false; }
  });
  window.addEventListener('hashchange', onView);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      loadSettings();
      refresh();
    }
  });
  setInterval(refresh, 3000);
  onView();
})();
