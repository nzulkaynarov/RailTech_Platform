import { Button, Card, Input } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { CalcSheet, PriceRequest } from "../../../shared/api/generated/model";
import {
  useAnswerPriceRequest,
  useListCalcPriceRequests,
  useListOrderPriceRequests,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { Dialog } from "../../../shared/ui/Dialog";
import { ErrorNote, FormField, QueryState } from "../../../shared/ui/FormParts";
import { MailFact } from "../../../shared/ui/MailFact";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { useErrorText, useRefreshStock, useStateLabels } from "../stock/api";
import { PriceRequestPartnerLinks } from "../stock/PartnerLinks";
import { AnswerOnBehalfForm } from "./AnswerOnBehalf";
import { calcRef } from "./api";
import { priceRequestLinesText } from "./priceRequestText";

/** «Ответ получен» без цен: что ответил партнёр — одной строкой, пустой ответ не уходит. */
function AnswerReceivedDialog({ item, onClose }: { item: PriceRequest; onClose: () => void }) {
  const { t } = useTranslation("stock");
  const refresh = useRefreshStock();
  const errorText = useErrorText();
  const id = useId();
  const [note, setNote] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const answer = useAnswerPriceRequest({
    mutation: {
      onSuccess: () => {
        refresh();
        onClose();
      },
      onError: (error) => {
        setFailure(errorText(error));
      },
    },
  });
  const submit = () => {
    if (note.trim() === "") return;
    setFailure(null);
    answer.mutate({ requestId: item.id, data: { note: note.trim() } });
  };
  return (
    <Dialog
      open
      title={t("priceRequest.answerLabel", { name: item.supplier.name })}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t("partnerAnswer.cancel")}
        </Button>,
        <Button
          key="ok"
          type="primary"
          loading={answer.isPending}
          disabled={note.trim() === ""}
          onClick={submit}
        >
          {t("priceRequest.answer")}
        </Button>,
      ]}
    >
      <FormField id={id} label={t("priceRequest.answerNoteLabel")}>
        <Input.TextArea
          id={id}
          rows={3}
          maxLength={1000}
          value={note}
          onChange={(event) => {
            setNote(event.target.value);
          }}
        />
      </FormField>
      <ErrorNote message={failure} />
    </Dialog>
  );
}

/** Что партнёр ответил по строкам: цена, срок, наличие, аналог или «нет предложения». */
function AnswerLines({ item }: { item: PriceRequest }) {
  const { t } = useTranslation("stock");
  const { money } = useFormat();
  const rows = item.lines.filter(
    (line) =>
      line.answer_no_offer ||
      line.answer_price !== null ||
      line.answer_lead_days !== null ||
      line.answer_availability !== null ||
      line.answer_analogue !== null,
  );
  if (rows.length === 0) return null;
  return (
    <ul className="pf-answer-result" aria-label={t("partnerAnswer.result")}>
      {rows.map((line) => {
        const parts = line.answer_no_offer
          ? [t("partnerAnswer.noOffer")]
          : [
              line.answer_price !== null
                ? money(line.answer_price, { currency: item.answer_currency })
                : null,
              line.answer_lead_days !== null
                ? t("partnerAnswer.daysValue", { days: line.answer_lead_days })
                : null,
              line.answer_availability
                ? t(`partnerAnswer.availabilityOptions.${line.answer_availability}`)
                : null,
              line.answer_analogue
                ? t("partnerAnswer.analogueValue", { name: line.answer_analogue })
                : null,
            ].filter((part): part is string => part !== null);
        return (
          <li key={line.id}>
            <strong>{line.name}</strong> — {parts.join(" · ")}
          </li>
        );
      })}
    </ul>
  );
}

