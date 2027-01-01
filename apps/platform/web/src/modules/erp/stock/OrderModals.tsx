import { App, Button, Input, InputNumber, Skeleton } from "antd";
import { Dialog } from "../../../shared/ui/Dialog";
import { useFormat } from "../../../shared/lib/useFormat";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type {
  OnBehalfChannel,
  PriceRequest,
  SupplierOrderDetail,
} from "../../../shared/api/generated/model";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import {
  useCancelSupplierOrder,
  useChangeSupplierOrderExpectedDate,
  useConfirmSupplierOrder,
  useGetSupplierOrder,
  useReceiveSupplierOrder,
  useRequestSupplierOrderPrice,
  useSendSupplierOrder,
  useShipSupplierOrder,
  useUpdateSupplierOrder,
} from "../../../shared/api/generated/platform-bff";
import { companyToday } from "../../../shared/lib/dates";
import { DateField } from "../../../shared/ui/DateField";
import { DisabledReason } from "../../../shared/ui/DisabledReason";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { OnBehalfFields } from "../../../shared/ui/OnBehalf";
import { CompanyPicker, useApplyCompanyRole, type PickedCompany } from "../../../shared/ui/pickers";
import { clean, useErrorText, useRefreshStock, withUnit } from "./api";
import { EMPTY_TRACE, type TraceDraft, needsTracking, traceFields, traceProblem } from "./trace";
import { ReceiveTracking } from "./Tracking";

const ref = (number: string) => encodeURIComponent(number);

/** Название для партнёра — одна строка: переносы из вставленного текста становятся пробелами. */
const oneLine = (value: string) => value.replace(/\s*[\r\n]+\s*/g, " ");

function useAction(done: string) {
  const { t } = useTranslation("stock");
  const { message } = App.useApp();
  const refresh = useRefreshStock();
  const errorText = useErrorText();
  const [error, setError] = useState<string | null>(null);
  return {
    error,
    // `failure` — сервер ответил 200, но письмо не ушло: «готово» не пишем (ФРОНТ-1.6, §14.1)
    options: <T,>(onClose: () => void, failure?: (data: T) => string | null) => ({
      onSuccess: (data: T) => {
        setError(null);
        refresh();
        const failed = failure?.(data) ?? null;
        // "" — сбой уже виден на экране (плашка карточки): ни «готово», ни повтора
        if (failed === null) void message.success(t(done));
        else if (failed) void message.warning(failed);
        onClose();
      },
      onError: (e: unknown) => {
        setError(errorText(e));
      },
    }),
  };
}

function Footer({
  onClose,
  submit,
  pending,
  danger = false,
  disabled = false,
  why,
}: {
  onClose: () => void;
  submit: { label: string; run: () => void };
  pending: boolean;
  danger?: boolean;
  disabled?: boolean;
  /** id строки с причиной, пока кнопка неактивна */
  why?: string;
}) {
  const { t } = useTranslation("stock");
  return [
    <Button key="cancel" onClick={onClose}>
      {t("common.cancel")}
    </Button>,
    <Button
      key="submit"
      type="primary"
      danger={danger}
      loading={pending}
      disabled={disabled}
      aria-describedby={disabled ? why : undefined}
      onClick={submit.run}
    >
      {submit.label}
    </Button>,
  ];
}

