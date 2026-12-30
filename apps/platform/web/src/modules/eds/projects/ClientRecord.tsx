import { Button, Input, Select } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  OnBehalfChannel,
  ProjectActAcceptedIn,
  ProjectCard,
  ProjectDeliveryClientInOutcome,
  ProjectDeliveryLine,
} from "../../../shared/api/generated/model";
import {
  useAcceptEdsProjectAct,
  useRecordEdsProjectDeliveryClient,
} from "../../../shared/api/generated/platform-bff";
import { companyToday } from "../../../shared/lib/dates";
import { useFormat } from "../../../shared/lib/useFormat";
import { DateField } from "../../../shared/ui/DateField";
import { Dialog } from "../../../shared/ui/Dialog";
import { FileField } from "../../../shared/ui/FileField";
import { ActionRow, ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { OnBehalfFields, OnBehalfNote } from "../../../shared/ui/OnBehalf";
import { projectRef } from "./api";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { useStaleRefusal } from "./errors";
import { useApplyCard } from "./useProjectMutations";
import { useIsMain } from "./mainAction";

/** Подтверждение клиента и скан акта: изображение, PDF или документ до 20 МБ (проверяет ERP). */
const ACCEPT = ".pdf,.jpg,.jpeg,.png,.webp,.gif,.doc,.docx,.xls,.xlsx,.csv,.txt";
const MAX = 20 * 1024 * 1024;
const OUTCOMES: readonly ProjectDeliveryClientInOutcome[] = [
  "accepted",
  "replaced",
  "returned",
  "price_reduced",
];

/** `lines` — номера строк, которые ждали решения, когда окно открыли: сервер откажет, если с одной из них уже решили. */
type Mode = { kind: "accept" | "claim" | "settle"; lines: number[] };

/** Поставка за клиента (КЛИЕНТ-ЗА-2): запись приёмки, претензии и итога претензии. Что доступно, решает сервер (`line.actions`). */
export function LineClientActions({
  objectId,
  line,
  acceptAbove = false,
  settleAbove = false,
  settleMain = false,
}: {
  objectId: string;
  line: ProjectDeliveryLine;
  /** SHIP-NEXT-1: принять можно только эту строку — «Клиент принял» уже стоит одной кнопкой наверху блока. */
  acceptAbove?: boolean;
  /** CLAIM-LATE-3: единственная открытая претензия — «Закрыть претензию» уже стоит главной кнопкой наверху блока. */
  settleAbove?: boolean;
  /** Several claims have no button above: the first line's one is the main of the card. */
  settleMain?: boolean;
}) {
  const { t } = useTranslation("projects");
  const isMain = useIsMain();
  const [mode, setMode] = useState<Mode | null>(null);
  const actions = line.actions.filter(
    (action) => !(acceptAbove && action === "accept") && !(settleAbove && action === "settle"),
  );
  // окно переживает перечитанную карточку: после отказа 409 кнопок уже может не быть
  if (actions.length === 0 && !mode) return null;
  return (
    <span className="pf-dec-row">
      {actions.map((action) => (
        <Button
          key={action}
          size="small"
          type={action === "settle" && settleMain && isMain("claim") ? "primary" : "default"}
          aria-label={t(`card.client.line.${action}`, { title: line.title })}
          onClick={() => {
            setMode({ kind: action, lines: [line.line_no] });
          }}
        >
          {t(`card.client.btn.${action}`)}
        </Button>
      ))}
      {mode ? (
        <ClientDeliveryDialog
          objectId={objectId}
          mode={mode}
          onClose={() => {
            setMode(null);
          }}
        />
      ) : null}
    </span>
  );
}

/** «Клиент принял» на всю поставку: все доставленные строки разом. Кнопка и окно порознь — как у отметок доставки. */
export function useDeliveryAccept(objectId: string, lines: ProjectDeliveryLine[]) {
  const { t } = useTranslation("projects");
  const isMain = useIsMain();
  const [open, setOpen] = useState<number[] | null>(null);
  const waiting = lines.filter((line) => line.actions.includes("accept")).map((l) => l.line_no);
  const button = waiting.length ? (
    <div className="pf-dec-row">
      <Button
        type={isMain("delivery") ? "primary" : "default"}
        onClick={() => {
          setOpen(waiting);
        }}
      >
        {t("card.client.acceptAll")}
      </Button>
    </div>
  ) : null;
  const dialog = open ? (
    <ClientDeliveryDialog
      objectId={objectId}
      mode={{ kind: "accept", lines: open }}
      onClose={() => {
        setOpen(null);
      }}
    />
  ) : null;
  return { button, dialog };
}

/**
 * CLAIM-LATE-3: открытая претензия — главное действие «Исполнения». Кнопка наверху блока, когда претензия одна; при
 * нескольких каждая закрывается у своей позиции.
 */
export function useClaimSettle(objectId: string, lines: ProjectDeliveryLine[]) {
  const { t } = useTranslation("projects");
  const isMain = useIsMain();
  const [open, setOpen] = useState<number | null>(null);
  const [claim, ...others] = lines.filter((line) => line.actions.includes("settle"));
  const button =
    claim && others.length === 0 ? (
      <div className="pf-dec-row">
        <Button
          type={isMain("claim") ? "primary" : "default"}
          aria-label={t("card.client.line.settle", { title: claim.title })}
          onClick={() => {
            setOpen(claim.line_no);
          }}
        >
          {t("card.client.btn.settle")}
        </Button>
      </div>
    ) : null;
  const dialog =
    open !== null ? (
      <ClientDeliveryDialog
        objectId={objectId}
        mode={{ kind: "settle", lines: [open] }}
        onClose={() => {
          setOpen(null);
        }}
      />
    ) : null;
  return { button, dialog };
}

/** Кто записал решение клиента по строке, откуда оно, текст претензии и итог. */
export function LineRecord({ line }: { line: ProjectDeliveryLine }) {
  const { t } = useTranslation("projects");
  const { date } = useFormat();
  const r = line.client_record;
  if (!r) return null;
  return (
    <span className="pf-onbehalf-block">
      {r.kind ? (
        <OnBehalfNote
          channel={r.channel}
          person={r.counterparty_person}
          staff={r.recorded_by_name}
        />
      ) : null}
      {r.occurred_on ? <span className="pf-hint">{date(r.occurred_on)}</span> : null}
      {r.claim ? (
        <span className="pf-hint">{t("card.client.claimText", { text: r.claim })}</span>
      ) : null}
      {/* CLAIM-LATE-2: `kind` пуст — претензию подал сам клиент; со слов клиента — строка «отметил …» выше */}
      {r.claim && !r.kind && r.claimed_at ? (
        <span className="pf-hint">
          {t("card.client.claimByClient", { date: date(r.claimed_at, "datetime") })}
        </span>
      ) : null}
      {r.resolution ? (
        <span className="pf-hint">
          {t("card.client.resolved", {
            outcome: t(`card.client.outcome.${r.resolution}`, { defaultValue: r.resolution }),
            note: r.resolution_note,
          })}
        </span>
      ) : null}
    </span>
  );
}

function ClientDeliveryDialog({
  objectId,
  mode,
  onClose,
}: {
  objectId: string;
  mode: Mode;
  onClose: () => void;
}) {
  const { t } = useTranslation("projects");
  const notify = useNotify();
  const apply = useApplyCard(objectId);
  const today = companyToday();
  const ids = {
    channel: useId(),
    person: useId(),
    date: useId(),
    note: useId(),
    outcome: useId(),
    file: useId(),
  };
  const settle = mode.kind === "settle";
  const claim = mode.kind === "claim";
  const [channel, setChannel] = useState<OnBehalfChannel | null>(null);
  const [person, setPerson] = useState("");
  const [occurredOn, setOccurredOn] = useState(today);
  const [note, setNote] = useState("");
  const [outcome, setOutcome] = useState<ProjectDeliveryClientInOutcome | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [touched, setTouched] = useState(false);
  const refusal = useStaleRefusal(objectId, t("card.client.failed"));
  const { refused } = refusal;
  const record = useRecordEdsProjectDeliveryClient({
    mutation: {
      onSuccess: (card: ProjectCard) => {
        apply(card);
        notify.success(t(`card.client.done.${mode.kind}`));
        onClose();
      },
      onError: refusal.onError,
    },
  });
  const badDate = !occurredOn || occurredOn > today;
  const noNote = (claim || settle) && !note.trim();
  const file = files[0];
  const submit = () => {
    if (refused) return;
    setTouched(true);
    if (settle ? !outcome || noNote : !channel || !person.trim() || badDate || noNote) return;
    refusal.clear();
    const lineNos = { line_nos: mode.lines.join(",") };
    record.mutate({
      ref: projectRef(objectId),
      data: settle
        ? { action: "settle", ...lineNos, outcome: outcome ?? "accepted", note: note.trim() }
        : {
            action: mode.kind,
            ...lineNos,
            ...(channel ? { channel } : {}),
            counterparty_person: person.trim(),
            occurred_on: occurredOn,
            ...(note.trim() ? { note: note.trim() } : {}),
            ...(file ? { file } : {}),
          },
    });
  };
  const title = t(`card.client.dialog.${mode.kind}`);
  return (
    <Dialog
      open
      title={title}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t("card.client.cancel")}
        </Button>,
        <Button
          key="submit"
          type="primary"
          disabled={refused}
          loading={record.isPending}
          onClick={submit}
        >
          {t("card.client.submit")}
        </Button>,
      ]}
    >
      <form
        className="pf-fp-form"
        aria-label={title}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        {settle ? (
          <FormField
            id={ids.outcome}
            label={t("card.client.outcomeLabel")}
            hint={touched && !outcome ? t("card.client.outcomeRequired") : undefined}
          >
            <Select
              id={ids.outcome}
              status={touched && !outcome ? "error" : undefined}
              placeholder={t("card.client.outcomePlaceholder")}
              value={outcome}
              onChange={setOutcome}
              options={OUTCOMES.map((value) => ({
                value,
                label: t(`card.client.outcome.${value}`),
              }))}
              style={{ width: "100%" }}
            />
          </FormField>
        ) : (
          <>
            <OnBehalfFields
              ids={ids}
              channel={channel}
              person={person}
              touched={touched}
              onChannel={setChannel}
              onPerson={setPerson}
            />
            <FormField
              id={ids.date}
              label={t("card.client.date")}
              hint={touched && badDate ? t("card.client.dateInvalid") : undefined}
            >
              <DateField
                id={ids.date}
                aria-required
                allowClear={false}
                max={today}
                status={touched && badDate ? "error" : undefined}
                value={occurredOn}
                onChange={setOccurredOn}
              />
            </FormField>
          </>
        )}
        {mode.kind === "accept" ? null : (
          <FormField
            id={ids.note}
            label={t(claim ? "card.client.claimLabel" : "card.client.noteLabel")}
            hint={touched && noNote ? t("card.client.noteRequired") : undefined}
          >
            <Input.TextArea
              id={ids.note}
              aria-required
              rows={3}
              maxLength={2000}
              status={touched && noNote ? "error" : undefined}
              value={note}
              onChange={(event) => {
                setNote(event.target.value);
              }}
            />
          </FormField>
        )}
        {settle ? null : (
          <FormField id={ids.file} label={t("card.client.file")} hint={t("card.client.fileHint")}>
            <FileField
              id={ids.file}
              value={files}
              onChange={setFiles}
              accept={ACCEPT}
              maxSize={MAX}
              aria-describedby={`${ids.file}-hint`}
            />
          </FormField>
        )}
        <ErrorNote message={refusal.failure} />
        {refused ? <p className="pf-hint">{t("card.delivery.closeAndReload")}</p> : null}
      </form>
    </Dialog>
  );
}

