import { Alert, Button, Checkbox, Input, Radio, Select, Skeleton, Space, Switch } from "antd";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useAuth } from "../../../app/auth/useAuth";
import { useViewport } from "../../../app/shell/useViewport";
import type {
  ClientContactView,
  LeadCard,
  PartnerHint,
  RequestCreatedView,
  RequestResolutionView,
} from "../../../shared/api/generated/model";
import {
  useCopyCrmMessageAttachmentToRequest,
  useCreateCrmRequest,
  useGetCrmClient,
  useGetPartnerHint,
  useGetCrmRequestResolution,
  downloadCalcRequestFile,
  getCalcRequestCard,
  useGetCrmRequestInviteTarget,
  useUploadCrmRequestFile,
} from "../../../shared/api/generated/platform-bff";
import { RefButton } from "../../../features/capabilities/RefLink";
import { ApiError } from "../../../shared/api/errors";
import { useDebounced } from "../../../shared/lib/useDebounced";
import { useFormat } from "../../../shared/lib/useFormat";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { DocNumber } from "../../../shared/ui/DocNumber";
import { DoNotWorkStrip } from "../../../shared/ui/DoNotWorkStrip";
import { CompanyPicker, PersonPicker } from "../../../shared/ui/pickers";
import {
  type RemainingItem,
  StepRemaining,
  StepSections,
} from "../../../shared/ui/StepSections/StepSections";
import { useLeftSteps } from "../../../shared/ui/StepSections/useLeftSteps";
import { LetterRef } from "../leads/LetterRef";
import { InviteRows } from "../../../shared/ui/Outbox";
import { matchedContactOf, reasonError } from "../common/errors";
import { calcPath } from "../../erp/calc/api";
import { clientPath, useRefreshCrm } from "../common/params";
import { noteContext, noteLanguage, useCallNote, type NoteKind } from "./callNote";
import {
  clearRequestDraft,
  REQUEST_SECTIONS,
  type RequestDraft,
  readRequestDraft,
  requestDraftScope,
  writeRequestDraft,
} from "./draft";
import {
  type RequestContext,
  type RequestErrors,
  type RequestFormState,
  emptyRequestForm,
  inviteChannelChanged,
  inviteDefault,
  noteConsentBlock,
  toInvitePreviewPayload,
  toInviteTarget,
  toRequestPayload,
  validateRequest,
} from "./formModel";
import { LetterField } from "./LetterField";

import "../crm.css";

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
/** Предел поля «Суть запроса» (то же число в `maxLength` поля) */
const SUMMARY_MAX = 5000;

function newKey(): string {
  return crypto.randomUUID();
}

/** Начальные значения из лида: компания и контакты из переписки, суть — запрос, который собрал бот. */
function initialState(
  lead: LeadCard | null,
  clientId: number | null,
  letterText: string | null = null,
): RequestFormState {
  const state = emptyRequestForm();
  const fixed = clientId ?? lead?.client?.id ?? null;
  if (fixed !== null) {
    state.clientId = fixed;
    state.clientName = lead?.client?.name ?? null;
  }
  if (!lead) return state;
  state.fullName = lead.name;
  state.phone = lead.contacts.phone ?? "";
  state.email = lead.contacts.email ?? "";
  // Лид из письма: суть — текст письма (его можно править), тема остаётся лишь в карточке лида
  state.summary = letterText ? letterText.slice(0, SUMMARY_MAX) : (lead.need ?? "");
  return state;
}

function FieldError({ id, text }: { id: string; text: string | undefined }) {
  if (!text) return null;
  return (
    <span id={id} className="pf-req-error" role="alert">
      {text}
    </span>
  );
}

function contactLabel(contact: ClientContactView, t: (key: string) => string): string {
  const channels = contact.channels.map((c) => t(`clients:card.channels.${c}`)).join(", ");
  return `${contact.name}${contact.position ? `, ${contact.position}` : ""} — ${channels || t("clients:card.noChannels")}`;
}

type SectionKey = "client" | "contact" | "request" | "review";

/** Поле с ошибкой → его секция (форма секциями, platform-frontend.md §4.1a) */
const SECTION_OF: Record<keyof RequestErrors, SectionKey> = {
  company: "client",
  contact: "contact",
  match: "contact",
  channel: "contact",
  summary: "request",
  letter: "request",
  // Согласие — там же, где вводятся персональные данные клиента
  consent: "contact",
};

const FIELD_ORDER: readonly (keyof RequestErrors)[] = [
  "company",
  "contact",
  "match",
  "channel",
  "consent",
  "summary",
  "letter",
];

/** Вложение сообщения лида, которое станет письмом директору */
export interface LetterSource {
  message: number;
  index: number;
}

export interface RequestFormProps {
  /** Карточка лида, из которого создаётся заявка; `null` — форма из карточки клиента */
  lead: LeadCard | null;
  /** Клиент, для которого создаётся заявка (карточка клиента) */
  clientId: number | null;
  /** «В заявку» у файла клиента: BFF копирует вложение в EDS, форма получает готовое письмо */
  letterFrom?: LetterSource | null;
  /** Файл письма уже в EDS («Передать в работу» из входящего, план 1.9): форма получает готовое письмо */
  letterFile?: { id: string; name: string } | null;
  /** Текст письма, из которого заведён лид: подставляется в запрос вместо темы (CONV-1) */
  letterText?: string | null;
  /** Что известно из входящего письма (ВХОД-1): название компании ждёт в поле выбора серым, суть и почта подставлены */
  letterHint?: { company: string; summary: string; email: string } | null;
  /** Предупреждение о партнёре уже показано над формой («Кто это?»): второй раз на шаге «Клиент» не повторяется */
  hintShown?: boolean;
  /** «Создать по образцу» (ЗАЯВ-1): номер прежней заявки — суть и файл берутся из неё; ничего не уходит, пока человек не сохранит */
  template?: string | null;
  /** Заявка создана — вызывающий связывает её со своим объектом (поручение по ВХ) */
  onCreated?: (result: RequestCreatedView) => void;
  onCancel: () => void;
}

