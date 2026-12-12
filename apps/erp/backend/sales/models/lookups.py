from django.db import models
from django.utils.translation import gettext_lazy as _

from core.models import AbstractLookup
from core.models.master_data import LocalizedNames


class DealStage(AbstractLookup):
    """
    Этапы воронки сделки.
    Seed: DRAFT, KYC_PENDING, CALCULATING, QUOTE_SENT, CONTRACT_SIGNED, CLOSED_WON, CLOSED_LOST
    """

    class Meta(AbstractLookup.Meta):
        verbose_name = _("Этап сделки")
        verbose_name_plural = _("Справочник: Этапы сделок")


class QuoteStatus(AbstractLookup):
    """
    Статусы коммерческих предложений.
    Seed: DRAFT, SENT, APPROVED, REJECTED, EXPIRED
    """

    class Meta(AbstractLookup.Meta):
        verbose_name = _("Статус КП")
        verbose_name_plural = _("Справочник: Статусы КП")


class ContractStatus(AbstractLookup):
    """Статусы контракта. Seed: DRAFT, PENDING_CLIENT, PENDING_MANAGER, SIGNED, CANCELLED."""

    class Meta(AbstractLookup.Meta):
        verbose_name = _("Статус контракта")
        verbose_name_plural = _("Справочник: Статусы контрактов")


class FulfillmentStatus(AbstractLookup):
    """Статусы исполнения/отгрузки. Seed: PENDING, SHIPPED, IN_TRANSIT, DELIVERED, ACCEPTED, DISPUTED."""

    class Meta(AbstractLookup.Meta):
        verbose_name = _("Статус исполнения")
        verbose_name_plural = _("Справочник: Статусы исполнения")


class ChargeType(AbstractLookup):
    """
    Справочник статей расхода уровня КП (UBL 2.1 document-level cac:AllowanceCharge).
    Seed-минимум: FREIGHT, INSURANCE, CUSTOMS, CERTIFICATION, RENT, PAYROLL, COMMISSION, OTHER.
    """

    class Meta(AbstractLookup.Meta):
        verbose_name = _("Статья расхода")
        verbose_name_plural = _("Справочник: Статьи расхода КП")


__all__ = [
    "ChargeType",
    "ContractStatus",
    "DealStage",
    "FulfillmentStatus",
    "QuoteStatus",
]


class DealCloseReason(LocalizedNames, AbstractLookup):
    """Причины закрытия заявки (ЛХ-2) и лида: один справочник как данные, правится в «Настройки · Справочники».

    Флаги — правила причины, а не код: `requires_comment` — без комментария не закрыть; `allowed_after_quote_sent` —
    причина допустима, когда КП уже у клиента; `hide_when_unsent` — заявка без отправленных клиенту документов
    скрывается из списков по умолчанию (запись и журнал остаются).
    """

    requires_comment = models.BooleanField(default=False, verbose_name=_("Нужен комментарий"))
    allowed_after_quote_sent = models.BooleanField(default=False, verbose_name=_("Допустима после отправки КП"))
    hide_when_unsent = models.BooleanField(
        default=False, verbose_name=_("Скрывать из списков, если клиенту ничего не отправлено")
    )

    preselect_after_client_rejection = models.BooleanField(
        default=False, verbose_name=_("Выбрана заранее после отказа клиента от КП")
    )

    # Где причина предлагается (DM-CLOSE-REASONS-1): один список на заявку и лид, применимость — данные.
    applies_to_request = models.BooleanField(default=True, verbose_name=_("Для заявки"))
    applies_to_lead = models.BooleanField(default=False, verbose_name=_("Для лида"))

    class Meta(AbstractLookup.Meta):
        verbose_name = _("Причина закрытия заявки")
        verbose_name_plural = _("Справочник: Причины закрытия заявок")
