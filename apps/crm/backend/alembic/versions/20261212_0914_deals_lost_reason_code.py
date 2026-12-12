"""Deal lost-reason code (DM-CLOSE-REASONS-1, expand and move).

* `deals.lost_reason_code` - the code of the value in the ERP close-reason
  dictionary (REF-08). The text column `deals.lost_reason` stays: it keeps the
  Russian label as written, and old rows that match no value stay text only.
* The move: a text that equals a label of a dictionary value (ru, uz or en;
  case and edge spaces ignored) gets that value's code. The label table below
  is copied from the ERP seeds (sales migration 0035 and 0023): the migration
  does not call ERP. Idempotent (only rows without a code are touched);
  downgrade drops the column, the text stays.
* The initial saved copy of the list (settings key `close_reasons_copy`, the format the service
  writes): the six lead values (five new ones and OTHER), put only if the row is absent, so the
  close window works before the first answer of ERP and with ERP down. Downgrade removes it.

Revision ID: c2916dfdbdac
Revises: 78ab48860411
Create Date: 2026-12-12 09:14:01.230510+00:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c2916dfdbdac"
down_revision: str | Sequence[str] | None = "78ab48860411"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# code -> (ru, uz, en); the first six are the ERP request reasons,
# the next five are the former CRM lead reasons
LABELS: dict[str, tuple[str, str, str]] = {
    "ERROR": ("Оформлена по ошибке", "Xato rasmiylaştirilgan", "Created by mistake"),
    "DUPLICATE": ("Дубль", "Dublikat", "Duplicate"),
    "TEST": ("Тест", "Test", "Test"),
    "CHANGED_MIND": ("Клиент передумал", "Mijoz fikrini özgartirdi", "Client changed their mind"),
    "NO_REPLY": ("Клиент не отвечает", "Mijoz javob bermayapti", "Client does not reply"),
    "OTHER": ("Другое — комментарий", "Boşqa — izoh", "Other — comment"),
    "PRICE": ("Дорого", "Qimmat", "Too expensive"),
    "COMPETITOR": ("Выбрали конкурента", "Raqobatçini tanladi", "Chose a competitor"),
    "NO_BUDGET": ("Нет бюджета", "Byudjet yöq", "No budget"),
    "NOT_RELEVANT": ("Не актуально", "Dolzarb emas", "Not relevant"),
    "NO_CONTACT": ("Не вышли на связь", "Aloqaga çiqmadi", "Could not be reached"),
}
# The former CRM list had the bare «Другое»; it is the ERP value OTHER (its label there is longer).
# "byudjet yoq" is the spelling before the new alphabet; both spellings are accepted.
ALIASES: dict[str, str] = {"другое": "OTHER", "byudjet yoq": "NO_BUDGET"}


def code_for(text: str | None) -> str | None:
    """Code of the dictionary value whose label equals `text`; None when nothing matches."""
    wanted = (text or "").strip().casefold()
    if not wanted:
        return None
    if wanted in ALIASES:
        return ALIASES[wanted]
    for code, labels in LABELS.items():
        if wanted in {label.casefold() for label in labels}:
            return code
    return None


COPY_KEY = "close_reasons_copy"
# (code, sort_order, applies_to_request, requires_comment): the lead values of the ERP dictionary
COPY_ITEMS = [
    ("PRICE", 51, False, False),
    ("COMPETITOR", 52, False, False),
    ("NO_BUDGET", 53, False, False),
    ("NOT_RELEVANT", 54, False, False),
    ("NO_CONTACT", 55, False, False),
    ("OTHER", 60, True, True),
]


def initial_copy() -> dict[str, object]:
    """Value of the settings row `close_reasons_copy` (the shape the service writes)."""
    items = []
    for code, order, for_request, needs_comment in COPY_ITEMS:
        ru, uz, en = LABELS[code]
        items.append(
            {
                "code": code,
                "name": {"ru": ru, "uz": uz, "en": en},
                "is_active": True,
                "applies_to_lead": True,
                "applies_to_request": for_request,
                "requires_comment": needs_comment,
                "sort_order": order,
            }
        )
    return {"saved_at": "2026-12-12T00:00:00+00:00", "items": items}


def upgrade() -> None:
    op.add_column("deals", sa.Column("lost_reason_code", sa.String(length=50), nullable=True))
    conn = op.get_bind()
    texts = conn.execute(
        sa.text(
            "SELECT DISTINCT lost_reason FROM deals "
            "WHERE lost_reason IS NOT NULL AND lost_reason_code IS NULL"
        )
    ).scalars()
    for text in list(texts):
        code = code_for(text)
        if code is not None:
            conn.execute(
                sa.text(
                    "UPDATE deals SET lost_reason_code = :code "
                    "WHERE lost_reason = :text AND lost_reason_code IS NULL"
                ),
                {"code": code, "text": text},
            )
    conn.execute(
        sa.text(
            "INSERT INTO settings (key, value) VALUES (:key, CAST(:value AS jsonb)) "
            "ON CONFLICT (key) DO NOTHING"
        ),
        {"key": COPY_KEY, "value": json.dumps(initial_copy(), ensure_ascii=False)},
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM settings WHERE key = :key").bindparams(key=COPY_KEY))
    op.drop_column("deals", "lost_reason_code")
