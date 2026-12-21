"""SIG-1: the rule «which signature set for whom» - one function over the facts of a letter."""

import pytest
from pydantic import ValidationError

from app.domain.signature_sets import DEFAULT_RULES, LetterFacts, SigSet, case_of, pick_set
from app.schemas.settings_signature import MailSignatureSettings


@pytest.mark.parametrize(
    ("facts", "case", "expected"),
    [
        (LetterFacts(is_lead=True), "lead_plain", "company"),
        (LetterFacts(is_lead=True, lead_has_deal=True), "lead_active", "direct"),
        (LetterFacts(is_document=True), "document", "direct"),
        (LetterFacts(inbound_known=True), "inbound_known", "direct"),
        (LetterFacts(), "other", "company"),
    ],
)
def test_default_rules(facts: LetterFacts, case: str, expected: SigSet) -> None:
    assert case_of(facts) == case
    assert pick_set(facts) == expected


def test_a_manual_choice_overrides_the_rule() -> None:
    assert pick_set(LetterFacts(is_lead=True), manual="direct") == "direct"
    assert pick_set(LetterFacts(is_lead=True, lead_has_deal=True), manual="company") == "company"


def test_the_rule_is_data() -> None:
    rules = {**DEFAULT_RULES, "lead_plain": "direct"}
    assert pick_set(LetterFacts(is_lead=True), rules) == "direct"


def test_a_document_to_a_lead_is_a_document_not_a_plain_lead() -> None:
    assert case_of(LetterFacts(is_lead=True, is_document=True)) == "document"


def test_the_setting_has_every_case_and_the_other_one_cannot_be_removed() -> None:
    cfg = MailSignatureSettings()
    assert cfg.rule_map() == dict(DEFAULT_RULES)
    # a rule that is not sent keeps its default: «other» is never missing
    assert (
        MailSignatureSettings.model_validate({"rules": {"lead_plain": "direct"}}).rules.other
        == "company"
    )


def test_the_setting_refuses_an_unknown_row_or_set() -> None:
    with pytest.raises(ValidationError, match="company_rows"):
        MailSignatureSettings.model_validate({"company_rows": ["name", "fax"]})
    with pytest.raises(ValidationError, match="rules"):
        MailSignatureSettings.model_validate({"rules": {"other": "everyone"}})
    assert MailSignatureSettings.model_validate({"direct_rows": ["name", "name"]}).direct_rows == [
        "name"
    ]


@pytest.mark.parametrize("row", ["staff_phone", "staff_email"])
def test_the_face_of_the_company_refuses_personal_contacts(row: str) -> None:
    with pytest.raises(ValidationError, match="personal contacts"):
        MailSignatureSettings.model_validate({"company_rows": ["name", row]})
    # the direct contact is where the person's own lines belong
    assert row in MailSignatureSettings.model_validate({"direct_rows": ["name", row]}).direct_rows
