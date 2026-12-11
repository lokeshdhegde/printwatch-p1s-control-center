'use strict';

(() => {
  const dialog = $('#skip-objects-dialog');
  const open = $('#open-skip-objects');
  const close = $('#skip-objects-close');
  const send = $('#skip-objects-send');
  const help = $('#skip-objects-help');
  const map = $('#skip-objects-map');
  const list = $('#skip-objects-list');
  const endpoint = '/api/printer/skip-objects';
  let plan, pending = false, generation = 0;

  function selected() {
    return [...list.querySelectorAll('input:checked:not(:disabled)')].map(input => Number(input.value));
  }

  function updateSelection() {
    const ids = selected();
    const remaining = plan.objects.filter(item => !item.skipped).length;
    send.disabled = pending || !ids.length || ids.length >= remaining;
    help.textContent = ids.length >= remaining ? 'Keep at least one object on the plate.'
      : 'Plate ' + plan.plate + ' · ' + ids.length + ' selected';
    for (const mark of map.querySelectorAll('button')) {
      mark.setAttribute('aria-pressed', String(ids.includes(Number(mark.dataset.object))));
    }
  }

  open.addEventListener('click', async () => {
    const request = ++generation;
    plan = null;
    list.replaceChildren();
    map.replaceChildren();
    map.hidden = true;
    send.disabled = true;
    help.textContent = 'Reading the active sliced plate…';
    if (!dialog.open) dialog.showModal();
    try {
      const result = await api(endpoint);
      if (request !== generation || !dialog.open) return;
      plan = result;
      if (plan.image) {
        const image = new Image();
        image.alt = 'Top-down object map of the active plate';
        image.src = plan.image;
        map.append(image);
        map.hidden = false;
      }
      for (const [index, item] of plan.objects.entries()) {
        const number = index + 1;
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.value = item.id;
        input.disabled = item.skipped || !item.selectable;
        const label = document.createElement('label');
        label.append(input, document.createTextNode(number + '. ' + item.name +
          (item.skipped ? ' · Skipped' : !item.selectable ? ' · Position unavailable' : '')));
        list.append(label);
        input.addEventListener('change', updateSelection);
        if (item.position && plan.image) {
          const mark = document.createElement('button');
          mark.type = 'button';
          mark.dataset.object = item.id;
          mark.style.left = item.position[0] * 100 + '%';
          mark.style.top = item.position[1] * 100 + '%';
          mark.textContent = number;
          mark.setAttribute('aria-label', item.name + ', object ' + number);
          mark.disabled = input.disabled;
          mark.addEventListener('click', () => { input.checked = !input.checked; updateSelection(); });
          map.append(mark);
        }
      }
      updateSelection();
    } catch (error) {
      if (request === generation) help.textContent = error.message;
    }
  });

  close.addEventListener('click', () => dialog.close());
  dialog.addEventListener('cancel', event => { if (pending) event.preventDefault(); });
  send.addEventListener('click', async () => {
    if (!plan || pending) return;
    const ids = selected();
    if (!ids.length || !window.confirm('Skip ' + ids.length + (ids.length === 1 ? ' object' : ' objects') +
      ' on this plate? This cannot be undone during the print.')) return;
    pending = true;
    send.disabled = close.disabled = true;
    for (const input of dialog.querySelectorAll('input, #skip-objects-map button')) input.disabled = true;
    help.textContent = 'Waiting for the printer to confirm…';
    try {
      const result = await api(endpoint, {method: 'POST', body: {review: plan.review, objects: ids, confirm: 'SKIP OBJECTS'}});
      help.textContent = result.message;
    } catch (error) {
      help.textContent = error.message;
    } finally {
      pending = false;
      plan = null;
      close.disabled = false;
    }
  });
})();
