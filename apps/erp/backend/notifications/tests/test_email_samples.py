"""WAY-2: the preview promises test data — every file letter has a sample that fills what the letter shows."""

from pathlib import Path

import pytest
from django.conf import settings

from notifications.services_email_templates import SAMPLE_CONTEXTS, preview_template

EMAILS = Path(settings.BASE_DIR) / "templates" / "emails"
KEYS = sorted(path.name.removesuffix("_subject.txt") for path in EMAILS.glob("*_subject.txt"))


def test_every_file_letter_has_its_own_sample():
    assert [key for key in KEYS if key not in SAMPLE_CONTEXTS] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "key, shown",
    [
        ("price_request", ["ООО «Поставщик»", "PR-0007", "Крепёж М12", "40 шт"]),
        ("supplier_order", ["ООО «Поставщик»", "ЗП-2026-031", "Крепёж М12", "12 500,00 UZS", "30.11.2026"]),
    ],
)
def test_supplier_letter_preview_shows_the_sample_values(key, shown):
    result = preview_template(key)
    letter = result["subject"] + result["text_body"]
    assert [value for value in shown if value not in letter] == []
