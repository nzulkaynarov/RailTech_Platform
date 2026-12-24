import { useMutation } from "@tanstack/react-query";
import { App, Button, Input, Radio } from "antd";
import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { PaymentCard, PaymentConfirmIn } from "../../../shared/api/generated/model";
import { confirmPayment } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { DateField } from "../../../shared/ui/DateField";
import { ActionRow, ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { FormColumns } from "../../../shared/ui/PageFrame";
import { companyDate } from "../inbox/api";
import { type InvoiceReason, invoiceReason, isStale, useRefreshPayments } from "./api";
import { amountForField, newKey, normalizeAmount, toCents } from "./model";
import { useConfirmAction } from "../../../shared/ui/useConfirmAction";

export interface ConfirmFormProps {
  card: PaymentCard;
  /** Лист на телефоне: кнопки закреплены внизу */
  variant?: "panel" | "sheet";
  /** Оплата подтверждена (лист закрывается) */
  onDone?: () => void;
}

/**
 * «Подтвердить оплату» (SPEC-v3 §3.1 шаг 8): сумма и дата — по выписке банка, платёжка клиента — по желанию, номер операции
 * банка — необязательно. Сумма меньше остатка — частичная оплата: кнопка и блок «Что произойдёт» меняют слова, остаток виден.
 * Повтор безопасен: ключ повтора живёт, пока поля не изменены (ERP отдаёт прежний ответ), тот же `proof_id` и тот же номер
 * операции платёж не дублируют. Сумму больше остатка не принимает ERP — ответ словами, введённое остаётся.
 */
export function ConfirmForm({ card, variant = "panel", onDone }: ConfirmFormProps) {
  const { t } = useTranslation("payments");
  const confirmAction = useConfirmAction();
  const { message } = App.useApp();
  const { date: day, money, currency: currencyText } = useFormat();
  const refresh = useRefreshPayments();
  const ids = useId();
  const id = (name: string) => `${ids}-${name}`;
  const amountRef = useRef<HTMLInputElement | null>(null);

  const pending = card.proofs.filter((p) => p.status === "PENDING");
  const today = companyDate();
  const [amount, setAmount] = useState(amountForField(card.balance.amount));
  const [date, setDate] = useState(today);
  const [reference, setReference] = useState("");
  const [picked, setPicked] = useState<number | "other" | null>(null);
  const [partialMode, setPartialMode] = useState(false);
  const [failure, setFailure] = useState<{ reason: InvoiceReason } | null>(null);
  const key = useRef<{ signature: string; value: string } | null>(null);

  const normalized = normalizeAmount(amount);
  // Пока платёжка ждёт, платёж обязан ответить о ней. Система подставляет только однозначную: единственную без названной
  // суммы или ту, чья сумма равна сумме оплаты (одну такую). Список платёжек изменился при открытой форме — подстановка
  // снимается, выбирает человек; выбранное им остаётся. «Другой платёж» — всегда выбор человека.
  const listed = pending.map((p) => p.id).join();
  const [listedAtOpen] = useState(listed);
  const matching = pending.filter((p) =>
    p.claimed_amount
      ? normalized !== null && toCents(p.claimed_amount) === toCents(normalized)
      : pending.length === 1,
  );
  const choice =
    picked === "other" || pending.some((p) => p.id === picked)
      ? picked
      : listed === listedAtOpen && matching.length === 1
        ? (matching[0]?.id ?? null)
        : null;
  const proofId = typeof choice === "number" ? choice : null;
  const unanswered = pending.length > 0 && choice === null;
  const dateValid = date !== "" && date <= today;
  const partial = normalized !== null && toCents(normalized) < toCents(card.balance.amount);
  const currency = card.balance.currency;
  const fmt = (value: string) => money(value, { currency });
  const claimed = (value: string | null) => (value ? fmt(value) : t("confirm.proof.noSum"));
  const invalid = normalized === null ? "invalidAmount" : !dateValid ? "invalidDate" : null;
  const blocked = invalid !== null || unanswered;

  const confirm = useMutation({
    mutationFn: ({ apiKey, body }: { apiKey: string; body: PaymentConfirmIn; partial: boolean }) =>
      confirmPayment(card.id, body, { headers: { "Idempotency-Key": apiKey } }),
    onSuccess: (result, sent) => {
      key.current = null;
      setFailure(null);
      setPartialMode(false);
      void refresh();
      if (result.replayed) void message.info(t("confirm.replayed"));
      else if (sent.partial) {
        void message.success(
          t("confirm.donePartial", {
            amount: fmt(sent.body.amount),
            rest: fmt(result.balance.amount),
          }),
        );
      } else void message.success(t("confirm.done", { amount: fmt(sent.body.amount) }));
      onDone?.();
    },
    onError: (error) => {
      const reason = invoiceReason(error);
      // Карточка устарела (оплачен, отменён, платёжка исчезла): введённое бесполезно, данные обновляем.
      if (isStale(reason)) void refresh();
      setFailure({ reason });
    },
  });

  const send = () => {
    if (normalized === null || blocked || confirm.isPending) return;
    // Тело запроса — ровно то, что человек видит в момент нажатия: карточка может перечитаться, пока открыто окно.
    const body: PaymentConfirmIn = {
      amount: normalized,
      date,
      ...(reference.trim() ? { reference: reference.trim() } : {}),
      ...(proofId !== null ? { proof_id: proofId } : {}),
      ...(pending.length > 0 && choice === "other" ? { other_payment: true } : {}),
    };
    const proof = pending.find((p) => p.id === proofId);
    // Окно называет то, что будет записано (из того же тела), и отдельно — поручение; расхождение сумм только сообщается.
    const lines = [
      t("confirm.window.amount", { amount: fmt(body.amount), date: day(body.date) }),
      proof
        ? t("confirm.window.proof", { name: proof.original_name })
        : body.other_payment
          ? t("confirm.proof.none")
          : null,
      proof?.claimed_amount && toCents(proof.claimed_amount) !== toCents(body.amount)
        ? t("confirm.window.mismatch", {
            claimed: fmt(proof.claimed_amount),
            amount: fmt(body.amount),
          })
        : null,
    ].filter((line) => line !== null);
    const summary = lines.map((line) => (
      <div key={line} data-line>
        {line}
      </div>
    ));
    const signature = JSON.stringify([normalized, date, reference.trim(), choice]);
    if (key.current?.signature !== signature) key.current = { signature, value: newKey() };
    const apiKey = key.current.value;
    const sent = { apiKey, body, partial };
    confirmAction({
      action: partial ? t("confirm.submitPartial") : t("confirm.submit"),
      irreversible: "деньги",
      object: card.number,
      summary,
      onConfirm: () => {
        setFailure(null);
        confirm.mutate(sent);
      },
    });
  };

  const forget = () => {
    key.current = null;
    setFailure(null);
  };
  const failureText = failure
    ? t("confirm.failed", {
        reason: t(`confirm.reasons.${failure.reason}`, { balance: fmt(card.balance.amount) }),
      })
    : null;

  return (
    <form
      className={`pf-dec pf-dec--${variant}`}
      aria-label={t("confirm.name")}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
    >
      {pending.length > 0 ? (
        <div className="pf-fp-field">
          <span className="pf-fp-label" id={id("proof")}>
            {t("confirm.proof.label")}
          </span>
          <div
            role="radiogroup"
            aria-labelledby={id("proof")}
            {...(unanswered ? { "aria-describedby": id("choose") } : {})}
          >
            <Radio.Group
              value={choice}
              onChange={(event) => {
                setPicked(event.target.value as number | "other");
                forget();
              }}
            >
              <div className="pf-pay-options">
                {pending.map((proof) => (
                  <Radio key={proof.id} value={proof.id}>
                    {/* Выбирают по сумме и дню клиента, а не только по имени файла */}
                    {[
                      proof.original_name,
                      claimed(proof.claimed_amount),
                      day(proof.claimed_date ?? proof.received_at),
                    ].join(" · ")}
                  </Radio>
                ))}
                <Radio value="other">{t("confirm.proof.none")}</Radio>
              </div>
            </Radio.Group>
          </div>
          {unanswered ? (
            <span className="pf-hint" id={id("choose")}>
              {t("confirm.chooseProof")}
            </span>
          ) : null}
        </div>
      ) : null}

      <FormColumns>
        <FormField
          id={id("amount")}
          label={t("confirm.amount.label")}
          hint={
            partial || partialMode
              ? t("confirm.partialHint")
              : t("confirm.amount.hint", { balance: fmt(card.balance.amount) })
          }
        >
          <Input
            id={id("amount")}
            ref={(node) => {
              amountRef.current = node?.input ?? null;
            }}
            value={amount}
            inputMode="decimal"
            autoComplete="off"
            suffix={currencyText(currency)}
            aria-describedby={`${id("amount")}-hint`}
            aria-invalid={normalized === null}
            onChange={(event) => {
              setAmount(event.target.value);
              forget();
            }}
          />
        </FormField>
        <FormField id={id("date")} label={t("confirm.date.label")} hint={t("confirm.date.hint")}>
          <DateField
            id={id("date")}
            value={date}
            max={today}
            aria-describedby={`${id("date")}-hint`}
            aria-invalid={!dateValid}
            onChange={(next) => {
              setDate(next);
              forget();
            }}
          />
        </FormField>
        <FormField
          id={id("reference")}
          label={t("confirm.reference.label")}
          hint={t("confirm.reference.hint")}
        >
          <Input
            id={id("reference")}
            value={reference}
            maxLength={255}
            autoComplete="off"
            aria-describedby={`${id("reference")}-hint`}
            onChange={(event) => {
              setReference(event.target.value);
              forget();
            }}
          />
        </FormField>
      </FormColumns>

      <ErrorNote message={failureText} />

      <div className="pf-dec-actions">
        <ActionRow>
          <Button
            type="primary"
            htmlType="submit"
            loading={confirm.isPending}
            disabled={blocked || confirm.isPending}
            aria-describedby={invalid ? id("invalid") : unanswered ? id("choose") : undefined}
          >
            {partial ? t("confirm.submitPartial") : t("confirm.submit")}
          </Button>
          <Button
            disabled={confirm.isPending}
            onClick={() => {
              setAmount("");
              setPartialMode(true);
              forget();
              amountRef.current?.focus();
            }}
          >
            {t("confirm.partial")}
          </Button>
        </ActionRow>
        {invalid ? (
          <p className="pf-hint" id={id("invalid")}>
            {t(`confirm.${invalid}`)}
          </p>
        ) : null}
      </div>
    </form>
  );
}