/** «Отправить поставщику»: письмо на почту поставщика (или на указанный адрес) и запись в журнале заказа. */
export function SendModal({ order, onClose }: { order: SupplierOrderDetail; onClose: () => void }) {
  const { t } = useTranslation("stock");
  const id = useId();
  const action = useAction("order.notice.sent");
  // WAY-OUT-3: a repeat goes to the person the order went to (the new link is theirs), not to the company mailbox
  const [email, setEmail] = useState(
    (order.status === "sent" ? order.sent_to : null) ?? order.supplier?.email ?? "",
  );
  // СНАБ-2: строки, чьё название — слова клиента, называют для партнёра прямо здесь; поле пустое, слова клиента — подсказка
  // с кнопкой «Подставить» (человек видит их в поле и правит); партнёру уходит ровно то, что в полях, и только по «Отправить»
  const unnamed = order.lines.filter((line) => line.needs_partner_name);
  const [names, setNames] = useState<Record<string, string>>({});
  const [refused, setRefused] = useState(false);
  const options = action.options(onClose);
  const send = useSendSupplierOrder({
    mutation: {
      ...options,
      onError: (e: unknown) => {
        options.onError(e);
        setRefused(e instanceof ApiError && e.details["reason"] === "partner_name_required");
      },
    },
  });
  const missing = !order.supplier?.email && email.trim() === "";
  const nameOf = (id: string) => names[id] ?? "";
  const setName = (lineId: string, value: string) => {
    setNames((current) => ({ ...current, [lineId]: value }));
  };
  // «Подставить все» — только в пустые поля: то, что человек уже вписал, не трогаем
  const fillAll = () => {
    setNames((current) => {
      const next = { ...current };
      for (const line of unnamed) {
        if (clean(next[line.id] ?? "") === undefined) next[line.id] = oneLine(line.name);
      }
      return next;
    });
  };
  const lacking = (id: string) => refused && clean(nameOf(id)) === undefined;
  // красная плашка «Укажите, как назвать строки» гаснет, когда все названия вписаны (в том числе «Подставить все»)
  const namesDone = refused && !unnamed.some((line) => lacking(line.id));
  return (
    <Dialog
      open
      title={t("order.send.title", { number: order.number })}
      onCancel={onClose}
      footer={Footer({
        onClose,
        pending: send.isPending,
        disabled: missing,
        why: `${id}-why`,
        submit: {
          label: t("order.send.submit"),
          run: () => {
            const to = clean(email);
            const partnerNames = unnamed.flatMap((line) => {
              const name = clean(nameOf(line.id));
              return name ? [{ line_id: line.id, name }] : [];
            });
            send.mutate({
              orderNumber: ref(order.number),
              data: {
                ...(to && to !== order.supplier?.email ? { to_email: to } : {}),
                ...(partnerNames.length ? { partner_names: partnerNames } : {}),
              },
            });
          },
        },
      })}
    >
      <div className="pf-calc-stack">
        <FormField
          id={id}
          label={t("order.send.email")}
          hint={order.supplier?.email ? t("order.send.emailKnown") : t("order.send.emailMissing")}
        >
          <Input
            id={id}
            type="email"
            value={email}
            maxLength={254}
            aria-describedby={`${id}-hint`}
            onChange={(event) => {
              setEmail(event.target.value);
            }}
          />
        </FormField>
        {unnamed.length > 0 ? (
          <section className="pf-send-names" aria-labelledby={`${id}-names`}>
            <div className="pf-send-names-head">
              <h4 id={`${id}-names`} className="pf-fp-label">
                {t("order.send.names")}
              </h4>
              {unnamed.length > 1 ? (
                <Button type="link" className="pf-send-names-fill" onClick={fillAll}>
                  {t("order.send.fillAll")}
                </Button>
              ) : null}
            </div>
            {unnamed.map((line) => (
              <div key={line.id} className="pf-send-names-row">
                <span className="pf-send-names-n" aria-hidden="true">
                  {line.position}
                </span>
                <Input.TextArea
                  value={nameOf(line.id)}
                  maxLength={500}
                  autoSize={{ minRows: 1 }}
                  aria-label={t("order.send.nameOf", { n: line.position })}
                  aria-describedby={
                    nameOf(line.id) === oneLine(line.name) ? undefined : `${id}-words-${line.id}`
                  }
                  status={lacking(line.id) ? "error" : undefined}
                  aria-invalid={lacking(line.id) || undefined}
                  onChange={(event) => {
                    setName(line.id, oneLine(event.target.value));
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") event.preventDefault();
                  }}
                />
                {nameOf(line.id) === oneLine(line.name) ? null : (
                  <p className="pf-hint pf-send-names-words" id={`${id}-words-${line.id}`}>
                    {t("order.send.clientWords", { name: line.name })}{" "}
                    <Button
                      type="link"
                      className="pf-send-names-fill"
                      aria-label={t("order.send.fillOf", { n: line.position })}
                      onClick={() => {
                        setName(line.id, oneLine(line.name));
                      }}
                    >
                      {t("order.send.fill")}
                    </Button>
                  </p>
                )}
              </div>
            ))}
          </section>
        ) : null}
        <DisabledReason id={`${id}-why`}>{missing ? t("order.send.reason") : null}</DisabledReason>
        <ErrorNote message={namesDone ? null : action.error} />
      </div>
    </Dialog>
  );
}

