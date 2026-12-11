"""Gemini bridges use saved app handlers; tests never contact Gemini/printers."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from app.config import load_settings
from app.gemini_api import confirmation,invoke
from test_gemini import configure


def bridge(client,name,args):
    return asyncio.run(invoke(SimpleNamespace(app=client.app),name,args))


def test_chat_preferences_use_saved_handlers_and_preserve_unmentioned_values(client,headers,monkeypatch):
    configure(client,headers)
    monitor=client.app.state.monitor;monitor.settings.printer.access_code='KEEPTEST'
    monitor.settings.power_recovery.stable_seconds=35;monitor.settings.power_recovery.stable_reports=5
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Saving a preference must not send printer commands'))
    light=bridge(client,'configure_lighting',{'enabled':True})
    assert light['settings']=={'enabled':True} and load_settings().lighting.enabled
    assert monitor.settings.printer.access_code=='KEEPTEST'
    recovery=bridge(client,'configure_power_recovery',{'enabled':True})
    assert recovery['settings']=={'enabled':True,'stable_seconds':35,'stable_reports':5,'retry_seconds':180,'max_attempts':3}
    recovery=bridge(client,'configure_power_recovery',{'enabled':False,'stable_reports':7})
    assert recovery['settings']=={'enabled':False,'stable_seconds':35,'stable_reports':7,'retry_seconds':180,'max_attempts':3}
    saved=load_settings()
    assert saved.printer.access_code=='KEEPTEST' and saved.lighting.enabled
    assert not saved.power_recovery.enabled and saved.power_recovery.stable_reports==7
    assert 'KEEPTEST' not in json.dumps([light,recovery])


@pytest.mark.parametrize('name,args',[
    ('configure_lighting',{}),('configure_lighting',{'enabled':'yes'}),
    ('configure_lighting',{'enabled':True,'access_code':'OTHER'}),
    ('configure_power_recovery',{}),('configure_power_recovery',{'enabled':None}),
    ('configure_power_recovery',{'enabled':True,'stable_seconds':0}),
    ('configure_power_recovery',{'enabled':True,'stable_reports':2}),
    ('configure_power_recovery',{'enabled':True,'host':'OTHER'}),
])
def test_chat_preferences_require_explicit_valid_fields_without_mutating_settings(client,headers,monkeypatch,name,args):
    configure(client,headers);monitor=client.app.state.monitor
    before=monitor.settings.model_dump()
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Invalid preference must not control printer'))
    with pytest.raises(ValueError):bridge(client,name,args)
    assert monitor.settings.model_dump()==before


def test_read_only_chat_cannot_change_new_preferences(client,headers):
    configure(client,headers,allow_controls=False)
    for name in ['configure_lighting','configure_power_recovery']:
        with pytest.raises(ValueError,match='disabled'):bridge(client,name,{'enabled':True})
    assert not client.app.state.monitor.settings.lighting.enabled
    assert not client.app.state.monitor.settings.power_recovery.enabled


@pytest.mark.parametrize('args',[
    {'action':'nozzle','temperature':220},{'action':'nozzle'},{'action':'bed','temperature':60},{'action':'bed'},
    {'action':'fan','fan':'part'},{'action':'fan','value':50},{'action':'speed'},
    {'action':'jog','axis':'X'},{'action':'jog','value':10},{'action':'extrude'},
    {'action':'load','unit':0,'slot':1},{'action':'load','temperature':220},
    {'action':'unload'},{'action':'rfid'},{'action':'filament','unit':0,'slot':1,'color':'FFFFFFFF'},
    {'action':'nozzle_hardware','value':.4},{'action':'recording'},{'action':'timelapse'},
    {'action':'ams_options','unit':0,'remaining':True},{'action':'nozzle','value':False},
])
def test_incomplete_device_calls_never_apply_dangerous_defaults(client,headers,monkeypatch,args):
    configure(client,headers)
    async def no_control(*a,**k):pytest.fail('Incomplete tool call must not reach dashboard control handler')
    monkeypatch.setattr('app.gemini_api.device_control',no_control)
    with pytest.raises(ValueError):bridge(client,'device_control',args)


def test_misplaced_nozzle_temperature_explains_correct_field(client,headers,monkeypatch):
    configure(client,headers)
    async def no_control(*a,**k):pytest.fail('Must not send M104 S0 from a missing value')
    monkeypatch.setattr('app.gemini_api.device_control',no_control)
    with pytest.raises(ValueError,match='use value'):
        bridge(client,'device_control',{'action':'nozzle','temperature':220})


@pytest.mark.parametrize('args',[
    {'action':'nozzle','value':220},{'action':'nozzle','value':0},{'action':'bed','value':55},
    {'action':'fan','value':50,'fan':'part'},{'action':'speed','value':2},
    {'action':'jog','value':10,'axis':'X'},{'action':'extrude','value':5},{'action':'home'},
    {'action':'load','unit':0,'slot':1,'temperature':220},{'action':'unload','temperature':220},
    {'action':'rfid','unit':0,'slot':1},{'action':'recording','enabled':True},
])
def test_explicit_device_calls_keep_existing_handler_and_guards(client,headers,monkeypatch,args):
    configure(client,headers);calls=[]
    async def control(request,values):
        calls.append(values)
        return {'delivered':True,'confirmed':False,'message':'Synthetic delivery'}
    monkeypatch.setattr('app.gemini_api.device_control',control)
    assert bridge(client,'device_control',args)['delivered']
    assert len(calls)==1 and calls[0].action==args['action']
    for key,value in args.items():assert getattr(calls[0],key)==value


@pytest.mark.parametrize('result,status',[
    ({'confirmed':True,'delivered':True,'message':'Printer confirmed RUNNING.'},'confirmed'),
    ({'confirmed':False,'delivered':True,'message':'Delivery acknowledged only.'},'delivered'),
    ({'confirmed':False,'delivered':False,'message':'No confirmation.'},'unconfirmed'),
    ({'error':'Synthetic failure','message':'Synthetic failure'},'failed'),
    ({'error':'Synthetic failure without message'},'failed'),
])
def test_confirmation_history_saves_actual_sanitized_outcome(client,headers,monkeypatch,result,status):
    configure(client,headers);monitor=client.app.state.monitor
    monitor.settings.printer.access_code='PRIVATE8'
    card=confirmation(monitor,'printer_command',{'action':'resume'},'Resume','Inspect before resuming.')
    monitor.gemini.messages=[{'role':'assistant','text':'Prepared resume.','actions':[
        {'tool':'printer_command','arguments':{'action':'resume'},'status':'confirmation_required','result':card}]}]
    async def fake_invoke(*a,**k):return {**result,'access_code':'PRIVATE8','debug':'PRIVATE8'}
    monkeypatch.setattr('app.gemini_api.invoke',fake_invoke)
    response=client.post('/api/gemini/confirm',headers=headers,json={'confirmation_id':card['confirmation_id']})
    assert response.status_code==200 and 'PRIVATE8' not in response.text
    row=client.get('/api/gemini/chat').json()['messages'][0]['actions'][0]
    assert row['status']==status and not row['result']['confirmation_required']
    for field in ['confirmed','delivered']:
        if field in result:assert row['result'][field]==result[field]
    assert 'PRIVATE8' not in monitor.gemini.root.joinpath('chat.json').read_text()
    receipt=client.get('/api/gemini/chat').json()['messages'][-1]
    assert receipt['action_receipt']['status']==status
    from app.gemini import history_parts
    evidence=json.loads(history_parts(receipt,monitor,monitor.gemini.saved['api_key']))
    assert evidence['action_outcomes'][0]['status']==status
