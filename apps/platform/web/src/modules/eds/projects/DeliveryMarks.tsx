import { App, Button, Input, Select } from "antd";
import { Dialog } from "../../../shared/ui/Dialog";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";

import type {
  ClientReceives as ClientReceivesInfo,
  OnBehalfChannel,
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
import { useApplyCard } from "./useProjectMutations";

/** Подтверждение доставки: изображение, PDF или документ до 20 МБ — как у вложений ERP (`validate_document_upload`). */
const PROOF_ACCEPT = ".pdf,.jpg,.jpeg,.png,.webp,.gif,.doc,.docx,.xls,.xlsx,.csv,.txt";
const PROOF_MAX = 20 * 1024 * 1024;

/**
 * Отметки доставки клиенту (L0-1): «Отправлено, в пути» и «Доставлено» по всему проекту. Какие отметки доступны — решает
 * сервер (`fulfillment.actions`: статус исполнения и право склада). После «Доставлено» клиент принимает поставку в кабинете.
 * Эталоны: Odoo — «Validate» доставки и Proof of Delivery, Business Central — «Posted Sales Shipment» с номером отправления,
 * SAP S/4HANA — «Proof of Delivery».
 */
export function DeliveryActions({
  objectId,
  fulfillment,
  receives,
  primary = null,
}: {
  objectId: string;
  fulfillment: ProjectFulfillment;
  /** SHIP-NEXT-1: отметка, которую ждут сейчас, — главная кнопка; из «Задач» её окно открывается сразу (`?mark=`). */
  primary?: ProjectDeliveryAction | null;
  /** OUT-A2: «Клиент получит» после каждой отметки — решение сервера. */
  receives?: Partial<Record<ProjectDeliveryAction, ClientReceivesInfo | null>> | undefined;
}) {
  const { t } = useTranslation("projects");
  const [params, setParams] = useSearchParams();
  const asked = fulfillment.actions.find((action) => action === params.get("mark")) ?? null;
  const [open, setOpen] = useState<ProjectDeliveryAction | null>(asked);
  useEffect(() => {
    if (params.get("mark") === null) return;
    const next = new URLSearchParams(params);
    next.delete("mark");
    setParams(next, { replace: true });
  }, [params, setParams]);
  if (fulfillment.actions.length === 0 && open === null) return null;
  return (
    <>
      <div className="pf-dec-row">
        {fulfillment.actions.map((action) => (
          <Button
            key={action}
            type={action === primary ? "primary" : "default"}
            onClick={() => {
              setOpen(action);
            }}
          >
            {t(`card.delivery.${action}`)}
          </Button>
        ))}
        {open ? (
          <DeliveryDialog
            objectId={objectId}
            action={open}
            fulfillment={fulfillment}
            receives={receives?.[open]}
            onClose={() => {
              setOpen(null);
            }}
          />
        ) : null}
      </div>
    </>
  );
}

function DeliveryDialog({
  objectId,
  action,
  fulfillment,
  receives,
  onClose,
}: {
  objectId: string;
  action: ProjectDeliveryAction;
  fulfillment: ProjectFulfillment;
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
  const [waybill, setWaybill] = useState(fulfillment.tracking_number ?? "");
  const [files, setFiles] = useState<File[]>([]);
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const describe = useReasonText();
  // Отказ 409 — проект уже в другом состоянии: повторное «Сохранить» даст тот же отказ
  const [refused, setRefused] = useState(false);
  const mark = useMarkEdsProjectDelivery({
    mutation: {
      onSuccess: (card) => {
        apply(card);
        void message.success(t(`card.delivery.done.${action}`));
        onClose();
      },
      onError: (error) => {
        if (error instanceof ApiError && (error.status === 403 || error.status === 409)) {
          setRefused(error.status === 409);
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
        <ErrorNote message={failure} />
        {refused ? <p className="pf-hint">{t("card.delivery.closeAndReload")}</p> : null}
      </form>
    </Dialog>
  );
}
