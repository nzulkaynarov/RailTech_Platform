import { Alert, App, Button, Dropdown, Input, Radio, Select } from "antd";
import { Dialog } from "../../../shared/ui/Dialog";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { ApiError } from "../../../shared/api/errors";
import type {
  LetterCard,
  LetterInstruction,
  RequestCreatedView,
} from "../../../shared/api/generated/model";
import {
  addCoExecutor,
  closeLetterWithoutReply,
  completeInstruction,
  createPartnerApplication,
  reopenLetter,
  returnInstructionToAuthor,
  useListDictionaryItems,
  useListEdsStaff,
} from "../../../shared/api/generated/platform-bff";
import { DateField } from "../../../shared/ui/DateField";
import { companyDate } from "../inbox/api";
import { localName } from "../dictionaries";
import { useRefreshLetters } from "../inbox/api";
import { RequestForm } from "../../crm/request/RequestForm";

const CLOSE_REASONS = "close-reasons";
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

function errorText(failure: unknown, fallback: string): string {
  return failure instanceof ApiError ? failure.message || fallback : fallback;
}

/** Название причины закрытия на языке сотрудника; нет в справочнике — код. */
function useReasonName(): (code: string | null | undefined) => string {
  const { i18n } = useTranslation();
  const reasons = useListDictionaryItems(CLOSE_REASONS, undefined, {
    query: { staleTime: 60_000 },
  });
  return (code) => {
    if (!code) return "";
    const item = reasons.data?.items.find((r) => r.code === code);
    return item ? localName(item.name, i18n.language) : code;
  };
}