/** «Запросить цену» (СЦ-10): строки черновика без цены уходят партнёру этого заказа; ответ впишет цены в черновик. */
export function PriceRequestModal({
  order,
  onClose,
}: {
  order: SupplierOrderDetail;
  onClose: () => void;
}) {
  const { t } = useTranslation("stock");
  const emailId = useId();
  const noteId = useId();
  const action = useAction("order.notice.priceRequested");
  const [email, setEmail] = useState(order.supplier?.email ?? "");
  const [note, setNote] = useState("");
  const ask = useRequestSupplierOrderPrice({
    mutation: action.options(onClose, (request: PriceRequest) =>
      // сбой письма показывает плашка карточки заказа, на которой стоит пользователь: тост не повторяет её
      request.status === "failed" ? "" : null,
    ),
  });
  const missing = !order.supplier?.email && email.trim() === "";
  const unpriced = order.lines.filter((l) => l.unit_price === null).length;
  return (
    <Dialog
      open
      title={t("order.price.title", { number: order.number })}
      onCancel={onClose}
      footer={Footer({
        onClose,
        pending: ask.isPending,
        disabled: missing,
        submit: {
          label: t("order.price.submit"),
          run: () => {
            const to = clean(email);
            const text = clean(note);
            ask.mutate({
              orderNumber: ref(order.number),
              data: {
                ...(to && to !== order.supplier?.email ? { to_email: to } : {}),
                ...(text ? { note: text } : {}),
              },
            });
          },
        },
      })}
    >
      <div className="pf-calc-stack">
        <p className="pf-hint">{t("order.price.lines", { count: unpriced })}</p>
        {order.supplier?.email ? null : (
          <FormField id={emailId} label={t("order.send.email")} hint={t("order.send.emailMissing")}>
            <Input
              id={emailId}
              type="email"
              value={email}
              maxLength={254}
              aria-describedby={`${emailId}-hint`}
              onChange={(event) => {
                setEmail(event.target.value);
              }}
            />
          </FormField>
        )}
        <FormField id={noteId} label={t("order.price.note")}>
          <Input.TextArea
            id={noteId}
            value={note}
            maxLength={1000}
            autoSize={{ minRows: 2, maxRows: 5 }}
            onChange={(event) => {
              setNote(event.target.value);
            }}
          />
        </FormField>
        <ErrorNote message={action.error} />
      </div>
    </Dialog>
  );
}

/** Кто у партнёра сообщил, когда и внутренний комментарий — те же поля, что в «Отметить за контрагента» КП (ПАРТНЁР-ЗА-2). */
interface Attribution {
  channel: OnBehalfChannel | null;
  person: string;
  date: string;
  comment: string;
}

const NO_ATTRIBUTION: Attribution = { channel: null, person: "", date: "", comment: "" };

const attributionReady = (a: Attribution) =>
  a.channel !== null && a.person.trim() !== "" && a.date !== "" && a.date <= companyToday();

/** Тело запроса: канал, человек у партнёра, дата события и внутренний комментарий. */
function attributionData(a: Attribution) {
  if (a.channel === null) return null;
  const comment = clean(a.comment);
  return {
    source: a.channel,
    person: a.person.trim(),
    occurred_on: a.date,
    ...(comment ? { comment } : {}),
  };
}

