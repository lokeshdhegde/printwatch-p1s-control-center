"""Read-only printer status mapped to a dedicated optional LAN lamp."""
from __future__ import annotations

import asyncio
import colorsys
import ipaddress
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.print_files import atomic_json
from app.recovery_protocol import POWER_LOSS_PROMPT

State = Literal['offline', 'alert', 'blocked', 'recovering', 'failed', 'paused',
                'heating', 'printing', 'finished', 'idle']
Effect = Literal['off', 'solid', 'gradient', 'progress_solid', 'progress', 'progress_edge', 'milestones',
                 'progress_chase', 'breathe', 'beacon', 'blink', 'comet', 'chase', 'sparkle', 'sparkle_settle',
                 'wave', 'split', 'rainbow', 'wled']
Color = Annotated[str, Field(pattern=r'^#[0-9a-fA-F]{6}$')]
STATES = {
    'printing': 'Printing', 'heating': 'Heating / preparing', 'paused': 'Paused',
    'alert': 'Fault / detection alert', 'blocked': 'Bed needs clearing',
    'recovering': 'Power recovery', 'finished': 'Print complete', 'failed': 'Job stopped / failed',
    'offline': 'Printer offline', 'idle': 'Idle',
}
EFFECTS = {
    'off': 'Off', 'solid': 'Solid', 'gradient': 'Gradient',
    'progress_solid': 'Solid progress', 'progress': 'Gradient progress', 'progress_edge': 'Glowing progress edge',
    'progress_chase': 'Completed-section chase', 'milestones': 'Quarter marks',
    'breathe': 'Soft breathe', 'beacon': 'Double pulse', 'blink': 'Blink',
    'comet': 'Comet', 'chase': 'Chase', 'sparkle': 'Twinkle', 'split': 'Two-tone',
    'sparkle_settle': 'Twinkle to solid',
    'wave': 'Soft color wave', 'rainbow': 'Rainbow', 'wled': 'WLED native effect',
}
PALETTES = {
    'signal': ('Signal', '#2DE4AE', '#60ABFF', '#102C37'),
    'ember': ('Ember', '#FF7640', '#FFCB79', '#29110A'),
    'arctic': ('Arctic', '#5CA3FF', '#DBFCFF', '#0D203D'),
    'orchid': ('Orchid', '#D184FF', '#FF93BC', '#230E35'),
    'citrus': ('Citrus', '#BCEE59', '#FFD56B', '#202708'),
    'rose': ('Rose', '#FF516B', '#FFAA92', '#2C0C16'),
    'brass': ('Brass', '#FFC477', '#FFF3CF', '#281A0F'),
    'mono': ('Mono', '#EEEEEE', '#A2A2A2', '#191919'),
}
STATUS_BAR_LOOK: dict[State, dict[str, str | int]] = {
    'printing': {'effect': 'progress_solid', 'primary': '#30EC61', 'background': '#BB2028', 'track_brightness': 20},
    'heating': {'effect': 'comet', 'primary': '#FFB237', 'secondary': '#FF5618', 'background': '#220600', 'speed': 48},
    'paused': {'effect': 'breathe', 'primary': '#FFAE26', 'background': '#1D0A00', 'speed': 53, 'texture': 68},
    'alert': {'effect': 'beacon', 'primary': '#FF292B', 'background': '#160002', 'speed': 62},
    'blocked': {'effect': 'split', 'primary': '#FFAB2E', 'secondary': '#FF3330'},
    'recovering': {'effect': 'chase', 'primary': '#478FFF', 'secondary': '#B960FF', 'background': '#090F28'},
    'finished': {'effect': 'sparkle_settle', 'primary': '#30EC61', 'secondary': '#9AFFAD', 'background': '#106225', 'speed': 24},
    'failed': {'effect': 'solid', 'primary': '#FF292B'},
    'offline': {'effect': 'chase', 'primary': '#356BFF', 'secondary': '#4BBEFF', 'background': '#030E24', 'speed': 29},
    'idle': {'effect': 'breathe', 'primary': '#28C656', 'background': '#061F0B', 'speed': 23, 'texture': 44},
}
LAN = tuple(ipaddress.ip_network(value) for value in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
MAX_LEDS = 120
KEEPALIVE = 4
HANDSHAKE_TIMEOUT = 3
PROGRESS_GLIDE_MS = 460


class Scene(BaseModel):
    model_config = ConfigDict(extra='forbid')
    effect: Effect = 'solid'
    primary: Color = '#2DE4AE'
    secondary: Color = '#60ABFF'
    background: Color = '#102C37'
    brightness: int = Field(62, ge=0, le=100)
    track_brightness: int = Field(30, ge=0, le=100)
    speed: int = Field(38, ge=1, le=100)
    texture: int = Field(45, ge=0, le=100)
    native_effect: int = Field(0, ge=0, le=255)
    native_palette: int = Field(0, ge=0, le=255)


RED_BLINK = {'effect': 'blink', 'primary': '#FF0000', 'brightness': 100, 'speed': 100}
SCENE_PRESETS: dict[State, dict[str, dict[str, str | int]]] = {
    'printing': {
        'Green chase · red track': {'effect': 'progress_chase', 'primary': '#16BB31', 'secondary': '#66FF39',
                                    'background': '#C60000', 'track_brightness': 60, 'brightness': 85,
                                    'speed': 17, 'texture': 52},
        'Steady green · red track': {'effect': 'progress_solid', 'primary': '#30EC61', 'background': '#C60000',
                                     'track_brightness': 60, 'brightness': 85},
    },
    'heating': {
        'Orange flow': {'effect': 'comet', 'primary': '#FF9424', 'secondary': '#FF4608',
                        'background': '#230900', 'brightness': 75, 'speed': 36, 'texture': 72},
        'Orange glow': {'effect': 'breathe', 'primary': '#FF721A', 'background': '#2B0A00',
                        'brightness': 65, 'speed': 30, 'texture': 76},
        'Orange wave': {'effect': 'wave', 'primary': '#FF8B22', 'secondary': '#5D1300',
                        'brightness': 70, 'speed': 25, 'texture': 94},
    },
    'paused': {
        'Amber breathe': {'effect': 'breathe', 'primary': '#FFBF32', 'background': '#3A1200',
                          'brightness': 62, 'speed': 38, 'texture': 74},
        'Steady amber': {'effect': 'solid', 'primary': '#FFC04A', 'brightness': 50},
        'Amber double pulse': {'effect': 'beacon', 'primary': '#FFC04A', 'background': '#271000',
                               'brightness': 68, 'speed': 20},
    },
    'finished': {
        'Twinkle to steady green': {'effect': 'sparkle_settle', 'primary': '#34EC53', 'secondary': '#8BFF72',
                                    'background': '#0B4A10', 'brightness': 65, 'speed': 24},
        'Soft green breathe': {'effect': 'breathe', 'primary': '#38EB54', 'background': '#0B4315',
                               'brightness': 65, 'speed': 19, 'texture': 60},
        'Green twinkle': {'effect': 'sparkle', 'primary': '#1DC83F', 'secondary': '#6DFF59',
                          'background': '#125C20', 'brightness': 65, 'speed': 34},
        'Solid green': {'effect': 'solid', 'primary': '#38EB54', 'brightness': 65},
    },
    'offline': {
        'Slow blue fade': {'effect': 'breathe', 'primary': '#397BE2', 'background': '#000207',
                           'brightness': 36, 'speed': 8, 'texture': 98},
        'Slow violet fade': {'effect': 'breathe', 'primary': '#8361D9', 'background': '#070213',
                             'brightness': 32, 'speed': 8, 'texture': 98},
        'Lights out': {'effect': 'off'},
    },
    'idle': {
        'Warm white': {'effect': 'solid', 'primary': '#FFE8CE', 'brightness': 15},
        'Ice blue': {'effect': 'solid', 'primary': '#C2E6FF', 'brightness': 15},
        'Soft mint': {'effect': 'solid', 'primary': '#B9F4D1', 'brightness': 15},
        'Pale lilac': {'effect': 'solid', 'primary': '#E2CEFF', 'brightness': 15},
        'Warm white breathe': {'effect': 'breathe', 'primary': '#FFE8CE', 'background': '#5E3E2B',
                               'brightness': 17, 'speed': 13, 'texture': 53},
    },
    **{state: {'Fast red blink': RED_BLINK} for state in ('alert', 'blocked', 'failed', 'recovering')},
}


def default_scenes():
    return {state: Scene(**next(iter(looks.values()))) for state, looks in SCENE_PRESETS.items()}


class LampSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool = False
    controller: Literal['wled', 'esp'] = 'wled'
    host: str = ''
    port: int = Field(80, ge=1, le=65535)
    token: str = Field('', max_length=96, pattern=r'^[a-zA-Z0-9_.~-]*$')
    segment: int = Field(0, ge=0, le=31)
    pixels: int = Field(24, ge=1, le=MAX_LEDS)
    reverse: bool = False
    master_on: bool = False
    fps: int = Field(4, ge=1, le=8)
    brightness_limit: int = Field(65, ge=1, le=100)
    night: bool = False
    lighting_mode: Literal['day', 'night', 'auto'] | None = None
    night_start: int = Field(22, ge=0, le=23)
    night_end: int = Field(7, ge=0, le=23)
    night_limit: int = Field(18, ge=0, le=100)
    finish_seconds: int = Field(300, ge=0, le=3600)
    watchdog: Literal['off', 'solid', 'beacon'] = 'beacon'
    watchdog_color: Color = '#6E83FF'
    watchdog_brightness: int = Field(22, ge=1, le=60)
    scenes: dict[State, Scene] = Field(default_factory=default_scenes)

    @field_validator('host')
    @classmethod
    def validate_host(cls, value):
        if not value:
            return ''
        try:
            address = ipaddress.IPv4Address(value.strip())
        except ValueError:
            raise ValueError('Use the lamp controller’s private IPv4 address, without a URL.') from None
        if not any(address in network for network in LAN):
            raise ValueError('Use a private LAN address (10.x, 172.16–31.x or 192.168.x).')
        return str(address)

    @model_validator(mode='after')
    def validate_settings(self):
        if set(self.scenes) != set(STATES):
            raise ValueError('Supply one scene for every lamp state.')
        if self.enabled and not self.host:
            raise ValueError('Enter the lamp controller IP before enabling output.')
        if self.controller == 'esp' and self.enabled and len(self.token) < 16:
            raise ValueError('Set the ESP firmware token (at least 16 characters).')
        if self.controller == 'esp' and any(scene.effect == 'wled' for scene in self.scenes.values()):
            raise ValueError('Use built-in effects with Printwatch ESP firmware.')
        if self.mode == 'auto' and self.night_start == self.night_end:
            raise ValueError('Night dimming needs different start and end hours.')
        return self

    def public(self):
        return {**self.model_dump(mode='json', exclude={'token'}), 'has_token': bool(self.token),
                'lighting_mode': self.mode}

    @property
    def mode(self):
        return self.lighting_mode or ('auto' if self.night else 'day')

    def lighting_at(self, hour):
        if self.night_start < self.night_end:
            is_night = self.night_start <= hour < self.night_end
        else:
            is_night = hour >= self.night_start or hour < self.night_end
        return 'night' if self.mode == 'night' or (self.mode == 'auto' and is_night) else 'day'

    def limit(self, hour):
        return min(self.brightness_limit, self.night_limit) if self.lighting_at(hour) == 'night' else self.brightness_limit


def read_print(monitor, printer=None):
    """Copy a small status snapshot without performing any printer actions."""
    if printer is None:
        printer = monitor.printer.snapshot()
    if not printer.get('fresh'):
        return 'offline', 0.0
    state = printer.get('state')
    progress = printer.get('progress')
    progress = min(100, max(0, progress)) if type(progress) in {int, float} and math.isfinite(progress) else 0
    if monitor.bed_guard.snapshot().get('holding'):
        return 'blocked', progress
    data = printer.get('telemetry', {})
    health = data.get('health', {})
    fault = any(
        item.get('severity') in {'fatal', 'error'} and item.get('key') != 'device_error:03008007'
        for item in health.get('issues', [])
    )
    # Camera and application errors have their own dashboard indicators.
    if monitor.policy.latched or fault:
        return 'alert', progress
    prompt_age = printer.get('report_meta', {}).get('field_ages', {}).get('print_error')
    if (state == 'PAUSE' and health.get('print_error') == POWER_LOSS_PROMPT
            and type(prompt_age) in {int, float} and 0 <= prompt_age < 90):
        return 'recovering', progress
    if state == 'FAILED':
        return 'failed', progress
    if state == 'PAUSE':
        return 'paused', progress
    if state == 'FINISH':
        return 'finished', 100
    if state in {'PREPARE', 'SLICING'} or (state == 'RUNNING' and data.get('stage', {}).get('id') in {1, 2, 7, 13, 14, 15}):
        return 'heating', progress
    return ('printing', progress) if state == 'RUNNING' else ('idle', 0)


def printer_source(monitor):
    printer = monitor.printer.snapshot()
    state, progress = read_print(monitor, printer)
    return {
        'connection': 'live' if printer.get('fresh') else 'waiting' if printer.get('connected') else 'offline',
        'state': state,
        'progress': progress,
    }


def rgb(color):
    return tuple(int(color[i:i+2], 16) for i in (1, 3, 5))


def hex_rgb(channels):
    return ''.join(f'{round(max(0, min(255, value))):02X}' for value in channels)


def blend(a, b, amount):
    return tuple(x + (y-x)*amount for x, y in zip(a, b))


def period(scene):
    if scene.effect == 'blink':
        return .5 + .9 * (1 - scene.speed / 100)
    return 6.2 - 4.6 * scene.speed / 100


MOTION_PROGRESS_EFFECTS = {'progress_edge', 'progress_chase'}
PROGRESS_EFFECTS = {'progress_solid', 'progress', 'milestones'} | MOTION_PROGRESS_EFFECTS
ANIMATED = {'breathe', 'beacon', 'blink', 'comet', 'chase', 'sparkle', 'sparkle_settle', 'wave', 'rainbow'} | MOTION_PROGRESS_EFFECTS


@dataclass
class ProgressGlide:
    start: float = 0
    target: float = 0
    started: float = 0

    def value_at(self, now):
        phase = min(1, max(0, (now - self.started) * 1000 / PROGRESS_GLIDE_MS))
        return self.start + (self.target - self.start) * phase**2 * (3 - 2 * phase)

    def update(self, target, now, *, snap=False):
        if snap:
            self.start = self.target = target
        elif target != self.target:
            self.start = self.value_at(now)
            self.target = target
        else:
            return
        self.started = now


def scene_output(scene, limit):
    return 0 if scene.effect == 'off' else min(scene.brightness, limit)


def pixels_for(scene, count, progress, elapsed, limit, reverse=False):
    """Render RGB values for both device protocols and the browser preview."""
    primary, second, background = map(rgb, (scene.primary, scene.secondary, scene.background))
    factor = scene_output(scene, limit) / 100
    if not factor:
        return ['000000'] * count
    effect = scene.effect
    cycle = elapsed / period(scene)
    if effect == 'sparkle_settle' and cycle >= 1:
        return [hex_rgb(channel * factor for channel in primary)] * count
    phase = cycle % 1
    if effect == 'blink':
        color = hex_rgb(channel * factor for channel in primary) if phase < .5 else '000000'
        return [color] * count
    detail = scene.texture / 100
    filled = min(100, max(0, progress)) / 100 * count
    track_factor = scene.track_brightness / 100
    track = tuple(channel * track_factor for channel in background)
    marks = {count // 4, count // 2, count * 3 // 4} if count >= 8 and effect == 'milestones' else set()
    mark_track = blend(track, tuple(channel * track_factor for channel in second), .18)
    edge_width = 1 + detail * min(7, count / 4)
    chase_width = .13 + detail * .25
    pulse = .5 - .5 * math.cos(math.tau * phase)
    settle = max(0, (cycle - .65) / .35) if effect == 'sparkle_settle' else 0
    eased_settle = settle * settle * (3 - 2 * settle)
    frame = []
    for index in range(count):
        x = index / max(1, count-1)
        color = primary
        if effect == 'progress_chase':
            coverage = min(1, max(0, filled - index))
            color = track
            if coverage:
                position = (index + coverage / 2) / filled
                offset = (phase - position + .5) % 1 - .5
                width = chase_width if offset >= 0 else chase_width * .4
                glow = max(0, 1 - abs(offset) / width) ** 2
                color = tuple(channel * coverage for channel in blend(primary, second, glow))
        elif effect in PROGRESS_EFFECTS:
            coverage = min(1, max(0, filled - index))
            fill = blend(primary, second, x) if effect in {'progress', 'milestones'} else primary
            unfilled = track
            if effect == 'progress_edge' and coverage:
                edge = max(0, 1 - max(0, filled - index - 1) / edge_width) ** 2
                fill = blend(primary, second, edge * (.32 + .55 * pulse))
            if index in marks:
                fill = blend(fill, second, .45)
                unfilled = mark_track
            color = blend(unfilled, fill, coverage)
        elif effect == 'gradient':
            color = blend(primary, second, x)
        elif effect == 'breathe':
            color = blend(background, primary, 1 - (.25 + .69 * detail) * (1 - pulse))
        elif effect == 'beacon':
            flash = max(0, 1 - abs(phase-.14)/.14, (1 - abs(phase-.42)/.13) * .72)
            color = blend(background, primary, flash**2)
        elif effect == 'comet':
            trail = (phase - index/count) % 1
            color = blend(background, blend(primary, second, min(trail*3, 1)), max(0, 1-trail/(.13+.4*detail))**2)
        elif effect == 'chase':
            wave = .5 + .5*math.cos(2*math.pi*(x*(2+detail*3)-phase))
            color = blend(background, blend(primary, second, x), wave**2)
        elif effect in {'sparkle', 'sparkle_settle'}:
            offset = ((index * 271 + index**2 * 41) % 997) / 997
            flash = math.sin(math.pi * ((phase + offset) % 1)) ** (14 - 10 * detail)
            color = blend(background, blend(primary, second, x), .04 + .96 * flash)
            if eased_settle:
                color = blend(color, primary, eased_settle)
        elif effect == 'wave':
            wave = .5 + .5 * math.cos(math.tau * (x - phase))
            color = blend(primary, second, .5 + (wave - .5) * detail)
        elif effect == 'split':
            color = primary if x < .5 else second
        elif effect == 'rainbow':
            color = tuple(channel*255 for channel in colorsys.hsv_to_rgb((x + phase) % 1, .45+detail*.5, 1))
        frame.append(hex_rgb(channel * factor for channel in color))
    return frame[::-1] if reverse else frame


class LampOutput:
    def __init__(self, http, config):
        self.http, self.config = http, config
        self.url = f'http://{config.host}:{config.port}'
        self.segment_ready = False
        self.smooth_frames = False
        self.effects = []
        self.palettes = []

    async def call(self, method, route, body=None):
        headers = {'X-Printwatch-Lamp-Token': self.config.token} if self.config.controller == 'esp' else {}
        if method == 'POST' and self.config.controller == 'wled':
            body = {**body, 'udpn': {'nn': True}}  # Do not mirror this update to other WLED devices.
        raw = bytearray()
        async with self.http.stream(method, self.url + route, json=body, headers=headers) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > 128_000:
                    raise ValueError('The controller returned an oversized response.')
        try:
            result = json.loads(raw)
        except ValueError:
            raise ValueError('The controller did not return JSON.') from None
        if not isinstance(result, dict):
            raise ValueError('The controller returned an invalid response.')
        if method == 'POST' and result.get('success') is not True:
            raise ValueError('The lamp controller did not acknowledge the frame.')
        return result

    async def inspect(self, *, allow_dark=False):
        if self.config.controller == 'esp':
            result = await self.call('GET', '/v1/info')
            count = result.get('pixels')
            if result.get('protocol') != 'printwatch-lamp/1':
                raise ValueError('This controller did not report Printwatch Lamp firmware.')
            if type(count) is not int:
                raise ValueError('The ESP did not report a valid LED count.')
            if count != self.config.pixels:
                raise ValueError(f'The ESP has {count} LEDs. Match the LED count in Settings.')
            self.smooth_frames = result.get('smooth_frames') is True
            return {'pixels': count, 'device': 'Printwatch ESP', 'effects': [], 'palettes': [],
                    'smooth_frames': self.smooth_frames}

        result = await self.call('GET', '/json')
        state = result['state']
        port = next((item for item in state['seg'] if item.get('id') == self.config.segment), None)
        if not port or type(port.get('start')) is not int or type(port.get('stop')) is not int:
            raise ValueError('Create the selected segment in WLED first.')
        length = port.get('len', port['stop'] - port['start'])
        if type(length) is not int:
            raise ValueError('WLED did not report a valid segment length.')
        if length != self.config.pixels:
            raise ValueError(f'WLED segment length is {length}. Match it in the lamp settings (maximum {MAX_LEDS}).')
        if port.get('grp', 1) != 1 or port.get('spc') or port.get('mi') or port.get('of') or port.get('stopY', 1) > 1:
            raise ValueError('Use a regular 1D WLED segment with grouping 1, spacing 0, no mirror and no offset.')
        self.segment_ready = bool(state.get('on') and port.get('on', True))
        if not state.get('on') and not self.config.master_on and not allow_dark:
            raise ValueError('WLED is off. Turn it on in WLED or allow master power in the beta settings.')
        if not state.get('on') and self.config.master_on:
            self.segment_ready = False
        self.effects = self.options(result.get('effects'))
        self.palettes = self.options(result.get('palettes'))
        return {'pixels': length, 'device': 'WLED', 'effects': self.effects, 'palettes': self.palettes}

    @staticmethod
    def options(values):
        return [item[:80] if isinstance(item, str) else '-' for item in values[:256]] if isinstance(values, list) else []

    async def show(self, scene, frame, hour, *, fade_ms=0, sweep=0):
        config = self.config
        if config.controller == 'esp':
            brightness = min(config.watchdog_brightness, config.limit(hour))
            body = {
                'pixels': frame, 'watchdog': config.watchdog,
                'idle_color': hex_rgb(channel*brightness/100 for channel in rgb(config.watchdog_color)),
            }
            if self.smooth_frames and fade_ms:
                body.update(fade_ms=fade_ms, sweep=sweep)
            await self.call('POST', '/v1/frame', body)
            return

        segment = {'id': config.segment}
        limit = config.limit(hour)
        dim = scene_output(scene, limit)
        if scene.effect == 'off' or dim == 0:
            await self.call('POST', '/json/state', {'seg': [{**segment, 'on': False, 'frz': False}]})
            self.segment_ready = False
        elif scene.effect == 'wled':
            if scene.native_effect >= len(self.effects) or self.effects[scene.native_effect] in {'-', 'RSVD'}:
                raise ValueError('The selected native effect is not available on this WLED controller.')
            request = {'seg': [{**segment, 'on': True, 'frz': False, 'bri': max(1, round(dim*2.55)),
                               'fx': scene.native_effect, 'pal': scene.native_palette,
                               'sx': round(scene.speed*2.55), 'ix': round(scene.texture*2.55),
                               'col': [rgb(scene.primary), rgb(scene.background), rgb(scene.secondary)]}]}
            if config.master_on:
                request['on'] = True
            await self.call('POST', '/json/state', request)
            # The next pixel effect reestablishes its segment brightness separately.
            self.segment_ready = False
        else:
            if not self.segment_ready:
                request = {'seg': [{**segment, 'on': True, 'bri': 255, 'frz': False}]}
                if config.master_on:
                    request['on'] = True
                await self.call('POST', '/json/state', request)
                self.segment_ready = True
            await self.call('POST', '/json/state', {'seg': [{**segment, 'i': frame}]})


class StatusLamp:
    def __init__(self, monitor, root: Path):
        self.monitor = monitor
        self.path = root / 'status-lamp-beta.json'
        self.settings = LampSettings()
        self.error = None
        try:
            self.settings = LampSettings.model_validate_json(self.path.read_text())
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            self.error = 'Lamp settings could not be read. Output is disabled until settings are saved.'
        self.task = None
        self.last_success = None
        self.last_frame_state = None
        self.state = 'idle'
        self.progress = 0
        self.finish_until = 0.0
        self.lock = asyncio.Lock()
        self.device_lock = asyncio.Lock()
        self.source_lock = asyncio.Lock()
        self.source_at = 0.0
        self.source = None
        self.handshake = {'phase': 'unchecked'}

    async def sample_printer(self):
        async with self.source_lock:
            if time.monotonic() - self.source_at >= 1 or self.source is None:
                try:
                    self.source = await asyncio.to_thread(printer_source, self.monitor)
                except Exception:
                    self.source = {'connection': 'unavailable', 'state': 'offline', 'progress': 0}
                self.source_at = time.monotonic()
            return self.source

    def status(self):
        settings = self.settings
        hour = datetime.now().hour
        return {
            'state': self.state, 'progress': self.progress, 'error': self.error,
            'last_success': self.last_success,
            'handshake': self.handshake.copy(), 'source': self.source,
            'last_frame_state': self.last_frame_state,
            'controls': {
                'configured': bool(settings.host and (settings.controller != 'esp' or len(settings.token) >= 16)),
                'enabled': settings.enabled,
                'brightness': settings.brightness_limit,
                'lighting_mode': settings.mode,
                'lighting_now': settings.lighting_at(hour),
                'limit': settings.limit(hour),
            },
        }

    def start(self):
        if self.settings.enabled:
            self.task = asyncio.create_task(self.run())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def configure(self, updates):
        async with self.lock:
            previous = self.settings
            data = previous.model_dump()
            data.update(updates)
            updated = LampSettings.model_validate(data)
            if updated == previous:
                return
            await asyncio.to_thread(atomic_json, self.path, updated.model_dump(mode='json'))
            connection = {'host', 'port', 'controller', 'segment', 'token', 'pixels', 'master_on', 'enabled'}
            if self.task and not self.task.done() and previous.model_dump(include=connection) == updated.model_dump(include=connection):
                self.settings = updated
                return
            await self.close()
            self.settings = updated
            self.error = None
            self.last_success = None
            self.last_frame_state = None
            self.handshake = {'phase': 'unchecked'}
            if previous.enabled and not updated.enabled:
                await self.blackout(previous)
            self.start()

    async def blackout(self, config):
        try:
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                async with httpx.AsyncClient(timeout=2.5, trust_env=False, follow_redirects=False) as http:
                    output = LampOutput(http, config.model_copy(update={'watchdog': 'off', 'master_on': False}))
                    await output.inspect(allow_dark=True)
                    await output.show(Scene(effect='off'), ['000000'] * config.pixels, datetime.now().hour)
        except (TimeoutError, httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            self.error = 'Follow printer is off. The controller did not confirm the strip went dark.'

    async def check_controller(self, output):
        self.handshake = {'phase': 'checking'}
        started = time.monotonic()
        try:
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                result = await output.inspect()
        except (TimeoutError, httpx.TimeoutException):
            message = 'Controller timed out. Check its power, Wi-Fi and saved IP.'
        except httpx.HTTPStatusError as error:
            if error.response.status_code in {401, 403} and self.settings.controller == 'esp':
                message = 'The ESP rejected the saved token. Match it to the firmware token.'
            else:
                message = f'The controller replied with HTTP {error.response.status_code}. Check the controller type and port.'
        except httpx.HTTPError:
            message = 'Could not reach the controller. Check its power, Wi-Fi, IP and port.'
        except ValueError as error:
            message = str(error)
        except (TypeError, KeyError, AttributeError, OverflowError):
            message = 'The controller returned an unexpected reply. Check the selected controller type.'
        else:
            self.handshake = {
                'phase': 'ready', 'checked_at': time.time(),
                'latency_ms': round((time.monotonic() - started) * 1000),
                'pixels': result['pixels'],
            }
            if 'smooth_frames' in result:
                self.handshake['smooth_frames'] = result['smooth_frames']
            return result
        self.handshake = {'phase': 'failed', 'checked_at': time.time(), 'error': message}
        raise ValueError(message)

    async def inspect(self):
        async with self.lock:
            if not self.settings.host:
                raise ValueError('Save the controller address before checking it.')
            if self.settings.controller == 'esp' and len(self.settings.token) < 16:
                raise ValueError('Save the ESP token before checking it.')
            async with self.device_lock:
                async with httpx.AsyncClient(timeout=2.5, trust_env=False, follow_redirects=False) as http:
                    return await self.check_controller(LampOutput(http, self.settings))

    async def run(self):
        config = self.settings
        async with httpx.AsyncClient(timeout=2.5, trust_env=False, follow_redirects=False) as http:
            output = LampOutput(http, config)
            inspected = False
            last_sent = 0.0
            last_sample = 0.0
            last_raw = None
            raw, progress = 'offline', 0
            beginning = time.monotonic()
            previous_state = None
            fingerprint = None
            previous_scene = None
            last_validation = 0.0
            glide = ProgressGlide()
            previous_limit = None
            sweep_until = 0.0

            while True:
                now = time.monotonic()
                try:
                    config = output.config = self.settings
                    if now - last_sample >= 1:
                        source = await self.sample_printer()
                        raw, progress = source['state'], source['progress']
                        last_sample = now
                        if raw == 'finished' and last_raw != 'finished':
                            self.finish_until = now + config.finish_seconds
                        if raw not in {'finished', 'idle'}:
                            self.finish_until = 0
                        last_raw = raw
                    if raw in {'idle', 'finished'}:
                        state, current = ('finished', 100) if now < self.finish_until else ('idle', 0)
                    else:
                        state, current = raw, progress
                    scene = config.scenes[state]
                    scene_changed = state != previous_state or scene != previous_scene
                    if scene_changed:
                        beginning, previous_state, previous_scene = now, state, scene
                    self.state, self.progress = state, current
                    interval = min(1 / config.fps, period(scene) / 4) if scene.effect == 'blink' else 1 / config.fps
                    hour = datetime.now().hour
                    limit = config.limit(hour)
                    snap = scene_changed or limit != previous_limit or not inspected
                    previous_limit = limit
                    prior_target = glide.target
                    glide.update(current, now, snap=snap)
                    progress_effect = scene.effect in PROGRESS_EFFECTS
                    local_glide = progress_effect and output.smooth_frames
                    fade_ms, sweep = 0, 0
                    if snap:
                        sweep_until = 0
                    elif local_glide:
                        if current != prior_target:
                            fade_ms = PROGRESS_GLIDE_MS
                            sweep = 1 if (current > prior_target) != config.reverse else -1
                        elif now < sweep_until:
                            # Let the LED finish moving the edge before sending animation frames.
                            await asyncio.sleep(interval)
                            continue
                        elif scene.effect in MOTION_PROGRESS_EFFECTS:
                            fade_ms = round(1000 * interval)
                    position = glide.value_at(now) if progress_effect and not local_glide else current
                    frame = pixels_for(scene, config.pixels, position, now-beginning, limit, config.reverse)
                    key = (state, limit, tuple(frame)) if scene.effect != 'wled' else (state, limit, scene.model_dump_json())
                    recheck = not inspected or (config.controller == 'wled' and now-last_validation >= 20)
                    resend = now-last_sent >= (KEEPALIVE if config.controller == 'esp' else 20)
                    if recheck or key != fingerprint or resend:
                        async with self.device_lock:
                            if recheck:
                                await self.check_controller(output)
                                # WLED applies power/brightness before per-pixel writes.
                                if not inspected or resend:
                                    output.segment_ready = False
                                inspected, last_validation = True, now
                            if key != fingerprint or resend:
                                try:
                                    await output.show(scene, frame, hour, fade_ms=fade_ms, sweep=sweep)
                                except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                                    self.handshake.update(phase='retrying')
                                    raise
                                self.last_success, last_sent, fingerprint = time.time(), now, key
                                self.last_frame_state = state
                                if sweep:
                                    sweep_until = time.monotonic() + fade_ms / 1000
                    self.error = None
                    await asyncio.sleep(max(.01, interval - (time.monotonic() - now)))
                except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as error:
                    self.error = str(error) if type(error) is ValueError else 'Lamp controller unavailable or returned an invalid reply. Retrying.'
                    inspected, fingerprint = False, None
                    await asyncio.sleep(4)
