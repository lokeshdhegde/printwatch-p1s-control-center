"""Read-only Bambu command authorization detection; never changes printer modes.

The explicit print.fun signing bit is used when present. The vendor's flag3
bit 16 describes external filament-change assistance, not command authorization.
Both direct LAN and Cloud MQTT commands used by this app are unsigned.
"""
import re


SIGNED_COMMANDS_REASON = (
    "This printer requires Bambu-signed commands. Its IP/access code and Cloud login allow "
    "monitoring but do not authorize this app's direct MQTT pause, resume or cancel commands. "
    "Use Bambu Handy/Studio for controls. Direct app control requires manually enabling LAN Only "
    "and Developer Mode, or an authorized signed-command integration (not implemented here)."
)


def firmware_version(info):
    modules = info.get("module", []) if isinstance(info, dict) else []
    if not isinstance(modules, list):
        return None
    for module in modules:
        if isinstance(module, dict) and module.get("name") == "ota":
            value = module.get("sw_ver")
            if isinstance(value, str) and re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", value):
                return value
    return None


def control_status(report, firmware=None, connection_mode="lan", last_error=None):
    required, source = None, None
    value = report.get("fun")
    if isinstance(value, str) and re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,32}", value):
        required, source = bool(int(value, 16) & 0x20000000), "fun"
    # Never infer authorization from flag3: Bambu Studio DeviceManager.cpp
    # maps bit 16 to is_support_ext_change_assist_old. P1S 01.10 can omit fun
    # entirely even with Developer Mode enabled and working LAN controls.
    # Developer Mode requires LAN Only. A cloud-connected P1 with protected
    # firmware cannot be controlled by this app's unsigned Cloud MQTT path.
    if required is None and firmware and connection_mode == "cloud":
        version = tuple(int(part) for part in firmware.split("."))
        if version >= (1, 8, 2, 0):
            required, source = True, "cloud_firmware"
    blocked = required is True
    return {"blocked": blocked, "manual_allowed": not blocked, "signature_required": required, "evidence": source,
            "firmware": firmware, "state": "blocked" if blocked else "compatible" if required is False else "unverified",
            "reason": SIGNED_COMMANDS_REASON if blocked else None, "last_error": last_error}
