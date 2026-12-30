import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Spin } from "antd";
import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { statusReason, useReasonOf } from "../api/actionError";
import { isDocumentChanged } from "../api/documentChanged";
import { ApiError } from "../api/errors";
import type { OutboxWindow as OutboxWindowData } from "../api/generated/model";
import { useFormat } from "../lib/useFormat";
import { AddPersonLink } from "./AddPersonLink";
import { Dialog } from "./Dialog";
import { DocumentChanged } from "./DocumentChanged";
import { ErrorNote } from "./FormParts";
import { OutboxPeople, OutboxWindow, useReplyToText } from "./Outbox";
import { OutboxContactFix } from "./OutboxContactFix";
import { SignatureLine } from "./SignatureLine";
import { useDocumentSignature } from "./useDocumentSignature";
import { useSignatureSaving } from "./useSignatureSaving";

/**
 * Окно «Отправка» для документа (счёт, договор, акт): описание — решение сервера (`OutboxWindow`: люди контрагента с адресом и
 * каналами, исполнитель, язык), экран правил не имеет. «Отправить» отдаёт `token` описания, которое человек видел: запрос
 * отправки без него или с устаревшим сервер отклоняет. Нет получателей — «Отправить» недоступна.
 */
export function DocumentOutbox({
  reference,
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
  /**
   * О каком документе окно — для журнала: `invoice:12`, `contract:3`, `act:7`; акта ещё нет — `project:<проект>`.
   * Номер не годится: у невыпущенного акта он пустой.
   */
  reference: string;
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
  const { date } = useFormat();
  const reason = useReasonOf("ui");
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
  // Подпись есть только у письма с документом: его адресаты названы сервером (остальным уходит уведомление без неё)
  const mailed = (data?.recipients ?? []).flatMap((person) =>
    person.document_letter && person.address ? [person.address] : [],
  );
  const signature = useDocumentSignature({
    to: mailed,
    language: data?.language ?? "ru",
    executorId: data?.signature_executor_id,
  });
  const signatureSaving = useSignatureSaving();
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
  // Нет права отправлять — не «не удалось, повторите», а причина, кто может и что сделать (WAY-OUT).
  const loadFailure = (failure: unknown) => {
    if (statusReason(failure) !== "forbidden") return t("outbox.loadFailed");
    const holders = failure instanceof ApiError && failure.whoCan?.some((p) => !p.assign);
    return holders ? `${reason(failure)} ${t("outbox.askHolder")}` : reason(failure);
  };
  if (!data) {
    return (
      <Dialog title={title(undefined)} onCancel={onCancel}>
        {query.isError ? (
          <ErrorNote message={loadFailure(query.error)} />
        ) : (
          <span role="status">
            <Spin size="small" /> {t("outbox.loading")}
          </span>
        )}
      </Dialog>
    );
  }
  const lost = data.unreachable.length ? (
    <ul className="pf-outbox-people pf-outbox-lost">
      {data.unreachable.map((person) => (
        <li key={`${person.name}:${person.address}`}>
          {t(
            person.sees_in_portal
              ? person.address
                ? "outbox.portalOnlyAddress"
                : "outbox.portalOnly"
              : person.address
                ? "outbox.unreachableAddress"
                : "outbox.unreachable",
            { name: person.name, address: person.address },
          )}
        </li>
      ))}
    </ul>
  ) : null;
  // Человек с почтой, которому письмо не идёт: он не в получателях документов сделки — сказано, что изменить и где
  const addressSkipped = data.unreachable.some((person) => person.address);
  // Письмо есть — только тогда есть вложение и «Ответ придёт».
  const letter = !data.reaches_nobody && data.attachment_pdf;
  return (
    <OutboxWindow
      title={title(data)}
      okLabel={
        data.reaches_nobody && onIssueOnly
          ? (issueOnlyLabel ?? t("outbox.issueOnly"))
          : (okLabel ?? t("outbox.send"))
      }
      okDisabled={(data.reaches_nobody && !onIssueOnly) || signatureSaving}
      loading={loading}
      error={error}
      onOk={() => {
        if (data.reaches_nobody && onIssueOnly) onIssueOnly();
        else onOk(data.token);
      }}
      onCancel={onCancel}
      recipient={
        <>
          {data.reaches_nobody ? (
            <>
              {t("outbox.noRecipients")}
              {data.company_id != null ? (
                <>
                  {" "}
                  <AddPersonLink
                    companyId={data.company_id}
                    label={t("outbox.addPerson")}
                    onClick={onCancel}
                    after={t("outbox.returnAfterAdding")}
                  />
                </>
              ) : null}
            </>
          ) : (
            <OutboxPeople people={data.recipients} />
          )}
          {lost}
          {addressSkipped ? (
            <OutboxContactFix
              key={data.request_number ?? ""}
              requestNumber={data.request_number}
              onChanged={() => {
                // a new contact means new recipients and a new token: the window reads itself again
                setShown(undefined);
                void client.resetQueries({ queryKey });
              }}
            />
          ) : null}
        </>
      }
      from={data.from_name || t("outbox.fromCompany")}
      replyTo={letter ? replyTo : undefined}
      signature={
        !data.reaches_nobody && mailed.length > 0 ? (
          <span className="pf-sigline">
            <SignatureLine
              {...signature}
              to={mailed}
              about={{ kind: "outgoing_document", id: reference }}
              label={false}
            />
            {signature.preview?.selected ? <span>{t("signatureLine.inLetter")}</span> : null}
          </span>
        ) : undefined
      }
      language={t(`outbox.languages.${data.language}`, data.language)}
      file={letter ? pdf : undefined}
      note={
        data.last_sent_on ? (
          <p className="pf-hint" role="note">
            {t("outbox.sentBefore", { date: date(data.last_sent_on) })}
          </p>
        ) : null
      }
    />
  );
}
