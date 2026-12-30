"""Строка «Подпись» под «Отправить» (SIG-3): что получит адресат и переключатель набора.

Правило и сборка подписи — только в CRM; BFF и экран их не повторяют.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

SignatureSet = Literal["company", "direct"]


class SignatureOption(BaseModel):
    signature_set: SignatureSet
    name: str  # первая строка подписи; пусто — строки имени нет
    lines: list[str]
    hidden: bool  # телефон или почта другого сотрудника: открываются выбором, с записью в журнал


class SignatureRecipient(BaseModel):
    address: str
    selected: SignatureSet


class SignaturePreview(BaseModel):
    selected: SignatureSet | None  # с чем уйдёт письмо; null — у получателей наборы разные
    by_rule: SignatureSet  # что дало бы правило «кому какой набор»
    by_address: list[SignatureRecipient]
    options: list[SignatureOption]


Address = Annotated[str, StringConstraints(max_length=254)]


class SignatureRevealIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: list[Address] = Field(min_length=1, max_length=20)
    language: Literal["ru", "uz", "en"] = "ru"
    executor_id: int | None = Field(default=None, ge=1)


class SignatureAbout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["lead", "inbound_mail", "outgoing_document"]
    id: str = Field(min_length=1, max_length=64, pattern=r"^[^@]+$")


class SignatureChoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: list[Address] = Field(min_length=1, max_length=20)
    signature_set: SignatureSet
    about: SignatureAbout
