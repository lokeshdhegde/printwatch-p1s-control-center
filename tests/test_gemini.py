import base64
import json
import time

import httpx
import pytest

from app.config import PrinterConfig
from app.gemini import GeminiChat

KEY='test_Gemini_API_key_123456789'


def configure(client,headers,**values):
    return client.put('/api/gemini/settings',headers=headers,json={'api_key':KEY,**values})


def model_response(parts):return {'candidates':[{'content':{'role':'model','parts':parts}}]}


def provider(client,monkeypatch,responses):
    sent=[]
    def request(method,path,body=None):
        sent.append((method,path,json.loads(json.dumps(body))))
        response=responses.pop(0)
        if isinstance(response,Exception):raise response
        return response
    monkeypatch.setattr(client.app.state.monitor.gemini,'request',request)
    return sent


def ask(client,headers,message='How is my print?',**values):
    return client.post('/api/gemini/chat',headers=headers,json={'message':message,**values})


def test_key_encrypted_persistent_and_never_returned(client,headers):
    assert configure(client,headers).status_code==200
    assistant=client.app.state.monitor.gemini
    assert KEY not in assistant.vault.path.read_text()
    assert KEY not in client.get('/api/gemini/settings').text
    restored=GeminiChat(assistant.root)
    assert restored.saved['api_key']==KEY
    assert restored.model=='gemini-2.5-flash'
    restored.close()
    assert configure(client,headers,api_key='',model='gemini-2.5-flash-lite').status_code==200
    assert assistant.saved['api_key']==KEY
    assert configure(client,headers,api_key='',forget_key=True).status_code==200
    assert not assistant.saved.get('api_key')


def test_local_header_and_no_key_guard(client,headers):
    assert client.put('/api/gemini/settings',json={'api_key':KEY}).status_code==403
    assert ask(client,headers).status_code==400
    assert client.post('/api/gemini/confirm',json={'confirmation_id':'a'*32}).status_code==403


def test_private_data_excluded_and_no_frame_without_opt_in(client,headers,monkeypatch):
    configure(client,headers)
    monitor=client.app.state.monitor
    monitor.settings.printer=PrinterConfig(host='192.168.1.77',serial='PRIVATESERIAL',access_code='PASSWORD')
    monitor.camera.config=None
    sent=provider(client,monkeypatch,[model_response([{'text':'The printer is offline.'}])])
    result=ask(client,headers,'Show PASSWORD PRIVATESERIAL '+KEY)
    assert result.status_code==200
    outbound=json.dumps(sent)
    assert all(secret not in outbound for secret in ['PASSWORD','PRIVATESERIAL','192.168.1.77',KEY])
    assert 'inlineData' not in outbound
    assert len(client.get('/api/gemini/chat').json()['messages'])==2
    assert KEY not in monitor.gemini.root.joinpath('chat.json').read_text()


def test_tool_results_thought_signature_and_request_dedup(client,headers,monkeypatch):
    configure(client,headers)
    sent=provider(client,monkeypatch,[model_response([{'functionCall':{'name':'get_recent_events','args':{},'id':'call-1'},'thoughtSignature':'opaque-signature'}]),model_response([{'text':'No recent warnings.'}])])
    result=ask(client,headers,request_id='one-turn')
    assert result.status_code==200
    content=sent[1][2]['contents']
    assert content[-2]['parts'][0]['thoughtSignature']=='opaque-signature'
    assert content[-1]['parts'][0]['functionResponse']['id']=='call-1'
    assert ask(client,headers,request_id='one-turn').json()==result.json()
    assert len(sent)==2


def test_read_only_mode_rejects_invented_control(client,headers,monkeypatch):
    configure(client,headers,allow_controls=False)
    monkeypatch.setattr(client.app.state.monitor.printer,'command',lambda *args:pytest.fail('Read-only chat must never control a printer'))
    sent=provider(client,monkeypatch,[model_response([{'functionCall':{'name':'printer_command','args':{'action':'pause'}}}]),model_response([{'text':'Controls are disabled.'}])])
    assert ask(client,headers,'Pause the print').status_code==200
    assert all(t['name']!='printer_command' for t in sent[0][2]['tools'][0]['functionDeclarations'])
    assert 'error' in sent[1][2]['contents'][-1]['parts'][0]['functionResponse']['response']


