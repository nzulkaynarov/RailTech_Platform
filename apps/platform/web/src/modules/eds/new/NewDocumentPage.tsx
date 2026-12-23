import { Alert, App, Button, Card, Checkbox, Input, Select, Skeleton } from "antd";
import { type ReactNode, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate, useSearchParams } from "react-router";

import { canEdit, canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useViewport } from "../../../app/shell/useViewport";
import { ApiError } from "../../../shared/api/errors";
import type { EdsDocument, EdsDocumentKind } from "../../../shared/api/generated/model";
import {
  completeInstruction,
  createEdsDocument,
  requestEdsDocumentRegistration,
  useGetEdsDocument,
  useGetEdsLetterhead,
  useGetLetter,
  useGetDocflowSettings,
  useListEdsSigners,
  useListEdsStaff,
  useUpdateEdsDocument,
} from "../../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { useFormat } from "../../../shared/lib/useFormat";
import { BodyEditor } from "../../../shared/ui/BodyEditor/BodyEditor";
import { LetterAssist } from "./LetterAssist";
import { type BodyLang, bodyLang, isBlank } from "../../../shared/ui/BodyEditor/bodyModel";
import { DateField } from "../../../shared/ui/DateField";
import { EmployeePicker } from "../../../shared/ui/EmployeePicker";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { PageHeader } from "../../../shared/ui/PageHeader";
import {
  type RemainingItem,
  StepRemaining,
  type StepSection,
  StepSections,
} from "../../../shared/ui/StepSections/StepSections";
import { useLeftSteps } from "../../../shared/ui/StepSections/useLeftSteps";
import {
  type FieldKey,
  fieldText,
  reasonText,
  savedDocumentId,
  serverFields,
} from "../documents/errors";
import { LetterPdfPanel } from "../documents/LetterPdfPanel";
import { parseDocumentId, useRefreshDocuments } from "../documents/params";
import { useRefreshLetters } from "../inbox/api";
import { type AutoFilled, NO_AUTO, applyCompany, applyPerson } from "./recipientPick";
import { AttachmentsField } from "./AttachmentsField";
import { DealField } from "./DealField";
import { CompanyPicker, PersonPicker } from "../../../shared/ui/pickers";
import {
  type Attachment,
  EMPTY_FORM,
  FIELD_ORDER,
  type FormErrors,
  type FormValues,
  fieldElementId,
  fromDocument,
  isLetter,
  parseAmount,
  kindFromParam,
  replyPrefill,
  replyRef,
  routeKind,
  type SubmitMode,
  todayInCompanyZone,
  validateDraft,
  toCreateBody,
  toUpdateBody,
  validate,
} from "./formModel";

import "../documents/documents.css";
import "./new.css";
import { UnitLabel } from "../../../shared/ui/UnitLabel";
import { unitOf } from "../../../shared/lib/unit";
import { PageFrame } from "../../../shared/ui/PageFrame";

// x-free-text: signatory_position — a letter may be signed by an acting head («и. о.»); the directory position stays as it is (ЕД-6)
// x-record-snapshot-of: signatory_name — the name is copied from the picked employee

/** Типы внутреннего документа; исходящее письмо — отдельный экран без выбора типа (план 2026-11-12 п. 0.2). */
const INTERNAL_KINDS: readonly EdsDocumentKind[] = ["memo", "application", "report"];

function Field({
  id,
  label,
  hint,
  error,
  children,
}: {
  id: string;
  label: ReactNode;
  hint?: ReactNode;
  error?: string | undefined;
  children: ReactNode;
}) {
  return (
    <div className="pf-fp-field">
      <label htmlFor={id}>{label}</label>
      {children}
      {error ? (
        <span className="pf-field-error" id={`${id}-error`} role="alert">
          {error}
        </span>
      ) : null}
      {hint ? (
        <span className="pf-hint" id={`${id}-hint`}>
          {hint}
        </span>
      ) : null}
    </div>
  );
}

