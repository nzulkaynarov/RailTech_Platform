import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { DefinitionList } from "./DefinitionList";
import { Dialog } from "./Dialog";
import { ErrorNote } from "./FormParts";

export interface SendRowsProps {
  recipient: ReactNode;
  channel: ReactNode;
  summary: ReactNode;
  /** Выбор, который делается тут же (например, право контакта), — отдельной строкой после «Что уйдёт» */
  extraRows?: { label: ReactNode; value: ReactNode }[];
}

/** Строки отправки «Кому» → «Как» → «Что уйдёт» — одни в окне подтверждения и на шаге «Проверка» формы заявки. */
export function SendRows({ recipient, channel, summary, extraRows = [] }: SendRowsProps) {
  const { t } = useTranslation("ui");
  return (
    <DefinitionList
      items={[
        { label: t("inviteConfirm.to"), value: recipient },
        { label: t("inviteConfirm.how"), value: channel },
        { label: t("inviteConfirm.what"), value: summary },
        ...extraRows,
      ]}
    />
  );
}

/**
 * Подтверждение исходящей отправки (приглашение в Кабинет): те же строки, что в окне отправки КП, — «Кому» → «Как» → что
 * уйдёт, «Отправить» / «Отмена». Свойства нейтральные (получатель, канал, суть), чтобы позже влиться в общее окно «Отправка».
 */
export function SendConfirm({
  title,
  recipient,
  channel,
  summary,
  extraRows = [],
  loading = false,
  error = null,
  onOk,
  onCancel,
}: SendRowsProps & {
  title: string;
  loading?: boolean;
  error?: string | null;
  onOk: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  return (
    <Dialog
      title={title}
      okLabel={t("inviteConfirm.send")}
      loading={loading}
      onOk={onOk}
      onCancel={onCancel}
    >
      <SendRows recipient={recipient} channel={channel} summary={summary} extraRows={extraRows} />
      <ErrorNote message={error} />
    </Dialog>
  );
}

export type InviteVia = "email" | "telegram" | "both";

/** «Как» и «Что уйдёт» для приглашения: адрес и/или мессенджер и текст о том, что получит человек. */
export function useInviteParts(
  via: InviteVia,
  email?: string | null,
  telegram?: string | null,
): { channel: string; summary: string } {
  const { t } = useTranslation("ui");
  const channel = [
    via !== "telegram" ? email : null,
    via !== "email" ? (telegram ?? t("inviteConfirm.telegram")) : null,
  ]
    .filter(Boolean)
    .join(", ");
  return { channel, summary: t(`inviteConfirm.gets.${via}`) };
}

/** Строки приглашения без рамки окна: шаг «Проверка» формы заявки показывает то же, что окно. */
export function InviteRows({
  name,
  email,
  telegram,
  via,
}: {
  name: string;
  email?: string | null;
  telegram?: string | null;
  via: InviteVia;
}) {
  const parts = useInviteParts(via, email, telegram);
  return <SendRows recipient={name} channel={parts.channel} summary={parts.summary} />;
}

/** Приглашение в Кабинет: получатель, куда (адрес или Telegram) и что получит человек — одной строкой. */
export function InviteConfirm({
  name,
  email,
  telegram,
  via,
  extraRows,
  loading,
  error,
  onOk,
  onCancel,
}: {
  name: string;
  email?: string | null;
  telegram?: string | null;
  via: InviteVia;
  extraRows?: { label: ReactNode; value: ReactNode }[];
  loading?: boolean;
  error?: string | null;
  onOk: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  const parts = useInviteParts(via, email, telegram);
  return (
    <SendConfirm
      title={t("inviteConfirm.title")}
      recipient={name}
      channel={parts.channel}
      summary={parts.summary}
      extraRows={extraRows ?? []}
      loading={loading ?? false}
      error={error ?? null}
      onOk={onOk}
      onCancel={onCancel}
    />
  );
}

/** Отзыв приглашения: гасит ссылку и код письма; вошедшего это не касается — для него приостановка доступа. */
export function RevokeInviteConfirm({
  name,
  loading,
  error,
  onOk,
  onCancel,
}: {
  name: string;
  loading?: boolean;
  error?: string | null;
  onOk: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  return (
    <Dialog
      title={t("inviteConfirm.revokeTitle")}
      okLabel={t("inviteConfirm.revokeOk")}
      danger
      loading={loading ?? false}
      onOk={onOk}
      onCancel={onCancel}
    >
      <DefinitionList items={[{ label: t("inviteConfirm.to"), value: name }]} />
      <p className="pf-hint">{t("inviteConfirm.revokeText")}</p>
      <ErrorNote message={error ?? null} />
    </Dialog>
  );
}
