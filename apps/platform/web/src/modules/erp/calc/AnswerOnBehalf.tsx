import { Button, Checkbox, Input, Select } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  PriceRequest,
  PriceRequestAnswerAvailability,
  PriceRequestAnswerLineIn,
} from "../../../shared/api/generated/model";
import {
  useAnswerPriceRequestOnBehalf,
  useGetCatalogLookups,
} from "../../../shared/api/generated/platform-bff";
import { companyToday } from "../../../shared/lib/dates";
import { useFormat } from "../../../shared/lib/useFormat";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { DateField } from "../../../shared/ui/DateField";
import { DisabledReason } from "../../../shared/ui/DisabledReason";
import { Dialog } from "../../../shared/ui/Dialog";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { clean, useErrorText, useRefreshStock } from "../stock/api";
import { emptySource, sourceReady } from "../stock/partnerSource";
import { SourceFields } from "../stock/PartnerSource";

const AVAILABILITY: readonly PriceRequestAnswerAvailability[] = ["in_stock", "to_order", "out"];
const PRICE = /^\d{1,12}([.,]\d{1,2})?$/;

interface Row {
  price: string;
  days: string;
  availability: PriceRequestAnswerAvailability | null;
  analogue: string;
  noOffer: boolean;
}

const EMPTY: Row = { price: "", days: "", availability: null, analogue: "", noOffer: false };

function answered(row: Row): boolean {
  return (
    row.noOffer ||
    row.price.trim() !== "" ||
    row.days.trim() !== "" ||
    row.availability !== null ||
    row.analogue.trim() !== ""
  );
}

function priceBad(row: Row): boolean {
  return !row.noOffer && row.price.trim() !== "" && !PRICE.test(row.price.trim());
}

function toLine(id: string, row: Row): PriceRequestAnswerLineIn {
  if (row.noOffer) return { id, no_offer: true };
  const price = row.price.trim().replace(",", ".");
  return {
    id,
    ...(price ? { unit_price: price } : {}),
    ...(row.days.trim() ? { lead_days: Number(row.days) } : {}),
    ...(row.availability ? { availability: row.availability } : {}),
    ...(clean(row.analogue) ? { analogue: clean(row.analogue) } : {}),
  };
}

/**
 * «Внести ответ партнёра» (ПАРТНЁР-ЗА-1): партнёр ответил письмом, по телефону, в мессенджере или на бумаге — сотрудник
 * вносит его ответ за него теми же полями, что в кабинете партнёра: цена за единицу, наличие, срок, аналог или «нет
 * предложения». Результат тот же, что у ответа из кабинета; отдельно записано, откуда пришёл ответ.
 */