export function Entry({ item, canAnswer }: { item: PriceRequest; canAnswer: boolean }) {
  const { t } = useTranslation("stock");
  const { activity, qty, date } = useFormat();
  const [dialog, setDialog] = useState<"answer" | "received" | null>(null);
  const source = item.answer_source;
  // Партнёр мог ответить и по телефону, пока письмо не ушло: ответ вносится при любом исходе письма
  const open = canAnswer && !item.answered_at;
  return (
    <li>
      <div className="pf-calc-card-head">
        <strong>{item.supplier.name}</strong>
        {item.answered_at ? (
          <StatusTag kind="priceRequest" status="answered">
            {t("priceRequest.status.answered")}
          </StatusTag>
        ) : item.status === "failed" ? (
          <StatusTag kind="priceRequest" status="failed">
            {t("priceRequest.status.failed")}
          </StatusTag>
        ) : (
          <StatusTag kind="priceRequest" status="sent">
            {t("priceRequest.status.sent")}
          </StatusTag>
        )}
      </div>
      <p className="pf-hint">
        {t("priceRequest.entryMeta", {
          when: activity(item.requested_at),
          who: item.requested_by?.name ?? "—",
          email: item.to_email,
        })}
      </p>
      <p>{priceRequestLinesText(item.lines, qty)}</p>
      {item.status === "failed" ? (
        <p className="pf-hint">
          <MailFact subject={t("order.price.letter")} state="failed" reason={item.error} />
        </p>
      ) : null}
      {item.status !== "failed" ? (
        <PriceRequestPartnerLinks key={item.id} requestId={item.id} />
      ) : null}
      {item.answer_note ? (
        <p className="pf-hint">{t("priceRequest.answerNote", { note: item.answer_note })}</p>
      ) : null}
      <AnswerLines item={item} />
      {source ? (
        <p className="pf-hint">
          {t("partnerAnswer.source", {
            who: source.recorded_by?.name ?? "—",
            channel: t(`partnerSource.channels.${source.channel}`),
            from: source.from_name,
            date: source.occurred_on ? date(source.occurred_on) : "—",
          })}
        </p>
      ) : null}
      {open && dialog === null ? (
        <div className="pf-calc-row">
          <Button
            size="small"
            type="primary"
            aria-label={t("partnerAnswer.openLabel", { name: item.supplier.name })}
            onClick={() => {
              setDialog("answer");
            }}
          >
            {t("partnerAnswer.open")}
          </Button>
          <Button
            size="small"
            aria-label={t("priceRequest.answerLabel", { name: item.supplier.name })}
            onClick={() => {
              setDialog("received");
            }}
          >
            {t("priceRequest.answer")}
          </Button>
        </div>
      ) : null}
      {dialog === "answer" ? (
        <AnswerOnBehalfForm
          request={item}
          onClose={() => {
            setDialog(null);
          }}
        />
      ) : null}
      {dialog === "received" ? (
        <AnswerReceivedDialog
          item={item}
          onClose={() => {
            setDialog(null);
          }}
        />
      ) : null}
    </li>
  );
}

/** Журнал «Запросы цены у поставщиков» под таблицей строк расчёта: кто, когда, кому и по каким строкам; «Ответ получен». */
export function PriceRequests({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation("stock");
  const labels = useStateLabels();
  const query = useListCalcPriceRequests(calcRef(sheet.number));
  return (
    <Card size="small" title={<h2 className="pf-calc-title">{t("priceRequest.logTitle")}</h2>}>
      <QueryState query={query} labels={labels} level={3} compact>
        {(data) =>
          data.items.length === 0 ? (
            <p className="pf-hint">{t("priceRequest.logEmpty")}</p>
          ) : (
            <ul
              className="pf-calc-line-cards pf-stock-journal"
              aria-label={t("priceRequest.logTitle")}
            >
              {data.items.map((item) => (
                <Entry key={item.id} item={item} canAnswer={sheet.rights.stock === true} />
              ))}
            </ul>
          )
        }
      </QueryState>
    </Card>
  );
}

/**
 * Запросы цены из заказа партнёру («Запросить цену» в черновике): у запроса может не быть сделки (пополнение склада,
 * строки из разных сделок), тогда в журнале расчёта его нет — ответ партнёра вносится отсюда, на экране заказа.
 */
export function OrderPriceRequests({ number, canAnswer }: { number: string; canAnswer: boolean }) {
  const { t } = useTranslation("stock");
  const labels = useStateLabels();
  const query = useListOrderPriceRequests(encodeURIComponent(number));
  return (
    <Card size="small" title={<h2 className="pf-calc-title">{t("priceRequest.logTitle")}</h2>}>
      <QueryState query={query} labels={labels} level={3} compact>
        {(data) => (
          <ul
            className="pf-calc-line-cards pf-stock-journal"
            aria-label={t("priceRequest.logTitle")}
          >
            {data.items.map((item) => (
              <Entry key={item.id} item={item} canAnswer={canAnswer} />
            ))}
          </ul>
        )}
      </QueryState>
    </Card>
  );
}
