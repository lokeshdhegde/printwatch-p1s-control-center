"""Prepare a reviewed sliced 3MF using the pinned Layer Rescue CLI."""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from app.print_files import MAX_PRINT_UPLOAD, file_sha256, metadata


LAYER_RESCUE_VERSION = "1.2.0"
MAX_GCODE_BYTES = 64 * 1024 * 1024
CLI_TIMEOUT = 45
MAX_REPORT_BYTES = 64 * 1024


def generator_available() -> bool:
    try:
        return version("layer-rescue") == LAYER_RESCUE_VERSION
    except PackageNotFoundError:
        return False


def _run_cli(directory: Path, *arguments: str) -> dict:
    # Isolated Python ignores PYTHONPATH and cannot import the project from
    # this scratch directory. The CLI needs no credentials or printer access.
    try:
        process = subprocess.run(
            [sys.executable, "-I", "-m", "layer_rescue", *arguments],
            cwd=directory,
            env={},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=CLI_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Layer Rescue took too long to prepare this file.") from None
    except OSError:
        raise ValueError("Could not run the installed Layer Rescue tool.") from None
    if process.returncode != 0:
        detail = process.stderr[:1000].decode("utf-8", errors="replace").strip()
        if detail.startswith("layer-rescue: error:"):
            message = detail.removeprefix("layer-rescue: error:").strip()
            message = message.replace(str(directory), "[temporary file]")
            raise ValueError(f"Layer Rescue refused the file. {message}")
        raise ValueError("Layer Rescue could not prepare this file.")
    if len(process.stdout) > MAX_REPORT_BYTES:
        raise ValueError("Layer Rescue returned an oversized report.")
    try:
        report = json.loads(process.stdout)
    except (UnicodeDecodeError, ValueError):
        raise ValueError("Layer Rescue did not return a readable report.") from None
    if not isinstance(report, dict):
        raise ValueError("Layer Rescue did not return a readable report.")
    return report


def _selected_plate(archive_path: Path, plate: int) -> str:
    source = metadata(archive_path, "original.3mf")
    plates = source["plates"]
    if len(plates) != 1 or plates[0]["number"] != plate:
        raise ValueError("Choose the exact original sliced 3MF containing only the interrupted plate.")
    model = source.get("printer_model")
    if model and not re.search(r"\bP1S\b", model, re.IGNORECASE):
        raise ValueError("Cancelled print recovery currently supports Bambu Lab P1S files.")
    materials = plates[0]["materials"]
    if len(materials) > 1:
        raise ValueError("Cancelled print recovery currently supports one filament.")
    return plates[0]["path"]


def _extract_gcode(archive_path: Path, member: str, path: Path) -> None:
    with zipfile.ZipFile(archive_path) as archive:
        gcode_files = [name for name in archive.namelist() if name.lower().endswith((".gcode", ".gco"))]
        if gcode_files != [member]:
            raise ValueError("The original archive contains more than one G-code toolpath.")
        item = archive.getinfo(member)
        if not 0 < item.file_size <= MAX_GCODE_BYTES:
            raise ValueError("Choose an original plate with at most 64 MB of G-code.")
        with archive.open(item) as source, path.open("xb") as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)


def _check_analysis(report: dict, last_completed_layer: int) -> None:
    model = report.get("printer_model")
    if not isinstance(model, str) or not re.search(r"\bP1S\b", model, re.IGNORECASE):
        raise ValueError("Layer Rescue could not identify the original toolpath as a P1S slice.")
    if report.get("untested_setup") != []:
        raise ValueError("Layer Rescue identified an untested printer or filament setup.")
    first = report.get("first_layer")
    last = report.get("last_layer")
    total = report.get("total_layers")
    if any(type(value) is not int for value in (first, last, total)) or not 1 <= first < last <= total:
        raise ValueError("Layer Rescue did not find a supported range of source layers.")
    if not first <= last_completed_layer < last:
        raise ValueError(f"Choose a completed layer from {first} through {last - 1} for this source plate.")


def _startup_excerpt(gcode: Path) -> list[str]:
    lines = []
    in_block = False
    with gcode.open("rb") as stream:
        for raw in stream:
            line = raw.strip()
            if line == b"; LAYER_RESCUE_BLOCK_START":
                in_block = True
            if not in_block:
                continue
            if line and len(lines) < 80:
                lines.append(line[:240].decode("utf-8", errors="replace"))
            if line == b"; LAYER_RESCUE_BLOCK_END":
                return lines
    raise ValueError("The generated file is missing its Layer Rescue startup block.")