/** Окно «Закрыть без ответа»: причина из справочника, пояснение — если причина его требует. */
function CloseDialog({ letter, onClose }: { letter: LetterCard; onClose: () => void }) {
  const { t, i18n } = useTranslation("letters");
  const { message } = App.useApp();
  const refresh = useRefreshLetters();
  const reasons = useListDictionaryItems(CLOSE_REASONS, undefined, {
    query: { staleTime: 60_000 },
  });
  const [reason, setReason] = useState<string | undefined>();
  const [comment, setComment] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const picked = reasons.data?.items.find((r) => r.code === reason);
  const needComment = picked?.attrs["comment_required"] === true;
  const run = async () => {
    if (!reason) return;
    setPending(true);
    setError(null);
    try {
      await closeLetterWithoutReply(letter.id, { reason, comment: comment.trim() || null });
      void message.success(t("outcome.close.done", { number: letter.number }));
      onClose();
      await refresh();
    } catch (failure) {
      setError(errorText(failure, t("outcome.failed")));
    } finally {
      setPending(false);
    }
  };
  return (
    <Dialog
      open
      title={t("outcome.close.title", { number: letter.number })}
      onCancel={onClose}
      okLabel={t("outcome.close.submit")}
      loading={pending}
      okDisabled={!reason || (needComment && !comment.trim())}
      onOk={() => void run()}
      cancelLabel={t("outcome.cancel")}
    >
      <div className="pf-mail-actions">
        <label htmlFor="close-reason">{t("outcome.close.reason")}</label>
        <Select
          id="close-reason"
          value={reason}
          loading={reasons.isPending}
          options={(reasons.data?.items ?? [])
            .filter((r) => r.active)
            .map((r) => ({ value: r.code, label: localName(r.name, i18n.language) }))}
          onChange={(value: string) => {
            setReason(value);
          }}
        />
        <label htmlFor="close-comment">
          {needComment ? t("outcome.close.commentRequired") : t("outcome.close.comment")}
        </label>
        <Input.TextArea
          id="close-comment"
          rows={3}
          maxLength={2000}
          value={comment}
          aria-required={needComment || undefined}
          onChange={(event) => {
            setComment(event.target.value);
          }}
        />
        {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
      </div>
    </Dialog>
  );
}

/** Окно «Вернуть автору резолюции»: причина обязательна. */
function ReturnDialog({
  letter,
  instruction,
  onClose,
}: {
  letter: LetterCard;
  instruction: LetterInstruction;
  onClose: () => void;
}) {
  const { t } = useTranslation("letters");
  const { message } = App.useApp();
  const refresh = useRefreshLetters();
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    setPending(true);
    setError(null);
    try {
      await returnInstructionToAuthor(instruction.id, { reason: reason.trim() });
      void message.success(t("outcome.return.done", { number: letter.number }));
      onClose();
      await refresh();
    } catch (failure) {
      setError(errorText(failure, t("outcome.failed")));
    } finally {
      setPending(false);
    }
  };
  return (
    <Dialog
      open
      title={t("outcome.return.title", { number: letter.number })}
      onCancel={onClose}
      okLabel={t("outcome.return.submit")}
      loading={pending}
      okDisabled={!reason.trim()}
      onOk={() => void run()}
      cancelLabel={t("outcome.cancel")}
    >
      <div className="pf-mail-actions">
        <label htmlFor="return-reason">{t("outcome.return.reason")}</label>
        <Input.TextArea
          id="return-reason"
          rows={3}
          maxLength={4000}
          value={reason}
          aria-required
          onChange={(event) => {
            setReason(event.target.value);
          }}
        />
        {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
      </div>
    </Dialog>
  );
}

/** План 1.9: «Привлечь соисполнителя» — кто, что сделать, срок не позже своего; отчёт придёт ответственному. */
function CoExecutorDialog({
  letter,
  instruction,
  onClose,
}: {
  letter: LetterCard;
  instruction: LetterInstruction;
  onClose: () => void;
}) {
  const { t } = useTranslation("letters");
  const { message } = App.useApp();
  const refresh = useRefreshLetters();
  const staff = useListEdsStaff({ query: { staleTime: 5 * 60_000 } });
  const busy = new Set((letter.instructions ?? []).map((i) => i.person.id));
  const [person, setPerson] = useState<string | undefined>();
  const [text, setText] = useState("");
  const [due, setDue] = useState<string | null>(instruction.due);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    if (!person || !due || !text.trim()) return;
    setPending(true);
    setError(null);
    try {
      await addCoExecutor(letter.id, { person_id: person, text: text.trim(), due });
      void message.success(t("outcome.co.done", { number: letter.number }));
      onClose();
      await refresh();
    } catch (failure) {
      setError(errorText(failure, t("outcome.failed")));
    } finally {
      setPending(false);
    }
  };
  return (
    <Dialog
      open
      title={t("outcome.co.title", { number: letter.number })}
      onCancel={onClose}
      okLabel={t("outcome.co.submit")}
      loading={pending}
      okDisabled={!person || !due || !text.trim()}
      onOk={() => void run()}
      cancelLabel={t("outcome.cancel")}
    >
      <div className="pf-mail-actions">
        <label htmlFor="co-person">{t("outcome.co.person")}</label>
        <Select
          id="co-person"
          showSearch
          optionFilterProp="label"
          value={person}
          loading={staff.isPending}
          options={(staff.data?.items ?? [])
            .filter((p) => !busy.has(p.id))
            .map((p) => ({
              value: p.id,
              label: p.position ? `${p.name} · ${p.position}` : p.name,
            }))}
          onChange={setPerson}
        />
        <label htmlFor="co-text">{t("outcome.co.text")}</label>
        <Input.TextArea
          id="co-text"
          rows={3}
          maxLength={2000}
          value={text}
          onChange={(event) => {
            setText(event.target.value);
          }}
        />
        <label htmlFor="co-due">{t("outcome.co.due")}</label>
        <DateField
          id="co-due"
          value={due}
          min={companyDate()}
          max={instruction.due}
          onChange={setDue}
        />
        {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
      </div>
    </Dialog>
  );
}

type Kind = "client_request" | "partner_application" | "memo";

/**
 * Подключение партнёра из письма (план 1.9): компания, ИНН, почта и суть подставлены из письма; заявка уходит в очередь
 * «Заявки на подключение» — дальше обычный договорный шлюз. Поручение закрывается ссылкой на заявку.
 */
export function PartnerDialog({
  letter,
  onClose,
  onCreated,
}: {
  letter: LetterCard;
  onClose: () => void;
  onCreated: (id: string) => Promise<void>;
}) {
  const { t } = useTranslation("letters");
  const sender = letter.sender.contact ?? "";
  const [values, setValues] = useState({
    company: letter.sender.name ?? "",
    inn: letter.sender.inn ?? "",
    contact: "",
    email: EMAIL.test(sender) ? sender : "",
    offer: letter.summary,
  });
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ready = [values.company, values.contact, values.email, values.offer].every(
    (v) => v.trim() !== "",
  );
  const run = async () => {
    if (!ready) return;
    setPending(true);
    setError(null);
    try {
      const created = await createPartnerApplication({
        company_name: values.company.trim(),
        inn: values.inn.trim(),
        contact_name: values.contact.trim(),
        email: values.email.trim(),
        categories_description: values.offer.trim(),
        source_ref: letter.number,
      });
      await onCreated(created.id);
    } catch (failure) {
      setError(errorText(failure, t("outcome.failed")));
    } finally {
      setPending(false);
    }
  };
  const fields = [
    ["company", 255],
    ["inn", 32],
    ["contact", 255],
    ["email", 254],
  ] as const;
  return (
    <FormSheet
      layer="drawer"
      title={t("outcome.hand.partnerTitle", { number: letter.number })}
      submitLabel={t("outcome.hand.partnerSubmit")}
      saving={pending}
      submitDisabled={!ready}
      onSubmit={() => void run()}
      onCancel={onClose}
      error={error ? <Alert type="error" showIcon role="alert" message={error} /> : undefined}
    >
      <div className="pf-mail-actions">
        {fields.map(([key, max]) => (
          <div key={key} className="pf-mail-actions">
            <label htmlFor={`hand-${key}`}>{t(`outcome.hand.${key}`)}</label>
            <Input
              id={`hand-${key}`}
              maxLength={max}
              value={values[key]}
              onChange={(event) => {
                setValues((prev) => ({ ...prev, [key]: event.target.value }));
              }}
            />
          </div>
        ))}
        <label htmlFor="hand-offer">{t("outcome.hand.offer")}</label>
        <Input.TextArea
          id="hand-offer"
          rows={3}
          maxLength={4000}
          value={values.offer}
          onChange={(event) => {
            setValues((prev) => ({ ...prev, offer: event.target.value }));
          }}
        />
      </div>
    </FormSheet>
  );
}

/**
 * Заявка клиента из письма: форма «Создать заявку» с файлом этого письма и названием отправителя (ВХОД-1). Компания без
 * карточки клиента не тупик: карточка заводится вместе с заявкой. Кто создал — решает вызывающий (закрыть поручение или
 * просто показать результат).
 */
export function RequestSheet({
  letter,
  onClose,
  onCreated,
  title,
  error = null,
}: {
  letter: LetterCard;
  onClose: () => void;
  onCreated: (result: RequestCreatedView) => void;
  title?: string;
  error?: string | null;
}) {
  const { t } = useTranslation("letters");
  const file = letter.files[0];
  return (
    // Заявка клиента — длинная форма со своими кнопками: широкая панель без подвала (стандарт интерфейса §6)
    <FormSheet
      layer="drawer"
      wide
      readOnly
      title={title ?? t("outcome.hand.title", { number: letter.number })}
      onCancel={onClose}
      error={error ? <Alert type="error" showIcon role="alert" message={error} /> : undefined}
    >
      <RequestForm
        key={letter.id}
        lead={null}
        clientId={null}
        letterFile={file ? { id: file.id, name: file.name } : null}
        letterHint={{
          company: letter.sender.name ?? "",
          summary: letter.summary,
          email: EMAIL.test(letter.sender.contact ?? "") ? (letter.sender.contact ?? "") : "",
        }}
        onCreated={onCreated}
        onCancel={onClose}
      />
    </FormSheet>
  );
}

/**
 * «Передать в работу» (план 1.9, исследование 2026-11-11 §4.2): из письма создаётся заявка клиента (форма с файлом этого
 * письма) или служебная записка (форма документа); созданный объект закрывает поручение ссылкой на себя.
 */
function HandOverDialog({
  letter,
  instruction,
  onClose,
}: {
  letter: LetterCard;
  instruction: LetterInstruction;
  onClose: () => void;
}) {
  const { t } = useTranslation("letters");
  const { me } = useAuth();
  const { message } = App.useApp();
  const navigate = useNavigate();
  const refresh = useRefreshLetters();
  const canRequest = canEdit(me, "crm.clients");
  const canPartner = canEdit(me, "erp.stock");
  const canMemo = canEdit(me, "eds.memo.create");
  const [kind, setKind] = useState<Kind>(
    canRequest ? "client_request" : canPartner ? "partner_application" : "memo",
  );
  const [step, setStep] = useState<"choose" | "request" | "partner">("choose");
  const [error, setError] = useState<string | null>(null);

  const next = () => {
    if (kind === "memo") {
      const search = new URLSearchParams({
        type: "memo",
        handover: instruction.id,
        from: letter.number,
      });
      void navigate(`/eds/new?${search.toString()}`);
      return;
    }
    setStep(kind === "partner_application" ? "partner" : "request");
  };
  const linkRequest = async (deal: number) => {
    setError(null);
    try {
      await completeInstruction(instruction.id, {
        handed_to: { kind: "client_request", id: String(deal) },
      });
      void message.success(t("outcome.hand.done", { number: letter.number }));
      await refresh();
    } catch (failure) {
      setError(errorText(failure, t("outcome.failed")));
    }
  };

  if (step === "partner") {
    return (
      <PartnerDialog
        letter={letter}
        onClose={onClose}
        onCreated={async (id) => {
          await completeInstruction(instruction.id, {
            handed_to: { kind: "partner_application", id },
          });
          void message.success(t("outcome.hand.done", { number: letter.number }));
          onClose();
          await refresh();
        }}
      />
    );
  }
  if (step === "request") {
    return (
      <RequestSheet
        letter={letter}
        onClose={onClose}
        error={error}
        onCreated={(result) => void linkRequest(result.deal)}
      />
    );
  }
  return (
    <Dialog
      open
      title={t("outcome.hand.title", { number: letter.number })}
      onCancel={onClose}
      okLabel={t("outcome.hand.next")}
      okDisabled={
        kind === "client_request" ? !canRequest : kind === "memo" ? !canMemo : !canPartner
      }
      onOk={next}
      cancelLabel={t("outcome.cancel")}
    >
      <div className="pf-mail-actions">
        <Radio.Group
          aria-label={t("outcome.hand.what")}
          value={kind}
          onChange={(event) => {
            setKind(event.target.value as Kind);
          }}
          options={[
            { value: "client_request", label: t("outcome.hand.request"), disabled: !canRequest },
            {
              value: "partner_application",
              label: t("outcome.hand.partner"),
              disabled: !canPartner,
            },
            { value: "memo", label: t("outcome.hand.memo"), disabled: !canMemo },
          ]}
        />
      </div>
    </Dialog>
  );
}

/**
 * «Ещё» у поручения ответственного (решение владельца 2026-11-11): «Передать в работу», соисполнитель, «Закрыть без
 * ответа» и «Вернуть автору».
 * Соисполнителю исход письма не положен — меню нет.
 */
export function OutcomeMenu({
  letter,
  instruction,
}: {
  letter: LetterCard;
  instruction: LetterInstruction;
}) {
  const { t } = useTranslation("letters");
  const [open, setOpen] = useState<"hand" | "close" | "return" | "co" | null>(null);
  if (instruction.role !== "responsible" || instruction.status !== "in_work") return null;
  const someoneDone = (letter.instructions ?? []).some((i) => i.status === "executed");
  return (
    <>
      <Dropdown
        trigger={["click"]}
        menu={{
          items: [
            { key: "hand", label: t("outcome.hand.action") },
            { key: "co", label: t("outcome.co.action") },
            { key: "close", label: t("outcome.close.action") },
            { key: "return", label: t("outcome.return.action"), disabled: someoneDone },
          ],
          onClick: ({ key }) => {
            setOpen(key as "hand" | "close" | "return" | "co");
          },
        }}
      >
        <Button>{t("outcome.more")}</Button>
      </Dropdown>
      {open === "close" ? (
        <CloseDialog
          letter={letter}
          onClose={() => {
            setOpen(null);
          }}
        />
      ) : null}
      {open === "hand" ? (
        <HandOverDialog
          letter={letter}
          instruction={instruction}
          onClose={() => {
            setOpen(null);
          }}
        />
      ) : null}
      {open === "co" ? (
        <CoExecutorDialog
          letter={letter}
          instruction={instruction}
          onClose={() => {
            setOpen(null);
          }}
        />
      ) : null}
      {open === "return" ? (
        <ReturnDialog
          letter={letter}
          instruction={instruction}
          onClose={() => {
            setOpen(null);
          }}
        />
      ) : null}
    </>
  );
}

/** Плашка закрытого без ответа письма: причина и пояснение; автору резолюции — «Вернуть в работу». */
export function ClosedBanner({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  const { me } = useAuth();
  const { message } = App.useApp();
  const refresh = useRefreshLetters();
  const reasonName = useReasonName();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (letter.status !== "closed") return null;
  const author = letter.office_resolution?.decided_by.id === me.id;
  const reopen = async () => {
    setPending(true);
    setError(null);
    try {
      await reopenLetter(letter.id);
      void message.success(t("outcome.reopen.done", { number: letter.number }));
      await refresh();
    } catch (failure) {
      setError(errorText(failure, t("outcome.failed")));
    } finally {
      setPending(false);
    }
  };
  return (
    <Alert
      type="info"
      showIcon
      role="status"
      message={t("outcome.closedBanner", { reason: reasonName(letter.close_reason) })}
      description={
        <>
          {letter.close_comment ? <p>{letter.close_comment}</p> : null}
          {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
          {author ? (
            <Button loading={pending} onClick={() => void reopen()}>
              {t("outcome.reopen.action")}
            </Button>
          ) : null}
        </>
      }
    />
  );
}
