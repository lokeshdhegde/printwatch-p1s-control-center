'use strict';

let cloudPrinterSignature = '';
let lastCloudChallenge = null;
let cloudFormLoaded = false;

function updateConnectionFields() {
  const cloud = $('#connection-mode').value === 'cloud';
  $('#connection-description').textContent = cloud ? 'Uses your signed-in Bambu account for status. Cloud login does not unlock unsigned controls on protected firmware. The saved local IP is used independently for the built-in camera.' : 'Uses the printer IP, serial and access code for local status/camera access. Newer firmware requires LAN Only + Developer Mode for this app’s direct controls. An access code alone does not enable Pause.';
  $('#connection-mode-badge').textContent = cloud ? 'BAMBU CLOUD' : 'LOCAL LAN';
}
$('#connection-mode').addEventListener('change', updateConnectionFields);

function renderCloud(cloud, monitor) {
  if (!cloud) {
    setBadge('#cloud-badge','UPDATE REQUIRED','warning');
    ['#cloud-login-button','#cloud-email-login'].forEach(selector => $(selector).disabled = true);
    $('#cloud-error').textContent = 'This server is running an older backend. Open the updated app instance, or restart this server, to use Bambu Cloud sign-in.';
    $('#cloud-error').hidden = false;
    return;
  }
  const authenticated = cloud.authenticated;
  if (!cloudFormLoaded) {
    if (!$('#cloud-account').value) $('#cloud-account').value = cloud.remembered_account || cloud.account || '';
    $('#cloud-region').value = cloud.remembered_region || cloud.region || 'global';
    cloudFormLoaded = true;
  }
  $('#cloud-password').placeholder = cloud.has_saved_password ? 'Saved · leave blank to use remembered password' : 'Your Bambu account password';
  $('#cloud-remembered-note').textContent = cloud.storage_error || (cloud.session_only ? 'This running server uses memory-only login. Restart with the updated code to remember your next sign-in.' : `${cloud.remembered_account ? 'Login remembered locally' : 'Your next successful login will be remembered'} · ${cloud.credential_storage}. Bambu may still request verification when a session expires.`);
  $('#cloud-forget').hidden = !cloud.remembered_account && !authenticated;
  const challenge = cloud.challenge;
  $('#cloud-login-form').hidden = !!authenticated || !!challenge;
  $('#cloud-verify-form').hidden = !!authenticated || !challenge;
  $('#cloud-signed-in').hidden = !authenticated;
  setBadge('#cloud-badge', cloud.busy ? 'CONNECTING' : authenticated ? 'SIGNED IN' : challenge ? 'VERIFY ACCOUNT' : 'SIGNED OUT', authenticated ? 'good' : challenge ? 'warning' : '');
  const blocked = monitor.running || monitor.action_in_progress || cloud.busy;
  ['#cloud-login-button','#cloud-email-login','#cloud-verify-button','#cloud-start-over','#cloud-logout','#cloud-forget'].forEach(selector => disableUnlessBusy(selector,blocked));
  disableUnlessBusy('#cloud-resend',blocked || challenge !== 'email' || cloud.resend_after_seconds > 0);
  $('#cloud-resend').hidden = challenge !== 'email';
  $('#cloud-resend').textContent = cloud.resend_after_seconds > 0 ? `Resend in ${cloud.resend_after_seconds}s` : 'Resend email code';
  if (challenge) {
    $('#cloud-verify-title').textContent = challenge === 'totp' ? 'Open your authenticator app' : 'Check your email';
    $('#cloud-verify-description').textContent = challenge === 'totp' ? 'Enter the current verification code from the authenticator for your Bambu account.' : `Enter the sign-in code sent to ${cloud.account}. Check spam if it hasn’t arrived.`;
    if (challenge !== lastCloudChallenge) $('#cloud-code').value = '';
  }
  lastCloudChallenge = challenge;
  if (authenticated) {
    $('#cloud-account-name').textContent = cloud.account;
    $('#cloud-session-note').textContent = `${cloud.region === 'china' ? 'Mainland China' : 'Global'} · ${cloud.session_only ? 'Session in memory · updated server needed for persistence' : 'Login saved · restored after restart'}`;
    const signature = JSON.stringify([cloud.printers,currentState?.settings.printer.serial,blocked]);
    if (signature !== cloudPrinterSignature) {
      cloudPrinterSignature = signature;
      $('#cloud-printer-list').innerHTML = cloud.printers.length ? cloud.printers.map(printer => `<div class="cloud-device"><div><strong><i class="dot ${printer.online?'good':''}"></i>${escapeHTML(printer.name)}</strong><p>${escapeHTML(printer.model)} · ${printer.online?'Online':'Offline'}</p><small>${escapeHTML(printer.serial)}</small></div><div class="cloud-device-controls"><button class="button small primary" type="button" data-cloud-printer="${escapeHTML(printer.serial)}" data-transport="cloud" ${blocked?'disabled':''}>Use Cloud</button><button class="button small" type="button" data-cloud-printer="${escapeHTML(printer.serial)}" data-transport="lan" ${blocked?'disabled':''}>Import for LAN</button></div></div>`).join('') : '<p class="cloud-device-note">No printers are bound to this account. Check the region and bind your P1S in Bambu Handy, then refresh this list.</p>';
      $$('[data-cloud-printer]').forEach(button => button.addEventListener('click',() => cloudOperation(button,async () => {
        await saveSettings();
        const saved = await api('/api/cloud/printers/select',{method:'POST',body:{serial:button.dataset.cloudPrinter,connection_mode:button.dataset.transport}});
        populateSettings(saved);
        toast(button.dataset.transport === 'cloud' ? 'Cloud printer selected. Click Connect printer below.' : 'Printer details imported. Add its local IP, save, then connect.');
      })));
    }
  } else {
    cloudPrinterSignature = '';
    $('#cloud-printer-list').replaceChildren();
  }
}