def _check_result(report: dict, source: dict, start_layer: int, gcode: Path) -> dict:
    if (
        report.get("status") != "converted"
        or type(report.get("start_layer")) is not int
        or report["start_layer"] != start_layer
        or report.get("total_layers") != source["total_layers"]
        or report.get("z_reference_mode") != "retained"
        or not gcode.is_file()
        or not 0 < gcode.stat().st_size <= MAX_GCODE_BYTES
        or report.get("output_sha256") != file_sha256(gcode)
    ):
        raise ValueError("Layer Rescue's output could not be verified for this plate and layer.")

    start_z = report.get("start_z")
    if type(start_z) not in (int, float) or not math.isfinite(start_z) or not 0 < start_z <= 256:
        raise ValueError("Layer Rescue returned an invalid P1S start height.")
    warnings = report.get("warnings", [])
    if not isinstance(warnings, list) or any(not isinstance(item, str) for item in warnings):
        raise ValueError("Layer Rescue did not return a readable warning report.")
    return {
        "start_layer": start_layer,
        "total_layers": source["total_layers"],
        "start_z": start_z,
        "reference_z": report.get("reference_z"),
        "nozzle_temperature": report.get("nozzle_temperature"),
        "bed_temperature": report.get("bed_temperature"),
        "z_reference_mode": "retained",
        "warnings": [
            *warnings,
            "The archive retains the original job's time and material estimates. Review the remaining toolpaths in Bambu Studio.",
        ],
        "startup_excerpt": _startup_excerpt(gcode),
    }


def _package(archive_path: Path, member: str, gcode: Path, output: Path) -> None:
    # Bambu Studio writes an uppercase MD5 sidecar for each plate's G-code.
    with gcode.open("rb") as stream:
        checksum = hashlib.file_digest(stream, lambda: hashlib.md5(usedforsecurity=False)).hexdigest().upper()
    sidecar = member + ".md5"
    with zipfile.ZipFile(archive_path) as original, zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as package:
        for item in original.infolist():
            if item.filename not in {member, sidecar}:
                with original.open(item) as source, package.open(item.filename, "w") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)
        package.write(gcode, member)
        package.writestr(sidecar, checksum)


def generate_continuation(
    source_path: Path,
    expected_sha256: str,
    plate: int,
    last_completed_layer: int,
    output_path: Path,
) -> dict:
    """Generate a retained-Z continuation on a private copy of the exact source."""
    if not generator_available():
        raise ValueError(f"Install Layer Rescue {LAYER_RESCUE_VERSION} in Printwatch to prepare the continuation.")
    if type(plate) is not int or type(last_completed_layer) is not int or not 1 <= plate <= 999 or last_completed_layer < 1:
        raise ValueError("Choose a sliced plate and enter the last physically completed layer.")
    if source_path.resolve() == output_path.resolve():
        raise ValueError("Choose a separate path for the continuation file.")
    if not source_path.is_file() or not 0 < source_path.stat().st_size <= MAX_PRINT_UPLOAD:
        raise ValueError("The original sliced archive is missing or too large.")

    try:
        with tempfile.TemporaryDirectory(prefix="layer-rescue-", dir=output_path.parent) as scratch:
            directory = Path(scratch)
            archive_path = directory / "original.3mf"
            shutil.copyfile(source_path, archive_path)
            if file_sha256(archive_path) != expected_sha256:
                raise ValueError("The saved original does not match the interrupted print's file.")

            member = _selected_plate(archive_path, plate)
            gcode = directory / "plate.gcode"
            _extract_gcode(archive_path, member, gcode)
            source = _run_cli(directory, "--analyze", gcode.name)
            _check_analysis(source, last_completed_layer)
            report = _run_cli(
                directory, "--last-layer", str(last_completed_layer), "--z-mode", "retained", "--no-backup", gcode.name
            )
            review = _check_result(report, source, last_completed_layer + 1, gcode)
            package = directory / "continuation.gcode.3mf"
            _package(archive_path, member, gcode, package)
            size = package.stat().st_size
            if size > MAX_PRINT_UPLOAD:
                raise ValueError("The prepared 3MF exceeds the print-file size limit.")
            review.update(
                plate=plate,
                last_completed_layer=last_completed_layer,
                sha256=file_sha256(package),
                size=size,
                engine_version=LAYER_RESCUE_VERSION,
            )
            package.chmod(0o600)
            package.replace(output_path)
            return review
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ValueError("Could not read the original sliced 3MF archive.") from exc
    except OSError as exc:
        raise ValueError("Could not prepare the continuation file in local storage.") from exc
