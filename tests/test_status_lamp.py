import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from app.status_lamp import LampOutput, LampSettings, ProgressGlide, Scene, StatusLamp, period, pixels_for, read_print


@pytest.mark.parametrize('host', ['127.0.0.1', '169.254.169.254', 'https://192.168.1.60', 'lamp.local', '8.8.8.8'])
def test_lamp_target_is_a_literal_private_address(host):
    with pytest.raises(ValidationError):
        LampSettings(host=host)


def test_progress_night_limit_and_reverse_share_preview_renderer():
    scene = Scene(effect='progress', primary='#FF0000', secondary='#FF0000', background='#000000')
    settings = LampSettings(night=True, night_start=22, night_end=7, night_limit=20)
    assert settings.limit(23) == settings.limit(2) == 20
    assert settings.limit(7) == 65
    assert pixels_for(scene, 4, 50, 0, settings.limit(2), reverse=True) == ['000000', '000000', '330000', '330000']


def test_solid_progress_has_a_partial_edge_and_independent_track_level():
    scene = Scene(effect='progress_solid', primary='#FF0000', secondary='#00FF00',
                  background='#0000FF', brightness=100, track_brightness=20)
    assert pixels_for(scene, 4, 0, 0, 100) == ['000033'] * 4
    assert pixels_for(scene, 4, 37.5, 0, 100) == ['FF0000', '80001A', '000033', '000033']
    assert pixels_for(scene, 4, 100, 0, 100) == ['FF0000'] * 4
    assert pixels_for(scene, 1, 50, 0, 0) == ['000000']


def test_glowing_progress_stays_inside_fill_and_respects_cap():
    scene = Scene(effect='progress_edge', primary='#FF0000', secondary='#FFFF00',
                  brightness=100, track_brightness=0)
    first = pixels_for(scene, 24, 50, 0, 20)
    second = pixels_for(scene, 24, 50, 2, 20)
    assert first[:12] != second[:12]
    assert first[12:] == second[12:] == ['000000'] * 12
    assert all(int(pixel[i:i+2], 16) <= 51 for pixel in second for i in (0, 2, 4))
    assert all(pixel.endswith('00') for pixel in second)


def test_default_printing_chase_keeps_the_red_track_still():
    scene = LampSettings().scenes['printing']
    first = pixels_for(scene, 24, 52, 0, 100)
    second = pixels_for(scene, 24, 52, 2, 100)
    assert first[:13] != second[:13]
    assert len(set(first[13:])) == 1 and first[13:] == second[13:]
    assert first[-1][2:] == '0000' and all(int(pixel[2:4], 16) > 0 for pixel in first[:13])
    assert pixels_for(scene, 24, 0, 2, 100) == [first[-1]] * 24
    assert first[::-1] == pixels_for(scene, 24, 52, 0, 100, reverse=True)


def test_fault_signals_are_pure_red_at_the_cap_or_dark():
    for state in ('alert', 'failed', 'recovering', 'blocked'):
        scene = LampSettings().scenes[state]
        assert period(scene) == .5
        assert pixels_for(scene, 4, 0, 0, 100) == ['FF0000'] * 4
        assert pixels_for(scene, 4, 100, .3, 100) == ['000000'] * 4
        assert pixels_for(scene, 4, 0, 0, 20) == ['330000'] * 4


def test_progress_glide_retargets_from_its_current_position_and_can_snap():
    glide = ProgressGlide()
    glide.update(10, 1, snap=True)
    glide.update(50, 2)
    assert glide.value_at(2) == 10
    assert glide.value_at(2.23) == pytest.approx(30)
    glide.update(20, 2.23)
    assert glide.value_at(2.23) == pytest.approx(30)
    assert glide.value_at(2.46) == pytest.approx(25)
    assert glide.value_at(3) == 20
    glide.update(0, 3, snap=True)
    assert glide.value_at(3) == 0


