"""PTY-16: ключ человека в CRM = ключ человека в ERP (общий файл входов
`packages/contracts/data-model/person-key-cases.json`)."""

import json
from pathlib import Path

from app.domain.person_keys import normalize_email, normalize_phone, person_key

CASES = json.loads(
    (
        Path(__file__).resolve().parents[5] / "packages/contracts/data-model/person-key-cases.json"
    ).read_text(encoding="utf-8")
)


def test_phone_follows_the_shared_cases() -> None:
    for raw, expected in CASES["phone_e164"].items():
        assert normalize_phone(raw) == expected, raw


def test_email_follows_the_shared_cases() -> None:
    for raw, expected in CASES["email"].items():
        assert normalize_email(raw) == expected, raw


def test_the_key_follows_the_shared_cases() -> None:
    for case in CASES["key"]:
        assert person_key(case["email"], case["phone"]) == tuple(case["key"]), case
