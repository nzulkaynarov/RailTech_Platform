import { useQuery } from "@tanstack/react-query";
import { Spin } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { OutboxWindow as OutboxWindowData } from "../api/generated/model";
import { Dialog } from "./Dialog";
import { ErrorNote } from "./FormParts";
import { OutboxWindow } from "./Outbox";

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
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  const query = useQuery({
    queryKey: ["outbox-window", ...queryKey],
    queryFn: load,
    staleTime: 0,
    gcTime: 0,
  });
  const data = query.data;
  if (!data) {
    return (
      <Dialog title={title(undefined)} onCancel={onCancel}>
        {query.isError ? (
          <ErrorNote message={t("outbox.loadFailed")} />
        ) : (
          <Spin tip={t("outbox.loading")} />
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
      okLabel={okLabel ?? t("outbox.send")}
      okDisabled={data.reaches_nobody}
      loading={loading}
      error={error}
      onOk={() => {
        onOk(data.token);
      }}
      onCancel={onCancel}
      recipient={
        data.reaches_nobody ? (
          t("outbox.noRecipients")
        ) : (
          <ul className="pf-outbox-people">
            {data.recipients.map((person) => (
              <li key={`${person.name}:${person.address}`}>
                {person.name}
                {person.address ? <span className="pf-hint"> · {person.address}</span> : null}
              </li>
            ))}
          </ul>
        )
      }
      channel={channels}
      from={data.from_name || t("outbox.fromCompany")}
      replyTo={[
        ...data.reply_to,
        ...(data.reply_to_company_mailbox ? [t("outbox.replyMailbox")] : []),
      ].join(", ")}
      language={t(`outbox.languages.${data.language}`, data.language)}
      file={pdf}
    />
  );
}
