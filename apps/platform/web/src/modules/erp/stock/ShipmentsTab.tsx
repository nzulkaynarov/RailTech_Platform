import { doersSentence } from "../../../features/capabilities/holders";
import { DisabledReason } from "../../../shared/ui/DisabledReason";
import { ApiError } from "../../../shared/api/errors";
import { WhoCan } from "../../../features/capabilities/WhoCan";
import { App, Button, Card, Flex, Input, InputNumber } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { TrackNumbers } from "../../../shared/ui/TrackNumbers";
import { useSearchParams } from "react-router";

import type { StockReservation, StockShipment } from "../../../shared/api/generated/model";
import {
  useListStockReservations,
  useListStockShipments,
  useShipFromStock,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { DataTable, type DataColumn } from "../../../shared/ui/DataTable/DataTable";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { ScopedEmptyState } from "../../../shared/ui/ScopedEmptyState";
import { ErrorNote, FormField, QueryState } from "../../../shared/ui/FormParts";
import { clean, useErrorText, useRefreshStock, useStateLabels } from "./api";
import { FormColumns } from "../../../shared/ui/PageFrame";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import { ShipUnits } from "./Tracking";
import { ItemRefCell } from "../../ItemRefCell";
import { PersonRefCell } from "../../PersonRefCell";
import { RefButton, RefLink } from "../../../features/capabilities/RefLink";

/** Серийные или партии строки отгрузки: « · SN-1, SN-2» или « · L-7 ×3». */
function unitsText(units: readonly { number: string; quantity: number }[]): string {
  if (units.length === 0) return "";
  return ` · ${units.map((u) => (u.quantity > 1 ? `${u.number} ×${String(u.quantity)}` : u.number)).join(", ")}`;
}

function NewShipment({ manage }: { manage: boolean }) {
  const { t } = useTranslation("stock");
  const { qty } = useFormat();
  const { message } = App.useApp();
  const refresh = useRefreshStock();
  const errorText = useErrorText();
  // «Мои задачи» открывают отгрузку с `?request=ПР-…` (СЦ-9): проект уже найден, остаётся нажать «Отгрузить».
  const [params] = useSearchParams();
  const fromUrl = params.get("request")?.trim().slice(0, 40) ?? "";
  const [input, setInput] = useState(fromUrl);
  const [request, setRequest] = useState<string | null>(fromUrl === "" ? null : fromUrl);
  const [quantities, setQuantities] = useState<Record<string, number>>({});
  // Серийные и партии по резерву (ADR-0021): единица → сколько из неё.
  const [units, setUnits] = useState<Record<string, Record<string, number>>>({});
  const [tracking, setTracking] = useState("");
  const [carrier, setCarrier] = useState("");
  const [error, setError] = useState<string | null>(null);
  const reservations = useListStockReservations(request ? { request } : undefined, {
    query: { enabled: request !== null },
  });
  const ship = useShipFromStock({
    mutation: {
      onSuccess: (shipment) => {
        setError(null);
        refresh();
        setQuantities({});
        setUnits({});
        setTracking("");
        setCarrier("");
        void message.success(t("shipments.done", { number: shipment.number }));
      },
      onError: (e) => {
        setError(errorText(e));
        // 409 — состояние уже другое (договор отменён, счёта нет): блок перечитывается и называет причину
        if (e instanceof ApiError && e.status === 409) refresh();
      },
    },
  });
  const labels = useStateLabels();
  const rows: StockReservation[] = reservations.data?.items ?? [];
  const blocked = reservations.data?.ship_blocked ?? null;
  const qtyOf = (r: StockReservation) => quantities[r.id] ?? r.remaining;
  const picked = rows.filter((r) => qtyOf(r) > 0);
  const chosenOf = (r: StockReservation) =>
    Object.values(units[r.id] ?? {}).reduce((sum, n) => sum + n, 0);
  const unpicked = picked.find((r) => r.tracking !== "none" && chosenOf(r) !== qtyOf(r));
  return (
    <Card size="small" title={<h2 className="pf-calc-title">{t("shipments.newTitle")}</h2>}>
      <div className="pf-calc-stack">
        <Input.Search
          aria-label={t("shipments.request")}
          placeholder={t("shipments.requestPlaceholder")}
          enterButton={t("shipments.find")}
          value={input}
          maxLength={40}
          onChange={(event) => {
            setInput(event.target.value);
          }}
          onSearch={(value) => {
            const number = value.trim();
            setError(null);
            setQuantities({});
            setRequest(number === "" ? null : number);
          }}
        />
        {request === null ? (
          <p className="pf-hint">{t("shipments.hint")}</p>
        ) : (
          <QueryState query={reservations} labels={labels} level={3}>
            {() =>
              rows.length === 0 ? (
                <EmptyState
                  title={t("shipments.noReservations.title")}
                  text={t("shipments.noReservations.text", { request })}
                />
              ) : (
                <>
                  <ul className="pf-fp-lines pf-fp-lines--one">
                    {rows.map((r) => (
                      <li key={r.id}>
                        <div>
                          <ItemRefCell item={r.item} name={r.product_name} />
                          <div className="pf-hint">
                            {t("shipments.reserved", {
                              remaining: qty(r.remaining),
                              total: qty(r.quantity),
                            })}
                          </div>
                        </div>
                        {blocked ? null : (
                          <FormField id={`pf-ship-qty-${r.id}`} label={t("shipments.submit")}>
                            <InputNumber
                              id={`pf-ship-qty-${r.id}`}
                              min={0}
                              max={r.remaining}
                              value={qtyOf(r)}
                              disabled={!manage}
                              aria-label={t("shipments.quantityLabel", { name: r.product_name })}
                              onChange={(value) => {
                                setQuantities((prev) => ({ ...prev, [r.id]: value ?? 0 }));
                              }}
                            />
                          </FormField>
                        )}
                        {r.tracking !== "none" && manage && !blocked && qtyOf(r) > 0 ? (
                          <ShipUnits
                            name={r.product_name}
                            units={r.units}
                            quantity={qtyOf(r)}
                            picked={units[r.id] ?? {}}
                            onChange={(next) => {
                              setUnits((prev) => ({ ...prev, [r.id]: next }));
                            }}
                          />
                        ) : null}
                      </li>
                    ))}
                  </ul>
                  {blocked ? null : (
                    <FormColumns>
                      <label className="pf-calc-crew-field">
                        <span className="pf-hint">{t("shipments.tracking")}</span>
                        <Input
                          value={tracking}
                          maxLength={128}
                          onChange={(event) => {
                            setTracking(event.target.value);
                          }}
                        />
                      </label>
                      <label className="pf-calc-crew-field">
                        <span className="pf-hint">{t("shipments.carrier")}</span>
                        <Input
                          value={carrier}
                          maxLength={128}
                          onChange={(event) => {
                            setCarrier(event.target.value);
                          }}
                        />
                      </label>
                    </FormColumns>
                  )}
                  <ErrorNote message={error} />
                  {blocked ? (
                    <div className="pf-calc-stack" data-testid="ship-blocked">
                      <DisabledReason id="pf-ship-blocked">
                        {`${t(blocked.reason === "contract" ? "shipments.contractNeeded" : "shipments.invoiceNeeded")} ${doersSentence(
                          t,
                          blocked.who_can,
                          blocked.reason === "contract"
                            ? "shipments.signedBy"
                            : "shipments.invoicedBy",
                        )}`}
                      </DisabledReason>
                      {blocked.project ? (
                        <RefButton
                          type="link"
                          path={`/eds/projects/${encodeURIComponent(blocked.project)}`}
                        >
                          {t("shipments.toContract", { number: blocked.project })}
                        </RefButton>
                      ) : null}
                    </div>
                  ) : manage ? (
                    <>
                      <ClientReceives whenShipped info={reservations.data?.client_receives} />
                      <DisabledReason id="pf-ship-why">
                        {picked.length === 0 ? t("shipments.reason") : null}
                      </DisabledReason>
                      <div>
                        <Button
                          type="primary"
                          loading={ship.isPending}
                          aria-describedby={picked.length === 0 ? "pf-ship-why" : undefined}
                          disabled={picked.length === 0}
                          onClick={() => {
                            if (unpicked) {
                              setError(t("trace.problem.units", { name: unpicked.product_name }));
                              return;
                            }
                            ship.mutate({
                              data: {
                                request,
                                lines: picked.map((r) => ({
                                  reservation_id: r.id,
                                  quantity: qtyOf(r),
                                  ...(r.tracking !== "none"
                                    ? {
                                        units: Object.entries(units[r.id] ?? {})
                                          .filter(([, n]) => n > 0)
                                          .map(([unit_id, quantity]) => ({ unit_id, quantity })),
                                      }
                                    : {}),
                                })),
                                ...(clean(tracking) ? { tracking: clean(tracking) } : {}),
                                ...(clean(carrier) ? { carrier: clean(carrier) } : {}),
                              },
                            });
                          }}
                        >
                          {t("shipments.submit")}
                        </Button>
                      </div>
                    </>
                  ) : (
                    <p className="pf-hint">
                      {t("shipments.readOnly")} <WhoCan resource="erp.stock" />
                    </p>
                  )}
                </>
              )
            }
          </QueryState>
        )}
      </div>
    </Card>
  );
}

/** Отгрузки таблицей: строка на позицию; накладная, проект, трек и «когда» — один раз на отгрузку. */
function Rows({ items }: { items: readonly StockShipment[] }) {
  const { t } = useTranslation("stock");
  const { activity, qty } = useFormat();
  type Row = { key: string; shipment: StockShipment; line: StockShipment["lines"][number] };
  const rows: Row[] = items.flatMap((shipment) =>
    shipment.lines.map((line, index) => ({
      key: `${shipment.id}:${String(index)}`,
      shipment,
      line,
    })),
  );
  const columns: DataColumn<Row>[] = [
    {
      id: "number",
      header: t("shipments.columns.number"),
      width: 160,
      group: true,
      cellClassName: "pf-num",
      cell: ({ shipment }) => shipment.number,
    },
    {
      id: "request",
      header: t("shipments.columns.request"),
      width: 160,
      group: true,
      cell: ({ shipment }) => (
        <>
          <RefLink path={shipment.request.path}>{shipment.request.number}</RefLink>
          <div className="pf-hint">{shipment.request.client ?? "—"}</div>
        </>
      ),
    },
    {
      id: "lines",
      header: t("shipments.columns.lines"),
      width: null,
      wrap: true,
      cell: ({ line }) => (
        <>
          <ItemRefCell item={line.item} name={line.name} />
          {line.units.length > 0 ? (
            <div className="pf-hint pf-num">{unitsText(line.units).slice(3)}</div>
          ) : null}
        </>
      ),
    },
    {
      id: "quantity",
      header: t("shipments.columns.quantity"),
      width: 120,
      numeric: true,
      cell: ({ line }) => (
        <span className="pf-cell-break">
          {qty(line.quantity)}
          {line.cell ? ` (${line.cell})` : ""}
        </span>
      ),
    },
    {
      id: "tracking",
      header: t("shipments.columns.tracking"),
      width: 168,
      group: true,
      priority: 1,
      fold: true,
      cell: ({ shipment }) => (
        <>
          {shipment.tracking ? <TrackNumbers values={[shipment.tracking]} /> : "—"}
          {shipment.carrier ? <div className="pf-hint">{shipment.carrier}</div> : null}
        </>
      ),
    },
    {
      id: "when",
      header: t("shipments.columns.when"),
      width: 212,
      group: true,
      priority: 2,
      fold: true,
      wrap: true,
      cell: ({ shipment }) => (
        <>
          <span className="pf-num">{activity(shipment.shipped_at)}</span>
          {shipment.shipped_by ? (
            <PersonRefCell person={shipment.shipped_by} caption={null} />
          ) : null}
        </>
      ),
    },
  ];
  return (
    <DataTable<Row>
      tableId="erp.stock.shipments"
      caption={t("shipments.caption")}
      scrollLabel={t("shipments.scroll")}
      flexMin={240}
      columns={columns}
      rows={rows}
      rowKey={(row) => row.key}
      groupBy={(row) => row.shipment.id}
      cards
    />
  );
}

/** Вкладка «Отгрузки»: отгрузка по проекту (резервы заявки → накладная ОТГ, трек) и журнал отгрузок. */
export function ShipmentsTab() {
  const { t } = useTranslation("stock");
  const labels = useStateLabels();
  const query = useListStockShipments();
  return (
    <Flex vertical gap="large">
      <NewShipment manage={query.data?.rights.ship ?? false} />
      <Card
        size="small"
        title={<h2 className="pf-calc-title">{t("shipments.listTitle")}</h2>}
        styles={{ body: { padding: 0 } }}
      >
        <QueryState query={query} labels={labels} level={3} rows={10}>
          {(data) =>
            data.items.length === 0 ? (
              <ScopedEmptyState
                title={t("shipments.empty.title")}
                text={t("shipments.empty.text")}
              />
            ) : (
              <Rows items={data.items} />
            )
          }
        </QueryState>
      </Card>
    </Flex>
  );
}