export function AnswerOnBehalfForm({
  request,
  onClose,
}: {
  request: PriceRequest;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation("stock");
  const { qty } = useFormat();
  const notify = useNotify();
  const refresh = useRefreshStock();
  const errorText = useErrorText();
  const titleId = useId();
  const formId = useId();
  const reasonId = useId();
  const ids = { currency: useId(), until: useId(), note: useId() };
  const lookups = useGetCatalogLookups();
  const [rows, setRows] = useState<Record<string, Row>>({});
  const [currency, setCurrency] = useState<string | null>(null);
  const [until, setUntil] = useState("");
  const [note, setNote] = useState("");
  const [source, setSource] = useState(emptySource());
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = useAnswerPriceRequestOnBehalf({
    mutation: {
      onSuccess: () => {
        refresh();
        notify.success(t("partnerAnswer.saved"));
        onClose();
      },
      onError: (e) => {
        setError(errorText(e));
      },
    },
  });
  const rowOf = (id: string): Row => rows[id] ?? EMPTY;
  const patch = (id: string, change: Partial<Row>) => {
    setRows({ ...rows, [id]: { ...rowOf(id), ...change } });
  };
  const given = request.lines.filter((line) => answered(rowOf(line.id)));
  const priced = given.some((line) => {
    const row = rowOf(line.id);
    return !row.noOffer && row.price.trim() !== "";
  });
  const today = companyToday();
  const reason =
    given.length === 0
      ? t("partnerAnswer.reason.empty")
      : given.some((line) => priceBad(rowOf(line.id)))
        ? t("partnerAnswer.reason.price")
        : priced && currency === null
          ? t("partnerAnswer.reason.currency")
          : until !== "" && until < today
            ? t("partnerAnswer.reason.until")
            : null;
  const submit = () => {
    setTouched(true);
    if (reason || !sourceReady(source)) return;
    setError(null);
    save.mutate({
      requestId: request.id,
      data: {
        lines: given.map((line) => toLine(line.id, rowOf(line.id))),
        ...(priced && currency ? { currency } : {}),
        ...(priced && until ? { valid_until: until } : {}),
        ...(clean(note) ? { note: clean(note) } : {}),
        channel: source.channel ?? "email",
        from_name: source.from.trim(),
        occurred_on: source.date,
      },
    });
  };
  const col = (name: string) => `${titleId}-col-${name}`;
  return (
    <Dialog
      open
      width={1040}
      title={t("partnerAnswer.title", { name: request.supplier.name })}
      onCancel={onClose}
      footer={
        <div className="pf-answer-footer">
          <ErrorNote message={error} />
          <DisabledReason id={reasonId}>{touched ? reason : null}</DisabledReason>
          <div className="pf-calc-panel-actions pf-foot-column">
            <Button
              type="primary"
              htmlType="submit"
              form={formId}
              loading={save.isPending}
              aria-describedby={reasonId}
            >
              {t("partnerAnswer.submit")}
            </Button>
            <Button onClick={onClose}>{t("partnerAnswer.cancel")}</Button>
          </div>
        </div>
      }
    >
      <form
        id={formId}
        className="pf-calc-stack pf-answer-form"
        aria-labelledby={titleId}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <span id={titleId} hidden>
          {t("partnerAnswer.title", { name: request.supplier.name })}
        </span>
        <div className="pf-answer-head">
          <FormField id={ids.currency} label={t("partnerAnswer.currency")}>
            <Select
              id={ids.currency}
              value={currency}
              placeholder={t("partnerAnswer.currencyPlaceholder")}
              onChange={setCurrency}
              options={(lookups.data?.currencies ?? []).map((item) => ({
                value: item.code,
                label: item.code,
              }))}
              style={{ width: "100%" }}
            />
          </FormField>
          <FormField id={ids.until} label={t("partnerAnswer.until")}>
            <DateField id={ids.until} min={today} value={until} onChange={setUntil} />
          </FormField>
        </div>
        <div role="table" className="pf-answer-table" aria-label={t("partnerAnswer.lines")}>
          <div role="rowgroup" className="pf-answer-head-row">
            <div role="row" className="pf-answer-row">
              <div role="columnheader" id={col("name")}>
                {t("partnerAnswer.item")}
              </div>
              <div role="columnheader" id={col("price")}>
                {t("partnerAnswer.price")}
              </div>
              <div role="columnheader" id={col("avail")}>
                {t("partnerAnswer.availability")}
              </div>
              <div role="columnheader" id={col("days")}>
                {t("partnerAnswer.days")}
              </div>
              <div role="columnheader" id={col("analogue")}>
                {t("partnerAnswer.analogue")}
              </div>
              <div role="columnheader" id={col("off")}>
                {t("partnerAnswer.noOffer")}
              </div>
            </div>
          </div>
          <div role="rowgroup">
            {request.lines.map((line, index) => {
              const row = rowOf(line.id);
              const base = `${titleId}-${line.id}`;
              const off = row.noOffer;
              const bad = priceBad(row);
              return (
                <div role="row" className="pf-answer-row" key={line.id}>
                  <div role="rowheader" className="pf-answer-name">
                    <strong>{line.name}</strong>
                    <span className="pf-hint">
                      {" "}
                      · {qty(line.quantity)}
                      {line.unit ? ` ${line.unit}` : ""}
                    </span>
                  </div>
                  <div role="cell" data-label={t("partnerAnswer.price")}>
                    <Input
                      id={`${base}-price`}
                      inputMode="decimal"
                      disabled={off}
                      status={bad ? "error" : undefined}
                      value={row.price}
                      aria-label={t("partnerAnswer.priceOf", { n: index + 1 })}
                      aria-invalid={bad || undefined}
                      aria-describedby={bad ? `${base}-price-hint` : undefined}
                      onChange={(event) => {
                        patch(line.id, { price: event.target.value });
                      }}
                    />
                    {bad ? (
                      <span id={`${base}-price-hint`} className="pf-answer-bad">
                        {t("partnerAnswer.reason.price")}
                      </span>
                    ) : null}
                  </div>
                  <div role="cell" data-label={t("partnerAnswer.availability")}>
                    <Select
                      id={`${base}-avail`}
                      allowClear
                      disabled={off}
                      value={row.availability}
                      placeholder="—"
                      aria-label={t("partnerAnswer.availability")}
                      onChange={(value: PriceRequestAnswerAvailability | undefined) => {
                        patch(line.id, { availability: value ?? null });
                      }}
                      options={AVAILABILITY.map((value) => ({
                        value,
                        label: t(`partnerAnswer.availabilityOptions.${value}`),
                      }))}
                      style={{ width: "100%" }}
                    />
                  </div>
                  <div role="cell" data-label={t("partnerAnswer.days")}>
                    <Input
                      id={`${base}-days`}
                      inputMode="numeric"
                      maxLength={4}
                      disabled={off}
                      value={row.days}
                      aria-labelledby={col("days")}
                      onChange={(event) => {
                        patch(line.id, { days: event.target.value.replace(/\D/g, "") });
                      }}
                    />
                  </div>
                  <div role="cell" data-label={t("partnerAnswer.analogue")}>
                    <Input
                      id={`${base}-analogue`}
                      maxLength={300}
                      disabled={off}
                      value={row.analogue}
                      aria-labelledby={col("analogue")}
                      onChange={(event) => {
                        patch(line.id, { analogue: event.target.value });
                      }}
                    />
                  </div>
                  <div role="cell" className="pf-answer-off">
                    <Checkbox
                      checked={off}
                      aria-labelledby={col("off")}
                      onChange={(event) => {
                        patch(line.id, { noOffer: event.target.checked });
                      }}
                    >
                      <span className="pf-answer-off-label">{t("partnerAnswer.noOffer")}</span>
                    </Checkbox>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
        <FormField id={ids.note} label={t("partnerAnswer.note")}>
          <Input.TextArea
            id={ids.note}
            rows={1}
            maxLength={1000}
            value={note}
            lang={i18n.language}
            onChange={(event) => {
              setNote(event.target.value);
            }}
          />
        </FormField>
        <SourceFields value={source} touched={touched} onChange={setSource} />
      </form>
    </Dialog>
  );
}
