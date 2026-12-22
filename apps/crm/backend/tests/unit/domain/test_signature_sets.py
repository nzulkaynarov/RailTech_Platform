"""SIG-1: the rule «which signature set for whom» - one function over the facts of a letter."""

from collections.abc import Mapping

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
    # «other» is never missing: not sent - the built-in row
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


FACTS_OF_CASE = {
    "lead_plain": LetterFacts(is_lead=True),
    "lead_active": LetterFacts(is_lead=True, lead_has_deal=True),
    "document": LetterFacts(is_document=True),
    "inbound_known": LetterFacts(inbound_known=True),
    "other": LetterFacts(),
}


def _resolved(rules: Mapping[str, object]) -> dict[str, SigSet]:
    settings = MailSignatureSettings.model_validate({"rules": rules})
    return {str(case): value for case, value in settings.rule_map().items()}


@pytest.mark.parametrize("case", [c for c in FACTS_OF_CASE if c != "other"])
@pytest.mark.parametrize("other", ["company", "direct"])
@pytest.mark.parametrize("how", ["absent", "null"])
def test_a_case_that_is_not_named_follows_other(case: str, other: SigSet, how: str) -> None:
    """SIG-2: a deleted row is stored as «not named»; the letter takes the set of «all other»."""
    rules: dict[str, object] = {"other": other}
    if how == "null":
        rules[case] = None
    resolved = _resolved(rules)
    assert resolved[case] == other
    assert pick_set(FACTS_OF_CASE[case], resolved) == other  # type: ignore[arg-type]


def test_changing_other_moves_every_unnamed_case_and_not_the_named_ones() -> None:
    named = {"lead_active": "direct", "other": "company"}
    before = _resolved(named)
    after = _resolved({**named, "other": "direct"})
    assert before["lead_plain"] == before["document"] == before["inbound_known"] == "company"
    assert after["lead_plain"] == after["document"] == after["inbound_known"] == "direct"
    assert before["lead_active"] == after["lead_active"] == "direct"
    # the named row says «company» and stays so when «other» changes
    assert _resolved({"lead_active": "company", "other": "direct"})["lead_active"] == "company"


def test_a_brand_new_setting_names_the_four_rows_of_the_decision() -> None:
    cfg = MailSignatureSettings()
    assert cfg.rules.model_dump() == dict(DEFAULT_RULES)
    assert cfg.rule_map() == dict(DEFAULT_RULES)


def test_values_stored_with_every_case_explicit_stay_valid() -> None:
    stored = {**DEFAULT_RULES, "lead_plain": "direct", "document": "company"}
    cfg = MailSignatureSettings.model_validate({"rules": stored})
    assert cfg.rule_map() == stored
    assert cfg.rules.model_dump() == stored


def test_other_is_never_null() -> None:
    with pytest.raises(ValidationError):
        MailSignatureSettings.model_validate({"rules": {"other": None}})
