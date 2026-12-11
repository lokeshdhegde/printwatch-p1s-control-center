"""Resolve selectable objects from the exact sliced plate for a live job."""
import base64
import ftplib
import hashlib
import io
import json
import re
from collections import Counter
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

import numpy as np
from PIL import Image

from app.current_preview import read_remote_archive
from app.lan_controls import require_lan
from app.print_files import MAX_PRINT_UPLOAD, PLATE, PrinterFTPS, file_sha256, read_small, sd_print_path
from app.print_history import _details
from app.telemetry import integer

MAX_OBJECTS = 64
MAX_OBJECT_ID = 0xffffff


def job_context(monitor, printer=None):
    if printer is None:
        printer = require_lan(monitor.printer)
    if not printer['fresh'] or printer['state'] not in {'RUNNING', 'PAUSE'}:
        raise ValueError('Skip Objects is available during a running or paused print.')
    config = monitor.settings.printer
    if (config.serial, config.host) != (monitor.printer.config.serial, monitor.printer.config.host):
        raise ValueError('Reconnect the selected printer before skipping objects.')
    raw = printer['telemetry']['reported']
    meta = printer['report_meta']
    details = _details(raw)
    job = monitor.print_history.active_job_id(config.serial, meta['session'], details)
    if not job:
        raise ValueError('Waiting for Printwatch to identify the active print.')
    active_plate = details['plate']
    reported_plate = integer(raw.get('plate_idx'), 1, 999)
    if active_plate and reported_plate and active_plate != reported_plate:
        raise ValueError('The printer reported conflicting plate numbers.')
    proof = monitor.print_history.active_source(config.serial, meta['session'], details)
    plate = active_plate or reported_plate
    if proof:
        if plate and plate != proof['plate']:
            raise ValueError('The reported plate differs from the plate sent by Printwatch.')
        plate = proof['plate']
    path = details['sd_path'] or (proof and proof['sd_path'])
    if not path:
        name = raw.get('gcode_file')
        if isinstance(name, str) and '/' not in name and name.lower().endswith('.3mf'):
            # Studio LAN sends may report the exact SD basename only.
            path = sd_print_path('/' + name)[1:]
    if not path or not path.lower().endswith('.3mf'):
        raise ValueError('The printer has not reported an SD path or filename for this sliced 3MF.')
    skipped = raw.get('s_obj')
    if not isinstance(skipped, list) or any(type(value) is not int or not 0 < value <= MAX_OBJECT_ID for value in skipped):
        raise ValueError('Waiting for the printer to report its skipped-object list.')
    key = (config.serial, config.host, meta['session'], job, path, plate)
    return key, proof, set(skipped)


def locate_sd_archive(config, reference):
    paths = (reference,) if reference.startswith('/') else ('/' + reference, '/cache/' + reference)
    matches = []
    with PrinterFTPS(config) as ftp:
        for path in paths:
            try:
                size = ftp.size(sd_print_path(path))
            except ftplib.error_perm as error:
                if str(error).startswith('550'):
                    continue
                raise
            if size is not None:
                matches.append((path, size))
    if len(matches) > 1:
        raise ValueError('Both the SD root and cache contain this exact print filename. Printwatch cannot identify which copy is printing.')
    if not matches:
        raise ValueError('The exact sliced file reported by the printer was not found on the SD card.')
    path, size = matches[0]
    if not 0 < size <= MAX_PRINT_UPLOAD:
        raise ValueError('The active SD file is empty or exceeds the download limit.')
    return path, size


