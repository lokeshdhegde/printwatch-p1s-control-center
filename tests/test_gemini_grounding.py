"""Assistant orchestration tests use synthetic provider output and app controls."""
import json

import pytest

from test_gemini import ask,configure,model_response,provider


def call(name,args):return model_response([{'functionCall':{'name':name,'args':args}}])


def test_current_knowledge_capabilities_and_mode_are_present_without_a_guide_call(client,headers,monkeypatch):
    configure(client,headers)
    sent=provider(client,monkeypatch,[call('respond',{'text':'I can use the supported dashboard controls.'})])
    result=ask(client,headers,'What controls do you have?').json()['message']
    instruction=sent[0][2]['systemInstruction']['parts'][0]['text']
    assert 'FastAPI' in instruction and 'configure_lighting' in instruction and 'controls_enabled' in instruction
    assert 'resume' in instruction and 'firmware' in instruction
    assert sent[0][2]['toolConfig']['functionCallingConfig']['mode']=='ANY'
    assert len(sent)==1 and result['execution']=='answer_only' and not result['actions']
    assert result['context']['app_guide'] and result['context']['controls_enabled']


def test_action_uses_authoritative_receipt_in_one_provider_call(client,headers,monkeypatch):
    configure(client,headers);calls=[]
    def command(action):
        calls.append(action)
        return {'delivered':True,'confirmed':True,'message':'Printer confirmed PAUSE.'}
    monkeypatch.setattr(client.app.state.monitor.printer,'command',command)
    sent=provider(client,monkeypatch,[call('printer_command',{'action':'pause'})])
    result=ask(client,headers,'Pause my print').json()['message']
    assert calls==['pause'] and len(sent)==1
    assert result['text']=='Printer confirmed PAUSE.'
    assert result['execution']=='action_results' and result['actions'][0]['status']=='confirmed'


@pytest.mark.parametrize('outcome,status',[
    ({'confirmed':False,'delivered':False},'unconfirmed'),
    ({'message':'No confirmation returned.'},'unconfirmed'),
    ({'error':'Control rejected.'},'failed'),
])
def test_unconfirmed_or_error_results_never_become_completed(client,headers,monkeypatch,outcome,status):
    configure(client,headers)
    async def invoke(*args,**kwargs):return outcome
    monkeypatch.setattr('app.gemini_api.invoke',invoke)
    provider(client,monkeypatch,[call('printer_command',{'action':'pause'})])
    message=ask(client,headers,'Pause the print').json()['message']
    assert message['actions'][0]['status']==status
    assert 'app action completed' not in message['text'].lower()


def test_blocked_second_action_does_not_overwrite_first_confirmed_result(client,headers,monkeypatch):
    configure(client,headers);calls=[]
    monkeypatch.setattr(client.app.state.monitor.printer,'command',lambda action:(calls.append(action) or {'confirmed':True,'message':'Printer confirmed PAUSE.'}))
    sent=provider(client,monkeypatch,[model_response([
        {'functionCall':{'name':'printer_command','args':{'action':'pause'}}},
        {'functionCall':{'name':'printer_command','args':{'action':'light_on'}}},
    ])])
    message=ask(client,headers,'Pause and switch on the light').json()['message']
    first,second=message['actions']
    assert calls==['pause'] and len(sent)==1
    assert first['status']=='confirmed' and first['result']['message']=='Printer confirmed PAUSE.'
    assert not first.get('message')
    assert second['status']=='blocked' and 'Not performed' in message['text']


@pytest.mark.parametrize('structured',[True,False])
def test_answer_without_tool_execution_cannot_be_a_confirmation(client,headers,monkeypatch,structured):
    configure(client,headers)
    monkeypatch.setattr(client.app.state.monitor.printer,'command',lambda *a,**k:pytest.fail('Prose must not control a printer'))
    response=call('respond',{'text':"I've turned the chamber light on."}) if structured else model_response([{'text':'Done, I paused the print.'}])
    provider(client,monkeypatch,[response])
    message=ask(client,headers,'Turn the light on').json()['message']
    assert message['execution']=='answer_only' and not message['actions']
    assert message['text'].startswith('No control was performed.')


