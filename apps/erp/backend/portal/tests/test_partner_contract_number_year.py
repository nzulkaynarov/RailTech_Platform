"""COMPANY-DAY-1: the year of a partner contract number is the company's year, not the UTC one."""

from datetime import datetime
from datetime import timezone as tz
from unittest import mock

import pytest
from portal.services.partner_contract import generate_partner_contract_number

pytestmark = pytest.mark.django_db


def test_a_contract_made_in_the_new_year_night_has_the_new_year():
    night = datetime(2026, 12, 31, 20, 0, tzinfo=tz.utc)  # 01:00 of 01.01.2027 in Tashkent
    with mock.patch("django.utils.timezone.now", return_value=night):
        number = generate_partner_contract_number(7)
    assert "2027" in number and "2026" not in number
