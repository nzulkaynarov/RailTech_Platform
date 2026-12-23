import { useTranslation } from "react-i18next";

import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { formatMismatchValues } from "../../../shared/lib/mismatchValues";
import { percentText } from "../../../shared/lib/numberInput";
import { positiveOrNull } from "../../../shared/lib/format";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { DataTable } from "../../../shared/ui/DataTable/DataTable";
import { LockIcon } from "../../../shared/ui/icons";
import { MoneyText } from "../../../shared/ui/MoneyText";
import { Restricted } from "../decision/Restricted";
import { ItemRefCell } from "../../ItemRefCell";

type QuoteLine = NonNullable<QuoteApprovalCard["lines"]>[number];

/** Состав КП из ERP: № · наименование · кол-во · цена · сумма · срок; итоги без НДС / НДС / с НДС (SPEC-v3 §7.3). */
export function QuoteLines({ quote }: { quote: QuoteApprovalCard }) {
  const { qty, dash } = useFormat();
  const { t } = useTranslation("quotes");
  const currency = quote.totals?.currency;
  const money = (value: string) => <MoneyText value={value} currency={currency} />;
  if (quote.lines === null) {
    return (
      <>
        <p className="pf-hint">{t("card.noLines")}</p>
        <SnapshotTotal quote={quote} />
      </>
    );
  }
  if (quote.lines.length === 0) return <p className="pf-hint">{t("card.emptyLines")}</p>;
  return (
    <>
      <DataTable<QuoteLine>
        tableId="eds.quote.lines"
        caption={t("card.lines")}
        scrollLabel={t("card.linesScroll")}
        className="pf-dec-table pf-dec-lines"
        rows={quote.lines}
        rowKey={(line) => String(line.position)}
        toolsTarget={null}
        flexMin={200}
        cards
        columns={[
          {
            id: "position",
            header: t("card.columns.position"),
            width: 56,
            cellClassName: "pf-num",
            cell: (line) => line.position,
          },
          {
            id: "name",
            header: t("card.columns.name"),
            width: null,
            lead: true,
            wrap: true,
            cell: (line) => (
              <>
                <ItemRefCell item={line.item} name={line.name} />
                {line.optional ? (
                  <span className="pf-dec-optional"> · {t("card.optional")}</span>
                ) : null}
                {line.asked_name ? (
                  <div className="pf-hint">{t("card.askedName", { name: line.asked_name })}</div>
                ) : null}
                {line.mismatch?.length ? (
                  <div className="pf-dec-mismatch" role="note">
                    {line.mismatch
                      .map((m) =>
                        t("card.lineMismatch", {
                          unit: m.unit,
                          asked: formatMismatchValues(m.asked, qty),
                          card: formatMismatchValues(m.card, qty),
                        }),
                      )
                      .join(" · ")}
                  </div>
                ) : null}
              </>
            ),
          },
          {
            id: "term",
            header: t("card.columns.term"),
            width: 110,
            numeric: true,
            priority: 2,
            fold: true,
            cell: (line) =>
              positiveOrNull(line.lead_time_days) === null
                ? dash
                : t("card.days", { count: line.lead_time_days }),
          },
          {
            id: "quantity",
            header: t("card.columns.quantity"),
            width: 110,
            numeric: true,
            priority: 1,
            fold: true,
            cell: (line) => `${qty(line.quantity)}${line.unit ? ` ${line.unit}` : ""}`,
          },
          {
            id: "price",
            header: t("card.columns.price"),
            width: 176,
            numeric: true,
            cell: (line) => money(line.unit_price),
          },
          {
            id: "amount",
            header: t("card.columns.amount"),
            width: 192,
            numeric: true,
            cell: (line) => money(line.amount),
          },
        ]}
      />
      {quote.totals ? (
        <div className="pf-table-totals">
          <Totals quote={quote} />
        </div>
      ) : null}
      <Mismatch quote={quote} />
    </>
  );
}

