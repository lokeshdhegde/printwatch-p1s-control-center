"""Normalize read-only P1 telemetry without inventing absent sensor measurements."""
from __future__ import annotations

import math
import re
from copy import deepcopy
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE = re.compile(r'(password|passwd|access.?code|token|secret|credential|authorization|private.?key|certificate|cert_pem|(?:^|_)key$|aes.?key|^auth$)', re.I)
STAGES = {0:'Printing',1:'Bed leveling',2:'Heating the bed',3:'Vibration calibration',4:'Changing filament',5:'Paused by G-code',6:'Filament runout',7:'Heating the nozzle',8:'Calibrating extrusion',9:'Scanning the bed',10:'Inspecting the first layer',11:'Identifying build plate',12:'Calibrating flow',13:'Homing',14:'Cleaning the nozzle',15:'Checking temperatures',16:'Paused by user',17:'Front cover detached',18:'Lidar calibration',19:'Calibrating extrusion flow',20:'Nozzle temperature fault',21:'Bed temperature fault',22:'Unloading filament',23:'Skipped-step pause',24:'Loading filament',25:'Motor noise calibration',26:'AMS connection lost',27:'Heatbreak fan fault',28:'Chamber temperature fault',29:'Cooling chamber',30:'Paused by user G-code',31:'Motor noise calibration',32:'Checking nozzle clumping',33:'Cutter fault',34:'First-layer fault',35:'Nozzle clog',36:'Checking calibration',37:'Calibrating',38:'Checking calibration',255:'Idle',-1:'Idle'}
SPEEDS = {1:'Silent',2:'Standard',3:'Sport',4:'Ludicrous'}


def number(value, minimum=None, maximum=None):
    if isinstance(value,bool):return None
    try:result=float(value)
    except (ValueError,TypeError,OverflowError):return None
    if not math.isfinite(result) or (minimum is not None and result<minimum) or (maximum is not None and result>maximum):return None
    return int(result) if result.is_integer() else round(result,3)


def integer(value, minimum=None, maximum=None):
    value=number(value,minimum,maximum)
    return value if isinstance(value,int) else None


def text(value, limit=160):
    return value[:limit] if isinstance(value,str) and value else None


def bits(value):
    if isinstance(value,str) and re.fullmatch(r'[0-9a-fA-F]{1,32}',value):return int(value,16)
    return value if type(value) is int and value>=0 else None


def ams_preferences(report, ams):
    """Decode the same AMS flags as Studio; an omitted flag is unknown, not off."""
    flag=integer(report.get('home_flag'),0)
    result={'startup_read':None,'insert_read':None,
            'remaining':bool(flag & (1<<7)) if flag is not None else None,
            'auto_refill':bool(flag & (1<<10)) if flag is not None else None}
    for name,field in [('startup_read','power_on_flag'),('insert_read','insert_flag'),('remaining','calibrate_remain_flag')]:
        if type(ams.get(field)) is bool:result[name]=ams[field]
    # Studio's new-protocol cfg is hexadecimal and only used with the full
    # cfg/fun/aux/stat signature, rather than guessing from any field named cfg.
    cfg=bits(report.get('cfg')) if all(key in report for key in ('cfg','fun','aux','stat')) else None
    if cfg is not None:
        for name,bit in [('insert_read',0),('startup_read',1),('remaining',17),('auto_refill',18)]:
            result[name]=bool(cfg & (1<<bit))
    return result


def merge_report(previous, incoming, delta=True):
    """Nested AMS deltas keep unchanged slots; full arrays replace removed slots."""
    if not isinstance(incoming,dict):return previous
    for key,value in incoming.items():
        before=previous.get(key)
        if isinstance(value,dict) and isinstance(before,dict):
            merge_report(before,value,delta)
        elif delta and isinstance(value,list) and value and isinstance(before,list) and all(isinstance(item,dict) and 'id' in item for item in value):
            rows={str(item['id']):item for item in before if isinstance(item,dict) and 'id' in item}
            for item in value:
                identity=str(item['id'])
                if identity in rows:merge_report(rows[identity],item,delta)
                else:rows[identity]=deepcopy(item)
            previous[key]=list(rows.values())
        else:previous[key]=deepcopy(value)
    return previous


