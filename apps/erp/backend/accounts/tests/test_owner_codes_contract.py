"""RESP-OWNER-1: the codes an owner holds without a role are one list for ERP and the Platform
(`owner_erp` of `platform-capabilities.yaml`, from which the BFF builds the card)."""

from pathlib import Path

import yaml

from accounts.services.permissions import SUPERUSER_PERMISSIONS

# In the test container the contracts are mounted at /packages/contracts; on the host they sit next to apps/.
_ROOTS = [Path("/packages/contracts"), *(p / "packages/contracts" for p in Path(__file__).resolve().parents)]


def test_the_owner_codes_are_those_of_the_contract():
    source = next(root for root in _ROOTS if root.is_dir()) / "platform-capabilities.yaml"
    listed = yaml.safe_load(source.read_text(encoding="utf-8"))["owner_erp"]
    assert sorted(SUPERUSER_PERMISSIONS) == sorted(listed)
