"""ЕД-6 (PR-1): `/api/v1/parties/organizations/` как источник поля выбора контрагента.

Строка списка несёт роли, страну и клиента CRM; `q` ставит точный ИНН первым, `role` поднимает компании с ролью, но
никого не скрывает; `limit` — до 20 строк. Люди организации — с почтой и должностью. Заведение — с ролью и 409 с `id`
уже существующей компании (поиск среди ВСЕХ компаний). Мир — `catalog.tests.desk_world`.
"""

import pytest
from integration.models import CrmClientMapping
from parties.models import (
    Company,
    CompanyRelationship,
    CompanyType,
    Contact,
    PartnerApplication,
    PartnerApplicationSource,
    PartnerApplicationStatus,
    PartnerKind,
)
from portal.desk import service_counterparty as counterparty

from catalog.models import Manufacturer
from catalog.tests.desk_world import build_world
from core.models import Country

pytestmark = pytest.mark.django_db

ORGS = "/api/v1/parties/organizations/"


@pytest.fixture
def world():
    world = build_world()
    uz = Country.objects.get_or_create(code="UZ", defaults={"name": "Узбекистан"})[0]
    client = Company.objects.create(name="ООО Клиент Юг", inn="500000555", country=uz)
    client.types.add(CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})[0])
    CrmClientMapping.objects.create(crm_client_id=42, company=client)
    Contact.objects.create(company=client, name="Анвар Клиентов", position="Главный инженер", email="a@yug.example.uz")
    Contact.objects.create(company=client, name="Бекзод Второй", is_primary=True, phone="+998901112233")
    maker = Company.objects.create(name="ООО Изготовитель", inn="500000666")
    maker.types.add(CompanyType.objects.get_or_create(code="MANUFACTURER", defaults={"name": "Изготовитель"})[0])
    Manufacturer.objects.create(name="PL", company=maker)
    partner = Company.objects.create(name="ООО Партнёр Восток", inn="500000777")
    CompanyRelationship.objects.create(company=partner, role="partner")
    bank = Company.objects.create(name="Банк Образец", inn="500000888")
    bank.types.add(CompanyType.objects.get_or_create(code="ORGANIZATION", defaults={"name": "Организация"})[0])
    # чужая компания: не клиент, не поставщик, без роли — в список выбора не входит, но ИНН занят
    stranger = Company.objects.create(name="ООО Чужой", inn="500000999")
    world.update(client_company=client, maker=maker, partner=partner, bank=bank, stranger=stranger)
    return world


def rows(response):
    assert response.status_code == 200, response.content
    return response.json()["results"]


def test_row_carries_roles_country_and_crm_client(world):
    by_name = {r["name"]: r for r in rows(world["clients"]["supply"].get(ORGS))}
    assert by_name["ООО Клиент Юг"]["roles"] == {
        "client": True,
        "supplier": False,
        "manufacturer": False,
        "partner": False,
        "organization": False,
    }
    assert (by_name["ООО Клиент Юг"]["country"], by_name["ООО Клиент Юг"]["crm_client_id"]) == ("Узбекистан", 42)
    assert by_name["ООО Изготовитель"]["roles"]["manufacturer"] is True
    assert by_name["ООО Изготовитель"]["country"] is None and by_name["ООО Изготовитель"]["crm_client_id"] is None
    assert by_name["ООО Партнёр Восток"]["roles"]["partner"] is True
    assert by_name["Банк Образец"]["roles"]["organization"] is True
    assert by_name[world["supplier"].name]["roles"]["supplier"] is True
    assert "ООО Чужой" not in by_name


def test_exact_inn_comes_first_not_alphabetical(world):
    # «300000555» входит в ИНН как часть у других компаний нет, поэтому заводим компанию, чей ИНН содержит искомый
    longer = Company.objects.create(name="Аа Компания", inn="5000005550")
    longer.types.add(CompanyType.objects.get_or_create(code="ORGANIZATION", defaults={"name": "Организация"})[0])
    found = [r["name"] for r in rows(world["clients"]["supply"].get(ORGS, {"q": "500000555"}))]
    assert found == ["ООО Клиент Юг", "Аа Компания"]


