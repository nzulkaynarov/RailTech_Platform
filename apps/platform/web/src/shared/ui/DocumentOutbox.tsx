import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Spin } from "antd";
import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { isDocumentChanged } from "../api/documentChanged";
import type { OutboxWindow as OutboxWindowData } from "../api/generated/model";
import { Dialog } from "./Dialog";
import { DocumentChanged } from "./DocumentChanged";
import { ErrorNote } from "./FormParts";
import { OutboxPeople, OutboxWindow, useReplyToText } from "./Outbox";

/**
 * Окно «Отправка» для документа (счёт, договор, акт): описание — решение сервера (`OutboxWindow`: люди контрагента с адресом и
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
  issueOnlyLabel,
  stale = false,
  fact,
  onStale,
  onReopen,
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
  /** Подпись «только выставить» у другого документа («Только выпустить») */
  issueOnlyLabel?: string;
  /** Сервер отклонил отправку: документ изменился, пока окно было открыто */
  stale?: boolean;
  /** Что с документом сейчас — строка окна «Документ изменился» */
  fact?: string | undefined;
  /** Окно не открылось, потому что документа уже нет в этом виде: обновить карточку за окном */
  onStale?: () => void;
  /** «Открыть заново» после `stale`; нет — открывать нечего, только «Закрыть» */
  onReopen?: (() => void) | undefined;
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  const query = useQuery({
    queryKey,
    queryFn: load,
    staleTime: 0,
    gcTime: 0,
  });
  const client = useQueryClient();
  const gone = query.isError && isDocumentChanged(query.error);
  useEffect(() => {
    if (gone) onStale?.();
    // один раз на отказ: колбэк пересоздаётся каждый рендер
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gone]);
  // Человек подписывает то, что видит: фоновое перечитывание (карточка обновилась, вернулись на вкладку) не подменяет
  // показанное и подпись — иначе второе нажатие после потерянного ответа отправило бы письмо ещё раз. Заново — только
  // «Открыть заново».
  const [data, setShown] = useState<OutboxWindowData>();
  if (data === undefined && query.data !== undefined) setShown(query.data);
  const replyTo = useReplyToText(data?.reply_to ?? [], data?.reply_to_company_mailbox ?? false);
  if (gone || stale) {
    return (
      <DocumentChanged
        fact={fact}
        {...(!gone && onReopen
          ? {
              onReopen: () => {
                onReopen();
                setShown(undefined);
                void client.resetQueries({ queryKey });
              },
            }
          : {})}
        onClose={onCancel}
      />
    );
  }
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
        data.reaches_nobody && onIssueOnly
          ? (issueOnlyLabel ?? t("outbox.issueOnly"))
          : (okLabel ?? t("outbox.send"))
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
