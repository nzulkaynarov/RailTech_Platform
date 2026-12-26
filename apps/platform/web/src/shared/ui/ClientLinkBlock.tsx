import { App, Button, Card, Typography } from "antd";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";

import { useActionError } from "../api/actionError";
import { ApiError } from "../api/errors";
import { useFormat } from "../lib/useFormat";
import type { ClientLinkKind, ClientLinkRow, ClientLinkState } from "./clientLinkState";
import { useConfirmAction } from "./useConfirmAction";
import "../../modules/eds/decision/decision.css";

interface Props {
  kind: ClientLinkKind;
  state: ClientLinkState;
  /** Когда гаснет самая поздняя живая ссылка; нет — «Ссылка действует.» */
  expiresAt: string | null;
  rows: readonly ClientLinkRow[];
  canRevoke: boolean;
  /** Отзыв на сервере; ошибка — отказ (сообщение показывает блок), успех — обновить данные экрана. */
  onRevoke: () => Promise<unknown>;
  /** Сервер отказал в отзыве (права сняли, ссылка уже другая): обновить данные экрана, чтобы кнопка не вводила в заблуждение */
  onRefused?: () => void;
  /** WAY-OUT-3: «Отправить ещё раз» — открывает окно «Отправка» документа; нет — отправить сейчас нельзя или некому. */
  onResend?: () => void;
}

/** «Открыть» из уведомления «ссылка отозвана» (`?focus=client-link`): блок сразу виден. */
export const CLIENT_LINK_FOCUS = "client-link";

/**
 * Ссылка клиента на документ в Кабинете (ДК-1, ДК-3б): действует ли, кому ушла (адрес замаскирован), открывал ли клиент.
 * Тот, кто отправляет документ, может её отозвать — клиент по ней увидит только «ссылка отозвана»; новая отправка даёт
 * новую ссылку. Отзыв необратим для этой ссылки, поэтому спрашиваем один раз. Один блок для КП, договора, счёта и акта.
 */