def test_wled_master_and_segment_are_scoped_and_applied_in_order():
    async def exercise():
        writes = []
        def response(request):
            if request.method == 'GET':
                return httpx.Response(200, json={
                    'state': {'on': False, 'seg': [{'id': 0, 'start': 0, 'stop': 12},
                                                 {'id': 3, 'start': 12, 'stop': 36}]},
                    'effects': ['Solid', 'Blink'], 'palettes': ['Default']
                })
            writes.append(json.loads(request.content))
            return httpx.Response(200, json={'success': True})

        config = LampSettings(host='192.168.1.60', segment=3, master_on=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            output = LampOutput(client, config)
            detected = await output.inspect()
            assert detected['effects'] == ['Solid', 'Blink']
            await output.show(Scene(effect='progress'), ['223344'] * 24, 16)
            await output.show(Scene(effect='wled', native_effect=1), [], 16)
            await output.show(Scene(effect='off'), [], 16)
        assert writes[0]['on'] and writes[0]['seg'] == [{'id': 3, 'on': True, 'bri': 255, 'frz': False}]
        assert writes[1]['seg'] == [{'id': 3, 'i': ['223344'] * 24}]
        assert writes[2]['seg'][0]['fx'] == 1 and writes[2]['seg'][0]['frz'] is False
        assert 'on' not in writes[3] and writes[3]['seg'] == [{'id': 3, 'on': False, 'frz': False}]
        assert all(write['udpn'] == {'nn': True} for write in writes)
        assert all(led['id'] == 3 for write in writes for led in write['seg'])
    asyncio.run(exercise())


def test_wled_does_not_wake_shared_controller_without_opt_in():
    async def exercise():
        def reply(request):
            assert request.method == 'GET'
            return httpx.Response(200, json={'state': {'on': False, 'seg': [{'id': 0, 'start': 0, 'stop': 24}]}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            with pytest.raises(ValueError, match='WLED is off'):
                await LampOutput(client, LampSettings(host='192.168.1.60')).inspect()
    asyncio.run(exercise())


def test_esp_request_carries_only_pixels_and_watchdog():
    async def exercise():
        def reply(request):
            assert request.headers['X-Printwatch-Lamp-Token'] == 'sample-secret-token'
            if request.method == 'GET':
                return httpx.Response(200, json={'protocol': 'printwatch-lamp/1', 'pixels': 2})
            assert request.url.path == '/v1/frame'
            assert json.loads(request.content) == {'pixels': ['000000', 'AABBCC'], 'watchdog': 'solid', 'idle_color': '1C1C1C'}
            return httpx.Response(200, json={'success': True})
        config = LampSettings(host='192.168.2.60', controller='esp', pixels=2,
                              token='sample-secret-token', watchdog='solid', watchdog_color='#FFFFFF',
                              brightness_limit=11)
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            output = LampOutput(client, config)
            await output.inspect()
            await output.show(Scene(), ['000000', 'AABBCC'], 16, fade_ms=460, sweep=1)
    asyncio.run(exercise())


def test_esp_sends_glide_metadata_only_after_capability_handshake():
    async def exercise():
        def reply(request):
            if request.method == 'GET':
                return httpx.Response(200, json={'protocol': 'printwatch-lamp/1', 'pixels': 2, 'smooth_frames': True})
            payload = json.loads(request.content)
            assert payload['fade_ms'] == 460 and payload['sweep'] == -1
            assert payload['pixels'] == ['AABBCC', '000000']
            return httpx.Response(200, json={'success': True})

        config = LampSettings(host='192.168.2.60', controller='esp', pixels=2, token='sample-secret-token')
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            output = LampOutput(client, config)
            assert (await output.inspect())['smooth_frames']
            await output.show(Scene(effect='progress'), ['AABBCC', '000000'], 16, fade_ms=460, sweep=-1)
    asyncio.run(exercise())


def test_lamp_state_precedence_uses_existing_guards_and_freshness():
    printer = {'fresh': True, 'state': 'RUNNING', 'progress': 63, 'telemetry': {}}
    bed = {'holding': False}
    recovery = {'pending': False}
    monitor = SimpleNamespace(printer=SimpleNamespace(snapshot=lambda: printer),
                              bed_guard=SimpleNamespace(snapshot=lambda: bed),
                              power_recovery=SimpleNamespace(snapshot=lambda: recovery),
                              policy=SimpleNamespace(latched=False), running=False, error=None)
    assert read_print(monitor) == ('printing', 63)
    recovery['pending'] = True
    assert read_print(monitor) == ('printing', 63)
    printer.update(state='PAUSE', telemetry={'health': {'print_error': 0x03008007}},
                   report_meta={'field_ages': {'print_error': 1}})
    assert read_print(monitor) == ('recovering', 63)
    printer['report_meta']['field_ages']['print_error'] = 95
    assert read_print(monitor) == ('paused', 63)
    monitor.policy.latched = True
    assert read_print(monitor) == ('alert', 63)
    bed['holding'] = True
    assert read_print(monitor) == ('blocked', 63)
    printer['fresh'] = False
    assert read_print(monitor) == ('offline', 0)


def test_printing_progress_ignores_camera_retry_and_old_recovery_state():
    monitor = SimpleNamespace(
        bed_guard=SimpleNamespace(snapshot=lambda: {'holding': False}),
        policy=SimpleNamespace(latched=False),
        camera=SimpleNamespace(snapshot=lambda: {'connection_state': 'reconnecting'}),
        running=True, error='Camera unavailable',
        power_recovery=SimpleNamespace(snapshot=lambda: {'pending': True, 'error': 'Old attempt'}),
    )
    health = {'print_error': 0x03008007, 'issues': [
        {'key': 'device_error:03008007', 'severity': 'error'},
        {'key': 'device_hms:warning', 'severity': 'warning'},
    ]}
    printer = {'fresh': True, 'state': 'RUNNING', 'progress': 23,
               'telemetry': {'health': health}, 'report_meta': {'field_ages': {'print_error': 2}}}
    assert read_print(monitor, printer) == ('printing', 23)
    printer['progress'] = 24
    assert read_print(monitor, printer) == ('printing', 24)
    health['issues'].append({'key': 'device_hms:fault', 'severity': 'error'})
    assert read_print(monitor, printer) == ('alert', 24)


def test_dashboard_lamp_and_preview_are_local_and_off_by_default(client, headers, monkeypatch):
    async def unexpected(*args):
        pytest.fail('A browser preview cannot send a network frame.')
    monkeypatch.setattr(LampOutput, 'call', unexpected)
    response = client.get('/beta/status-lamp', follow_redirects=False)
    assert response.headers['location'] == '/#settings?focus=rgb-lamp'
    dashboard = client.get('/').text
    assert 'id="rgb-lamp-dashboard"' in dashboard and '/static/status-lamp.js' in dashboard
    assert not client.get('/api/status-lamp').json()['settings']['enabled']
    request = {'scene': {'effect': 'progress'}, 'pixels': 4, 'progress': 50}
    assert client.post('/api/status-lamp/preview', json=request).status_code == 403
    frames = client.post('/api/status-lamp/preview', headers=headers, json=request).json()['frames']
    assert len(frames) == 1 and len(frames[0]) == 4
    assert client.post('/api/status-lamp/test', headers=headers, json={'state': 'alert'}).status_code == 404


def test_day_night_and_auto_keep_the_single_brightness_cap():
    settings = LampSettings(brightness_limit=60, night_limit=18, lighting_mode='auto')
    assert settings.limit(0) == 18 and settings.limit(12) == 60
    assert settings.model_copy(update={'lighting_mode': 'day'}).limit(0) == 60
    assert settings.model_copy(update={'lighting_mode': 'night'}).limit(12) == 18
    assert settings.model_copy(update={'lighting_mode': 'night', 'brightness_limit': 10}).limit(12) == 10
    assert LampSettings(night=True).public()['lighting_mode'] == 'auto'


def test_follow_off_sends_one_dark_esp_frame_and_keeps_settings(client, headers, monkeypatch):
    service = client.app.state.status_lamp
    service.settings = LampSettings(controller='esp', host='192.168.0.223', token='sample-secret-token',
                                    enabled=True, pixels=2, watchdog='beacon', brightness_limit=61)
    sent = []

    def reply(request):
        if request.method == 'GET':
            return httpx.Response(200, json={'protocol': 'printwatch-lamp/1', 'pixels': 2})
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={'success': True})

    client_type = httpx.AsyncClient
    monkeypatch.setattr('app.status_lamp.httpx.AsyncClient',
                        lambda **kwargs: client_type(transport=httpx.MockTransport(reply), **kwargs))
    response = client.put('/api/status-lamp', headers=headers, json={'enabled': False, 'lighting_mode': 'night'})
    assert response.status_code == 200
    controls = response.json()['status']['controls']
    assert not controls['enabled'] and controls['lighting_now'] == 'night'
    assert controls['brightness'] == 61
    assert len(sent) == 1 and sent[0]['watchdog'] == 'off' and sent[0]['pixels'] == ['000000'] * 2
    assert response.json()['settings']['watchdog'] == 'beacon'


def test_lighting_changes_reuse_active_lamp_worker(tmp_path):
    async def exercise():
        lamp = StatusLamp(None, tmp_path)
        lamp.settings = LampSettings(enabled=True, host='192.168.0.223')
        lamp.finish_until = 123
        worker = lamp.task = asyncio.create_task(asyncio.Event().wait())
        try:
            await lamp.configure({'brightness_limit': 42, 'lighting_mode': 'night'})
            assert lamp.task is worker and not worker.done()
            assert lamp.finish_until == 123
            assert lamp.settings.brightness_limit == 42 and lamp.settings.mode == 'night'
        finally:
            await lamp.close()

    asyncio.run(exercise())


def test_status_bar_look_previews_completion_as_a_one_shot(client, headers):
    catalog = client.get('/api/status-lamp').json()
    look = catalog['status_bar_look']
    settings = catalog['settings']
    assert set(look) == set(settings['scenes'])
    assert settings['scenes']['printing']['effect'] == 'progress_chase'
    assert {'Warm white', 'Ice blue', 'Soft mint', 'Pale lilac'} <= set(catalog['scene_presets']['idle'])
    scene = {**settings['scenes']['finished'], **look['finished'], 'brightness': 100}
    preview = client.post('/api/status-lamp/preview', headers=headers,
                          json={'scene': scene, 'pixels': 4, 'limit': 100}).json()
    assert preview['one_shot']
    assert preview['frames'][0] != preview['frames'][-1]
    assert preview['frames'][-1] == ['30EC61'] * 4
    assert pixels_for(Scene(**scene), 4, 100, 30, 100) == preview['frames'][-1]


def test_save_redacts_token_and_keeps_it_on_later_updates(client, headers):
    data = {'controller': 'esp', 'host': '192.168.0.223', 'token': 'sample-secret-token', 'pixels': 16}
    response = client.put('/api/status-lamp', headers=headers, json=data)
    assert response.status_code == 200 and 'sample-secret-token' not in response.text
    assert response.json()['settings']['has_token']
    response = client.put('/api/status-lamp', headers=headers, json={'night': True})
    assert response.json()['settings']['has_token']
    invalid = client.put('/api/status-lamp', headers=headers, json={'token': 'private token with spaces'})
    assert invalid.status_code == 422 and 'private token with spaces' not in invalid.text


def test_live_check_uses_only_status_reads_with_output_off(client, headers, monkeypatch):
    def reply(request):
        assert request.method == 'GET'
        assert str(request.url) == 'http://192.168.0.223/v1/info'
        assert request.headers['X-Printwatch-Lamp-Token'] == 'sample-secret-token'
        return httpx.Response(200, json={'protocol': 'printwatch-lamp/1', 'pixels': 24})

    client_type = httpx.AsyncClient
    monkeypatch.setattr('app.status_lamp.httpx.AsyncClient',
                        lambda **kwargs: client_type(transport=httpx.MockTransport(reply), **kwargs))
    monitor = client.app.state.monitor
    monkeypatch.setattr(monitor.printer, 'snapshot', lambda: {'connected': True, 'fresh': True,
                                                              'state': 'RUNNING', 'progress': 42})
    monkeypatch.setattr(monitor.printer, 'command', lambda *args: pytest.fail('Beta tried to control the printer.'))
    data = {'host': '192.168.0.223', 'controller': 'esp', 'token': 'sample-secret-token'}
    assert client.put('/api/status-lamp', headers=headers, json=data).status_code == 200
    status = client.get('/api/status-lamp/activity').json()
    assert status['source'] == {'connection': 'live', 'state': 'printing', 'progress': 42}
    assert status['handshake']['phase'] == 'unchecked'
    assert client.post('/api/status-lamp/inspect').status_code == 403

    response = client.post('/api/status-lamp/inspect', headers=headers)
    assert response.status_code == 200 and 'sample-secret-token' not in response.text
    activity = client.get('/api/status-lamp/activity').json()
    assert activity['handshake']['phase'] == 'ready'
    assert activity['handshake']['pixels'] == 24
    assert activity['last_success'] is None
    assert client.app.state.status_lamp.task is None


def test_handshake_reports_rejection_and_can_recover(tmp_path):
    async def exercise():
        service = StatusLamp(None, tmp_path)
        service.settings = LampSettings(host='192.168.0.223', controller='esp', token='sample-secret-token')
        reject = True

        def reply(request):
            assert service.status()['handshake']['phase'] == 'checking'
            if reject:
                return httpx.Response(401, json={'debug': 'sample-secret-token'})
            return httpx.Response(200, json={'protocol': 'printwatch-lamp/1', 'pixels': 24})

        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            output = LampOutput(client, service.settings)
            with pytest.raises(ValueError, match='rejected the saved token'):
                await service.check_controller(output)
            assert service.status()['handshake']['phase'] == 'failed'
            assert 'sample-secret-token' not in str(service.status())
            reject = False
            await service.check_controller(output)
            assert service.status()['handshake']['phase'] == 'ready'
            assert 'error' not in service.status()['handshake']

    asyncio.run(exercise())
