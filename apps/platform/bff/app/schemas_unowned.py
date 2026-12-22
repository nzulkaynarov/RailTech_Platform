"""Схемы «без ответственного» (RESP-3b, tag `dashboard`): объекты трёх систем, чей ответственный
отключён или пропал."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

UnownedSystem = Literal["crm", "erp", "eds"]
UnownedKind = Literal["lead", "client", "deal", "mail", "request", "instruction", "approval"]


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
    former_id: str | None = Field(
        default=None, description="Его id сотрудника: по нему строки собираются в группу человека"
    )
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

    keys: list[Annotated[str, Field(pattern=r"^(crm|erp|eds):[a-z]+:[0-9a-f-]+$")]] = Field(
        min_length=1,
        max_length=200,
        description="Ключи строк одной передачи (одно действие — один вызов)",
    )
    to_user_id: str = Field(pattern=r"^[1-9][0-9]*$")


class UnownedRefusal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    code: str


class UnownedHandOverOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handed: int = Field(ge=0)
    refused: list[UnownedRefusal]


class UnownedCloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^eds:instruction:[0-9a-f-]+$")
    reason: str | None = Field(default=None, max_length=2000)
