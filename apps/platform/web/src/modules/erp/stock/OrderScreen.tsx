import { Alert, Button, Card, Flex, Skeleton } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { PanelPortal } from "../../../app/shell/PanelSlot";
import { canSee } from "../../../app/access";
import { doersSentence, whoSentence } from "../../../features/capabilities/holders";
import { useAuth } from "../../../app/auth/useAuth";
import { ADMIN_MAIL_PATH } from "../../eds/mail/mailModel";
import { ApiError } from "../../../shared/api/errors";
import type { SupplierOrderDetail, SupplierOrderMail } from "../../../shared/api/generated/model";
import { useGetSupplierOrder } from "../../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { QueryState } from "../../../shared/ui/FormParts";
import { DataTable, type DataColumn } from "../../../shared/ui/DataTable/DataTable";
import { RecordHistory, type RecordHistoryEntry } from "../../../shared/ui/RecordHistory";
import { MailFact } from "../../../shared/ui/MailFact";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { OrderPriceRequests } from "../calc/PriceRequests";
import { useStateLabels, withUnit } from "./api";
import { ReceiptTable } from "./ReceiptLines";
import { OrderStatusTag } from "./OrdersTab";
import { OrderPartnerLinks } from "./PartnerLinks";
import {
  CancelModal,
  ConfirmModal,
  ShipModal,
  EditModal,
  PriceRequestModal,
  ReceiveModal,
  RescheduleModal,
  SendModal,
} from "./OrderModals";
import { MoneyText } from "../../../shared/ui/MoneyText";
import { ItemRefCell } from "../../ItemRefCell";
import { PersonRefCell } from "../../PersonRefCell";
import { PageFrame } from "../../../shared/ui/PageFrame";

import "../calc/calc.css";
import "./stock.css";
import { RefButton, RefLink } from "../../../features/capabilities/RefLink";

type Dialog =
  "send" | "price" | "confirm" | "ship" | "receive" | "cancel" | "edit" | "reschedule" | null;

/** СНАБ-1: запись «Отправлен партнёру» не врёт, пока письмо в очереди или не ушло (итог письма — `order.mail`). */
function logKey(kind: string, order: SupplierOrderDetail): string {
  if (kind !== "sent") return kind;
  if (order.mail?.state === "failed") return "sentMailFailed";
  if (order.mail?.state === "queued") return "sentMailQueued";
  return kind;
}

/** Журнал заказа в общем виде «Истории» (ЕД-7): одно место, где перечислены события заказа. */
function OrderLog({ order }: { order: SupplierOrderDetail }) {
  const { t } = useTranslation("stock");
  const entries: RecordHistoryEntry[] = order.log.map((entry) => ({
    at: entry.at,
    by: entry.by?.name ?? null,
    action: t(`order.log.${logKey(entry.kind, order)}`),
    // «Заказ создан» несёт название поставщика, которое уже стоит в шапке: повтор не выводим.
    comment:
      entry.kind === "created" && entry.detail === order.supplier?.name ? null : entry.detail,
  }));
  return <RecordHistory entries={entries} label={t("order.log.label")} timeStyle="activity" />;
}

/** Цена поставщика, из которой создана строка (ADR-0021 п. 6): базис поставки и срок цены. */
function OfferNote({
  offer,
}: {
  offer: NonNullable<SupplierOrderDetail["lines"][number]["offer"]>;
}) {
  const { t } = useTranslation("stock");
  const { date } = useFormat();
  const parts = [
    offer.incoterms ? t("order.offer.incoterms", { terms: offer.incoterms }) : null,
    offer.valid_until
      ? t(offer.expired ? "order.offer.expired" : "order.offer.validUntil", {
          date: date(offer.valid_until),
        })
      : null,
  ].filter(Boolean);
  if (parts.length === 0) return null;
  return <div className="pf-hint">{t("order.offer.label", { text: parts.join(" · ") })}</div>;
}

