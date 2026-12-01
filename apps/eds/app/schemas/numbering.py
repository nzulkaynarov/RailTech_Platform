"""Обозначения номеров реестра (`/api/v1/numbering-labels`, eds.yaml, тег `registry`; задача «Н»)."""

from pydantic import BaseModel, Field

from app.schemas.common import Strict
from app.services.numbering import NumberKind


class NumberLabelItem(BaseModel):
    kind: NumberKind
    label: str
    template: str  # шаблон номера: `{label}-{year}-{seq:4}` (ADR-0034 §2)
    example: str


class NumberLabels(BaseModel):
    items: list[NumberLabelItem]


class NumberLabelsIn(Strict):
    labels: dict[str, str]
    templates: dict[str, str] = Field(default_factory=dict)
