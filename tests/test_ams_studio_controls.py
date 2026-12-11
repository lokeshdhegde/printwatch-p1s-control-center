"""Protocol tests only: no connection to a real printer or spool motors."""
import time

import pytest

from app.config import PrinterConfig
from app.lan_controls import DeviceControl, control_payload
from app.printer import BambuPrinter
from app.telemetry import build_telemetry


def printer(**extra):
    p=BambuPrinter()
    p.config=PrinterConfig(host='192.0.2.1',serial='TESTP1S',access_code='TESTONLY',connection_mode='lan')
    p.connected=True;p.state_at=time.monotonic()
    p.report={'gcode_state':'IDLE','flag3':0,'hw_switch_state':0,
              'ams':{'tray_now':'255','tray_exist_bits':'10','ams':[{'id':'1','tray':[{'id':'0','tray_type':'PLA'}]}]},**extra}
    p.report_revision+=1
    return p


def test_reported_preferences_keep_unknown_distinct_from_false():
    assert build_telemetry({})['ams']['preferences']==dict.fromkeys(['startup_read','insert_read','remaining','auto_refill'])
    report={'home_flag':(1<<7)|(1<<10),'ams':{'power_on_flag':False,'insert_flag':True,'calibrate_remain_flag':False}}
    assert build_telemetry(report)['ams']['preferences']=={'startup_read':False,'insert_read':True,'remaining':False,'auto_refill':True}
    report['home_flag']=0
    assert build_telemetry(report)['ams']['preferences']['auto_refill'] is False


def test_new_protocol_flags_override_legacy_only_with_full_signature():
    report={'cfg':format((1<<1)|(1<<17),'x'),'home_flag':1<<10}
    assert build_telemetry(report)['ams']['preferences']['startup_read'] is None
    report.update(fun='0',aux='0',stat='0')
    assert build_telemetry(report)['ams']['preferences']=={'startup_read':True,'insert_read':False,'remaining':True,'auto_refill':False}


def test_reading_flags_and_extruder_sensor_are_reported_without_invention():
    p=printer()
    p.report['ams'].update(tray_reading_bits='10',tray_read_done_bits='20')
    ams=build_telemetry(p.report)['ams']
    assert ams['extruder_has_filament'] is False
    assert ams['units'][0]['slots'][0]['rfid_reading'] is True
    assert ams['units'][0]['slots'][1]['rfid_read_complete'] is True
    assert build_telemetry({'hw_switch_state':2})['ams']['extruder_has_filament'] is None


def test_ams_preferences_use_studio_names_all_units_and_preserve_other_values():
    p=printer(home_flag=1<<7)
    p.report['ams'].update(power_on_flag=True,insert_flag=False)
    section,body,expected=control_payload(p,DeviceControl(action='ams_options',insert_read=True))
    assert section=='print'
    assert body=={'command':'ams_user_setting','ams_id':-1,'startup_read_option':True,'tray_read_option':True,'calibrate_remain_flag':True}
    assert expected(p.snapshot()) is False
    p.report['ams']['insert_flag']=True;p.report_revision+=1
    assert expected(p.snapshot()) is True


def test_unreported_preferences_require_explicit_choices_instead_of_defaults():
    p=printer()
    with pytest.raises(ValueError,match='Choose an AMS preference'):control_payload(p,DeviceControl(action='ams_options'))
    with pytest.raises(ValueError,match='not been reported'):control_payload(p,DeviceControl(action='ams_options',remaining=True))
    _,body,_=control_payload(p,DeviceControl(action='ams_options',startup_read=False,insert_read=False,remaining=False))
    assert body['startup_read_option'] is False and body['tray_read_option'] is False and body['calibrate_remain_flag'] is False


def test_auto_refill_is_an_explicit_standalone_firmware_option():
    p=printer(home_flag=0)
    with pytest.raises(ValueError,match='Choose whether'):control_payload(p,DeviceControl(action='ams_auto_refill'))
    section,body,expected=control_payload(p,DeviceControl(action='ams_auto_refill',enabled=True))
    assert section=='print' and body=={'command':'print_option','auto_switch_filament':True}
    assert expected(p.snapshot()) is False
    p.report['gcode_state']='RUNNING';p.report_revision+=1
    with pytest.raises(ValueError,match='idle'):control_payload(p,DeviceControl(action='ams_auto_refill',enabled=False))


def test_reread_matches_studio_legacy_or_modern_command_and_toolhead_guard():
    p=printer()
    _,body,_=control_payload(p,DeviceControl(action='rfid',unit=1,slot=1))
    assert body=={'command':'gcode_line','param':'M620 R4 \n'}
    p.report['flag3']=1<<9;p.report_revision+=1
    _,body,_=control_payload(p,DeviceControl(action='rfid',unit=1,slot=1))
    assert body=={'command':'ams_get_rfid','ams_id':1,'slot_id':0}
    for state in (1,None,2):
        p.report['hw_switch_state']=state;p.report_revision+=1
        with pytest.raises(ValueError,match='Unload filament'):control_payload(p,DeviceControl(action='rfid',unit=1,slot=1))


def test_reread_does_not_overlap_another_ams_operation():
    p=printer(ams_status=256,stg_cur=24)
    with pytest.raises(ValueError,match='current AMS operation'):control_payload(p,DeviceControl(action='rfid',unit=1,slot=1))
    p.report.update(ams_status=0,stg_cur=255);p.report['ams']['tray_reading_bits']='10';p.report_revision+=1
    with pytest.raises(ValueError,match='RFID read'):control_payload(p,DeviceControl(action='rfid',unit=1,slot=1))


def test_auto_refill_api_is_idle_guarded_and_logs_explicit_disable(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    configured=printer(home_flag=1<<10)
    monitor.printer.config=configured.config
    monitor.printer.connected=True;monitor.printer.state_at=time.monotonic()
    monitor.printer.report=configured.report;monitor.printer.report_revision+=1
    calls=[]
    def deliver(p,section,body,expected,*,idle):
        calls.append((section,body,idle))
        return {'delivered':True,'confirmed':False,'message':'Request delivered.'}
    monkeypatch.setattr('app.printer_api.send_control',deliver)
    response=client.post('/api/printer/control',headers=headers,json={'action':'ams_auto_refill','enabled':False})
    assert response.status_code==200,response.text
    assert calls==[('print',{'command':'print_option','auto_switch_filament':False},True)]
    events=client.get('/api/events/history?category=action').json()['items']
    controls=[e.get('payload',{}).get('history',{}).get('evidence',{}).get('control',{}) for e in events]
    assert {'action':'ams_auto_refill','enabled':False} in controls