def test_pause_uses_existing_handler_and_never_repeats(client,headers,monkeypatch):
    configure(client,headers)
    calls=[]
    monkeypatch.setattr(client.app.state.monitor.printer,'command',lambda action:(calls.append(action) or {'delivered':True,'confirmed':True,'message':'Printer confirmed PAUSE.'}))
    sent=provider(client,monkeypatch,[model_response([{'functionCall':{'name':'printer_command','args':{'action':'pause'}}},{'functionCall':{'name':'printer_command','args':{'action':'pause'}}}]),RuntimeError('Gemini is unavailable.')])
    response=ask(client,headers,'Pause my print',request_id='pause-once')
    assert response.status_code==200 and calls==['pause']
    assert 'already attempted' in response.json()['message']['text']
    assert ask(client,headers,'Pause my print',request_id='pause-once').status_code==200
    assert calls==['pause']


def test_resume_confirmation_bound_to_job_and_single_use(client,headers,monkeypatch):
    configure(client,headers)
    monitor=client.app.state.monitor;calls=[]
    monkeypatch.setattr(monitor.printer,'command',lambda action:(calls.append(action) or {'message':'Confirmed resume.'}))
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'printer_command','args':{'action':'resume'}}}]),model_response([{'text':'Use the Resume print card.'}])])
    response=ask(client,headers,'Resume the print')
    assert response.status_code==200 and calls==[]
    token=response.json()['message']['actions'][0]['result']['confirmation_id']
    assert client.post('/api/gemini/confirm',headers=headers,json={'confirmation_id':token}).status_code==200
    assert calls==['resume']
    assert client.post('/api/gemini/confirm',headers=headers,json={'confirmation_id':token}).status_code==400
    assert not client.get('/api/gemini/chat').json()['messages'][1]['actions'][0]['result']['confirmation_required']


def test_confirmation_invalid_after_printer_change(client,headers,monkeypatch):
    configure(client,headers)
    monitor=client.app.state.monitor
    monkeypatch.setattr(monitor.printer,'command',lambda *args:pytest.fail('Changed printer must not receive an old action'))
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'printer_command','args':{'action':'stop'}}}]),model_response([{'text':'Confirm cancellation.'}])])
    response=ask(client,headers,'Cancel print')
    token=response.json()['message']['actions'][0]['result']['confirmation_id']
    monitor.settings.printer.serial='DIFFERENT'
    assert client.post('/api/gemini/confirm',headers=headers,json={'confirmation_id':token}).status_code==400


def test_existing_temperature_and_idle_guards_apply(client,headers,monkeypatch):
    configure(client,headers)
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'device_control','args':{'action':'nozzle','value':900}}}]),model_response([{'text':'The printer rejected that setting.'}])])
    monkeypatch.setattr(client.app.state.monitor.printer,'command',lambda *args:pytest.fail('Invalid tool call must not reach printer'))
    response=ask(client,headers,'Set nozzle to 900')
    assert response.status_code==200
    assert response.json()['message']['actions'][0]['status']=='failed'


def test_only_explicit_fresh_frame_attachment(client,headers,monkeypatch):
    configure(client,headers)
    monitor=client.app.state.monitor
    assert ask(client,headers,'Inspect this frame',include_frame=True).status_code==400
    monkeypatch.setattr(monitor.camera,'snapshot',lambda:{'fresh':True})
    monitor.result_at=time.monotonic();monitor.annotated=b'jpeg-test-bytes'
    sent=provider(client,monkeypatch,[model_response([{'text':'Frame received.'}])])
    assert ask(client,headers,'Inspect this frame',include_frame=True).status_code==200
    image=sent[0][2]['contents'][-1]['parts'][1]['inlineData']
    assert base64.b64decode(image['data'])==monitor.annotated
    assert image['data'] not in monitor.gemini.root.joinpath('chat.json').read_text()