def sanitized(value, depth=0):
    if depth>9:return '[nested data]'
    if isinstance(value,dict):
        return {str(k)[:100]:('[redacted]' if SENSITIVE.search(str(k)) else sanitized(v,depth+1)) for k,v in list(value.items())[:160]}
    if isinstance(value,list):return [sanitized(item,depth+1) for item in value[:128]]
    if isinstance(value,str):
        if re.match(r'^(?:https?|rtsps?|ftps?)://',value,re.I):
            try:
                url=urlsplit(value)
                host=url.hostname or ''
                if ':' in host:host='['+host+']'
                if url.port:host+=':'+str(url.port)
                query=urlencode([(key,'[redacted]' if SENSITIVE.search(key) else item) for key,item in parse_qsl(url.query)])
                value=urlunsplit((url.scheme,host,url.path,query,''))
            except ValueError:return '[invalid URL]'
        return value[:500]
    if value is None or type(value) in {int,bool}:return value
    if isinstance(value,float):return value if math.isfinite(value) else None
    return None


def filament_remaining(tray, rfid, enabled):
    """A spool estimate is not an empty/runout sensor or a measured mass."""
    percent=integer(tray.get('remain'),0,100)
    weight=number(tray.get('tray_weight'),1,10000)
    grams=integer(tray.get('remain_g'),0,10000)
    result={'remaining_percent':percent,'remaining_g':None,'remaining_g_source':None,
            'remaining_status':'unknown','remaining_note':'The printer has not provided a usable remaining-filament estimate.'}
    if grams is not None and grams>0:
        result.update(remaining_g=grams,remaining_g_source='reported',remaining_status='reported',
                      remaining_note='Remaining grams reported by the printer; this is not a scale measurement.')
    elif grams==0:
        # Studio returns no mass for explicit remain_g=0 and does not fall back
        # to a percentage. Keep that fact separate from spool presence/runout.
        result.update(remaining_status='reported_zero',remaining_note='The printer reports 0 g; a reliable remaining mass is unavailable. This does not establish that the spool is empty.')
    elif 'remain_g' in tray and tray['remain_g'] is not None and number(tray['remain_g'])!=-1:
        result.update(remaining_status='invalid',remaining_note='The reported remaining-grams value is invalid; no remaining mass can be shown.')
    elif not rfid:
        result.update(remaining_status='unsupported',remaining_note='No RFID filament identity is available for the AMS remaining-capacity estimate.')
    elif enabled is False:
        result.update(remaining_status='disabled',remaining_note='AMS remaining-capacity updates are disabled; the stored percentage is not used to calculate grams.')
    elif enabled is not True:
        result.update(remaining_note='The printer has not reported whether AMS remaining-capacity updates are enabled.')
    elif percent==0:
        result.update(remaining_status='zero_estimate',remaining_note='The printer reports a 0% remaining estimate; exact grams are unavailable. This does not establish that the spool is empty.')
    elif percent is not None and weight is not None:
        # Match Studio's integer conversion, using the original net filament
        # weight. Never invent a positive gram amount from a rounded-down zero.
        estimate=int(weight*percent/100)
        if estimate>0:
            result.update(remaining_g=estimate,remaining_g_source='estimated',remaining_status='estimated',
                          remaining_note='Estimated from the printer-reported percentage and original net filament weight.')
        else:
            result.update(remaining_status='zero_estimate',remaining_note='The derived estimate rounds down to 0 g; exact remaining grams are unavailable. This does not establish that the spool is empty.')
    elif percent is not None:
        result.update(remaining_note='The printer reports a remaining percentage but no usable original net filament weight to calculate grams.')
    return result


