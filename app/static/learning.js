'use strict';
let learningStatus = null, learningExample = null, learningRows = [], learningBoxes = [], learningOffset = 0;
let learningDrawing = null, learningBusy = false, learningPoll = false, learningSettingsReady = false;
const learningCanvas = $('#learning-canvas'), learningImage = $('#learning-image');
function learningError(error) { $('#learning-error').textContent = error.message; $('#learning-error').hidden = false; }
async function learningAction(action) {
  if (learningBusy) return;
  learningBusy = true; $('#learning-error').hidden = true;
  try { await action(); await refreshLearning(true); }
  catch (error) { learningError(error); toast(error.message,true); }
  finally { learningBusy = false; }
}
async function refreshLearning(list=false) {
  if (learningPoll || (activeView !== 'learning' && !list)) return;
  learningPoll = true;
  try {
    learningStatus = await api('/api/learning');
    const s = learningStatus, stats = s.stats;
    if (!learningSettingsReady) { $('#learning-profile').value=s.settings.profile; $('#learning-interval').value=s.settings.interval_seconds; $('#learning-enabled').checked=s.settings.enabled; learningSettingsReady=true; }
    $('#learning-counts').textContent = `${stats.reviewed} reviewed · ${stats.normal} healthy · ${stats.failure} failures · ${stats.groups} prints · ${stats.pending} waiting`;
    $('#learning-training-note').textContent = stats.training_note;
    $('#learning-warning').textContent = stats.warning || s.warning || '';
    $('#learning-warning').hidden = !stats.warning && !s.warning;
    $('#learning-active-model').textContent = s.active_model === 'base' ? 'Original detector' : `Local model ${s.active_model.slice(0,8)}`;
    const active = s.jobs.some(j => ['queued','training','evaluating'].includes(j.status));
    $('#learning-train').disabled = learningBusy || active || !stats.can_train || !!currentState?.monitor.running;
    $('#learning-rollback').disabled = learningBusy || active || s.active_model === 'base' || !!currentState?.monitor.running;
    $('#learning-jobs').innerHTML = s.jobs.map(j => {
      const running = ['queued','training','evaluating'].includes(j.status);
      const metrics = j.candidate ? `Healthy false alarms ${j.candidate.normal_false_positives}/${j.candidate.normal_count} · failure frames located ${j.candidate.failure_hits}/${j.candidate.failure_count}` : '';
      return `<article class="learning-job"><div><strong>${escapeHTML(j.status)} · ${escapeHTML(j.id.slice(0,8))}</strong><span>${j.epoch}/${j.epochs} epochs · ${j.example_count} reviewed examples</span></div><p>${escapeHTML(j.error || metrics || 'Training stays local. The active detector is unchanged.')}</p>${j.gate ? `<p>${escapeHTML(j.gate.reasons.join(' '))}</p>` : ''}${running ? `<button class="button small" data-learning-cancel="${j.id}">Cancel training</button>` : j.can_activate ? `<button class="button small" data-learning-activate="${j.id}" ${currentState?.monitor.running?'disabled':''}>Use checked model</button>` : ''}</article>`;
    }).join('') || '<p class="field-help">Candidates and their test results will appear here. Training never switches your detector automatically.</p>';
    $$('[data-learning-cancel]').forEach(b => b.addEventListener('click',() => learningAction(() => api(`/api/learning/models/${b.dataset.learningCancel}/cancel`,{method:'POST'}))));
    $$('[data-learning-activate]').forEach(b => b.addEventListener('click',() => learningAction(async () => { await api(`/api/learning/models/${b.dataset.learningActivate}/activate`,{method:'POST'}); toast('Checked local model selected. Auto-pause remains disarmed.'); })));
    if (list || activeView === 'learning') await refreshLearningRows();
  } catch (error) { learningError(error); }
  finally { learningPoll = false; }
}
async function refreshLearningRows() {
  const response = await api(`/api/learning/examples?status=${$('#learning-filter').value}&offset=${learningOffset}`);
  learningRows = response.examples;
  $('#learning-page').textContent = `${response.total ? learningOffset+1 : 0}–${Math.min(learningOffset+50,response.total)} of ${response.total}`;
  $('#learning-previous').disabled = learningOffset === 0;
  $('#learning-next').disabled = learningOffset+50 >= response.total;
  $('#learning-examples').innerHTML = learningRows.map(r => `<button class="learning-thumb ${r.id===learningExample?.id?'selected':''}" data-learning-example="${r.id}"><img src="${r.image_url}" alt="Unannotated ${escapeHTML(r.source)} example" loading="lazy"><span>${escapeHTML(r.label.replaceAll('_',' '))}</span></button>`).join('') || '<p class="field-help">No frames in this view. Start a live camera or video test, save the current live frame, or import a photo.</p>';
  $$('[data-learning-example]').forEach(b => b.addEventListener('click',() => selectLearningExample(learningRows.find(r => r.id===b.dataset.learningExample))));
  if (!learningExample && learningRows.length) selectLearningExample(learningRows[0]);
}
function selectLearningExample(record) {
  learningExample = record; learningBoxes = record.boxes.map(b => ({name:b.name,box:[...b.box]}));
  learningImage.src = record.image_url;
  $('#learning-empty').hidden = true; $('#learning-review').hidden = false;
  $('#learning-decision').value = record.label === 'pending' ? 'failure' : record.label;
  $('#learning-group').value = record.print_group || localStorage.getItem('printwatch-label-group') || '';
  $('#learning-crop-only').checked = false;
  $('#learning-source').textContent = `${record.source} · capture ${record.session.slice(0,8)}${record.frame_time != null?' · '+record.frame_time.toFixed(1)+'s':''}`;
  $('#learning-suggestions').textContent = record.suggestions.length ? `Detector suggested: ${record.suggestions.map(d => `${d.class} ${Math.round(d.confidence*100)}%`).join(', ')}. Draw your own corrections; suggestions are not labels.` : 'No model suggestions for this frame. Draw boxes if you see a failure.';
  $$('[data-learning-example]').forEach(b => b.classList.toggle('selected',b.dataset.learningExample===record.id));
  drawLearningBoxes();
}
function drawLearningBoxes() {
  if (!learningImage.naturalWidth) return;
  learningCanvas.width = learningImage.naturalWidth; learningCanvas.height = learningImage.naturalHeight;
  const ctx = learningCanvas.getContext('2d'), w = learningCanvas.width, h = learningCanvas.height;
  ctx.clearRect(0,0,w,h); ctx.lineWidth=Math.max(2,w/350); ctx.font=`${Math.max(12,w/55)}px sans-serif`;
  const all = [...learningBoxes]; if(learningDrawing) all.push({name:$('#learning-class').value,box:learningDrawing});
  all.forEach(item => { const [x1,y1,x2,y2]=item.box;ctx.strokeStyle=$('#learning-crop-only').checked?'#b5efc9':'#ff947c';ctx.fillStyle=ctx.strokeStyle;ctx.strokeRect(x1*w,y1*h,(x2-x1)*w,(y2-y1)*h);ctx.fillText($('#learning-crop-only').checked?'healthy crop':item.name,x1*w+3,Math.max(14,y1*h-5)); });
  $('#learning-box-count').textContent = `${learningBoxes.length} box${learningBoxes.length===1?'':'es'}`;
}
learningImage.addEventListener('load',drawLearningBoxes);
function learningPoint(event) { const r=learningCanvas.getBoundingClientRect(); return [Math.max(0,Math.min(1,(event.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(event.clientY-r.top)/r.height))]; }
let learningStart;
learningCanvas.addEventListener('pointerdown',event => { if(!learningExample)return;learningStart=learningPoint(event);learningDrawing=[...learningStart,...learningStart];learningCanvas.setPointerCapture(event.pointerId);event.preventDefault(); });
learningCanvas.addEventListener('pointermove',event => { if(!learningDrawing)return;const [x,y]=learningPoint(event);learningDrawing=[Math.min(x,learningStart[0]),Math.min(y,learningStart[1]),Math.max(x,learningStart[0]),Math.max(y,learningStart[1])];drawLearningBoxes(); });
learningCanvas.addEventListener('pointerup',() => { if(!learningDrawing)return; const b=learningDrawing;if(b[2]-b[0]>.005&&b[3]-b[1]>.005){if($('#learning-crop-only').checked)learningBoxes=[];learningBoxes.push({name:$('#learning-class').value,box:b});}learningDrawing=null;drawLearningBoxes(); });
learningCanvas.addEventListener('pointercancel',() => {learningDrawing=null;drawLearningBoxes();});
$('#learning-undo').addEventListener('click',() => {learningBoxes.pop();drawLearningBoxes();});
$('#learning-clear').addEventListener('click',() => {learningBoxes=[];drawLearningBoxes();});
$('#learning-decision').addEventListener('change',() => {learningBoxes=[];$('#learning-crop-only').checked=false;drawLearningBoxes();});
$('#learning-crop-only').addEventListener('change',drawLearningBoxes);
$('#learning-save-label').addEventListener('click',() => learningAction(async () => {
  if(!learningExample) throw new Error('Select an example first.');
  const label=$('#learning-decision').value, print_group=$('#learning-group').value.trim();
  if(!print_group)throw new Error('Give this print a name. Use the same name for every frame from that print.');
  let saved;
  if($('#learning-crop-only').checked) {
    if(!['normal','normal_first_layer'].includes(label)||learningBoxes.length!==1)throw new Error('Choose a healthy label and draw one region for a healthy crop.');
    saved=await api(`/api/learning/examples/${learningExample.id}/crop`,{method:'POST',body:{label,print_group,box:learningBoxes[0].box}});
  } else {
    if(label==='failure'&&!learningBoxes.length)throw new Error('Draw boxes around the actual defects, then save.');
    saved=await api(`/api/learning/examples/${learningExample.id}`,{method:'PUT',body:{label,print_group,boxes:label==='failure'?learningBoxes:[]}});
  }
  localStorage.setItem('printwatch-label-group',print_group);
  selectLearningExample(saved);toast('Your correction was saved. Model weights have not changed yet.');
}));
$('#learning-save-settings').addEventListener('click',() => learningAction(async () => {
  await api('/api/learning/settings',{method:'PUT',body:{enabled:$('#learning-enabled').checked,profile:$('#learning-profile').value.trim(),interval_seconds:Number($('#learning-interval').value)}});
  learningExample=null;learningOffset=0;$('#learning-review').hidden=true;$('#learning-empty').hidden=false;await refresh();toast('Learning collection settings saved.');
}));
$('#learning-capture').addEventListener('click',() => learningAction(async () => selectLearningExample(await api('/api/learning/capture',{method:'POST'}))));
$('#learning-import').addEventListener('change',event => learningAction(async () => {const file=event.target.files[0];if(!file)return;const form=new FormData();form.append('file',file);selectLearningExample(await api('/api/learning/upload',{method:'POST',form}));event.target.value='';}));
$('#learning-filter').addEventListener('change',() => {learningOffset=0;learningAction(refreshLearningRows);});
$('#learning-previous').addEventListener('click',() => {learningOffset=Math.max(0,learningOffset-50);learningAction(refreshLearningRows);});
$('#learning-next').addEventListener('click',() => {learningOffset+=50;learningAction(refreshLearningRows);});
$('#learning-train').addEventListener('click',() => learningAction(async () => {await api('/api/learning/train',{method:'POST',body:{epochs:Number($('#learning-epochs').value),device:$('#learning-device').value}});toast('Local candidate training started. The active detector is unchanged.');}));
$('#learning-rollback').addEventListener('click',() => learningAction(async () => {await api('/api/learning/models/base/activate',{method:'POST'});toast('Original detector restored.');}));
window.addEventListener('hashchange',() => {if(activeView==='learning')refreshLearning(true);});
setInterval(() => refreshLearning(),3000);
if(activeView==='learning')refreshLearning(true);