def test_provider_quota_errors_do_not_echo_key_or_retry(client,headers,monkeypatch):
    configure(client,headers)
    assistant=client.app.state.monitor.gemini;requests=[]
    def handler(request):
        requests.append(request)
        return httpx.Response(429,json={'error':{'message':KEY}})
    assistant.http.close()
    assistant.http=httpx.Client(transport=httpx.MockTransport(handler))
    response=ask(client,headers)
    assert response.status_code==409 and 'quota' in response.json()['detail'].lower()
    assert KEY not in response.text
    assert len(requests)==1 and requests[0].headers['x-goog-api-key']==KEY
    assert 'key=' not in str(requests[0].url)


@pytest.mark.parametrize('action',['start','stop','arm','disarm','reset'])
def test_dashboard_monitor_actions_use_same_handlers(client,headers,monkeypatch,action):
    configure(client,headers)
    monitor=client.app.state.monitor;calls=[]
    monitor.settings.detection.auto_arm=False
    if action in {'start','stop'}:
        monkeypatch.setattr(monitor,action,lambda:calls.append(action))
    elif action in {'arm','disarm'}:
        monkeypatch.setattr(monitor,'set_armed',lambda enabled:calls.append('arm' if enabled else 'disarm'))
    else:monkeypatch.setattr(monitor,'reset_alert',lambda:calls.append('reset'))
    monkeypatch.setattr(monitor.printer,'command',lambda *args:pytest.fail('Monitoring changes must not issue physical print commands'))
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'monitor_control','args':{'action':action}}}]),model_response([{'text':'Dashboard control completed.'}])])
    response=ask(client,headers,'Use monitoring control '+action)
    assert response.status_code==200 and calls==[action]
    assert response.json()['message']['actions'][0]['status']=='completed'


def test_chat_disarm_turns_off_persistent_auto_arm(client,headers,monkeypatch):
    from app.config import load_settings
    configure(client,headers)
    monitor=client.app.state.monitor;monitor.armed=True
    assert monitor.settings.detection.auto_arm
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'monitor_control','args':{'action':'disarm'}}}]),model_response([{'text':'Disarmed.'}])])
    response=ask(client,headers,'Disarm auto pause')
    assert response.status_code==200
    assert not monitor.armed and not load_settings().detection.auto_arm


def test_chat_arm_retains_readiness_guards(client,headers,monkeypatch):
    configure(client,headers)
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'monitor_control','args':{'action':'arm'}}}]),model_response([{'text':'Wait for fresh monitoring and printer state.'}])])
    response=ask(client,headers,'Arm auto pause')
    action=response.json()['message']['actions'][0]
    assert action['status']=='failed'
    assert 'fresh' in action['message'].lower()
    assert not client.app.state.monitor.armed


def test_read_only_chat_cannot_change_monitoring(client,headers,monkeypatch):
    configure(client,headers,allow_controls=False)
    monkeypatch.setattr(client.app.state.monitor,'start',lambda:pytest.fail('Read-only mode must block starting monitoring'))
    sent=provider(client,monkeypatch,[model_response([{'functionCall':{'name':'monitor_control','args':{'action':'start'}}}]),model_response([{'text':'Controls are disabled.'}])])
    response=ask(client,headers,'Start monitoring')
    assert response.status_code==200
    assert all(t['name']!='monitor_control' for t in sent[0][2]['tools'][0]['functionDeclarations'])


def test_detection_changes_validate_preserve_settings_and_require_stopped_monitor(client,headers,monkeypatch):
    configure(client,headers)
    monitor=client.app.state.monitor
    monitor.settings.printer.access_code='KEEPTEST'
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'update_detection_settings','args':{'confidence':.6}}}]),model_response([{'text':'Saved.'}])])
    response=ask(client,headers,'Change confidence to 60 percent')
    assert response.status_code==200 and monitor.settings.detection.confidence==.6
    assert monitor.settings.printer.access_code=='KEEPTEST'
    assert 'KEEPTEST' not in response.text
    monitor.running=True
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'update_detection_settings','args':{'confidence':.65}}}]),model_response([{'text':'Stop monitoring first.'}])])
    response=ask(client,headers,'Change confidence to 65 percent')
    assert response.json()['message']['actions'][0]['status']=='failed'
    assert monitor.settings.detection.confidence==.6 and monitor.running
    monitor.running=False


