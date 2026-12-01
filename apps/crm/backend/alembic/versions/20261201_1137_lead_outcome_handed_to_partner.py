"""Lead outcome «handed to a partner» (LEAD-CLOSE-2): `discarded_kind = 'handed_partner'`.

The lead is given to an existing partner company of the back office. The partner is kept as an
external reference only: `handed_partner_company_id` (ERP company id, no shared tables), a name
snapshot for the closed card and an optional short comment. The check constraint on
`discarded_kind` gains the new value. Downgrade puts handed leads back to `NULL` (they stay in the
`lost` stage, like the earlier partner outcome), restores the old constraint and drops the columns.

The outcome is neither a won nor a lost sale: `mv_daily_stats.lost` skips its stage transition
(`stage_transitions.reason = 'handed to a partner'`) like the one of the partner candidate
(revision 520841a91c2e). Both views are recreated with the same columns and unique indexes.

Revision ID: 06406b949719
Revises: 4136f4cac1b2
Create Date: 2026-12-01 11:37:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "06406b949719"
down_revision: str | Sequence[str] | None = "4136f4cac1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "ck_leads_discarded_kind"
_PARTNER = "handed over as a partner"
_HANDED = "handed to a partner"
_OLD = "discarded_kind IS NULL OR discarded_kind IN ('spam', 'test', 'duplicate', 'partner')"
_NEW = (
    "discarded_kind IS NULL OR "
    "discarded_kind IN ('spam', 'test', 'duplicate', 'partner', 'handed_partner')"
)

TZ = "Asia/Tashkent"
REAL = "lead_id NOT IN (SELECT id FROM leads WHERE source = 'sandbox')"


def _view(skipped: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{reason}'" for reason in skipped)
    not_lost_sale = f" AND coalesce(reason, '') NOT IN ({listed})"
    lead_where = "WHERE source <> 'sandbox'"
    by_lead = f"WHERE {REAL}"
    msg_where = f"AND conversation_id IN (SELECT id FROM conversations WHERE {REAL})"
    return f"""
CREATE MATERIALIZED VIEW mv_daily_stats AS
WITH days AS (
    SELECT generate_series(
        (now() AT TIME ZONE '{TZ}')::date - 179, (now() AT TIME ZONE '{TZ}')::date, interval '1 day'
    )::date AS day
),
leads_d AS (
    SELECT (created_at AT TIME ZONE '{TZ}')::date AS day, count(*) AS n FROM leads {lead_where}
    GROUP BY 1
),
esc_d AS (
    SELECT (created_at AT TIME ZONE '{TZ}')::date AS day,
           count(*) AS n,
           count(taken_at) AS taken,
           avg(extract(epoch FROM (taken_at - created_at)) / 60) AS take_min
    FROM escalations {by_lead} GROUP BY 1
),
won_d AS (
    SELECT (created_at AT TIME ZONE '{TZ}')::date AS day,
           count(*) FILTER (WHERE to_stage = 'won') AS won,
           count(*) FILTER (WHERE to_stage = 'lost'{not_lost_sale}) AS lost
    FROM stage_transitions {by_lead} GROUP BY 1
),
bot_d AS (
    SELECT (created_at AT TIME ZONE '{TZ}')::date AS day,
           count(*) FILTER (WHERE meta->>'action' = 'answer') AS answers,
           count(*) FILTER (WHERE meta->>'action' = 'fallback') AS fallbacks,
           coalesce(sum((meta->>'cost_usd')::double precision), 0) AS cost
    FROM messages WHERE role = 'bot' {msg_where} GROUP BY 1
),
qual_d AS (
    SELECT (created_at AT TIME ZONE '{TZ}')::date AS day, coalesce(sum(cost_usd), 0) AS cost
    FROM qualifier_runs {by_lead} GROUP BY 1
)
SELECT d.day,
       coalesce(l.n, 0)::int AS leads_created,
       coalesce(e.n, 0)::int AS escalations,
       coalesce(e.taken, 0)::int AS taken,
       coalesce(w.won, 0)::int AS won,
       coalesce(w.lost, 0)::int AS lost,
       coalesce(b.answers, 0)::int AS bot_answers,
       coalesce(b.fallbacks, 0)::int AS fallbacks,
       e.take_min AS avg_take_minutes,
       (coalesce(b.cost, 0) + coalesce(q.cost, 0))::double precision AS cost_usd,
       now() AS refreshed_at
FROM days d
LEFT JOIN leads_d l USING (day)
LEFT JOIN esc_d e USING (day)
LEFT JOIN won_d w USING (day)
LEFT JOIN bot_d b USING (day)
LEFT JOIN qual_d q USING (day)
"""


def _reasons() -> str:
    where = f"WHERE {REAL}"
    return f"""
CREATE MATERIALIZED VIEW mv_escalation_reasons AS
SELECT (created_at AT TIME ZONE '{TZ}')::date AS day, code, count(*)::int AS n
FROM escalations, unnest(reason_codes) AS code
{where}
GROUP BY 1, 2
"""


def _recreate(skipped: tuple[str, ...]) -> None:
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_escalation_reasons")
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_daily_stats")
    op.execute(_view(skipped))
    op.execute("CREATE UNIQUE INDEX uq_mv_daily_stats_day ON mv_daily_stats (day)")
    op.execute(_reasons())
    op.execute("CREATE UNIQUE INDEX uq_mv_escalation_reasons ON mv_escalation_reasons (day, code)")


def upgrade() -> None:
    op.add_column("leads", sa.Column("handed_partner_company_id", sa.BigInteger(), nullable=True))
    op.add_column("leads", sa.Column("handed_partner_name", sa.String(255), nullable=True))
    op.add_column("leads", sa.Column("handed_partner_comment", sa.String(500), nullable=True))
    op.drop_constraint(op.f(_CHECK), "leads", type_="check")
    op.create_check_constraint(op.f(_CHECK), "leads", _NEW)
    _recreate((_PARTNER, _HANDED))


def downgrade() -> None:
    op.execute("UPDATE leads SET discarded_kind = NULL WHERE discarded_kind = 'handed_partner'")
    op.drop_constraint(op.f(_CHECK), "leads", type_="check")
    op.create_check_constraint(op.f(_CHECK), "leads", _OLD)
    op.drop_column("leads", "handed_partner_comment")
    op.drop_column("leads", "handed_partner_name")
    op.drop_column("leads", "handed_partner_company_id")
    _recreate((_PARTNER,))