def object_map(archive, plate, objects, include_image):
    name = f'Metadata/pick_{plate}.png'
    if archive.namelist().count(name) != 1:
        return None
    try:
        with Image.open(io.BytesIO(read_small(archive, name, 4 * 1024 * 1024))) as image:
            if image.format != 'PNG' or max(image.size) > 1024:
                return None
            rgb = np.asarray(image.convert('RGB'), dtype=np.uint32)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None

    # Bambu's pick image stores the little-endian 24-bit identify_id as RGB.
    codes = rgb[:, :, 0] | rgb[:, :, 1] << 8 | rgb[:, :, 2] << 16
    height, width = codes.shape
    preview = np.zeros((height, width, 4), dtype=np.uint8)
    for item in objects:
        mask = codes == item['id']
        y, x = np.nonzero(mask)
        if not len(x):
            continue
        center = np.argmin((x - x.mean()) ** 2 + (y - y.mean()) ** 2)
        item['position'] = [round((float(x[center]) + .5) / width, 4),
                            round((float(y[center]) + .5) / height, 4)]
        preview[mask] = (101, 176, 155, 255)
    if not include_image or not preview.any():
        return None
    buffer = io.BytesIO()
    Image.fromarray(preview).save(buffer, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')


def plate_objects(stream, plate, *, include_map=True):
    try:
        with ZipFile(stream) as archive:
            names = archive.namelist()
            if len(names) > 10000 or names.count('Metadata/slice_info.config') != 1:
                raise ValueError('This sliced 3MF has no unambiguous object metadata.')
            plates = [int(match[1]) for name in names if (match := PLATE.fullmatch(name))]
            if plate is None and len(plates) == 1:
                plate = plates[0]
            if plates.count(plate) != 1:
                raise ValueError('The active plate could not be identified in the sliced 3MF.')
            raw = read_small(archive, 'Metadata/slice_info.config')
            if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
                raise ValueError('Unsupported XML declarations in print metadata.')
            root = ElementTree.fromstring(raw)
            matches = [candidate for candidate in root.findall('plate')
                       if candidate.find(f'metadata[@key="index"][@value="{plate}"]') is not None]
            if len(matches) != 1:
                raise ValueError('The active plate has no unambiguous slice metadata.')
            nodes = matches[0].findall('object')
            if len(nodes) == 1:
                raise ValueError('This slice has one printable object. Skip Objects needs at least two separate objects on the plate.')
            if not 2 <= len(nodes) <= MAX_OBJECTS:
                raise ValueError('Skip Objects requires a plate with 2 to 64 labelled objects.')
            if matches[0].find('metadata[@key="label_object_enabled"][@value="true"]') is None:
                raise ValueError('This plate must be sliced with object labels enabled.')
            objects = []
            seen = set()
            for node in nodes:
                identity = node.get('identify_id', '')
                if not re.fullmatch(r'[0-9]{1,8}', identity) or not 0 < int(identity) <= MAX_OBJECT_ID or int(identity) in seen:
                    raise ValueError('The sliced plate contains invalid or duplicate object IDs.')
                identity = int(identity)
                seen.add(identity)
                objects.append({'id': identity, 'name': (node.get('name') or 'Unnamed object')[:160],
                                'skipped': node.get('skipped') == 'true'})
            repeated = Counter(item['name'] for item in objects)
            image = object_map(archive, plate, objects, include_map)
            for item in objects:
                item['selectable'] = repeated[item['name']] == 1 or 'position' in item
            return plate, objects, image if include_map else None
    except (BadZipFile, ElementTree.ParseError, KeyError, OSError) as error:
        raise ValueError('Could not read the active sliced plate and its object labels.') from error


def read_plan(monitor, *, include_map=True):
    key, proof, skipped = job_context(monitor)
    path, plate = key[-2:]
    source_ref = path
    if proof:
        library = monitor.print_files
        with library.lock:
            record = library.get(proof['file_id'])
            source = library.path(record)
            if record['sha256'] != proof['file_sha256'] or file_sha256(source) != proof['file_sha256']:
                raise ValueError('The local sliced file changed after this print started.')
            plate, objects, image = plate_objects(source, plate, include_map=include_map)
    else:
        config = monitor.settings.printer.model_copy(deep=True)
        try:
            path, size = locate_sd_archive(config, path)
            source_ref = (path, size)
            plate, objects, image = read_remote_archive(
                config, path, size, lambda archive: plate_objects(archive, plate, include_map=include_map),
            )
        except ftplib.all_errors as error:
            raise ValueError('The printer could not supply the active sliced file over LAN.') from error
    live_key, _, skipped = job_context(monitor)
    if live_key != key:
        raise ValueError('The active print changed. Reopen Skip Objects.')
    if not skipped <= {item['id'] for item in objects}:
        raise ValueError('The printer’s object IDs do not match the active sliced plate.')
    evidence = [(item['id'], item['name'], item['skipped'], item.get('position')) for item in objects]
    token = hashlib.sha256(json.dumps([key, source_ref, plate, evidence]).encode()).hexdigest()
    for item in objects:
        item['skipped'] |= item['id'] in skipped
    return key, {'plate': plate, 'objects': objects, 'image': image, 'review': token}
