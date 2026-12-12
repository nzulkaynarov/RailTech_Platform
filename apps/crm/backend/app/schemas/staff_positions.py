"""DTO очереди «не из справочника» и привязки должностей (DM-POSITIONS-1)."""

from pydantic import BaseModel, Field


class UnlistedPositionOut(BaseModel):
    """Текст должности сотрудников без кода и число людей с ним."""

    text: str
    count: int


class PositionLinkIn(BaseModel):
    """Привязать всех сотрудников с этим текстом (без учёта регистра и пробелов) к должности."""

    text: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=1, max_length=50)


class PositionLinkOut(BaseModel):
    """Итог: сколько привязано; `skipped` — выше уровня правящего, не привязаны."""

    bound: int
    skipped: int
