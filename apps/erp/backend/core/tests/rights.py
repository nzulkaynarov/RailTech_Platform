"""Test helper: a person who holds every right by a role, the way the platform owner does by his own sets (RESP-OWNER-1).

A bare superuser passes sections and settings only; a test whose actor acts on objects gives him a role too.
"""

from accounts.constants import GRANTING_PERMISSIONS
from accounts.models import Company, CompanyMember, CompanyRole, CompanyType, CustomUser, WorkspaceRole
from accounts.services.bank_accounts import set_uzs_account
from core.tenant import own_company_id


def grant_all_rights(user: CustomUser, company: Company | None = None, *, without: tuple[str, ...] = ()) -> CustomUser:
    """Make `user` a member of the own company (created when the test has none) with a role holding every right
    except `without` (a test about votes or assignments keeps its actor out of those circles)."""
    if company is None:
        company = Company.objects.filter(pk=own_company_id()).first()
    if company is None:
        company = Company.objects.create(name="Own Company", inn="309999999", legal_address="Demo City, Demo Street 1")
        set_uzs_account(company, "20208000900001234567", "00443")  # an issued invoice needs payable details
        company.types.add(CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier"})[0])
    role, _ = CompanyRole.objects.get_or_create(
        company=company,
        name="All rights" + "".join(f" -{code}" for code in without),
        defaults={"permissions": [code for code in GRANTING_PERMISSIONS if code not in without]},
    )
    member, _ = CompanyMember.objects.get_or_create(
        user=user,
        company=company,
        defaults={
            "role": WorkspaceRole.objects.get_or_create(code="MEMBER", defaults={"name": "MEMBER"})[0],
            "is_primary": True,
            "can_sell": True,
        },
    )
    member.company_roles.add(role)
    return user
