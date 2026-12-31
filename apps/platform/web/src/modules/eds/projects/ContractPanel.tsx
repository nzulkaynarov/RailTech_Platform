import { App, Button, Divider } from "antd";
import { type ReactNode, useContext, useId, useState } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import { canEdit, canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { settingByKey } from "../../admin/settingsRegistry";
import type {
  OnBehalfChannel,
  ProjectCard,
  ProjectContract,
  ProjectContractActionInAction,
  ProjectContractActionsItem,
  ProjectContractSendBlocker,
} from "../../../shared/api/generated/model";
import {
  useActEdsProjectContract,
  useCreateEdsProjectContract,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import { ActionRow, ToggleRow } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { MoneyText } from "../../../shared/ui/MoneyText";
import { OnBehalfFields, OnBehalfNote } from "../../../shared/ui/OnBehalf";
import { fileUrl, projectRef } from "./api";
import { holderNames } from "../../../features/capabilities/holders";
import { whoCanOf } from "../../../shared/api/actionError";
import { useFailedText } from "./errors";
import { FileLinks } from "./FileLinks";
import { ReasonForm } from "./forms";
import { ExtraTermsBlock } from "./ExtraTerms";
import { ContractTemplateBlock } from "./ContractTemplateBlock";
import { ClientRecordToggle } from "./ClientRecordToggle";
import { ContractTermBlock } from "./ContractTermBlock";
import { PaperOriginalBlock } from "./PaperOriginalBlock";
import { RemarkBlock } from "./RemarkBlock";
import { contractAgreedVia, contractSignedNote, contractStateKey, signingStep } from "./model";
import { SigningButton, signingHintKey } from "./SigningButton";
import { useApplyCard } from "./useProjectMutations";
import { MainActionContext, useIsMain } from "./mainAction";

type Action = ProjectContractActionInAction;
const FINAL: ReadonlySet<string> = new Set(["signed", "cancelled"]);

/** Что делает главная кнопка в каждом статусе договора (SPEC-v3 §7.3, вкладка «Договор»); остальное — вторичные действия. */
function primaryOf(
  card: ProjectCard,
  allowed: readonly ProjectContractActionsItem[],
): Action | "attach_scan" | null {
  const contract = card.contract;
  if (!contract) return null;
  // ДП-1: пока замечания контрагента на согласовании, договор двигают ответы ответственных, а не отметка сотрудника
  if (contract.remark) return null;
  const pick = (action: ProjectContractActionsItem) => (allowed.includes(action) ? action : null);
  switch (contract.status) {
    case "project":
      if (contract.sent_to_client) return pick("client_agreed");
      return pick("send_to_client"); // ДОК-10: ERP не отдаёт действие, пока договору по шаблону что-то мешает
    case "client_agreed":
    case "issued_at_operator":
      // SIGN-ORDER-2: принята редакция клиента — прежний текст не подписывают, выход — новая редакция
      if (contract.signing_refusal === "AGREED_EDITION_OUTSIDE") return pick("revise");
      return null; // «Ожидает подписания»: подпись вносит одно окно — «Внести подписанный оригинал» (OBL-PAPER-FIX)
    case "rejected":
      return pick("revise");
    default:
      return null;
  }
}

/** Причины-указания «отправьте договор на визы»: показываются только тому, кто может это сделать. */
const SIGNING_INSTRUCTION: ReadonlySet<string> = new Set([
  "visas_not_requested",
  "visas_declined",
  "visas_returned",
]);

/** Название зоны с заглавной: в кавычках оно читается названием, а не словом. */
function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Роли виз словами на языке сотрудника: по коду права маршрута, слово сервера — запасное (право без перевода). */
function visaRoles(t: TFunction<"projects">, blocker: ProjectContractSendBlocker): string {
  return blocker.missing
    .map((word, i) => {
      const code = blocker.missing_permissions?.[i]?.split(".").pop() ?? "";
      return code ? t(`contract.blocker.role.${code}`, { defaultValue: word }) : word;
    })
    .join(", ");
}

/**
 * Договор не уходит клиенту, пока не собраны визы (Х-1) или не выполнены правила шаблона (ДОК-10): одна проверка ERP. Действие «На согласование клиенту» ERP не предлагает
 * (`actions`), а здесь — причина словами и, если некому визировать, путь без тупика: ссылка в «Сотрудники» тому, у кого
 * есть доступ, остальным — кого попросить.
 */
function SendBlocker({ blocker }: { blocker: ProjectContractSendBlocker }) {
  const { t } = useTranslation("projects");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  // CONTRACT-ROLE (F2): «Нажмите «На подпись»…» и «Отправьте … заново» — указание тому, у кого есть кнопка; без права «Проекты ·
  // Работать» кнопка закрыта, а причину и имена тех, кто отправляет, называет строка под ней (SigningButton).
  if (SIGNING_INSTRUCTION.has(blocker.code) && !canEdit(me, "eds.projects")) return null;
  const roles = visaRoles(t, blocker);
  const org = settingByKey("org");
  const canOpenSettings = org !== undefined && canSee(me, org.access);
  // Запрос открыт, а кто поставил визы, ещё не пришло: слов о ролях нет — «Визы собираются»
  const key =
    blocker.code === "visas_pending" && blocker.missing.length === 0 ? "collecting" : blocker.code;
  // Правила шаблона (ДОК-10) — свои слова; визы (Х-1) — по коду причины. Проверка на сервере одна.
  const text = blocker.code.startsWith("CONTRACT_")
    ? t(`contract.template.blocker.${blocker.code}`)
    : t(`contract.blocker.${key}`, { roles: key === "no_visa_holder" ? capitalize(roles) : roles });
  return (
    <div className="pf-hint" role="status" data-testid="contract-send-blocker">
      <p style={{ margin: 0 }}>{text}</p>
      {blocker.remark ? (
        <p style={{ margin: 0 }}>{t("contract.blocker.remark", { text: blocker.remark })}</p>
      ) : null}
      {blocker.settings_link ? (
        canOpenSettings ? (
          <LinkButton size="small" to="/admin/org">
            {t("contract.blocker.settings")}
          </LinkButton>
        ) : (
          <p style={{ margin: 0 }}>
            {blocker.who_can && blocker.who_can.length > 0
              ? t("contract.blocker.assignBy", { names: holderNames(tc, blocker.who_can, "all") })
              : (whoCanOf(tc, blocker.who_can) ?? t("contract.blocker.whoUnknown"))}
          </p>
        )
      ) : null}
    </div>
  );
}

/** Дата согласования редакции; если его записал сотрудник — с каналом и лицом клиента. Способ «по ссылке» / «в Кабинете» сервер не отдаёт — слов канала нет. */
function ContractAgreedValue({ at, history }: { at: string; history: ProjectContract["history"] }) {
  const via = contractAgreedVia(history);
  return (
    <>
      {at}
      {via?.kind === "onBehalf" ? (
        <>
          {" "}
          <OnBehalfNote channel={via.onBehalf.channel} person={via.onBehalf.counterparty_person} />
        </>
      ) : null}
    </>
  );
}

function ContractBody({
  card,
  objectId,
  variant,
  onDone,
  onSend,
}: {
  card: ProjectCard;
  objectId: string;
  variant: "panel" | "sheet";
  onDone?: (() => void) | undefined;
  /** OUTBOX: «На согласование клиенту» — открыть окно «Отправка» (`ContractSendWindow`) */
  onSend: () => void;
}) {
  const { t } = useTranslation("projects");
  const { t: tc } = useTranslation("capabilities");
  const isMain = useIsMain();
  const main = useContext(MainActionContext);
  const [termsOpen, setTermsOpen] = useState(false);
  const failedText = useFailedText();
  const { date } = useFormat();
  const { message } = App.useApp();
  const apply = useApplyCard(objectId);
  const ref = projectRef(objectId);
  const contract = card.contract;
  // A2: «Согласован клиентом» — как клиент сообщил и кто со стороны клиента (обязательно).
  const agreedIds = { channel: useId(), person: useId() };
  const [channel, setChannel] = useState<OnBehalfChannel | null>(null);
  const [person, setPerson] = useState("");
  const [agreedTouched, setAgreedTouched] = useState(false);
  // Какое действие сейчас выполняется: кнопка следующего шага, появившаяся с новой карточкой, не должна вертеться.
  const [pending, setPending] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fail = (e: unknown) => {
    setPending(null);
    failedText(e, setError);
  };
  const done = (next: ProjectCard, key: string) => {
    setPending(null);
    setError(null);
    setChannel(null);
    setPerson("");
    setAgreedTouched(false);
    setRejecting(false);
    setWithdrawing(false);
    apply(next);
    void message.success(t(`contract.done.${key}`));
    onDone?.();
  };
  const act = useActEdsProjectContract({ mutation: { onError: fail } });
  const create = useCreateEdsProjectContract({ mutation: { onError: fail } });
  const busy = act.isPending || create.isPending;

  // Договора ещё нет: кнопка «Сформировать проект» живёт в строке документа (`ContractCreateButton`).
  if (!contract) return null;

  const allowed = contract.actions;
  const primary = primaryOf(card, allowed);
  const agreedOutside = contract.signing_refusal === "AGREED_EDITION_OUTSIDE";
  // тот же переход `revise`, что после отказа клиента, но здесь он называется по смыслу
  const primaryWord = primary === "revise" && agreedOutside ? "prepare_edition" : primary;
  const may = (action: ProjectContractActionsItem) => allowed.includes(action);
  const send = (
    action: Action,
    extra: {
      reason?: string;
      note?: string;
      channel?: OnBehalfChannel;
      counterparty_person?: string;
      occurred_on?: string;
      text?: string;
      approve?: boolean;
      agreement_number?: string;
      signer_crm_user_id?: number;
      signer_person_id?: number;
    } = {},
  ) => {
    setError(null);
    setPending(action);
    act.mutate(
      { ref, data: { action, ...extra } },
      {
        onSuccess: (next) => {
          done(next, action === "revise" && agreedOutside ? "prepare_edition" : action);
        },
      },
    );
  };
  let primaryBlock: ReactNode = null;
  if (primary !== null) {
    primaryBlock = (
      <form
        key={primary}
        className="pf-fp-form pf-fp-column"
        aria-label={t(`contract.action.${primaryWord ?? primary}`)}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (busy) return;
          if (primary === "client_agreed") {
            setAgreedTouched(true);
            if (!channel || !person.trim()) return;
            send(primary, { channel, counterparty_person: person.trim() });
            return;
          }
          if (primary === "send_to_client") {
            onSend();
            return;
          }
          if (primary !== "attach_scan") send(primary, {});
        }}
      >
        {primary === "client_agreed" ? (
          <OnBehalfFields
            ids={agreedIds}
            channel={channel}
            person={person}
            touched={agreedTouched}
            onChannel={setChannel}
            onPerson={setPerson}
          />
        ) : null}
        {primary === "client_agreed" ? (
          <ClientReceives info={card.client_receives.client_agreed} />
        ) : null}
        {error && !rejecting && !withdrawing ? (
          <p className="pf-field-error" role="alert">
            {error}
          </p>
        ) : null}
        <ActionRow>
          <Button
            // SIGN-NEXT-1: пока подпись за этим сотрудником, главная кнопка экрана — в строке «Ждём подпись»
            type={isMain("contract:status") && !termsOpen ? "primary" : "default"}
            htmlType="submit"
            loading={pending === primary && !rejecting && !withdrawing}
            disabled={busy}
          >
            {t(`contract.action.${primaryWord ?? primary}`)}
          </Button>
        </ActionRow>
      </form>
    );
  }

  // «На подпись» не предлагается, пока по текущей редакции есть запрос (визы, подпись или уже подписан): повтор — `ALREADY_REQUESTED`.
  // Один факт `signing_state` решает и это, и слово шага (ДОГОВОР-ПОДПИСЬ).
  const requestOpen = signingStep(contract.signing_state) !== null;
  const signingHint = signingHintKey("contract", contract.signing_refusal);
  const canReject = may("reject");
  const stateKey = contractStateKey(contract);
  // Шаг «на визах» договора по визам маршрута назван блокировкой с ролями («Нужны визы: …»): одно слово, а не два
  const stateNote =
    stateKey === "projectVisas" && contract.send_blocker && !contract.sent_to_client
      ? null
      : contract.signing_refusal === "AGREED_EDITION_OUTSIDE"
        ? t("contract.state.agreedOutside")
        : stateKey === "projectSigned" && contract.signing_signer
          ? t("contract.state.projectSignedBy", { signer: contract.signing_signer })
          : t(`contract.state.${stateKey}`);
  // a refusal is shown by the form of the next step, else by the block whose button was pressed
  // the remark block shows its own refusals
  const blockError =
    primaryBlock === null && !contract.remark && !rejecting && !withdrawing ? error : null;
  const blockedByTerms = !contract.template && contract.extra_terms?.deviation === "requested";
  return (
    <MainActionContext.Provider value={termsOpen ? "contract:terms" : main}>
      <div className={`pf-dec-panel pf-dec--${variant}`}>
        <section
          className="pf-dec-brief"
          aria-label={t("contract.number", { number: contract.number })}
        >
          {stateNote === null ? null : (
            <p className="pf-dec-note" style={{ margin: 0 }}>
              {stateNote}
            </p>
          )}
          <DefinitionList
            items={[
              {
                label: t("contract.fields.total"),
                value: contract.total ? (
                  <MoneyText value={contract.total.amount} currency={contract.total.currency} />
                ) : null,
              },
              { label: t("contract.fields.created"), value: date(contract.created_at) },
              {
                label: t("contract.fields.agreed"),
                value: contract.client_agreed_at ? (
                  <ContractAgreedValue
                    at={date(contract.client_agreed_at, "datetime")}
                    history={contract.history}
                  />
                ) : null,
              },
              // `signed_at` заполнен только когда подписали обе стороны; наша подпись при любом порядке (до отправки клиенту, до или после его согласования) — отдельная строка с подписантом
              contract.signed_at || signingStep(contract.signing_state) !== "signed"
                ? {
                    label: t("contract.fields.signedBoth"),
                    value: contract.signed_at ? (
                      <>
                        {date(contract.signed_at, "datetime")}
                        {contractSignedNote(contract.history) ? (
                          <>
                            {" · "}
                            {t("contract.fields.signedNote", {
                              note: contractSignedNote(contract.history),
                            })}
                          </>
                        ) : null}
                      </>
                    ) : null,
                  }
                : {
                    label: t("contract.fields.signedOurs"),
                    value:
                      [
                        contract.signing_signer,
                        contract.signing_signed_at
                          ? date(contract.signing_signed_at, "datetime")
                          : "",
                      ]
                        .filter(Boolean)
                        .join(" · ") || null,
                  },
            ]}
          />
          <FileLinks
            items={[
              contract.has_pdf
                ? {
                    url: fileUrl(objectId, "contract", contract.id, "pdf"),
                    label: t("contract.files.pdf"),
                    name: `${contract.number}.pdf`,
                  }
                : null,
              contract.sent_to_client && !FINAL.has(contract.status)
                ? {
                    url: fileUrl(objectId, "contract", contract.id, "docx"),
                    label: t("contract.files.docx"),
                    name: `${contract.number}.docx`,
                  }
                : null,
              contract.has_scan
                ? {
                    url: fileUrl(objectId, "contract", contract.id, "scan"),
                    label: t("contract.files.scan"),
                    name: `${contract.number}-scan`,
                  }
                : null,
            ]}
          />
        </section>

        {contract.template?.actions.includes("sign_ours") ? (
          <ClientReceives info={card.client_receives.sign_contract} />
        ) : null}
        {contract.template ? (
          <ContractTemplateBlock
            onOpen={setTermsOpen}
            error={blockError}
            objectId={objectId}
            template={contract.template}
            current={contract.extra_terms?.current ?? ""}
            approved={contract.extra_terms?.approved ?? false}
            printed={contract.extra_terms?.printed ?? true}
            busy={busy}
            pending={pending}
            send={send}
          />
        ) : null}
        {contract.term?.actions.includes("send_new_edition") ? (
          <ClientReceives info={card.client_receives.send_contract} />
        ) : null}
        {contract.term?.actions.includes("decline_renewal") ? (
          <ClientReceives info={card.client_receives.decline_renewal} />
        ) : null}
        {contract.term ? (
          <ContractTermBlock
            // префикс: у соседнего `ToggleRow` тот же id договора
            key={`term:${String(contract.id)}`}
            term={contract.term}
            renewReceives={card.client_receives.renew_by_agreement}
            busy={busy}
            pending={pending}
            error={error}
            send={send}
          />
        ) : null}
        {/* without a template the conditions block below says why it waits */}
        {contract.send_blocker && !contract.sent_to_client && !blockedByTerms ? (
          <SendBlocker blocker={contract.send_blocker} />
        ) : null}
        {contract.remark ? (
          <RemarkBlock
            remark={contract.remark}
            receives={card.client_receives}
            busy={busy}
            pending={pending}
            error={error && !rejecting && !withdrawing ? error : null}
            send={(action, extra) => {
              send(action, extra);
            }}
            fileHref={
              contract.remark.has_file ? (
                <FileLinks
                  items={[
                    {
                      url: fileUrl(objectId, "contract", contract.id, "remark"),
                      label: t("contract.files.remark", { name: contract.remark.file_name }),
                      name: contract.remark.file_name || `${contract.number}-remark`,
                    },
                  ]}
                />
              ) : null
            }
          />
        ) : null}
        {contract.agreed_remark ? (
          <RemarkBlock
            agreed
            remark={contract.agreed_remark}
            receives={card.client_receives}
            busy={busy}
            pending={pending}
            error={null}
            send={() => undefined}
            fileHref={
              contract.agreed_remark.has_file ? (
                <FileLinks
                  items={[
                    {
                      url: fileUrl(objectId, "contract", contract.id, "remark"),
                      label: t("contract.files.remark", { name: contract.agreed_remark.file_name }),
                      name: contract.agreed_remark.file_name || `${contract.number}-remark`,
                    },
                  ]}
                />
              ) : null
            }
          />
        ) : null}
        {contract.extra_terms ? (
          <ExtraTermsBlock
            onOpen={setTermsOpen}
            error={contract.template ? null : blockError}
            terms={contract.extra_terms}
            templated={Boolean(contract.template)}
            busy={busy}
            pending={pending}
            send={send}
          />
        ) : null}
        {/* КЛИЕНТ-ЗАМЕЧАНИЯ: клиент без Кабинета сообщил замечания — их записывает сотрудник со слов */}
        {contract.record_actions?.includes("record_remark") ? (
          <ClientRecordToggle
            objectId={objectId}
            busy={busy}
            onRecorded={(next) => {
              done(next, "record_remark");
            }}
          />
        ) : null}
        {/* SIGN-ORDER-2: что делать с принятой редакцией; кому новая редакция недоступна — кто её готовит */}
        {agreedOutside ? (
          <span className="pf-hint">
            {t("card.documents.agreedOutside")}
            {may("revise") || card.who_can.request_signing.length === 0
              ? null
              : ` ${t("card.documents.agreedOutsideBy", { names: holderNames(tc, card.who_can.request_signing) })}`}
          </span>
        ) : null}
        {primaryBlock}
        {/* Следующий шаг формой — отдельным блоком, оригинал и отмена за линией: разная ширина не читается одной стопкой */}
        {primaryBlock !== null ? <Divider className="pf-fp-sep" /> : null}
        {/* Сервер даёт строку, пока наша подпись впереди: до «На подпись» и пока круг идёт */}
        <ClientReceives
          {...(contract.status === "client_agreed" || contract.status === "issued_at_operator"
            ? { afterSignature: true }
            : { afterBoth: true })}
          info={card.client_receives.request_signing}
        />
        {/* «На подпись» — следующий шаг: стоит перед оригиналом, отмена — последней и отдельно */}
        {/* Можно ли «На подпись», решает сервер; идущий круг подписи назван словом шага (`signing_state`) */}
        <PaperOriginalBlock
          objectId={objectId}
          contract={contract}
          receives={card.client_receives.record_original}
          before={
            requestOpen ? null : contract.can_request_signing === false ? (
              signingHint ? (
                <span className="pf-hint">{t(signingHint)}</span>
              ) : null
            ) : (
              <SigningButton
                key={contract.id}
                objectId={objectId}
                kind="contract"
                documentId={contract.id}
                holders={card.who_can.request_signing}
                canRecordOriginal={contract.original_actions?.includes("record_original") ?? false}
                originalReceives={card.client_receives.record_original}
                size="middle"
              />
            )
          }
        />

        {/* DOC-CANCEL: отмена договора до подписи; причина обязательна, она попадает в журнал */}
        <ToggleRow
          key={contract.id}
          items={[
            ...(canReject
              ? [
                  {
                    key: "reject",
                    label: t("contract.action.reject"),
                    open: rejecting,
                    danger: true,
                    disabled: busy,
                    onToggle: setRejecting,
                    content: (
                      <ReasonForm
                        labels={{
                          title: t("contract.reject.title"),
                          label: t("contract.reject.reason.label"),
                          hint: t("contract.reject.reason.hint"),
                          submit: t("contract.reject.submit"),
                          cancel: t("contract.reject.cancel"),
                          disabled: t("contract.reject.disabled"),
                        }}
                        busy={act.isPending}
                        error={rejecting ? error : null}
                        onSubmit={(reason) => {
                          send("reject", { reason });
                        }}
                        onCancel={() => {
                          setRejecting(false);
                          setError(null);
                        }}
                      />
                    ),
                  },
                ]
              : []),
            ...(may("withdraw")
              ? [
                  {
                    key: "withdraw",
                    label: t("contract.action.withdraw"),
                    open: withdrawing,
                    danger: true,
                    disabled: busy,
                    onToggle: setWithdrawing,
                    content: (
                      <ReasonForm
                        labels={{
                          title: t("contract.withdraw.title"),
                          label: t("contract.withdraw.reason.label"),
                          hint: t("contract.withdraw.reason.hint"),
                          submit: t("contract.withdraw.submit"),
                          cancel: t("contract.withdraw.cancel"),
                          disabled: t("contract.withdraw.disabled"),
                        }}
                        busy={act.isPending}
                        error={withdrawing ? error : null}
                        onSubmit={(reason) => {
                          send("withdraw", { reason });
                        }}
                        onCancel={() => {
                          setWithdrawing(false);
                          setError(null);
                        }}
                      />
                    ),
                  },
                ]
              : []),
          ]}
        />
      </div>
    </MainActionContext.Provider>
  );
}

