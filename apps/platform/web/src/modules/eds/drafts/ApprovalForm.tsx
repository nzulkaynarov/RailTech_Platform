import { App, Button, Checkbox, Input } from "antd";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { useAuth } from "../../../app/auth/useAuth";
import type { QuoteApprovalCard, QuoteSendChannel } from "../../../shared/api/generated/model";
import { useDecideQuoteApproval } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { Checklist } from "../../../shared/ui/Checklist";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { decisionReason, failedCodes, isTerminal, useRefreshApprovals } from "../decision/errors";
import { AddEmailLink } from "./AddEmailLink";
import { InviteToCabinetLink } from "./InviteToCabinetLink";
import { type ApprovalDraft, clearDraft, readDraft, writeDraft } from "./draft";
import { channelStates, checklistItems, defaultChannels, lateWarning, redBlockers } from "./model";
import { statusReason } from "../../../shared/api/actionError";
import { isDocumentChanged } from "../../../shared/api/documentChanged";
import { QuoteOutbox } from "./QuoteOutbox";

type Action = "approve" | "return";

export interface ApprovalFormProps {
  quote: QuoteApprovalCard;
  /** Лист на телефоне: кнопки решения закреплены внизу */
  variant?: "panel" | "sheet";
  /** Решение принято и сохранено (лист закрывается) */
  onDone?: () => void;
  /** «Открыть заново»: сразу с окном «Отправка» */
  initialSendOpen?: boolean;
  /** Отправка из окна не прошла: КП уже решено, отозвано или заменено */
  onChanged?: () => void;
}

/**
 * Боковое окно «Одобрение» КП (SPEC-v3 §7.3, UX-оценка P0-4): чек-лист с датой и автором каждой строки, каналы отправки по
 * контакту клиента, главная кнопка «Одобрить КП → отправить клиенту» с блоком «Что произойдёт», «Вернуть на доработку»
 * (комментарий обязателен). Главная кнопка неактивна, пока EDS не разрешает `approve`, и подписана, какой пункт не зелёный:
 * проверку чек-листа делает EDS, форма её не дублирует. Строка «срок» — предупреждение, не блок (C1-G-1).
 */
