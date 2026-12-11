import io
import json
import os
import struct
import time
import zipfile

import httpx
import pytest

from app.cloud import BambuCloud
from app.presets import PresetStore
from app.print_files import metadata


def model_stl():
    return b'Printwatch test'.ljust(80,b'\0')+struct.pack('<I',1)+b'\0'*50


def sliced_archive():
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as archive:
        archive.writestr('Metadata/plate_1.gcode','; sliced\nG28\n')
    return stream.getvalue()


def preset_cloud():
    requests=[]
    items=[{'setting_id':'PFUSchild','name':'My PLA','version':'2.4.0.5'},
           {'setting_id':'PFUSparent','name':'My PLA base','version':'2.4.0.5'}]
    def handler(request):
        requests.append(request)
        assert request.method=='GET' and request.url.host=='api.bambulab.com'
        assert request.headers['Authorization']=='Bearer secret-test-token'
        assert request.url.params['version']
        if request.url.path.endswith('/setting'):
            return httpx.Response(200,json={'filament':{'private':items,'public':[{'setting_id':'GFSA00','name':'Bambu PLA','version':'2.0.0.0'}]},'print':{'private':[]},'printer':{'private':[]}})
        identity=request.url.path.rsplit('/',1)[-1]
        assert identity in {'PFUSchild','PFUSparent'}
        return httpx.Response(200,json={'type':'filament','name':'provider name','setting':{
            'inherits':'My PLA base' if identity=='PFUSchild' else 'Bambu PLA Basic @BBL X1C',
            'nozzle_temperature':'225,220','filament_vendor':'"My Vendor"',
            'filament_start_gcode':'"M900 K0.02\\n"','printhost_password':'private-do-not-export'}})
    cloud=BambuCloud(httpx.Client(transport=httpx.MockTransport(handler)))
    cloud.account='test@example.com';cloud.token='secret-test-token';cloud.username='u_1'
    return cloud,requests


def test_cloud_catalog_is_authenticated_bounded_and_cached():
    cloud,requests=preset_cloud()
    assert cloud.slicer_presets()[0]['scope']=='user'
    assert len(cloud.slicer_presets())==3 and len(requests)==1
    with pytest.raises(ValueError,match='Cloud list'):cloud.slicer_preset('../other')
    with pytest.raises(ValueError,match='no longer'):cloud.slicer_preset('PFUSunknown')
    assert len(requests)==1
    cloud.token=''
    with pytest.raises(ValueError,match='Sign in'):cloud.slicer_presets()
    cloud.close()


def test_cloud_import_preserves_serialized_values_parents_and_selection(tmp_path):
    cloud,requests=preset_cloud();store=PresetStore(tmp_path/'presets')
    result=store.import_cloud(cloud,'PFUSchild')
    assert result['dependencies']==1
    identity=result['imported']['id']
    assert store.selection()['filament']==identity
    assert len(requests)==3
    restored=PresetStore(store.root)
    assert restored.selection()['filament']==identity
    with zipfile.ZipFile(io.BytesIO(restored.bundle())) as archive:
        configs=[json.loads(archive.read(name)) for name in archive.namelist()]
    assert [config['name'] for config in configs]==['My PLA base','My PLA']
    assert configs[-1]['inherits']=='My PLA base'
    assert configs[-1]['nozzle_temperature']=='225,220'
    assert configs[-1]['filament_vendor']=='"My Vendor"'
    assert configs[-1]['filament_settings_id']==['My PLA']
    assert 'printhost_password' not in configs[-1]
    assert 'secret-test-token' not in str(configs)
    assert (store.root/identity/'preset.json').stat().st_mode & 0o777==0o600
    cloud.close()


