import { App, Button, Input, Select } from "antd";
import { Dialog } from "../../../shared/ui/Dialog";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { TrackNumbers } from "../../../shared/ui/TrackNumbers";
import { Link, useSearchParams } from "react-router";

import type {
  ClientReceives as ClientReceivesInfo,
  OnBehalfChannel,
  ProjectCard,
  ProjectDeliveryAction,
  ProjectFulfillment,
} from "../../../shared/api/generated/model";
import { useMarkEdsProjectDelivery } from "../../../shared/api/generated/platform-bff";
import { ApiError } from "../../../shared/api/errors";
import { ON_BEHALF_CHANNELS } from "../../../shared/lib/onBehalf";
import { companyDayKey, companyToday } from "../../../shared/lib/dates";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import { DateField } from "../../../shared/ui/DateField";
import { FileField } from "../../../shared/ui/FileField";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { projectRef } from "./api";
import { useReasonText } from "./errors";
import { useApplyCard, useRefreshCard } from "./useProjectMutations";

/** Подтверждение доставки: изображение, PDF или документ до 20 МБ — как у вложений ERP (`validate_document_upload`). */
const PROOF_ACCEPT = ".pdf,.jpg,.jpeg,.png,.webp,.gif,.doc,.docx,.xls,.xlsx,.csv,.txt";
const PROOF_MAX = 20 * 1024 * 1024;

/**
 * Отметки доставки клиенту (L0-1): «Отправлено, в пути» и «Доставлено» по всему проекту. Какие отметки доступны — решает
 * сервер (`fulfillment.actions`: статус исполнения и право склада). После «Доставлено» клиент принимает поставку в кабинете.
 * Эталоны: Odoo — «Validate» доставки и Proof of Delivery, Business Central — «Posted Sales Shipment» с номером отправления,
 * SAP S/4HANA — «Proof of Delivery».
 *
 * Кнопки и окно отдаются порознь: окно стоит у шага на одном месте и переживает смену кнопок — после отказа 409 карточка
 * перечитывается, а причина остаётся перед глазами (SHIP-NEXT-1).
 */
export function useDeliveryMarks(objectId: string, card: ProjectCard) {
  const { t } = useTranslation("projects");
  const [params, setParams] = useSearchParams();
  const fulfillment = card.fulfillment ?? null;
  const actions = fulfillment?.actions ?? [];
  // из «Задач» окно отметки открывается сразу (`?mark=`)
  const asked = actions.find((action) => action === params.get("mark")) ?? null;
  const [open, setOpen] = useState<ProjectDeliveryAction | null>(asked);
  useEffect(() => {
    if (params.get("mark") === null) return;
    const next = new URLSearchParams(params);
    next.delete("mark");
    setParams(next, { replace: true });
  }, [params, setParams]);
  const receives = {
    in_transit: card.client_receives.mark_in_transit ?? null,
    delivered: card.client_receives.mark_delivery ?? null,
  };
  const buttons =
    actions.length > 0 ? (
      <div className="pf-dec-row">
        {actions.map((action) => (
          <Button
            key={action}
            type={action === card.delivery_mark ? "primary" : "default"}
            onClick={() => {
              setOpen(action);
            }}
          >
            {t(`card.delivery.${action}`)}
          </Button>
        ))}
      </div>
    ) : null;
  const dialog =
    open && fulfillment ? (
      <DeliveryDialog
        objectId={objectId}
        action={open}
        fulfillment={fulfillment}
        // уже записанные накладные: отгрузок со склада и самого исполнения
        waybills={[
          ...new Set([...(card.shipment_trackings ?? []), fulfillment.tracking_number]),
        ].filter((value): value is string => Boolean(value))}
        receives={receives[open]}
        onClose={() => {
          setOpen(null);
        }}
      />
    ) : null;
  return { buttons, dialog };
}

