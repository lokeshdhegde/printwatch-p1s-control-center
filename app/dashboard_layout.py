"""Presentation-only dashboard preferences. Never changes printer controls."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

CATALOG = [
    ('print','Current print',6,340,4),('camera','Live camera',6,340,4),
    ('temp','Temperatures',5,236,4),('fan','Fans',3,236,3),('ams','AMS & filament',4,236,4),
    ('quick','Quick controls',4,286,4),('guard','Auto-pause',4,286,4),('signals','Failure signals',4,286,3),
    ('status','Device status',4,236,3),('bed','Bed clear check',4,236,3),('power','Power recovery',4,236,3),
    ('info','Print details',4,270,3),('ai','Detection statistics',4,270,3),('recent','Recent activity',4,270,4),
]
CARD_IDS={row[0] for row in CATALOG}
MIN_SPANS={row[0]:row[4] for row in CATALOG}


class DashboardCard(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id: str
    visible: bool = True
    span: int = Field(4,ge=3,le=12)
    height: int|None = Field(None,ge=180,le=900)
    title: str = Field('',max_length=60)

    @model_validator(mode='after')
    def valid_card(self):
        if self.id not in CARD_IDS:raise ValueError('Unknown dashboard card.')
        if self.span<MIN_SPANS[self.id]:raise ValueError('This card needs more columns.')
        self.title=self.title.strip()
        if any(ord(c)<32 for c in self.title):raise ValueError('Use a single-line card title.')
        return self


def default_cards():
    return [DashboardCard(id=key,span=span,height=height) for key,_,span,height,_ in CATALOG]


class DashboardLayout(BaseModel):
    model_config=ConfigDict(extra='forbid')
    version: Literal[1] = 1
    density: Literal['comfortable','compact'] = 'comfortable'
    canvas: Literal['contained','full'] = 'full'
    cards: list[DashboardCard] = Field(default_factory=default_cards,max_length=24)

    @model_validator(mode='after')
    def complete_cards(self):
        ids=[card.id for card in self.cards]
        if len(ids)!=len(set(ids)):raise ValueError('A dashboard card can only appear once.')
        # New cards from future app versions are available without deleting a
        # user's order, sizes, hidden cards or custom titles.
        self.cards.extend(card for card in default_cards() if card.id not in ids)
        return self