/** Итог из снимка КП в EDS — когда строк и итогов ERP нет (ERP не ответил, нет доступа, другая редакция КП). */
function SnapshotTotal({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const total = quote.snapshot_total;
  if (!total) return null;
  return (
    <DefinitionList
      items={[
        {
          label: t("card.snapshotTotal"),
          value: <MoneyText value={total.amount} strong currency={total.currency} />,
        },
      ]}
    />
  );
}

/** Итог ERP расходится со снимком EDS: КП менялось после передачи на одобрение — предупреждение у итогов. */
function Mismatch({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const format = useFormat();
  if (!quote.totals_mismatch || !quote.totals || !quote.snapshot_total) return null;
  const money = (value: string, currency: string) => format.money(value, { currency });
  return (
    <p className="pf-dec-warn" role="note">
      {t("card.mismatch", {
        erp: money(quote.totals.total, quote.totals.currency),
        snapshot: money(quote.snapshot_total.amount, quote.snapshot_total.currency),
      })}
    </p>
  );
}

function Totals({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const totals = quote.totals;
  if (!totals) return null;
  const currency = totals.currency;
  const money = (value: string | null) =>
    value === null ? null : <MoneyText value={value} currency={currency} />;
  return (
    <DefinitionList
      items={[
        { label: t("card.totals.subtotal"), value: money(totals.subtotal) },
        {
          label: totals.vat_rate
            ? t("card.totals.vatRate", { rate: totals.vat_rate })
            : t("card.totals.vat"),
          value: money(totals.vat_amount),
        },
        {
          label: t("card.totals.total"),
          value: <MoneyText value={totals.total} strong currency={currency} />,
        },
      ]}
    />
  );
}

/** Внутренний блок КП: только роль с группой `cost_margin`; клиент получит PDF без этих полей. */
export function InternalBlock({ quote }: { quote: QuoteApprovalCard }) {
  const { t, i18n } = useTranslation("quotes");
  const { date } = useFormat();
  const internal = quote.internal;
  if (!internal) return null;
  const currency = quote.totals?.currency;
  // Снимок до РАСЧ-3 (3) (`margin_basis` не задан) хранит маржу и себестоимость только по строкам и не пересчитывается:
  // подпись называет то, что в нём лежит, а не «маржу сделки».
  const dealBasis = internal.margin_basis === "deal";
  return (
    <Restricted group="cost_margin">
      <section className="pf-dec-internal" aria-labelledby="pf-dec-internal-title">
        <h2 className="pf-dec-internal-title" id="pf-dec-internal-title">
          <LockIcon size={14} />
          {t("card.internal.title")}
        </h2>
        <DefinitionList
          items={[
            {
              label: t(dealBasis ? "card.internal.cost" : "card.internal.costLines"),
              value: internal.cost ? <MoneyText value={internal.cost} currency={currency} /> : null,
            },
            {
              label: t(dealBasis ? "card.internal.margin" : "card.internal.marginLines"),
              value: (
                <>
                  {percentText(internal.margin_pct, i18n.language, 2)} %
                  {internal.margin_amount ? (
                    <>
                      {" · "}
                      <MoneyText value={internal.margin_amount} currency={currency} />
                    </>
                  ) : null}
                </>
              ),
            },
            {
              label: t("card.internal.minMargin"),
              value: internal.min_margin_pct
                ? `${percentText(internal.min_margin_pct, i18n.language, 2)} %`
                : null,
            },
            { label: t("card.internal.paymentTerms"), value: internal.payment_terms },
            {
              label: t("card.internal.validUntil"),
              value: internal.valid_until ? date(internal.valid_until) : null,
            },
            {
              label: t("card.internal.supplierUntil"),
              value: internal.supplier_price_until ? date(internal.supplier_price_until) : null,
            },
          ]}
        />
        <p className="pf-hint">{t("card.internal.note")}</p>
      </section>
    </Restricted>
  );
}

/**
 * LIST 55: причина одна: после виз любое КП идёт директору. Маржа ниже порога резолюции — не причина,
 * а красная строка чек-листа EDS (одобрение закрыто): числа берём из неё, чтобы они не разошлись.
 */
export function ApprovalReason({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const format = useFormat();
  if (quote.status !== "open") return null;
  const total = quote.totals ?? null;
  const amount = total
    ? { value: total.total, currency: total.currency }
    : quote.snapshot_total
      ? { value: quote.snapshot_total.amount, currency: quote.snapshot_total.currency }
      : null;
  const low = quote.checklist.find((line) => line.code === "margin" && !line.ok && line.value);
  if (!amount && !low) return null;
  return (
    <p className="pf-dec-reason" data-testid="approval-reason">
      {amount
        ? t("card.reason.always", {
            total: format.money(amount.value, { currency: amount.currency }),
          })
        : null}
      {low ? (
        <>
          {amount ? " " : ""}
          <span data-testid="approval-margin-closed">
            {t("card.reason.belowMin", { value: low.value })}
          </span>
        </>
      ) : null}
    </p>
  );
}
