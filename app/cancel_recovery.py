"""Save a cancelled job's original slice and prepare a separate continuation."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shutil
import threading
import time
from typing import BinaryIO
import uuid

from app.camera import FRAME_FRESH_SECONDS
from app.continuation import generate_continuation
from app.print_files import MAX_PRINT_UPLOAD, atomic_json, file_sha256
from app.print_history import ACTIVE, _details
from app.telemetry import integer


STOPPED = {"IDLE", "FAILED"}
ID = re.compile(r"[a-f0-9]{32}")


@dataclass
class Capture:
    serial: str
    session: str
    revision: int
    generation: int
    record: dict
    source: BinaryIO
    frame: object | None


class CancelRecovery:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.generations = {}
        self.active = {}
        self.preparing = set()

    def _folder(self, serial):
        return self.root / hashlib.sha256(serial.encode()).hexdigest()

    def _read(self, serial):
        try:
            record = json.loads((self._folder(serial) / "bookmark.json").read_text())
        except FileNotFoundError:
            return None
        if not isinstance(record, dict) or not ID.fullmatch(record.get("id", "")):
            return None
        return record

    def observe(self, serial, session, report):
        state = report.get("gcode_state")
        if not serial or not state:
            return
        # The common active report takes no disk I/O after its first transition.
        with self.lock:
            if state not in ACTIVE:
                self.active.pop(serial, None)
                return
            if self.active.get(serial) == session:
                return
            self.active[serial] = session
            self.generations[serial] = self.generations.get(serial, 0) + 1
            record = self._read(serial)
            if record and not record.get("retired"):
                record["retired"] = True
                atomic_json(self._folder(serial) / "bookmark.json", record)

    def capture(self, monitor):
        printer = monitor.printer.snapshot()
        serial = monitor.settings.printer.serial
        if not serial or not printer["fresh"] or not printer["layer_fresh"]:
            return None
        if printer["state"] not in {"PAUSE", "RUNNING"}:
            return None
        layer = integer(printer.get("layer"), 1, 100000)
        if layer is None:
            return None
        meta = printer["report_meta"]
        raw = printer["telemetry"]["reported"]
        details = _details(raw)
        with self.lock:
            generation = self.generations.get(serial, 0)
        proof = monitor.print_history.active_source(serial, meta["session"], details)
        library = monitor.print_files
        with library.lock:
            if proof:
                original = library.get(proof["file_id"])
                if original["sha256"] != proof["file_sha256"] or not self._app_path(original, proof["sd_path"]):
                    return None
                plate = proof["plate"]
            elif details["sd_path"]:
                # A unique app-created staging path binds the local bytes to
                # this reported job. A filename or thumbnail match cannot.
                matches = []
                for record in library.records():
                    staged = record.get("staged") or {}
                    path = staged.get("path", "")
                    if staged.get("serial") == serial and path == details["sd_path"] and self._app_path(record, path):
                        matches.append(record)
                if len(matches) != 1 or len(matches[0]["plates"]) != 1:
                    return None
                original = matches[0]
                plate = original["plates"][0]["number"]
            else:
                return None
            if original.get("kind") != "3mf" or original.get("needs_slicing"):
                return None
            plates = original["plates"]
            if len(plates) != 1 or plates[0]["number"] != plate or len(plates[0].get("materials", [])) > 1:
                return None
            model = original.get("printer_model")
            if model and not re.search(r"\bP1S\b", model, re.IGNORECASE):
                return None
            source = library.path(original).open("rb")
        try:
            image, _, captured = monitor.camera.latest()
            frame = image if image is not None and 0 <= time.monotonic() - captured < FRAME_FRESH_SECONDS else None
            record = {
                "id": uuid.uuid4().hex, "filename": original["filename"], "file_id": original["id"],
                "sha256": original["sha256"], "plate": plate, "layer": layer,
                "total_layers": integer(printer.get("total_layers"), 1, 100000),
                "progress": integer(printer.get("progress"), 0, 100),
                "captured_at": time.time(), "retired": False,
            }
            return Capture(serial, meta["session"], meta["revision"], generation, record, source, frame)
        except BaseException:
            source.close()
            raise

    def commit(self, monitor, capture, outcome):
        with capture.source:
            if not outcome or not outcome.get("confirmed") or not self._still_stopped(
                monitor, capture.serial, capture.session, capture.revision
            ):
                return None
            folder = self._folder(capture.serial)
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            target = folder / capture.record["id"]
            target.mkdir(mode=0o700)
            try:
                source = target / "original.3mf"
                digest = hashlib.sha256()
                size = 0
                with source.open("xb") as output:
                    while chunk := capture.source.read(1024 * 1024):
                        size += len(chunk)
                        if size > MAX_PRINT_UPLOAD:
                            raise ValueError("The saved slice exceeds the print file size limit.")
                        digest.update(chunk)
                        output.write(chunk)
                if digest.hexdigest() != capture.record["sha256"]:
                    raise ValueError("The original slice changed before it could be saved.")
                source.chmod(0o400)
                if capture.frame is not None:
                    try:
                        (target / "frame.jpg").touch(mode=0o600, exist_ok=False)
                        capture.frame.convert("RGB").save(target / "frame.jpg", format="JPEG", quality=85)
                    except OSError:
                        (target / "frame.jpg").unlink(missing_ok=True)
                with self.lock:
                    if self.generations.get(capture.serial, 0) != capture.generation or not self._still_stopped(
                        monitor, capture.serial, capture.session, capture.revision
                    ):
                        return None
                    previous = self._read(capture.serial)
                    record = {**capture.record, "stopped_at": time.time()}
                    atomic_json(folder / "bookmark.json", record)
                    if previous:
                        shutil.rmtree(folder / previous["id"], ignore_errors=True)
                    return self._public(record, target)
            finally:
                with self.lock:
                    current = self._read(capture.serial)
                    if not current or current["id"] != capture.record["id"]:
                        shutil.rmtree(target, ignore_errors=True)

    @staticmethod
    def _app_path(record, path):
        expected = rf"/cache/printwatch_{re.escape(record['id'])}_[a-f0-9]{{8}}\.gcode\.3mf"
        return isinstance(path, str) and re.fullmatch(expected, path) is not None

    @staticmethod
    def _still_stopped(monitor, serial, session, revision):
        current = monitor.printer.snapshot()
        meta = current["report_meta"]
        return (
            monitor.settings.printer.serial == serial and current["fresh"]
            and current["state"] in STOPPED and current.get("progress") != 100
            and meta["session"] == session and meta["revision"] > revision
            and meta["field_revisions"].get("gcode_state", 0) > revision
        )

    def _public(self, record, directory):
        base = "/api/cancel-recovery/" + record["id"]
        source = (directory / "original.3mf").is_file()
        return {
            **record, "available": source and not record["retired"],
            "issue": "A later print was observed on this printer." if record["retired"] else
            None if source else "The saved original sliced file is missing.",
            "source_url": base + "/source" if source else None,
            "photo_url": base + "/frame.jpg" if (directory / "frame.jpg").is_file() else None,
        }

    def items(self, serial):
        with self.lock:
            record = self._read(serial)
            return [self._public(record, self._folder(serial) / record["id"])] if record else []

    def lookup(self, serial, identity):
        with self.lock:
            record = self._read(serial)
            if not record or record["id"] != identity:
                raise ValueError("This cancelled print is no longer available.")
            return record, self._folder(serial) / identity

    def prepare(self, monitor, identity, last_completed_layer):
        with self.lock:
            serial = monitor.settings.printer.serial
            record, directory = self.lookup(serial, identity)
            printer = monitor.printer.snapshot()
            generation = self.generations.get(serial, 0)
            if record["retired"] or not printer["fresh"] or printer["state"] not in STOPPED:
                raise ValueError("Wait for fresh stopped-printer status for this cancellation.")
            limit = record["layer"]
            if record["total_layers"]:
                limit = min(limit, record["total_layers"] - 1)
            if not 1 <= last_completed_layer <= limit:
                raise ValueError("Choose a physically completed layer within the saved layer range.")
            if serial in self.preparing:
                raise ValueError("A continuation is already being prepared for this printer.")
            self.preparing.add(serial)
        artifact = uuid.uuid4().hex
        path = directory / (artifact + ".gcode.3mf")
        try:
            preview = generate_continuation(
                directory / "original.3mf", record["sha256"], record["plate"], last_completed_layer, path,
            )
            current = monitor.printer.snapshot()
            with self.lock:
                if (
                    monitor.settings.printer.serial != serial or self.generations.get(serial, 0) != generation
                    or not current["fresh"] or current["state"] not in STOPPED
                    or current["report_meta"]["session"] != printer["report_meta"]["session"]
                ):
                    raise ValueError("Printer status changed during preparation. Review the print again.")
                for old in directory.glob("*.gcode.3mf"):
                    if old != path:
                        old.unlink()
            return {
                **preview, "filename": self.filename(record, preview["start_layer"]),
                "download_url": f"/api/cancel-recovery/{identity}/continuation/{artifact}",
            }
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        finally:
            with self.lock:
                self.preparing.discard(serial)

    @staticmethod
    def filename(record, layer=None):
        original = re.sub(r"(?:\.gcode)?\.3mf$", "", record["filename"], flags=re.IGNORECASE)
        suffix = "-continuation" if layer is None else f"-from-layer-{layer}"
        return original[:140] + suffix + ".gcode.3mf"