def filament(tray, slot, present=None, active=False, vendor=None, remaining_enabled=None):
    tray=tray if isinstance(tray,dict) else {}
    color=tray.get('tray_color')
    color='#'+color[:6] if isinstance(color,str) and re.fullmatch(r'[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?',color) else None
    cols=tray.get('cols',[])
    colors=['#'+item[:6] for item in cols if isinstance(item,str) and re.fullmatch(r'[0-9a-fA-F]{8}',item)][:8] if isinstance(cols,list) else []
    material=text(tray.get('tray_type'))
    if present is None:present=bool(material and material.lower()!='empty')
    if not present:return {'slot':slot,'present':False,'active':False,'name':'Empty slot','color':None,'colors':[],
                           'remaining_percent':None,'remaining_g':None,'remaining_g_source':None,'remaining_status':'empty',
                           'remaining_note':'No filament is reported in this slot.','rfid':False}
    tag=text(tray.get('tag_uid'))
    rfid=bool(tag and tag.strip('0'))
    remaining=filament_remaining(tray,rfid,remaining_enabled)
    return {'slot':slot,'present':True,'active':active,'name':text(tray.get('tray_sub_brands')) or material or 'Unidentified filament',
            'material':material,'vendor':'Bambu Lab' if vendor else None,'color':color,'colors':colors,
            **remaining,'rfid':rfid,
            'diameter_mm':number(tray.get('tray_diameter'),0.1,5),'spool_weight_g':number(tray.get('tray_weight'),1,10000),
            'nozzle_min_c':number(tray.get('nozzle_temp_min'),1,400),'nozzle_max_c':number(tray.get('nozzle_temp_max'),1,400),
            'bed_temp_c':number(tray.get('bed_temp'),1,150),'k':number(tray.get('k'),0,10),'n':number(tray.get('n'),0,10),
            'preset':text(tray.get('tray_info_idx')),'color_code':text(tray.get('tray_id_name')),
            'calibration_id':integer(tray.get('cali_idx'),0),'total_length_mm':number(tray.get('total_len'),1),
            'drying_temp_c':number(tray.get('drying_temp',tray.get('tray_temp')),1,150),
            'drying_time_h':number(tray.get('drying_time',tray.get('tray_time')),1,100)}


