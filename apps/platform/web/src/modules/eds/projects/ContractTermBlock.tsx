import { Button, Input } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  ClientReceives as ClientReceivesInfo,
  OnBehalfChannel,
  ProjectContractActionInAction,
  ProjectContractTerm,
} from "../../../shared/api/generated/model";
import { useFormat } from "../../../shared/lib/useFormat";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { ToggleRow } from "../../../shared/ui/FormParts";
import { OnBehalfNote } from "../../../shared/ui/OnBehalf";
import { useConfirmAction } from "../../../shared/ui/useConfirmAction";
import { useIsMain } from "./mainAction";
import { RecordRenewalForm } from "./ClientRecordForms";

// x-free-text: counterparty_person — клиент без Кабинета: записи контакта нет, кто сообщил, вписывает сотрудник (ЕД-6)

type Send = (
  action: ProjectContractActionInAction,
  extra?: {
    agreement_number?: string;
    channel?: OnBehalfChannel;
    counterparty_person?: string;
    occurred_on?: string;
  },
) => void;

type RecordAction = "record_client_decline" | "record_client_restore";

/**
 * Срок подписанного договора (ДС-1): считает ERP при подписании по правилу компании и шаблона, здесь только показ и
 * действия, которые ERP разрешил (`term.actions`): отказ от продления, продление соглашением, новая редакция шаблона.
 */
