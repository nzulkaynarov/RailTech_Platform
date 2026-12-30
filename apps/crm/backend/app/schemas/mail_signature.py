"""The line «Подпись» under «Отправить» (SIG-3): what a letter will carry and the switch."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

SignatureSet = Literal["company", "direct"]

#: An address of a recipient as it may be stored: one `@`, a dot in the domain, no spaces.
Recipient = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]


class SignatureOption(BaseModel):
    signature_set: SignatureSet
    name: str = Field(description="Первая строка подписи (имя); пусто — строки имени нет")
    lines: list[str] = Field(description="Остальные строки подписи, как в тексте письма")
    hidden: bool = Field(
        default=False,
        description="Строки несут телефон или почту другого сотрудника: открываются выбором",
    )


class SignatureRecipient(BaseModel):
    address: str
    selected: SignatureSet


class SignaturePreview(BaseModel):
    selected: SignatureSet | None = Field(
        description="Набор, с которым уйдёт письмо; null — у получателей наборы разные"
    )
    by_rule: SignatureSet = Field(description="Набор по правилу «кому какой набор»")
    by_address: list[SignatureRecipient] = Field(description="Набор письма каждому адресу")
    options: list[SignatureOption]


class SignatureRevealIn(BaseModel):
    to: list[Annotated[str, StringConstraints(max_length=254)]] = Field(min_length=1, max_length=20)
    language: Literal["ru", "uz", "en"] = "ru"
    executor_id: int | None = Field(default=None, ge=1)


class SignatureAbout(BaseModel):
    """What the letter is about, for the journal: never an address."""

    kind: Literal["lead", "inbound_mail", "outgoing_document"]
    id: str = Field(min_length=1, max_length=64, pattern=r"^[^@]+$")


class SignatureChoiceIn(BaseModel):
    to: list[Recipient] = Field(
        min_length=1, max_length=20, description="Адреса получателей письма"
    )
    signature_set: SignatureSet
    about: SignatureAbout
