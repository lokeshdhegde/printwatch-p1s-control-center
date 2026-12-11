import io
import json
import time
import zipfile
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import PrinterConfig
from app.lan_controls import DeviceControl, control_payload
from app.print_files import PrintFiles, metadata, remote_name
from app.printer import BambuPrinter
from app.telemetry import build_telemetry


def sliced_archive():
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('Metadata/plate_1.gcode','; BambuStudio\nG28\nM104 S200\n')
        archive.writestr('Metadata/plate_2.gcode','; BambuStudio\nG28\n')
        archive.writestr('Metadata/project_settings.config',json.dumps({'printer_model':'Bambu Lab P1S','nozzle_diameter':['0.4']}))
        archive.writestr('Metadata/slice_info.config','<config><plate><metadata key="index" value="1"/><metadata key="prediction" value="1200"/><metadata key="weight" value="15.2"/><filament id="1" type="PLA" color="#FFFFFF" used_g="15.2"/></plate></config>')
    return output.getvalue()


def ready(printer,state='IDLE'):
    printer.config=PrinterConfig(host='192.168.1.50',serial='TESTP1S',access_code='PRIVATECODE',connection_mode='lan')
    printer.connected=True;printer.state_at=time.monotonic()
    printer.report={'gcode_state':state,'flag3':0,'nozzle_temper':25,'nozzle_diameter':'0.4','ams':{'tray_exist_bits':'1','tray_now':'255','ams':[{'id':'0','tray':[{'id':'0','tray_type':'PLA','tray_color':'FFFFFFFF'}]}]}}
    printer.report_revision+=1
    return printer


def test_device_controls_are_typed_and_temperature_bounds_match_p1s():
    p=ready(BambuPrinter())
    _,body,_=control_payload(p,DeviceControl(action='nozzle',value=220))
    assert body['param']=='M104 S220\n'
    for action,value in [('nozzle',301),('bed',101),('nozzle',-1),('bed',55.5),('fan',101),('speed',5),('jog',1000)]:
        with pytest.raises(ValueError):control_payload(p,DeviceControl(action=action,value=value))
    with pytest.raises(ValidationError):DeviceControl(action='gcode',value=0)
    with pytest.raises(ValidationError):DeviceControl(action='nozzle',value=float('nan'))


def test_protected_and_cloud_modes_cannot_use_lan_controls():
    p=ready(BambuPrinter());p.report['fun']='3EC1AFFF9CFF'
    with pytest.raises(ValueError,match='Bambu-signed'):control_payload(p,DeviceControl(action='home'))
    p.config.connection_mode='cloud'
    with pytest.raises(ValueError,match='Local LAN'):control_payload(p,DeviceControl(action='home'))


def test_lan_control_confirms_changed_target_without_broker_ack(client, headers):
    monitor = client.app.state.monitor
    printer = ready(monitor.printer, 'FINISH')
    printer.report['bed_target_temper'] = 0
    sent = []

    def publish(topic, payload, qos):
        sent.append(json.loads(payload))
        report = {'print': {'command': 'push_status', 'gcode_state': 'FINISH', 'bed_target_temper': 40}}
        printer._on_message(printer.client, None, SimpleNamespace(payload=json.dumps(report)))
        return SimpleNamespace(rc=0, is_published=lambda: False)

    printer.client = SimpleNamespace(publish=publish, disconnect=lambda: None, loop_stop=lambda: None)
    response = client.post('/api/printer/control', headers=headers, json={'action': 'bed', 'value': 40})
    assert response.status_code == 200 and response.json()['confirmed']
    assert len(sent) == 1 and sent[0]['print']['param'] == 'M140 S40\n'


def test_lan_control_unknown_delivery_preserves_one_error_and_one_send(client, headers, monkeypatch):
    monitor = client.app.state.monitor
    printer = ready(monitor.printer)
    monkeypatch.setattr('app.lan_controls.CONTROL_REPLY_TIMEOUT', .01)
    sent = []

    def publish(topic, payload, qos):
        sent.append(json.loads(payload))
        return SimpleNamespace(rc=0, is_published=lambda: False)

    printer.client = SimpleNamespace(publish=publish, disconnect=lambda: None, loop_stop=lambda: None)
    response = client.post('/api/printer/control', headers=headers, json={'action': 'jog', 'value': 10})
    assert response.status_code == 409 and 'may have received' in response.json()['detail']
    assert len(sent) == 1 and printer.pending_command is None
    errors = [event['title'] for event in monitor.store.list() if event['kind'] == 'error']
    assert errors == ['Printer control failed: jog']


