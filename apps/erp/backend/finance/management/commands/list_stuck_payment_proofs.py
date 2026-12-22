"""PAY-LINK-1: invoices where a payment was recorded past a waiting payment proof. Read-only.

Prints one line per invoice that has a `PENDING` proof received before a payment that confirmed no proof. It changes
nothing: what to do with each of them is the accountant's decision.
"""

from django.core.management.base import BaseCommand
from django.db.models import Exists, OuterRef
from finance.models import Payment, PaymentConfirmation


class Command(BaseCommand):
    help = "List invoices with a pending payment proof older than a payment recorded without a proof (read-only)."

    def handle(self, *args, **options):
        passed_by = Payment.objects.filter(
            invoice_id=OuterRef("invoice_id"), confirmation__isnull=True, created_at__gt=OuterRef("received_at")
        )
        proofs = (
            PaymentConfirmation.objects.filter(Exists(passed_by), status=PaymentConfirmation.Status.PENDING)
            .select_related("invoice", "invoice__status")
            .order_by("invoice_id", "pk")
        )
        stuck: dict[int, list[PaymentConfirmation]] = {}
        for proof in proofs:
            stuck.setdefault(proof.invoice_id, []).append(proof)
        for invoice_id, waiting in stuck.items():
            invoice = waiting[0].invoice
            payments = Payment.objects.filter(
                invoice_id=invoice_id, confirmation__isnull=True, created_at__gt=waiting[0].received_at
            ).order_by("pk")
            self.stdout.write(
                f"invoice id={invoice_id} number={invoice.number} status={invoice.status_code} "
                f"total={invoice.total_incl_vat} paid={invoice.amount_paid} "
                f"proofs={','.join(str(proof.pk) for proof in waiting)} "
                f"payments={','.join(str(payment.pk) for payment in payments)}"
            )
        self.stdout.write(f"total: {len(stuck)}")