def test_models_can_be_imported_but_never_sent_unsliced(client,headers,monkeypatch):
    response=client.post('/api/print-files/import',headers=headers,files={'file':('part.stl',model_stl())})
    assert response.status_code==201,response.text
    record=response.json();assert record['needs_slicing'] and record['plates']==[]
    library=client.app.state.monitor.print_files
    with pytest.raises(ValueError,match='Slice this model'):library.stage(record['id'],None)
    assert client.get(f'/api/print-files/{record["id"]}/download').content==model_stl()
    assert client.post('/api/print-files/import',headers=headers,files={'file':('fake.stl',b'not a model')}).status_code==400


def test_unsliced_3mf_is_classified_and_unsafe_archive_still_rejected(tmp_path):
    path=tmp_path/'model.3mf'
    with zipfile.ZipFile(path,'w') as archive:archive.writestr('3D/3dmodel.model','<model/>')
    assert metadata(path,path.name,allow_unsliced=True)['needs_slicing']
    with pytest.raises(ValueError,match='not sliced'):metadata(path,path.name)
    with zipfile.ZipFile(path,'a') as archive:archive.writestr('../unsafe','bad')
    with pytest.raises(ValueError,match='unsafe path'):metadata(path,path.name,allow_unsliced=True)


def test_studio_handoff_imports_only_completed_sliced_exports(client,headers,tmp_path,monkeypatch):
    monitor=client.app.state.monitor;opened=[]
    monkeypatch.setattr('app.slicing.studio_app',lambda:tmp_path)
    monkeypatch.setattr('app.slicing.open_local',lambda path,application=None:opened.append((path,application)))
    monkeypatch.setattr(monitor.slicing,'launch',lambda:None)
    monkeypatch.setattr('app.print_files.ftps_upload',lambda *args:pytest.fail('A sliced import must not send printer commands'))
    source=client.post('/api/print-files/import',headers=headers,files={'file':('my model.stl',model_stl())}).json()
    response=client.post(f'/api/slicer/{source["id"]}/open',headers=headers)
    assert response.status_code==200,response.text
    job=response.json();assert job['watching'] and opened[0][0].name=='model.stl'
    output=monitor.slicing.root/source['id']/'exports'/'done.gcode.3mf'
    output.write_bytes(sliced_archive()[:-15]);os.utime(output,(time.time()-10,time.time()-10))
    monitor.slicing.scan();monitor.slicing.scan()
    assert len(monitor.print_files.records())==1
    output.write_bytes(sliced_archive());os.utime(output,(time.time()-10,time.time()-10))
    monitor.slicing.scan();monitor.slicing.scan();monitor.slicing.scan()
    records=monitor.print_files.records()
    assert len(records)==2
    result=next(record for record in records if not record.get('needs_slicing'))
    assert result['source_id']==source['id'] and result['staged'] is None
    assert monitor.slicing.get(source['id'])['imports']==[result['id']]
    assert not monitor.armed and not monitor.printer.client
    assert client.post(f'/api/slicer/{source["id"]}/stop',headers=headers).status_code==200
    assert not monitor.slicing.get(source['id'])['watching']


def test_preset_routes_and_manual_result_keep_saved_state(client,headers):
    monitor=client.app.state.monitor;cloud,_=preset_cloud();monitor.cloud.close();monitor.cloud=cloud
    response=client.post('/api/cloud/presets/import',headers=headers,json={'setting_id':'PFUSchild'})
    assert response.status_code==200,response.text
    identity=response.json()['imported']['id']
    assert client.get('/api/presets').json()['selection']['filament']==identity
    assert client.get('/api/presets/bundle').headers['content-disposition'].endswith('"Printwatch-presets.bbscfg"')
    assert client.put('/api/presets/selection',headers=headers,json={'printer':identity}).status_code==400
    source=client.post('/api/print-files/import',headers=headers,files={'file':('part.stl',model_stl())}).json()
    result=client.post('/api/print-files/import',headers=headers,files={'file':('part.gcode.3mf',sliced_archive())}).json()
    attached=client.post(f'/api/slicer/{source["id"]}/result',headers=headers,json={'result_id':result['id']})
    assert attached.status_code==200 and attached.json()['source_id']==source['id']
    assert not attached.json()['staged']
