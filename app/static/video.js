'use strict';

let videoSource = 'file';
const videoRates = {file:'5',stream:'2'};
let videoFile = null;
let videoJob = null;
let videoBusy = false;
let videoPollBusy = false;
let videoFrameSeen = -1;
let videoOutputSeen = '';
let videoJobSeen = '';
let videoListSignature = '';
let videosAvailable = true;
const videoTerminal = new Set(['completed','cancelled','failed','interrupted']);

function videoTime(value) {
  const seconds = Math.max(0, Number(value) || 0);
  return `${Math.floor(seconds/60)}:${Math.floor(seconds%60).toString().padStart(2,'0')}`;
}
function updateVideoControls() {
  const running = videoJob && !videoTerminal.has(videoJob.status);
  const monitoring = !!currentState?.monitor.running;
  $('#video-monitor-warning').hidden = !monitoring;
  $('#video-analyze').disabled = !videosAvailable || videoBusy || running || monitoring || currentState?.model.status !== 'ready' || (videoSource === 'file' ? !videoFile : !$('#video-stream-url').value.trim());
  $('#video-analyze').innerHTML = videoBusy ? 'Uploading…' : `${videoSource === 'file' ? 'Analyze video' : 'Start stream test'} <svg><use href="#i-arrow"/></svg>`;
  $('#video-stop').hidden = !running;
  $('#video-stop').disabled = videoBusy || videoJob?.status === 'finalizing';
  ['#video-file','#video-stream-url','#video-stream-duration','#video-confidence','#video-sample-fps','#video-print-stage'].forEach(selector => $(selector).disabled = !!running || videoBusy);
  $$('[data-video-source]').forEach(button => button.disabled = !!running || videoBusy);
  $$('[data-video-job]').forEach(button => button.disabled = !!running && button.dataset.videoJob !== videoJob.id);
}
function selectVideo(file) {
  if (!file) return;
  if (file.size > 200*1024*1024) { toast('Choose a video smaller than 200 MB.',true); return; }
  if (!/\.(mp4|mov|m4v|avi|mkv|webm)$/i.test(file.name)) { toast('Choose an MP4, MOV, AVI, MKV, or WebM video.',true); return; }
  videoFile = file;
  $('#video-selected-file').textContent = `${file.name} · ${(file.size/1024/1024).toFixed(1)} MB`;
  $('#video-selected-file').hidden = false;
  $('#video-error').hidden = true;
  updateVideoControls();
}
$('#video-file').addEventListener('change',event => selectVideo(event.target.files[0]));
['dragenter','dragover'].forEach(name => $('#video-drop-zone').addEventListener(name,event => { event.preventDefault(); $('#video-drop-zone').classList.add('dragover'); }));
['dragleave','drop'].forEach(name => $('#video-drop-zone').addEventListener(name,event => { event.preventDefault(); $('#video-drop-zone').classList.remove('dragover'); }));
$('#video-drop-zone').addEventListener('drop',event => { if (!videoBusy && !(videoJob && !videoTerminal.has(videoJob.status))) selectVideo(event.dataTransfer.files[0]); });
$$('[data-video-source]').forEach(button => button.addEventListener('click',() => {
  videoRates[videoSource] = $('#video-sample-fps').value;
  videoSource = button.dataset.videoSource;
  $('#video-sample-fps').value = videoRates[videoSource];
  $$('[data-video-source]').forEach(b => b.classList.toggle('active',b===button));
  $('#video-file-source').hidden = videoSource !== 'file';
  $('#video-stream-source').hidden = videoSource !== 'stream';
  updateVideoControls();
}));
$('#video-confidence').addEventListener('input',event => $('#video-confidence-value').textContent = `${event.target.value}%`);
$('#video-stream-url').addEventListener('input',updateVideoControls);

