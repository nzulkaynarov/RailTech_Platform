"""Схемы «без ответственного» (RESP-3b, tag `dashboard`): объекты трёх систем, чей ответственный
отключён или пропал."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

UnownedSystem = Literal["crm", "erp", "eds"]
UnownedKind = Literal["lead", "client", "deal", "mail", "request", "instruction"]


class UnownedProposed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[1-9][0-9]*$")
    name: str


class UnownedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(description="`<система>:<вид>:<id>` — ключ строки и тело передачи")
    system: UnownedSystem
    kind: UnownedKind
    id: str
    title: str
    former: str | None = Field(default=None, description="Прежний ответственный (отключён)")
    proposed: UnownedProposed | None = Field(
        default=None, description="Кого предлагает система: заместитель прежнего"
    )
    path: str | None = Field(default=None, description="Куда открыть объект")


class UnownedList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[UnownedItem]
    total: int = Field(ge=0)
    partial: bool = Field(description="Одна из систем не ответила — список неполный")


class UnownedHandOverIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^(crm|erp|eds):[a-z]+:[0-9a-f-]+$")
    to_user_id: str = Field(pattern=r"^[1-9][0-9]*$")
