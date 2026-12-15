"""Строка расчёта (D2-1, SPEC-v3 §7.4; в docs/architecture/platform-bff.md §4 — «виза строки расчёта»).

Расчёт — черновик КП и его позиции (`QuoteItem`); здесь — то, чего у позиции КП нет: тип строки без карточки каталога,
вводные услуги (ставка бригады и дни — их заполняет гл. инженер) и виза строки по зоне. Зона строки — по типу позиции
(ADR-0012 п. 6): товар — `goods` (право `quote.visa_goods`), услуга — `services` (`quote.visa_services`). Виза
снимается любой правкой строки: она подтверждает именно эти цифры (паттерн «изменение документа сбрасывает
согласование», SAP B1 Approval Procedures). Новая версия КП (`duplicate_quote(carry_calc=True)`) переносит тип, вводные, базис цены и признаки ручного ввода,
а визы — нет: они собираются заново.
"""

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _


class CalcLineKind(models.TextChoices):
    """Тип строки без карточки каталога (у строки с карточкой тип берётся из каталога: услуга — `SERVICES`)."""

    GOODS = "goods", _("Товар")
    SERVICE = "service", _("Услуга")


class CalcPriceBasis(models.TextChoices):
    """Что человек ввёл в строке расчёта (D26G-5): от этого зависит, что пересчитывается при смене закупки."""

    CLIENT = "client", _("Цена клиенту")
    MARKUP = "markup", _("Наценка")
    MARGIN = "margin", _("От маржи")  # РАСЧ-3: цена = себестоимость / (1 − маржа), пересчитывается сама


class CalcLine(models.Model):
    item = models.OneToOneField(
        "sales.QuoteItem",
        on_delete=models.CASCADE,
        related_name="calc",
        verbose_name=_("Позиция КП"),
    )
    kind = models.CharField(
        max_length=8,
        choices=CalcLineKind.choices,
        default=CalcLineKind.GOODS,
        verbose_name=_("Тип строки"),
        help_text=_("Для строки без карточки каталога; у строки с карточкой тип задаёт каталог"),
    )
    crew_rate = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        verbose_name=_("Ставка бригады, сум/день"),
    )
    crew_days = models.DecimalField(
        max_digits=6,
        decimal_places=1,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        verbose_name=_("Дней работы бригады"),
    )
    visa_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Визировал"),
    )
    visa_by_name = models.CharField(max_length=255, blank=True, default="", verbose_name=_("Визировал (имя)"))
    visa_zone = models.CharField(max_length=16, blank=True, default="", verbose_name=_("Зона визы"))
    visa_item_version = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Версия строки при визе"),
        help_text=_("QuoteItem.version на момент визы: другая версия — строка менялась, виза не действует"),
    )
    visa_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Время визы"))
    price_basis = models.CharField(
        max_length=8,
        choices=CalcPriceBasis.choices,
        blank=True,
        default="",
        verbose_name=_("Что ввели: цену или наценку"),
        help_text=_(
            "client — введена цена клиенту (она источник истины, наценка производная); markup — введена наценка "
            "(цена считается из неё и округляется до сума); margin — цена от маржи (РАСЧ-3): себестоимость / (1 − маржа), "
            "округление вверх, пересчёт при любом изменении до отправки КП; пусто — цену ещё не задавали (прежний расчёт)"
        ),
    )
    margin_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        verbose_name=_("Маржа строки (%)"),
        help_text=_("РАСЧ-3: своя маржа строки «от маржи»; пусто — целевая маржа из настроек «Продажи»"),
    )
    catalog_hint = models.ForeignKey(
        "catalog.Product",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Похожая карточка каталога"),
        help_text=_(
            "СЦ-10: строка без карточки похожа на карточку каталога и ждёт решения человека; черновик не создаётся"
        ),
    )
    catalog_hint_dismissed = models.BooleanField(
        default=False,
        verbose_name=_("Решение по карточке принято"),
        help_text=_("Выбрали карточку или «Новая позиция»: подсказка больше не ставится"),
    )
    partner_priced = models.BooleanField(
        default=False,
        verbose_name=_("Закупка из цены партнёра"),
        help_text=_(
            "РАСЧ-1: закупка взята из цены партнёра; ручная правка снимает флаг, поставщик строки (offer) остаётся"
        ),
    )
    partner_chosen = models.BooleanField(
        default=False,
        verbose_name=_("Цену партнёра выбрал человек"),
        help_text=_(
            "ЦЕНА-ОТВЕТ: цену выбрали в «Другая цена» руками — новый ответ партнёра её не меняет; автовыбор флаг не ставит"
        ),
    )
    lead_manual = models.BooleanField(
        default=False,
        verbose_name=_("Срок строки ввёл человек"),
        help_text=_(
            "Срок вписали в строку руками — срок из ответа партнёра или другого предложения его не заменяет; пустой срок флаг снимает"
        ),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Строка расчёта")
        verbose_name_plural = _("Строки расчёта")

    def __str__(self):
        return f"Строка расчёта #{self.item_id}"