function AttributionFields({
  id,
  channelLabel,
  value,
  onChange,
}: {
  id: string;
  channelLabel: string;
  value: Attribution;
  onChange: (value: Attribution) => void;
}) {
  const { t } = useTranslation("stock");
  return (
    <>
      <OnBehalfFields
        ids={{ channel: `${id}-channel`, person: `${id}-person` }}
        channel={value.channel}
        person={value.person}
        touched={false}
        labels={{
          channel: channelLabel,
          channelRequired: t("order.attr.channelRequired"),
          person: t("order.attr.person"),
          personRequired: t("order.attr.personRequired"),
        }}
        onChannel={(channel) => {
          onChange({ ...value, channel });
        }}
        onPerson={(person) => {
          onChange({ ...value, person });
        }}
      />
      <FormField id={`${id}-when`} label={t("order.attr.date")}>
        <DateField
          id={`${id}-when`}
          aria-required
          allowClear={false}
          max={companyToday()}
          value={value.date}
          onChange={(date) => {
            onChange({ ...value, date });
          }}
        />
      </FormField>
      <FormField
        id={`${id}-comment`}
        label={t("order.attr.comment")}
        hint={t("order.attr.commentHint")}
      >
        <Input.TextArea
          id={`${id}-comment`}
          rows={2}
          maxLength={2000}
          aria-describedby={`${id}-comment-hint`}
          value={value.comment}
          onChange={(event) => {
            onChange({ ...value, comment: event.target.value });
          }}
        />
      </FormField>
    </>
  );
}

/**
 * «Партнёр подтвердил»: сотрудник записывает подтверждение и при открытом Кабинете партнёра (ПАРТНЁР-ЗА-2). Одно окно:
 * дата, как партнёр подтвердил, и (ЗАКАЗ-2) если письмо не ушло — тот же выбор означает «передан вручную» + заметка.
 */
export function ConfirmModal({
  order,
  onClose,
}: {
  order: SupplierOrderDetail;
  onClose: () => void;
}) {
  const { t } = useTranslation("stock");
  const id = useId();
  const action = useAction("order.notice.confirmed");
  const [date, setDate] = useState(order.expected_date ?? "");
  const unsent = order.mail?.state === "failed";
  const [who, setWho] = useState<Attribution>({ ...NO_ATTRIBUTION, date: companyToday() });
  const [note, setNote] = useState("");
  const confirm = useConfirmSupplierOrder({ mutation: action.options(onClose) });
  return (
    <Dialog
      open
      title={t("order.confirm.title", { number: order.number })}
      onCancel={onClose}
      footer={Footer({
        onClose,
        pending: confirm.isPending,
        disabled: date === "" || !attributionReady(who),
        why: `${id}-why`,
        submit: {
          label: t("order.confirm.submit"),
          run: () => {
            const attribution = attributionData(who);
            if (attribution === null) return;
            const text = clean(note);
            confirm.mutate({
              orderNumber: ref(order.number),
              data: {
                expected_date: date,
                ...attribution,
                ...(unsent
                  ? { delivery: "manual" as const, ...(text ? { delivery_note: text } : {}) }
                  : {}),
              },
            });
          },
        },
      })}
    >
      <div className="pf-calc-stack">
        <FormField id={id} label={t("order.confirm.date")} hint={t("order.confirm.dateHint")}>
          <DateField id={id} value={date} aria-describedby={`${id}-hint`} onChange={setDate} />
        </FormField>
        <AttributionFields
          id={`${id}-how`}
          channelLabel={unsent ? t("order.confirm.howUnsent") : t("order.confirm.how")}
          value={who}
          onChange={setWho}
        />
        {unsent && who.channel !== null ? (
          <Input
            value={note}
            maxLength={300}
            aria-label={t("order.confirm.note")}
            placeholder={t("order.confirm.note")}
            onChange={(event) => {
              setNote(event.target.value);
            }}
          />
        ) : null}
        <DisabledReason id={`${id}-why`}>
          {date === ""
            ? t("order.confirm.reason")
            : !attributionReady(who)
              ? t("order.attr.reason")
              : null}
        </DisabledReason>
        <ErrorNote message={action.error} />
      </div>
    </Dialog>
  );
}