/**
 * После «Создать заявку»: номер (когда учёт его выдал), что дальше — «Ждёт резолюции», и «Открыть заявку» (карточка
 * клиента, где заявка стоит на своём шаге). Номер и шаг берутся из карточки клиента по номеру сделки (Б-7).
 */
function Created({
  done,
  mobile,
  onClose,
}: {
  done: RequestCreatedView;
  mobile: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation(["request", "clients"]);
  // Номер выдаёт учёт чуть позже ответа CRM: карточку клиента перечитываем раз в 2 с, не дольше 30 с и только пока
  // передача идёт (номера нет, сбоя нет).
  const [startedAt] = useState(() => Date.now());
  const card = useGetCrmClient(done.client_id, {
    query: {
      refetchInterval: (query) => {
        const found = query.state.data?.requests.find((request) => request.deal === done.deal);
        const settled = Boolean(found?.number) || found?.transfer === "failed";
        return settled || Date.now() - startedAt > 30_000 ? false : 2000;
      },
    },
  });
  const row = card.data?.requests.find((request) => request.deal === done.deal);
  const transfer = row?.transfer ?? done.transfer;
  const waits = transfer === "done" && Boolean(row?.number);
  // РЕЗ-1: «Резолюция не нужна» — заявка сразу в расчёте, «Ждёт резолюции» неправда
  const intake = useGetCrmRequestResolution();
  const direct = intake.data?.mode === "never" && intake.data.ready;
  return (
    <div className="pf-fp-stack" role="status">
      <h3 className="pf-fp-title">{t("request:done.title")}</h3>
      {row?.number ? (
        <p className="pf-fp-sub">
          <DocNumber number={row.number} />
        </p>
      ) : null}
      {transfer === "failed" ? (
        <p className="pf-fp-sub">{t("request:done.failed")}</p>
      ) : !done.created ? (
        <p className="pf-fp-sub">{t("request:done.repeated")}</p>
      ) : !row?.number ? (
        <p className="pf-fp-sub">{t("request:done.text")}</p>
      ) : null}
      {waits ? (
        <p className="pf-fp-sub">{direct ? t("request:done.inCalc") : t("request:done.waits")}</p>
      ) : null}
      <div className="pf-crm-actions" data-sheet={mobile}>
        {row?.number ? (
          <RefButton type="primary" size="middle" path={calcPath(row.number)}>
            {t("request:done.open")}
          </RefButton>
        ) : (
          <LinkButton type="primary" to={clientPath(done.client_id)}>
            {t("request:done.openClient")}
          </LinkButton>
        )}
        <Button onClick={onClose}>{t("clients:card.close")}</Button>
      </div>
    </div>
  );
}

/**
 * «+ Создать заявку» (SPEC-v3 §3.1 шаг 2): клиент (выбрать или новая компания с ИНН), контакт хотя бы с одним каналом,
 * суть запроса, письмо на имя директора (файл — в EDS до отправки формы), срочность, согласие на данные. Ключ формы —
 * один на открытие: повтор после сбоя или двойной клик не создаёт вторую заявку (CRM вернёт ту же). Ошибка оставляет
 * введённое; на телефоне форма — лист на весь экран с кнопками внизу.
 */
export function RequestForm({
  lead,
  clientId,
  letterFrom = null,
  letterFile = null,
  letterHint = null,
  letterText = null,
  template = null,
  hintShown = false,
  onCreated,
  onCancel,
}: RequestFormProps) {
  const { t, i18n } = useTranslation(["request", "clients"]);
  const { me } = useAuth();
  const { mobile } = useViewport();
  const fmt = useFormat();
  const ids = useId();
  const id = (name: string) => `${ids}-${name}`;
  const [requestKey, setRequestKey] = useState(newKey);
  const [state, setState] = useState<RequestFormState>(() => ({
    ...initialState(lead, clientId, letterText),
    // Заявка из письма без лида: согласие отмечается «письмом» по умолчанию, из «+ Создать» — выбор за сотрудником
    ...(letterFile && !lead ? { consentMethod: "email" as const } : {}),
    ...(letterHint ? { summary: letterHint.summary.slice(0, 5000), email: letterHint.email } : {}),
    ...(letterFrom && lead ? { letter: { name: "", status: "uploading" as const } } : {}),
    ...(letterFile
      ? { letter: { name: letterFile.name, status: "done" as const, id: letterFile.id } }
      : {}),
  }));
  const copy = useCopyCrmMessageAttachmentToRequest();
  const copied = useRef(false);
  // Вложение из переписки копируется в EDS один раз на открытие формы (повторный эффект StrictMode — не второй файл).
  useEffect(() => {
    if (!letterFrom || !lead || copied.current) return;
    copied.current = true;
    copy
      .mutateAsync({
        data: { lead: lead.lead, message: letterFrom.message, index: letterFrom.index },
      })
      .then((file) => {
        setState((prev) => ({ ...prev, letter: { name: file.name, status: "done", id: file.id } }));
      })
      .catch((error: unknown) => {
        setState((prev) => ({
          ...prev,
          letter: {
            name: "",
            status: "error",
            error: t("request:letter.failed", { reason: reasonError(t, "request:errors", error) }),
          },
        }));
      });
  }, [letterFrom, lead, copy, t]);
  const upload = useUploadCrmRequestFile();
  const templated = useRef(false);
  // По образцу (ЗАЯВ-1): суть и первый файл прежней заявки. Файл скачивается и загружается заново — у новой заявки своя копия, а не общая ссылка.
  useEffect(() => {
    if (!template || templated.current) return;
    templated.current = true;
    setState((prev) => ({ ...prev, letter: { name: "", status: "uploading" } }));
    getCalcRequestCard(encodeURIComponent(template))
      .then(async (card) => {
        const note = t("request:template.note", { number: card.request_number ?? template });
        const body = card.request.text.slice(0, 4900).trim();
        setState((prev) => ({ ...prev, summary: body ? `${body}\n\n${note}` : note }));
        const first = card.request.files?.[0];
        if (!first) {
          setState((prev) => ({ ...prev, letter: null }));
          return;
        }
        const blob = await downloadCalcRequestFile(encodeURIComponent(template), first.id);
        const ref = await upload.mutateAsync({ data: { file: new File([blob], first.name) } });
        setState((prev) => ({ ...prev, letter: { name: ref.name, status: "done", id: ref.id } }));
      })
      .catch((error: unknown) => {
        setState((prev) => ({
          ...prev,
          letter: {
            name: "",
            status: "error",
            error: t("request:template.fileFailed", {
              reason: reasonError(t, "request:errors", error),
            }),
          },
        }));
      });
  }, [template, upload, t]);
  const [active, setActive] = useState<SectionKey>(() =>
    clientId !== null || lead?.client != null ? "contact" : "client",
  );
  // Шаги, которые человек уже покидал: требования и ошибки полей показываются на них, а не на только что открытом шаге.
  const { left, markLeft } = useLeftSteps(active);
  const [serverError, setServerError] = useState<string | null>(null);
  const [done, setDone] = useState<RequestCreatedView | null>(null);
  const create = useCreateCrmRequest();
  const resolution = useGetCrmRequestResolution();
  /** Что будет с заявкой после отправки — по настройке компании; «сразу в расчёт» не обещаем, если выйдет резолюция */
  const routingText = (info: RequestResolutionView) => {
    const urgent = state.urgency === "urgent" ? t("request:routing.urgent") : "";
    if (info.mode !== "never") return t("request:routing.letter", { urgent });
    if (!info.ready)
      return t(`request:routing.fallback.${info.reason ?? "no_crm_mapping"}`, { urgent });
    return t("request:routing.calc");
  };
  const refresh = useRefreshCrm();
  const fixedClient = clientId !== null || lead?.client != null;
  // Название из переписки лида: стоит в поле выбора серым и открывает поиск по нему
  const suggestedCompany =
    lead?.facts.company ?? lead?.contacts.company ?? letterHint?.company ?? "";
  // Человек из карточки компании, выбранный для нового контакта клиента
  const [personId, setPersonId] = useState("");

  const client = useGetCrmClient(state.clientId ?? 0, {
    // отметка «Не работать» могла появиться, пока карточка клиента лежала в кэше: форму открываем со свежей
    query: { enabled: state.clientId !== null, refetchOnMount: "always" },
  });
  // PARTNER-GUARD: компания уже на пути партнёра (выбранная в поле или компания лида по его почте) — решает сервер;
  // у клиента, заданного формой, подсказки нет: он уже клиент
  // Подсказка по человеку: почта формы (письмо, лид, ввод) и название выбранной компании — сервер сверяет их с компаниями
  // и открытыми заявками партнёра, в том числе теми, у которых компании ещё нет (сайт, письмо, лид)
  const askedEmail = useDebounced(state.email.trim());
  const askedName = state.company?.name.trim() ?? "";
  const askedInn = state.company?.inn?.trim() ?? "";
  const askPerson = !fixedClient && (EMAIL.test(askedEmail) || askedName !== "" || askedInn !== "");
  const person = useGetPartnerHint(
    {
      ...(EMAIL.test(askedEmail) ? { email: askedEmail } : {}),
      ...(askedName ? { name: askedName } : {}),
      ...(askedInn ? { inn: askedInn } : {}),
    },
    { query: { enabled: askPerson, staleTime: 30_000 } },
  );
  const partnerHint: PartnerHint | null = fixedClient
    ? null
    : (state.company?.partnerHint ?? lead?.partner_hint ?? person.data?.partner_hint ?? null);
  const inviteOn = state.invite ?? inviteDefault(partnerHint);
  const contacts = state.clientId !== null ? (client.data?.contacts ?? []) : [];
  // Пока сотрудник не выбрал контакт сам — основной контакт клиента (Telegram лида уже привязан к нему).
  const [contactTouched, setContactTouched] = useState(false);
  const primary = contacts.find((c) => c.is_primary) ?? contacts[0];
  // С лидом контакт — никогда не основной контакт компании и не догадка формы: это контакт, в котором CRM узнала самого лида
  // (`lead.client_contact`, только у клиента лида), иначе человек из обращения как новый контакт. Совпадение с другим
  // контактом компании решает сервер (409 `contact_matches_existing`). Без лида — основной контакт.
  const leadContact =
    lead !== null && lead.client != null && state.clientId === lead.client.id
      ? contacts.find((c) => c.id === lead.client_contact)
      : undefined;
  const defaultContact = lead !== null ? leadContact : primary;
  const form: RequestFormState = contactTouched
    ? state
    : { ...state, contactId: defaultContact ? defaultContact.id : null };

  // Черновик: предлагается кнопками, а не подставляется молча; пока выбор не сделан, прежний не перезаписывается.
  const userId = me.id;
  const scope = requestDraftScope(lead?.lead ?? null, clientId, letterFile?.id ?? null);
  const [baseline] = useState(() => initialState(lead, clientId, letterText));
  const [offer, setOffer] = useState<RequestDraft | null>(() =>
    userId ? readRequestDraft(userId, scope) : null,
  );
  const incomingLetter = Boolean(letterFrom || letterFile);
  useEffect(() => {
    if (!userId || offer || done) return;
    writeRequestDraft(userId, scope, baseline, incomingLetter, {
      state,
      active,
      contactTouched,
      requestKey,
    });
  }, [
    userId,
    scope,
    baseline,
    incomingLetter,
    offer,
    done,
    state,
    active,
    contactTouched,
    requestKey,
  ]);

  // OUTBOX-INVITE-2: приглашение уходит при создании заявки, пока клиента нет в ERP. Шаг «Проверка» показывает ответ CRM —
  // кому и по какому каналу (получателя считает сервер тем же кодом, что создание, форма его не пересчитывает), и без
  // адреса переключатель не включается. Пока ответа нет или он не пришёл — заявка уходит как до этого окна.
  const baseCtx: RequestContext = {
    lead: lead?.lead ?? null,
    leadChannel: lead?.channel ?? null,
    // "" — Telegram у лида есть, а @имени нет; отметить «это его Telegram» можно и тогда
    leadTelegram: lead?.messenger_holder
      ? null
      : (lead?.contacts.telegram ?? (lead?.channel === "telegram" ? "" : null)),
    // Без лида согласия нет у новой компании без карточки клиента: отметку ставит сотрудник (D-8), CRM её не выдумывает
    consentGiven: lead === null ? state.clientId !== null : lead.consent.given_at !== null,
    contacts,
    doNotWork: Boolean(client.data?.do_not_work),
  };
  const previewPayload = toInvitePreviewPayload(form, baseCtx);
  const previewAsked =
    active === "review" &&
    !client.data?.in_erp &&
    (previewPayload.lead != null ||
      previewPayload.client_id != null ||
      previewPayload.company != null);
  // POST без побочных эффектов: спрашиваем при входе на «Проверку» и при каждой правке формы; ответ — только последнего вопроса
  const preview = useGetCrmRequestInviteTarget();
  const askPreview = preview.mutate;
  const previewKey = JSON.stringify(previewPayload);
  useEffect(() => {
    if (previewAsked) askPreview({ data: JSON.parse(previewKey) as typeof previewPayload });
  }, [previewAsked, previewKey, askPreview]);
  const inviteApplies = !client.data?.in_erp && preview.data?.applies !== false;
  const target = preview.data ? toInviteTarget(preview.data) : null;
  const inviteEffective = inviteOn && target?.via !== null;
  // Приглашение не уходит, пока сотрудник не увидел, кому оно уйдёт: ответа ещё нет — кнопка ждёт, ответ не пришёл —
  // заявку можно создать без приглашения (в теле `invite: false`), повтор — по «Повторить».
  const inviteWanted = inviteOn && !client.data?.in_erp;
  const targetChecking = inviteWanted && !preview.data && !preview.isError;
  const targetFailed = inviteWanted && !preview.data && preview.isError;
  const ctx: RequestContext = {
    ...baseCtx,
    invite:
      inviteWanted && !preview.data
        ? false
        : target !== null && inviteApplies
          ? inviteEffective
          : inviteOn,
    inviteChannel: inviteApplies && target?.via && inviteEffective ? target.via : null,
  };
  // Основание по звонку (СЦ-6): лид со звонка — записка собирается сама при входе на шаг «Запрос», когда согласие уже есть
  // (дано в CRM или отмечено на «Контакте»); без лида (повторный звонок клиента) — по кнопке «Основание — звонок».
  const consentPresent = lead === null || lead.consent.given_at !== null || state.consentMarked;
  // Основание строится из лида любого канала (Х-18): звонок — «Записка о звонке», сайт, Кабинет, Telegram — «о запросе».
  const noteKind: NoteKind = lead !== null && lead.channel !== "phone" ? "request" : "call";
  const callBasis = !incomingLetter;
  // Контакт из списка компании; если списка нет (клиент найден сервером по ИНН или названию) — контакт, названный сервером
  const named: ClientContactView | undefined =
    state.matched && form.contactId === state.matched.id
      ? {
          id: state.matched.id,
          name: state.matched.name,
          position: null,
          phone: null,
          email: null,
          telegram: null,
          channels: [state.matched.channel as ClientContactView["channels"][number]],
          preferred_channel: null,
          is_primary: false,
        }
      : undefined;
  const caller = contacts.find((c) => c.id === form.contactId) ?? named;
  const callerName = caller ? caller.name : state.fullName.trim();
  // «Клиент получит» — только если есть куда: e-mail или Telegram (БЕЗ-КАНАЛА-1).
  const clientReachable = caller
    ? state.useLeadTelegram || caller.channels.some((c) => c === "telegram" || c === "email")
    : Boolean(state.email.trim()) || state.useLeadTelegram;
  // Результат сборки применяется, только пока записка ещё «в работе»: файл, который сотрудник выбрал сам, или
  // продолженный черновик во время сборки готовая записка (или ошибка) не затирает.
  const callNote = useCallNote((letter) => {
    setState((prev) =>
      letter.status === "uploading" ||
      (prev.letter?.kind === "call_note" && prev.letter.status === "uploading")
        ? { ...prev, letter }
        : prev,
    );
  }, noteKind);
  // Без лида записка фиксирует поля формы: ключ меняется вместе с содержимым, иначе EDS вернёт прежний файл.
  const noteKey = useRef<{ sig: string; key: string } | null>(null);
  const startCallNote = () => {
    const lang = noteLanguage(i18n.language);
    if (lead) {
      void callNote.start({
        request_key: requestKey,
        lang,
        lead: lead.lead,
        consent: state.consentMarked,
      });
      return;
    }
    const content = {
      caller: {
        name: callerName,
        company:
          (state.clientId !== null
            ? (state.clientName ?? client.data?.name)
            : state.company?.name) || null,
        phone: (caller ? caller.phone : state.phone.trim()) || null,
        email: (caller ? caller.email : state.email.trim()) || null,
      },
      need: state.summary.trim() || null,
    };
    const sig = JSON.stringify([lang, content]);
    if (noteKey.current?.sig !== sig) noteKey.current = { sig, key: newKey() };
    void callNote.start({ request_key: noteKey.current.key, lang, ...content });
  };
  const consentBlock = lead ? noteConsentBlock(lead.channel, consentPresent) : null;
  const noteBlockedReason = lead
    ? consentBlock === "via_bot"
      ? t("request:errors.consent_via_bot")
      : consentBlock === "mark"
        ? t("request:letter.noteNeedsConsent", { context: noteContext(noteKind) })
        : null
    : !callerName
      ? t("request:letter.noteNeedsCaller")
      : !state.summary.trim()
        ? t("request:letter.noteNeedsSummary")
        : null;
  const autoNote = useRef(false);
  const wantsAutoNote =
    lead !== null &&
    consentPresent &&
    callBasis &&
    !offer &&
    active === "request" &&
    state.letter === null &&
    !done;
  useEffect(() => {
    if (!wantsAutoNote || autoNote.current) return;
    autoNote.current = true;
    startCallNote();
    // Один раз на открытие формы: после «Убрать файл» записка заново сама не собирается (есть кнопка).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantsAutoNote]);

  // Один валидатор на всё: галочка шага, список «Осталось» и отправка. Ошибка у поля видна, когда шаг уже покидали.
  const all = validateRequest(form, ctx);
  const errors: RequestErrors = Object.fromEntries(
    (Object.keys(all) as (keyof RequestErrors)[])
      .filter((field) => left.has(SECTION_OF[field]))
      .map((field) => [field, all[field]]),
  );
  const sectionTitle: Record<SectionKey, string> = {
    client: t("request:client.legend"),
    contact: t("request:contact.legend"),
    request: t("request:sections.request"),
    review: t("request:sections.review"),
  };
  const needs = (key: SectionKey): string[] =>
    FIELD_ORDER.filter((field) => all[field] && SECTION_OF[field] === key).map((field) =>
      t(`request:errors.${all[field] ?? field}`),
    );
  const remaining: RemainingItem[] = FIELD_ORDER.filter((field) => all[field]).map((field) => ({
    step: SECTION_OF[field],
    title: sectionTitle[SECTION_OF[field]],
    text: t(`request:errors.${all[field] ?? field}`),
  }));
  const err = (field: keyof RequestErrors) =>
    errors[field] ? t(`request:errors.${errors[field]}`) : undefined;
  const set = (change: Partial<RequestFormState>) => {
    // Совпадение контакта относилось к прежним данным: сменили канал или компанию — сервер спросит заново. Галочка
    // Telegram у выбранного контакта компании (`contactId` в той же правке) совпадение не сбрасывает.
    const stale = ["phone", "email", "useLeadTelegram", "clientId", "company"].some(
      (k) => k in change && !(k === "useLeadTelegram" && "contactId" in change),
    );
    setState((prev) => ({
      ...prev,
      ...change,
      ...(stale ? { matched: null, newPerson: false } : {}),
    }));
  };
  const clientSummary =
    state.clientId !== null
      ? (state.clientName ?? client.data?.name ?? "")
      : [state.company?.name, state.company?.inn].filter(Boolean).join(" · ");
  const picked = caller;
  const contactSummary = picked
    ? contactLabel(picked, t)
    : (state.newPerson
        ? (value: string) => t("request:contact.newSummary", { value })
        : (v: string) => v)(
        [state.fullName.trim(), state.phone.trim() || state.email.trim()]
          .filter(Boolean)
          .join(" · "),
      );
  const describedBy = (field: keyof RequestErrors, hint = false) =>
    [hint ? `${id(field)}-hint` : null, errors[field] ? `${id(field)}-error` : null]
      .filter(Boolean)
      .join(" ") || undefined;

  if (done) {
    return <Created done={done} mobile={mobile} onClose={onCancel} />;
  }

  const cancel = () => {
    if (userId) clearRequestDraft(userId, scope);
    onCancel();
  };

  const submit = () => {
    if (create.isPending) return;
    setServerError(null);
    if (targetChecking) {
      setActive("review");
      return;
    }
    // Главная кнопка при незаполненном недоступна; Enter в поле ведёт на «Проверку» со списком «Осталось», а не на пройденный шаг
    if (remaining.length > 0) {
      setActive("review");
      return;
    }
    create.mutate(
      { data: toRequestPayload(form, ctx, requestKey) },
      {
        onSuccess: (result) => {
          if (userId) clearRequestDraft(userId, scope);
          refresh();
          setDone(result);
          onCreated?.(result);
        },
        onError: (error) => {
          const matched = matchedContactOf(error);
          if (matched) {
            // Решает сервер: человек уже есть среди контактов компании. Выбор — на шаге «Контакт».
            set({ matched, newPerson: false });
            setActive("contact");
            return;
          }
          if (error instanceof ApiError && error.details["reason"] === "contact_channel_required") {
            // Канал контакта сменился или адреса не стало: окно спрашивает CRM заново, повтор уйдёт с новым каналом
            askPreview({ data: previewPayload });
          }
          setServerError(
            inviteChannelChanged(error, ctx.inviteChannel ?? null)
              ? t("request:errors.invite_channel_changed")
              : reasonError(t, "request:errors", error),
          );
        },
      },
    );
  };

  const leadTelegram = ctx.leadTelegram;
  // Выключена, пока сотрудник сам не скажет «это Telegram этого человека»: по нему человек войдёт в кабинет.
  // Мессенджер лида уже у контакта: отметка бы не подействовала — вместо неё сказано, у кого он и что делать.
  const holder = lead?.messenger_holder ?? null;
  const holderNote =
    holder && holder.contact_id !== form.contactId ? (
      <Alert
        type="info"
        showIcon
        message={t("request:contact.telegramHeld", {
          contact: holder.contact_name,
          company: holder.client_name,
        })}
      />
    ) : null;
  const telegramTick =
    leadTelegram === null ? (
      holderNote
    ) : (
      <div>
        <Checkbox
          checked={state.useLeadTelegram}
          onChange={(event) => {
            const useLeadTelegram = event.target.checked;
            if (form.contactId === null) set({ useLeadTelegram });
            else {
              setContactTouched(true);
              set({ useLeadTelegram, contactId: form.contactId });
            }
          }}
        >
          {leadTelegram
            ? t("request:contact.telegram", { username: `@${leadTelegram}` })
            : t("request:contact.telegramNoName")}
        </Checkbox>
        <p className="pf-hint">{t("request:contact.telegramConfirm")}</p>
      </div>
    );
  // Компанию человек назвал сам: сотрудник видит это там, где выбирает компанию и контакт.
  const claimed = lead !== null && lead.client == null ? lead.unconfirmed_company : null;
  const claimedNote = claimed ? (
    <Alert type="info" showIcon message={t("request:client.unconfirmed", { company: claimed })} />
  ) : null;

  // Отметка согласия сотрудника (D-8): способ и комментарий; для лида без согласия и для новой компании без карточки клиента.
  const markFields = (
    <>
      <Checkbox
        checked={state.consentMarked}
        aria-invalid={errors.consent ? true : undefined}
        onChange={(event) => {
          set({ consentMarked: event.target.checked });
        }}
      >
        {t("request:consent.mark")}
      </Checkbox>
      {state.consentMarked ? (
        <>
          <FormField id={id("consent-method")} label={t("request:consent.method")}>
            <Select
              id={id("consent-method")}
              value={state.consentMethod}
              options={(["phone", "email", "paper"] as const).map((value) => ({
                value,
                label: t(`request:consent.methods.${value}`),
              }))}
              onChange={(value) => {
                set({ consentMethod: value });
              }}
            />
          </FormField>
          <FormField id={id("consent-comment")} label={t("request:consent.comment")}>
            <Input
              id={id("consent-comment")}
              value={state.consentComment}
              maxLength={500}
              onChange={(event) => {
                set({ consentComment: event.target.value });
              }}
            />
          </FormField>
        </>
      ) : null}
    </>
  );

  return (
    <form
      className="pf-fp-stack"
      noValidate
      aria-labelledby={id("title")}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <div className="pf-fp-stack" style={{ gap: 4 }}>
        {/* На телефоне заголовок листа уже «Создать заявку» — второй виден только скринридеру */}
        <h3 className={mobile ? "pf-sr-only" : "pf-fp-title"} id={id("title")}>
          {t("request:title")}
        </h3>
        {lead ? <p className="pf-fp-sub">{t("request:from", { lead: lead.lead })}</p> : null}
        <p className="pf-fp-sub">{t("request:intro")}</p>
      </div>

      {offer ? (
        <Alert
          type="info"
          showIcon
          role="status"
          message={t("request:draft.found", { time: fmt.date(offer.savedAt, "datetime") })}
          description={
            <Space wrap>
              <Button
                type="primary"
                size="small"
                onClick={() => {
                  setState((prev) => ({
                    ...offer.state,
                    letter: incomingLetter ? prev.letter : offer.state.letter,
                  }));
                  setContactTouched(offer.contactTouched);
                  setRequestKey(offer.requestKey);
                  markLeft(REQUEST_SECTIONS.slice(0, REQUEST_SECTIONS.indexOf(offer.active)));
                  setActive(offer.active);
                  setOffer(null);
                }}
              >
                {t("request:draft.continue")}
              </Button>
              <Button
                size="small"
                onClick={() => {
                  if (userId) clearRequestDraft(userId, scope);
                  setOffer(null);
                }}
              >
                {t("request:draft.restart")}
              </Button>
            </Space>
          }
        />
      ) : null}

      {/* над шагами: свёрнутый шаг «Клиент» полосу бы спрятал */}
      <DoNotWorkStrip mark={client.data?.do_not_work} />
      <StepSections
        headingLevel={4}
        active={active}
        onActiveChange={(key) => {
          setActive(key as SectionKey);
        }}
        sections={[
          {
            key: "client",
            title: t("request:client.legend"),
            summary: clientSummary,
            complete: true,
            requirements: needs("client"),
            showRequirements: left.has("client"),
            content: (
              <div className="pf-fp-stack">
                {claimedNote}
                {partnerHint && !hintShown ? (
                  <Alert
                    type="info"
                    showIcon
                    role="status"
                    message={t(`request:partnerHint.${partnerHint}`)}
                  />
                ) : null}
                {fixedClient ? (
                  <div className="pf-fp-row" style={{ alignItems: "center" }}>
                    <span>
                      {t("request:client.picked", {
                        name: state.clientName ?? client.data?.name ?? `#${String(state.clientId)}`,
                      })}
                    </span>
                  </div>
                ) : (
                  <FormField
                    id={id("company")}
                    label={t("request:client.name")}
                    hint={
                      // ВХОД-1: у компании ещё нет карточки клиента — заявка заведёт её; без ИНН — по названию
                      state.company && state.company.crmClientId == null
                        ? t(
                            state.company.inn
                              ? "request:client.noCardNote"
                              : "request:client.noInnNote",
                          )
                        : undefined
                    }
                  >
                    {/* ЕД-6: компания — любой контрагент; заявка делает её клиентом, если он ещё не клиент */}
                    <CompanyPicker
                      id={id("company")}
                      role="client"
                      value={state.company}
                      invalid={Boolean(errors.company)}
                      describedBy={describedBy("company")}
                      suggest={suggestedCompany}
                      onChange={(company) => {
                        // Контакт по умолчанию считается заново: человек лида из контактов компании или основной (см. выше)
                        setContactTouched(false);
                        setPersonId("");
                        set({
                          useLeadTelegram: false,
                          company,
                          clientId: company?.crmClientId ?? null,
                          clientName: company?.crmClientId != null ? company.name : null,
                          contactId: null,
                          invite: null,
                        });
                      }}
                    />
                    <FieldError id={`${id("company")}-error`} text={err("company")} />
                  </FormField>
                )}
              </div>
            ),
          },
          {
            key: "contact",
            title: t("request:contact.legend"),
            summary: contactSummary,
            complete: true,
            requirements: needs("contact"),
            showRequirements: left.has("contact"),
            content: (
              <div className="pf-fp-stack">
                {claimedNote}
                {state.clientId !== null && client.isPending ? (
                  <Skeleton active paragraph={{ rows: 1 }} title={false} />
                ) : null}
                {state.matched &&
                (form.contactId === null || form.contactId === state.matched.id) ? (
                  <FormField id={id("match")} label={t("request:contact.matchLegend")}>
                    <Radio.Group
                      id={id("match")}
                      value={
                        form.contactId === null ? (state.newPerson ? "other" : undefined) : "same"
                      }
                      onChange={(event) => {
                        const matched = state.matched;
                        if (!matched) return;
                        setContactTouched(true);
                        set(
                          event.target.value === "same"
                            ? { contactId: matched.id, newPerson: false, useLeadTelegram: false }
                            : { contactId: null, newPerson: true, useLeadTelegram: false },
                        );
                      }}
                    >
                      <Space direction="vertical">
                        <Radio value="same">
                          {t("request:contact.matchSame", { name: state.matched.name })}
                        </Radio>
                        <Radio value="other">{t("request:contact.matchOther")}</Radio>
                      </Space>
                    </Radio.Group>
                  </FormField>
                ) : null}
                {contacts.length > 0 ? (
                  <FormField id={id("contact-pick")} label={t("request:contact.existing")}>
                    <Select
                      id={id("contact-pick")}
                      value={form.contactId ?? 0}
                      options={[
                        ...contacts.map((c) => ({ value: c.id, label: contactLabel(c, t) })),
                        { value: 0, label: t("request:contact.newContact") },
                      ]}
                      onChange={(value: number) => {
                        setContactTouched(true);
                        // Отметка «это его Telegram» относится к одному человеку: сменили контакт — ставят заново
                        set({ contactId: value === 0 ? null : value, useLeadTelegram: false });
                      }}
                    />
                  </FormField>
                ) : null}
                {form.contactId !== null && caller && !caller.channels.includes("telegram")
                  ? telegramTick
                  : null}
                {form.contactId === null ? (
                  <>
                    {state.company && state.clientId === null ? (
                      <FormField id={id("person")} label={t("request:contact.person")}>
                        <PersonPicker
                          id={id("person")}
                          companyId={state.company.id}
                          value={personId}
                          onChange={(person) => {
                            setPersonId(person?.id ?? "");
                            // выбор заполняет зависимое: имя, должность и почту — их можно поправить ниже
                            if (person) {
                              set({
                                fullName: person.name,
                                position: person.position ?? "",
                                email: person.email ?? state.email,
                              });
                            }
                          }}
                        />
                      </FormField>
                    ) : null}
                    <FormField id={id("contact")} label={t("request:contact.name")}>
                      <Input
                        id={id("contact")}
                        value={state.fullName}
                        maxLength={255}
                        aria-invalid={errors.contact ? true : undefined}
                        aria-describedby={describedBy("contact")}
                        onChange={(event) => {
                          set({ fullName: event.target.value });
                        }}
                      />
                      <FieldError id={`${id("contact")}-error`} text={err("contact")} />
                    </FormField>
                    <FormField id={id("position")} label={t("request:contact.position")}>
                      <Input
                        id={id("position")}
                        value={state.position}
                        maxLength={255}
                        onChange={(event) => {
                          set({ position: event.target.value });
                        }}
                      />
                    </FormField>
                    <p className="pf-hint" id={`${id("channel")}-hint`}>
                      {t("request:contact.channelsHint")}
                    </p>
                    {telegramTick}
                    <FormField id={id("phone")} label={t("request:contact.phone")}>
                      <Input
                        id={id("phone")}
                        value={state.phone}
                        type="tel"
                        maxLength={32}
                        aria-invalid={errors.channel ? true : undefined}
                        aria-describedby={describedBy("channel", true)}
                        onChange={(event) => {
                          set({ phone: event.target.value });
                        }}
                      />
                    </FormField>
                    <FormField id={id("email")} label={t("request:contact.email")}>
                      <Input
                        id={id("email")}
                        value={state.email}
                        type="email"
                        maxLength={255}
                        aria-invalid={errors.channel ? true : undefined}
                        aria-describedby={describedBy("channel", true)}
                        onChange={(event) => {
                          set({ email: event.target.value });
                        }}
                      />
                    </FormField>
                  </>
                ) : null}
                <FieldError id={`${id("channel")}-error`} text={err("channel")} />
                {lead ? (
                  <fieldset className="pf-req-group">
                    <legend>{t("request:consent.legend")}</legend>
                    {lead.consent.given_at ? (
                      <p className="pf-fp-sub">
                        {t(
                          lead.consent.method !== null
                            ? "request:consent.givenStaff"
                            : lead.channel === "web"
                              ? "request:consent.givenWeb"
                              : "request:consent.given",
                          {
                            date: fmt.date(lead.consent.given_at),
                          },
                        )}
                      </p>
                    ) : (
                      <>
                        <p className="pf-fp-sub">{t("request:consent.missing")}</p>
                        {lead.channel === "telegram" ? (
                          <p className="pf-fp-sub">{t("request:consent.viaBot")}</p>
                        ) : (
                          markFields
                        )}
                      </>
                    )}
                    <FieldError id={`${id("consent")}-error`} text={err("consent")} />
                  </fieldset>
                ) : !ctx.consentGiven ? (
                  <fieldset className="pf-req-group">
                    <legend>{t("request:consent.legend")}</legend>
                    <p className="pf-fp-sub">{t("request:consent.newCompany")}</p>
                    {markFields}
                    <FieldError id={`${id("consent")}-error`} text={err("consent")} />
                  </fieldset>
                ) : null}
              </div>
            ),
          },
          {
            key: "request",
            title: t("request:sections.request"),
            summary: state.summary.trim().slice(0, 80),
            complete: true,
            requirements: needs("request"),
            // файл или записка ещё грузятся, а остального нет: исправлять нечего — шаг не помечается «Нужно исправить»
            waiting: all.letter === "letter_uploading" && !all.summary,
            showRequirements: left.has("request"),
            content: (
              <div className="pf-fp-stack">
                <FormField
                  id={id("summary")}
                  label={t("request:summary.label")}
                  hint={t("request:summary.hint")}
                >
                  <Input.TextArea
                    id={id("summary")}
                    value={state.summary}
                    maxLength={SUMMARY_MAX}
                    autoSize={{ minRows: 3, maxRows: 8 }}
                    aria-invalid={errors.summary ? true : undefined}
                    aria-describedby={describedBy("summary", true)}
                    onChange={(event) => {
                      set({ summary: event.target.value });
                    }}
                  />
                  <FieldError id={`${id("summary")}-error`} text={err("summary")} />
                  {lead?.letter ? (
                    <p className="pf-hint">
                      <LetterRef letter={lead.letter} />
                    </p>
                  ) : null}
                </FormField>
                <FormField
                  id={id("letter")}
                  label={t("request:letter.label")}
                  hint={t("request:letter.hint")}
                >
                  <LetterField
                    id={id("letter")}
                    value={state.letter}
                    onChange={(letter) => {
                      set({ letter });
                    }}
                    callNote={
                      callBasis
                        ? {
                            onStart: startCallNote,
                            blockedReason: noteBlockedReason,
                            kind: noteKind,
                          }
                        : undefined
                    }
                  />
                  <FieldError id={`${id("letter")}-error`} text={err("letter")} />
                </FormField>
                <fieldset className="pf-req-group">
                  <legend>{t("request:urgency.legend")}</legend>
                  <Radio.Group
                    value={state.urgency}
                    onChange={(event) => {
                      set({ urgency: event.target.value as RequestFormState["urgency"] });
                    }}
                    options={[
                      { value: "normal", label: t("request:urgency.normal") },
                      { value: "urgent", label: t("request:urgency.urgent") },
                    ]}
                  />
                </fieldset>
              </div>
            ),
          },
          {
            key: "review",
            title: t("request:sections.review"),
            content: (
              <div className="pf-fp-stack">
                {resolution.data ? (
                  <p className="pf-fp-sub">{routingText(resolution.data)}</p>
                ) : null}
                <p className="pf-fp-sub">
                  {clientReachable
                    ? t(inviteOn ? "request:clientGets" : "request:clientGetsNoInvite")
                    : t("request:clientGetsNothing")}
                </p>
                {inviteApplies ? (
                  <div className="pf-fp-stack">
                    <div className="pf-fp-row" style={{ alignItems: "center" }}>
                      <Switch
                        id={id("invite")}
                        checked={targetFailed ? false : inviteEffective}
                        disabled={targetFailed || target?.via === null}
                        onChange={(on) => {
                          set({ invite: on });
                        }}
                      />
                      <label htmlFor={id("invite")}>{t("request:invite.label")}</label>
                    </div>
                    {targetChecking ? (
                      <p className="pf-fp-sub" role="status">
                        {t("request:invite.checking")}
                      </p>
                    ) : targetFailed ? (
                      <div className="pf-fp-stack">
                        <p className="pf-fp-sub" role="alert">
                          {t("request:invite.checkFailed")}
                        </p>
                        <div>
                          <Button
                            onClick={() => {
                              askPreview({ data: previewPayload });
                            }}
                          >
                            {t("request:invite.retry")}
                          </Button>
                        </div>
                      </div>
                    ) : target?.via === null ? (
                      <p className="pf-fp-sub">{t("request:invite.noAddress")}</p>
                    ) : target?.via && inviteEffective ? (
                      <>
                        <p className="pf-fp-sub">{t("request:invite.rows")}</p>
                        <InviteRows
                          name={target.name}
                          email={target.email}
                          telegram={target.telegram}
                          via={target.via}
                        />
                      </>
                    ) : null}
                  </div>
                ) : null}

                <StepRemaining
                  id={id("remaining")}
                  items={remaining}
                  onGo={(step) => {
                    setActive(step as SectionKey);
                  }}
                />
                <ErrorNote message={serverError} />

                <div className="pf-crm-actions" data-sheet={mobile}>
                  <Button
                    type="primary"
                    htmlType="submit"
                    loading={create.isPending}
                    disabled={remaining.length > 0 || targetChecking}
                    aria-describedby={remaining.length > 0 ? id("remaining") : undefined}
                  >
                    {create.isPending
                      ? t("request:submitting")
                      : t(
                          inviteApplies &&
                            !targetFailed &&
                            inviteEffective &&
                            (targetChecking || target?.via)
                            ? "request:submitInvite"
                            : "request:submit",
                        )}
                  </Button>
                  <Button onClick={cancel}>{t("request:cancel")}</Button>
                </div>
              </div>
            ),
          },
        ]}
      />
    </form>
  );
}
