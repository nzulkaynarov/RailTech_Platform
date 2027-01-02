import { Alert, App, Button, Input, InputNumber, Select } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type {
  ListMailLogStatus,
  MailLogItemStatus,
  SmtpCheck,
  SmtpConnector,
} from "../../../shared/api/generated/model";
import {
  useCheckSmtp,
  useGetSmtpConnector,
  useListMailLog,
  useSaveSmtpConnector,
  useSendSmtpTest,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { bounceReason } from "../../../shared/lib/bounceReason";
import { StatusTag } from "../../../shared/ui/StatusTag";
import {
  ActionForm,
  ActionToggle,
  ErrorNote,
  Field,
  Masked,
  PanelState,
  PanelTitle,
} from "./parts";
import { InboundMailBlock } from "./InboundMailBlock";
import { MissedMail } from "./MissedMail";
import { usePurposeWords } from "./purpose";
import { useRefreshIntegrations } from "./refresh";
import { ExternalLinks } from "./OpenLinks";
import { mailLinks } from "./serviceLinks";

const MAIL_STATUSES: readonly MailLogItemStatus[] = ["queued", "sent", "failed", "skipped_no_smtp"];
const SECURITY = ["starttls", "ssl", "none"] as const;
/** Сколько ждать итога «Проверить отправку»: опрос журнала раз в 2 с, не дольше минуты. */
const TEST_POLL_MS = 2000;
const TEST_WAIT_MS = 60_000;

/** Код причины из журнала (`rejected: SMTP 550`) → словами; неизвестный код — общая формулировка, а не сырой код. */
function useReason() {
  const { t, i18n } = useTranslation("integrations");
  return (error: string) => {
    const [code = "", ...rest] = error.split(":");
    const key = `mail.reason.${code.trim()}`;
    if (!i18n.exists(key, { ns: "integrations" })) return t("mail.reason.other");
    // «SMTP 550» → «ответ сервера 550»: код ответа остаётся, технического слова нет
    const reply = /\b(\d{3})\b/.exec(rest.join(":"))?.[1];
    return reply ? `${t(key)} (${t("mail.reason.detail", { code: reply })})` : t(key);
  };
}

/** «Проверить связь»: the outcome in our words; the server's own name and timing sit under «Подробности» unless all is well. */
function CheckResult({ data, username }: { data: SmtpCheck; username: string | null }) {
  const { t } = useTranslation("integrations");
  const details = t("mail.check.details", { server: data.server, ms: data.latency_ms });
  const noLogin = !data.authenticated && !username;
  return (
    <Alert
      type={data.authenticated ? "success" : "error"}
      showIcon
      role="status"
      message={t(
        data.authenticated ? "mail.check.ok" : noLogin ? "mail.check.noLogin" : "mail.check.noAuth",
      )}
      description={
        data.authenticated ? (
          details
        ) : (
          <details>
            <summary>{t("mail.check.more")}</summary>
            {details}
          </details>
        )
      }
    />
  );
}

function SettingsForm({ smtp, onDone }: { smtp: SmtpConnector; onDone: () => void }) {
  const { t } = useTranslation("integrations");
  const { message } = App.useApp();
  const refresh = useRefreshIntegrations();
  const [host, setHost] = useState(smtp.host);
  const [port, setPort] = useState<number | null>(smtp.port);
  const [security, setSecurity] = useState<(typeof SECURITY)[number]>(smtp.security);
  const [fromEmail, setFromEmail] = useState(smtp.from_email);
  const [fromName, setFromName] = useState(smtp.from_name);
  const [username, setUsername] = useState(smtp.username);
  const [smtpPassword, setSmtpPassword] = useState("");
  const save = useSaveSmtpConnector({
    mutation: {
      onSuccess: () => {
        refresh();
        void message.success(t("mail.settings.saved"));
        onDone();
      },
    },
  });
  return (
    <ActionForm
      id="smtp"
      title={t("mail.settings.title")}
      submitLabel={t("mail.settings.submit")}
      pending={save.isPending}
      error={save.error}
      invalid={host.trim() === "" || port === null}
      onCancel={onDone}
      onSubmit={(password) => {
        save.mutate({
          data: {
            host: host.trim(),
            port: port ?? 587,
            security,
            from_email: fromEmail.trim(),
            from_name: fromName.trim(),
            username: username.trim() === "" ? null : username.trim(),
            smtp_password: smtpPassword === "" ? null : smtpPassword,
            password,
          },
        });
      }}
    >
      <Field id="smtp-host" label={t("mail.settings.host")}>
        <Input
          id="smtp-host"
          value={host}
          autoComplete="off"
          onChange={(event) => {
            setHost(event.target.value);
          }}
        />
      </Field>
      <div className="pf-int-row">
        <Field id="smtp-port" label={t("mail.settings.port")}>
          <InputNumber
            id="smtp-port"
            min={1}
            max={65535}
            value={port}
            onChange={(value) => {
              setPort(value);
            }}
          />
        </Field>
        <Field id="smtp-security" label={t("mail.settings.security")}>
          <Select
            id="smtp-security"
            value={security}
            style={{ minWidth: 160 }}
            options={SECURITY.map((value) => ({
              value,
              label: t(`mail.settings.securityValue.${value}`),
            }))}
            onChange={setSecurity}
          />
        </Field>
      </div>
      <Field id="smtp-from-email" label={t("mail.settings.fromEmail")}>
        <Input
          id="smtp-from-email"
          value={fromEmail}
          inputMode="email"
          autoComplete="off"
          onChange={(event) => {
            setFromEmail(event.target.value);
          }}
        />
      </Field>
      <Field id="smtp-from-name" label={t("mail.settings.fromName")}>
        <Input
          id="smtp-from-name"
          value={fromName}
          autoComplete="off"
          onChange={(event) => {
            setFromName(event.target.value);
          }}
        />
      </Field>
      <Field id="smtp-username" label={t("mail.settings.username")}>
        <Input
          id="smtp-username"
          value={username}
          autoComplete="off"
          onChange={(event) => {
            setUsername(event.target.value);
          }}
        />
      </Field>
      <Field
        id="smtp-password-value"
        label={t("mail.settings.smtpPassword")}
        hint={t("mail.settings.smtpPasswordHint")}
      >
        <Input
          id="smtp-password-value"
          type="password"
          autoComplete="off"
          value={smtpPassword}
          onChange={(event) => {
            setSmtpPassword(event.target.value);
          }}
        />
      </Field>
    </ActionForm>
  );
}

function MailLog() {
  const { t } = useTranslation("integrations");
  const { date } = useFormat();
  const reason = useReason();
  const purpose = usePurposeWords();
  const [status, setStatus] = useState<ListMailLogStatus | "all">("all");
  const log = useListMailLog({ limit: 20, ...(status === "all" ? {} : { status }) });
  return (
    <section className="pf-int-block" aria-labelledby="mail-log-title">
      <h4 id="mail-log-title">{t("mail.log.title")}</h4>
      <Field id="mail-log-status" label={t("mail.log.filter")}>
        <Select
          id="mail-log-status"
          value={status}
          style={{ maxWidth: 240 }}
          options={[
            { value: "all", label: t("mail.log.all") },
            ...MAIL_STATUSES.map((value) => ({ value, label: t(`mail.log.status.${value}`) })),
          ]}
          onChange={setStatus}
        />
      </Field>
      <PanelState query={log}>
        {(data) =>
          data.items.length === 0 ? (
            <p className="pf-hint" style={{ margin: 0 }}>
              {t("mail.log.empty")}
            </p>
          ) : (
            <ul className="pf-int-list" aria-label={t("mail.log.title")}>
              {data.items.map((row) => (
                <li key={row.id}>
                  <div className="pf-int-item-head">
                    <span className="pf-int-item-title">{row.subject}</span>
                    <StatusTag kind="mail" status={row.refusal_reason ? "failed" : row.status}>
                      {row.cancelled_at
                        ? t("mail.log.cancelled")
                        : row.refusal_reason
                          ? t("mail.log.notReached")
                          : t(`mail.log.status.${row.status}`)}
                    </StatusTag>
                  </div>
                  <p className="pf-int-sub">
                    {t(`mail.log.source.${row.source}`)} · {purpose(row.purpose ?? row.template)}
                    {row.attachments > 0
                      ? ` · ${t("mail.log.attachments", { count: row.attachments })}`
                      : ""}
                  </p>
                  <p className="pf-int-sub">
                    {row.to_email} · {date(row.sent_at ?? row.created_at, "datetime")}
                  </p>
                  {row.cancelled_at ? (
                    <p className="pf-int-sub">
                      {t("mail.log.cancelledBy", {
                        name: row.cancelled_by_name ?? "—",
                        at: date(row.cancelled_at, "datetime"),
                      })}
                    </p>
                  ) : row.error ? (
                    <p className="pf-int-sub">
                      {t("mail.log.error", { error: reason(row.error) })}
                    </p>
                  ) : null}
                  {row.refusal_reason ? (
                    <p className="pf-int-sub">
                      {t("mail.log.bounce", { reason: bounceReason(t, row.refusal_reason) })}
                      {row.bounce ? ` · ${date(row.bounce.at, "datetime")}` : ""}
                    </p>
                  ) : row.bounce ? (
                    <p className="pf-int-sub">
                      {t(row.bounce_address ? "mail.log.reportFor" : "mail.log.report", {
                        address: row.bounce_address,
                        reason: bounceReason(t, row.bounce.reason),
                      })}{" "}
                      · {date(row.bounce.at, "datetime")}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
          )
        }
      </PanelState>
    </section>
  );
}

/** Итог «Проверить отправку» словами: строка журнала тестового письма, пока она в очереди — опрос. */
function TestResult({ id, email }: { id: number; email: string }) {
  const { t } = useTranslation("integrations");
  const reason = useReason();
  const [startedAt] = useState(() => Date.now());
  const log = useListMailLog(
    { limit: 20 },
    {
      query: {
        refetchInterval: (query) => {
          const row = query.state.data?.items.find((item) => item.id === id);
          const waiting = !row || row.status === "queued";
          return waiting && Date.now() - startedAt < TEST_WAIT_MS ? TEST_POLL_MS : false;
        },
      },
    },
  );
  const row = log.data?.items.find((item) => item.id === id);
  if (!row || row.status === "queued") {
    const late = log.dataUpdatedAt - startedAt >= TEST_WAIT_MS;
    return (
      <Alert
        type="info"
        showIcon
        role="status"
        message={t(late ? "mail.test.late" : "mail.test.waiting", { email })}
        description={row?.error ? t("mail.log.error", { error: reason(row.error) }) : undefined}
      />
    );
  }
  if (row.status === "sent") {
    return <Alert type="success" showIcon role="status" message={t("mail.test.sent", { email })} />;
  }
  return (
    <Alert
      type="error"
      showIcon
      role="status"
      message={t("mail.test.failed", { email })}
      description={row.error ? t("mail.log.error", { error: reason(row.error) }) : undefined}
    />
  );
}

function MailBody({ smtp, editable }: { smtp: SmtpConnector; editable: boolean }) {
  const { t } = useTranslation("integrations");
  const refresh = useRefreshIntegrations();
  const [open, setOpen] = useState(false);
  const check = useCheckSmtp({
    mutation: {
      onSuccess: () => {
        refresh();
      },
    },
  });
  const test = useSendSmtpTest({
    mutation: {
      onSuccess: () => {
        refresh();
      },
    },
  });
  // СЦ-3: письма, не ушедшие, пока почта не была настроена, — сначала список, что и кому уйдёт
  const [waiting, setWaiting] = useState(false);
  const missedCount = smtp.missed ?? 0;
  // Письма документов (КП, с вложением) пачкой не уходят — документ отправляют из его карточки через окно
  const documentsCount = smtp.documents_missed ?? 0;
  return (
    <div className="pf-panel-stack">
      <DefinitionList
        items={[
          {
            label: t("mail.state"),
            value: smtp.configured ? t("mail.stateValue.configured") : t("mail.stateValue.none"),
          },
          {
            label: t("mail.server"),
            value: smtp.host ? `${smtp.host}:${String(smtp.port)}` : null,
          },
          {
            label: t("mail.settings.security"),
            value: smtp.host ? t(`mail.settings.securityValue.${smtp.security}`) : null,
          },
          { label: t("mail.settings.fromEmail"), value: smtp.from_email },
          { label: t("mail.settings.fromName"), value: smtp.from_name },
          { label: t("mail.settings.username"), value: smtp.username },
          {
            label: t("mail.settings.smtpPassword"),
            value: <Masked configured={smtp.password_configured} last4={smtp.password_last4} />,
          },
        ]}
      />
      {!smtp.secrets_enabled ? (
        <Alert type="info" showIcon message={t("common.secretsOff")} />
      ) : null}
      {editable && smtp.configured && missedCount > 0 ? (
        <Alert
          type="info"
          showIcon
          role="status"
          message={t("mail.missed", { count: missedCount })}
          action={
            <Button
              size="small"
              onClick={() => {
                setWaiting(true);
              }}
            >
              {t("mail.missedShow")}
            </Button>
          }
        />
      ) : null}
      {editable && smtp.configured && documentsCount > 0 ? (
        <Alert
          type="info"
          showIcon
          role="status"
          message={t("mail.documents", { count: documentsCount })}
          action={
            <Link className="pf-focusable" to="/eds/mail?tab=sent">
              {t("mail.documentsLink")}
            </Link>
          }
        />
      ) : null}
      {waiting ? (
        <MissedMail
          from={smtp.from_email}
          onClose={() => {
            setWaiting(false);
          }}
        />
      ) : null}
      {editable ? (
        <>
          <div className="pf-int-row">
            <Button
              loading={check.isPending}
              disabled={!smtp.configured}
              onClick={() => {
                check.mutate();
              }}
            >
              {t("mail.check.button")}
            </Button>
            <Button
              loading={test.isPending}
              disabled={!smtp.configured}
              onClick={() => {
                test.mutate();
              }}
            >
              {t("mail.test.button")}
            </Button>
          </div>
          {check.data ? <CheckResult data={check.data} username={smtp.username} /> : null}
          {test.data ? (
            <TestResult
              key={test.data.email_log_id}
              id={test.data.email_log_id}
              email={test.data.to_email}
            />
          ) : null}
          <ErrorNote error={check.error} />
          <ErrorNote error={test.error} />
          <ActionToggle label={t("mail.settings.button")} open={open} onToggle={setOpen}>
            <SettingsForm
              smtp={smtp}
              onDone={() => {
                setOpen(false);
              }}
            />
          </ActionToggle>
        </>
      ) : (
        <p className="pf-hint" style={{ margin: 0 }}>
          {t("common.readOnly")}
        </p>
      )}
      <InboundMailBlock editable={editable} />
      <MailLog />
    </div>
  );
}

/** Карточка «Почта» — один отправитель ансамбля (W18A-P1): SMTP (настройки, пароль — маска), «Проверить связь»,
 * «Проверить отправку» с итогом словами, журнал доставки писем CRM, ERP и EDS. */
export function MailPanel({ editable, titled = true }: { editable: boolean; titled?: boolean }) {
  const { t } = useTranslation("integrations");
  const query = useGetSmtpConnector();
  return (
    <div className="pf-panel-stack">
      {titled ? <PanelTitle>{t("cards.mail.title")}</PanelTitle> : null}
      <PanelState query={query}>
        {(smtp) => (
          <>
            <ExternalLinks links={mailLinks(smtp.host)} />
            <MailBody smtp={smtp} editable={editable} />
          </>
        )}
      </PanelState>
    </div>
  );
}