/** «Партнёр отгрузил»: накладная, перевозчик, трек, дата и как партнёр сообщил (ПАРТНЁР-ЗА-2). */
export function ShipModal({ order, onClose }: { order: SupplierOrderDetail; onClose: () => void }) {
  const { t } = useTranslation("stock");
  const id = useId();
  const action = useAction("order.notice.shipped");
  const [doc, setDoc] = useState("");
  const [carrier, setCarrier] = useState("");
  const [track, setTrack] = useState("");
  const [date, setDate] = useState("");
  const [who, setWho] = useState<Attribution>({ ...NO_ATTRIBUTION, date: companyToday() });
  const ship = useShipSupplierOrder({ mutation: action.options(onClose) });
  const ready = clean(doc) !== undefined && attributionReady(who);
  return (
    <Dialog
      open
      title={t("order.ship.title", { number: order.number })}
      onCancel={onClose}
      footer={Footer({
        onClose,
        pending: ship.isPending,
        disabled: !ready,
        why: `${id}-why`,
        submit: {
          label: t("order.ship.submit"),
          run: () => {
            const docText = clean(doc);
            const attribution = attributionData(who);
            if (attribution === null || docText === undefined) return;
            ship.mutate({
              orderNumber: ref(order.number),
              data: {
                supplier_doc: docText,
                ...attribution,
                ...(clean(carrier) ? { carrier: clean(carrier) } : {}),
                ...(clean(track) ? { tracking_number: clean(track) } : {}),
                ...(date ? { shipped_on: date } : {}),
              },
            });
          },
        },
      })}
    >
      <div className="pf-calc-stack">
        <FormField id={`${id}-doc`} label={t("order.ship.doc")}>
          <Input
            id={`${id}-doc`}
            value={doc}
            maxLength={100}
            onChange={(event) => {
              setDoc(event.target.value);
            }}
          />
        </FormField>
        <FormField id={`${id}-carrier`} label={t("order.ship.carrier")}>
          <Input
            id={`${id}-carrier`}
            value={carrier}
            maxLength={120}
            onChange={(event) => {
              setCarrier(event.target.value);
            }}
          />
        </FormField>
        <FormField id={`${id}-track`} label={t("order.ship.track")}>
          <Input
            id={`${id}-track`}
            value={track}
            maxLength={120}
            onChange={(event) => {
              setTrack(event.target.value);
            }}
          />
        </FormField>
        <FormField id={`${id}-date`} label={t("order.ship.date")}>
          <DateField id={`${id}-date`} value={date} onChange={setDate} />
        </FormField>
        <AttributionFields
          id={`${id}-how`}
          channelLabel={t("order.ship.how")}
          value={who}
          onChange={setWho}
        />
        <DisabledReason id={`${id}-why`}>
          {ready
            ? null
            : clean(doc) === undefined
              ? t("order.ship.reason")
              : t("order.attr.reason")}
        </DisabledReason>
        <ErrorNote message={action.error} />
      </div>
    </Dialog>
  );
}

/** «Отменить заказ»: только пока по нему ничего не принято. */
export function CancelModal({
  order,
  onClose,
}: {
  order: SupplierOrderDetail;
  onClose: () => void;
}) {
  const { t } = useTranslation("stock");
  const id = useId();
  const action = useAction("order.notice.cancelled");
  const [reason, setReason] = useState("");
  const cancel = useCancelSupplierOrder({ mutation: action.options(onClose) });
  return (
    <Dialog
      open
      title={t("order.cancel.title", { number: order.number })}
      onCancel={onClose}
      footer={Footer({
        onClose,
        pending: cancel.isPending,
        danger: true,
        disabled: clean(reason) === undefined,
        why: `${id}-why`,
        submit: {
          label: t("order.cancel.submit"),
          run: () => {
            const text = clean(reason);
            if (text) cancel.mutate({ orderNumber: ref(order.number), data: { reason: text } });
          },
        },
      })}
    >
      <div className="pf-calc-stack">
        <FormField id={id} label={t("order.cancel.reason")}>
          <Input
            id={id}
            value={reason}
            maxLength={500}
            onChange={(event) => {
              setReason(event.target.value);
            }}
          />
        </FormField>
        <DisabledReason id={`${id}-why`}>
          {clean(reason) === undefined ? t("order.cancel.reasonNeeded") : null}
        </DisabledReason>
        <ErrorNote message={action.error} />
      </div>
    </Dialog>
  );
}