/** Случайный ключ повтора; `crypto.randomUUID` есть не везде (небезопасный контекст, старый движок) — запасной путь. */
function newKey(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}-${Math.random().toString(16).slice(2)}`;
}

function describedBy(id: string, hasHint: boolean, hasError: boolean): string | undefined {
  const parts = [hasError ? `${id}-error` : "", hasHint ? `${id}-hint` : ""].filter(Boolean);
  return parts.length > 0 ? parts.join(" ") : undefined;
}

/** Поле → шаг формы: текст — на шаге «Текст», остальное — на шаге «О документе». */
function sectionOf(field: string): SectionKey {
  return field === "text" || field === "invoice" ? "body" : "about";
}

function focusField(field: FieldKey): void {
  window.setTimeout(() => {
    document.getElementById(fieldElementId(field))?.focus();
  }, 0);
}

interface ServerNote {
  text: string;
  saved: boolean;
}

type SectionKey = "about" | "body" | "route" | "check";
type Action = "draft" | "submit" | "handover";

/**
 * Форма документа (SPEC-v3 §3.2, §7.3): тип, тема, кому, текст, сумма и «нужно до», вложения, связь с проектом. Главная
 * кнопка отправляет на согласование, вторичная сохраняет черновик. Письмо (P4) — на бланке компании: тело блоками, «кому»,
 * почта адресата, подписант и настоящий PDF рядом; последний шаг у всех — «Передать на подпись» (СЦ-9: номер письмо
 * получает только при подписании). Ошибка сервера — «Не отправлено:
 * причина», введённое остаётся; если документ уже создан, а отправка отклонена, следующая попытка идёт по тому же черновику.
 */
function DocumentForm({
  initial,
  draft,
  prefilledFrom = null,
  handOver = null,
}: {
  initial: FormValues;
  draft: EdsDocument | null;
  /** Номер ВХ, из которого заполнены корреспондент, почта и тема (EDS-REPLY-1) */
  prefilledFrom?: string | null;
  /** «Передать в работу» (план 1.9): отправленная служебка закрывает поручение по письму ссылкой на себя */
  handOver?: { instruction: string; letter: string } | null;
}) {
  const { t, i18n } = useTranslation(["documents", "modules"]);
  const { me } = useAuth();
  const { message } = App.useApp();
  const navigate = useNavigate();
  const { mobile } = useViewport();
  const refresh = useRefreshDocuments();
  const refreshLetters = useRefreshLetters();
  const canLink = canSee(me, { anyOf: ["crm.clients", "eds.projects"] });
  const canCompany = canEdit(me, "company.settings");
  const [values, setValues] = useState<FormValues>(initial);
  // Пункт 1.6 плана: согласующие и получатели копии — из сотрудников EDS (без автора: он отправляет сам).
  const staff = useListEdsStaff({ query: { staleTime: 5 * 60_000 } });
  const people = (staff.data?.items ?? [])
    .filter((p) => p.id !== me.id)
    .map((p) => ({ value: p.id, label: p.position ? `${p.name} · ${p.position}` : p.name }));
  // ЕД-6: подписант письма — из держателей права подписи (без автора, если есть другие), не вписывается текстом.
  const signersQuery = useListEdsSigners({ query: { staleTime: 60_000 } });
  const allSigners = signersQuery.data?.items ?? [];
  // Автор — держатель права подписи: главная кнопка письма называет то, что произойдёт, — подписать и отправить (Б-8)
  // Факт документа (`can_sign` сохранённого черновика) сильнее списка держателей права.
  const [savedCanSign, setSavedCanSign] = useState<boolean | null>(null);
  // До сохранения — по списку держателей права и правилу «автор подписывает своё письмо» (настройка компании): нет
  // права читать правило или оно выключено — остаётся «Передать на подпись».
  const docflow = useGetDocflowSettings({
    query: { enabled: isLetter(values.kind), staleTime: 60_000, retry: false },
  });
  const authorMaySign = docflow.data?.author_may_sign_own_letter === true;
  const meSigns =
    savedCanSign ?? draft?.can_sign ?? (authorMaySign && allSigners.some((p) => p.id === me.id));
  const listed = allSigners.length > 1 ? allSigners.filter((p) => p.id !== me.id) : allSigners;
  // The saved choice may have lost the signing right and left the list: keep showing the name, never the raw id.
  const signers =
    values.signerId && !listed.some((p) => p.id === values.signerId)
      ? [
          ...listed,
          { id: values.signerId, name: values.signatoryName || values.signerId, position: null },
        ]
      : listed;
  // Отказ сервера по полям: проверить заранее нельзя; снимается правкой формы. Клиентские ошибки — живые, ниже.
  const [serverErrors, setServerErrors] = useState<FormErrors>({});
  // Секции по шагам (platform-frontend.md §4.1a): новый документ — с первой, черновик — с проверки.
  const [active, setActive] = useState<SectionKey>(draft ? "check" : "about");
  // Шаги, которые человек уже покидал: требования и ошибки полей видны на них; открытый черновик — все шаги пройдены.
  const { left, markLeft } = useLeftSteps(active, draft ? ["about", "body", "route"] : []);
  const [note, setNote] = useState<ServerNote | null>(null);
  const [savedId, setSavedId] = useState<string | null>(draft?.id ?? null);
  // Id сохранённого черновика без ожидания перерисовки: «Показать PDF» сразу после создания идёт по тому же документу.
  const savedRef = useRef<string | null>(draft?.id ?? null);
  // what the company and person pickers filled themselves: only that may be replaced when the choice changes
  const autoRef = useRef<AutoFilled>(NO_AUTO);
  const [creating, setCreating] = useState(false);
  const [handingOver, setHandingOver] = useState(false);
  // Ключ повтора создания: на экземпляр формы и тело запроса — потерянный ответ не заведёт второй документ.
  const idempotency = useRef<{ body: string; key: string } | null>(null);
  const update = useUpdateEdsDocument();
  const pending = creating || update.isPending || handingOver;
  const uploading = values.attachments.some((a) => a.status === "uploading");
  const letter = isLetter(values.kind);
  const letterhead = useGetEdsLetterhead({ query: { enabled: letter, staleTime: 60_000 } });
  const today = todayInCompanyZone();
  // План 1.4: «Перевести на английский» делает письмо английским; иначе язык письма — язык интерфейса
  const [letterLang, setLetterLang] = useState<BodyLang | null>(null);
  // Редактор неуправляемый: вставка помощника меняет revision — редактор берёт тело целиком
  const [bodyRevision, setBodyRevision] = useState(0);
  const lang = letterLang ?? bodyLang(i18n.language);
  // СЦ-9: письмо на бланке не регистрируется без подписи — последний шаг формы «Передать на подпись»; номер, подпись и
  // отправка адресату — в карточке письма. Автор, который сам подписывает (`Document.can_sign`), подписывает там же.
  const handover = letter;
  // Условие до действия (`ui-standard.md` §14 п. 2): почта не подключена — форма говорит это сразу.
  const mailConnected = letterhead.data?.mail_connected !== false;

  // Один валидатор на всё: галочка шага, «Осталось» и отправка. Ошибка у поля видна, когда шаг уже покидали.
  const allErrors = validate(values, today);
  const errors: FormErrors = {
    ...Object.fromEntries(
      FIELD_ORDER.filter((field) => allErrors[field] && left.has(sectionOf(field))).map((field) => [
        field,
        true,
      ]),
    ),
    ...serverErrors,
  };
  // Для черновика контракт требует тему и текст; форматы суммы, срока и почты проверяет само нажатие «Сохранить черновик».
  const draftReady =
    values.subject.trim() !== "" && (letter ? !isBlank(values.body) : values.text.trim() !== "");
  // A refusal from the server marks its step until the field is edited (`set` clears serverErrors).
  const serverInvalid = (key: SectionKey) =>
    Object.keys(serverErrors).some((field) => sectionOf(field) === key);
  const needs = (key: SectionKey): string[] => [
    ...FIELD_ORDER.filter((field) => allErrors[field] && sectionOf(field) === key).map((field) =>
      fieldText(t, field),
    ),
    ...(key === "body" && uploading ? [t("documents:form.validation.uploading")] : []),
  ];

  const set = <K extends keyof FormValues>(key: K, value: FormValues[K]) => {
    setServerErrors({});
    setValues((prev) => ({ ...prev, [key]: value }));
  };
  const setAttachments = (updater: (prev: Attachment[]) => Attachment[]) => {
    setValues((prev) => ({ ...prev, attachments: updater(prev.attachments) }));
  };

  /** Создать или сохранить документ; `mode` — отправить ли (письмо — зарегистрировать и отправить адресату). */
  const persist = async (mode: SubmitMode): Promise<EdsDocument> => {
    const current = savedRef.current;
    if (current) {
      const doc = await update.mutateAsync({ id: current, data: toUpdateBody(values, mode, lang) });
      setSavedCanSign(doc.can_sign === true);
      return doc;
    }
    const body = toCreateBody(values, mode, lang);
    const json = JSON.stringify(body);
    if (idempotency.current?.body !== json) idempotency.current = { body: json, key: newKey() };
    setCreating(true);
    try {
      const doc = await createEdsDocument(body, {
        headers: { "Idempotency-Key": idempotency.current.key },
      });
      savedRef.current = doc.id;
      setSavedId(doc.id);
      setSavedCanSign(doc.can_sign === true);
      return doc;
    } finally {
      setCreating(false);
    }
  };

  /** `draftOnly` — «Сохранить черновик»: достаточно темы, текста и верных форматов, остальное нужно к отправке. */
  const check = (draftOnly = false): boolean => {
    const found = draftOnly ? validateDraft(values, today) : validate(values, today);
    setNote(null);
    const first = FIELD_ORDER.find((field) => found[field]);
    if (first) {
      // Явное действие («Показать PDF», «Сохранить черновик») открывает шаг с недостающим, фокус — после отрисовки.
      markLeft([sectionOf(first)]);
      setActive(sectionOf(first));
      focusField(first);
      return false;
    }
    return true;
  };

  const fail = (error: unknown, submit: boolean) => {
    const id = savedDocumentId(error);
    if (id) {
      savedRef.current = id;
      setSavedId(id);
    }
    if (id || savedRef.current) refresh();
    const fields = serverFields(error);
    setServerErrors(Object.fromEntries(fields.map((field) => [field, true])));
    if (fields.length > 0) {
      markLeft(fields.map(sectionOf));
      setActive(fields.every((field) => field === "text") ? "body" : "about");
    }
    setNote({
      text: t(submit ? "documents:form.error.send" : "documents:form.error.save", {
        reason: reasonText(t, error),
      }),
      saved: error instanceof ApiError && error.details["saved"] === true,
    });
    const firstField = FIELD_ORDER.find((field) => fields.includes(field));
    if (firstField) focusField(firstField);
  };

  const run = async (action: Action) => {
    if (!check(action === "draft")) return;
    const submit = action !== "draft";
    try {
      let doc = await persist(action === "submit" ? { submit: true } : { submit: false });
      // Письмо, которое автор подписывает сам, не передаётся себе: черновик сохранён, «Подписать» — в карточке
      const signHere = action === "handover" && doc.can_sign;
      if (action === "handover" && !signHere) {
        setHandingOver(true);
        try {
          doc = await requestEdsDocumentRegistration(doc.id);
        } finally {
          setHandingOver(false);
        }
      }
      let handed = false;
      if (handOver && action === "submit" && !letter) {
        try {
          await completeInstruction(handOver.instruction, {
            handed_to: { kind: "memo", id: doc.id },
          });
          handed = true;
          void refreshLetters(); // карточка письма и «Мои задачи» — уже с закрытым поручением
        } catch (error) {
          void message.error(
            t("documents:form.handover.failed", {
              reason: error instanceof ApiError ? error.message : "",
            }),
          );
        }
      }
      refresh();
      const toast = handed
        ? t("documents:form.handover.done", { number: doc.number ?? "", letter: handOver?.letter })
        : action === "draft" || signHere
          ? t("documents:form.toast.draft")
          : action === "handover"
            ? t("documents:form.toast.handover")
            : t("documents:form.toast.sent", { number: doc.number ?? "" });
      void message.success(toast);
      // «Сохранить черновик» не уводит из формы: письмо можно дописать, PDF и «Показать PDF» работают с тем же документом
      if (action === "draft") return;
      // Автор с правом подписи: карточка письма открывается сразу с окном «Способ отправки» (Б-8)
      void navigate({
        pathname: "/eds/documents",
        search: `?box=${letter ? "outgoing" : "internal"}&scope=mine&doc=${doc.id}${mobile ? "" : "&panel=open"}${signHere ? "&sign=1" : ""}`,
      });
    } catch (error) {
      fail(error, submit);
    }
  };

  /** «Показать PDF»: сохранить черновик (без перехода) и отдать его id блоку PDF. */
  // Страницы строятся сами (пункт «Ш»): незаполненная форма — молча ждём, без ошибок у полей.
  const prepareQuiet = async (): Promise<string | null> => {
    if (Object.keys(validate(values, today)).length > 0 || uploading) return null;
    try {
      const doc = await persist({ submit: false });
      refresh();
      return doc.id;
    } catch {
      return null;
    }
  };

  const prepare = async (): Promise<string | null> => {
    if (!check()) return null;
    try {
      const doc = await persist({ submit: false });
      refresh();
      return doc.id;
    } catch (error) {
      fail(error, false);
      return null;
    }
  };

  const ids = {
    kind: "doc-kind",
    subject: fieldElementId("subject"),
    text: fieldElementId("text"),
    amount: fieldElementId("amount"),
    due: fieldElementId("due_date"),
    recipient: fieldElementId("recipient"),
    email: fieldElementId("recipient_email"),
    deal: fieldElementId("erp_deal_id"),
    replyTo: fieldElementId("in_reply_to_number"),
    files: "doc-files",
    invoice: fieldElementId("invoice"),
  };
  // «Счёт придёт позже» — только у служебки с суммой и пока счёт не приложен (Б-9)
  const invoiceLaterShown =
    values.kind === "memo" &&
    parseAmount(values.amount).ok &&
    values.amount.trim() !== "" &&
    !values.attachments.some((a) => a.status === "done");
  const route = routeKind(values);
  // Маршрут называет выбранных согласующих по порядку выбора и обновляется вместе с выбором
  const approverNames = values.approvers
    .map((id) => staff.data?.items.find((p) => p.id === id)?.name)
    .filter((name): name is string => Boolean(name));
  const routeText =
    !handover && approverNames.length > 0 && route !== "letter"
      ? t(`documents:form.route.${route}Approvers`, { names: approverNames.join(" → ") })
      : t(handover ? "documents:form.route.letterHandover" : `documents:form.route.${route}`);
  const returned = draft?.status === "returned";
  const subtitle = draft
    ? t(returned ? "documents:form.subtitleReturned" : "documents:form.subtitleContinue", {
        number: draft.number ?? "",
      })
    : undefined;
  const title = t(letter ? "documents:form.title.letter" : "documents:form.title.internal");
  useDocumentTitle(title);
  const head = letterhead.data;
  const signatoryHint =
    head?.signatory_name && head.signatory_position
      ? t("documents:form.signatory.hint", {
          name: head.signatory_name,
          position: head.signatory_position,
        })
      : t("documents:form.signatory.hintNone");
  const primaryLabel = !letter
    ? t("documents:form.submit.approval")
    : t(meSigns ? "documents:form.submit.signSend" : "documents:form.submit.handover");

  const textField = letter ? (
    <Field
      id={ids.text}
      label={t("documents:form.body.label")}
      hint={t("documents:form.body.hint")}
      error={errors.text ? fieldText(t, "text") : undefined}
    >
      <BodyEditor
        revision={bodyRevision}
        id={ids.text}
        label={t("documents:form.body.label")}
        value={values.body}
        invalid={Boolean(errors.text)}
        describedBy={describedBy(ids.text, true, Boolean(errors.text))}
        onChange={(body) => {
          set("body", body);
        }}
      />
      <LetterAssist
        value={values.body}
        lang={lang}
        subject={values.subject}
        recipient={values.recipientName}
        onReplace={(doc, next) => {
          set("body", doc);
          setLetterLang(next);
          setBodyRevision((n) => n + 1);
        }}
      />
    </Field>
  ) : (
    <Field
      id={ids.text}
      label={t("documents:form.text.label")}
      hint={t("documents:form.text.hint")}
      error={errors.text ? fieldText(t, "text") : undefined}
    >
      <Input.TextArea
        id={ids.text}
        rows={8}
        maxLength={20000}
        value={values.text}
        status={errors.text ? "error" : undefined}
        aria-invalid={errors.text || undefined}
        aria-describedby={describedBy(ids.text, true, Boolean(errors.text))}
        onChange={(event) => {
          set("text", event.target.value);
        }}
      />
    </Field>
  );

  const aboutSummary = letter
    ? [
        values.recipientName,
        values.recipientEmail,
        values.inReplyTo ? t("documents:form.steps.replyTo", { number: values.inReplyTo }) : "",
      ]
        .filter(Boolean)
        .join(" · ")
    : [
        t(`documents:kinds.${values.kind}`),
        values.subject,
        values.amount ? `${values.amount} ${t("documents:form.steps.currency")}` : "",
      ]
        .filter(Boolean)
        .join(" · ");
  const filesDone = values.attachments.filter((a) => a.status === "done").length;
  const bodyFilled = letter ? !isBlank(values.body) : values.text.trim() !== "";
  const bodySummary = [
    t(bodyFilled ? "documents:form.steps.textFilled" : "documents:form.steps.textEmpty"),
    filesDone > 0 ? t("documents:form.steps.files", { count: filesDone }) : "",
  ]
    .filter(Boolean)
    .join(" · ");

  // Черновик сохраняется, когда есть тема и текст (так требует контракт); пока их нет — подсказка вместо кнопки.
  const draftButton = draftReady ? (
    <Button
      htmlType="button"
      disabled={pending || uploading}
      onClick={() => {
        void run("draft");
      }}
    >
      {t("documents:form.submit.draft")}
    </Button>
  ) : (
    <span className="pf-hint">{t("documents:form.draftHint")}</span>
  );

  const reviewRows: { key: SectionKey; title: string; summary: string }[] = [
    {
      key: "about",
      title: t(letter ? "documents:form.steps.aboutLetter" : "documents:form.steps.aboutInternal"),
      summary: aboutSummary,
    },
    { key: "body", title: t("documents:form.steps.body"), summary: bodySummary },
    {
      key: "route",
      title: t(letter ? "documents:form.steps.routeLetter" : "documents:form.steps.routeInternal"),
      summary: routeText,
    },
  ];

  const remaining: RemainingItem[] = reviewRows.flatMap((row) =>
    needs(row.key).map((text) => ({ step: row.key, title: row.title, text })),
  );

  const sections: StepSection[] = [
    {
      key: "about",
      title: t(letter ? "documents:form.steps.aboutLetter" : "documents:form.steps.aboutInternal"),
      summary: aboutSummary,
      complete: true,
      invalid: serverInvalid("about"),
      requirements: needs("about"),
      showRequirements: left.has("about"),
      footer: draftButton,
      content: (
        <div className="pf-fp-form">
          {letter ? (
            <p className="pf-hint" style={{ margin: 0 }}>
              {t("documents:form.type.letterHandover")}
            </p>
          ) : null}
          {letter ? null : (
            <Field
              id={ids.kind}
              label={t("documents:form.type.label")}
              hint={draft || savedId ? t("documents:form.type.locked") : undefined}
            >
              <Select
                id={ids.kind}
                value={values.kind}
                disabled={draft !== null || savedId !== null}
                options={INTERNAL_KINDS.map((kind) => ({
                  value: kind,
                  label: t(`documents:kinds.${kind}`),
                }))}
                onChange={(kind) => {
                  set("kind", kind);
                }}
              />
            </Field>
          )}
          {letter && letterhead.data && !letterhead.data.configured ? (
            <Alert
              type="info"
              showIcon
              message={t("documents:form.letterhead.missing")}
              action={
                canCompany ? (
                  <LinkButton size="small" to="/admin/company?part=brand">
                    {t("documents:form.letterhead.open")}
                  </LinkButton>
                ) : undefined
              }
            />
          ) : null}
          <Field
            id={ids.subject}
            label={t("documents:form.subject.label")}
            hint={t("documents:form.subject.hint")}
            error={errors.subject ? fieldText(t, "subject") : undefined}
          >
            <Input
              id={ids.subject}
              value={values.subject}
              maxLength={300}
              autoComplete="off"
              status={errors.subject ? "error" : undefined}
              aria-invalid={errors.subject || undefined}
              aria-describedby={describedBy(ids.subject, true, Boolean(errors.subject))}
              onChange={(event) => {
                set("subject", event.target.value);
              }}
            />
          </Field>
          {letter ? (
            <>
              <Field
                id={ids.recipient}
                label={t("documents:form.recipient.label")}
                hint={
                  values.recipientCompanyId
                    ? values.recipientInn
                      ? t("documents:form.recipient.innShort", { inn: values.recipientInn })
                      : undefined
                    : t("documents:form.recipient.pickHint")
                }
                error={errors.recipient ? fieldText(t, "recipient") : undefined}
              >
                <CompanyPicker
                  id={ids.recipient}
                  value={
                    values.recipientCompanyId
                      ? {
                          id: values.recipientCompanyId,
                          name: values.recipientName,
                          inn: values.recipientInn || null,
                        }
                      : null
                  }
                  suggest={values.recipientCompanyId ? undefined : values.recipientName}
                  invalid={Boolean(errors.recipient)}
                  describedBy={describedBy(ids.recipient, true, Boolean(errors.recipient))}
                  onChange={(company) => {
                    // адресат — только выбором из контрагентов (ЕД-6): смена компании снимает человека и его почту
                    const auto = autoRef.current;
                    autoRef.current = { person: null, companyEmail: company?.email ?? "" };
                    setValues((prev) => ({ ...prev, ...applyCompany(prev, company, auto) }));
                  }}
                />
              </Field>
              <div className="pf-newdoc-row">
                <Field
                  id="doc-recipient-person"
                  label={t("documents:form.person.label")}
                  hint={t("documents:form.person.hint")}
                >
                  <PersonPicker
                    id="doc-recipient-person"
                    companyId={values.recipientCompanyId}
                    value={values.recipientContactId}
                    describedBy="doc-recipient-person-hint"
                    onChange={(person) => {
                      const auto = autoRef.current;
                      autoRef.current = { ...auto, person };
                      setValues((prev) => ({ ...prev, ...applyPerson(prev, person, auto) }));
                    }}
                  />
                </Field>
                <Field
                  id={ids.email}
                  label={t("documents:form.email.label")}
                  hint={t(
                    mailConnected
                      ? "documents:form.email.hint"
                      : "documents:form.email.notConnected",
                  )}
                  error={errors.recipient_email ? fieldText(t, "recipient_email") : undefined}
                >
                  <Input
                    id={ids.email}
                    type="email"
                    inputMode="email"
                    value={values.recipientEmail}
                    maxLength={254}
                    autoComplete="off"
                    status={errors.recipient_email ? "error" : undefined}
                    aria-invalid={errors.recipient_email || undefined}
                    aria-describedby={describedBy(ids.email, true, Boolean(errors.recipient_email))}
                    onChange={(event) => {
                      set("recipientEmail", event.target.value);
                    }}
                  />
                </Field>
              </div>
              <Field
                id="doc-recipient-attention"
                label={t("documents:form.attention.label")}
                hint={t("documents:form.attention.hint")}
              >
                <Input
                  id="doc-recipient-attention"
                  value={values.recipientAttention}
                  maxLength={300}
                  autoComplete="off"
                  aria-describedby="doc-recipient-attention-hint"
                  onChange={(event) => {
                    set("recipientAttention", event.target.value);
                  }}
                />
              </Field>
              {prefilledFrom ? (
                <p className="pf-hint" role="status">
                  {t("documents:form.replyPrefilled", { number: prefilledFrom })}
                </p>
              ) : null}
              {draft ? null : (
                <Field
                  id={ids.replyTo}
                  label={t("documents:form.replyTo.label")}
                  hint={t("documents:form.replyTo.hint")}
                  error={errors.in_reply_to_number ? fieldText(t, "in_reply_to_number") : undefined}
                >
                  <Input
                    id={ids.replyTo}
                    value={values.inReplyTo}
                    maxLength={32}
                    autoComplete="off"
                    placeholder="IN-112/26"
                    disabled={savedId !== null}
                    status={errors.in_reply_to_number ? "error" : undefined}
                    aria-invalid={errors.in_reply_to_number || undefined}
                    aria-describedby={describedBy(
                      ids.replyTo,
                      true,
                      Boolean(errors.in_reply_to_number),
                    )}
                    onChange={(event) => {
                      set("inReplyTo", event.target.value);
                    }}
                  />
                </Field>
              )}
            </>
          ) : (
            <>
              <Field id="doc-to" label={t("documents:form.to.label")}>
                <Input id="doc-to" value={t("documents:form.to.director")} readOnly />
              </Field>
              <div className="pf-newdoc-row">
                <Field
                  id={ids.amount}
                  label={<UnitLabel label={t("documents:form.amount.label")} />}
                  hint={t(
                    values.kind === "memo"
                      ? "documents:form.amount.hint"
                      : "documents:form.due.hint",
                  )}
                  error={errors.amount ? fieldText(t, "amount") : undefined}
                >
                  <Input
                    suffix={unitOf(t("documents:form.amount.label"))}
                    id={ids.amount}
                    value={values.amount}
                    inputMode="decimal"
                    autoComplete="off"
                    placeholder="1 500 000"
                    status={errors.amount ? "error" : undefined}
                    aria-invalid={errors.amount || undefined}
                    aria-describedby={describedBy(ids.amount, true, Boolean(errors.amount))}
                    onChange={(event) => {
                      set("amount", event.target.value);
                    }}
                  />
                </Field>
                <Field
                  id={ids.due}
                  label={t("documents:form.due.label")}
                  hint={t("documents:form.due.hint")}
                  error={errors.due_date ? fieldText(t, "due_date") : undefined}
                >
                  <DateField
                    id={ids.due}
                    min={today}
                    value={values.dueDate}
                    status={errors.due_date ? "error" : undefined}
                    aria-invalid={errors.due_date || undefined}
                    aria-describedby={describedBy(ids.due, true, Boolean(errors.due_date))}
                    onChange={(next) => {
                      set("dueDate", next);
                    }}
                  />
                </Field>
              </div>
            </>
          )}
          {canLink ? (
            <Field
              id={ids.deal}
              label={t("documents:form.deal.label")}
              hint={t("documents:form.deal.hint")}
              error={errors.erp_deal_id ? fieldText(t, "erp_deal_id") : undefined}
            >
              <DealField
                id={ids.deal}
                value={values.deal}
                onChange={(choice) => {
                  set("deal", choice);
                }}
                describedBy={describedBy(ids.deal, true, Boolean(errors.erp_deal_id)) ?? ""}
                invalid={Boolean(errors.erp_deal_id)}
              />
            </Field>
          ) : null}
        </div>
      ),
    },
    {
      key: "body",
      title: t("documents:form.steps.body"),
      summary: bodySummary,
      complete: true,
      invalid: serverInvalid("body"),
      requirements: needs("body"),
      // файл ещё грузится, а остального нет: исправлять нечего — шаг не помечается «Нужно исправить»
      waiting:
        uploading &&
        !serverInvalid("body") &&
        !FIELD_ORDER.some((field) => allErrors[field] && sectionOf(field) === "body"),
      showRequirements: left.has("body"),
      footer: draftButton,
      content: (
        <div className="pf-fp-form">
          {textField}
          <Field
            id={ids.files}
            label={t("documents:form.files.label")}
            hint={t("documents:form.files.hint")}
            error={errors.invoice ? fieldText(t, "invoice") : undefined}
          >
            <AttachmentsField id={ids.files} value={values.attachments} onChange={setAttachments} />
          </Field>
          {invoiceLaterShown ? (
            <Checkbox
              id={ids.invoice}
              checked={values.invoiceLater}
              onChange={(event) => {
                set("invoiceLater", event.target.checked);
              }}
            >
              {t("documents:form.files.invoiceLater")}
            </Checkbox>
          ) : null}
        </div>
      ),
    },
    {
      key: "route",
      title: t(letter ? "documents:form.steps.routeLetter" : "documents:form.steps.routeInternal"),
      summary: routeText,
      // Нет обязательных полей: галочка — когда шаг пройден, а не раньше человека
      complete: left.has("route"),
      footer: draftButton,
      content: (
        <div className="pf-fp-form">
          <div className="pf-newdoc-route">
            <span className="pf-fp-label">{t("documents:form.route.label")}</span>
            <span>{routeText}</span>
          </div>
          {letter ? null : (
            <>
              <Field
                id="doc-approvers"
                label={t("documents:form.route.approvers")}
                hint={t("documents:form.route.approversHint")}
              >
                <Select
                  id="doc-approvers"
                  mode="multiple"
                  value={values.approvers}
                  placeholder={t("documents:form.route.choosePeople")}
                  optionFilterProp="label"
                  options={people}
                  maxCount={10}
                  aria-describedby="doc-approvers-hint"
                  onChange={(next: string[]) => {
                    set("approvers", next);
                  }}
                />
              </Field>
              <Field
                id="doc-watchers"
                label={t("documents:form.route.watchers")}
                hint={t("documents:form.route.watchersHint")}
              >
                <Select
                  id="doc-watchers"
                  mode="multiple"
                  value={values.watchers}
                  placeholder={t("documents:form.route.choosePeople")}
                  optionFilterProp="label"
                  options={people}
                  maxCount={20}
                  aria-describedby="doc-watchers-hint"
                  onChange={(next: string[]) => {
                    set("watchers", next);
                  }}
                />
              </Field>
            </>
          )}
          {letter ? (
            <div className="pf-newdoc-row">
              <Field
                id="doc-signatory-name"
                label={t("documents:form.signatory.name")}
                hint={values.signerId ? undefined : signatoryHint}
                error={errors.signer_crm_user_id ? fieldText(t, "signer_crm_user_id") : undefined}
              >
                <EmployeePicker
                  id="doc-signatory-name"
                  value={values.signerId}
                  options={signers}
                  loading={signersQuery.isPending}
                  placeholder={values.signatoryName || head?.signatory_name || undefined}
                  emptyText={t("documents:form.signatory.none")}
                  aria-describedby="doc-signatory-name-hint"
                  onChange={(id, option) => {
                    setServerErrors({});
                    setValues((v) => ({
                      ...v,
                      signerId: id ?? "",
                      signatoryName: option?.name ?? "",
                      signatoryPosition: "",
                    }));
                  }}
                />
              </Field>
              <Field
                id="doc-signatory-position"
                label={t("documents:form.signatory.position")}
                hint={t("documents:form.signatory.positionHint")}
              >
                <Input
                  id="doc-signatory-position"
                  value={values.signatoryPosition}
                  maxLength={255}
                  autoComplete="off"
                  aria-describedby="doc-signatory-position-hint"
                  placeholder={
                    signers.find((p) => p.id === values.signerId)?.position ??
                    head?.signatory_position ??
                    undefined
                  }
                  onChange={(event) => {
                    set("signatoryPosition", event.target.value);
                  }}
                />
              </Field>
            </div>
          ) : null}
        </div>
      ),
    },
    {
      key: "check",
      title: t("documents:form.steps.check"),
      content: (
        <div className="pf-fp-form">
          <dl className="pf-newdoc-review">
            {reviewRows.map((row) => (
              <div key={row.key} className="pf-newdoc-review-row">
                <dt>{row.title}</dt>
                <dd>{row.summary || "—"}</dd>
                <dd>
                  <Button
                    type="link"
                    size="small"
                    onClick={() => {
                      setActive(row.key);
                    }}
                  >
                    {t("ui:formSteps.edit")}
                  </Button>
                </dd>
              </div>
            ))}
          </dl>
          <div className="pf-newdoc-actions">
            <StepRemaining
              id="doc-remaining"
              items={remaining}
              onGo={(step) => {
                setActive(step as SectionKey);
              }}
            />
            {note ? (
              <ErrorNote
                message={
                  note.saved ? `${note.text}. ${t("documents:form.error.savedNote")}` : note.text
                }
              />
            ) : null}
            <div className="pf-fp-row">
              <Button
                type="primary"
                htmlType="submit"
                loading={pending}
                disabled={remaining.length > 0}
                aria-describedby={remaining.length > 0 ? "doc-remaining" : undefined}
              >
                {primaryLabel}
              </Button>
              {draftButton}
            </div>
          </div>
        </div>
      ),
    },
  ];

  const form = (
    <form
      aria-label={t("documents:form.formLabel")}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (pending) return;
        // Enter в поле при незаполненном: на «Проверку» со списком «Осталось», а не на пройденный шаг
        if (remaining.length > 0) setActive("check");
        else void run(handover ? "handover" : "submit");
      }}
    >
      <StepSections
        sections={sections}
        active={active}
        onActiveChange={(key) => {
          setActive(key as SectionKey);
        }}
      />
    </form>
  );

  return (
    <PageFrame layout="object">
      <div className={letter ? "pf-newdoc pf-newdoc--letter" : "pf-newdoc"}>
        <PageHeader title={title} subtitle={subtitle} />
        {handOver && !letter ? (
          <p className="pf-hint" role="status">
            {t("documents:form.handover.from", { number: handOver.letter })}
          </p>
        ) : null}
        {letter ? (
          <div className="pf-newdoc-letter">
            <div className="pf-newdoc-letter-form">{form}</div>
            <Card className="pf-newdoc-letter-pdf">
              <LetterPdfPanel
                key={savedId}
                documentId={savedId}
                initial={draft?.letter?.pdf ?? null}
                prepare={prepare}
                canBuild={!uploading}
                subject={values.subject}
                auto={{ key: JSON.stringify(values), prepare: prepareQuiet }}
              />
            </Card>
          </div>
        ) : (
          form
        )}
      </div>
    </PageFrame>
  );
}

/**
 * «Подготовить ответ» с рабочего экрана поручения (EDS-REPLY-1): форма письма уже заполнена из входящего — корреспондент,
 * ИНН, почта (если она есть в письме) и тема «На ВХ-… от …: тема»; всё можно поправить. Письмо не прочиталось — форма с одним
 * номером ВХ, как раньше: путь не обрывается.
 */
function ReplyDraft({ id, number }: { id: string; number: string }) {
  const { t } = useTranslation(["documents", "modules"]);
  const { date } = useFormat();
  const query = useGetLetter(id);
  if (query.isPending) {
    const title = t("documents:form.title.letter");
    return (
      <div className="pf-newdoc">
        <PageHeader title={title} subtitle={t("documents:form.loadDraft")} />
        <Card>
          <Skeleton active paragraph={{ rows: 6 }} title={false} />
        </Card>
      </div>
    );
  }
  const letter = query.data;
  const initial: FormValues = {
    ...EMPTY_FORM,
    kind: "letter_out",
    inReplyTo: letter?.number ?? number,
    ...(letter
      ? replyPrefill(
          letter,
          replyRef(letter, {
            theirs: (number, theirDate) =>
              theirDate
                ? t("documents:form.replySubject", { number, date: date(theirDate) })
                : t("documents:form.replySubjectNoDate", { number }),
            ours: t("documents:form.replySubjectOurs", {
              number: letter.number,
              date: date(letter.received_at),
            }),
          }),
        )
      : {}),
  };
  return (
    <DocumentForm
      key={id}
      initial={initial}
      draft={null}
      prefilledFrom={letter ? letter.number : null}
    />
  );
}

function ContinueDraft({ id }: { id: string }) {
  const { t } = useTranslation(["documents", "modules"]);
  const query = useGetEdsDocument(id);
  const title = t("modules:eds.sections.new");
  useDocumentTitle(title);
  if (query.isPending) {
    return (
      <div className="pf-newdoc">
        <PageHeader title={title} subtitle={t("documents:form.loadDraft")} />
        <Card>
          <Skeleton active paragraph={{ rows: 6 }} title={false} />
        </Card>
      </div>
    );
  }
  const back = (
    <LinkButton to="/eds/documents?box=internal&scope=mine">
      {t("documents:form.toDocuments")}
    </LinkButton>
  );
  if (query.isError) {
    return (
      <div className="pf-newdoc">
        <PageHeader title={title} />
        <Card>
          <EmptyState
            title={t("documents:form.draftLoadError.title")}
            text={t("documents:form.draftLoadError.text")}
            action={back}
          />
        </Card>
      </div>
    );
  }
  if (!query.data.can_edit) {
    return (
      <div className="pf-newdoc">
        <PageHeader title={title} />
        <Card>
          <EmptyState
            title={t("documents:form.notEditable.title")}
            text={t("documents:form.notEditable.text")}
            action={back}
          />
        </Card>
      </div>
    );
  }
  return <DocumentForm key={query.data.id} initial={fromDocument(query.data)} draft={query.data} />;
}

/**
 * EDS · «Создать документ» (`/eds/new?type=memo|statement|report|letter`, SPEC-v3 §6.3) и «Продолжить» черновик
 * (`/eds/new?draft=<id>`). Письмо — на бланке компании с настоящим PDF (P4); служебка, заявление и отчёт — простой текст.
 */
export function NewDocumentPage() {
  const [params] = useSearchParams();
  const location = useLocation();
  // The «Create» menu sends a one-off `fresh` mark: only it resets the form. Other address changes on this page
  // (side panel, its tabs) keep what is typed; they replace the URL and drop `state`, so the mark is remembered here.
  const fresh = (location.state as { fresh?: number } | null)?.fresh;
  const [seenFresh, setSeenFresh] = useState(fresh);
  const [generation, setGeneration] = useState(0);
  if (fresh !== undefined && fresh !== seenFresh) {
    setSeenFresh(fresh);
    setGeneration((value) => value + 1);
  }
  const draft = parseDocumentId(params.get("draft"));
  if (draft) return <ContinueDraft key={draft} id={draft} />;
  const replyId = parseDocumentId(params.get("reply_id"));
  if (replyId && kindFromParam(params.get("type")) === "letter_out") {
    return (
      <ReplyDraft
        key={replyId}
        id={replyId}
        number={params.get("reply_to")?.trim().slice(0, 32) ?? ""}
      />
    );
  }
  // «Передать в работу» с экрана поручения (план 1.9): `?type=memo&handover=<поручение>&from=ВХ-112/26`
  const instruction = parseDocumentId(params.get("handover"));
  const handOver = instruction
    ? { instruction, letter: params.get("from")?.trim().slice(0, 32) ?? "" }
    : null;
  return (
    <DocumentForm
      key={`${params.get("type") ?? "memo"}:${String(generation)}`}
      initial={{
        ...EMPTY_FORM,
        kind: kindFromParam(params.get("type")),
        // «Подготовить ответ» с рабочего экрана поручения (P8b): `?type=letter&reply_to=ВХ-112/26`
        inReplyTo: params.get("reply_to")?.trim().slice(0, 32) ?? "",
      }}
      draft={null}
      handOver={handOver}
    />
  );
}
