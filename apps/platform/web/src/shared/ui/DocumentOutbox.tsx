import { useQuery } from "@tanstack/react-query";
import { Spin } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { OutboxWindow as OutboxWindowData } from "../api/generated/model";
import { Dialog } from "./Dialog";
import { ErrorNote } from "./FormParts";
import { OutboxPeople, OutboxWindow, useReplyToText } from "./Outbox";

/**
 * Окно «Отправка» для документа (счёт, договор): описание — решение сервера (`OutboxWindow`: люди контрагента с адресом и
 * каналами, исполнитель, язык), экран правил не имеет. «Отправить» отдаёт `token` описания, которое человек видел: запрос
 * отправки без него или с устаревшим сервер отклоняет. Нет получателей — «Отправить» недоступна.
 */
export function DocumentOutbox({
  queryKey,
  load,
  title,
  okLabel,
  pdf,
  loading = false,
  error = null,
  onOk,
  onIssueOnly,
  onCancel,
}: {
  queryKey: readonly unknown[];
  load: () => Promise<OutboxWindowData>;
  title: (window: OutboxWindowData | undefined) => string;
  okLabel?: string;
  /** Ссылка на PDF, который уйдёт вложением (виден до отправки) */
  pdf: ReactNode;
  loading?: boolean;
  error?: string | null;
  onOk: (token: string) => void;
  /**
   * Отправлять некому: окно даёт «Только выставить» вместо «Отправить» — документ выставляется без отправки, клиент
   * его не получает и не видит.
   */
  onIssueOnly?: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  const query = useQuery({
    queryKey,
    queryFn: load,
    staleTime: 0,
    gcTime: 0,
  });
  const data = query.data;
  const replyTo = useReplyToText(data?.reply_to ?? [], data?.reply_to_company_mailbox ?? false);
  if (!data) {
    return (
      <Dialog title={title(undefined)} onCancel={onCancel}>
        {query.isError ? (
          <ErrorNote message={t("outbox.loadFailed")} />
        ) : (
          <span role="status">
            <Spin size="small" /> {t("outbox.loading")}
          </span>
        )}
      </Dialog>
    );
  }
  const channels = data.channels
    .map((channel) => t(`outbox.channels.${channel}`, channel))
    .join(", ");
  return (
    <OutboxWindow
      title={title(data)}
      okLabel={
        data.reaches_nobody && onIssueOnly ? t("outbox.issueOnly") : (okLabel ?? t("outbox.send"))
      }
      okDisabled={data.reaches_nobody && !onIssueOnly}
      loading={loading}
      error={error}
      onOk={() => {
        if (data.reaches_nobody && onIssueOnly) onIssueOnly();
        else onOk(data.token);
      }}
      onCancel={onCancel}
      recipient={
        data.reaches_nobody ? t("outbox.noRecipients") : <OutboxPeople people={data.recipients} />
      }
      channel={channels}
      from={data.from_name || t("outbox.fromCompany")}
      replyTo={replyTo}
      language={t(`outbox.languages.${data.language}`, data.language)}
      file={pdf}
    />
  );
}
