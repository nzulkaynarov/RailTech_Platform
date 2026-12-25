import { App, Button, Input } from "antd";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  useDecideSigningApproval,
  useListSigningApprovals,
} from "../../../shared/api/generated/platform-bff";
import { Dialog } from "../../../shared/ui/Dialog";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { reasonText } from "../documents/errors";
import { useRefreshSigning } from "../refreshKeys";
import { SigningFacts, SigningFile } from "./SigningDocument";

/**
 * Решение по подписи или визе документа ERP (SIGN-4, ГЛ-1): строка «Подписать …» / «Завизировать …» очереди открывает это окно
 * по адресу `/dashboard/queue?signing=<маршрут>`. Окно показывает, что визируют и подписывают: клиент, номер, сумма и
 * сам документ. «Подписать» — с подтверждением (подпись необратима); «Согласовать» (виза) —
 * один клик без окна (CONFIRM-TRIM: виза обратима, автор получит замечание, если что); «Отказать» или
 * «Вернуть с замечанием» — с причиной, её увидит автор. Шага уже нет в списке (решили без вас) — окно закрывается само.
 */
export function SigningDecision({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { t } = useTranslation("approvals");
  const { message } = App.useApp();
  const list = useListSigningApprovals({ query: { enabled: id !== null } });
  const refresh = useRefreshSigning();
  // Шаги окна сменяют друг друга в одном окне: вопрос «подписать?» и причина отказа не стоят поверх основного
  const [step, setStep] = useState<"main" | "confirm" | "reject">("main");
  const [reason, setReason] = useState("");
  const row = id === null ? undefined : list.data?.items.find((item) => item.id === id);
  const close = () => {
    setStep("main");
    setReason("");
    onClose();
  };
  const decide = useDecideSigningApproval({
    mutation: {
      onSuccess: () => {
        close();
        void refresh();
        void message.success(t("signing.done"));
      },
      onError: (failure) => {
        void message.error(t("signing.failedReason", { reason: reasonText(t, failure) }));
      },
    },
  });
  // Шаг уже решён: список ответил, а нашего маршрута в нём нет
  const gone = id !== null && list.data !== undefined && row === undefined;
  useEffect(() => {
    if (gone) onClose();
  }, [gone, onClose]);
  if (id === null || row === undefined) return null;
  const visa = row.action === "visa";
  const yes = visa ? t("signing.approve") : t("signing.sign");
  const no = visa ? t("signing.return") : t("signing.reject");
  const facts = (
    <SigningFacts key={row.id} id={row.id} amount={row.amount} currency={row.currency} />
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
      <p className="pf-hint">{row.step}</p>
      {facts}
      <SigningFile key={row.id} id={row.id} name={row.title} />
    </FormSheet>
  );
}