function uploadVideo(form) {
  return new Promise((resolve,reject) => {
    const upload = new XMLHttpRequest();
    upload.open('POST','/api/videos/upload');
    upload.setRequestHeader('X-Printwatch-Request','1');
    upload.upload.onprogress = event => {
      $('#video-upload-status').hidden = false;
      $('#video-upload-status').textContent = event.lengthComputable ? `Uploading to this machine · ${Math.round(event.loaded/event.total*100)}%` : 'Uploading to this machine…';
    };
    upload.onerror = () => reject(new Error('Video upload failed. Check the local server connection.'));
    upload.onload = () => {
      let result;
      try { result=JSON.parse(upload.responseText); } catch { reject(new Error('Unexpected upload response.')); return; }
      if (upload.status >= 200 && upload.status < 300) resolve(result);
      else reject(new Error(typeof result.detail === 'string' ? result.detail : 'Video upload was not accepted.'));
    };
    upload.send(form);
  });
}
$('#video-analyze').addEventListener('click',async () => {
  if (videoBusy) return;
  videoBusy = true; updateVideoControls(); $('#video-error').hidden = true;
  try {
    let job;
    const confidence = Number($('#video-confidence').value)/100, sample_fps = Number($('#video-sample-fps').value);
    if (videoSource === 'file') {
      if (!videoFile) return;
      const form = new FormData(); form.append('file',videoFile); form.append('confidence',confidence); form.append('sample_fps',sample_fps); form.append('stage',$('#video-print-stage').value);
      job = await uploadVideo(form);
    } else {
      const url = $('#video-stream-url').value.trim();
      if (!/^(https?|rtsps?):\/\//i.test(url)) throw new Error('Enter a direct HTTP(S) MJPEG or RTSP(S) URL.');
      job = await api('/api/videos/stream',{method:'POST',body:{url,confidence,sample_fps,stage:$('#video-print-stage').value,duration_seconds:Number($('#video-stream-duration').value)}});
    }
    videoJob = job;
    localStorage.setItem('printwatch-video-job',job.id);
    renderVideo(job);
    await refreshVideoHistory();
  } catch (error) { $('#video-error').textContent = error.message; $('#video-error').hidden = false; toast(error.message,true); }
  finally { videoBusy = false; $('#video-upload-status').hidden = true; updateVideoControls(); }
});
$('#video-stop').addEventListener('click',async () => {
  if (!videoJob) return;
  $('#video-stop').disabled = true;
  try { renderVideo(await api(`/api/videos/${videoJob.id}/stop`,{method:'POST'})); toast('Stopping analysis and finishing the review clip…'); }
  catch (error) { toast(error.message,true); }
  finally { updateVideoControls(); }
});

function renderVideo(job) {
  const previousStatus = videoJob?.status;
  videoJob = job;
  const terminal = videoTerminal.has(job.status);
  if (videoJobSeen !== job.id) {
    videoJobSeen = job.id; videoFrameSeen = -1; videoOutputSeen = '';
    $('#video-player').pause(); $('#video-player').removeAttribute('src'); $('#video-player').load();
    $('#video-live-preview').removeAttribute('src');
  }
  $('#video-result-heading').textContent = job.name || 'Video inspection';
  setBadge('#video-status-badge',job.status.toUpperCase(),job.status==='completed'?'good':job.status==='failed'?'danger':terminal?'warning':'');
  $('#video-empty').hidden = !!job.preview_url;
  $('#video-live-preview').hidden = !job.preview_url || !!job.video_url;
  $('#video-player').hidden = !job.video_url;
  $('#video-preview-caption').hidden = !job.preview_url || !!job.video_url;
  if (job.preview_url && videoFrameSeen !== job.frames_checked) {
    $('#video-live-preview').src = `${job.preview_url}?frame=${job.frames_checked}`;
    videoFrameSeen = job.frames_checked;
  }
  if (job.video_url && videoOutputSeen !== job.video_url) {
    $('#video-player').src = job.video_url;
    videoOutputSeen = job.video_url;
  }
  $('#video-progress-panel').hidden = false;
  const total = job.duration_seconds || job.limit_seconds || 0;
  const percent = terminal ? 100 : total ? Math.min(99, job.processed_seconds / total * 100) : 0;
  $('#video-progress-bar').style.width = `${percent}%`;
  $('#video-progress-title').textContent = {uploading:'Uploading…',queued:'Waiting for frames…',running:job.source==='stream'?'Checking live stream…':'Analyzing video…',finalizing:'Finalizing MP4…',completed:'Analysis complete',cancelled:'Analysis stopped · partial result',failed:'Analysis could not finish',interrupted:'Interrupted by app restart'}[job.status] || job.status;
  $('#video-progress-text').textContent = `${job.frames_checked} frames · ${videoTime(job.processed_seconds)}${total?' / '+videoTime(total):''}`;
  $('#video-progress-note').textContent = job.error || job.warning || (terminal ? 'Sampled video test only. No printer commands were issued.' : `Analyzing up to ${job.sample_fps} frames per second. Tests never pause or control a printer.`);
  $('#video-summary').hidden = !job.frames_checked;
  $('#video-frames').textContent = job.frames_checked;
  $('#video-positive').textContent = job.positive_frames;
  $('#video-confirmed').textContent = job.confirmed_frames ?? '—';
  $('#video-peak-class').textContent = job.confirmed_frames == null ? 'Earlier detector · re-run to compare' : '3 of 5 nearby findings';
  $('#video-timeline-panel').hidden = !job.frames_checked;
  $('#video-timeline-end').textContent = videoTime(job.duration_seconds || job.processed_seconds);
  const timeline = job.timeline || [];
  const bins = [];
  const group = Math.max(1,Math.ceil(timeline.length/240));
  for (let i=0;i<timeline.length;i+=group) {
    const frames=timeline.slice(i,i+group);
    bins.push(frames.find(frame => frame.review?.sustained) || frames.find(frame => frame.count) || frames[0]);
  }
  $('#video-timeline').innerHTML = bins.map(frame => `<button class="${frame.review?.sustained ? 'flagged' : frame.count ? 'advisory' : ''}" title="${videoTime(frame.time_seconds)} · ${frame.review?.state || 'possible'} · ${frame.count} finding(s)" aria-label="Inspect ${videoTime(frame.time_seconds)}" data-video-time="${frame.playback_time_seconds}"></button>`).join('');
  $('#video-findings').innerHTML = timeline.filter(frame => frame.count).slice(0,100).map(frame => {
    const classes = Object.entries(frame.scores).filter(([,score]) => score>0).map(([name,score]) => `${name} ${Math.round(score*100)}%`).join(' · ');
    return `<button class="video-finding" data-video-time="${frame.playback_time_seconds}"><span>${videoTime(frame.time_seconds)} · ${escapeHTML(frame.review?.state || 'possible')} · ${frame.count} finding${frame.count===1?'':'s'}</span><span>${escapeHTML(classes)}</span></button>`;
  }).join('') || '<p class="field-help">No target defects detected in the sampled frames.</p>';
  $$('[data-video-time]').forEach(button => button.addEventListener('click',() => {
    if (!job.video_url) { toast('Annotated playback is available after the video finishes.'); return; }
    $('#video-player').currentTime = Number(button.dataset.videoTime);
    $('#video-player').pause();
  }));
  $('#video-download').hidden = !job.video_url;
  if (job.video_url) $('#video-download').href = job.video_url;
  $('#video-export-json').href = job.result_url;
  if (job.error) { $('#video-error').textContent = job.error; $('#video-error').hidden = false; }
  updateVideoControls();
  if (terminal && previousStatus && !videoTerminal.has(previousStatus)) { refreshVideoHistory(); refreshEvents(); }
}

async function refreshVideoHistory() {
  try {
    const history = await api('/api/videos');
    videosAvailable = true;
    const signature = JSON.stringify(history);
    if (signature !== videoListSignature) {
      videoListSignature = signature;
      $('#video-history').innerHTML = history.length ? history.map(job => `<button class="video-history-row" data-video-job="${job.id}"><svg><use href="#i-video"/></svg><strong>${escapeHTML(job.name)}</strong><small>${job.frames_checked} frames</small><span class="badge">${escapeHTML(job.status)}</span></button>`).join('') : '<div class="empty-small">Video and stream tests will appear here.</div>';
      $$('[data-video-job]').forEach(button => button.addEventListener('click',async () => {
        try { renderVideo(await api(`/api/videos/${button.dataset.videoJob}`)); localStorage.setItem('printwatch-video-job',button.dataset.videoJob); }
        catch (error) { toast(error.message,true); }
      }));
    }
    if (!videoJob && history.length) {
      const saved = localStorage.getItem('printwatch-video-job');
      const id = history.some(job => job.id===saved) ? saved : history[0].id;
      renderVideo(await api(`/api/videos/${id}`));
    }
  } catch {
    videosAvailable = false;
    if (activeView === 'videos') { $('#video-error').textContent = 'Video lab needs the updated app server. Open the latest app instance or restart Printwatch.'; $('#video-error').hidden = false; }
  }
  updateVideoControls();
}
async function pollVideo() {
  updateVideoControls();
  if (videoPollBusy || !videoJob || videoTerminal.has(videoJob.status)) return;
  videoPollBusy = true;
  try { renderVideo(await api(`/api/videos/${videoJob.id}`)); }
  catch (error) { $('#video-error').textContent = error.message; $('#video-error').hidden = false; }
  finally { videoPollBusy = false; }
}
$('#video-player').addEventListener('error',() => {
  if (videoOutputSeen) { $('#video-live-preview').hidden = false; $('#video-progress-note').textContent = 'This browser could not play the export. Download the MP4 or review the JSON timestamps.'; }
});
window.addEventListener('hashchange',() => { if (activeView === 'videos') refreshVideoHistory(); });
refreshVideoHistory(); setInterval(pollVideo,1000);