/** WAY-3: принятый товар проекта лежит в резерве — пора отгружать; кто отгружает и где это сделать. */
function ReadyToShip({ order }: { order: SupplierOrderDetail }) {
  const { t } = useTranslation("stock");
  const { t: tCap } = useTranslation("capabilities");
  return (order.ready_to_ship ?? []).map((item) => (
    <Alert
      key={item.number}
      type="info"
      showIcon
      data-testid="order-ready-to-ship"
      message={t(`order.readyToShip.title.${item.wait}`)}
      description={
        <Flex vertical gap="small" align="flex-start">
          <span>
            {item.part
              ? t(`order.readyToShip.${item.wait}Part`, {
                  number: item.number,
                  part: t(`order.readyToShip.${item.part.unit ? "partQty" : "partLines"}`, {
                    ...item.part,
                  }),
                })
              : t(`order.readyToShip.${item.wait}`, { number: item.number })}
          </span>
          {item.wait === "quote" ? (
            <RefButton path={item.path}>
              {t("order.readyToShip.request", { number: item.number })}
            </RefButton>
          ) : item.wait !== "shipment" ? (
            <>
              <span>
                {doersSentence(
                  tCap,
                  item.who,
                  item.wait === "contract"
                    ? "stock:order.readyToShip.signedBy"
                    : "stock:order.readyToShip.invoicedBy",
                )}
              </span>
              <RefButton path={item.path}>
                {t("order.readyToShip.project", { number: item.number })}
              </RefButton>
            </>
          ) : item.can_ship ? (
            <LinkButton size="small" to={item.path}>
              {t("order.readyToShip.link", { number: item.number })}
            </LinkButton>
          ) : item.who.length > 0 ? (
            <span>{whoSentence(tCap, item.who)}</span>
          ) : null}
        </Flex>
      }
    />
  ));
}

function Lines({ order }: { order: SupplierOrderDetail }) {
  const { t } = useTranslation("stock");
  const { qty } = useFormat();
  const priced = order.lines.some((l) => l.unit_price !== null);
  type Line = SupplierOrderDetail["lines"][number];
  const columns: DataColumn<Line>[] = [
    {
      id: "position",
      header: t("order.lines.position"),
      width: null,
      wrap: true,
      cell: (l) => (
        <>
          <ItemRefCell item={l.item} name={l.name} />
          {l.offer ? <OfferNote offer={l.offer} /> : null}
        </>
      ),
    },
    {
      id: "request",
      header: t("order.lines.request"),
      width: 132,
      // при нехватке ширины (окно поверх карточки) заявка встаёт под позицией
      priority: 2,
      fold: true,
      cell: (l) =>
        l.request ? (
          <RefLink path={l.request.path}>{l.request.number}</RefLink>
        ) : (
          <span className="pf-hint">—</span>
        ),
    },
    {
      id: "quantity",
      header: t("order.lines.quantity"),
      width: 96,
      numeric: true,
      // уступает последним: цена и сумма с двенадцатью знаками должны помещаться целиком и при открытом боковом окне
      priority: 1,
      fold: true,
      cell: (l) => withUnit(qty(l.quantity), l.unit),
    },
    {
      id: "received",
      header: t("order.lines.received"),
      width: 96,
      numeric: true,
      // при открытом боковом окне место нужно суммам: «Принято» уходит под название с подписью
      priority: 3,
      fold: true,
      cell: (l) => withUnit(qty(l.received_quantity), l.unit),
    },
    ...(priced
      ? [
          {
            id: "price",
            header: t("order.lines.price"),
            width: 176,
            numeric: true,
            cell: (l: Line) => (
              <>
                <MoneyText value={l.unit_price} currency={order.currency} />
                {l.price_from_calc ? (
                  <div className="pf-hint">{t("order.lines.priceFromCalc")}</div>
                ) : null}
              </>
            ),
          },
          {
            id: "total",
            header: t("order.lines.total"),
            width: 192,
            numeric: true,
            cell: (l: Line) => <MoneyText value={l.line_total} currency={order.currency} />,
          },
        ]
      : []),
  ];
  return (
    <DataTable<Line>
      tableId="erp.stock.orderLines"
      caption={t("order.lines.caption", { number: order.number })}
      scrollLabel={t("order.lines.scroll")}
      flexMin={200}
      rows={order.lines}
      rowKey={(l) => l.id}
      columns={columns}
      toolsTarget={null}
      cards
      {...(order.total
        ? {
            totals: {
              label: t("order.lines.totals"),
              cells: {
                total: <MoneyText value={order.total} currency={order.currency} strong />,
              },
            },
          }
        : {})}
    />
  );
}

