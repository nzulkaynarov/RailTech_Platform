"""Signature of a letter as a setting (SIG-1): the lines of each set and the rule «who gets which».

Stored in the `settings` table under the key `mail_signature`; nothing is typed into a letter by
hand. The defaults are the decision of 2026-12-21 (`domain/signature_sets.py`).
"""

from pydantic import Field, field_validator

from app.domain.signature_sets import DEFAULT_ROWS, DEFAULT_RULES, Row, SigSet
from app.schemas.settings_base import StrictModel

PERSONAL_ROWS: frozenset[Row] = frozenset({"staff_phone", "staff_email"})


def _rows(rows: tuple[Row, ...]) -> list[Row]:
    return list(rows)


class MailSignatureRules(StrictModel):
    """Which set goes to which kind of letter. Every case is always present (`other` included)."""

    lead_plain: SigSet = Field(
        default=DEFAULT_RULES["lead_plain"], description="Лид без заявки и сделки"
    )
    lead_active: SigSet = Field(
        default=DEFAULT_RULES["lead_active"], description="Лид (клиент) с заявкой или сделкой"
    )
    document: SigSet = Field(
        default=DEFAULT_RULES["document"], description="Письмо с документом клиенту"
    )
    inbound_known: SigSet = Field(
        default=DEFAULT_RULES["inbound_known"],
        description="Ответ на входящее письмо контрагента из базы",
    )
    other: SigSet = Field(
        default=DEFAULT_RULES["other"], description="Остальные письма; правило нельзя удалить"
    )


class MailSignatureSettings(StrictModel):
    company_rows: list[Row] = Field(
        default_factory=lambda: _rows(DEFAULT_ROWS["company"]),
        description="Строки набора «Лицо компании», которые печатаются",
    )
    direct_rows: list[Row] = Field(
        default_factory=lambda: _rows(DEFAULT_ROWS["direct"]),
        description="Строки набора «Прямой контакт», которые печатаются",
    )
    rules: MailSignatureRules = Field(default_factory=MailSignatureRules)

    @field_validator("company_rows", "direct_rows")
    @classmethod
    def _unique(cls, rows: list[Row]) -> list[Row]:
        return list(dict.fromkeys(rows))

    @field_validator("company_rows")
    @classmethod
    def _no_personal_contacts(cls, rows: list[Row]) -> list[Row]:
        """The face of the company never carries the phone or the mail of a person."""
        personal = [row for row in rows if row in PERSONAL_ROWS]
        if personal:
            raise ValueError(f"company_rows cannot contain personal contacts: {personal}")
        return rows

    def rows_of(self, sig_set: SigSet) -> list[Row]:
        return self.company_rows if sig_set == "company" else self.direct_rows

    def rule_map(self) -> dict[str, SigSet]:
        return self.rules.model_dump()
