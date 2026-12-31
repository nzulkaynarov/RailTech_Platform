import { Button, Input } from "antd";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { ActionRow } from "../../../shared/ui/FormParts";
import type { ProjectContractExtraTerms } from "../../../shared/api/generated/model";
import { useIsMain } from "./mainAction";

type Send = (
  action: "request_deviation" | "decide_deviation",
  extra: { text?: string; approve?: boolean },
) => void;

type Words = { open: string; title: string; label: string; hint: string; submit: string };

/** The request itself, with a template or without one: it starts from the conditions in force and replaces them. */
export function TermsForm({
  words,
  current,
  busy,
  pending,
  send,
  onOpen,
}: {
  words: Words;
  current: string;
  busy: boolean;
  pending: string | null;
  send: Send;
  /** While the form is open its submit is the only primary button of the panel. */
  onOpen?: (open: boolean) => void;
}) {
  const { t } = useTranslation("projects");
  const fieldId = useId();
  const [asking, setAsking] = useState(false);
  const [text, setText] = useState("");
  const [touched, setTouched] = useState(false);
  const empty = touched && !text.trim();
  const isMain = useIsMain();

  useEffect(() => {
    if (!asking) return undefined;
    onOpen?.(true);
    return () => {
      onOpen?.(false);
    };
  }, [asking, onOpen]);

  if (!asking) {
    return (
      <ActionRow>
        <Button
          type={isMain("contract:terms") ? "primary" : "default"}
          disabled={busy}
          onClick={() => {
            setText(current);
            setTouched(false);
            setAsking(true);
          }}
        >
          {words.open}
        </Button>
      </ActionRow>
    );
  }
  return (
    <form
      className="pf-fp-form pf-fp-column"
      aria-label={words.title}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        setTouched(true);
        if (!text.trim() || busy) return;
        send("request_deviation", { text: text.trim() });
      }}
    >
      <label htmlFor={fieldId}>{words.label}</label>
      <Input.TextArea
        id={fieldId}
        autoSize={{ minRows: 3, maxRows: 10 }}
        maxLength={4000}
        value={text}
        status={empty ? "error" : undefined}
        aria-invalid={empty}
        onChange={(event) => {
          setText(event.target.value);
        }}
      />
      <p className="pf-hint">{words.hint}</p>
      <div className="pf-ctpl-row">
        <Button
          type="primary"
          htmlType="submit"
          loading={pending === "request_deviation"}
          disabled={busy}
        >
          {words.submit}
        </Button>
        <Button
          disabled={busy}
          onClick={() => {
            setAsking(false);
          }}
        >
          {t("contract.template.ask.cancel")}
        </Button>
      </div>
    </form>
  );
}

/** The conditions in force are called so only when the right's holder approved them (CONTRACT-TERMS-2). */
export function TermsInForce({
  terms,
}: {
  terms: Pick<ProjectContractExtraTerms, "current" | "approved" | "printed">;
}) {
  const { t } = useTranslation("projects");
  const approved = terms.printed ? "contract.terms.current" : "contract.terms.currentUnprinted";
  const unapproved = terms.printed ? "contract.terms.notes" : "contract.terms.notesUnprinted";
  return (
    <p className="pf-ctpl-text">
      <b>{t(terms.approved ? approved : unapproved)}: </b>
      {terms.current}
    </p>
  );
}

/**
 * CONTRACT-TERMS-1: what stands next to the client's accepted edition and, for a contract outside templates, the
 * additional conditions themselves. A contract with a template keeps its request in `ContractTemplateBlock`.
 */
export function ExtraTermsBlock({
  terms,
  templated,
  busy,
  pending,
  send,
  onOpen,
  error = null,
}: {
  terms: ProjectContractExtraTerms;
  templated: boolean;
  busy: boolean;
  pending: string | null;
  send: Send;
  onOpen?: (open: boolean) => void;
  /** A refusal of this block's action, when no form below shows it. */
  error?: string | null;
}) {
  const { t } = useTranslation("projects");
  const isMain = useIsMain();
  const actions = terms.actions;
  const shown = templated ? "none" : terms.deviation;
  const facts = shown !== "none" || actions.length > 0 || (!templated && terms.current !== "");
  if (!facts && !terms.needed) return null;

  return (
    <section className="pf-ctpl pf-ctpl-terms" aria-label={t("contract.terms.title")}>
      {templated ? null : <h4 className="pf-ctpl-head">{t("contract.terms.title")}</h4>}
      {terms.needed ? (
        <p className="pf-hint">
          {t(terms.allowed ? "contract.terms.needed" : "contract.terms.off")}
        </p>
      ) : null}
      {templated ? null : (
        <>
          {!terms.allowed && !terms.needed ? (
            <p className="pf-hint">{t("contract.terms.off")}</p>
          ) : null}
          {terms.current ? <TermsInForce terms={terms} /> : null}
          {terms.deviation === "requested" ? (
            <>
              <p className="pf-ctpl-text">
                <b>{t("contract.terms.requestedText")}: </b>
                {terms.text}
              </p>
              <p className="pf-hint">
                {t("contract.terms.requested", {
                  names: terms.deciders.map((person) => person.name).join(", "),
                })}
              </p>
            </>
          ) : null}
          {terms.deviation === "approved" && terms.printed ? (
            <p className="pf-hint">{t("contract.terms.approved")}</p>
          ) : null}
          {terms.deviation === "rejected" ? (
            <p className="pf-hint">{t("contract.terms.rejected")}</p>
          ) : null}
          {actions.includes("decide_deviation") ? (
            <div className="pf-ctpl-row">
              <Button
                type={isMain("contract:decide_deviation") ? "primary" : "default"}
                loading={pending === "decide_deviation"}
                disabled={busy}
                onClick={() => {
                  send("decide_deviation", { approve: true });
                }}
              >
                {t("contract.terms.approve")}
              </Button>
              <Button
                disabled={busy}
                onClick={() => {
                  send("decide_deviation", { approve: false });
                }}
              >
                {t("contract.terms.reject")}
              </Button>
            </div>
          ) : null}
          {actions.includes("request_deviation") ? (
            <TermsForm
              key={terms.current}
              onOpen={onOpen}
              words={{
                open: t(terms.current ? "contract.terms.change" : "contract.terms.ask"),
                title: t("contract.terms.title"),
                label: t("contract.terms.field"),
                hint: t("contract.terms.hint"),
                submit: t("contract.terms.send"),
              }}
              current={terms.current}
              busy={busy}
              pending={pending}
              send={send}
            />
          ) : null}
          {error ? (
            <p className="pf-field-error" role="alert">
              {error}
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}
