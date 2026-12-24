"""Schemas for the three registries. An entry that fails its schema is never handed to an agent."""
from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field

Tier = Literal["act", "tell", "wait", "never"]
DateStr = Annotated[Optional[str], BeforeValidator(lambda v: None if v is None else str(v))]


class Evidence(BaseModel):
    id: str
    claim: str
    file: str
    measured: DateStr = None


class Discount(BaseModel):
    id: str
    pct: float
    applies_to: str = "pilot"
    note: str = ""


class Offer(BaseModel):
    unit: str
    price_usd: float
    pilot: Optional[dict] = None
    approved_discounts: list[Discount] = Field(default_factory=list)


class Limit(BaseModel):
    id: str
    text: str
    excludes: list[str] = Field(default_factory=list)


class Objection(BaseModel):
    q: str
    a: str
    evidence: Optional[str] = None


class Product(BaseModel):
    id: str
    version: int
    status: Literal["draft", "live", "paused", "retired"]
    owner: str
    delivers: str
    harness_version: Optional[str] = None
    fit_signals: list[str] = Field(default_factory=list)
    offer: Offer
    evidence: list[Evidence]
    limits: list[Limit] = Field(default_factory=list)
    delivery_channel: dict
    capacity: dict = Field(default_factory=dict)
    objections: list[Objection] = Field(default_factory=list)
    lineage: dict = Field(default_factory=dict)

    def pilot_price(self) -> Optional[float]:
        return float(self.offer.pilot["price_usd"]) if self.offer.pilot else None

    def prices(self) -> set[float]:
        out = {float(self.offer.price_usd)}
        if self.offer.pilot:
            out.add(float(self.offer.pilot["price_usd"]))
        return out


class Rule(BaseModel):
    id: str
    scope: str
    text: str
    owner: str = ""
    since: DateStr = None
    check: Optional[str] = None
    source: str = "owner.yaml"
    status: Literal["active", "pending_confirmation", "retired"] = "active"
    params: dict = Field(default_factory=dict)


class Owner(BaseModel):
    id: str
    version: int
    name: str
    goal: dict
    approves: list[str]
    approved_templates: list[str] = Field(default_factory=list)
    voice: str = ""
    contact: dict = Field(default_factory=dict)
    away_standin: str = "none"
    cost: dict = Field(default_factory=dict)
    rules: list[Rule]


class ModelSpec(BaseModel):
    primary: str = "groq:openai/gpt-oss-20b"
    fallback: list[str] = Field(default_factory=list)
    effort: str = "low"
    max_output_tokens: int = 1200
    max_cost_usd_per_day: float = 1.0
    max_questions_per_session: int = 8


class AgentRecord(BaseModel):
    id: str
    version: int
    abstract: bool = False
    extends: Optional[str] = None
    role: str = ""
    goal: str = ""
    triggers: list[str] = Field(default_factory=list)
    instructions: str = ""
    model: ModelSpec = Field(default_factory=ModelSpec)
    memory: dict = Field(default_factory=dict)
    context_recipe: dict = Field(default_factory=dict)
    tools: dict[str, Tier] = Field(default_factory=dict)
    never_sees: list[str] = Field(default_factory=list)
    lineage: dict = Field(default_factory=dict)