export function ClientLinkBlock({
  kind,
  state,
  expiresAt,
  rows,
  canRevoke,
  onRevoke,
  onRefused,
  onResend,
}: Props) {
  const { t } = useTranslation("ui");
  // ДК-5: у запроса цены и заказа поставщику получатель — партнёр, а не клиент: свои слова в заголовке и строках
  const partner = kind === "price_request" || kind === "supplier_order";
  const who = partner ? "partner" : undefined;
  const { date } = useFormat();
  const { message } = App.useApp();
  const fail = useActionError("ui", t("clientLink.failed"), { grantors: true });
  const confirmAction = useConfirmAction();
  const [busy, setBusy] = useState(false);

  const confirmRevoke = () => {
    confirmAction({
      action: t("clientLink.confirmAction"),
      object: t("clientLink.confirmObject", { context: kind }),
      summary: t("clientLink.confirmText", {
        context: partner ? "partner" : kind === "quote" ? "quote" : "",
      }),
      danger: true,
      onConfirm: () => {
        setBusy(true);
        onRevoke()
          .then(() => {
            void message.success(t("clientLink.done"));
          })
          .catch((error: unknown) => {
            // причина отказа словами (СНАБ-1): «Не удалось отозвать ссылку: это действие не положено вашей роли»
            fail(error);
            if (error instanceof ApiError && (error.status === 403 || error.status === 409))
              onRefused?.();
          })
          .finally(() => {
            setBusy(false);
          });
      },
    });
  };

  // A recipient whose link is revoked or expired and who has no working one
  const dead = (value: ClientLinkState | undefined) => value === "revoked" || value === "expired";
  const lost =
    dead(state) ||
    rows.some(
      (row) =>
        dead(row.state) &&
        !rows.some((other) => other.hint === row.hint && other.state === "active"),
    );
  const resend = lost ? onResend : undefined;
  const focused = useSearchParams()[0].get("focus") === CLIENT_LINK_FOCUS;
  const block = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // jsdom has no scrollIntoView
    if (focused && typeof block.current?.scrollIntoView === "function")
      block.current.scrollIntoView({ block: "center" });
  }, [focused]);

  // «Ссылки нет» — только у state=none; живая ссылка без срока — просто «действует».
  const line =
    state === "revoked"
      ? // «a new send gives a new link» is said only where the send stands below
        t(onResend ? "clientLink.state.revoked" : "clientLink.state.revokedPlain", {
          context: partner ? "partner" : "",
          ...(onResend && kind === "quote" ? { context: "quote" } : {}),
        })
      : state !== "active"
        ? t(`clientLink.state.${state}`)
        : expiresAt
          ? t("clientLink.state.active", { date: date(expiresAt, "date") })
          : t("clientLink.state.activeNoDate");
  const several = rows.length > 1;
  const failed = rows.some((row) => row.failure);
  return (
    <Card
      ref={block}
      size="small"
      title={<h2 className="pf-dec-title">{t("clientLink.title", { context: who })}</h2>}
    >
      {/* ссылка, которую не удалось доставить, гаснет сама — «отозвана» о ней было бы неправдой */}
      {failed && state !== "active" ? null : <p className="pf-dec-note">{line}</p>}
      {rows.map((row) => (
        <div key={row.key} className={several ? "pf-link-lines pf-doc-link-row" : "pf-link-lines"}>
          {row.hint ? <p className="pf-hint">{t("clientLink.to", { to: row.hint })}</p> : null}
          {row.sentAt ? (
            <p className="pf-hint">
              {t("clientLink.sent", { date: date(row.sentAt, "datetime") })}
            </p>
          ) : null}
          {row.failure ? (
            <div role="status">
              <p className="pf-hint">
                <Typography.Text type="danger" className="pf-inherit-size">
                  {t("clientLink.undelivered", {
                    reason: t(`clientLink.failure.${failureKey(row.failure)}`),
                  })}
                </Typography.Text>
              </p>
            </div>
          ) : null}
          {state !== "none" && !row.failure ? (
            <p className="pf-hint">
              {row.openedAt
                ? t("clientLink.opened", { date: date(row.openedAt, "datetime"), context: who })
                : t("clientLink.notOpened", { context: who })}
            </p>
          ) : null}
          {several && !row.failure && row.state && row.state !== "active" ? (
            <p className="pf-hint">{t(`clientLink.rowState.${row.state}`)}</p>
          ) : null}
        </div>
      ))}
      {resend || canRevoke ? (
        <div className="pf-dec-row">
          {resend ? (
            <Button type="primary" onClick={resend}>
              {t("clientLink.resend")}
            </Button>
          ) : null}
          {canRevoke ? (
            <Button danger loading={busy} onClick={confirmRevoke}>
              {t("clientLink.revoke")}
            </Button>
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}

const FAILURES = [
  "no_linked_telegram",
  "bot_blocked",
  "bot_not_configured",
  "telegram_rejected",
  "link_unavailable",
  "delivery_exhausted",
  "queue_unavailable",
  "mail_not_accepted",
  "mailbox_not_found",
  "mailbox_full",
  "domain_not_found",
  "rejected",
] as const;

/** Причина словами; незнакомый код (новый отказ почты или бота) — общими. */
function failureKey(code: string) {
  return FAILURES.find((known) => known === code) ?? "other";
}

/** Список ссылок не загрузился: блок не пропадает молча — сотрудник должен знать, что ссылки могли уйти. */
export function ClientLinkLoadError({
  onRetry,
  partner = false,
}: {
  onRetry: () => void;
  partner?: boolean;
}) {
  const { t } = useTranslation("ui");
  const context = partner ? "partner" : undefined;
  return (
    <Card
      size="small"
      title={<h2 className="pf-dec-title">{t("clientLink.title", { context })}</h2>}
    >
      <p className="pf-dec-note" role="alert">
        {t("clientLink.loadFailed", { context })}
      </p>
      <div className="pf-dec-row">
        <Button onClick={onRetry}>{t("clientLink.retry")}</Button>
      </div>
    </Card>
  );
}
