"""SIG-2: shared vectors of the signature block; the settings page previews with the same ones."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.mail_signature import Blank, Staff, signature

DATA = json.loads(
    Path(__file__)
    .parents[6]
    .joinpath("packages/contracts/mail-signature/preview-vectors.json")
    .read_text(encoding="utf-8")
)


@pytest.mark.parametrize("vector", DATA["vectors"], ids=[v["id"] for v in DATA["vectors"]])
def test_signature_matches_the_shared_vector(vector: dict[str, Any]) -> None:
    staff = Staff(**DATA[vector["staff"]])
    blank = Blank(**DATA["blank"])
    # the set only picks the default rows; here the rows are given, so any set will do
    signed = signature(
        "direct", vector["lang"], staff, blank, DATA["cabinet_url"], rows=vector["rows"]
    )
    lines = signed.text.splitlines()
    assert lines[1:] == vector["lines"]