interface Draft {
  quantity: number;
  cell: string;
  trace: TraceDraft;
}

/** «Принять товар»: количество по строкам (частично или полностью), ячейка и накладная поставщика; остаток склада растёт. */
export function ReceiveModal({
  number,
  line,
  onClose,
}: {
  number: string;
  /** Строка, которую открыли из вкладки «Приёмка»: остальные не заполняются */
  line?: string;
  onClose: () => void;
}) {
  const { t } = useTranslation("stock");
  const { qty } = useFormat();
  const docId = useId();
  const action = useAction("order.notice.received");
  const query = useGetSupplierOrder(ref(number));
  const receive = useReceiveSupplierOrder({ mutation: action.options(onClose) });
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [doc, setDoc] = useState("");
  const order = query.data;
  const open = (order?.lines ?? []).filter((l) => l.received_quantity < l.quantity);
  const draftOf = (id: string, left: number): Draft =>
    drafts[id] ?? {
      quantity: line === undefined || line === id ? left : 0,
      cell: "",
      trace: EMPTY_TRACE,
    };
  const picked = open
    .map((l) => ({ line: l, draft: draftOf(l.id, l.quantity - l.received_quantity) }))
    .filter((item) => item.draft.quantity > 0);
  // Серийные, партия и документ — до отправки (ADR-0021): чего не хватает, видно у строки.
  const problems = picked
    .map(({ line: l, draft }) => ({ l, problem: traceProblem(l, draft.trace, draft.quantity) }))
    .filter((p) => p.problem !== null);
  const [tried, setTried] = useState(false);
  return (
    <FormSheet
      layer="drawer"
      wide
      title={t("order.receive.title", { number })}
      submitLabel={t("order.receive.submit")}
      saving={receive.isPending}
      submitDisabled={picked.length === 0}
      onCancel={onClose}
      onSubmit={() => {
        setTried(true);
        if (problems.length > 0) return;
        const supplierDoc = clean(doc);
        receive.mutate({
          orderNumber: ref(number),
          data: {
            lines: picked.map(({ line: l, draft }) => ({
              order_line_id: l.id,
              quantity: draft.quantity,
              ...(clean(draft.cell) ? { cell: clean(draft.cell) } : {}),
              ...traceFields(l, draft.trace),
            })),
            ...(supplierDoc ? { supplier_doc: supplierDoc } : {}),
          },
        });
      }}
    >
      {!order ? (
        <Skeleton active paragraph={{ rows: 3 }} title={false} />
      ) : (
        <div className="pf-calc-stack">
          <p className="pf-hint">{t("order.receive.hint")}</p>
          <ul className="pf-fp-lines">
            {open.map((l) => {
              const left = l.quantity - l.received_quantity;
              const draft = draftOf(l.id, left);
              return (
                <li key={l.id}>
                  <div>
                    <strong>{l.name}</strong>
                    <div className="pf-hint">
                      {t("order.receive.left", {
                        left: qty(left),
                        total: withUnit(qty(l.quantity), l.unit),
                      })}
                    </div>
                  </div>
                  <FormField id={`${docId}-${l.id}-qty`} label={t("receipts.receive")}>
                    <InputNumber
                      id={`${docId}-${l.id}-qty`}
                      min={0}
                      max={left}
                      value={draft.quantity}
                      aria-label={t("order.receive.quantityLabel", { name: l.name })}
                      onChange={(value) => {
                        setDrafts((prev) => ({
                          ...prev,
                          [l.id]: { ...draft, quantity: value ?? 0 },
                        }));
                      }}
                    />
                  </FormField>
                  <FormField id={`${docId}-${l.id}-cell`} label={t("order.receive.cell")}>
                    <Input
                      id={`${docId}-${l.id}-cell`}
                      value={draft.cell}
                      maxLength={32}
                      aria-label={t("order.receive.cellLabel", { name: l.name })}
                      onChange={(event) => {
                        setDrafts((prev) => ({
                          ...prev,
                          [l.id]: { ...draft, cell: event.target.value },
                        }));
                      }}
                    />
                  </FormField>
                  {needsTracking(l) && draft.quantity > 0 ? (
                    <ReceiveTracking
                      line={l}
                      name={l.name}
                      quantity={draft.quantity}
                      draft={draft.trace}
                      onChange={(trace) => {
                        setDrafts((prev) => ({ ...prev, [l.id]: { ...draft, trace } }));
                      }}
                    />
                  ) : null}
                </li>
              );
            })}
          </ul>
          <FormField id={docId} label={t("order.receive.doc")}>
            <Input
              id={docId}
              value={doc}
              maxLength={100}
              onChange={(event) => {
                setDoc(event.target.value);
              }}
            />
          </FormField>
          <ClientReceives partner info={order.client_receives} />
          <ErrorNote
            message={
              tried && problems[0]
                ? t(`trace.problem.${problems[0].problem ?? "serials"}`, {
                    name: problems[0].l.name,
                  })
                : action.error
            }
          />
        </div>
      )}
    </FormSheet>
  );
}

