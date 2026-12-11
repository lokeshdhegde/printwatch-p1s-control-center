import json
from types import SimpleNamespace

from app.telemetry import build_telemetry, merge_report, sanitized
from app.printer import BambuPrinter


def sample():
    return {'nozzle_temper':220,'chamber_temper':5,'cooling_fan_speed':'15','big_fan1_speed':'14','big_fan2_speed':'9','heatbreak_fan_speed':'0',
            'spd_lvl':3,'spd_mag':124,'stg_cur':0,'print_type':'cloud','sdcard':True,'wifi_signal':'-62dBm','nozzle_diameter':'0.4','nozzle_type':'hardened_steel','print_error':0,'hms':[],
            'ams_status':768,'ams':{'tray_now':'3','tray_tar':'3','tray_exist_bits':'f','tray_is_bbl_bits':'f','ams':[{'id':'0','humidity':'1','humidity_raw':'52','temp':'40.0','dry_time':0,'tray':[
                {'id':str(i),'tray_type':'PLA','tray_sub_brands':'PLA Basic','tray_color':['000000FF','000000FF','999D9DFF','FFFFFFFF'][i],
                 'remain':[69,66,46,42][i],'tray_diameter':'1.75','tray_weight':'1000','nozzle_temp_min':'190','nozzle_temp_max':'230','tag_uid':'FAKE_TEST_TAG','k':.0199999,'n':1} for i in range(4)]}]}}


def test_real_p1_field_shapes_decode_without_guessing_missing_sensors():
    data=build_telemetry(sample())
    unit=data['ams']['units'][0]
    assert unit['humidity_percent']==52 and unit['humidity_level']==1
    assert unit['temperature_c']==40
    assert [s['remaining_percent'] for s in unit['slots']]==[69,66,46,42]
    assert [s['color'] for s in unit['slots']]==['#000000','#000000','#999D9D','#FFFFFF']
    assert data['ams']['active_filament']['slot']==4
    assert data['ams']['active_filament']['name']=='PLA Basic'
    assert data['hardware']['chamber_temperature_c'] is None
    assert data['hardware']['chamber_sensor_supported'] is False
    assert data['fans']=={'part':100,'auxiliary':93,'chamber':60,'heatbreak':0}
    assert data['speed']=={'profile':'Sport','percent':124}
    assert data['health']['reported'] and data['health']['issue_count']==0
    assert data['stage']['name']=='Printing'


def test_missing_values_are_unknown_and_zero_is_preserved():
    data=build_telemetry({})
    assert data['fans']['part'] is None
    assert not data['health']['reported']
    assert data['hardware']['sd_card_present'] is None
    assert data['ams']['units']==[]
    s=sample();s['ams']['ams'][0]['tray'][0]['remain']=0
    assert build_telemetry(s)['ams']['units'][0]['slots'][0]['remaining_percent']==0
    s['ams']['ams'][0]['tray'][0]['remain']=-1
    assert build_telemetry(s)['ams']['units'][0]['slots'][0]['remaining_percent'] is None


def test_empty_slots_ignore_stale_material_metadata():
    s=sample();s['ams']['tray_exist_bits']='7';s['ams']['tray_now']='255'
    data=build_telemetry(s)
    empty=data['ams']['units'][0]['slots'][3]
    assert not empty['present'] and empty['name']=='Empty slot'
    assert not empty['active'] and empty['remaining_percent'] is None
    assert data['ams']['active_filament'] is None


def test_external_spool_and_second_ams_are_not_confused():
    s=sample();s['ams']['tray_now']='4';s['ams']['tray_exist_bits']='ff';s['ams']['ams'].append({'id':'1','tray':[{'id':'0','tray_type':'PETG','remain':-1}]})
    data=build_telemetry(s)
    assert data['ams']['active_filament']['unit']==1
    assert data['ams']['active_filament']['slot']==1
    s['ams']['tray_now']='254'
    data=build_telemetry(s)
    assert data['ams']['active_filament']['unit_name']=='External spool'
    assert data['ams']['active_filament']['active'] and data['ams']['active_filament']['present']


