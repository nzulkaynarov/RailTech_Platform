import { shortPersonName } from "../../../shared/lib/initials";
import { useReasonOf } from "../../../shared/api/actionError";
import { App, Button, InputNumber, Popconfirm, Popover, Select } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useViewport } from "../../../app/shell/useViewport";
import type { CalcLine, CalcLinePatch, CalcSheet } from "../../../shared/api/generated/model";
import {
  useDeleteCalcLine,
  useReleaseCalcLineReservation,
  useReserveCalcLine,
  useSignCalcLine,
  useUpdateCalcLine,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { DataTable, type DataColumn } from "../../../shared/ui/DataTable/DataTable";
import { CrossIcon } from "../../../shared/ui/icons";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { calcRef, useApplySheet } from "./api";
import { useErrorText as useStockErrorText } from "../stock/api";
import { MatchModal } from "./MatchModal";
import { MismatchNote } from "./MismatchNote";
import { MoneyText } from "../../../shared/ui/MoneyText";
import { useGetCatalogLookups } from "../../../shared/api/generated/platform-bff";
import { decimalInputProps, percentText } from "../../../shared/lib/numberInput";
import { HOME_CURRENCY, currencyLabel } from "../../../shared/lib/money";
import { ItemRefCell } from "../../ItemRefCell";

const GROUP_OF = { stock: "stock", supply: "supply", engineer: "engineer" } as const;

/** Число с пробелами тысяч в поле ввода; в API уходит без пробелов. */
const groupDigits = (value: string | number | undefined) =>
  value === undefined ? "" : String(value).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
const ungroup = (value: string | undefined) => (value ?? "").replace(/\s/g, "");

/** Поле суммы или количества: сохраняется по Enter и при уходе из поля, если значение изменилось. */
/** Коды валют справочника ERP для выбора валюты закупки; нет доступа к справочнику — только текущая валюта строки. */
function useCurrencyCodes(): string[] {
  const lookups = useGetCatalogLookups({ query: { staleTime: 10 * 60_000, retry: false } });
  return (lookups.data?.currencies ?? []).map((c) => c.code);
}

function NumberCell({
  value,
  label,
  readOnly = false,
  disabled,
  onCommit,
  decimals = 2,
  min = 0,
  percent = false,
}: {
  value: string | number | null;
  label: string;
  /** Строку править нельзя: число текстом, а не серое поле ввода */
  readOnly?: boolean;
  disabled: boolean;
  onCommit: (next: string) => void;
  decimals?: number;
  min?: number;
  /** Процент: «2,1» в языке интерфейса, без хвостовых нулей (общий `decimalInputProps`), а не «2.10». */
  percent?: boolean;
}) {
  const { i18n } = useTranslation();
  const { qty } = useFormat();
  const [draft, setDraft] = useState<string | null>(null);
  const current = value === null ? "" : String(value);
  const commit = () => {
    if (draft === null) return;
    const next = draft.trim();
    setDraft(null);
    if (next === "" || Number(next) === Number(current)) return;
    onCommit(decimals ? Number(next).toFixed(decimals) : String(Math.round(Number(next))));
  };
  if (readOnly) {
    if (value === null) return <span className="pf-hint">—</span>;
    return decimals === 2 && !percent ? (
      <MoneyText value={current} currency={false} />
    ) : (
      <span className="pf-num">{qty(Number(current))}</span>
    );
  }
  return (
    <InputNumber<string>
      aria-label={label}
      stringMode
      controls={false}
      disabled={disabled}
      min={String(min)}
      value={draft ?? current}
      {...(percent
        ? decimalInputProps(i18n.language)
        : { formatter: groupDigits, parser: ungroup })}
      onChange={(next) => {
        setDraft(next ?? "");
      }}
      onBlur={commit}
      onPressEnter={commit}
      className="pf-calc-input"
    />
  );
}

function useLineActions(sheet: CalcSheet) {
  const { message } = App.useApp();
  const apply = useApplySheet();
  const errorText = useReasonOf("calc");
  const number = calcRef(sheet.number);
  const onError = (error: unknown) => {
    void message.error(errorText(error));
  };
  const stockErrorText = useStockErrorText();
  const onStockError = (error: unknown) => {
    void message.error(stockErrorText(error));
  };
  const update = useUpdateCalcLine({ mutation: { onSuccess: apply, onError } });
  const reserve = useReserveCalcLine({ mutation: { onSuccess: apply, onError: onStockError } });
  const unreserve = useReleaseCalcLineReservation({
    mutation: { onSuccess: apply, onError: onStockError },
  });
  const sign = useSignCalcLine({ mutation: { onSuccess: apply, onError } });
  const remove = useDeleteCalcLine({ mutation: { onSuccess: apply, onError } });
  return {
    pending:
      update.isPending ||
      sign.isPending ||
      remove.isPending ||
      reserve.isPending ||
      unreserve.isPending,
    reserve: (line: CalcLine, quantity: number) => {
      reserve.mutate({ number, lineId: line.id, data: { quantity } });
    },
    release: (line: CalcLine) => {
      unreserve.mutate({ number, lineId: line.id });
    },
    patch: (line: CalcLine, data: CalcLinePatch) => {
      update.mutate({ number, lineId: line.id, data });
    },
    sign: (line: CalcLine) => {
      sign.mutate({ number, lineId: line.id });
    },
    remove: (line: CalcLine) => {
      remove.mutate({ number, lineId: line.id });
    },
  };
}

type Actions = ReturnType<typeof useLineActions>;

function Position({
  line,
  onMatch,
  actions,
}: {
  line: CalcLine;
  onMatch: (query?: string) => void;
  actions: Actions;
}) {
  const { t } = useTranslation("calc");
  const hint = line.catalog_hint;
  const matchedCard =
    line.product_id !== null && !line.product_draft && line.product_name !== line.name;
  return (
    <div className="pf-calc-position">
      <ItemRefCell
        item={line.item}
        name={line.name}
        kind={line.kind === "service" ? "service" : "goods"}
      />
      <span className="pf-calc-line-meta">
        {/* Наш артикул — в позиции; артикул изготовителя — только с полной подписью (стандарт §12 п. 6) */}
        {line.article && line.article !== line.item?.sku ? (
          <span className="pf-hint">
            {t("lines.mpn")} <span className="pf-num">{line.article}</span>
          </span>
        ) : null}
        <StatusTag kind="itemKind" status={line.kind}>
          {t(`lines.kind.${line.kind}`)}
        </StatusTag>
        {line.product_draft ? (
          <StatusTag kind="catalogItem" status="draft">
            {t("lines.draft")}
          </StatusTag>
        ) : null}
      </span>
      {hint && line.can_edit ? (
        // СЦ-10: строка похожа на позицию каталога — решает человек, черновик не заводится сам.
        <span className="pf-calc-hint">
          <span>{t("lines.hint", { name: hint.name })}</span>
          <Button
            type="link"
            size="small"
            className="pf-calc-link"
            disabled={actions.pending}
            onClick={() => {
              onMatch(hint.name);
            }}
            aria-label={t("lines.hintTakeLabel", { name: hint.name })}
          >
            {t("lines.hintTake")}
          </Button>
          <Button
            type="link"
            size="small"
            className="pf-calc-link"
            disabled={actions.pending}
            onClick={() => {
              actions.patch(line, { product_id: null });
            }}
            aria-label={t("lines.hintNewLabel", { name: line.name })}
          >
            {t("lines.hintNew")}
          </Button>
          <MismatchNote items={hint.mismatch} />
        </span>
      ) : null}
      {matchedCard ? (
        <span className="pf-calc-hint-quiet">
          <span className="pf-hint">{t("lines.card", { name: line.product_name })}</span>
          <MismatchNote items={line.match_mismatch} />
          {line.can_edit ? (
            <Button
              type="link"
              size="small"
              className="pf-calc-link"
              disabled={actions.pending}
              onClick={() => {
                actions.patch(line, { product_id: null });
              }}
              aria-label={t("lines.restoreLabel", { name: line.name })}
            >
              {t("lines.restore")}
            </Button>
          ) : null}
        </span>
      ) : null}
      {(line.product_id === null || line.product_draft) && line.can_edit && !hint ? (
        <Button
          type="link"
          size="small"
          className="pf-calc-link"
          onClick={() => {
            onMatch();
          }}
          aria-label={t("lines.matchLabel", { name: line.name })}
        >
          {t("lines.match")}
        </Button>
      ) : null}
    </div>
  );
}

function Stock({
  line,
  canStock,
  actions,
}: {
  line: CalcLine;
  canStock: boolean;
  actions: Actions;
}) {
  const { t } = useTranslation("calc");
  if (line.zone === "services") return <span className="pf-hint">—</span>;
  if (line.stock.on_hand === null) return <span className="pf-hint">{t("lines.noStockData")}</span>;
  const reserved = line.stock.reserved ?? 0;
  const free = line.stock.free ?? null;
  // Сколько строка может удерживать: не больше её количества и свободного остатка плюс уже удерживаемого ею.
  const wanted = free === null ? 0 : Math.min(line.quantity, free + reserved);
  return (
    <div className="pf-calc-supplier">
      {line.stock.on_hand > 0 ? (
        <StatusTag kind="stock" status="free">
          {t("lines.inStock", { count: line.stock.on_hand })}
        </StatusTag>
      ) : (
        <StatusTag kind="stock" status="none">
          {t("lines.noStock")}
        </StatusTag>
      )}
      {line.stock.cell ? (
        <span className="pf-hint">{t("lines.cell", { cell: line.stock.cell })}</span>
      ) : null}
      {free !== null ? <span className="pf-hint">{t("lines.free", { count: free })}</span> : null}
      {reserved > 0 ? (
        <StatusTag kind="stock" status="reserved">
          {t("lines.reservedTag", { count: reserved })}
        </StatusTag>
      ) : null}
      {canStock && line.product_id !== null ? (
        <span className="pf-stock-reserve">
          {wanted > reserved ? (
            <Button
              disabled={actions.pending}
              aria-label={t("lines.reserveLabel", { count: wanted, name: line.name })}
              onClick={() => {
                actions.reserve(line, wanted);
              }}
            >
              {t("lines.reserve", { count: wanted })}
            </Button>
          ) : null}
          {reserved > 0 ? (
            <Button
              type="text"
              disabled={actions.pending}
              aria-label={t("lines.releaseLabel", { name: line.name })}
              onClick={() => {
                actions.release(line);
              }}
            >
              {t("lines.release")}
            </Button>
          ) : null}
        </span>
      ) : null}
    </div>
  );
}

/** РАСЧ-1: откуда закупка — одна короткая строка под ценой «Партнёр · до ДД.ММ · N дн.» (полный текст в подсказке);
 *  нажатие открывает выбор другой цены партнёра; «Запросить цену», когда действующей нет (истёкшая цена молча не берётся). */
function PartnerSource({
  line,
  actions,
  onRequestPrice,
}: {
  line: CalcLine;
  actions: Actions;
  onRequestPrice?: () => void;
}) {
  const { t } = useTranslation("calc");
  const { date, money } = useFormat();
  const { mobile } = useViewport();
  const [open, setOpen] = useState(false);
  const part = line.partner_price;
  if (!part || line.zone === "services") return null;
  const source = part.source;
  const days = line.lead_days ? t("lines.days", { count: line.lead_days }) : null;
  // подпись — две строки: партнёр (длинное название с многоточием, целиком в подсказке), под ним срок цены и поставки
  const terms = source
    ? [
        // срок действия не задан (ответ партнёра без срока) — подпись «от даты цены»: видно, чья цена и когда получена
        source.valid_until
          ? t("partner.until", { date: date(source.valid_until) })
          : t("partner.since", { date: date(source.price_date) }),
        days,
      ]
        .filter(Boolean)
        .join(" · ")
    : "";
  const full = source
    ? [
        source.valid_until
          ? t("partner.source", {
              name: source.supplier,
              from: date(source.price_date),
              until: date(source.valid_until),
            })
          : t("partner.sourceOpen", { name: source.supplier, from: date(source.price_date) }),
        source.freshness === "expiring" ? t("partner.expiring") : null,
        source.freshness === "stale" ? t("partner.stale") : null,
        days,
      ]
        .filter(Boolean)
        .join(" · ")
    : "";
  const minQty = line.supplier?.min_order_qty;
  const picker = (
    <div
      className="pf-calc-partner-menu"
      role="listbox"
      aria-label={t("partner.pickLabel", { name: line.name })}
    >
      {part.options.map((option) => (
        <button
          key={option.offer_id}
          type="button"
          role="option"
          aria-selected={option.offer_id === source?.offer_id}
          className="pf-calc-partner-option"
          disabled={actions.pending || !line.can_edit}
          onClick={() => {
            setOpen(false);
            if (option.offer_id !== source?.offer_id)
              actions.patch(line, { offer_id: option.offer_id });
          }}
        >
          <span className="pf-calc-partner-option-main">
            {option.valid_until
              ? t("partner.option", {
                  name: option.supplier,
                  price: money(option.price, { currency: option.currency }),
                  until: date(option.valid_until),
                })
              : t("partner.optionOpen", {
                  name: option.supplier,
                  price: money(option.price, { currency: option.currency }),
                })}
            {minQty && option.offer_id === source?.offer_id
              ? ` · ${t("partner.minQty", { qty: minQty })}`
              : ""}
          </span>
          {option.fit_reason ? (
            <span className="pf-calc-partner-option-reason" data-testid="partner-fit-reason">
              {t(`partner.fit.${option.fit_reason}`)}
            </span>
          ) : null}
        </button>
      ))}
    </div>
  );
  return (
    <div className="pf-calc-partner-source" data-testid="partner-source">
      {source || part.options.length > 0 ? (
        <Popover
          content={picker}
          trigger="click"
          open={open}
          onOpenChange={setOpen}
          // на телефоне кнопка стоит в середине карточки: окно по центру кнопки сдвигается в экран, от правого края — уходит за него
          placement={mobile ? "bottom" : "bottomRight"}
        >
          <button
            type="button"
            className="pf-calc-partner-line pf-hint"
            title={full}
            aria-label={`${source ? `${source.supplier} · ${terms}` : t("partner.pick")}. ${t("partner.pickLabel", { name: line.name })}`}
          >
            {source ? (
              <>
                <span className="pf-line-clip">{source.supplier}</span>
                <span className="pf-line-clip">{terms}</span>
              </>
            ) : (
              t("partner.pick")
            )}
          </button>
        </Popover>
      ) : null}
      {source?.fit_reason ? (
        <span className="pf-hint" role="status" data-testid="partner-source-misfit">
          {t("partner.misfit", { reason: t(`partner.fit.${source.fit_reason}`) })}
        </span>
      ) : null}
      {!source && part.can_request ? (
        <span className="pf-hint">
          {part.expired
            ? t("partner.expired", {
                name: part.expired.supplier,
                until: date(part.expired.valid_until),
              })
            : part.options.length > 0
              ? t("partner.noneFit")
              : t("partner.none")}
          {onRequestPrice && line.can_edit ? (
            <>
              {" "}
              <Button type="link" size="small" onClick={onRequestPrice}>
                {t("partner.request")}
              </Button>
            </>
          ) : null}
        </span>
      ) : null}
    </div>
  );
}

function Purchase({
  line,
  actions,
  onRequestPrice,
}: {
  line: CalcLine;
  actions: Actions;
  onRequestPrice?: () => void;
}) {
  const { t, i18n } = useTranslation("calc");
  const currencies = useCurrencyCodes();
  if (line.zone === "services") {
    // Ставку и дни бригады видит `cost_margin` или держатель зоны услуг; остальным — прочерк, а не пустые поля.
    if (
      !line.can_edit &&
      line.crew_rate === null &&
      line.crew_days === null &&
      line.cost === undefined
    ) {
      return <span className="pf-hint">{t("lines.hidden")}</span>;
    }
    return (
      <div className="pf-calc-crew">
        <label className="pf-calc-crew-field">
          <span className="pf-hint">{t("lines.crewRate")}</span>
          <NumberCell
            value={line.crew_rate}
            label={t("lines.crewLabel", { name: line.name })}
            disabled={!line.can_edit || actions.pending}
            onCommit={(next) => {
              actions.patch(line, { crew_rate: next });
            }}
          />
        </label>
        <label className="pf-calc-crew-field">
          <span className="pf-hint">{t("lines.crewDays")}</span>
          <NumberCell
            value={line.crew_days}
            label={t("lines.daysLabel", { name: line.name })}
            disabled={!line.can_edit || actions.pending}
            decimals={1}
            onCommit={(next) => {
              actions.patch(line, { crew_days: next });
            }}
          />
        </label>
        {line.cost !== undefined && line.cost !== null ? (
          <span className="pf-hint">
            = <MoneyText value={line.cost} currency={line.purchase_currency} />
          </span>
        ) : null}
      </div>
    );
  }
  if (line.purchase_price === undefined || line.purchase_price === null) {
    return <span className="pf-hint">{t("lines.hidden")}</span>;
  }
  const currency = line.purchase_currency ?? HOME_CURRENCY;
  return (
    <div className="pf-calc-purchase">
      <NumberCell
        value={line.purchase_price}
        label={t("lines.purchaseLabel", { name: line.name })}
        readOnly={!line.can_edit}
        disabled={actions.pending}
        onCommit={(next) => {
          actions.patch(line, { purchase_price: next });
        }}
      />
      {/* Валюта закупки строки: новые строки берут валюту по умолчанию из настроек компании (часто USD), поэтому
          она видна и меняется здесь же — иначе сумма в сумах считалась в долларах (прод, ЗВ-2026-002). */}
      {line.can_edit ? (
        <Select
          aria-label={t("lines.currencyLabel", { name: line.name })}
          value={currency}
          disabled={actions.pending}
          popupMatchSelectWidth={false}
          options={(currencies.length ? currencies : [currency]).map((code) => ({
            value: code,
            label: currencyLabel(code, i18n.language),
          }))}
          onChange={(code: string) => {
            if (code !== currency) actions.patch(line, { purchase_currency: code });
          }}
          className="pf-calc-currency"
        />
      ) : (
        <span className="pf-hint">{currencyLabel(currency, i18n.language)}</span>
      )}
      <PartnerSource line={line} actions={actions} onRequestPrice={onRequestPrice} />
    </div>
  );
}

function Visa({ line, actions }: { line: CalcLine; actions: Actions }) {
  const { t } = useTranslation("calc");
  const group = t(`groups.${GROUP_OF[line.group]}`);
  if (line.visa) {
    return (
      <span className="pf-calc-visa">
        <StatusTag kind="visa" status="done">
          {t("lines.signedGroup", { group })}
        </StatusTag>
        <span className="pf-hint" title={line.visa.by} aria-hidden="true">
          {shortPersonName(line.visa.by)}
        </span>
        <span className="pf-sr-only">{t("lines.signed", { group, name: line.visa.by })}</span>
      </span>
    );
  }
  if (line.can_edit) {
    const pendingMatch = Boolean(line.catalog_hint);
    return (
      <span className="pf-calc-visa">
        <Button
          onClick={() => {
            actions.sign(line);
          }}
          disabled={actions.pending || pendingMatch}
          aria-label={t("lines.confirmLabel", { name: line.name })}
        >
          {t("lines.confirm")}
        </Button>
        {pendingMatch ? <span className="pf-hint">{t("lines.hintFirst")}</span> : null}
      </span>
    );
  }
  return (
    <StatusTag kind="visa" status="waiting">
      {t("lines.waits", { group })}
    </StatusTag>
  );
}

function Remove({ line, actions }: { line: CalcLine; actions: Actions }) {
  const { t } = useTranslation("calc");
  if (!line.can_edit) return null;
  return (
    <Popconfirm
      title={t("lines.removeConfirm", { name: line.name })}
      okText={t("lines.removeOk")}
      cancelText={t("lines.cancel")}
      onConfirm={() => {
        actions.remove(line);
      }}
    >
      <Button
        size="small"
        type="text"
        danger
        icon={<CrossIcon />}
        aria-label={t("lines.remove", { name: line.name })}
      />
    </Popconfirm>
  );
}

/**
 * Цена клиенту (РАСЧ-3). Строка «от маржи» считается сама; введённая вручную цена помечается «Вручную» и не
 * пересчитывается, «вернуть N %» снова считает её от маржи (N — маржа строки или целевая; видит и жмёт тот, кому
 * положена маржа).
 */
function ClientPrice({ line, actions }: { line: CalcLine; actions: Actions }) {
  const { t, i18n } = useTranslation("calc");
  const manual = line.price_mode === "manual";
  const target = line.margin_target_pct;
  return (
    <span className="pf-calc-price">
      <NumberCell
        value={line.client_price}
        label={t("lines.clientLabel", { name: line.name })}
        readOnly={!line.can_edit}
        disabled={actions.pending}
        onCommit={(next) => {
          actions.patch(line, { client_price: next });
        }}
      />
      {manual ? (
        // runs on under the empty margin cell by design (calc.css): not a button wider than its cell
        <span className="pf-calc-manual" data-testid="price-manual" data-spills-right>
          {t("lines.manual")}
          {line.can_edit && target ? (
            <>
              {" · "}
              <Button
                type="link"
                size="small"
                className="pf-calc-manual-back"
                disabled={actions.pending}
                aria-label={t("lines.backToMarginLabel", { name: line.name })}
                onClick={() => {
                  actions.patch(line, { price_mode: "margin" });
                }}
              >
                {t("lines.backToMargin", { pct: percentText(target, i18n.language) })}
              </Button>
            </>
          ) : null}
        </span>
      ) : null}
    </span>
  );
}

/**
 * Маржа строки (РАСЧ-3): на цену, видна с доступом к себестоимости. Введённая маржа — своя маржа строки: строка остаётся
 * «от маржи» и считается сама (цена вверх до шага округления). У строки с ценой вручную показывает фактическую маржу.
 */
function Margin({
  line,
  actions,
  threshold,
}: {
  line: CalcLine;
  actions: Actions;
  threshold?: string | null;
}) {
  const { t, i18n } = useTranslation("calc");
  const lowText = t("ready.marginLow.lineLow", {
    margin: percentText(line.margin_pct, i18n.language),
    threshold: percentText(threshold, i18n.language),
  });
  const marginText = line.margin_pct ? percentText(line.margin_pct, i18n.language) : "—";
  const low = line.margin_below ? (
    <span className="pf-calc-low" role="img" aria-label={lowText} title={lowText}>
      !
    </span>
  ) : null;
  if (!line.can_edit || line.cost === null || line.cost === undefined) {
    return (
      <span className="pf-num">
        {marginText}
        {low}
      </span>
    );
  }
  return (
    <>
      <NumberCell
        value={line.margin_pct ?? null}
        percent
        label={t("lines.marginLabel", { name: line.name })}
        disabled={actions.pending}
        onCommit={(next) => {
          actions.patch(line, { margin_pct: next });
        }}
      />
      {low}
    </>
  );
}

/** Единицы справочника (ADR-0027 п. 10): код и название; нет доступа к справочнику — пусто, единица видна текстом. */
function useUnits(): { code: string; name: string }[] {
  const lookups = useGetCatalogLookups({ query: { staleTime: 10 * 60_000, retry: false } });
  return (lookups.data?.units ?? []).map((u) => ({ code: u.code, name: u.name }));
}

function Quantity({ line, actions }: { line: CalcLine; actions: Actions }) {
  const { t } = useTranslation("calc");
  const units = useUnits();
  return (
    <span className={line.can_edit ? "pf-calc-qty" : undefined}>
      {/* ADR-0027 п. 9: количество дробное — до трёх знаков после запятой (12,5 т). */}
      <NumberCell
        value={line.quantity}
        label={t("lines.quantityLabel", { name: line.name })}
        readOnly={!line.can_edit}
        disabled={actions.pending}
        decimals={3}
        min={0.001}
        onCommit={(next) => {
          actions.patch(line, { quantity: Number(next) });
        }}
      />
      {line.can_edit && units.length ? (
        <Select
          showSearch
          optionFilterProp="label"
          aria-label={t("lines.unitLabel", { name: line.name })}
          value={line.unit_code ?? undefined}
          placeholder={line.unit || t("lines.unitPick")}
          disabled={actions.pending}
          popupMatchSelectWidth={false}
          options={units.map((u) => ({ value: u.code, label: u.name }))}
          onChange={(code: string) => {
            if (code !== line.unit_code) actions.patch(line, { unit_code: code });
          }}
          className="pf-calc-unit"
        />
      ) : line.unit ? (
        <span className="pf-hint">{line.can_edit ? line.unit : ` ${line.unit}`}</span>
      ) : null}
    </span>
  );
}

function useTotals(sheet: CalcSheet) {
  const { i18n } = useTranslation("calc");
  const totals = sheet.totals;
  // РАСЧ-3 (3): итоговая маржа — сделки после всех расходов, с ней сравнивается порог.
  const dealMargin = totals.deal_margin_pct
    ? `${percentText(totals.deal_margin_pct, i18n.language, 2)} %`
    : null;
  const margin =
    dealMargin ??
    (totals.margin_pct ? `${percentText(totals.margin_pct, i18n.language, 2)} %` : null);
  return { purchase: totals.purchase, client: totals.client, margin, deal: dealMargin !== null };
}

function MobileTotals({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation("calc");
  const { purchase, client, margin, deal } = useTotals(sheet);
  return (
    <div className="pf-calc-totals-mobile">
      <strong>
        {t("lines.totals")} ({t("lines.noVat")})
      </strong>
      {purchase !== undefined ? (
        <span>
          {t("lines.columns.purchase")}: <MoneyText value={purchase} />
        </span>
      ) : null}
      <span>
        {t("lines.columns.client")}: <MoneyText value={client} currency={false} />
      </span>
      {margin !== null ? (
        <span>
          {t(deal ? "lines.dealMargin" : "lines.columns.margin")}:{" "}
          <span className="pf-num">{margin}</span>
        </span>
      ) : null}
    </div>
  );
}

/** Строки расчёта на рабочем экране: общий `DataTable`; итоги привязаны к столбцам по ключу. */
function DesktopLines({
  sheet,
  actions,
  onMatch,
  onRequestPrice,
}: {
  sheet: CalcSheet;
  actions: Actions;
  onMatch: (line: CalcLine, query?: string) => void;
  onRequestPrice?: () => void;
}) {
  const { t } = useTranslation("calc");
  const { purchase, client, margin, deal } = useTotals(sheet);
  const showMarkup = sheet.rights.cost;
  const canStock = sheet.rights.stock === true;
  // Ширины по содержимому: поле суммы 120 px и отступы; при нехватке под «Позицию» уходят «Склад», «Виза», затем «Кол-во».
  const columns: DataColumn<CalcLine>[] = [
    {
      id: "position",
      header: t("lines.columns.position"),
      width: null,
      wrap: true,
      cell: (line) => (
        <Position
          line={line}
          actions={actions}
          onMatch={(query) => {
            onMatch(line, query);
          }}
        />
      ),
    },
    {
      id: "quantity",
      header: t("lines.columns.quantity"),
      width: 96,
      numeric: true,
      priority: 1,
      fold: true,
      cell: (line) => <Quantity line={line} actions={actions} />,
    },
    {
      id: "stock",
      header: t("lines.columns.stock"),
      width: 184,
      priority: 3,
      fold: true,
      cell: (line) => <Stock line={line} canStock={canStock} actions={actions} />,
    },
    {
      id: "purchase",
      header: t("lines.columns.purchase"),
      width: 176,
      numeric: true,
      cell: (line) => <Purchase line={line} actions={actions} onRequestPrice={onRequestPrice} />,
    },
    {
      id: "client",
      header: t("lines.columns.client"),
      width: 144,
      numeric: true,
      cell: (line) => <ClientPrice line={line} actions={actions} />,
    },
    {
      id: "margin",
      header: t("lines.columns.margin"),
      width: 116,
      numeric: true,
      cell: (line) =>
        showMarkup ? (
          <span className="pf-calc-margin">
            <Margin line={line} actions={actions} threshold={sheet.totals.threshold_pct} />
          </span>
        ) : (
          "—"
        ),
    },
    {
      id: "visa",
      header: t("lines.columns.visa"),
      width: 152,
      priority: 2,
      fold: true,
      cell: (line) => <Visa line={line} actions={actions} />,
    },
    ...(sheet.lines.some((line) => line.can_edit)
      ? [
          {
            id: "action",
            header: t("lines.columns.action"),
            headerHidden: true,
            width: 48,
            cell: (line: CalcLine) => <Remove line={line} actions={actions} />,
          },
        ]
      : []),
  ];
  return (
    <DataTable<CalcLine>
      tableId="erp.calc.lines"
      caption={t("lines.caption", { number: sheet.request_number ?? sheet.number })}
      scrollLabel={t("lines.scroll")}
      className="pf-calc-lines"
      flexMin={210}
      columns={columns}
      rows={sheet.lines}
      rowKey={(line) => line.id}
      toolsTarget={null}
      totals={{
        label: (
          <>
            {t("lines.totals")} <span className="pf-hint">· {t("lines.noVat")}</span>
          </>
        ),
        cells: {
          purchase: purchase !== undefined ? <MoneyText value={purchase} currency={false} /> : "—",
          client: <MoneyText value={client} currency={false} strong />,
          margin: (
            <>
              {deal ? (
                <span className="pf-hint pf-calc-deal-caption">{t("lines.dealMargin")}</span>
              ) : null}
              {margin ?? "—"}
            </>
          ),
        },
      }}
    />
  );
}

/**
 * Таблица строк расчёта на всю ширину (SPEC-v3 §7.4): позиция и тип · кол-во · склад · поставщик и срок · закупка ·
 * клиенту · маржа · виза. Правит строку тот, у кого право её зоны (`can_edit`): товар — снабженец, услуга —
 * гл. инженер (ставка бригады и дни). Себестоимость и наценка — только при `rights.cost`. На телефоне — карточки.
 */
/**
 * РАСЧ-3 + КП-ПРАВДА: подпись под таблицей — по какой формуле и с какими числами считается цена «от маржи» (её обещает
 * справка расчёта): целевая маржа компании и шаг округления; без цифр группы `cost_margin` подписи нет.
 */
function PriceRule({ sheet }: { sheet: CalcSheet }) {
  const { t, i18n } = useTranslation("calc");
  const step = Number(sheet.totals.rounding_step ?? 0);
  const target = sheet.totals.target_pct;
  if (target === undefined || target === null) {
    if (!(step > 0)) return null;
    return (
      <p className="pf-hint pf-calc-rule" data-testid="price-rule">
        {t("lines.rule", { step: step.toLocaleString(undefined) })}
      </p>
    );
  }
  return (
    <p className="pf-hint pf-calc-rule" data-testid="price-rule">
      {t(step > 0 ? "lines.ruleFormula" : "lines.ruleFormulaExact", {
        margin: percentText(target, i18n.language),
        step: step.toLocaleString(undefined),
      })}
    </p>
  );
}

export function LinesTable({
  sheet,
  onRequestPrice,
}: {
  sheet: CalcSheet;
  onRequestPrice?: () => void;
}) {
  const { t } = useTranslation("calc");
  const { mobile } = useViewport();
  const actions = useLineActions(sheet);
  const [matching, setMatching] = useState<{ line: CalcLine; query?: string } | null>(null);
  const showMarkup = sheet.rights.cost;
  const canStock = sheet.rights.stock === true;

  const matchModal = matching ? (
    <MatchModal
      key={matching.line.id}
      sheet={sheet}
      line={matching.line}
      initialQuery={matching.query}
      onClose={() => {
        setMatching(null);
      }}
    />
  ) : null;

  if (sheet.lines.length === 0) {
    const canAdd = sheet.rights.build && (sheet.rights.goods || sheet.rights.services);
    return (
      <p className="pf-hint pf-calc-empty">{t(canAdd ? "lines.empty" : "lines.emptyReadonly")}</p>
    );
  }

  if (mobile) {
    return (
      <>
        <ul
          className="pf-calc-line-cards"
          aria-label={t("lines.caption", { number: sheet.request_number ?? sheet.number })}
        >
          {sheet.lines.map((line) => (
            <li key={line.id}>
              <div className="pf-calc-card-head">
                <Position
                  line={line}
                  actions={actions}
                  onMatch={(query) => {
                    setMatching({ line, query });
                  }}
                />
                <Remove line={line} actions={actions} />
              </div>
              <div className="pf-calc-card-grid">
                <span className="pf-hint">{t("lines.columns.quantity")}</span>
                <Quantity line={line} actions={actions} />
                <span className="pf-hint">{t("lines.columns.stock")}</span>
                <Stock line={line} canStock={canStock} actions={actions} />
                <span className="pf-hint">{t("lines.columns.purchase")}</span>
                <Purchase line={line} actions={actions} onRequestPrice={onRequestPrice} />
                <span className="pf-hint">{t("lines.columns.client")}</span>
                <ClientPrice line={line} actions={actions} />
                {showMarkup ? (
                  <>
                    <span className="pf-hint">{t("lines.columns.margin")}</span>
                    <Margin line={line} actions={actions} threshold={sheet.totals.threshold_pct} />
                  </>
                ) : null}
                <span className="pf-hint">{t("lines.columns.visa")}</span>
                <Visa line={line} actions={actions} />
              </div>
            </li>
          ))}
        </ul>
        <MobileTotals sheet={sheet} />
        <PriceRule sheet={sheet} />
        {matchModal}
      </>
    );
  }

  return (
    <>
      <DesktopLines
        sheet={sheet}
        actions={actions}
        onMatch={(line, query) => {
          setMatching({ line, query });
        }}
        onRequestPrice={onRequestPrice}
      />
      <PriceRule sheet={sheet} />
      {matchModal}
    </>
  );
}