def test_future_turns_receive_action_evidence_not_only_model_prose(client,headers,monkeypatch):
    configure(client,headers);assistant=client.app.state.monitor.gemini
    assistant.messages=[{'role':'assistant','text':'I paused it.','actions':[
        {'tool':'printer_command','arguments':{'action':'pause'},'status':'failed','message':'Printer disconnected.'}]}]
    sent=provider(client,monkeypatch,[call('respond',{'text':'The pause was not confirmed; the recorded action failed.'})])
    ask(client,headers,'Did you pause it?')
    history=json.loads(sent[0][2]['contents'][0]['parts'][0]['text'])
    assert history['action_outcomes'][0]['status']=='failed'
    assert history['action_outcomes'][0]['message']=='Printer disconnected.'


def test_report_is_refreshed_between_read_tool_rounds(client,headers,monkeypatch):
    configure(client,headers);monitor=client.app.state.monitor
    monitor.printer.report={'nozzle_temper':75}
    def events(limit):
        monitor.printer.report['nozzle_temper']=220
        return []
    monkeypatch.setattr(monitor.store,'list',events)
    sent=provider(client,monkeypatch,[call('get_recent_events',{}),call('respond',{'text':'The latest reported nozzle temperature is 220 C.'})])
    message=ask(client,headers,'Read recent events and the nozzle report').json()['message']
    assert '"nozzle_temp": 75' in sent[0][2]['systemInstruction']['parts'][0]['text']
    assert '"nozzle_temp": 220' in sent[1][2]['systemInstruction']['parts'][0]['text']
    assert message['sources']==['get_recent_events']


def test_missing_device_value_cannot_become_a_zero_temperature_command(client,headers,monkeypatch):
    configure(client,headers)
    async def no_control(*a,**k):pytest.fail('Missing value cannot reach the real device handler')
    monkeypatch.setattr('app.gemini_api.device_control',no_control)
    sent=provider(client,monkeypatch,[call('device_control',{'action':'nozzle','temperature':220})])
    message=ask(client,headers,'Set nozzle to 220 C').json()['message']
    assert len(sent)==1 and message['actions'][0]['status']=='failed'
    assert 'use value' in message['text']


@pytest.mark.parametrize('name',['configure_lighting','configure_power_recovery'])
def test_new_preference_tools_are_exposed_and_use_existing_saved_handlers(client,headers,monkeypatch,name):
    configure(client,headers);monitor=client.app.state.monitor
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Preference does not send immediate printer commands'))
    sent=provider(client,monkeypatch,[call(name,{'enabled':True})])
    message=ask(client,headers,'Enable the saved '+name+' setting').json()['message']
    assert name in [tool['name'] for tool in sent[0][2]['tools'][0]['functionDeclarations']]
    assert message['actions'][0]['status']=='completed' and len(sent)==1


def test_read_only_mode_has_a_conversation_tool_without_any_mutation_tool(client,headers,monkeypatch):
    configure(client,headers,allow_controls=False)
    sent=provider(client,monkeypatch,[call('respond',{'text':'Reporting mode is enabled; controls are disabled in Chat settings.'})])
    message=ask(client,headers,'Can you control the printer?').json()['message']
    names={tool['name'] for tool in sent[0][2]['tools'][0]['functionDeclarations']}
    assert 'respond' in names and 'printer_command' not in names and 'configure_lighting' not in names
    assert message['context']['controls_enabled'] is False


def test_auto_refill_requires_an_explicit_choice_before_reaching_device_handler(client,headers,monkeypatch):
    configure(client,headers)
    async def no_control(*a,**k):pytest.fail('An omitted Auto-refill choice cannot reach the device handler')
    monkeypatch.setattr('app.gemini_api.device_control',no_control)
    provider(client,monkeypatch,[call('device_control',{'action':'ams_auto_refill'})])
    message=ask(client,headers,'Change Auto-refill').json()['message']
    assert message['actions'][0]['status']=='failed' and 'enabled' in message['text']


def test_auto_refill_explicit_false_is_preserved():
    from app.gemini_api import explicit_device_control
    values=explicit_device_control({'action':'ams_auto_refill','enabled':False})
    assert values.action=='ams_auto_refill' and values.enabled is False
