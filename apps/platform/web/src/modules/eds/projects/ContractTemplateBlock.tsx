import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ActionRow } from "../../../shared/ui/FormParts";
import type {
  ProjectContractActionInAction,
  ProjectContractTemplate,
} from "../../../shared/api/generated/model";
import { useFormat } from "../../../shared/lib/useFormat";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { TermsForm, TermsInForce } from "./ExtraTerms";
import { SignerPickDialog } from "./SignerDialogs";
import { useIsMain } from "./mainAction";

type Send = (
  action: ProjectContractActionInAction,
  extra?: {
    text?: string;
    approve?: boolean;
    signer_crm_user_id?: number;
    signer_person_id?: number;
  },
) => void;

/**
 * Договор по утверждённому шаблону (ДОК-10, макет — доска 40): метка «По шаблону · без отступлений», название и редакция,
 * путь по фактам (собран → наша подпись → в Кабинете → подписан обеими), «Запросить отступление». Что можно сейчас, решает
 * ERP (`template.actions`); текст договора здесь не правится — закреплённый текст меняется только новой редакцией шаблона.
 */
export function ContractTemplateBlock({
  objectId,
  template,
  current,
  approved,
  printed,
  busy,
  pending,
  send,
  onOpen,
  error = null,
}: {
  objectId: string;
  template: ProjectContractTemplate;
  /** The conditions in force: a new request starts from them. */
  current: string;
  approved: boolean;
  printed: boolean;
  busy: boolean;
  pending: string | null;
  send: Send;
  onOpen?: (open: boolean) => void;
  /** A refusal of this block's action, when no form below shows it. */
  error?: string | null;
}) {
  const { t } = useTranslation("projects");
  const isMain = useIsMain();
  const { date } = useFormat();
  const [picking, setPicking] = useState(false);
  const may = (action: ProjectContractTemplate["actions"][number]) =>
    template.actions.includes(action);

  // a rejected request leaves the conditions approved before it: the contract still deviates
  const stillDeviates = template.deviation === "rejected" && template.visas_required;
  const tag =
    template.deviation === "none" || (template.deviation === "rejected" && !stillDeviates) ? (
      <StatusTag tone="green">{t("contract.template.tag.none")}</StatusTag>
    ) : template.deviation === "requested" ? (
      <StatusTag kind="check" status="pending">
        {t("contract.template.tag.requested")}
      </StatusTag>
    ) : (
      <StatusTag tone="blue">{t("contract.template.tag.approved")}</StatusTag>
    );

  // conditions in force are named to every reader, unless the line about the approved request already does
  const showCurrent =
    current !== "" &&
    (template.visas_required || may("decide_deviation")) &&
    !(template.deviation === "approved" && current === template.deviation_text && printed);

  return (
    <section className="pf-ctpl" aria-label={t("contract.template.title")}>
      <p className="pf-ctpl-head">
        {tag}
        <span>
          {t("contract.template.line", { name: template.name, edition: template.edition })}
        </span>
      </p>
      <ol className="pf-ctpl-steps" aria-label={t("contract.template.path")}>
        {template.steps.map((step) => (
          <li key={step.key} className={`pf-ctpl-step pf-ctpl-${step.state}`}>
            <b>{t(`contract.template.steps.${step.key}`)}</b>
            <span>
              {t(`contract.template.state.${step.state}`)}
              {step.at ? ` · ${date(step.at)}` : ""}
            </span>
          </li>
        ))}
      </ol>
      {template.visas_required ? <p className="pf-hint">{t("contract.template.visas")}</p> : null}
      {/* SIGN-DEPUTY-3: in place of the button — why the company does not sign yet, in the server's words */}
      {template.sign_ours_blocked ? (
        <p className="pf-hint" data-testid="sign-ours-blocked">
          {template.sign_ours_blocked}
        </p>
      ) : null}
      {template.deviation_text ? (
        <p className="pf-hint">
          {t(`contract.template.deviation.${template.deviation}`)}: {template.deviation_text}
        </p>
      ) : null}

      {showCurrent ? <TermsInForce terms={{ current, approved, printed }} /> : null}

      {may("sign_ours") ? (
        <ActionRow>
          <Button
            type={isMain("contract:sign_ours") ? "primary" : "default"}
            loading={pending === "sign_ours"}
            disabled={busy}
            onClick={() => {
              setPicking(true);
            }}
          >
            {t("contract.template.action.sign_ours")}
          </Button>
        </ActionRow>
      ) : null}
      {picking ? (
        <SignerPickDialog
          objectId={objectId}
          busy={pending === "sign_ours"}
          onPick={(signer) => {
            setPicking(false);
            send("sign_ours", signer);
          }}
          onCancel={() => {
            setPicking(false);
          }}
        />
      ) : null}
      {may("decide_deviation") ? (
        <div className="pf-ctpl-row">
          <Button
            type={isMain("contract:decide_deviation") ? "primary" : "default"}
            loading={pending === "decide_deviation"}
            disabled={busy}
            onClick={() => {
              send("decide_deviation", { approve: true });
            }}
          >
            {t("contract.template.action.approve")}
          </Button>
          <Button
            disabled={busy}
            onClick={() => {
              send("decide_deviation", { approve: false });
            }}
          >
            {t("contract.template.action.reject")}
          </Button>
        </div>
      ) : null}
      {may("request_deviation") ? (
        <TermsForm
          key={current}
          words={{
            open: t("contract.template.action.request_deviation"),
            title: t("contract.template.ask.title"),
            label: t("contract.template.ask.label"),
            hint: t("contract.template.ask.hint"),
            submit: t("contract.template.ask.submit"),
          }}
          current={current}
          busy={busy}
          pending={pending}
          send={send}
          onOpen={onOpen}
        />
      ) : null}
      {error ? (
        <p className="pf-field-error" role="alert">
          {error}
        </p>
      ) : null}
    </section>
  );
}