async function cloudOperation(button, operation) {
  await withBusy(button,async () => {
    $('#cloud-error').hidden = true;
    try { await operation(); }
    catch (error) { $('#cloud-error').textContent = error.message; $('#cloud-error').hidden = false; throw error; }
  });
}
async function cloudLogin(method, button) {
  if (!$('#cloud-account').reportValidity()) return;
  const password = $('#cloud-password').value;
  if (method === 'password' && !password && !currentState?.cloud.has_saved_password) { toast('Enter your password or use an email code.',true); return; }
  await cloudOperation(button,async () => {
    try {
      const result = await api('/api/cloud/login',{method:'POST',body:{account:$('#cloud-account').value.trim(),password:method==='password'?password:'',region:$('#cloud-region').value,method}});
      toast(result.authenticated ? 'Signed in to Bambu. Select your printer below.' : result.challenge === 'totp' ? 'Enter your authenticator code.' : 'Sign-in code requested. Check your email.');
    } finally { $('#cloud-password').value = ''; }
  });
}
$('#cloud-login-form').addEventListener('submit',event => { event.preventDefault(); cloudLogin('password',$('#cloud-login-button')); });
$('#cloud-email-login').addEventListener('click',() => cloudLogin('email_code',$('#cloud-email-login')));
$('#cloud-verify-form').addEventListener('submit',event => {
  event.preventDefault();
  cloudOperation($('#cloud-verify-button'),async () => {
    try { await api('/api/cloud/verify',{method:'POST',body:{code:$('#cloud-code').value.trim()}}); toast('Signed in to Bambu. Select your printer below.'); }
    finally { $('#cloud-code').value = ''; }
  });
});
$('#cloud-resend').addEventListener('click',() => cloudOperation($('#cloud-resend'),async () => { await api('/api/cloud/resend',{method:'POST'}); toast('Another sign-in code requested. Check your email.'); }));
async function logoutCloud(button) {
  await cloudOperation(button,async () => { await api('/api/cloud/logout',{method:'POST'}); $('#cloud-password').value = ''; $('#cloud-code').value = ''; toast('Signed out. Saved account details remain until you choose Forget login.'); });
}
$('#cloud-forget').addEventListener('click',() => cloudOperation($('#cloud-forget'),async () => {
  await api('/api/cloud/forget',{method:'POST'});
  $('#cloud-account').value = ''; $('#cloud-password').value = ''; $('#cloud-code').value = '';
  toast('Saved Bambu Cloud login removed. Printer connection settings are still saved.');
}));
$('#cloud-start-over').addEventListener('click',() => logoutCloud($('#cloud-start-over')));
$('#cloud-logout').addEventListener('click',() => logoutCloud($('#cloud-logout')));
$('#cloud-refresh').addEventListener('click',() => cloudOperation($('#cloud-refresh'),async () => { await api('/api/cloud/printers/refresh',{method:'POST'}); toast('Printer list refreshed.'); }));
