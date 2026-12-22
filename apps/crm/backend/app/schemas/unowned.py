"""DTO списка «без ответственного» CRM (RESP-3b): объекты, чей ответственный отключён или служебная
запись."""

from typing import Literal

from pydantic import BaseModel, Field

UnownedKind = Literal["lead", "client", "deal", "mail"]


class UnownedPerson(BaseModel):
    id: int
    name: str


class UnownedItem(BaseModel):
    kind: UnownedKind
    id: int
    title: str
    # Прежний ответственный (отключён или служебная запись); `None` — человека уже нет в базе.
    former: UnownedPerson | None


class UnownedOut(BaseModel):
    items: list[UnownedItem]
    total: int
    # Кого система предлагает вместо ушедшего: заместитель, если у него есть замещение; иначе пусто.
    proposed: dict[str, UnownedPerson] = Field(default_factory=dict)


class UnownedHandOver(BaseModel):
    kind: UnownedKind
    id: int = Field(gt=0)
    to_user_id: int = Field(gt=0)
