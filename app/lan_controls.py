"""Typed P1S LAN controls. No arbitrary G-code, firmware or network changes."""
import json
import time

from paho.mqtt.client import MQTT_ERR_SUCCESS
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


IDLE_STATES={'IDLE','FINISH','FAILED'}
CONTROL_REPLY_TIMEOUT = 8


class DeviceControl(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action: Literal['nozzle','bed','fan','speed','jog','home','extrude','load','unload','rfid','filament','recording','timelapse','ams_options','ams_auto_refill','nozzle_hardware']
    value: float = Field(0,allow_inf_nan=False)
    axis: Literal['X','Y','Z'] = 'X'
    fan: Literal['part','auxiliary','chamber'] = 'part'
    unit: int = Field(0,ge=0,le=3)
    slot: int = Field(1,ge=1,le=4)
    temperature: int = Field(220,ge=170,le=300)
    material: str = Field('PLA',pattern=r'^[A-Za-z0-9+ _-]{1,24}$')
    color: str = Field('FFFFFFFF',pattern=r'^[0-9A-Fa-f]{8}$')
    preset: str = Field('GFL99',pattern=r'^[A-Za-z0-9_-]{1,32}$')
    nozzle_min: int = Field(190,ge=170,le=300)
    nozzle_max: int = Field(230,ge=170,le=300)
    enabled: bool = False
    startup_read: bool | None = None
    insert_read: bool | None = None
    remaining: bool | None = None
    nozzle_type: Literal['stainless_steel','hardened_steel'] = 'hardened_steel'


def require_lan(printer, idle=False):
    state=printer.snapshot()
    if printer.config.connection_mode!='lan':raise ValueError('Select Local LAN in Settings for printer controls and file transfers.')
    if not state['fresh']:raise ValueError('Wait for fresh local printer status.')
    controls=state['control']
    if controls['blocked']:
        raise ValueError(controls['reason'])
    if idle and state['state'] not in IDLE_STATES:raise ValueError('The printer must be idle or finished before this action. Stop the current print yourself if needed.')
    return state


def control_payload(printer, values):
    idle=values.action in {'jog','home','extrude','load','unload','filament','rfid','ams_options','ams_auto_refill','nozzle_hardware'}
    state=require_lan(printer,idle)
    v=values.value
    action=values.action
    expected=None
    if action in {'nozzle','bed'}:
        limit=300 if action=='nozzle' else 100
        if int(v)!=v:raise ValueError('Use a whole temperature in degrees Celsius.')
        if not 0<=v<=limit:raise ValueError(f'{action.title()} target must be between 0 and {limit} °C for the P1S.')
        target='nozzle_target' if action=='nozzle' else 'bed_target'
        expected=lambda s:s.get(target)==v
        body={'command':'gcode_line','param':f'{"M104" if action=="nozzle" else "M140"} S{int(v)}\n'}
    elif action=='fan':
        if not 0<=v<=100:raise ValueError('Fan speed must be 0–100%.')
        channel={'part':1,'auxiliary':2,'chamber':3}[values.fan]
        pwm=round(v*255/100)
        body={'command':'gcode_line','param':f'M106 P{channel} S{pwm}\n'}
        expected=lambda s:abs((s['telemetry']['fans'].get(values.fan) if s['telemetry']['fans'].get(values.fan) is not None else -100)-v)<=7
    elif action=='speed':
        if v not in (1,2,3,4):raise ValueError('Select Silent, Standard, Sport or Ludicrous.')
        body={'command':'print_speed','param':str(int(v))}
    elif action=='home':body={'command':'gcode_line','param':'G28\n'}
    elif action=='jog':
        allowed={-.1,.1,-1,1,-10,10} if values.axis=='Z' else {-1,1,-10,10}
        if v not in allowed:raise ValueError('Select a supported jog step.')
        # Preserve firmware reference mode and enable soft limits, as Bambu's manual jog does.
        body={'command':'gcode_line','param':f'M211 S\nM211 X1 Y1 Z1\nM1002 push_ref_mode\nG91\nG1 {values.axis}{v:g} F{600 if values.axis=="Z" else 3000}\nM1002 pop_ref_mode\nM211 R\n'}
    elif action=='extrude':
        if (state.get('nozzle_temp') or 0)<170:raise ValueError('Heat the nozzle to at least 170 °C before extruding or retracting.')
        if v not in (-10,-5,5,10):raise ValueError('Select a 5 or 10 mm extrusion step.')
        body={'command':'gcode_line','param':f'M1002 push_ref_mode\nM83\nG1 E{v:g} F300\nM1002 pop_ref_mode\n'}
    elif action in {'load','unload','rfid','filament'}:
        slot=next((s for u in state['telemetry']['ams']['units'] if u['id']==values.unit for s in u['slots'] if s['slot']==values.slot),None)
        if action!='unload' and (not slot or not slot['present']):raise ValueError('Select a populated AMS slot.')
        if action in {'load','unload'}:
            target=values.unit*4+values.slot-1 if action=='load' else 255
            body={'command':'ams_change_filament','ams_id':values.unit if action=='load' else 255,'slot_id':values.slot-1 if action=='load' else 0,'target':target,'curr_temp':int(state.get('nozzle_temp') or 0),'tar_temp':values.temperature}
        elif action=='rfid':
            # Studio refuses rereads while filament is at the toolhead. The
            # read itself rolls a spool; it is not a read-only status refresh.
            ams=state['telemetry']['ams']
            if ams.get('extruder_has_filament') is not False:
                raise ValueError('Unload filament from the toolhead before re-reading RFID. Wait for the printer to report that the extruder is empty.')
            if ams.get('motion')!='idle' or any(s.get('rfid_reading') for u in ams['units'] for s in u['slots']):
                raise ValueError('Wait for the current AMS operation or RFID read to finish.')
            report=printer.report
            new_protocol=all(key in report for key in ('cfg','fun','aux','stat')) or (type(report.get('flag3')) is int and bool(report['flag3'] & (1<<9)))
            body={'command':'ams_get_rfid','ams_id':values.unit,'slot_id':values.slot-1} if new_protocol else {'command':'gcode_line','param':f'M620 R{values.unit*4+values.slot-1} \n'}
        else:
            if values.nozzle_min>values.nozzle_max:raise ValueError('Minimum nozzle temperature must not exceed the maximum.')
            body={'command':'ams_filament_setting','ams_id':values.unit,'tray_id':values.slot-1,'tray_type':values.material,'tray_color':values.color.upper(),'tray_info_idx':values.preset,'nozzle_temp_min':values.nozzle_min,'nozzle_temp_max':values.nozzle_max}
    elif action in {'recording','timelapse'}:
        return 'camera',{'command':'ipcam_record_set' if action=='recording' else 'ipcam_timelapse','control':'enable' if values.enabled else 'disable'},None
    elif action=='nozzle_hardware':
        if v not in (.2,.4,.6,.8):raise ValueError('Choose an installed nozzle size: 0.2, 0.4, 0.6 or 0.8 mm.')
        return 'system',{'command':'set_accessories','accessory_type':'nozzle','nozzle_diameter':v,'nozzle_type':values.nozzle_type},None
    elif action=='ams_auto_refill':
        if 'enabled' not in values.model_fields_set:raise ValueError('Choose whether AMS auto-refill should be enabled or disabled.')
        if not state['telemetry']['ams']['units']:raise ValueError('Connect an AMS before changing auto-refill.')
        body={'command':'print_option','auto_switch_filament':values.enabled}
        expected=lambda s:s['telemetry']['ams']['preferences'].get('auto_refill') is values.enabled
    else:
        if not state['telemetry']['ams']['units']:raise ValueError('Connect an AMS before changing its preferences.')
        names=('startup_read','insert_read','remaining')
        if not any(name in values.model_fields_set for name in names):raise ValueError('Choose an AMS preference to change.')
        preferences=state['telemetry']['ams']['preferences']
        selected={name:getattr(values,name) if name in values.model_fields_set else preferences.get(name) for name in names}
        if any(type(value) is not bool for value in selected.values()):raise ValueError('Some AMS preferences have not been reported. Choose all three RFID and remaining-capacity options explicitly before applying them.')
        # Match command_ams_user_settings in Bambu Studio: applies to all units.
        body={'command':'ams_user_setting','ams_id':-1,'startup_read_option':selected['startup_read'],'tray_read_option':selected['insert_read'],'calibrate_remain_flag':selected['remaining']}
        expected=lambda s:all(s['telemetry']['ams']['preferences'].get(name) is value for name,value in selected.items())
    return 'print',body,expected


def send_control(printer, section, body, expected=None, *, idle=False, authorize=None):
    with printer.command_lock:
        with printer.condition:
            before = require_lan(printer, idle)
            client = printer.client
            if client is None:
                raise RuntimeError('The LAN connection dropped before the request could be sent.')
            session = before['report_meta']['session']
            already_matches = bool(expected and expected(before))
            sequence = str(time.time_ns() // 1_000_000)
            pending = {'sequence': sequence, 'action': body['command'], 'section': section, 'rejected': False}
            printer.pending_command = pending
        try:
            # Publish the user action once. A missing PUBACK can still follow execution.
            current = require_lan(printer, idle)
            if printer.client is not client or printer.report_session != session:
                raise RuntimeError('The LAN connection changed before the request could be sent.')
            if authorize:
                authorize(current)
            result = client.publish(f'device/{printer.config.serial}/request',
                                    json.dumps({section: {**body, 'sequence_id': sequence}}), qos=1)
            acknowledged = False
            deadline = time.monotonic() + CONTROL_REPLY_TIMEOUT
            refresh_at = time.monotonic() + 1
            refreshed = False
            while True:
                with printer.condition:
                    if pending['rejected']:
                        raise RuntimeError('The printer rejected the control request.')
                    acknowledged = acknowledged or pending.get('accepted', False) or (
                        result.rc == MQTT_ERR_SUCCESS and result.is_published()
                    )
                    if printer.client is not client or printer.report_session != session or not printer.connected:
                        break
                    if expected:
                        after = printer.snapshot()
                        if after['fresh'] and expected(after) and (not already_matches or pending.get('accepted')):
                            return {'delivered': True, 'confirmed': True,
                                    'message': 'Printer status confirms the requested setting.'}
                    elif acknowledged:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        if expected and already_matches and after['fresh'] and expected(after):
                            return {'delivered': acknowledged, 'confirmed': True,
                                    'message': 'The printer already reports the requested setting.'}
                        break
                    printer.condition.wait(timeout=min(.25, remaining))
                if expected and not refreshed and time.monotonic() >= refresh_at:
                    refreshed = True
                    # Ask for telemetry while waiting. This never repeats the command.
                    if printer.client is client and printer.report_session == session:
                        try:
                            printer.request_status()
                        except (OSError, RuntimeError):
                            pass
            if not acknowledged:
                raise RuntimeError('The printer may have received the request, but neither MQTT nor printer status confirmed it. Check the printer before trying again.')
            return {'delivered': True, 'confirmed': False,
                    'message': 'Request acknowledged. The printer has yet to confirm the requested change.'}
        finally:
            with printer.condition:
                if printer.pending_command is pending:
                    printer.pending_command = None