def test_motion_material_and_cold_extrusion_interlocks():
    p=ready(BambuPrinter(),'RUNNING')
    for action in ('home','jog','load','unload','filament','nozzle_hardware'):
        with pytest.raises(ValueError,match='idle'):control_payload(p,DeviceControl(action=action))
    p.report['gcode_state']='IDLE'
    with pytest.raises(ValueError,match='170'):control_payload(p,DeviceControl(action='extrude',value=5))
    p.report['nozzle_temper']=220
    _,body,_=control_payload(p,DeviceControl(action='jog',axis='Z',value=.1))
    assert 'G1 Z0.1 F600' in body['param']
    assert 'M211 X1 Y1 Z1' in body['param'] and 'M1002 pop_ref_mode' in body['param']


def test_ams_slot_payloads_and_camera_controls():
    p=ready(BambuPrinter())
    _,load,_=control_payload(p,DeviceControl(action='load',unit=0,slot=1,temperature=220))
    assert load['target']==0 and load['tar_temp']==220
    _,unload,_=control_payload(p,DeviceControl(action='unload'))
    assert unload['target']==255
    with pytest.raises(ValueError,match='populated'):control_payload(p,DeviceControl(action='load',slot=2))
    section,record,_=control_payload(p,DeviceControl(action='recording',enabled=True))
    assert section=='camera' and record=={'command':'ipcam_record_set','control':'enable'}


def test_gram_estimates_use_explicit_firmware_weight_first_and_keep_unknown_unknown():
    base={'ams':{'tray_now':'0','calibrate_remain_flag':True,'ams':[{'id':'0','tray':[{'id':'0','tray_type':'PLA','tag_uid':'TESTTAG','remain':69,'tray_weight':'1000'}]}]}}
    slot=lambda:build_telemetry(base)['ams']['units'][0]['slots'][0]
    assert slot()['remaining_g']==690 and slot()['remaining_g_source']=='estimated'
    base['ams']['ams'][0]['tray'][0]['remain_g']=612
    assert slot()['remaining_g']==612 and slot()['remaining_g_source']=='reported'
    base['ams']['ams'][0]['tray'][0]['remain_g']=0
    assert slot()['remaining_g'] is None and slot()['remaining_status']=='reported_zero'
    base['ams']['ams'][0]['tray'][0]={'id':'0','tray_type':'PLA'}
    assert slot()['remaining_g'] is None


def test_spool_animation_state_follows_ams_activity_and_stops_when_idle():
    s={'gcode_state':'IDLE','ams_status':256,'stg_cur':24,'ams':{'tray_now':'255','tray_tar':'1','tray_exist_bits':'3','ams':[{'id':'0','tray':[{'id':'0','tray_type':'PLA'},{'id':'1','tray_type':'PLA'}]}]}}
    data=build_telemetry(s)
    assert data['ams']['motion']=='loading'
    assert data['ams']['units'][0]['slots'][1]['motion']=='loading'
    assert data['ams']['units'][0]['slots'][0]['motion']=='idle'
    s.update(stg_cur=22);s['ams'].update(tray_now='1',tray_tar='255')
    assert build_telemetry(s)['ams']['units'][0]['slots'][1]['motion']=='unloading'
    s.update(stg_cur=255,ams_status=0)
    assert all(slot['motion']=='idle' for slot in build_telemetry(s)['ams']['units'][0]['slots'])


def test_sliced_plate_metadata_and_unsliced_rejection(tmp_path):
    path=tmp_path/'part.3mf';path.write_bytes(sliced_archive())
    info=metadata(path,'part.gcode.3mf')
    assert [p['number'] for p in info['plates']]==[1,2]
    assert info['plates'][0]['materials'][0]['used_g']==15.2
    assert info['printer_model']=='Bambu Lab P1S'
    with zipfile.ZipFile(path,'w') as archive:archive.writestr('3D/3dmodel.model','mesh only')
    with pytest.raises(ValueError,match='not sliced'):metadata(path,'model.3mf')