function Receipts({ order }: { order: SupplierOrderDetail }) {
  const { t } = useTranslation("stock");
  if (order.receipts.length === 0)
    return <p className="pf-hint pf-calc-empty">{t("order.receipts.empty")}</p>;
  return (
    <ReceiptTable
      tableId="erp.stock.orderReceipts"
      caption={t("order.receipts.label")}
      scrollLabel={t("order.receipts.scroll")}
      receipts={order.receipts}
      unitOf={(l) => order.lines.find((x) => x.id === l.order_line_id)?.unit}
    />
  );
}

/** Итог письма партнёру словами (0.10, FR-12); причина — из общего словаря журнала почты (`integrations:mail.reason`). */
function useMailText() {
  const { t, i18n } = useTranslation(["stock", "integrations"]);
  return (mail: SupplierOrderMail): string => {
    if (mail.state === "queued") return t("stock:order.mail.queued");
    if (mail.state === "sent") return t("stock:order.mail.sent");
    // «почта не настроена» названа в плашке над таблицей: в строке — только итог
    if (mail.reason === "smtp_not_configured") return t("stock:order.mail.failedUnknown");
    const key = `mail.reason.${mail.reason ?? ""}`;
    return mail.reason && i18n.exists(key, { ns: "integrations" })
      ? t("stock:order.mail.failed", { reason: t(`integrations:${key}`) })
      : t("stock:order.mail.failedUnknown");
  };
}

