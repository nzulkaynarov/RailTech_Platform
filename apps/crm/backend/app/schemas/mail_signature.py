"""The line «Подпись» under «Отправить» (SIG-3): what a letter will carry and the switch."""

from typing import Literal

from pydantic import BaseModel, Field

SignatureSet = Literal["company", "direct"]


class SignatureOption(BaseModel):
    signature_set: SignatureSet
    name: str = Field(description="Первая строка подписи (имя); пусто — строки имени нет")
    lines: list[str] = Field(description="Остальные строки подписи, как в тексте письма")


class SignaturePreview(BaseModel):
    selected: SignatureSet = Field(description="Набор, с которым уйдёт письмо сейчас")
    by_rule: SignatureSet = Field(description="Набор по правилу «кому какой набор»")
    options: list[SignatureOption]


class SignatureChoiceIn(BaseModel):
    to: list[str] = Field(min_length=1, max_length=20, description="Адреса получателей письма")
    signature_set: SignatureSet