def test_archive_paths_and_xml_entities_are_rejected(tmp_path):
    path=tmp_path/'bad.3mf'
    with zipfile.ZipFile(path,'w') as archive:
        archive.writestr('Metadata/plate_1.gcode','G28');archive.writestr('../bad','anything')
    with pytest.raises(ValueError,match='unsafe path'):metadata(path,'bad.3mf')
    with zipfile.ZipFile(path,'w') as archive:
        archive.writestr('Metadata/plate_1.gcode','G28');archive.writestr('Metadata/slice_info.config','<!DOCTYPE config><config/>')
    with pytest.raises(ValueError,match='XML'):metadata(path,'bad.3mf')
    with pytest.raises(ValueError):remote_name('bad\r\nDELE important.gcode')


def test_import_is_local_only_and_send_is_a_separate_step(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    monkeypatch.setattr('app.print_files.ftps_upload',lambda *args:pytest.fail('Import must not contact printer'))
    response=client.post('/api/print-files/import',headers=headers,files={'file':('part.gcode.3mf',sliced_archive(),'application/octet-stream')})
    assert response.status_code==201
    record=response.json()
    assert record['staged'] is None
    assert client.get('/api/print-files').json()['files'][0]['id']==record['id']
    assert monitor.print_files.path(record).stat().st_mode & 0o777==0o600
    assert not monitor.armed


def test_file_transfer_and_reviewed_start_build_correct_payload(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    p=ready(monitor.printer)
    sent=[]
    def publish(topic,payload,qos):
        sent.append(json.loads(payload))
        p.report['gcode_state']='PREPARE';p.state_revision+=1
        return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:True)
    p.client=SimpleNamespace(publish=publish,disconnect=lambda:None,loop_stop=lambda:None)
    record=client.post('/api/print-files/import',headers=headers,files={'file':('part.gcode.3mf',sliced_archive())}).json()
    monitor.settings.printer=p.config.model_copy(deep=True)
    def upload(config,path,remote,progress,stop):progress(path.stat().st_size)
    monkeypatch.setattr('app.print_files.ftps_upload',upload)
    assert client.post(f'/api/print-files/{record["id"]}/send',headers=headers).status_code==202
    monitor.print_files.worker.join(2)
    assert monitor.print_files.get(record['id'])['staged']
    response=client.post(f'/api/print-files/{record["id"]}/start',headers=headers,json={'confirm':'START PRINT','plate':1,'use_ams':True,'ams_mapping':[0]})
    assert response.status_code==200,response.text
    body=sent[0]['print']
    assert body['command']=='project_file' and body['param']=='Metadata/plate_1.gcode'
    assert body['url'].startswith('ftp:///cache/printwatch_')
    assert body['bed_leveling'] and body['ams_mapping']==[0]
    assert 'PRIVATECODE' not in json.dumps(sent)
    assert not monitor.armed


def test_start_requires_explicit_action_and_completed_transfer(client,headers):
    monitor=client.app.state.monitor;ready(monitor.printer)
    record=client.post('/api/print-files/import',headers=headers,files={'file':('part.gcode.3mf',sliced_archive())}).json()
    path=f'/api/print-files/{record["id"]}/start'
    assert client.post(path,headers=headers,json={'plate':1}).status_code==422
    response=client.post(path,headers=headers,json={'confirm':'START PRINT','plate':1})
    assert response.status_code==400 and 'Send this file' in response.json()['detail']


def test_defaults_are_saved_without_clearing_credentials(client,headers):
    monitor=client.app.state.monitor;monitor.settings.printer.access_code='KEEPME'
    response=client.put('/api/settings',headers=headers,json={'print_defaults':{'timelapse':True,'bed_type':'textured_plate'}})
    assert response.status_code==200
    assert monitor.settings.print_defaults.timelapse and monitor.settings.printer.access_code=='KEEPME'


def test_skip_objects_uses_active_plate_ids_and_leaves_one_object(client, headers):
    from PIL import Image

    monitor = client.app.state.monitor
    printer = ready(monitor.printer)
    monitor.settings.printer = printer.config.model_copy(deep=True)
    archive = io.BytesIO()
    pick = io.BytesIO()
    image = Image.new('RGB', (4, 2))
    image.paste((7, 1, 0), (0, 0, 2, 2))
    image.paste((8, 1, 0), (2, 0, 4, 2))
    image.save(pick, 'PNG')
    with zipfile.ZipFile(archive, 'w') as zipped:
        zipped.writestr('Metadata/plate_2.gcode', 'G28\n')
        zipped.writestr('Metadata/pick_2.png', pick.getvalue())
        zipped.writestr('Metadata/slice_info.config', '''
          <config><plate><metadata key="index" value="2"/>
          <metadata key="label_object_enabled" value="true"/>
          <object identify_id="263" name="Clip"/><object identify_id="264" name="Clip"/>
          </plate></config>''')
    response = client.post('/api/print-files/import', headers=headers,
                           files={'file': ('clips.gcode.3mf', archive.getvalue(), 'application/octet-stream')})
    assert response.status_code == 201
    record = response.json()
    monitor.print_history.remember_start(printer.config.serial, record, record['plates'][0],
                                         '/cache/printwatch_clips.gcode.3mf', time.time())
    sent = []

    def receive(report):
        printer._on_message(printer.client, None, SimpleNamespace(payload=json.dumps({'print': report})))

    def publish(topic, payload, qos):
        sent.append(json.loads(payload))
        receive({'s_obj': [263]})
        return SimpleNamespace(rc=0, is_published=lambda: False)

    printer.client = SimpleNamespace(publish=publish, disconnect=lambda: None, loop_stop=lambda: None)
    receive({'gcode_state': 'RUNNING', 'subtask_name': 'clips.gcode.3mf', 'gcode_file': 'Metadata/plate_2.gcode',
             'task_id': 'first', 's_obj': []})
    endpoint = '/api/printer/skip-objects'
    response = client.get(endpoint)
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan['plate'] == 2 and plan['image'].startswith('data:image/png;base64,')
    assert [item['id'] for item in plan['objects']] == [263, 264]
    assert plan['objects'][0]['position'][0] < plan['objects'][1]['position'][0]
    body = {'review': plan['review'], 'objects': [263, 264], 'confirm': 'SKIP OBJECTS'}
    assert client.post(endpoint, json=body, headers=headers).status_code == 400
    assert not sent
    body['objects'] = [263]
    response = client.post(endpoint, json=body, headers=headers)
    assert response.status_code == 200 and response.json()['confirmed'], response.text
    assert len(sent) == 1 and sent[0]['print']['command'] == 'skip_objects'
    assert sent[0]['print']['obj_list'] == [263]
    body['objects'] = [264]
    assert client.post(endpoint, json=body, headers=headers).status_code == 400
    assert len(sent) == 1


def test_skip_objects_finds_studio_lan_archive_by_exact_reported_basename(client, monkeypatch):
    import ftplib

    monitor = client.app.state.monitor
    printer = ready(monitor.printer)
    monitor.settings.printer = printer.config.model_copy(deep=True)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as zipped:
        zipped.writestr('Metadata/plate_1.gcode', 'G28\n')
        zipped.writestr('Metadata/slice_info.config', '''
          <config><plate><metadata key="index" value="1"/>
          <metadata key="label_object_enabled" value="true"/>
          <object identify_id="17" name="Left clip"/><object identify_id="23" name="Right clip"/>
          </plate></config>''')
    file_bytes = archive.getvalue()
    locations = {'/Studio print.gcode.3mf'}
    checks = []
    reads = []

    class FTP:
        def __init__(self, config):
            assert config.host == printer.config.host

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def size(self, path):
            checks.append(path)
            if path in locations:
                return len(file_bytes)
            raise ftplib.error_perm('550 File not found')

    def read_archive(config, path, size, extract):
        reads.append(path)
        assert size == len(file_bytes)
        return extract(io.BytesIO(file_bytes))

    monkeypatch.setattr('app.skip_objects.PrinterFTPS', FTP)
    monkeypatch.setattr('app.skip_objects.read_remote_archive', read_archive)
    printer.client = SimpleNamespace(disconnect=lambda: None, loop_stop=lambda: None)
    report = {'gcode_state': 'RUNNING', 'subtask_name': 'Studio print',
              'gcode_file': 'Studio print.gcode.3mf', 'task_id': '0', 's_obj': []}
    printer._on_message(printer.client, None, SimpleNamespace(payload=json.dumps({'print': report})))

    response = client.get('/api/printer/skip-objects')
    assert response.status_code == 200, response.text
    assert [item['id'] for item in response.json()['objects']] == [17, 23]
    assert checks == ['/Studio print.gcode.3mf', '/cache/Studio print.gcode.3mf']
    assert reads == ['/Studio print.gcode.3mf']

    locations.add('/cache/Studio print.gcode.3mf')
    response = client.get('/api/printer/skip-objects')
    assert response.status_code == 400 and 'exact print filename' in response.json()['detail']
    assert reads == ['/Studio print.gcode.3mf']