function Content({ order }: { order: SupplierOrderDetail }) {
  const { t } = useTranslation("stock");
  const mailText = useMailText();
  const { me } = useAuth();
  const { date, activity } = useFormat();
  const [dialog, setDialog] = useState<Dialog>(null);
  const close = () => {
    setDialog(null);
  };
  const a = order.actions;
  // ORDER-DATE-1: у просроченного заказа кнопка стоит в плашке, иначе — в шапке; только по списку действий сервера
  const overdue = Boolean(order.overdue && order.days_overdue);
  const reschedule = a.reschedule ? (
    <Button
      onClick={() => {
        setDialog("reschedule");
      }}
    >
      {t("order.action.reschedule")}
    </Button>
  ) : null;
  const primary = a.send
    ? ("send" as const)
    : a.resend
      ? // письмо не ушло: «Отправить повторно» стоит выше «Партнёр подтвердил» (Б-5)
        ("resend" as const)
      : a.request_price
        ? ("price" as const)
        : a.confirm
          ? ("confirm" as const)
          : a.receive
            ? ("receive" as const)
            : // Черновик «Поставщик не выбран» (автозаказ принятого КП): сначала поставщик
              a.edit && !order.supplier
              ? ("setSupplier" as const)
              : // Черновик с ценами, но без даты: главное действие — указать дату (Б-4), а не искать «Изменить»
                a.edit && order.send_missing?.date
                ? ("setDate" as const)
                : null;
  return (
    <PageFrame layout="object">
      <div className="pf-calc pf-stock pf-overlay-aware">
        <PageHeader
          title={t("order.title", { number: order.number })}
          subtitle={[
            order.supplier?.name ?? t("order.noSupplier"),
            order.requests.map((r) => r.number).join(", "),
          ]
            .filter(Boolean)
            .join(" · ")}
          extra={
            <div className="pf-calc-row">
              <OrderStatusTag status={order.status} mailState={order.mail_state} />
              {primary ? (
                <Button
                  type="primary"
                  onClick={() => {
                    setDialog(
                      primary === "setDate" || primary === "setSupplier"
                        ? "edit"
                        : primary === "resend"
                          ? "send"
                          : primary,
                    );
                  }}
                >
                  {t(`order.action.${primary}`)}
                </Button>
              ) : null}
              {primary === "resend" && a.confirm ? (
                <Button
                  onClick={() => {
                    setDialog("confirm");
                  }}
                >
                  {t("order.action.confirm")}
                </Button>
              ) : null}
              {a.ship ? (
                <Button
                  onClick={() => {
                    setDialog("ship");
                  }}
                >
                  {t("order.action.ship")}
                </Button>
              ) : null}
              {overdue ? null : reschedule}
              {a.edit && primary !== "setDate" && primary !== "setSupplier" ? (
                <Button
                  onClick={() => {
                    setDialog("edit");
                  }}
                >
                  {t("order.action.edit")}
                </Button>
              ) : null}
              {a.cancel ? (
                <Button
                  danger
                  onClick={() => {
                    setDialog("cancel");
                  }}
                >
                  {t("order.action.cancel")}
                </Button>
              ) : null}
              <LinkButton to="/erp/stock?view=orders">{t("order.back")}</LinkButton>
            </div>
          }
        />
        {overdue ? (
          <Alert
            type="error"
            showIcon
            message={
              <Flex wrap gap="small" justify="space-between" align="center">
                <span>
                  {t(a.reschedule ? "order.overdueBanner" : "order.overdueBannerPlain", {
                    date: order.expected_date ? date(order.expected_date) : "",
                    count: order.days_overdue ?? 0,
                  })}
                </span>
                {reschedule}
              </Flex>
            }
          />
        ) : null}
        {order.send_missing ? (
          // СЦ-10: без цены и даты заказ партнёру не уходит — карточка говорит, чего не хватает.
          <Alert
            type="info"
            showIcon
            message={[
              order.send_missing.prices > 0
                ? t("order.missing.prices", { count: order.send_missing.prices })
                : null,
              order.send_missing.date ? t("order.missing.date") : null,
            ]
              .filter(Boolean)
              .join(" · ")}
            description={[
              order.price_request
                ? order.price_request.answered_at
                  ? t("order.price.state.answered", {
                      date: activity(order.price_request.answered_at),
                    })
                  : order.price_request.status === "failed"
                    ? null // причину и действие показывает строка ниже, дважды не пишем
                    : t("order.price.state.sent", {
                        date: activity(order.price_request.requested_at),
                      })
                : null,
              order.actions.edit
                ? primary === "setSupplier"
                  ? // без поставщика дверь к дате и цене одна — окно главной кнопки; подсказка называет её
                    t("order.missing.hintSupplier", { action: t("order.action.setSupplier") })
                  : t(
                      // подсказка называет только то, чего правда не хватает: цену, дату или и то и другое
                      order.send_missing.prices === 0
                        ? "order.missing.hintDate"
                        : order.send_missing.date
                          ? "order.missing.hint"
                          : "order.missing.hintPrices",
                    )
                : null,
            ]
              .filter(Boolean)
              .join(" ")}
          />
        ) : null}
        {order.status === "draft" &&
        order.price_request?.status === "failed" &&
        !order.price_request.answered_at ? (
          <Alert
            type="error"
            showIcon
            role="alert"
            message={
              <MailFact
                subject={t("order.price.letter")}
                state="failed"
                reason={order.price_request.reason}
              />
            }
            className="pf-stock-mailbanner"
          />
        ) : null}
        {order.price_request ? (
          // ПАРТНЁР-ЗА-1: запрос из черновика может не принадлежать сделке — ответ партнёра вносится здесь
          <OrderPriceRequests
            number={order.number}
            canAnswer={canSee(me, { resource: "erp.stock", level: "full" })}
          />
        ) : null}
        {order.status === "sent" && order.mail?.state === "failed" ? (
          // СНАБ-1: одна строка по настоящей причине; «Отправьте повторно» — только при сбое отправки
          order.mail.reason === "smtp_not_configured" ? (
            <Alert
              type="error"
              showIcon
              role="alert"
              message={t("order.mailBanner.notConfigured")}
              // ссылку видит только тот, кому открывается страница почты (как на экранах почты)
              action={
                canSee(me, { resource: "admin.system" }) ? (
                  <Link to={ADMIN_MAIL_PATH}>{t("order.mailBanner.openSettings")}</Link>
                ) : undefined
              }
              className="pf-stock-mailbanner"
            />
          ) : (
            <Alert type="error" showIcon role="alert" message={t("order.mailBanner.failed")} />
          )
        ) : null}
        <ReadyToShip order={order} />
        {order.status === "cancelled" ? (
          <Alert
            type="info"
            showIcon
            message={
              order.cancel_reason
                ? t("order.cancelledBanner", { reason: order.cancel_reason })
                : t("order.cancelledPlain")
            }
          />
        ) : null}
        <Card
          size="small"
          title={<h2 className="pf-calc-title">{t("order.linesTitle")}</h2>}
          styles={{ body: { padding: 0 } }}
        >
          <Lines order={order} />
        </Card>
        {order.status !== "draft" ? (
          <OrderPartnerLinks
            number={order.number}
            onResend={
              a.resend
                ? () => {
                    setDialog("send");
                  }
                : undefined
            }
          />
        ) : null}
        <Card
          size="small"
          title={<h2 className="pf-calc-title">{t("order.receiptsTitle")}</h2>}
          styles={{ body: { padding: 0 } }}
        >
          <Receipts order={order} />
        </Card>
        <PanelPortal tab="facts">
          <div className="pf-calc-task">
            <DefinitionList
              items={[
                { label: t("order.email"), value: order.supplier?.email },
                {
                  label: t("order.expected"),
                  value: order.expected_date ? date(order.expected_date) : null,
                },
                {
                  // «Отправлен» — только когда письмо ушло; в очереди или не ушло — «Оформлен» (СНАБ-1)
                  label: t(
                    order.mail?.state === "failed" || order.mail?.state === "queued"
                      ? "order.placed"
                      : "order.sent",
                  ),
                  // адрес рядом с «Оформлен» читался как «отправлено на адрес»: он остаётся в строке «Почта партнёра»
                  value: order.sent_at
                    ? `${activity(order.sent_at)}${
                        order.sent_to &&
                        order.mail?.state !== "failed" &&
                        order.mail?.state !== "queued"
                          ? ` · ${order.sent_to}`
                          : ""
                      }`
                    : null,
                },
                // 0.10 (FR-12): итог письма приходит от почтового сервиса — «отправлено» только после него.
                {
                  label: t("order.mail.label"),
                  value: order.handed_manually ? (
                    <span className="pf-stock-multiline">
                      {order.handed_note
                        ? `${t("order.mail.manual")} · ${order.handed_note}`
                        : t("order.mail.manual")}
                    </span>
                  ) : order.mail ? (
                    mailText(order.mail)
                  ) : null,
                },
                {
                  label: t("order.confirmed"),
                  value: order.confirmed_at ? (
                    <span className="pf-stock-multiline">
                      {[
                        [
                          order.confirm_occurred_on
                            ? date(order.confirm_occurred_on)
                            : activity(order.confirmed_at),
                          order.confirm_source ? t(`order.source.${order.confirm_source}`) : null,
                          order.confirm_person
                            ? t("order.attr.told", { person: order.confirm_person })
                            : null,
                          order.confirmed_by
                            ? t("order.by", { name: order.confirmed_by.name })
                            : null,
                        ]
                          .filter(Boolean)
                          .join(" · "),
                        order.confirm_comment
                          ? t("order.attr.commentLine", { text: order.confirm_comment })
                          : null,
                      ]
                        .filter(Boolean)
                        .join("\n")}
                    </span>
                  ) : null,
                },
                {
                  label: t("order.shipped"),
                  value:
                    order.shipments.length > 0 ? (
                      <span className="pf-stock-multiline">
                        {order.shipments
                          .map((n) =>
                            [
                              [
                                n.supplier_doc,
                                n.shipped_on ? date(n.shipped_on) : activity(n.at),
                                t(`order.source.${n.source}`),
                                [
                                  n.source_person
                                    ? t("order.attr.told", { person: n.source_person })
                                    : null,
                                  n.occurred_on ? date(n.occurred_on) : null,
                                ]
                                  .filter(Boolean)
                                  .join(", "),
                                n.recorded_by ? t("order.by", { name: n.recorded_by.name }) : null,
                              ]
                                .filter(Boolean)
                                .join(" · "),
                              n.comment ? t("order.attr.commentLine", { text: n.comment }) : null,
                            ]
                              .filter(Boolean)
                              .join("\n"),
                          )
                          .join("\n")}
                      </span>
                    ) : null,
                },
                {
                  label: t("order.receivedAt"),
                  value: order.received_at ? activity(order.received_at) : null,
                },
                {
                  label: t("order.createdBy"),
                  value: order.created_by ? <PersonRefCell person={order.created_by} /> : null,
                },
                {
                  label: t("order.partnerNote"),
                  value: order.partner_note ? (
                    <span className="pf-stock-multiline">{order.partner_note}</span>
                  ) : null,
                },
                { label: t("order.note"), value: order.note },
              ]}
            />
          </div>
        </PanelPortal>
        {order.log.length > 0 ? (
          <PanelPortal tab="history">
            <div className="pf-calc-task">
              <OrderLog order={order} />
            </div>
          </PanelPortal>
        ) : null}
        {dialog === "send" ? <SendModal order={order} onClose={close} /> : null}
        {dialog === "price" ? <PriceRequestModal order={order} onClose={close} /> : null}
        {dialog === "confirm" ? <ConfirmModal order={order} onClose={close} /> : null}
        {dialog === "ship" ? <ShipModal order={order} onClose={close} /> : null}
        {dialog === "cancel" ? <CancelModal order={order} onClose={close} /> : null}
        {dialog === "edit" ? <EditModal order={order} onClose={close} /> : null}
        {dialog === "reschedule" ? <RescheduleModal order={order} onClose={close} /> : null}
        {dialog === "receive" ? <ReceiveModal number={order.number} onClose={close} /> : null}
      </div>
    </PageFrame>
  );
}

/**
 * Расчёт · Склад · карточка заказа поставщику «ЗП-…» (SPEC-v3 §7.4): реквизиты, состав с приёмкой, приёмки, журнал; главная
 * кнопка по статусу — «Отправить поставщику» → «Поставщик подтвердил» → «Принять товар», у каждой блок «Что произойдёт».
 */
export function OrderScreen({ number }: { number: string }) {
  const { t } = useTranslation("stock");
  const query = useGetSupplierOrder(encodeURIComponent(number));
  const labels = useStateLabels();
  useDocumentTitle(t("order.title", { number }));
  const error = query.error;
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState
        title={t("order.notFound.title")}
        text={t("order.notFound.text")}
        action={<LinkButton to="/erp/stock?view=orders">{t("order.notFound.action")}</LinkButton>}
      />
    );
  }
  if (query.isPending) {
    return (
      <div className="pf-calc">
        <Skeleton active paragraph={{ rows: 8 }} />
      </div>
    );
  }
  return (
    <QueryState query={query} labels={labels}>
      {/* key: открытые окна и черновики одного заказа не переживают переход на другой */}
      {(order) => <Content key={order.number} order={order} />}
    </QueryState>
  );
}