/** Акт «Клиент принял»: заметка ИЛИ скан и источник — как «Отметить: подписан» у договора. */
export function ActAcceptedButton({
  objectId,
  primary = true,
}: {
  objectId: string;
  /** `false` — главное действие экрана сейчас другое («Отправить клиенту») */
  primary?: boolean;
}) {
  const { t } = useTranslation("projects");
  const [open, setOpen] = useState(false);
  return (
    <>
      <ActionRow>
        <Button
          type={primary ? "primary" : "default"}
          onClick={() => {
            setOpen(true);
          }}
        >
          {t("card.client.actAccepted")}
        </Button>
      </ActionRow>
      {open ? (
        <ActAcceptedDialog
          objectId={objectId}
          onClose={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}

function ActAcceptedDialog({ objectId, onClose }: { objectId: string; onClose: () => void }) {
  const { t } = useTranslation("projects");
  const notify = useNotify();
  const apply = useApplyCard(objectId);
  const today = companyToday();
  const ids = { channel: useId(), person: useId(), date: useId(), note: useId(), file: useId() };
  const [channel, setChannel] = useState<OnBehalfChannel | null>(null);
  const [person, setPerson] = useState("");
  const [occurredOn, setOccurredOn] = useState(today);
  const [note, setNote] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [touched, setTouched] = useState(false);
  const refusal = useStaleRefusal(objectId, t("card.client.failed"));
  const accept = useAcceptEdsProjectAct({
    mutation: {
      onSuccess: (card: ProjectCard) => {
        apply(card);
        notify.success(t("card.client.done.act"));
        onClose();
      },
      onError: refusal.onError,
    },
  });
  const badDate = !occurredOn || occurredOn > today;
  const file = files[0];
  const noBasis = !file && !note.trim();
  const submit = () => {
    if (refusal.refused) return;
    setTouched(true);
    if (!channel || !person.trim() || badDate || noBasis) return;
    refusal.clear();
    const data: ProjectActAcceptedIn = {
      channel,
      counterparty_person: person.trim(),
      occurred_on: occurredOn,
      ...(note.trim() ? { note: note.trim() } : {}),
      ...(file ? { file } : {}),
    };
    accept.mutate({ ref: projectRef(objectId), data });
  };
  const title = t("card.client.dialog.act");
  return (
    <Dialog
      open
      title={title}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t("card.client.cancel")}
        </Button>,
        <Button
          key="submit"
          type="primary"
          disabled={refusal.refused}
          loading={accept.isPending}
          onClick={submit}
        >
          {t("card.client.submit")}
        </Button>,
      ]}
    >
      <form
        className="pf-fp-form"
        aria-label={title}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <OnBehalfFields
          ids={ids}
          channel={channel}
          person={person}
          touched={touched}
          onChannel={setChannel}
          onPerson={setPerson}
        />
        <FormField
          id={ids.date}
          label={t("card.client.date")}
          hint={touched && badDate ? t("card.client.dateInvalid") : undefined}
        >
          <DateField
            id={ids.date}
            aria-required
            allowClear={false}
            max={today}
            status={touched && badDate ? "error" : undefined}
            value={occurredOn}
            onChange={setOccurredOn}
          />
        </FormField>
        <FormField
          id={ids.note}
          label={t("card.client.noteLabel")}
          hint={touched && noBasis ? t("card.client.basisRequired") : undefined}
        >
          <Input.TextArea
            id={ids.note}
            rows={3}
            maxLength={2000}
            status={touched && noBasis ? "error" : undefined}
            value={note}
            onChange={(event) => {
              setNote(event.target.value);
            }}
          />
        </FormField>
        <FormField id={ids.file} label={t("card.client.scan")} hint={t("card.client.scanHint")}>
          <FileField
            id={ids.file}
            value={files}
            onChange={setFiles}
            accept={ACCEPT}
            maxSize={MAX}
            aria-describedby={`${ids.file}-hint`}
          />
        </FormField>
        <ErrorNote message={refusal.failure} />
        {refusal.refused ? <p className="pf-hint">{t("card.delivery.closeAndReload")}</p> : null}
      </form>
    </Dialog>
  );
}