/** Кнопка строки «Договор»: сформировать проект, пока договора нет (тот же вызов, что был во вкладке окна). */
export function ContractCreateButton({ objectId }: { objectId: string }) {
  const { t } = useTranslation("projects");
  const isMain = useIsMain();
  const failedText = useFailedText();
  const { message } = App.useApp();
  const apply = useApplyCard(objectId);
  const [error, setError] = useState<string | null>(null);
  const create = useCreateEdsProjectContract({
    mutation: {
      onError: (e) => {
        failedText(e, setError);
      },
    },
  });
  return (
    <>
      <Button
        size="small"
        type={isMain("contract:create") ? "primary" : "default"}
        aria-label={t("card.documents.createContractLabel")}
        loading={create.isPending}
        disabled={create.isPending}
        onClick={() => {
          setError(null);
          create.mutate(
            { ref: projectRef(objectId) },
            {
              onSuccess: (next) => {
                apply(next);
                void message.success(t("contract.done.create"));
              },
            },
          );
        }}
      >
        {t("card.documents.createContract")}
      </Button>
      {error ? (
        <p className="pf-field-error" role="alert">
          {error}
        </p>
      ) : null}
    </>
  );
}

/** Действия по договору в строке документа: следующий шаг, скан, отклонение, отправка на подпись. Что можно — решает ERP. */
export function ContractPanel({
  card,
  objectId,
  onSend,
}: {
  card: ProjectCard;
  objectId: string;
  onSend: () => void;
}) {
  return <ContractBody card={card} objectId={objectId} variant="panel" onSend={onSend} />;
}
