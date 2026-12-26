import { useCrumbTitle } from "../../../shared/lib/crumbTitle";
import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Select, Skeleton } from "antd";
import type { TFunction } from "i18next";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useViewport } from "../../../app/shell/useViewport";
import { ApiError } from "../../../shared/api/errors";
import type {
  ClientCard,
  ClientContactView,
  ClientInvitation,
  ClientPartnerRequest,
  ClientRequestRow,
  InvitationResendInChannel,
} from "../../../shared/api/generated/model";
import {
  useConfirmCrmPartnerRequest,
  useDeclineCrmPartnerRequest,
  useAddCrmClientContactFromLead,
  useGetCrmClient,
  useResendCrmClientInvitation,
  useRevokeCrmClientInvitation,
  useRetryCrmRequest,
} from "../../../shared/api/generated/platform-bff";
import type { StageOrLost } from "../../../shared/lib/statuses";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { DoNotWorkStrip } from "../../../shared/ui/DoNotWorkStrip";
import { DocNumber } from "../../../shared/ui/DocNumber";
import { EmailProblem } from "../../../shared/ui/EmailProblem";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { ActionRow, ErrorNote } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { RequestSteps } from "../../../shared/ui/RequestSteps";
import { InviteWindow } from "../../../shared/ui/Outbox";
import { RevokeInviteConfirm } from "../../../shared/ui/RevokeInvite";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { reasonError } from "../common/errors";
import { useRefreshCrm } from "../common/params";
import { ClientGroupSection } from "./ClientGroupSection";
import { invalidateCounterpartyPeople } from "./invalidate";
import { NewContactEditor } from "./ContactEditor";
import { transferReason } from "./labels";

import "../crm.css";

function Contact({ contact, highlighted }: { contact: ClientContactView; highlighted: boolean }) {
  const { t } = useTranslation("clients");
  const ref = useRef<HTMLLIElement>(null);
  // «Это он»: форма закрыта, показываем уже существующего человека
  useEffect(() => {
    if (highlighted) ref.current?.focus();
  }, [highlighted]);
  const rows = [
    contact.telegram ? `${t("card.channels.telegram")}: @${contact.telegram}` : null,
    contact.phone ? `${t("card.channels.phone")}: ${contact.phone}` : null,
    contact.email ? `${t("card.channels.email")}: ${contact.email}` : null,
  ].filter((row): row is string => row !== null);
  return (
    <li
      className="pf-crm-entry"
      ref={ref}
      tabIndex={highlighted ? -1 : undefined}
      aria-current={highlighted ? "true" : undefined}
      data-testid={highlighted ? "contact-existing" : undefined}
    >
      <div className="pf-fp-row" style={{ alignItems: "center" }}>
        <strong>{contact.name}</strong>
        {contact.position ? <span className="pf-hint">{contact.position}</span> : null}
        {contact.is_primary ? <StatusTag tone="blue">{t("card.primary")}</StatusTag> : null}
      </div>
      {rows.length ? (
        <ul className="pf-crm-plain">
          {rows.map((row) => (
            <li key={row}>{row}</li>
          ))}
        </ul>
      ) : (
        <span className="pf-hint">{t("card.noChannels")}</span>
      )}
      <EmailProblem problem={contact.email_problem} />
      {contact.preferred_channel ? (
        <span className="pf-hint">
          {t("card.preferred", { channel: t(`card.resendChannels.${contact.preferred_channel}`) })}
        </span>
      ) : null}
    </li>
  );
}

function stageOf(row: ClientRequestRow): StageOrLost {
  return row.step;
}