def test_ams_nested_delta_keeps_unchanged_slot_metadata():
    s=sample()
    merge_report(s,{'ams':{'ams':[{'id':'0','humidity_raw':'48','tray':[{'id':'2','remain':45}]}]}},delta=True)
    unit=build_telemetry(s)['ams']['units'][0]
    assert unit['humidity_percent']==48
    assert unit['temperature_c']==40
    assert unit['slots'][0]['remaining_percent']==69
    assert unit['slots'][2]['remaining_percent']==45
    assert unit['slots'][2]['material']=='PLA'


def test_full_arrays_remove_missing_devices_and_clear_empty_slots():
    s=sample()
    merge_report(s,{'ams':{'ams':[{'id':'0','tray':[{'id':'0'}]}]}},delta=False)
    assert s['ams']['ams'][0]['tray']==[{'id':'0'}]
    merge_report(s,{'ams':{'ams':[]}},delta=False)
    assert build_telemetry(s)['ams']['units']==[]


def test_public_raw_telemetry_removes_secrets_and_url_credentials():
    raw={'access_code':'private-code','nested':{'password':'private-password','token':'private-token','aes_key':'private-aes','key':'private-key','auth':'private-auth'},
         'camera_url':'rtsp://bblp:private-camera@192.168.1.2/live?access_token=private-query','print_error':1234,'k':.02}
    data=build_telemetry(raw)
    serialized=json.dumps(data)
    assert 'private-' not in serialized
    assert data['reported']['print_error']==1234
    assert data['reported']['k']==.02
    assert data['reported']['camera_url'].startswith('rtsp://192.168.1.2/live')


def test_malformed_sensor_values_are_not_rendered_as_measurements():
    s=sample();s['ams']['ams'][0].update(humidity_raw='500',humidity='9',temp='nan')
    s['big_fan1_speed']='100';s['hms']=[None,'bad',{'code':123}]
    s['ams']['ams'][0]['tray'][0]['tray_color']='red; background:url(secret)'
    data=build_telemetry(s)
    assert data['ams']['units'][0]['humidity_percent'] is None
    assert data['ams']['units'][0]['humidity_level'] is None
    assert data['ams']['units'][0]['temperature_c'] is None
    assert data['ams']['units'][0]['slots'][0]['color'] is None
    assert data['fans']['auxiliary'] is None
    assert data['health']['issue_count']==1


def test_hardware_modules_and_humidity_survive_mqtt_delta_sequence():
    printer=BambuPrinter();client=object();printer.client=client
    for payload in ({'info':{'module':[{'name':'ota','sw_ver':'01.10.00.00','hw_ver':'AP04'}]}},{'print':{'msg':0,**sample()}},{'print':{'msg':1,'ams':{'ams':[{'id':'0','temp':'41.2'}]}}}):
        printer._on_message(client,None,SimpleNamespace(payload=json.dumps(payload)))
    state=printer.snapshot()
    assert state['telemetry']['hardware']['modules'][0]['firmware']=='01.10.00.00'
    assert state['telemetry']['ams']['units'][0]['temperature_c']==41.2
    assert state['telemetry']['ams']['units'][0]['slots'][3]['remaining_percent']==42
    assert printer.snapshot()['telemetry'] is state['telemetry'], 'Unchanged report is cached'


def test_api_exposes_telemetry_without_access_codes(client):
    monitor=client.app.state.monitor
    monitor.printer._on_message(None,None,SimpleNamespace(payload=json.dumps({'print':{**sample(),'access_code':'NEVEREXPOSE'}})))
    response=client.get('/api/state')
    assert response.status_code==200
    assert 'NEVEREXPOSE' not in response.text
    assert response.json()['printer']['telemetry']['ams']['units'][0]['humidity_percent']==52
