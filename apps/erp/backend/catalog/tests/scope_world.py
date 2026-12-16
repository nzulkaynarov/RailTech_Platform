"""Мир для тестов области каталога (ACCESS-CATALOG-SCOPE): менеджер с `catalog.own_only` и тот же человек без него.

Карточки: «своя» (автор — менеджер), «назначенного поставщика» (`source_supplier`), «партнёра» (`owner_company`),
«чужая» (автор другой сотрудник, поставщик не назначен) и «без автора» (заведена до учёта происхождения).
"""

from __future__ import annotations

from parties.models import Company, CompanyRelationship, RelationshipRole, RelationshipStatus

from catalog.models import Product
from catalog.tests.desk_world import STOCK_FULL, build_world, client_for, make_staff
from core import provenance

READ = ["deal.read", "catalog.read"]
CALC = ["deal.manage", "quote.build", "quote.edit_pricing"]
COST = ["quote.view_cost_margin"]
OWN_ONLY = "catalog.own_only"


def _card(world, name: str, *, author, **extra) -> Product:
    product = Product(name=name, domain_type=world["cable"].domain_type, uom=world["unit"], **extra)
    provenance.create_prepared(product, origin=provenance.Origin.manual(), author=provenance.Author.employee(author))
    return product


def build_scope_world() -> dict:
    world = build_world()
    own = world["own"]
    permissions = READ + STOCK_FULL + CALC + COST
    limited = make_staff(own, "manager", permissions + [OWN_ONLY], label="limited")
    whole = make_staff(own, "manager", permissions, label="whole")
    colleague = world["users"]["director"]
    assigned = Company.objects.create(name="Назначенный поставщик", inn="300000555")
    partner = Company.objects.create(name="Поставщик-партнёр", inn="300000556")
    unassigned = Company.objects.create(name="Чужой поставщик", inn="300000557")
    for company, responsible in ((assigned, limited), (partner, limited), (unassigned, colleague)):
        CompanyRelationship.objects.create(
            company=company, role=RelationshipRole.PARTNER, status=RelationshipStatus.ACTIVE, responsible=responsible
        )
    cards = {
        "own": _card(world, "Своя карточка менеджера", author=limited, owner_company=own),
        "assigned": _card(
            world, "Карточка назначенного", author=colleague, owner_company=own, source_supplier=assigned
        ),
        "partner": _card(world, "Карточка партнёра", author=colleague, owner_company=partner),
        "foreign": _card(world, "Чужая карточка", author=colleague, owner_company=own, source_supplier=unassigned),
        "colleague": _card(world, "Карточка коллеги", author=colleague, owner_company=own),
    }
    world.update(
        limited=limited,
        whole=whole,
        limited_client=client_for(limited),
        whole_client=client_for(whole),
        scope_cards=cards,
        assigned_supplier=assigned,
        partner_supplier=partner,
        unassigned_supplier=unassigned,
    )
    return world