/** ORDER-DATE-1: новая ожидаемая дата отправленного или подтверждённого заказа — дата из календаря и причина. */
export function RescheduleModal({
  order,
  onClose,
}: {
  order: SupplierOrderDetail;
  onClose: () => void;
}) {
  const { t } = useTranslation("stock");
  const dateId = useId();
  const reasonId = useId();
  const action = useAction("order.notice.rescheduled");
  const [date, setDate] = useState("");
  const [reason, setReason] = useState("");
  const change = useChangeSupplierOrderExpectedDate({ mutation: action.options(onClose) });
  const same = date !== "" && date === order.expected_date;
  return (
    <FormSheet
      layer="drawer"
      title={t("order.reschedule.title", { number: order.number })}
      submitLabel={t("order.reschedule.submit")}
      saving={change.isPending}
      dirty={date !== "" || reason !== ""}
      submitDisabled={date === "" || date < companyToday() || same || reason.trim() === ""}
      onCancel={onClose}
      onSubmit={() => {
        change.mutate({
          orderNumber: ref(order.number),
          data: { expected_date: date, reason: reason.trim() },
        });
      }}
    >
      <div className="pf-calc-stack">
        <p className="pf-hint">{t("order.reschedule.note")}</p>
        <FormField
          id={dateId}
          label={t("order.reschedule.date")}
          hint={same ? t("order.reschedule.same") : undefined}
        >
          <DateField id={dateId} value={date} min={companyToday()} onChange={setDate} />
        </FormField>
        <FormField
          id={reasonId}
          label={t("order.reschedule.reason")}
          hint={t("order.reschedule.reasonHint")}
        >
          <Input.TextArea
            id={reasonId}
            rows={3}
            maxLength={300}
            aria-describedby={`${reasonId}-hint`}
            value={reason}
            onChange={(event) => {
              setReason(event.target.value);
            }}
          />
        </FormField>
        <ErrorNote message={action.error} />
      </div>
    </FormSheet>
  );
}

/** Правка черновика: ожидаемая дата, внутреннее примечание, комментарий партнёру, количество и цена по строкам, удаление
 * строк. Цена уходит только у строк, где её меняли: без права на цены сотрудник видит пустую цену и не стирает чужую. */
