"""Reported/estimated filament mass must not masquerade as a runout sensor."""
from copy import deepcopy

import pytest

from app.telemetry import build_telemetry


def report(**tray_changes):
    tray={'id':'0','tray_type':'PLA','tray_color':'000000FF','tag_uid':'TESTTAG',
          'remain':60,'tray_weight':'1000',**tray_changes}
    return {'gcode_state':'RUNNING','ams':{'tray_now':'0','tray_exist_bits':'1','calibrate_remain_flag':True,
                                         'ams':[{'id':'0','tray':[tray]}]}}


def slot(data):return build_telemetry(data)['ams']['units'][0]['slots'][0]


def test_zero_percent_of_a_present_loaded_spool_does_not_claim_empty_or_zero_mass():
    source=report(remain=0)
    data=build_telemetry(source)['ams']
    current=data['units'][0]['slots'][0]
    assert current['remaining_percent']==0 and current['remaining_g'] is None
    assert current['remaining_g_source'] is None and current['remaining_status']=='zero_estimate'
    assert current['present'] and current['active'] and current['motion']=='feeding'
    assert data['active_filament']['remaining_status']=='zero_estimate'
    assert 'does not establish' in current['remaining_note']


def test_explicit_zero_grams_is_not_replaced_with_a_positive_percent_estimate():
    current=slot(report(remain=75,remain_g=0))
    assert current['remaining_percent']==75
    assert current['remaining_g'] is None and current['remaining_g_source'] is None
    assert current['remaining_status']=='reported_zero' and current['present']


def test_positive_reported_grams_are_preserved_even_without_rfid_or_calibration():
    source=report(tag_uid='0000000000000000',remain=0,remain_g=479)
    source['ams']['calibrate_remain_flag']=False
    current=slot(source)
    assert current['remaining_g']==479 and current['remaining_g_source']=='reported'
    assert current['remaining_status']=='reported' and current['remaining_percent']==0


@pytest.mark.parametrize('enabled,status',[(False,'disabled'),(None,'unknown')])
def test_disabled_or_unknown_remaining_preference_prevents_derived_mass(enabled,status):
    source=report()
    source['ams']['calibrate_remain_flag']=enabled
    current=slot(source)
    assert current['remaining_percent']==60 and current['remaining_g'] is None
    assert current['remaining_status']==status


@pytest.mark.parametrize('tag',[None,'','0000000000000000'])
def test_untagged_filament_has_no_ams_mass_estimate(tag):
    current=slot(report(tag_uid=tag))
    assert current['remaining_percent']==60 and current['remaining_g'] is None
    assert current['remaining_status']=='unsupported' and not current['rfid']


def test_positive_estimate_uses_net_mass_and_integer_precision():
    current=slot(report(remain=33,tray_weight='750',remain_g=-1))
    assert current['remaining_g']==247 and current['remaining_g_source']=='estimated'
    assert current['remaining_status']=='estimated'
    assert current['spool_weight_g']==750
    rounded=slot(report(remain=1,tray_weight='20'))
    assert rounded['remaining_g'] is None and rounded['remaining_status']=='zero_estimate'
    assert rounded['remaining_percent']==1 and 'rounds down' in rounded['remaining_note']


@pytest.mark.parametrize('percent',[-1,101,255,None,'invalid',float('nan')])
def test_invalid_or_missing_percent_cannot_calculate_grams(percent):
    current=slot(report(remain=percent))
    assert current['remaining_percent'] is None and current['remaining_g'] is None
    assert current['remaining_status']=='unknown'


@pytest.mark.parametrize('grams',[-2,-.5,10001,'bad',float('nan'),float('inf')])
def test_invalid_direct_mass_does_not_create_a_positive_fallback(grams):
    current=slot(report(remain_g=grams))
    assert current['remaining_g'] is None and current['remaining_status']=='invalid'


def test_an_empty_slot_stays_empty_despite_stale_positive_mass_metadata():
    source=report(remain_g=500)
    source['ams'].update(tray_now='255',tray_exist_bits='0')
    current=slot(source)
    assert not current['present'] and current['remaining_g'] is None
    assert current['remaining_status']=='empty'


def test_preferences_and_mass_status_reach_all_units_and_external_active_spool():
    source=report(remain=40)
    second=deepcopy(source['ams']['ams'][0]);second['id']='1'
    source['ams']['ams'].append(second);source['ams']['tray_exist_bits']='11'
    source['vt_tray']={**deepcopy(second['tray'][0]),'remain_g':321}
    source['ams']['tray_now']='254'
    ams=build_telemetry(source)['ams']
    assert [u['slots'][0]['remaining_g'] for u in ams['units']]==[400,400]
    assert ams['external_spool']['remaining_g']==321
    assert ams['active_filament']['unit_name']=='External spool'
    assert ams['active_filament']['remaining_status']=='reported'
    source['vt_tray'].pop('remain_g');source['ams']['calibrate_remain_flag']=False
    ams=build_telemetry(source)['ams']
    assert all(u['slots'][0]['remaining_status']=='disabled' for u in ams['units'])
    assert ams['external_spool']['remaining_status']=='disabled'
    assert ams['active_filament']['remaining_g'] is None