export function ContractTermBlock({
  term,
  busy,
  pending,
  error,
  send,
  renewReceives,
}: {
  term: ProjectContractTerm;
  renewReceives?: ClientReceivesInfo | null | undefined;
  busy: boolean;
  pending: string | null;
  error: string | null;
  send: Send;
}) {
  const { t } = useTranslation("projects");
  const { date } = useFormat();
  const confirmAction = useConfirmAction();
  const fieldId = useId();
  const [agreement, setAgreement] = useState("");
  const isMain = useIsMain();
  const may = (action: ProjectContractTerm["actions"][number]) => term.actions.includes(action);
  // КЛИЕНТ-ЗАМЕЧАНИЯ: форма «со слов клиента» открыта для действия; после записи карточка меняется — форма закрывается сама
  const stamp = `${term.declined_by ?? ""}|${term.declined_at ?? ""}`;
  const [recording, setRecording] = useState<{ action: RecordAction; stamp: string } | null>(null);
  const recordActions: readonly RecordAction[] = term.record_actions ?? [];

  return (
    <section className="pf-ctpl" aria-label={t("contract.term.title")} data-testid="contract-term">
      <p className="pf-ctpl-head">
        <TermTag state={term.state} />
        <span>
          {term.valid_until
            ? t("contract.term.line", {
                from: date(term.valid_from),
                until: date(term.valid_until),
              })
            : t("contract.term.lineOpen", { from: date(term.valid_from) })}
        </span>
      </p>
      {term.state === "renews" && term.last_notice_date ? (
        <p className="pf-hint">
          {t("contract.term.renewsHint", { notice: date(term.last_notice_date) })}
        </p>
      ) : null}
      {term.declined_by ? (
        <p className="pf-hint">{t(`contract.term.declined.${term.declined_by}`)}</p>
      ) : null}
      {term.declined_on_behalf ? (
        <p className="pf-hint" data-testid="term-declined-on-behalf">
          <OnBehalfNote
            channel={term.declined_on_behalf.source}
            person={term.declined_on_behalf.person}
            staff={term.declined_on_behalf.recorded_by}
          />
          {term.declined_on_behalf.occurred_on
            ? ` · ${date(term.declined_on_behalf.occurred_on)}`
            : ""}
        </p>
      ) : null}
      {term.foreign && term.renewal === "by_agreement" ? (
        <p className="pf-hint">{t("contract.term.foreign")}</p>
      ) : null}
      {term.renewals_count > 0 ? (
        <p className="pf-hint">{t("contract.term.renewals", { count: term.renewals_count })}</p>
      ) : null}
      {term.template_edition ? (
        <p className="pf-hint">
          {term.newer_edition
            ? t("contract.term.editionNewer", {
                edition: term.template_edition,
                newer: term.newer_edition,
              })
            : t("contract.term.edition", { edition: term.template_edition })}
        </p>
      ) : null}
      {term.confidentiality_years || term.trade_secret_indefinite ? (
        <p className="pf-hint">
          {term.confidentiality_years
            ? t("contract.term.nda", { years: term.confidentiality_years })
            : ""}
          {term.trade_secret_indefinite
            ? `${term.confidentiality_years ? " " : ""}${t("contract.term.ndaIndefinite")}`
            : ""}
        </p>
      ) : null}

      {may("renew") ? <ClientReceives info={renewReceives} /> : null}
      {may("renew") ? (
        <form
          className="pf-ctpl-row"
          aria-label={t("contract.term.action.renew")}
          onSubmit={(event) => {
            event.preventDefault();
            if (busy) return;
            send("renew", agreement.trim() ? { agreement_number: agreement.trim() } : {});
          }}
        >
          <label htmlFor={fieldId} className="pf-hint">
            {t("contract.term.agreement")}
          </label>
          <Input
            id={fieldId}
            value={agreement}
            maxLength={64}
            style={{ maxWidth: 220 }}
            onChange={(event) => {
              setAgreement(event.target.value);
            }}
          />
          <Button
            type={isMain("contract:renew") ? "primary" : "default"}
            htmlType="submit"
            loading={pending === "renew"}
            disabled={busy}
          >
            {t("contract.term.action.renew")}
          </Button>
        </form>
      ) : null}
      <ToggleRow
        key={stamp}
        before={
          may("restore_renewal") || may("send_new_edition") || may("decline_renewal") ? (
            <>
              {may("restore_renewal") ? (
                <Button
                  loading={pending === "restore_renewal"}
                  disabled={busy}
                  onClick={() => {
                    send("restore_renewal");
                  }}
                >
                  {t("contract.term.action.restore_renewal")}
                </Button>
              ) : null}
              {may("send_new_edition") ? (
                <Button
                  loading={pending === "send_new_edition"}
                  disabled={busy}
                  onClick={() => {
                    send("send_new_edition");
                  }}
                >
                  {t("contract.term.action.send_new_edition")}
                </Button>
              ) : null}
              {may("decline_renewal") ? (
                <Button
                  loading={pending === "decline_renewal"}
                  disabled={busy}
                  onClick={() => {
                    confirmAction({
                      action: t("contract.term.action.decline_renewal"),
                      irreversible: "отказ от продления договора",
                      object: "",
                      danger: true,
                      summary: t("contract.term.declineConfirm", {
                        until: term.valid_until ? date(term.valid_until) : "",
                      }),
                      onConfirm: () => {
                        send("decline_renewal");
                      },
                    });
                  }}
                >
                  {t("contract.term.action.decline_renewal")}
                </Button>
              ) : null}
            </>
          ) : undefined
        }
        items={recordActions.map((action) => ({
          key: action,
          label: t(`contract.record.${action}.open`),
          open: recording?.action === action && recording.stamp === stamp,
          disabled: busy,
          onToggle: (open) => {
            setRecording(open ? { action, stamp } : null);
          },
          content: (
            <RecordRenewalForm
              action={action}
              busy={pending === action}
              error={recording?.action === action ? error : null}
              onSubmit={(attribution) => {
                send(action, attribution);
              }}
              onCancel={() => {
                setRecording(null);
              }}
            />
          ),
        }))}
      />
    </section>
  );
}

function TermTag({ state }: { state: ProjectContractTerm["state"] }) {
  const { t } = useTranslation("projects");
  const label = t(`contract.term.state.${state}`);
  if (state === "renews") return <StatusTag tone="green">{label}</StatusTag>;
  if (state === "ends") return <StatusTag tone="default">{label}</StatusTag>;
  if (state === "expired")
    return (
      <StatusTag kind="due" status="overdue">
        {label}
      </StatusTag>
    );
  return <StatusTag tone="default">{label}</StatusTag>;
}
