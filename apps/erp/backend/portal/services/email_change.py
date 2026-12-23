"""Смена e-mail контакта гасит всё, что ушло на прежний адрес (PTY-16, срез 3).

Ссылка входа, приглашение и код привязаны к контакту, а не к адресу: без гашения письмо на прежнем ящике открывало бы
кабинет после правки. Открытые сессии Кабинета этого контакта завершаются: человек входит заново по новому адресу.
"""

from __future__ import annotations

from django.db.models.signals import post_save
from django.utils import timezone


def _revoke_on_new_email(sender, instance, created, raw=False, **kwargs) -> None:
    before = getattr(instance, "_rt_person_before", None)  # значения до сохранения (`parties.persons`)
    if raw or created or not before:
        return
    old = (before.get("email") or "").strip().lower()
    if not old or old == (instance.email or "").strip().lower():
        return
    from portal.models import MagicLinkToken, PortalSession
    from sales.models import QuoteAcceptanceCode

    MagicLinkToken.objects.filter(contact=instance, used_at__isnull=True).update(used_at=timezone.now())
    QuoteAcceptanceCode.objects.filter(contact=instance, consumed_at__isnull=True).delete()
    PortalSession.objects.filter(contact=instance).delete()


def connect() -> None:
    from parties.models import Contact

    post_save.connect(_revoke_on_new_email, sender=Contact, dispatch_uid="rt_contact_email_revoke")
