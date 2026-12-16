"""Миграции documents/0011 + parties/0053 на данных (TEMPLATES-QUOTE-KIND): текст КП из профиля уходит в шаблон вида «КП»,
а при откате возвращается в профиль. Выкладка безопасна: колонки профиля остаются в базе (без NOT NULL), поэтому новый
код создаёт профили без них, а старый код после отката контейнеров читает и пишет те же колонки."""

from __future__ import annotations

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

pytestmark = pytest.mark.django_db

BEFORE = [("documents", "0010_set01_registry_numbering"), ("parties", "0052_person_pty16")]
AFTER = [("documents", "0011_quote_template_kind"), ("parties", "0053_drop_cover_letter_profile")]
TABLE = "parties_companydocumentprofile"


def _migrate(targets):
    connection.cursor().execute("SET CONSTRAINTS ALL IMMEDIATE")
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


def _company(apps, name, inn):
    return apps.get_model("parties", "Company").objects.create(name=name, inn=inn).pk


def _raw_profile(company_id):
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT cover_letter_text, show_cover_letter FROM {TABLE} WHERE company_id = %s", [company_id])
        return cursor.fetchone()


def test_text_moves_to_the_template_and_returns_to_the_profile_on_rollback():
    old = _migrate(BEFORE)
    Profile = old.get_model("parties", "CompanyDocumentProfile")
    own = _company(old, "Со своим текстом", "300200101")
    off = _company(old, "Выключено", "300200102")
    plain = _company(old, "По умолчанию", "300200103")
    Profile.objects.create(
        company_id=own, cover_letter_text="Первая строка\nВторая <b>строка</b>", show_cover_letter=True
    )
    Profile.objects.create(company_id=off, cover_letter_text="", show_cover_letter=False)
    Profile.objects.create(company_id=plain, cover_letter_text="", show_cover_letter=True)

    new = _migrate(AFTER)
    Template = new.get_model("documents", "DocumentTemplate")
    templates = {t.company_id: t for t in Template.objects.filter(kind__code="QUOTE", company__isnull=False)}
    assert set(templates) == {own, off}  # включено без своего текста — образец платформы, шаблон не нужен
    assert "Первая строка" in templates[own].body_html and templates[own].params == {"show_cover": True}
    assert templates[off].params == {"show_cover": False}
    assert Template.objects.filter(kind__code="QUOTE", company__isnull=True, is_sample=True).count() == 1

    # безопасность выкладки: колонки на месте со старыми значениями, новый код создаёт профиль без них
    assert _raw_profile(own)[1] is True and "Первая строка" in _raw_profile(own)[0]
    fresh = _company(new, "Новая", "300200104")
    new.get_model("parties", "CompanyDocumentProfile").objects.create(company_id=fresh)
    assert _raw_profile(fresh) == (None, None)

    back = _migrate(BEFORE)
    Profile = back.get_model("parties", "CompanyDocumentProfile")
    row = Profile.objects.get(company_id=own)
    assert row.cover_letter_text == "Первая строка\nВторая <b>строка</b>" and row.show_cover_letter is True
    assert Profile.objects.get(company_id=off).show_cover_letter is False
    assert Profile.objects.get(company_id=plain).show_cover_letter is True
    created_by_new_code = Profile.objects.get(company_id=fresh)
    assert created_by_new_code.cover_letter_text == "" and created_by_new_code.show_cover_letter is False
    assert not back.get_model("documents", "DocumentTemplate").objects.filter(kind__code="QUOTE").exists()

    _migrate(AFTER)  # снова вперёд: данные не теряются
    assert _raw_profile(own)[1] is True
