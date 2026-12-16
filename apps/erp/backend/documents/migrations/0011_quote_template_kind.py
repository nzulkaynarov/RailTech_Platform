"""TEMPLATES-QUOTE-KIND (решение владельца 2026-12-14): вид шаблона «КП» в центральной службе шаблонов.

Схема: у шаблона появляются параметры вида (`params`). Данные: вид QUOTE; платформенный образец сопроводительного текста на
трёх языках (узбекский — латиница нового алфавита); у компаний, чей профиль документов хранил свой текст или выключал
сопроводительный текст, — свой шаблон вида с тем же текстом и параметром `show_cover`. Старые поля профиля снимает
миграция `parties` следом (после копирования данных)."""

import html
import re

from django.db import migrations, models

#: Вводный текст КП по умолчанию, ровно как был в коде: абзацы — строки; подстановки {{seller}}, {{request}}.
SAMPLE_TEXT = {
    "ru": (
        "{{seller}} благодарит Вас за проявленный интерес к нашей продукции и услугам.\n"
        "В ответ на Ваш запрос{{request}} предлагаем следующие позиции:"
    ),
    "uz": (
        "{{seller}} mahsulot va xizmatlarimizga bildirgan qiziqişingiz uçun Sizga minnatdorçilik bildiradi.\n"
        "Sizning sörovingiz{{request}} böyiça quyidagi pozitsiyalarni taklif etamiz:"
    ),
    "en": (
        "{{seller}} thanks you for your interest in our products and services.\n"
        "In response to your inquiry{{request}}, we offer the following items:"
    ),
}
SAMPLE_NAME = "Сопроводительный текст КП"


def _paragraphs(text: str) -> str:
    return "".join(f"<p>{html.escape(line.strip(), quote=False)}</p>" for line in text.splitlines() if line.strip())


def forward(apps, schema_editor):
    Kind = apps.get_model("documents", "DocumentTemplateKind")
    Template = apps.get_model("documents", "DocumentTemplate")
    Profile = apps.get_model("parties", "CompanyDocumentProfile")

    kind, _ = Kind.objects.get_or_create(code="QUOTE", defaults={"name": "КП", "sort_order": 60, "is_active": True})
    if not Template.objects.filter(company__isnull=True, is_sample=True, kind=kind).exists():
        Template.objects.create(
            company=None,
            name=SAMPLE_NAME,
            kind=kind,
            is_sample=True,
            is_active=True,
            body_html=_paragraphs(SAMPLE_TEXT["ru"]),
            body_html_uz=_paragraphs(SAMPLE_TEXT["uz"]),
            body_html_en=_paragraphs(SAMPLE_TEXT["en"]),
            placeholders_used=["seller", "request"],
            params={},
        )
    for profile in Profile.objects.all().iterator():
        text = (profile.cover_letter_text or "").strip()
        if not text and profile.show_cover_letter:
            continue  # включено без своего текста — печатается образец платформы, шаблон не нужен
        if Template.objects.filter(company_id=profile.company_id, kind=kind).exists():
            continue
        Template.objects.create(
            company_id=profile.company_id,
            name=SAMPLE_NAME,
            kind=kind,
            is_active=True,
            body_html=_paragraphs(text),
            params={"show_cover": bool(profile.show_cover_letter)},
        )
    # отложенные проверки ключей — сейчас, иначе следующий ALTER TABLE этой же транзакции упрётся в «pending trigger events»
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def _plain(body: str) -> str:
    """HTML тела шаблона → строки текста (абзац — строка), как печатал бы лист."""
    text = re.sub(r"</(?:p|div|li|h[1-6])\s*>|<br\s*/?>", "\n", body or "", flags=re.IGNORECASE)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def backward(apps, schema_editor):
    """Откат: текст (ru) и переключатель шаблона вида «КП» возвращаются в профиль документов компании, затем вид и его
    шаблоны удаляются. Поля профиля к этому моменту уже вернулись в состояние (parties 0053 откатывается раньше)."""
    Kind = apps.get_model("documents", "DocumentTemplateKind")
    Template = apps.get_model("documents", "DocumentTemplate")
    Profile = apps.get_model("parties", "CompanyDocumentProfile")
    for template in Template.objects.filter(kind__code="QUOTE", company__isnull=False).iterator():
        text = _plain(template.body_html)
        show = (template.params or {}).get("show_cover", True)
        Profile.objects.filter(company_id=template.company_id).update(
            cover_letter_text=text if isinstance(text, str) else "", show_cover_letter=bool(show)
        )
    Template.objects.filter(kind__code="QUOTE").delete()
    Kind.objects.filter(code="QUOTE").delete()
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # затем идёт ALTER TABLE (снятие `params`)


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0010_set01_registry_numbering"),
        ("parties", "0052_person_pty16"),
    ]

    operations = [
        migrations.AddField(
            model_name="documenttemplate",
            name="params",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="Включения листа документа этого вида; пусто — значения по умолчанию вида.",
                verbose_name="Параметры вида",
            ),
        ),
        migrations.RunPython(forward, backward),
    ]