def test_role_raises_matching_rows_but_hides_nobody(world):
    client = world["clients"]["supply"]
    plain = [r["name"] for r in rows(client.get(ORGS))]
    raised = [r["name"] for r in rows(client.get(ORGS, {"role": "manufacturer"}))]
    assert raised[0] == "ООО Изготовитель"
    assert sorted(raised) == sorted(plain)  # те же строки, другой порядок
    assert raised[1:] == [name for name in plain if name != "ООО Изготовитель"]
    by_client = [r["name"] for r in rows(client.get(ORGS, {"role": "client"}))]
    assert by_client[0] == "ООО Клиент Юг"
    assert [r["name"] for r in rows(client.get(ORGS, {"role": "нет-такой"}))] == plain


def test_only_partner_role_is_the_partners_tab_set(world):
    """PARTNER-PICK: `role=partner&only_role=1` — те же компании, что на вкладке «Контрагенты → Партнёры»: поставщики и
    изготовители каталога, которые не клиенты, и клиенты с ролью «партнёр». Организация-адресат без других ролей
    («Роль не указана»), кандидат с заявкой, не клиент и не поставщик, и клиент-поставщик без роли партнёра не входят.
    """
    client = world["clients"]["supply"]
    supplier = Company.objects.create(name="ООО Поставщик Запад", inn="500000444")
    supplier.types.add(CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Поставщик"})[0])
    candidate = Company.objects.create(name="ООО Кандидат", inn="500000333")
    PartnerApplication.objects.create(
        company=candidate,
        kind=PartnerKind.SUPPLIER,
        status=PartnerApplicationStatus.SUBMITTED,
        source=PartnerApplicationSource.PUBLIC,
    )
    both = Company.objects.create(name="ООО Клиент и поставщик", inn="500000222")
    both.types.add(CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})[0])
    both.types.add(CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Поставщик"})[0])
    found = {r["name"] for r in rows(client.get(ORGS, {"role": "partner", "only_role": "1", "limit": 20}))}
    assert {"ООО Поставщик Запад", world["supplier"].name} <= found
    assert "ООО Клиент Юг" not in found
    assert "ООО Чужой" not in found
    # отрицательные случаи: этих компаний на вкладке «Партнёры» нет
    assert "Банк Образец" not in found  # адресат: «Роль не указана»
    assert "ООО Кандидат" not in found  # заявка рассматривается — только в «Заявках»
    assert "ООО Клиент и поставщик" not in found  # на вкладке он «Клиент»
    # поиск по названию — на сервере, в том же наборе
    named = [r["name"] for r in rows(client.get(ORGS, {"role": "partner", "only_role": "1", "q": "Запад"}))]
    assert named == ["ООО Поставщик Запад"]


def test_only_role_by_id_accepts_a_partner_and_refuses_the_rest(world):
    client = world["clients"]["supply"]
    base = {"role": "partner", "only_role": "1"}
    assert [r["id"] for r in rows(client.get(ORGS, {**base, "id": world["supplier"].pk}))] == [world["supplier"].pk]
    assert rows(client.get(ORGS, {**base, "id": world["client_company"].pk})) == []
    assert rows(client.get(ORGS, {**base, "id": world["bank"].pk})) == []  # адресат без ролей — «Роль не указана»


def test_limit_is_capped_at_twenty(world):
    for i in range(25):
        extra = Company.objects.create(name=f"Орг {i:02d}", inn=f"4000000{i:02d}")
        extra.types.add(CompanyType.objects.get_or_create(code="ORGANIZATION", defaults={"name": "Организация"})[0])
    client = world["clients"]["supply"]
    assert len(rows(client.get(ORGS, {"limit": 500}))) == 20
    assert len(rows(client.get(ORGS, {"limit": 3}))) == 3
    assert client.get(ORGS).json()["count"] > 20  # без limit — обычная постраничная выдача


def test_people_of_an_organization_with_email_and_position(world):
    client = world["clients"]["supply"]
    response = client.get(f"{ORGS}{world['client_company'].pk}/people/")
    assert response.status_code == 200, response.content
    people = response.json()["results"]
    assert [(p["name"], p["position"], p["email"], p["is_primary"]) for p in people] == [
        ("Бекзод Второй", None, None, True),
        ("Анвар Клиентов", "Главный инженер", "a@yug.example.uz", False),
    ]
    assert "phone" not in people[0]
    assert client.get(f"{ORGS}{world['stranger'].pk}/people/").status_code == 404


def test_create_conflict_carries_the_hidden_company_as_a_picker_row(world):
    """The twin has no role, so card, people and roles answer 404 — the refusal itself must carry its row."""
    manager = world["clients"]["manager"]
    stranger = world["stranger"]
    assert manager.get(f"{ORGS}{stranger.pk}/").status_code == 404
    taken = manager.post(ORGS, {"name": "Другое имя", "tin": stranger.inn}, format="json")
    assert taken.status_code == 409
    body = taken.json()
    assert (body["detail"], body["existing_id"]) == ("COMPANY_EXISTS", stranger.pk)
    assert body["existing"]["id"] == stranger.pk
    assert (body["existing"]["name"], body["existing"]["inn"]) == ("ООО Чужой", stranger.inn)
    assert not any(body["existing"]["roles"].values())
    same_name = manager.post(ORGS, {"name": "банк образец"}, format="json")
    assert (same_name.status_code, same_name.json()["existing_id"]) == (409, world["bank"].pk)
    assert same_name.json()["existing"]["roles"]["organization"] is True


def test_create_with_role(world):
    supply = world["clients"]["supply"]
    made = supply.post(ORGS, {"name": "ООО Новый Поставщик", "tin": "301000111", "role": "supplier"}, format="json")
    assert made.status_code == 201, made.content
    assert made.json()["roles"]["supplier"] is True and made.json()["roles"]["organization"] is False
    plain = supply.post(ORGS, {"name": "ООО Новый Адресат", "tin": "301000222"}, format="json")
    assert plain.json()["roles"]["organization"] is True and plain.json()["roles"]["supplier"] is False
    # новый поставщик сразу виден в списке выбора
    assert "ООО Новый Поставщик" in [r["name"] for r in rows(supply.get(ORGS, {"q": "301000111"}))]


def test_supplier_role_needs_supply_permission(world):
    manager = world["clients"]["manager"]  # права действий нет
    denied = manager.post(ORGS, {"name": "ООО Без Права", "tin": "301000333", "role": "supplier"}, format="json")
    assert (denied.status_code, denied.json()["detail"]) == (403, "ROLE_PERMISSION_REQUIRED")
    assert not Company.objects.filter(inn="301000333").exists()
    assert manager.post(ORGS, {"name": "ООО Адресат", "tin": "301000444"}, format="json").status_code == 201


def test_journal_entry_names_only_the_fact_not_an_unknown_source(world):
    from crm.models import ActivityLog

    supply = world["clients"]["supply"]
    for tin, role in (("301000555", None), ("301000556", "supplier")):
        body = {"name": f"ООО Журнал {tin}", "tin": tin, **({"role": role} if role else {})}
        made = supply.post(ORGS, body, format="json")
        assert made.status_code == 201, made.content
        entry = ActivityLog.objects.filter(entity_type="company", entity_id=made.json()["id"]).get()
        # the server cannot know the caller (letter, request form, brand): no source in the text
        assert "из письма" not in entry.action and "из поля" not in entry.action
        assert entry.action == ("Организация заведена" if role is None else "Контрагент заведён")


# ─── PARTNER-GUARD: подсказка «компания уже на пути партнёра» и поиск по почте ──────────────────────────────────────


def _application(company):
    return PartnerApplication.objects.create(
        source=PartnerApplicationSource.LETTER,
        company=company,
        company_name=company.name,
        inn=company.inn,
        contact_name="Контакт",
        email="boss@candidate.example.uz",
        kind=PartnerKind.SUPPLIER,
        categories_description="Крепёж",
        status=PartnerApplicationStatus.SUBMITTED,
    )


def test_partner_hint_is_application_partner_supplier_or_nothing(world):
    candidate = Company.objects.create(name="ООО Кандидат", inn="500001111")
    _application(candidate)
    by_name = {r["name"]: r["partner_hint"] for r in rows(world["clients"]["supply"].get(ORGS))}

    assert by_name["ООО Кандидат"] == "application"
    assert by_name["ООО Партнёр Восток"] == "partner"
    assert by_name[world["supplier"].name] == "supplier"
    assert by_name["ООО Клиент Юг"] is None
    assert by_name["Банк Образец"] is None


def _open_unlinked(path, **extra):
    """Заявка так, как её заводят реальные пути: компании у неё нет."""
    from portal.desk import service_partner_applications as apps

    body = {
        "source_ref": "IN-2026-0001",
        "company_name": "ООО Кандидат",
        "inn": "500001111",
        "kind": "supplier",
        "categories_description": "Крепёж",
        "contact_name": "Лю Бо",
        "email": "boss@candidate.example.uz",
        **extra,
    }
    if path == "letter":
        app = apps.create_from_letter(body, None)
        return PartnerApplication.objects.get(pk=app["id"])
    if path == "lead":
        return apps.create_from_lead(body)[0]
    return PartnerApplication.objects.create(
        source=PartnerApplicationSource.PUBLIC,
        company_name=body["company_name"],
        inn=body["inn"],
        kind=body["kind"],
        categories_description=body["categories_description"],
        contact_name=body["contact_name"],
        email=body["email"],
        consent=True,
        status=PartnerApplicationStatus.SUBMITTED,
    )


@pytest.mark.parametrize("path", ["letter", "lead", "site"])
def test_application_without_company_marks_the_company_with_the_same_inn_or_mail(world, path):
    """Реальные пути (письмо, лид, сайт) заводят заявку с `company=None`: подсказка идёт по ИНН, почте и названию."""
    app = _open_unlinked(path)
    assert app.company_id is None
    by_inn = Company.objects.create(name="Кандидат под другим именем", inn="500001111")
    by_mail = Company.objects.create(name="ООО Почтовый", inn="500002222", email="Boss@Candidate.example.uz")
    by_person = Company.objects.create(name="ООО Человек", inn="500003333")
    Contact.objects.create(company=by_person, name="Лю Бо", email="BOSS@candidate.example.uz")
    by_name = Company.objects.create(name="ооо  кандидат", inn="500004444")
    other = Company.objects.create(name="ООО Посторонний", inn="500005555", email="other@example.uz")

    hints = counterparty.partner_hints_for([c.pk for c in (by_inn, by_mail, by_person, by_name, other)])

    assert [hints[c.pk] for c in (by_inn, by_mail, by_person, by_name)] == ["application"] * 4
    assert hints[other.pk] is None


def test_closed_application_without_company_gives_no_hint(world):
    app = _open_unlinked("letter")
    app.status = PartnerApplicationStatus.REJECTED
    app.save()
    company = Company.objects.create(name="ООО Кандидат", inn="500001111")

    assert counterparty.partner_hints_for([company.pk]) == {company.pk: None}
    assert counterparty.partner_hint_by_identity(email="boss@candidate.example.uz") is None


@pytest.mark.parametrize("path", ["letter", "lead", "site"])
def test_hint_by_identity_finds_the_application_even_when_no_company_exists(world, path):
    _open_unlinked(path)
    hint = world["clients"]["supply"].get

    assert hint(ORGS + "partner-hint/", {"email": "BOSS@candidate.example.uz"}).json() == {
        "partner_hint": "application"
    }
    assert hint(ORGS + "partner-hint/", {"inn": "500001111"}).json() == {"partner_hint": "application"}
    assert hint(ORGS + "partner-hint/", {"name": "ооо кандидат"}).json() == {"partner_hint": "application"}
    assert hint(ORGS + "partner-hint/", {"email": "nobody@candidate.example.uz"}).json() == {"partner_hint": None}
    assert hint(ORGS + "partner-hint/").json() == {"partner_hint": None}


def test_hint_by_identity_through_the_company_mail_and_its_person(world):
    candidate = Company.objects.create(name="ООО Кандидат", inn="500001111", email="Office@candidate.example.uz")
    Contact.objects.create(company=candidate, name="Лю Бо", email="boss@candidate.example.uz")
    _application(candidate)
    get = world["clients"]["supply"].get

    for email in ("BOSS@candidate.example.uz", "office@candidate.example.uz"):
        assert get(ORGS + "partner-hint/", {"email": email}).json() == {"partner_hint": "application"}
    assert get(ORGS + "partner-hint/", {"email": "nobody@candidate.example.uz"}).json() == {"partner_hint": None}


def test_hint_by_identity_partner_beats_supplier_and_plain_client_is_none(world):
    get = world["clients"]["supply"].get

    assert get(ORGS + "partner-hint/", {"inn": "500000777"}).json() == {"partner_hint": "partner"}
    assert get(ORGS + "partner-hint/", {"inn": "500000555"}).json() == {"partner_hint": None}