def build_telemetry(report, info=None):
    report=report if isinstance(report,dict) else {}
    ams=report.get('ams');ams=ams if isinstance(ams,dict) else {}
    preferences=ams_preferences(report,ams)
    current=integer(ams.get('tray_now'),0,255)
    present_bits=bits(ams.get('tray_exist_bits'));vendor_bits=bits(ams.get('tray_is_bbl_bits'))
    reading_bits=bits(ams.get('tray_reading_bits'));read_done_bits=bits(ams.get('tray_read_done_bits'))
    units=[]
    source_units=ams.get('ams',[])
    for unit in source_units[:16] if isinstance(source_units,list) else []:
        if not isinstance(unit,dict):continue
        identity=integer(unit.get('id'),0,135)
        if identity is None:continue
        trays=unit.get('tray',[]);trays=trays if isinstance(trays,list) else []
        mapped={integer(t.get('id'),0,3):t for t in trays if isinstance(t,dict)}
        slots=[]
        for slot in range(1 if identity>=80 else 4):
            offset=identity*4+slot
            present=bool(present_bits & (1<<offset)) if present_bits is not None and identity<80 else None
            vendor=bool(vendor_bits & (1<<offset)) if vendor_bits is not None and identity<80 else None
            active=current==offset if identity<80 else current==identity
            data=filament(mapped.get(slot,{}),slot+1,present,active,vendor,preferences['remaining'])
            data['rfid_reading']=bool(reading_bits & (1<<offset)) if reading_bits is not None and identity<80 else None
            data['rfid_read_complete']=bool(read_done_bits & (1<<offset)) if read_done_bits is not None and identity<80 else None
            slots.append(data)
        drying=unit.get('dry_setting');drying=drying if isinstance(drying,dict) else {}
        units.append({'id':identity,'name':f'AMS {identity+1}' if identity<80 else f'AMS {identity}',
                      'humidity_percent':number(unit.get('humidity_raw'),1,100),'humidity_level':integer(unit.get('humidity'),1,5),
                      'temperature_c':number(unit.get('temp'),0,100),'drying_remaining_minutes':integer(unit.get('dry_time'),0),
                      'drying_target_c':number(drying.get('dry_temperature'),1,100),'slots':slots})
    active=next(({'unit':u['id'],'unit_name':u['name'],**s} for u in units for s in u['slots'] if s['active']),None)
    target=integer(ams.get('tray_tar'),0,255)
    ams_status=integer(report.get('ams_status'),0)
    stage_id=integer(report.get('stg_cur'),-1,255)
    changing=ams_status is not None and ams_status>>8==1
    motion='unloading' if stage_id==22 or (changing and (target==255 or (current is not None and current<254 and current!=target))) else 'loading' if stage_id==24 or changing else 'idle'
    moving_current=current
    if motion=='unloading' and (current is None or current>=254):moving_current=integer(ams.get('tray_pre'),0,253)
    for unit in units:
        for slot in unit['slots']:
            address=unit['id']*4+slot['slot']-1 if unit['id']<80 else unit['id']
            slot['motion']=motion if ((motion=='unloading' and moving_current==address) or (motion=='loading' and target==address)) else 'feeding' if motion=='idle' and slot['active'] and report.get('gcode_state')=='RUNNING' else 'idle'
    external=report.get('vt_tray',{})
    external=filament(external,'External',present=True if current==254 else None,active=current==254,remaining_enabled=preferences['remaining'])
    if current==254:active={'unit':None,'unit_name':'External spool',**external}
    fan_fields={'part':'cooling_fan_speed','auxiliary':'big_fan1_speed','chamber':'big_fan2_speed','heatbreak':'heatbreak_fan_speed'}
    fans={key:round(value*100/15) if (value:=number(report.get(field),0,15)) is not None else None for key,field in fan_fields.items()}
    lights=report.get('lights_report');lights=lights if isinstance(lights,list) else []
    modules=(info or {}).get('module',[]);modules=modules if isinstance(modules,list) else []
    modules=[{'name':text(m.get('name')),'firmware':text(m.get('sw_ver')),'hardware':text(m.get('hw_ver')),'project':text(m.get('project_name'))} for m in modules if isinstance(m,dict)][:32]
    hms=report.get('hms',[]);hms=[item for item in hms if isinstance(item,dict)] if isinstance(hms,list) else []
    stage=integer(report.get('stg_cur'),-1,255)
    print_error=integer(report.get('print_error'),0)
    extruder_state=integer(report.get('hw_switch_state'),0,1)
    return {'ams':{'units':units,'current_tray':current,'target_tray':target,'motion':motion,
                   'preferences':preferences,'extruder_has_filament':bool(extruder_state) if extruder_state is not None else None,
                   'active_filament':active,'external_spool':external,'status_code':integer(report.get('ams_status'),0),
                   'state':{0:'Idle',1:'Changing filament',2:'Reading RFID',3:'Filament loaded',4:'Calibrating',7:'Cold pull',16:'Self-check'}.get((integer(report.get('ams_status'),0) or 0)>>8,'Reported status') if report.get('ams_status') is not None else None},
            'fans':fans,'speed':{'profile':SPEEDS.get(integer(report.get('spd_lvl'))),'percent':number(report.get('spd_mag'),0,1000)},
            'stage':{'id':stage,'name':STAGES.get(stage,f'Stage {stage}' if stage is not None else None),'print_type':text(report.get('print_type')),'gcode_line':integer(report.get('mc_print_line_number'),0),'file_preparation_percent':number(report.get('gcode_file_prepare_percent'),0,100)},
            'hardware':{'nozzle_diameter_mm':number(report.get('nozzle_diameter'),0.1,5),'nozzle_type':text(report.get('nozzle_type')),
                        'chamber_temperature_c':None,'chamber_sensor_supported':False,'sd_card_present':report.get('sdcard') if type(report.get('sdcard')) is bool else None,
                        'wifi_signal':text(report.get('wifi_signal')),'chamber_light':next((text(light.get('mode')) for light in lights if isinstance(light,dict) and light.get('node')=='chamber_light'),None),'modules':modules},
            'health':{'reported':'print_error' in report or 'hms' in report,'print_error_reported':'print_error' in report,'hms_reported':'hms' in report,
                      'print_error':print_error,'hms':sanitized(hms),'issue_count':len(hms)+(1 if print_error else 0)},
            'camera':sanitized(report.get('ipcam',{})),'upgrade':sanitized(report.get('upgrade_state',{})),
            'field_count':len(report),'reported':sanitized(report),'reported_info':sanitized(info or {})}