function RequestItem({
  row,
  canWrite,
  inCabinet,
}: {
  row: ClientRequestRow;
  canWrite: boolean;
  inCabinet: boolean;
}) {
  const { t } = useTranslation(["clients", "request"]);
  const fmt = useFormat();
  const refresh = useRefreshCrm();
  const retry = useRetryCrmRequest();
  const [failure, setFailure] = useState<string | null>(null);
  const [retried, setRetried] = useState(false);
  return (
    <li className="pf-crm-entry">
      <div className="pf-fp-row" style={{ alignItems: "center" }}>
        {row.number ? (
          <DocNumber number={row.number} />
        ) : (
          <span className="pf-hint">{t("card.noNumber")}</span>
        )}
        <strong className="pf-crm-wrap">{row.title}</strong>
        {row.urgency === "urgent" ? (
          <StatusTag kind="urgency" status="urgent">
            {t("card.urgent")}
          </StatusTag>
        ) : null}
      </div>
      {row.summary ? <p className="pf-crm-wrap pf-fp-sub">{row.summary}</p> : null}
      <RequestSteps stage={stageOf(row)} {...(row.number ? { number: row.number } : {})} />
      <span className="pf-hint">
        {t(inCabinet ? "card.clientSees" : "card.clientSeesLink", {
          text: row.cabinet_status
            ? t(`requestStatus.${row.cabinet_status}`)
            : t(`clientSees.${row.client_sees}`),
        })}{" "}
        · {fmt.date(row.created_at)}
      </span>
      {row.transfer === "pending" ? (
        <span className="pf-hint">{t("card.transfer.pending")}</span>
      ) : null}
      {row.transfer === "failed" ? (
        <div className="pf-fp-stack" style={{ gap: 8 }}>
          <span className="pf-req-error">
            {t("card.transfer.failed", { reason: transferReason(t, row.transfer_error) })}
          </span>
          {canWrite && row.transfer_error !== "erp_request_conflict" ? (
            <div>
              <Button
                size="small"
                loading={retry.isPending}
                aria-label={t("card.retryLabel", { title: row.title })}
                onClick={() => {
                  setFailure(null);
                  retry.mutate(
                    { deal: row.deal },
                    {
                      onSuccess: (result) => {
                        // Очередь отказала — заявка снова в ошибке, повтор остаётся доступным
                        if (result.transfer === "failed") {
                          setFailure(t("request:errors.enqueue_failed"));
                        } else {
                          setRetried(true);
                        }
                        refresh();
                      },
                      onError: (error) => {
                        setFailure(reasonError(t, "request:errors", error));
                      },
                    },
                  );
                }}
              >
                {t("card.retry")}
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
      {retried ? (
        <span role="status" className="pf-hint">
          {t("card.retried")}
        </span>
      ) : null}
      <ErrorNote message={failure} />
    </li>
  );
}

function invitationText(
  t: TFunction,
  fmt: ReturnType<typeof useFormat>,
  inv: ClientInvitation,
): string {
  const via = inv.sent_via
    .map((c) => t(`card.channels.${c}`, { defaultValue: t("card.channels.unknown") }))
    .join(", ");
  if (inv.revoked_at) {
    return t("clients:card.revokedAt", { date: fmt.date(inv.revoked_at, "datetime") });
  }
  if (inv.status === "sent") {
    return [
      t("leads:card.notice.sent", { date: inv.sent_at ? fmt.date(inv.sent_at, "datetime") : "" }),
      via,
      inv.contact_name,
    ]
      .filter(Boolean)
      .join(" · ");
  }
  if (inv.status === "failed") {
    return t("leads:card.notice.failed", { reason: inv.error_text ?? t("leads:card.none") });
  }
  return t(`leads:card.notice.${inv.status}`);
}

/**
 * Клиента приглашали из CRM. CRM для клиента без приглашений отдаёт заготовку «не отправлялось» без канала и времени:
 * это ещё не повтор. Только про кнопку «Пригласить» или «Отправить ещё раз»: «в кабинете» ли клиент, говорит ERP
 * (`card.in_cabinet`), а не запись приглашения (GUEST-TRUTH).
 */
function hasCabinetInvitation(inv: ClientCard["invitation"] | undefined): boolean {
  return !!inv && !(inv.status === "skipped" && inv.channel === null && inv.sent_at === null);
}

/** Отказ отзыва словами: человек уже вошёл, отзывать нечего, иначе общая строка. */
function revokeFailure(t: TFunction, error: unknown): string {
  const reason = error instanceof ApiError ? error.details["reason"] : null;
  return t(
    reason === "invite_used" || reason === "invite_not_active"
      ? `inviteConfirm.failed.${reason}`
      : "inviteConfirm.failed.other",
  );
}

/** Приглашение в кабинет: итог последнего письма или сообщения (в очереди · отправлено · не отправлено с причиной — B-MAIL-1)
 * и «Пригласить» (первое) или «Отправить ещё раз» выбранным каналом (D1-9). */
function Invitation({ card, canWrite }: { card: ClientCard; canWrite: boolean }) {
  const { t } = useTranslation(["clients", "leads", "request"]);
  const fmt = useFormat();
  const refresh = useRefreshCrm();
  const resend = useResendCrmClientInvitation();
  const revoke = useRevokeCrmClientInvitation();
  const { t: ui } = useTranslation("ui");
  const [confirming, setConfirming] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const inv = card.invitation;
  // Кому уйдёт: основной контакт (как выбирает CRM) — его имя и адрес в окне подтверждения
  const target = card.contacts.find((c) => c.is_primary) ?? card.contacts[0];
  const options = inv?.available_channels ?? ["email", "telegram", "both"];
  const [channel, setChannel] = useState<InvitationResendInChannel>(
    inv?.suggested_channel ?? options[0] ?? "email",
  );
  const [failure, setFailure] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  const neverInvited = !card.in_cabinet && !hasCabinetInvitation(inv);
  // LOGIN-TRUTH: записи приглашения нет, а контакт уже входил в кабинет сам — пишем этот факт, а не «не отправлялось»
  const signedIn = !hasCabinetInvitation(inv) && card.cabinet_last_login_at;
  // Вход после отправки приглашения: ссылка использована, отзывать нечего — кнопки нет (иначе каждое нажатие давало бы 409)
  const usedAfterSend =
    !!inv?.sent_at &&
    !!card.cabinet_last_login_at &&
    new Date(card.cabinet_last_login_at) >= new Date(inv.sent_at);
  return (
    <div className="pf-fp-stack" style={{ gap: 8 }}>
      <p className="pf-fp-sub">
        {signedIn
          ? t("clients:card.signedIn", { date: fmt.date(signedIn, "datetime") })
          : inv
            ? invitationText(t, fmt, inv)
            : t("clients:card.noInvitation")}
      </p>
      {canWrite && inv?.can_resend && !signedIn ? (
        <div className="pf-fp-row" style={{ alignItems: "flex-end" }}>
          <div className="pf-fp-field">
            <label htmlFor={`pf-client-${String(card.id)}-invite`}>
              {t("clients:card.resendChannel")}
            </label>
            <Select
              id={`pf-client-${String(card.id)}-invite`}
              style={{ minWidth: 180 }}
              value={channel}
              options={options.map((value) => ({
                value,
                label: t(`clients:card.resendChannels.${value}`),
              }))}
              onChange={(value) => {
                setChannel(value);
              }}
            />
          </div>
          <Button
            onClick={() => {
              setFailure(null);
              setSent(false);
              setConfirming(true);
            }}
          >
            {t(neverInvited ? "clients:card.invite" : "clients:card.resend")}
          </Button>
        </div>
      ) : null}
      {confirming ? (
        <InviteWindow
          name={target?.name ?? inv?.contact_name ?? ""}
          email={target?.email ?? null}
          telegram={target?.telegram ? `@${target.telegram}` : null}
          via={channel}
          loading={resend.isPending}
          onCancel={() => {
            setConfirming(false);
          }}
          onOk={() => {
            resend.mutate(
              { id: card.id, data: { channel, ...(target ? { contact_id: target.id } : {}) } },
              {
                onSuccess: () => {
                  setConfirming(false);
                  setSent(true);
                  refresh();
                },
                onError: (error) => {
                  setConfirming(false);
                  setFailure(reasonError(t, "request:errors", error));
                },
              },
            );
          }}
        />
      ) : null}
      {canWrite && inv?.can_revoke && !signedIn && !usedAfterSend ? (
        <div>
          <Button
            size="small"
            onClick={() => {
              revoke.reset();
              setRevoking(true);
            }}
          >
            {t("clients:card.revoke")}
          </Button>
        </div>
      ) : null}
      {revoking ? (
        <RevokeInviteConfirm
          name={inv?.contact_name ?? target?.name ?? ""}
          loading={revoke.isPending}
          error={revoke.isError ? revokeFailure(ui, revoke.error) : null}
          onCancel={() => {
            setRevoking(false);
          }}
          onOk={() => {
            revoke.mutate(
              { id: card.id },
              {
                onSuccess: () => {
                  setRevoking(false);
                  setSent(false);
                  refresh();
                },
              },
            );
          }}
        />
      ) : null}
      {sent ? (
        <span role="status" className="pf-hint">
          {t("clients:card.resendDone")}
        </span>
      ) : null}
      <ErrorNote message={failure} />
    </div>
  );
}

/**
 * Партнёр из кабинета ERP, похожий на этого клиента (PART-CRM): совпал ИНН или пара «страна + рег. номер», а клиент ничей.
 * Привязывать сам нельзя: опечатка в ИНН отдала бы партнёру чужие заявки, КП и документы. Менеджер подтверждает («Это та же
 * компания») или заводит нового клиента («Нет»). Правила дублей Salesforce и HubSpot: совпадение по ключу — предложение
 * слияния человеку.
 */
function PartnerRequest({
  clientId,
  row,
  canWrite,
}: {
  clientId: number;
  row: ClientPartnerRequest;
  canWrite: boolean;
}) {
  const { t } = useTranslation(["clients", "request"]);
  const refresh = useRefreshCrm();
  const navigate = useNavigate();
  const confirm = useConfirmCrmPartnerRequest();
  const decline = useDeclineCrmPartnerRequest();
  const [failure, setFailure] = useState<string | null>(null);
  const busy = confirm.isPending || decline.isPending;
  const fail = (error: unknown) => {
    setFailure(reasonError(t, "request:errors", error));
  };
  return (
    <li className="pf-crm-entry">
      <strong>{row.company_name}</strong>
      <span className="pf-hint">
        {t(`clients:card.partner.matchedBy.${row.matched_by}`)} · {t("clients:card.partner.erp")}
        {String(row.erp_company_id)}
      </span>
      {row.contacts.length ? (
        <ul className="pf-crm-plain">
          {row.contacts.map((contact) => (
            <li key={contact.email}>
              {contact.full_name} · {contact.email}
            </li>
          ))}
        </ul>
      ) : null}
      {canWrite ? (
        <div className="pf-fp-row">
          <Button
            type="primary"
            loading={confirm.isPending}
            disabled={busy}
            onClick={() => {
              setFailure(null);
              confirm.mutate(
                { id: clientId, requestId: row.id },
                { onSuccess: refresh, onError: fail },
              );
            }}
          >
            {t("clients:card.partner.confirm")}
          </Button>
          <Button
            loading={decline.isPending}
            disabled={busy}
            onClick={() => {
              setFailure(null);
              decline.mutate(
                { id: clientId, requestId: row.id },
                {
                  onSuccess: (done) => {
                    refresh();
                    void navigate(`/crm/clients/${String(done.client_id)}?panel=open&tab=card`);
                  },
                  onError: fail,
                },
              );
            }}
          >
            {t("clients:card.partner.decline")}
          </Button>
        </div>
      ) : (
        <span className="pf-hint">{t("clients:card.partner.readOnly")}</span>
      )}
      <ErrorNote message={failure} />
    </li>
  );
}

function PartnerRequests({ card, canWrite }: { card: ClientCard; canWrite: boolean }) {
  const { t } = useTranslation("clients");
  if (card.partner_requests.length === 0) return null;
  // компания из заявки сотрудника (импорт) не партнёр кабинета: тексты блока не называют её партнёром
  const key = card.partner_requests.every((row) => row.request)
    ? "card.partnerRequest"
    : "card.partner";
  return (
    <section className="pf-fp-block" aria-labelledby={`pf-client-${String(card.id)}-partner-h`}>
      <h4 id={`pf-client-${String(card.id)}-partner-h`}>{t(`${key}.title`)}</h4>
      <p className="pf-fp-sub">{t(`${key}.text`)}</p>
      <ul className="pf-crm-entries">
        {card.partner_requests.map((row) => (
          <PartnerRequest key={row.id} clientId={card.id} row={row} canWrite={canWrite} />
        ))}
      </ul>
    </section>
  );
}

function Partial({ card }: { card: ClientCard }) {
  const { t } = useTranslation("clients");
  const parts = (["contacts", "requests", "documents"] as const).filter(
    (part) => card.sources[part] === "unavailable",
  );
  if (parts.length === 0) return null;
  return (
    <Alert
      type="error"
      showIcon
      role="status"
      message={t("card.partial", { parts: parts.map((p) => t(`card.parts.${p}`)).join(", ") })}
    />
  );
}

function Body({
  card,
  sheet,
  onClose,
  embedded,
}: {
  card: ClientCard;
  sheet: boolean;
  onClose: () => void;
  embedded: boolean;
}) {
  const { t } = useTranslation(["clients", "dictionary"]);
  const fmt = useFormat();
  const { me } = useAuth();
  const canWrite = canEdit(me, "crm.clients");
  const handoff = card.handoff.status;
  const refresh = useRefreshCrm();
  const queryClient = useQueryClient();
  // `?add=person` — пришли по «Добавить человека контрагента»: форма открыта сразу и стоит в видимой части
  const [params, setParams] = useSearchParams();
  const wantsAdd = params.get("add") === "person";
  const [fromLink] = useState(wantsAdd);
  const [adding, setAdding] = useState(wantsAdd);
  const bringIntoView = useCallback(
    (node: HTMLDivElement | null) => {
      if (fromLink) node?.scrollIntoView({ block: "center" });
    },
    [fromLink],
  );
  // Параметр отрабатывает один раз: оставшись в адресе, он открыл бы форму в следующей карточке — у другой компании
  useEffect(() => {
    if (!wantsAdd) return;
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete("add");
        return next;
      },
      { replace: true },
    );
  }, [wantsAdd, setParams]);
  const [existingId, setExistingId] = useState<number | null>(null);
  const fromLead = useAddCrmClientContactFromLead();
  const [leadFailure, setLeadFailure] = useState<string | null>(null);
  return (
    <div className="pf-fp-stack">
      {/* Вкладкой карточки контрагента — без своей шапки: название и ИНН уже над вкладками */}
      {embedded ? null : (
        <div className="pf-fp-stack" style={{ gap: 4 }}>
          <h3 className="pf-fp-title">{card.name}</h3>
          <span className="pf-hint">
            {card.inn ? `${t("clients:card.inn")} ${card.inn}` : fmt.dash}
          </span>
        </div>
      )}
      {/* внутри карточки контрагента полоса уже над вкладками — её дают данные ERP */}
      {embedded ? null : <DoNotWorkStrip mark={card.do_not_work} />}
      <Partial card={card} />
      <PartnerRequests card={card} canWrite={canWrite} />
      <DefinitionList
        items={[
          { label: t("clients:card.segment"), value: card.segment },
          {
            label: t("clients:card.erp"),
            value:
              handoff === "failed" ? (
                <span className="pf-req-error">
                  {t("clients:handoff.failed")}: {transferReason(t, card.handoff.error)}
                </span>
              ) : handoff ? (
                t(`clients:handoff.${handoff}`)
              ) : card.in_erp ? (
                t("clients:inErp")
              ) : (
                t("clients:notInErp")
              ),
          },
        ]}
      />
      {canWrite && !card.do_not_work ? (
        <ActionRow>
          <LinkButton
            type="primary"
            to={`/crm/clients?client=${String(card.id)}&create=1&panel=open&tab=card`}
          >
            {t("clients:card.newRequest")}
          </LinkButton>
        </ActionRow>
      ) : canWrite ? (
        <p className="pf-hint">{t("clients:counterparty.doNotWork.newRequestClosed")}</p>
      ) : null}

      <section className="pf-fp-block" aria-labelledby={`pf-client-${String(card.id)}-contacts`}>
        <h4 id={`pf-client-${String(card.id)}-contacts`}>{t("clients:card.contacts")}</h4>
        {card.contacts.length ? (
          <ul className="pf-crm-entries">
            {card.contacts.map((contact) => (
              <Contact key={contact.id} contact={contact} highlighted={contact.id === existingId} />
            ))}
          </ul>
        ) : (
          <p className="pf-fp-sub">{t("clients:card.noContacts")}</p>
        )}
        {canWrite && adding ? (
          <div ref={bringIntoView}>
            <NewContactEditor
              clientId={card.id}
              onCreated={() => {
                setAdding(false);
                setExistingId(null);
                refresh();
                invalidateCounterpartyPeople(queryClient);
              }}
              onExisting={(contactId) => {
                setAdding(false);
                setExistingId(contactId);
              }}
              onCancel={() => {
                setAdding(false);
              }}
            />
          </div>
        ) : canWrite ? (
          <ActionRow>
            <Button
              onClick={() => {
                setExistingId(null);
                setAdding(true);
              }}
            >
              {t("clients:card.addPerson")}
            </Button>
          </ActionRow>
        ) : null}
      </section>

      <section className="pf-fp-block" aria-labelledby={`pf-client-${String(card.id)}-invite-h`}>
        <h4 id={`pf-client-${String(card.id)}-invite-h`}>{t("clients:card.invitation")}</h4>
        <Invitation card={card} canWrite={canWrite} />
      </section>

      <section className="pf-fp-block" aria-labelledby={`pf-client-${String(card.id)}-leads`}>
        <h4 id={`pf-client-${String(card.id)}-leads`}>{t("clients:card.conversation")}</h4>
        {card.leads.length ? (
          <ul className="pf-crm-plain">
            {card.leads.map((link) => (
              <li key={link.lead}>
                <LinkButton
                  type="link"
                  size="small"
                  style={{ padding: 0, height: "auto", whiteSpace: "normal", textAlign: "left" }}
                  to={`/crm/leads?lead=${link.lead}&panel=open&tab=dialog`}
                  aria-label={t("clients:card.openConversation", {
                    name: `${link.name} · ${link.lead}`,
                  })}
                >
                  {link.name} · {link.lead}
                </LinkButton>
                {link.last_message_at ? (
                  <span className="pf-hint"> · {fmt.activity(link.last_message_at)}</span>
                ) : null}
                {canWrite && link.can_add_contact ? (
                  <>
                    {" "}
                    <Button
                      type="link"
                      size="small"
                      loading={fromLead.isPending && fromLead.variables.lead === link.lead}
                      aria-label={t("clients:card.addToContactsNamed", { name: link.name })}
                      onClick={() => {
                        setLeadFailure(null);
                        fromLead.mutate(
                          { id: card.id, lead: link.lead },
                          {
                            onSuccess: () => {
                              refresh();
                              invalidateCounterpartyPeople(queryClient);
                            },
                            onError: (error) => {
                              const reason =
                                error instanceof ApiError ? error.details["reason"] : null;
                              setLeadFailure(
                                t(
                                  reason === "contact_channel_required"
                                    ? "clients:card.addToContactsNoChannel"
                                    : "clients:counterparty.people.editor.failed.other_create",
                                ),
                              );
                            },
                          },
                        );
                      }}
                    >
                      {t("clients:card.addToContacts")}
                    </Button>
                  </>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="pf-fp-sub">{t("clients:card.noLeads")}</p>
        )}
        <ErrorNote message={leadFailure} />
      </section>

      <ClientGroupSection key={card.id} clientId={card.id} />

      <section className="pf-fp-block" aria-labelledby={`pf-client-${String(card.id)}-requests`}>
        <h4 id={`pf-client-${String(card.id)}-requests`}>{t("clients:card.requests")}</h4>
        {card.requests.length ? (
          <ul className="pf-crm-entries">
            {card.requests.map((row) => (
              <RequestItem
                key={row.deal}
                row={row}
                canWrite={canWrite}
                inCabinet={card.in_cabinet}
              />
            ))}
          </ul>
        ) : (
          <p className="pf-fp-sub">{t("clients:card.noRequests")}</p>
        )}
      </section>

      <section className="pf-fp-block" aria-labelledby={`pf-client-${String(card.id)}-docs`}>
        <h4 id={`pf-client-${String(card.id)}-docs`}>{t("clients:card.documents")}</h4>
        {card.documents.length ? (
          <ul className="pf-crm-plain">
            {card.documents.map((doc) => (
              <li key={doc.id} className="pf-crm-wrap">
                {t(`clients:card.docTypes.${doc.type}`)}
                {doc.number ? ` ${doc.number}` : ""} · {doc.title}
                {doc.date ? ` · ${fmt.date(doc.date)}` : ""}
                {doc.visible_to_client ? null : (
                  <span className="pf-hint"> · {t("clients:card.hiddenFromClient")}</span>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="pf-fp-sub">{t("clients:card.noDocuments")}</p>
        )}
      </section>

      {sheet ? (
        <div className="pf-crm-actions" data-sheet={sheet}>
          <Button onClick={onClose}>{t("clients:card.close")}</Button>
        </div>
      ) : null}
    </div>
  );
}

/**
 * Карточка клиента 360° (SPEC-v3 §7.2): компания и ИНН, контакты с каналами, переписка, заявки и проекты со шкалой из
 * 7 шагов и тем, что видит клиент, документы, приглашение в кабинет. Ошибка передачи заявки в бэк-офис — словами и
 * «Повторить отправку в ERP» (B-082). Удалённый контакт CRM не отдаёт вовсе — в карточке только живые (B-030).
 */
export function ClientPanel({
  id,
  onClose,
  embedded = false,
}: {
  id: number;
  onClose: () => void;
  embedded?: boolean;
}) {
  const { t } = useTranslation("clients");
  const { mobile } = useViewport();
  const query = useGetCrmClient(id);
  // последняя крошка — название клиента, а не номер из адреса
  useCrumbTitle(embedded ? null : query.data?.name);
  if (query.isPending) return <Skeleton active paragraph={{ rows: 6 }} title={false} />;
  if (query.isError) {
    const status = query.error instanceof ApiError ? query.error.status : 0;
    return (
      <EmptyState
        level={3}
        compact
        title={t(status === 404 ? "empty.filteredTitle" : "loadError.title")}
        text={t(status === 404 ? "empty.filteredText" : "loadError.text")}
        action={
          status === 404 ? undefined : (
            <Button
              onClick={() => {
                void query.refetch();
              }}
            >
              {t("retry")}
            </Button>
          )
        }
      />
    );
  }
  // `key`: состояние карточки (открытая форма добавления) не переходит на другую компанию
  return (
    <Body
      key={query.data.id}
      card={query.data}
      sheet={mobile}
      onClose={onClose}
      embedded={embedded}
    />
  );
}
