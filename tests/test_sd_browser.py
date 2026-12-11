import pytest

from app import print_files
from test_lan_studio import ready, sliced_archive


def test_sd_browser_reads_folders_and_files_with_one_listing(client, monkeypatch):
    monitor = client.app.state.monitor
    monitor.settings.printer = ready(monitor.printer).config.model_copy(deep=True)
    calls = []

    class FakeFTPS:
        def __init__(self, config):
            assert config.host == monitor.settings.printer.host

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def cwd(self, path):
            calls.append(path)

        def retrlines(self, command, callback):
            calls.append(command)
            for row in (
                'total 3',
                '-rw-r--r-- 1 root root 890 Jan 7 12:30 Mount bracket.gcode.3mf',
                'drwxr-xr-x 1 root root 0 Jan 7 12:30 cache',
                '-rw-r--r-- 1 root root 120 Jan 7 12:30 Timelapse.mp4',
                'lrwxrwxrwx 1 root root 0 Jan 7 12:30 link -> ../other',
                '-rw-r--r-- 1 root root 20 Jan 7 12:30 ../bad.gcode',
            ):
                callback(row)

    monkeypatch.setattr(print_files, 'PrinterFTPS', FakeFTPS)
    response = client.get('/api/printer/sd-files', params={'path': '/'})
    assert response.status_code == 200
    result = response.json()
    assert result['parent'] is None
    assert result['entries'] == [
        {'name': 'cache', 'path': '/cache', 'kind': 'directory', 'size': None, 'importable': False},
        {'name': 'Mount bracket.gcode.3mf', 'path': '/Mount bracket.gcode.3mf', 'kind': 'file', 'size': 890, 'importable': True},
        {'name': 'Timelapse.mp4', 'path': '/Timelapse.mp4', 'kind': 'file', 'size': 120, 'importable': False},
    ]
    assert calls == ['/', 'LIST']
    assert result['files'] == [{'name': 'Mount bracket.gcode.3mf', 'path': '/Mount bracket.gcode.3mf', 'size': 890}]
    assert client.get('/api/printer/sd-files').json()['parent'] == '/'


@pytest.mark.parametrize('path', ['/../x.gcode', '/cache//x.gcode', '/cache/./x.gcode', '/cache/x\nNOOP.gcode', 'ftps://host/x.gcode'])
def test_invalid_sd_paths_fail_before_network_access(client, headers, monkeypatch, path):
    monitor = client.app.state.monitor
    monitor.settings.printer = ready(monitor.printer).config.model_copy(deep=True)
    monkeypatch.setattr(print_files, 'PrinterFTPS', lambda *_: pytest.fail('Invalid path must fail before FTPS'))
    assert client.get('/api/printer/sd-files', params={'path': path}).status_code == 400
    assert client.post('/api/printer/sd-files/import', headers=headers, json={'path': path}).status_code == 400


@pytest.mark.parametrize('body,remote,staged', [
    ({'path': '/Projects/Wall mount.gcode.3mf'}, '/Projects/Wall mount.gcode.3mf', False),
    ({'name': 'Wall mount.gcode.3mf'}, '/cache/Wall mount.gcode.3mf', True),
])
def test_sd_import_reads_selected_path_and_uses_cache_start_workflow(client, headers, monkeypatch, body, remote, staged):
    monitor = client.app.state.monitor
    monitor.settings.printer = ready(monitor.printer).config.model_copy(deep=True)

    def download(config, sd_path, local, progress, stop):
        assert sd_path == remote
        local.write_bytes(sliced_archive())

    monkeypatch.setattr(print_files, 'ftps_download', download)
    monkeypatch.setattr(print_files, 'ftps_upload', lambda *_: pytest.fail('SD import should not upload'))
    response = client.post('/api/printer/sd-files/import', headers=headers, json=body)
    assert response.status_code == 202
    monitor.print_files.worker.join(2)
    transfer = monitor.print_files.snapshot()['transfer']
    assert transfer['status'] == 'completed'
    record = monitor.print_files.get(response.json()['file_id'])
    assert record['filename'] == 'Wall mount.gcode.3mf'
    assert bool(record['staged']) is staged
    if staged:
        assert record['staged']['path'] == remote