export function EditModal({ order, onClose }: { order: SupplierOrderDetail; onClose: () => void }) {
  const { t } = useTranslation("stock");
  const dateId = useId();
  const noteId = useId();
  const partnerNoteId = useId();
  const action = useAction("order.notice.edited");
  const [date, setDate] = useState(order.expected_date ?? "");
  const [note, setNote] = useState(order.note);
  const [partnerNote, setPartnerNote] = useState(order.partner_note);
  const [quantities, setQuantities] = useState<Record<string, number>>({});
  const [prices, setPrices] = useState<Record<string, string>>({});
  const [removed, setRemoved] = useState<Set<string>>(new Set());
  const [supplier, setSupplier] = useState<PickedCompany | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const applyRole = useApplyCompanyRole();
  const supplierId = useId();
  const update = useUpdateSupplierOrder({ mutation: action.options(onClose) });
  const kept = order.lines.filter((l) => !removed.has(l.id));
  return (
    <FormSheet
      layer="drawer"
      wide
      title={t("order.edit.title", { number: order.number })}
      submitLabel={t("order.edit.submit")}
      saving={update.isPending}
      submitDisabled={kept.length === 0}
      onCancel={onClose}
      onSubmit={() => {
        void (async () => {
          // роль поставщика — в момент сохранения (как в «Новом заказе»)
          const refused = await applyRole(supplier);
          setRefusal(refused);
          if (refused) return;
          update.mutate({
            orderNumber: ref(order.number),
            data: {
              ...(supplier ? { supplier_id: supplier.id } : {}),
              expected_date: date === "" ? null : date,
              note,
              partner_note: partnerNote,
              lines: kept.map((l) => ({
                id: l.id,
                product_id: l.product_id ?? "",
                quantity: quantities[l.id] ?? l.quantity,
                ...(l.id in prices ? { unit_price: clean(prices[l.id]) ?? null } : {}),
              })),
            },
          });
        })();
      }}
    >
      <div className="pf-calc-stack">
        {order.supplier ? null : (
          <FormField id={supplierId} label={t("order.edit.supplier")} hint={refusal ?? undefined}>
            <CompanyPicker
              id={supplierId}
              role="supplier"
              assignRole
              value={supplier}
              onChange={setSupplier}
            />
          </FormField>
        )}
        <FormField id={dateId} label={t("order.edit.date")}>
          <DateField id={dateId} value={date} onChange={setDate} />
        </FormField>
        <FormField id={noteId} label={t("order.edit.note")} hint={t("create.noteHint")}>
          <Input
            id={noteId}
            value={note}
            maxLength={5000}
            aria-describedby={`${noteId}-hint`}
            onChange={(event) => {
              setNote(event.target.value);
            }}
          />
        </FormField>
        <FormField
          id={partnerNoteId}
          label={t("order.edit.partnerNote")}
          hint={t("create.partnerNoteHint")}
        >
          <Input.TextArea
            id={partnerNoteId}
            value={partnerNote}
            maxLength={5000}
            aria-describedby={`${partnerNoteId}-hint`}
            autoSize={{ minRows: 2, maxRows: 6 }}
            onChange={(event) => {
              setPartnerNote(event.target.value);
            }}
          />
        </FormField>
        <ul
          className={
            order.rights.prices ? "pf-stock-receive pf-stock-receive--priced" : "pf-stock-receive"
          }
        >
          {kept.map((l) => (
            <li key={l.id} className="pf-align-end">
              <strong>{l.name}</strong>
              {/* без видимых подписей «100» и «10000.00» на телефоне не отличить */}
              <label className="pf-calc-crew-field">
                <span className="pf-hint">{t("order.edit.quantity")}</span>
                <InputNumber
                  min={0.001}
                  value={quantities[l.id] ?? l.quantity}
                  aria-label={t("order.edit.quantityLabel", { name: l.name })}
                  onChange={(value) => {
                    setQuantities((prev) => ({ ...prev, [l.id]: value ?? l.quantity }));
                  }}
                />
              </label>
              {order.rights.prices ? (
                <label className="pf-calc-crew-field">
                  <span className="pf-hint">{t("order.edit.price")}</span>
                  <Input
                    inputMode="decimal"
                    value={prices[l.id] ?? l.unit_price ?? ""}
                    aria-label={t("order.edit.priceLabel", { name: l.name })}
                    onChange={(event) => {
                      setPrices((prev) => ({ ...prev, [l.id]: event.target.value }));
                    }}
                  />
                </label>
              ) : null}
              <Button
                danger
                type="text"
                disabled={kept.length === 1}
                aria-label={t("order.edit.removeLabel", { name: l.name })}
                onClick={() => {
                  setRemoved((prev) => new Set(prev).add(l.id));
                }}
              >
                {t("order.edit.remove")}
              </Button>
            </li>
          ))}
        </ul>
        <ErrorNote message={action.error} />
      </div>
    </FormSheet>
  );
}
