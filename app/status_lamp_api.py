from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, ValidationError

from app.status_lamp import (
    ANIMATED, EFFECTS, MAX_LEDS, PALETTES, SCENE_PRESETS, STATES, STATUS_BAR_LOOK,
    LampSettings, Scene, period, pixels_for, scene_output,
)

router = APIRouter()


class Preview(BaseModel):
    scene: Scene
    pixels: int = Field(24, ge=1, le=MAX_LEDS)
    progress: float = Field(62, ge=0, le=100)
    limit: int = Field(65, ge=0, le=100)
    reverse: bool = False


def lamp(request):
    return request.app.state.status_lamp


@router.get('/beta/status-lamp', include_in_schema=False)
async def page():
    return RedirectResponse('/#settings?focus=rgb-lamp')


@router.get('/api/status-lamp')
async def status(request: Request):
    service = lamp(request)
    await service.sample_printer()
    return {'settings': service.settings.public(), 'status': service.status(),
            'states': STATES, 'effects': EFFECTS, 'palettes': PALETTES,
            'status_bar_look': STATUS_BAR_LOOK,
            'scene_presets': SCENE_PRESETS,
            'defaults': LampSettings().public(), 'limit': service.settings.limit(datetime.now().hour)}

@router.get('/api/status-lamp/activity')
async def activity(request: Request):
    service = lamp(request)
    await service.sample_printer()
    return service.status()


@router.put('/api/status-lamp')
async def save(request: Request, values: dict):
    # The UI omits a blank token to keep the saved one. Validate only after
    # merging so an enabled ESP never needs to resend the secret to edit scenes.
    service = lamp(request)
    try:
        await service.configure(values)
    except ValidationError as error:
        raise HTTPException(422, ' '.join(item['msg'] for item in error.errors())) from None
    return {'settings': service.settings.public(), 'status': service.status()}


@router.post('/api/status-lamp/preview')
async def preview(values: Preview):
    preset = values.scene
    cycle = period(preset)
    output = scene_output(preset, values.limit)
    count = min(100, round(cycle * 18)) if output and preset.effect in ANIMATED else 1
    one_shot = preset.effect == 'sparkle_settle' and count > 1
    steps = count - 1 if one_shot else count
    frames = [
        pixels_for(preset, values.pixels, values.progress, cycle * (step / steps), values.limit, values.reverse)
        for step in range(count)
    ]
    return {'frames': frames, 'delay_ms': round(cycle * 1000 / steps),
            'native': preset.effect == 'wled', 'one_shot': one_shot}


@router.post('/api/status-lamp/inspect')
async def inspect(request: Request):
    try:
        return await lamp(request).inspect()
    except ValueError as error:
        raise HTTPException(502, str(error)) from None


