import { Alert, App, Button, Input, Skeleton } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import { canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { holderNames } from "../../../features/capabilities/holders";
import { SignatureBarNote } from "../../../features/signing-block/SignatureBarNote";
import { SigningBlockNote } from "../../../features/signing-block/SigningBlockNote";

import {
  useDecideSigningApproval,
  useGetSigningDocument,
  useListSigningApprovals,
} from "../../../shared/api/generated/platform-bff";
import { ApiError } from "../../../shared/api/errors";
import { Dialog } from "../../../shared/ui/Dialog";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { isTerminal } from "../decision/errors";
import { reasonText } from "../documents/errors";
import { useRefreshSigning } from "../refreshKeys";
import { SigningFacts, SigningFile } from "./SigningDocument";

/**
 * Решение по подписи или визе документа ERP (SIGN-4, ГЛ-1): строка «Подписать …» / «Завизировать …» очереди открывает это окно
 * по адресу `/dashboard/queue?signing=<маршрут>`. Окно показывает, что визируют и подписывают: клиент, номер, сумма и
 * сам документ. «Подписать» — с подтверждением (подпись необратима); «Согласовать» (виза) —
 * один клик без окна (CONFIRM-TRIM: виза обратима, автор получит замечание, если что); «Отказать» или
 * «Вернуть с замечанием» — с причиной, её увидит автор. Шаг решён, пока окно открыто, — «Уже решено» один раз; адрес
 * открыт по уже решённому шагу (старая строка колокольчика) — вместо отказа открывается карточка проекта документа.
 */
export function SigningDecision({ id, ...rest }: Props & { id: string | null }) {
  return id === null ? null : <Decision key={id} id={id} {...rest} />;
}

/** Holder of the visa when the server refused a former deputy (`details.reason = replacement_ended`). */
function replacedHolder(failure: unknown): string | null {
  if (!(failure instanceof ApiError) || failure.details["reason"] !== "replacement_ended")
    return null;
  const holder = failure.details["holder"];
  return typeof holder === "string" ? holder : null;
}

type Props = {
  onClose: () => void;
  /** Held by the project card of this very document: there is nowhere to lead, only close and say it */
  onCard?: boolean;
};

function Decision({ id, onClose, onCard = false }: Props & { id: string }) {
  const { t } = useTranslation("approvals");
  const { t: tc } = useTranslation("capabilities");
  const { message } = App.useApp();
  const navigate = useNavigate();
  const { me } = useAuth();
  // SIGN-NEXT-1: список в кэше мог быть прочитан до того, как появился этот шаг, — при открытии читаем его заново
  const list = useListSigningApprovals({ query: { refetchOnMount: "always" } });
  const refresh = useRefreshSigning();
  // Шаги окна сменяют друг друга в одном окне: вопрос «подписать?» и причина отказа не стоят поверх основного
  const [step, setStep] = useState<"main" | "confirm" | "reject">("main");
  const [reason, setReason] = useState("");
  const row = list.data?.items.find((item) => item.id === id);
  const close = () => {
    setStep("main");
    setReason("");
    onClose();
  };
  // One event, one message: the key replaces a repeated toast
  const alreadyDecided = useCallback(() => {
    void message.info({ key: "signing-decided", content: t("common:actionError.already_decided") });
  }, [message, t]);
  const decide = useDecideSigningApproval({
    mutation: {
      onSuccess: () => {
        close();
        void refresh();
        void message.success(t("signing.done"));
      },
      onError: (failure) => {
        // Маршрут закрыт или шаг уже не ваш (коллега успел раньше): то же «Уже решено», что и при открытии
        if (isTerminal(failure)) {
          alreadyDecided();
          close();
          void refresh();
          return;
        }
        // SIGN-DEPUTY-3: a visa for another came in under an open window — read the row again, it says why
        if (failure instanceof ApiError && failure.details["reason"] === "own_deputy_visa") {
          setStep("main");
          void refresh();
          return;
        }
        // SIGN-DEPUTY-3: the recorded signer puts no visa for another — the whole words of EDS
        if (failure instanceof ApiError && failure.details["reason"] === "recorded_signer_visa") {
          void message.error(t("signing.recordedSignerVisa"), 10);
          setStep("main");
          return;
        }
        // SIGN-DEPUTY-1: the substitution ran out under an open window — say who puts the visa now
        const holder = replacedHolder(failure);
        if (holder !== null) {
          void message.info(
            t("signing.replacement_ended", { name: holderNames(tc, [{ name: holder }]) }),
          );
          close();
          void refresh();
          return;
        }
        void message.error(t("signing.failedReason", { reason: reasonText(t, failure) }));
      },
    },
  });
  // Шаг уже решён: свежий ответ списка пришёл, а нашего маршрута в нём нет. По ответу из кэша этого не скажешь.
  const answered = list.isFetchedAfterMount && !list.isFetching && row === undefined;
  const gone = answered && !list.isError && (decide.isIdle || decide.isError);
  const [seen, setSeen] = useState(false);
  if (row !== undefined && !seen) setSeen(true);
  // Opened on a decided step: lead to the document instead of refusing (only for those who can read the project)
  const lead = !onCard && !seen && canSee(me, { resource: "eds.projects" });
  const card = useGetSigningDocument(id, { query: { enabled: gone && lead, retry: false } });
  const project = lead ? card.data?.deal_number : null;
  const settled = gone && (!lead || !card.isPending);
  const handled = useRef(false);
  useEffect(() => {
    if (!settled || handled.current) return;
    handled.current = true;
    void refresh();
    // The window never stays armed: close first, a later navigation wins over the one of `onClose`
    onClose();
    if (project) void navigate(`/eds/projects/${encodeURIComponent(project)}`, { replace: true });
    else alreadyDecided();
  }, [settled, project, navigate, alreadyDecided, refresh, onClose]);
  if (row === undefined) {
    // Список ещё читается или не прочитался: окно уже открыто и говорит, что происходит
    return settled ? null : (
      <FormSheet layer="drawer" wide readOnly title={t("signing.title")} onCancel={close}>
        {answered && list.isError ? (
          <Alert
            type="error"
            showIcon
            role="alert"
            message={t("signing.fileFailed")}
            description={reasonText(t, list.error)}
            action={
              <Button
                onClick={() => {
                  void list.refetch();
                }}
              >
                {t("state.retry")}
              </Button>
            }
          />
        ) : (
          <Skeleton active />
        )}
      </FormSheet>
    );
  }
  // SIGN-DEPUTY-2: the step of a replaced signer; his deputy sees why and has nothing to decide
  const block = row.block ?? null;
  if (block !== null) {
    return (
      <FormSheet layer="drawer" wide readOnly title={row.title} onCancel={close}>
        <SigningBlockNote key={block.signer.id} block={block} />
      </FormSheet>
    );
  }
  const visa = row.action === "visa";
  // SIGN-DEPUTY-3: a signer who endorsed it for another may only refuse
  const bar = row.signature_bar ?? null;
  const yes = visa ? t("signing.approve") : t("signing.sign");
  const no = visa ? t("signing.return") : t("signing.reject");
  const facts = (
    <SigningFacts
      key={`facts-${row.id}`}
      id={row.id}
      amount={row.amount}
      currency={row.currency}
      signing={!visa && bar === null}
    />
  );

  if (step === "reject") {
    return (
      <Dialog
        open
        title={visa ? t("signing.returnTitle") : t("signing.rejectTitle")}
        okLabel={no}
        okDisabled={!reason.trim()}
        loading={decide.isPending}
        danger={!visa}
        onCancel={close}
        onOk={() => {
          decide.mutate({
            id: row.id,
            data: { decision: visa ? "return" : "reject", comment: reason.trim() },
          });
        }}
      >
        <Input.TextArea
          aria-label={t("signing.reason")}
          placeholder={t("signing.reason")}
          value={reason}
          maxLength={4000}
          rows={3}
          onChange={(event) => {
            setReason(event.target.value);
          }}
        />
      </Dialog>
    );
  }
  if (step === "confirm") {
    return (
      <Dialog
        open
        title={`${yes} ${row.title}?`}
        okLabel={yes}
        loading={decide.isPending}
        onCancel={() => {
          setStep("main");
        }}
        onOk={() => {
          decide.mutate({ id: row.id, data: { decision: "approve" } });
        }}
      >
        {facts}
      </Dialog>
    );
  }
  return (
    <FormSheet
      layer="drawer"
      wide
      title={row.title}
      submitLabel={yes}
      saving={decide.isPending}
      noSubmit={bar !== null}
      onCancel={close}
      onSubmit={() => {
        // визу обратимо — решение уходит сразу; подпись — через окно подтверждения
        if (visa) decide.mutate({ id: row.id, data: { decision: "approve" } });
        else setStep("confirm");
      }}
      secondary={
        <Button
          onClick={() => {
            setStep("reject");
          }}
        >
          {no}
        </Button>
      }
    >
      {bar === null ? <p className="pf-hint">{row.step}</p> : <SignatureBarNote bar={bar} />}
      {row.held_by && bar === null ? (
        <p className="pf-hint" data-testid="signing-held">
          {t("signing.heldBy", { name: row.held_by })}
        </p>
      ) : null}
      {visa && row.visa_bars_signature ? (
        <p className="pf-hint" data-testid="visa-bars-signature">
          {t("signing.visaBars")}
        </p>
      ) : null}
      {facts}
      <SigningFile key={`file-${row.id}`} id={row.id} name={row.title} />
    </FormSheet>
  );
}
