import hashlib
import json
import zipfile

import pytest

from app import continuation
from app.print_files import file_sha256, metadata


def sliced_archive(path, *, second_plate=False, material_count=1):
    gcode = [
        "; HEADER_BLOCK_START",
        "; BambuStudio 02.08.02.61",
        "; total layer number: 3",
        "; HEADER_BLOCK_END",
        "; CONFIG_BLOCK_START",
        "; printer_model = Bambu Lab P1S",
        "; filament_type = PLA",
        "; print_sequence = by layer",
        "; spiral_mode = 0",
        "; CONFIG_BLOCK_END",
        "; EXECUTABLE_BLOCK_START",
        "G90",
        "M83",
        "M104 S220",
        "M140 S55",
        "T0",
    ]
    for layer, z in enumerate((0.2, 0.4, 0.6), 1):
        gcode.extend([
            "; CHANGE_LAYER",
            f"; Z_HEIGHT: {z}",
            f"; layer num/total_layer_count: {layer}/3",
            f"G1 Z{z} F600",
            "G1 X100 Y100 F12000",
            "G1 X105 Y100 E0.2 F1200",
        ])
    gcode.extend(["M104 S0", "M140 S0", "; EXECUTABLE_BLOCK_END"])
    raw = ("\n".join(gcode) + "\n").encode()
    materials = "".join(f'<filament id="{index}" type="PLA"/>' for index in range(material_count))
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", raw)
        archive.writestr("Metadata/plate_1.gcode.md5", hashlib.md5(raw, usedforsecurity=False).hexdigest().upper())
        archive.writestr("Metadata/project_settings.config", json.dumps({"printer_model": "Bambu Lab P1S"}))
        archive.writestr("Metadata/slice_info.config", f'<config><plate><metadata key="index" value="1"/>{materials}</plate></config>')
        if second_plate:
            archive.writestr("Metadata/plate_2.gcode", raw)


@pytest.mark.skipif(not continuation.generator_available(), reason="Pinned Layer Rescue is not installed")
def test_real_cli_prepares_only_remaining_layers_and_repackages(tmp_path):
    original = tmp_path / "original.gcode.3mf"
    output = tmp_path / "recovery.gcode.3mf"
    sliced_archive(original)
    original_hash = file_sha256(original)
    review = continuation.generate_continuation(original, original_hash, 1, 1, output)

    assert file_sha256(original) == original_hash
    assert review["sha256"] == file_sha256(output)
    assert (review["start_layer"], review["total_layers"], review["start_z"]) == (2, 3, 0.4)
    assert review["z_reference_mode"] == "retained"
    assert review["startup_excerpt"][0] == "; LAYER_RESCUE_BLOCK_START"
    assert review["startup_excerpt"][-1] == "; LAYER_RESCUE_BLOCK_END"
    assert metadata(output, output.name)["plates"][0]["number"] == 1
    with zipfile.ZipFile(original) as source, zipfile.ZipFile(output) as archive:
        raw = archive.read("Metadata/plate_1.gcode")
        assert b"; layer num/total_layer_count: 1/3" not in raw
        assert b"; layer num/total_layer_count: 2/3" in raw
        assert b"; layer num/total_layer_count: 3/3" in raw
        assert archive.read("Metadata/plate_1.gcode.md5") == hashlib.md5(
            raw, usedforsecurity=False
        ).hexdigest().upper().encode()
        assert archive.read("Metadata/project_settings.config") == source.read("Metadata/project_settings.config")


@pytest.mark.parametrize(
    ("source_options", "change_hash", "message"),
    [
        ({}, True, "does not match"),
        ({"second_plate": True}, False, "only the interrupted plate"),
        ({"material_count": 2}, False, "one filament"),
    ],
)
def test_ineligible_originals_do_not_reach_the_cli(tmp_path, monkeypatch, source_options, change_hash, message):
    original = tmp_path / "original.gcode.3mf"
    output = tmp_path / "recovery.gcode.3mf"
    sliced_archive(original, **source_options)
    monkeypatch.setattr(continuation, "generator_available", lambda: True)
    monkeypatch.setattr(continuation, "_run_cli", lambda *args: pytest.fail("Ineligible input reached Layer Rescue"))
    with pytest.raises(ValueError, match=message):
        continuation.generate_continuation(original, "0" * 64 if change_hash else file_sha256(original), 1, 1, output)
    assert not output.exists()
