import json
import time
from types import SimpleNamespace

import pytest

from app.print_files import PrintFiles
from app.print_history import PrintHistory


@pytest.fixture
def history(tmp_path):
    store = PrintHistory(tmp_path / 'jobs.sqlite3')
    yield store
    store.close()


def report(state, filename='Bracket.3mf', progress=None, **fields):
    values = {'gcode_state': state, 'subtask_name': filename, **fields}
    if progress is not None:
        values['mc_percent'] = progress
    return values


def test_completion_is_durable_and_reprints_of_same_file_are_distinct(history, tmp_path):
    library = PrintFiles(tmp_path / 'files')
    for at in (1000, 1100):
        history.observe('printer', 'first', report('RUNNING', progress=0, gcode_file='/cache/Bracket.3mf'), at=at)
        history.observe('printer', 'first', {'mc_percent': 100}, at=at + 19)
        history.observe('printer', 'first', {'gcode_state': 'FINISH'}, at=at + 20)
        history.observe('printer', 'first', report('FINISH', progress=100), at=at + 21)
    reopened = PrintHistory(tmp_path / 'jobs.sqlite3')
    try:
        reopened.observe('printer', 'after-restart', report('FINISH', progress=100), at=1200)
        payload = reopened.history('printer', library, limit=1, offset=1)
        assert payload['total'] == 2
        item = payload['items'][0]
        assert item['filename'] == 'Bracket.3mf'
        assert item['completed_at'] == 1020
        assert item['duration_seconds'] == 20
        assert item['sd_path'] == '/cache/Bracket.3mf'
        assert reopened.history('different-printer', library)['items'][0]['sd_path'] is None
    finally:
        reopened.close()


def test_app_restart_mid_job_can_complete_when_fresh_identity_agrees(history, tmp_path):
    library = PrintFiles(tmp_path / 'files')
    history.observe('printer', 'first', report('RUNNING', progress=0, task_id='task1'), at=1000)
    reopened = PrintHistory(tmp_path / 'jobs.sqlite3')
    try:
        reopened.observe('printer', 'second', {'gcode_state': 'FINISH', 'mc_percent': 100}, at=1020)
        assert reopened.history('printer', library)['total'] == 0
        reopened.observe('printer', 'second', {'task_id': 'task1'}, at=1021)
        item = reopened.history('printer', library)['items'][0]
        assert item['filename'] == 'Bracket.3mf'
        assert item['duration_seconds'] is None
    finally:
        reopened.close()


def test_failed_or_mismatched_terminal_states_cannot_complete_job(history, tmp_path):
    library = PrintFiles(tmp_path / 'files')
    history.observe('printer', 'first', report('FINISH', progress=100), at=1000)
    history.observe('printer', 'first', report('RUNNING', progress=20, task_id='task1'), at=1001)
    history.observe('printer', 'first', report('FINISH', progress=100, task_id='other'), at=1002)
    history.observe('printer', 'first', {'gcode_state': 'FINISH', 'mc_percent': 100}, at=1003)
    history.observe('printer', 'first', report('RUNNING', progress=10), at=1004)
    history.observe('printer', 'first', report('FAILED', progress=100), at=1005)
    history.observe('printer', 'first', {'gcode_state': 'FINISH', 'mc_percent': 100}, at=1006)
    history.observe('printer', 'first', report('RUNNING', progress=15), at=1007)
    history.observe('printer', 'first', report('FINISH', progress=15), at=1008)
    assert history.history('printer', library)['total'] == 0


def test_confirmed_start_links_saved_file_and_exact_plate(history, tmp_path):
    library = PrintFiles(tmp_path / 'files')
    identity, filename, path = library.reserve('Bracket.gcode')
    path.write_text('G28\n')
    record = library.finish(identity, filename, path)
    remote = '/cache/printwatch_local.gcode'
    now = time.time()
    history.observe('printer', 'first', report('RUNNING', filename, 0), at=now)
    history.remember_start('printer', record, record['plates'][0], remote, now - 1)
    history.observe('printer', 'first', report('FINISH', filename, 100), at=now + 10)
    job = history.history('printer', library)['items'][0]
    assert job['file_id'] == identity
    assert job['sd_path'] == remote
    assert job['plate'] == 1
    path.unlink()
    assert history.history('printer', library)['items'][0]['file_id'] is None


def test_mqtt_report_records_external_completion_through_api(client):
    monitor = client.app.state.monitor
    printer = monitor.printer
    printer.config.serial = 'printer'
    printer.client = fake_client = SimpleNamespace(disconnect=lambda: None, loop_stop=lambda: None)
    printer.connected = True

    def push(values, *, retained=False, command='push_status'):
        message = SimpleNamespace(payload=json.dumps({'print': {'command': command, **values}}), retain=retained)
        printer._on_message(fake_client, None, message)

    monitor.settings.printer.serial = 'printer'
    push(report('RUNNING', progress=0), retained=True)
    push(report('FINISH', progress=100))
    assert client.get('/api/print-history').json()['total'] == 0
    push(report('RUNNING', progress=42, gcode_file='/cache/Bracket.3mf'))
    push(report('FINISH', progress=100), command='project_file')
    assert client.get('/api/print-history').json()['total'] == 0
    push({'gcode_state': 'FINISH', 'mc_percent': 100})
    response = client.get('/api/print-history')
    assert response.status_code == 200
    assert response.json()['items'][0]['sd_path'] == '/cache/Bracket.3mf'
    assert response.json()['items'][0]['duration_seconds'] is None