export function ApprovalForm({
  quote,
  variant = "panel",
  onDone,
  initialSendOpen = false,
  onChanged,
}: ApprovalFormProps) {
  const { t, i18n } = useTranslation("quotes");
  const { me } = useAuth();
  const { date } = useFormat();
  const { message } = App.useApp();
  const refresh = useRefreshApprovals();
  const ids = useId();
  const id = (name: string) => `${ids}-${name}`;

  const states = channelStates(quote.channels);
  const [saved] = useState(() => readDraft(me.id, quote.id));
  const [state, setState] = useState<ApprovalDraft>(() => saved ?? { comment: "", channels: null });
  const [failure, setFailure] = useState<{ action: Action; error: unknown; lost: boolean } | null>(
    null,
  );
  const [pendingAction, setPendingAction] = useState<Action | null>(null);
  const [sendOpen, setSendOpen] = useState(initialSendOpen);

  useEffect(() => {
    writeDraft(me.id, quote.id, state);
  }, [me.id, quote.id, state]);

  const chosen = (state.channels ?? defaultChannels(states)).filter((c) =>
    states.some((s) => s.channel === c && s.available),
  );
  const comment = state.comment.trim();
  const blockers = redBlockers(quote.checklist);
  const late = lateWarning(quote.checklist);
  // Состав КП не получен из ERP: директор не видит, что одобряет, — «Одобрить» неактивна, пока карточка не обновлена.
  const noData = quote.lines === null;
  const canApprove = quote.allowed_decisions.includes("approve") && !noData;
  const canReturn = quote.allowed_decisions.includes("return");

  const decide = useDecideQuoteApproval({
    mutation: {
      onSuccess: (card, variables) => {
        clearDraft(me.id, quote.id);
        void refresh();
        const action: Action = variables.data.decision === "approve" ? "approve" : "return";
        void message.success(
          action === "approve"
            ? t("form.done.approve", { number: card.number, outgoing: card.outgoing_number ?? "" })
            : t("form.done.return", { number: card.number }),
        );
        onDone?.();
      },
      onError: async (error, variables) => {
        const action: Action = variables.data.decision === "approve" ? "approve" : "return";
        // OUT-B-2: шло из окна «Отправка», а КП уже не то — это говорит окно, а не строка под формой
        if ((variables.data.channels?.length ?? 0) > 0 && isDocumentChanged(error) && onChanged) {
          clearDraft(me.id, quote.id);
          await refresh();
          onChanged();
          return;
        }
        // Решено другим или заменено новой версией: вводить больше нечего — обновляем карточку и говорим словами.
        if (isTerminal(error)) {
          clearDraft(me.id, quote.id);
          void message.error(failureText(action, error));
        }
        void refresh();
        // одобрение с отправкой и без ответа: КП могло уйти
        setFailure({
          action,
          error,
          lost: (variables.data.channels?.length ?? 0) > 0 && statusReason(error) === "unavailable",
        });
      },
    },
  });

  const failureText = (action: Action, error: unknown): string => {
    const reason = decisionReason(error);
    const items = failedCodes(error)
      .map((code) => t(`form.blockedItem.${code}`, { defaultValue: code }))
      .join(", ");
    const key =
      reason === "checklist_not_green" && items === "" ? "checklist_not_green_plain" : reason;
    return t(`form.failed.${action}`, { reason: t(`form.reasons.${key}`, { items }) });
  };

  const patch = (change: Partial<ApprovalDraft>) => {
    setState((prev) => ({ ...prev, ...change }));
    setFailure(null);
  };
  const toggle = (channel: QuoteSendChannel, on: boolean) => {
    const next = on ? [...chosen, channel] : chosen.filter((c) => c !== channel);
    patch({ channels: next });
  };

  const approve = (documentIds: number[] = []) => {
    if (decide.isPending) return;
    setFailure(null);
    setPendingAction("approve");
    decide.mutate({
      id: quote.id,
      data: {
        decision: "approve",
        channels: chosen,
        ...(chosen.includes("email") ? { document_ids: documentIds } : {}),
      },
    });
  };

  const blockedText =
    blockers.length > 0
      ? t("form.blocked.checklist", {
          items: blockers.map((code) => t(`form.blockedItem.${code}`)).join(", "),
        })
      : noData
        ? t("form.blocked.noData")
        : !canApprove
          ? t("form.blocked.generic")
          : null;

  return (
    <form
      className={`pf-dec pf-dec--${variant}`}
      aria-label={t("form.name")}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (!canApprove || decide.isPending) return;
        // Уходит клиенту — окно «Отправить клиенту?» (кому, каналы, PDF); без каналов клиенту ничего не уходит, одобрение сразу.
        if (chosen.length > 0) {
          setSendOpen(true);
          return;
        }
        approve();
      }}
    >
      {saved && saved.comment !== "" ? <p className="pf-hint">{t("form.draft")}</p> : null}

      <fieldset className="pf-dec-fieldset">
        <legend>{t("form.checklist.legend")}</legend>
        <Checklist
          items={checklistItems(quote.checklist, t, date, i18n.language, quote)}
          label={t("form.checklist.legend")}
        />
        {late ? (
          <p className="pf-dec-warn" role="note">
            {t("form.checklist.lateNote", { due: quote.due ? date(quote.due) : "—" })}
          </p>
        ) : null}
      </fieldset>

      <fieldset className="pf-dec-fieldset" aria-describedby={id("channels-hint")}>
        <legend>{t("form.channels.legend")}</legend>
        <p className="pf-hint" id={id("channels-hint")}>
          {quote.channels === null
            ? t("form.channels.unknown")
            : quote.channels.contact_name
              ? t("form.channels.contact", { name: quote.channels.contact_name })
              : t("form.channels.hint")}
        </p>
        {states.map((s) => (
          <div className="pf-dec-channel" key={s.channel}>
            <Checkbox
              checked={chosen.includes(s.channel)}
              disabled={!s.available || decide.isPending}
              aria-describedby={s.reason ? id(`channel-${s.channel}`) : undefined}
              onChange={(event) => {
                toggle(s.channel, event.target.checked);
              }}
            >
              {t(`form.channels.${s.channel}.name`)}
            </Checkbox>
            {s.reason ? (
              <span className="pf-hint" id={id(`channel-${s.channel}`)}>
                {t(`form.channels.reason.${s.reason}`, {
                  defaultValue: t(`card.delivery.reason.${s.reason}`),
                })}{" "}
                {s.reason === "no_email" ? <AddEmailLink channels={quote.channels} /> : null}
                {s.reason === "no_cabinet" ? (
                  <InviteToCabinetLink channels={quote.channels} />
                ) : null}
              </span>
            ) : null}
          </div>
        ))}
      </fieldset>

      <fieldset className="pf-dec-fieldset">
        <legend>{t("form.other.title")}</legend>
        <FormField
          id={id("comment")}
          label={t("form.other.comment")}
          hint={t("form.other.commentHint")}
        >
          <Input.TextArea
            id={id("comment")}
            value={state.comment}
            maxLength={4000}
            autoSize={{ minRows: 2, maxRows: 6 }}
            aria-describedby={`${id("comment")}-hint`}
            onChange={(event) => {
              patch({ comment: event.target.value });
            }}
          />
        </FormField>
      </fieldset>

      <ErrorNote
        message={
          failure
            ? failure.lost
              ? t("card.delivery.answerLost")
              : failureText(failure.action, failure.error)
            : null
        }
      />

      <div className="pf-dec-actions">
        <Button
          type="primary"
          htmlType="submit"
          block
          loading={decide.isPending && pendingAction === "approve"}
          disabled={!canApprove || decide.isPending}
          aria-describedby={blockedText ? id("blocked") : undefined}
        >
          {quote.acting_for
            ? t(chosen.length > 0 ? "form.submitFor" : "form.submitForNoChannels", {
                name: quote.acting_for.full_name,
              })
            : chosen.length > 0
              ? t("form.submit")
              : t("form.submitNoChannels")}
        </Button>
        {blockedText ? (
          <p className="pf-hint" id={id("blocked")}>
            {blockedText}
          </p>
        ) : null}
        <div className="pf-dec-secondary pf-dec-secondary--single">
          <Button
            block
            loading={decide.isPending && pendingAction === "return"}
            disabled={!canReturn || decide.isPending || comment === ""}
            aria-describedby={comment === "" ? id("disabled") : undefined}
            onClick={() => {
              setFailure(null);
              setPendingAction("return");
              decide.mutate({ id: quote.id, data: { decision: "return", comment } });
            }}
          >
            {t("form.other.return")}
          </Button>
        </div>
        {comment === "" ? (
          <p className="pf-hint" id={id("disabled")}>
            {t("form.other.disabled")}
          </p>
        ) : null}
      </div>
      <QuoteOutbox
        quote={quote}
        channels={chosen}
        open={sendOpen}
        loading={decide.isPending}
        onCancel={() => {
          setSendOpen(false);
        }}
        onConfirm={(documentIds) => {
          setSendOpen(false);
          approve(documentIds);
        }}
      />
    </form>
  );
}