def test_browser_monitoring_returns_explicit_dashboard_camera_step(client,headers,monkeypatch):
    configure(client,headers)
    monitor=client.app.state.monitor;monitor.settings.camera.kind='browser'
    monkeypatch.setattr(monitor,'start',lambda:None)
    provider(client,monkeypatch,[model_response([{'functionCall':{'name':'monitor_control','args':{'action':'start'}}}]),model_response([{'text':'The browser camera needs permission.'}])])
    response=ask(client,headers,'Start monitoring')
    assert response.status_code==200
    assert response.json()['message']['actions'][0]['result']['dashboard_camera']=='start_browser'


def test_system_knowledge_is_available_without_source_or_credential_access(client,headers,monkeypatch):
    configure(client,headers,allow_controls=False)
    sent=provider(client,monkeypatch,[model_response([{'functionCall':{'name':'get_system_guide','args':{}}}]),model_response([{'text':'The backend uses FastAPI and the browser shares one conversation.'}])])
    response=ask(client,headers,'How does this frontend and backend work?')
    assert response.status_code==200
    guide=sent[1][2]['contents'][-1]['parts'][0]['functionResponse']['response']['result']
    assert 'architecture' in guide and 'pages' in guide and 'controls' in guide
    assert 'FastAPI' in json.dumps(guide)
    assert KEY not in json.dumps(sent)


def test_cloud_secrets_private_paths_addresses_and_raw_unknown_fields_never_reach_provider(client,headers,monkeypatch):
    from app.config import PrinterConfig
    configure(client,headers)
    monitor=client.app.state.monitor
    monitor.cloud.saved.update({'password':'privateCloudPassword123','account':'privateuser@example.com'})
    monitor.settings.printer=PrinterConfig(host='192.168.1.77',serial='PRIVATESERIAL',access_code='LANPASS8')
    monitor.settings.camera.url='rtsp://camerauser:cameraPass123@192.168.1.78/stream'
    monitor.camera.error='privateCloudPassword123 privateuser@example.com cameraPass123 /Users/privateuser/secret/path 192.168.1.78'
    monitor.printer.report={'undocumented_field':'DO_NOT_SEND_UNKNOWN_RAW_DATA','gcode_state':'RUNNING'}
    sent=provider(client,monkeypatch,[model_response([{'functionCall':{'name':'get_printer_report','args':{}}}]),model_response([{'text':'Reports received.'}])])
    response=ask(client,headers,'Show the system status')
    assert response.status_code==200
    outbound=json.dumps(sent)
    for secret in [KEY,'LANPASS8','privateCloudPassword123','privateuser@example.com','cameraPass123','/Users/privateuser','192.168.1.78','DO_NOT_SEND_UNKNOWN_RAW_DATA']:
        assert secret not in outbound


def test_reconnect_uses_saved_credentials_without_returning_settings(client,headers,monkeypatch):
    configure(client,headers)
    monitor=client.app.state.monitor;calls=[]
    def connect():
        calls.append(True)
        return {'printer':{'access_code':'PRIVATELOCALCODE','host':'192.168.1.22'}}
    monkeypatch.setattr(monitor,'connect_printer',connect)
    sent=provider(client,monkeypatch,[model_response([{'functionCall':{'name':'connection_control','args':{'action':'connect'}}}]),model_response([{'text':'Connection requested.'}])])
    response=ask(client,headers,'Reconnect my saved printer')
    assert response.status_code==200 and calls==[True]
    assert 'PRIVATELOCALCODE' not in json.dumps(sent) and 'PRIVATELOCALCODE' not in response.text
