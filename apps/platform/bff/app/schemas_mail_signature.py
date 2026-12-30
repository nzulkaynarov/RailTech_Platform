"""Строка «Подпись» под «Отправить» (SIG-3): что получит адресат и переключатель набора.

Правило и сборка подписи — только в CRM; BFF и экран их не повторяют.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SignatureSet = Literal["company", "direct"]


class SignatureOption(BaseModel):
    signature_set: SignatureSet
    name: str  # первая строка подписи; пусто — строки имени нет
    lines: list[str]


class SignaturePreview(BaseModel):
    selected: SignatureSet  # с чем письмо уйдёт сейчас
    by_rule: SignatureSet  # что дало бы правило «кому какой набор»
    options: list[SignatureOption]


class SignatureChoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: list[str] = Field(min_length=1, max_length=20)
    signature_set: SignatureSet