function DeliveryDialog({
  objectId,
  action,
  fulfillment,
  waybills,
  receives,
  onClose,
}: {
  objectId: string;
  action: ProjectDeliveryAction;
  fulfillment: ProjectFulfillment;
  waybills: string[];
  receives?: ClientReceivesInfo | null | undefined;
  onClose: () => void;
}) {
  const { t } = useTranslation("projects");
  const { message } = App.useApp();
  const apply = useApplyCard(objectId);
  const today = companyToday();
  // Доставка не раньше отправки: та же проверка, что у сервера.
  const shippedOn =
    action === "delivered" && fulfillment.shipped_at
      ? (companyDayKey(fulfillment.shipped_at) ?? undefined)
      : undefined;
  const { t: tUi } = useTranslation("ui");
  const ids = { date: useId(), waybill: useId(), file: useId(), channel: useId() };
  const [channel, setChannel] = useState<OnBehalfChannel | undefined>(undefined);
  const [onDate, setOnDate] = useState(today);
  const [waybill, setWaybill] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const describe = useReasonText();
  // Отказ 409 — проект уже в другом состоянии: повторное «Сохранить» даст тот же отказ
  const [refused, setRefused] = useState(false);
  const [openTarget, setOpenTarget] = useState<string | null>(null);
  const refresh = useRefreshCard(objectId);
  const mark = useMarkEdsProjectDelivery({
    mutation: {
      onSuccess: (card) => {
        apply(card);
        void message.success(t(`card.delivery.done.${action}`));
        onClose();
      },
      onError: (error) => {
        if (error instanceof ApiError && (error.status === 403 || error.status === 409)) {
          if (error.status === 409) {
            // состояние уже другое: карточка под окном перечитывается и показывает его
            setRefused(true);
            setOpenTarget(error.next?.target ?? null);
            refresh();
          }
          void describe(error, false).then(setFailure);
          return;
        }
        setFailure(error instanceof ApiError ? error.message : t("card.delivery.failed"));
      },
    },
  });
  const badDate = !onDate || onDate > today || (shippedOn !== undefined && onDate < shippedOn);
  const file = files[0];
  const submit = () => {
    if (refused) return;
    setTouched(true);
    if (badDate) return;
    setFailure(null);
    mark.mutate({
      ref: projectRef(objectId),
      data: {
        action,
        on_date: onDate,
        ...(waybill.trim() ? { waybill: waybill.trim() } : {}),
        ...(channel ? { channel } : {}),
        ...(action === "delivered" && file ? { file } : {}),
      },
    });
  };
  const title = t(`card.delivery.dialog.${action}`);
  return (
    <Dialog
      open
      title={title}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t("card.delivery.dialog.cancel")}
        </Button>,
        <Button
          key="submit"
          type="primary"
          disabled={refused}
          loading={mark.isPending}
          onClick={submit}
        >
          {t("card.delivery.dialog.submit")}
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
        <FormField
          id={ids.date}
          label={t(`card.delivery.dialog.date.${action}`)}
          hint={touched && badDate ? t("card.delivery.dialog.dateInvalid") : undefined}
        >
          <DateField
            id={ids.date}
            aria-required
            allowClear={false}
            min={shippedOn}
            max={today}
            status={touched && badDate ? "error" : undefined}
            value={onDate}
            onChange={setOnDate}
          />
        </FormField>
        {/* Накладную спрашиваем, только пока её нет: отметка записанную не переписывает */}
        {waybills.length > 0 ? (
          <p className="pf-hint" data-testid="project-mark-waybills">
            {t("card.delivery.dialog.waybillKnown")} <TrackNumbers values={waybills} />
          </p>
        ) : (
          <FormField
            id={ids.waybill}
            label={t("card.delivery.dialog.waybill")}
            hint={t("card.delivery.dialog.waybillHint")}
          >
            <Input
              id={ids.waybill}
              maxLength={128}
              value={waybill}
              aria-describedby={`${ids.waybill}-hint`}
              onChange={(event) => {
                setWaybill(event.target.value);
              }}
            />
          </FormField>
        )}
        <FormField
          id={ids.channel}
          label={t("card.delivery.dialog.channel")}
          hint={t("card.delivery.dialog.channelHint")}
        >
          <Select
            id={ids.channel}
            allowClear
            placeholder={tUi("onBehalf.channelPlaceholder")}
            value={channel}
            onChange={setChannel}
            options={ON_BEHALF_CHANNELS.map((value) => ({
              value,
              label: tUi(`onBehalf.channel.${value}`),
            }))}
            style={{ width: "100%" }}
            aria-describedby={`${ids.channel}-hint`}
          />
        </FormField>
        {action === "delivered" ? (
          <FormField
            id={ids.file}
            label={t("card.delivery.dialog.file")}
            hint={t("card.delivery.dialog.fileHint")}
          >
            <FileField
              id={ids.file}
              value={files}
              onChange={setFiles}
              accept={PROOF_ACCEPT}
              maxSize={PROOF_MAX}
              aria-describedby={`${ids.file}-hint`}
            />
          </FormField>
        ) : null}
        <ClientReceives info={receives} />
        <ErrorNote message={failure}>
          {openTarget ? (
            <Link className="pf-focusable" to={openTarget} onClick={onClose}>
              {t("card.delivery.openNext")}
            </Link>
          ) : null}
        </ErrorNote>
        {refused ? <p className="pf-hint">{t("card.delivery.closeAndReload")}</p> : null}
      </form>
    </Dialog>
  );
}
