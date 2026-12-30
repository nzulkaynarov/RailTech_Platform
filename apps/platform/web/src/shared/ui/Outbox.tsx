import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { DefinitionList } from "./DefinitionList";
import { Dialog } from "./Dialog";
import { ErrorNote } from "./FormParts";

export interface OutboxRow {
  label: ReactNode;
  value: ReactNode;
}

export interface OutboxRowsProps {
  /** «Кому»: люди контрагента */
  recipient: ReactNode;
  /** «Как»: почта, Кабинет, Telegram; нет — каналы названы рядом с каждым человеком в «Кому» */
  channel?: ReactNode;
  /** «От кого»: исполнитель; нет — подпишет компания */
  from?: ReactNode;
  /** «Ответ придёт»: адрес менеджера и входящий ящик компании */
  replyTo?: ReactNode;
  /** «Подпись» письма: набор и переключатель; только когда письмо уходит почтой */
  signature?: ReactNode;
  /** «Язык» письма */
  language?: ReactNode;
  /** «Что уйдёт»: суть сообщения (приглашение) */
  summary?: ReactNode;
  /** «Файл»: PDF, который виден до отправки */
  file?: ReactNode;
  /** Выбор, который делается тут же (право контакта, документы товара) — отдельными строками после основных */
  extraRows?: OutboxRow[];
}

/** «Кому»: один и тот же вид у КП, счёта и договора — имя и адрес получателя. */
export function OutboxPeople({
  people,
}: {
  people: readonly { name: string; address?: string | null; channels?: readonly string[] }[];
}) {
  const { t } = useTranslation("ui");
  return (
    <ul className="pf-outbox-people">
      {people.map((person) => (
        <li key={`${person.name}:${person.address ?? ""}`}>
          {person.name}
          {person.address ? <span className="pf-hint"> · {person.address}</span> : null}
          {person.channels?.length ? (
            <span className="pf-hint pf-outbox-channels">
              {person.channels
                .map((channel) => t(`outbox.channels.${channel}`, channel))
                .join(", ")}
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** «Ответ придёт»: адрес менеджера сделки и входящий ящик компании — одна строка у всех документов. */
export function useReplyToText(replyTo: readonly string[], companyMailbox: boolean): string {
  const { t } = useTranslation("ui");
  return [...replyTo, ...(companyMailbox ? [t("outbox.replyMailbox")] : [])].join(", ");
}

/**
 * Строки окна «Отправка» — одни для всего исходящего контрагенту (КП, счёт, договор, приглашение) и на шаге «Проверка» формы
 * заявки: «Кому» → «Как» → «От кого» → «Язык» → «Что уйдёт» → «Файл». Пустые необязательные строки не показываются.
 */
export function OutboxRows({
  recipient,
  channel,
  from,
  replyTo,
  signature,
  language,
  summary,
  file,
  extraRows = [],
}: OutboxRowsProps) {
  const { t } = useTranslation("ui");
  const optional = (label: string, value: ReactNode | undefined): OutboxRow[] =>
    value === undefined || value === null ? [] : [{ label, value }];
  return (
    <DefinitionList
      items={[
        { label: t("outbox.to"), value: recipient },
        ...optional(t("outbox.how"), channel),
        ...optional(t("outbox.from"), from),
        ...optional(t("outbox.replyTo"), replyTo),
        ...optional(t("signatureLine.label"), signature),
        ...optional(t("outbox.language"), language),
        ...optional(t("outbox.what"), summary),
        ...optional(t("outbox.file"), file),
        ...extraRows,
      ]}
    />
  );
}

/**
 * Окно «Отправка» — единственное подтверждение исходящего контрагенту (DECISIONS 2026-12-15): что уходит (PDF виден), кому,
 * как, от кого, на каком языке; «Отправить» / «Отмена». Письмо необратимо, поэтому запрос отправки уходит только из `onOk`.
 */
export function OutboxWindow({
  title,
  open = true,
  okLabel,
  okDisabled = false,
  loading = false,
  error = null,
  onOk,
  onCancel,
  note,
  ...rows
}: OutboxRowsProps & {
  /** Под строками: что переспросить перед отправкой («уже отправляли …») */
  note?: ReactNode;
  title: string;
  open?: boolean;
  okLabel?: string;
  okDisabled?: boolean;
  loading?: boolean;
  error?: string | null;
  onOk: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  return (
    <Dialog
      open={open}
      title={title}
      okLabel={okLabel ?? t("outbox.send")}
      okDisabled={okDisabled}
      loading={loading}
      onOk={onOk}
      onCancel={onCancel}
    >
      <OutboxRows {...rows} />
      {note}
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
  return <OutboxRows recipient={name} channel={parts.channel} summary={parts.summary} />;
}

/** Окно «Отправка» для приглашения в Кабинет: получатель, куда (адрес или Telegram) и что получит человек. */
export function InviteWindow({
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
  extraRows?: OutboxRow[];
  loading?: boolean;
  error?: string | null;
  onOk: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  const parts = useInviteParts(via, email, telegram);
  return (
    <OutboxWindow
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
