import {
  type Column,
  type ColumnDef,
  type RowData,
  columnOrderingFeature,
  columnPinningFeature,
  columnSizingFeature,
  columnVisibilityFeature,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import { Pagination } from "antd";
import {
  type CSSProperties,
  Fragment,
  type HTMLAttributes,
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
  useCallback,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { useInRouterContext, useSearchParams } from "react-router";

import { AuthContext } from "../../../app/auth/useAuth";
import { useViewport } from "../../../app/shell/useViewport";
import { TableCols } from "../DataBlock";
import { ScrollRegion } from "../FormParts";
import { tableMinWidth } from "../tableWidth";
import { CardRows, type TableTotals } from "./CardRows";
import { ColumnsMenu } from "./ColumnsMenu";
import { useToolsTarget } from "./toolsContext";
import {
  SORT_PARAM,
  type SortState,
  type SortValue,
  formatSort,
  nextSort,
  parseSort,
  useSortedRows,
} from "./sort";
import { contentWidths, fitHidden, growPeople } from "./fitColumns";
import { type TableSettings, tableKey, useTablesStore } from "./tableSettings";

import "./data-table.css";

/**
 * Столбец рабочего списка. Ширина по умолчанию — по типу столбца (platform-frontend.md §4.2), `null` — гибкий (делит
 * остаток). Сотрудник меняет ширину, видимость, порядок и закрепление сам (`DataTable`).
 */
export interface DataColumn<Row> {
  id: string;
  /** Заголовок; он же — подпись в «Столбцах» */
  header: string;
  /** Заголовок только для экранного чтеца (столбец кнопки строки) */
  headerHidden?: boolean;
  width: number | null;
  /** Пределы ручной ширины, px */
  minWidth?: number;
  maxWidth?: number;
  /** Число: заголовок и ячейка вправо (`pf-col-num`) */
  numeric?: boolean;
  cellClassName?: string;
  /**
   * Приоритет при нехватке ширины: 0 или не задан — столбец нужен всегда; больше число — столбец уходит раньше
   * (вторичные: «Единица», «НДС»). Таблица сама скрывает такие столбцы, пока остальные не поместятся в рамку; вернуть их
   * можно в «Столбцах» нельзя только пока места нет.
   */
  priority?: number;
  /**
   * Уступивший место столбец (`priority`) не пропадает: его значение встаёт с подписью под первым столбцом (стандарт §7,
   * связанные данные — в одной ячейке).
   */
  fold?: boolean;
  /** Название позиции или компании переносится на две строки, а не обрезается в одну */
  wrap?: boolean;
  /** Общий для группы строк (`groupBy`): показан один раз, в первой строке группы */
  group?: boolean;
  /** Главный столбец вместо первого, когда перед названием стоит номер строки: под ним свёрнутые, в карточке — заголовок */
  lead?: boolean;
  /**
   * A person (who leads, answers for, wrote): the name is never cut — it wraps, and the column takes the spare width
   * of the frame (`growPeople`) until the employee sets a width of their own
   */
  person?: boolean;
  /** Ячейка в одну строку: длинный текст обрезается многоточием, полный — в подсказке при наведении */
  truncate?: boolean;
  cell: (row: Row) => ReactNode;
  /** Подсказка ячейки (полный текст обрезанного); у `truncate` без неё — текст ячейки */
  cellTitle?: (row: Row) => string | undefined;
  /** Можно ли скрыть; первый столбец (номер или название) скрыть нельзя никогда */
  hideable?: boolean;
  /** Ячейка — заголовок строки (`<th scope="row">`): сводки и отчёты, где первая ячейка называет строку */
  rowHeader?: boolean;
  /**
   * Столбец сортируется щелчком по шапке. Ключ — имя поля: латиницей, он же уходит в адрес страницы (`?sort=key`,
   * `?sort=-key`) и, у постраничного списка, серверу. Только из списка, объявленного столбцами: чужое имя из адреса
   * игнорируется.
   */
  sortKey?: string;
  /** Значение для сортировки на клиенте; без него столбец не сортируется на клиенте (на сервере нужен только `sortKey`) */
  sortValue?: (row: Row) => SortValue;
  /** В карточке телефона — подпись своей строкой, значение под ней во всю ширину: для абзацев текста */
  cardWide?: boolean;
  /** В карточке телефона — значение во всю ширину без подписи: название компании говорит само за себя */
  cardPlain?: boolean;
}

export interface DataTableProps<Row> {
  /** Идентификатор таблицы для настроек сотрудника, например `eds.documents` */
  tableId: string;
  caption: string;
  scrollLabel: string;
  columns: readonly DataColumn<Row>[];
  rows: readonly Row[];
  rowKey: (row: Row) => string;
  rowAttrs?: (row: Row) => HTMLAttributes<HTMLTableRowElement> & Record<`data-${string}`, unknown>;
  className?: string;
  /** Минимум гибкого столбца, px: ниже суммы таблица прокручивается в своей области */
  flexMin?: number;
  /** Страницы на клиенте: строк больше — под таблицей переключатель страниц (справочник стран на 250 строк) */
  pageSize?: number;
  /**
   * Куда поставить «Столбцы»: элемент строки фильтров экрана (стандарт интерфейса §9 — фильтры и «Столбцы» в одну
   * строку). Не задан — кнопка над таблицей, как прежде.
   */
  toolsTarget?: HTMLElement | null;
  /**
   * Кто сортирует: `client` (по умолчанию) — таблица сама, по `sortValue`; `server` — постраничный список: таблица только
   * ведёт порядок в адресе страницы и номер страницы сбрасывает, а строки в нужном порядке отдаёт сервер (экран читает
   * порядок через `useSortParam`).
   */
  sortMode?: "client" | "server";
  /** Имя параметра адреса, если на странице несколько таблиц (по умолчанию `sort`) */
  sortParam?: string;
  /** Скрывать столбцы с `priority`, когда таблица не помещается в рамку (по умолчанию да; выключить — `false`) */
  fitColumns?: boolean;
  /** Строка итогов под таблицей: значения привязаны к столбцам по `id`, а не по счёту объединённых ячеек */
  totals?: TableTotals;
  /** Строки одного документа (приёмка и её позиции) идут подряд: столбцы `group` не повторяются, линии между ними нет */
  groupBy?: (row: Row) => string;
  /** На телефоне — карточки с подписями вместо таблицы; ни один столбец не пропадает */
  cards?: boolean;
  /** A remark about the whole row, drawn under it across all columns; `null` — no remark */
  rowNote?: (row: Row) => ReactNode;
}

/** Порядок в адресе страницы: сырое значение и способ его записать (`null` — убрать параметр, номер страницы тоже). */
interface UrlSort {
  raw: string | null;
  set: (value: string | null) => void;
}

const features = tableFeatures({
  columnVisibilityFeature,
  columnOrderingFeature,
  columnPinningFeature,
  columnSizingFeature,
});

const DEFAULT_MIN = 64;
const DEFAULT_MAX = 640;
/** Шаг ширины с клавиатуры (стрелки на ручке), px */
const KEY_STEP = 16;
const EMPTY: TableSettings = {};
/** Уже этого (px) гибкий столбец названия не обрезает его на двух строках: по обрезку строки не различить */
const NARROW_NAME = 240;
/** How far (px) the flexible column gives way to columns grown to their content, before the table scrolls */
const FLEX_GIVE = 30;

/** Подсказка обрезанной ячейки: полный текст — только если многоточие действительно есть. */
function showClipped(event: MouseEvent<HTMLElement>) {
  const cell = event.currentTarget;
  if (cell.title) return;
  if (cell.scrollWidth > cell.clientWidth) cell.title = cell.textContent.trim();
}

/** The column that names the row: the lead one, else the first. */
function keptColumn<Row>(
  ordered: readonly { id: string }[],
  byId: ReadonlyMap<string, DataColumn<Row>>,
): string | undefined {
  // only the first column can stay: a sticky column further right would cover the ones before it
  const first = ordered[0]?.id;
  return first !== undefined && byId.has(first) ? first : undefined;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, Math.round(value)));
}

/**
 * Таблица рабочего списка (пункт «Т», ресёрч 2026-11-02 «Таблицы» §4.2): наша разметка (`table-layout: fixed`,
 * `<colgroup>`, `caption`, область прокрутки), состояние столбцов — TanStack Table. Ширина по умолчанию — по типу; ручная
 * (мышь, стрелки на ручке, двойной щелчок — по содержимому) меняется только действием сотрудника, поэтому столбцы стоят на
 * месте при смене фильтра и страницы (инвариант 6). «Столбцы» — видимость, порядок, закрепление слева, «Сбросить».
 */
export function DataTable<Row extends RowData>(props: DataTableProps<Row>) {
  // Вне маршрутизатора (витрины и юнит-тесты) порядок живёт в состоянии таблицы, в приложении — в адресе страницы.
  const inRouter = useInRouterContext();
  return inRouter ? <RoutedTable {...props} /> : <TableView {...props} />;
}

function RoutedTable<Row extends RowData>(props: DataTableProps<Row>) {
  const [params, setParams] = useSearchParams();
  const param = props.sortParam ?? SORT_PARAM;
  const raw = params.get(param);
  const urlSort = useMemo<UrlSort>(
    () => ({
      raw,
      set: (value) => {
        setParams(
          (prev) => {
            const next = new URLSearchParams(prev);
            if (value === null) next.delete(param);
            else next.set(param, value);
            // другой порядок — другая первая страница (`page` — номер, `offset` — сдвиг у списков со сдвигом)
            next.delete("page");
            next.delete("offset");
            return next;
          },
          { replace: true },
        );
      },
    }),
    [raw, param, setParams],
  );
  return <TableView {...props} urlSort={urlSort} />;
}

function TableView<Row extends RowData>({
  urlSort,
  sortMode = "client",
  tableId,
  caption,
  scrollLabel,
  columns,
  rows,
  rowKey,
  rowAttrs,
  className,
  flexMin = 170,
  pageSize,
  toolsTarget: ownTarget,
  fitColumns = true,
  totals,
  groupBy,
  cards = false,
  rowNote,
}: DataTableProps<Row> & { urlSort?: UrlSort }) {
  const asCards = useViewport().mobile && cards;
  // Место «Столбцов»: своё (свойство) или объявленное экраном через `RegistryTools`.
  const slotTarget = useToolsTarget();
  const toolsTarget = ownTarget !== undefined ? ownTarget : slotTarget;
  const { t, i18n } = useTranslation("ui");
  const userId = useContext(AuthContext)?.me.id ?? "-";
  const key = tableKey(userId, tableId);
  const saved = useTablesStore((state) => state.entries[key]) ?? EMPTY;
  const update = useTablesStore((state) => state.update);
  const reset = useTablesStore((state) => state.reset);
  const byId = useMemo(() => new Map(columns.map((column) => [column.id, column])), [columns]);
  const firstId = columns[0]?.id;

  const defs = useMemo<ColumnDef<typeof features, Row>[]>(
    () =>
      columns.map((column) => ({
        id: column.id,
        header: column.header,
        accessorFn: (row: Row) => row,
        size: column.width ?? flexMin,
        minSize: column.minWidth ?? DEFAULT_MIN,
        maxSize: column.maxWidth ?? DEFAULT_MAX,
        enableHiding: column.id !== firstId && column.hideable !== false,
      })),
    [columns, firstId, flexMin],
  );

  // Ширина рамки: по ней таблица прячет вторичные столбцы (`priority`), чтобы остальные не вылезали за рамку.
  const rootRef = useRef<HTMLDivElement>(null);
  const [avail, setAvail] = useState(0);
  useLayoutEffect(() => {
    const element = rootRef.current;
    if (!element) return;
    const measure = () => {
      setAvail(Math.floor(element.getBoundingClientRect().width));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, []);

  // A filter row inside a card serves the table of that card: a table of another card keeps «Столбцы» to itself.
  const [foreignSlot, setForeignSlot] = useState(false);
  useLayoutEffect(() => {
    const card = toolsTarget?.closest(".ant-card");
    setForeignSlot(Boolean(card && rootRef.current && !card.contains(rootRef.current)));
  }, [toolsTarget]);

  // The widest tag or button of each column: a column is never narrower than what must not be cut.
  const [needs, setNeeds] = useState<Record<string, number>>({});

  // Настройки сотрудника — только для столбцов, которые есть на экране сейчас (другая вкладка может их не иметь).
  const state = useMemo(() => {
    const known = (id: string) => byId.has(id);
    const order = (saved.order ?? []).filter(known);
    const fullOrder = [...order, ...columns.map((c) => c.id).filter((id) => !order.includes(id))];
    const hidden = (saved.hidden ?? []).filter((id) => known(id) && id !== firstId);
    const pinned = (saved.pinned ?? []).filter(known);
    const sizing = Object.fromEntries(
      Object.entries(saved.sizing ?? {}).filter(([id]) => known(id)),
    );
    const auto = fitColumns
      ? fitHidden(
          fullOrder.filter((id) => !hidden.includes(id)),
          // a column grown to its content counts by that width, and then the flexible column gives way a little
          (id) => {
            const own = saved.sizing?.[id];
            if (own !== undefined) return Math.max(own, needs[id] ?? 0);
            const width = byId.get(id)?.width ?? null;
            if (width !== null) return Math.max(width, needs[id] ?? 0);
            return Object.keys(needs).some(
              (key) => (needs[key] ?? 0) > (byId.get(key)?.width ?? flexMin),
            )
              ? flexMin - FLEX_GIVE
              : flexMin;
          },
          (id) => byId.get(id)?.priority ?? 0,
          avail,
        )
      : [];
    return {
      columnOrder: fullOrder,
      autoHidden: auto,
      columnVisibility: Object.fromEntries([...hidden, ...auto].map((id) => [id, false])),
      columnPinning: { start: pinned, end: [] },
      columnSizing: sizing,
    };
  }, [saved, byId, columns, firstId, fitColumns, flexMin, avail, needs]);

  // Порядок: столбцы с `sortKey` (на клиенте — ещё и с `sortValue`); значение из адреса — только из этого списка.
  const sortable = (column: DataColumn<Row>): boolean =>
    column.sortKey !== undefined && (sortMode === "server" || column.sortValue !== undefined);
  const sortKeys = columns.filter(sortable).map((column) => column.sortKey ?? "");
  const [localSort, setLocalSort] = useState<string | null>(null);
  const rawSort = urlSort ? urlSort.raw : localSort;
  const sort: SortState | null = parseSort(rawSort, sortKeys);
  const changeSort = (key: string) => {
    const value = formatSort(nextSort(sort, key));
    if (urlSort) urlSort.set(value);
    else setLocalSort(value);
  };
  const sortValue = sort ? columns.find((c) => c.sortKey === sort.key)?.sortValue : undefined;
  const sortedRows = useSortedRows(
    rows,
    sortMode === "client" ? sortValue : undefined,
    sort?.dir,
    i18n.language,
  );

  // Номер страницы держится в пределах: после фильтра строк меньше — показываем последнюю страницу, а не пустоту.
  const [page, setPage] = useState(1);
  const pages = pageSize ? Math.max(1, Math.ceil(rows.length / pageSize)) : 1;
  const current = Math.min(page, pages);
  const shown = useMemo(
    () => (pageSize ? sortedRows.slice((current - 1) * pageSize, current * pageSize) : sortedRows),
    [sortedRows, pageSize, current],
  );

  const table = useTable({
    features,
    columns: defs,
    data: shown,
    getRowId: (row: Row) => rowKey(row),
    state,
  });

  const visible = table.getVisibleLeafColumns();
  const ordered = [
    ...visible.filter((column) => column.getIsPinned() === "start"),
    ...visible.filter((column) => column.getIsPinned() !== "start"),
  ];
  const widthOf = (id: string): number | null => {
    const own = state.columnSizing[id];
    const need = needs[id] ?? 0;
    // the employee's width never goes below what must not be cut: a tag, a button, a word of a name
    if (own !== undefined) return Math.max(own, need);
    const width = byId.get(id)?.width ?? null;
    // a flexible column stays flexible while what it must show whole fits its minimum
    if (width === null) return need > flexMin ? need : null;
    return Math.max(width, need);
  };
  const widths = growPeople(
    ordered.map((column) => widthOf(column.id)),
    ordered.map((column) => column.id),
    // a width the employee has set stays as it is
    (id) => byId.get(id)?.person === true && state.columnSizing[id] === undefined,
    avail,
    flexMin,
  );
  const flexCount = widths.filter((width) => width === null).length;
  const fixed = widths.reduce<number>((sum, width) => sum + (width ?? 0), 0);
  const narrow =
    avail > 0 &&
    flexCount > 0 &&
    (Math.max(avail, fixed + flexCount * flexMin) - fixed) / flexCount < NARROW_NAME;

  // Columns grown to their content take the room from the flexible column before the table starts to scroll.
  const excess = avail > 0 ? tableMinWidth(widths, flexMin) - avail : 0;
  const fittedBefore =
    tableMinWidth(
      ordered.map((column) => byId.get(column.id)?.width ?? null),
      flexMin,
    ) <= avail;
  const flexFloor =
    flexCount > 0 && fittedBefore && excess > 0 && excess <= flexCount * FLEX_GIVE
      ? flexMin - Math.ceil(excess / flexCount)
      : flexMin;

  // A table wider than its frame keeps its first column in view, unless the employee pinned columns already.
  const overflows = avail > 0 && tableMinWidth(widths, flexFloor) > avail + 1;

  // Смещения закреплённых столбцов (position: sticky) — по фактической ширине заголовков после отрисовки.
  const tableRef = useRef<HTMLTableElement>(null);
  const idsKey = ordered.map((column) => column.id).join(",");
  useLayoutEffect(() => {
    const element = tableRef.current;
    if (!element) return;
    const measure = () => {
      const next = contentWidths(element, idsKey.split(","));
      setNeeds((prev) => {
        const merged = { ...prev };
        let changed = false;
        for (const [id, width] of Object.entries(next)) {
          if (width > (prev[id] ?? 0)) {
            merged[id] = width;
            changed = true;
          }
        }
        return changed ? merged : prev;
      });
    };
    measure();
    // a cell may fill in later with its own data (stock, a hint button): measure again when the content changes
    const observer = new MutationObserver(measure);
    observer.observe(element, { childList: true, characterData: true, subtree: true });
    return () => {
      observer.disconnect();
    };
  }, [idsKey, shown]);
  const [offsets, setOffsets] = useState<Record<string, number>>({});
  const pinnedIds = ordered.filter((c) => c.getIsPinned() === "start").map((c) => c.id);
  const pinnedKey = pinnedIds.join(",");
  const widthKey = widths.join(",");
  useLayoutEffect(() => {
    const element = tableRef.current;
    if (!element || pinnedKey === "") {
      setOffsets((prev) => (Object.keys(prev).length === 0 ? prev : {}));
      return;
    }
    const heads = element.querySelectorAll<HTMLTableCellElement>(":scope > thead > tr > th");
    const next: Record<string, number> = {};
    let left = 0;
    pinnedKey.split(",").forEach((id, index) => {
      next[id] = left;
      left += heads[index]?.getBoundingClientRect().width ?? 0;
    });
    setOffsets((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next));
  }, [pinnedKey, widthKey]);

  // Ручки ширины — отдельным слоем над заголовком, по правой границе каждого столбца: внутри `<th>` их подпись вошла бы в
  // имя заголовка («Тема Ширина столбца «Тема»»), и экранный чтец повторял бы её на каждой ячейке.
  const [edges, setEdges] = useState<{ id: string; left: number; height: number }[]>([]);
  const orderKey = ordered.map((c) => c.id).join(",");
  useLayoutEffect(() => {
    const element = tableRef.current;
    if (!element) return;
    const measure = () => {
      const head = element.tHead;
      const next = [
        ...element.querySelectorAll<HTMLTableCellElement>(":scope > thead > tr > th"),
      ].map((th) => ({
        id: th.dataset.col ?? "",
        left: th.offsetLeft + th.offsetWidth,
        height: head?.offsetHeight ?? th.offsetHeight,
      }));
      setEdges((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, [orderKey, widthKey]);

  const save = useCallback(
    (patch: Partial<TableSettings>) => {
      update(key, patch);
    },
    [key, update],
  );

  const setWidth = useCallback(
    (id: string, width: number) => {
      const column = byId.get(id);
      const value = clamp(width, column?.minWidth ?? DEFAULT_MIN, column?.maxWidth ?? DEFAULT_MAX);
      save({ sizing: { ...state.columnSizing, [id]: value } });
    },
    [byId, save, state.columnSizing],
  );

  const headerCell = (id: string): HTMLTableCellElement | null =>
    tableRef.current?.querySelector<HTMLTableCellElement>(
      `:scope > thead > tr > th[data-col="${CSS.escape(id)}"]`,
    ) ?? null;

  const startDrag = (id: string) => (event: PointerEvent<HTMLDivElement>) => {
    const th = headerCell(id);
    if (!th) return;
    event.preventDefault();
    const handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId);
    const startX = event.clientX;
    const startWidth = th.getBoundingClientRect().width;
    let last = startWidth;
    const move = (e: globalThis.PointerEvent) => {
      last = startWidth + (e.clientX - startX);
      th.style.width = `${String(Math.round(last))}px`;
      const col = tableRef.current?.querySelector<HTMLTableColElement>(
        `:scope > colgroup > col:nth-child(${String(th.cellIndex + 1)})`,
      );
      if (col) col.style.width = `${String(Math.round(last))}px`;
    };
    const end = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", end);
      handle.removeEventListener("pointercancel", end);
      th.style.width = "";
      setWidth(id, last);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
  };

  /** Двойной щелчок по ручке — ширина по содержимому видимых строк (Fiori, AG Grid). */
  const fit = (id: string) => {
    const th = headerCell(id);
    const element = tableRef.current;
    if (!th || !element) return;
    const index = th.cellIndex;
    let need = th.scrollWidth;
    for (const row of element.querySelectorAll<HTMLTableRowElement>(":scope > tbody > tr")) {
      const cell = row.cells.item(index);
      if (cell) need = Math.max(need, cell.scrollWidth);
    }
    setWidth(id, need + 2);
  };

  /** «Уже» / «Шире» в «Столбцах» — смена ширины с клавиатуры, шагом KEY_STEP. */
  const step = (id: string, delta: number) => {
    const th = headerCell(id);
    // the shown width: a person column may be wider than its own
    const now =
      widths[ordered.findIndex((column) => column.id === id)] ??
      th?.getBoundingClientRect().width ??
      flexMin;
    setWidth(id, now + delta * KEY_STEP);
  };

  const kept = overflows && pinnedIds.length === 0 ? keptColumn(ordered, byId) : undefined;
  const stick = (column: Column<typeof features, Row>) =>
    column.id === kept
      ? { position: "sticky" as const, left: 0, zIndex: 1 }
      : column.getIsPinned() === "start" && column.id in offsets
        ? { position: "sticky" as const, left: offsets[column.id], zIndex: 1 }
        : undefined;

  const lastPinned = pinnedIds.at(-1) ?? kept;
  // On a narrow frame the kept column takes at most half of it, so the others can be reached; a word of a name that is
  // longer than half takes it up to two thirds rather than break.
  const keptMax = Math.max(
    Math.floor(avail / 2),
    Math.min(needs[kept ?? ""] ?? 0, Math.floor((avail * 2) / 3)),
  );
  const shownWidths =
    kept === undefined
      ? widths
      : widths.map((width, index) =>
          ordered[index]?.id === kept && (width ?? flexMin) > keptMax ? keptMax : width,
        );
  /** Закрепление ячейки столбца — одно и то же в строках и в итогах. */
  const pinned = (column: Column<typeof features, Row>) => ({
    "data-pinned": column.id === lastPinned ? ("last" as const) : undefined,
    style: stick(column),
  });
  // Уступившие место столбцы с `fold` показываются под первым — в порядке столбцов.
  const folded = state.columnOrder
    .filter((id) => state.autoHidden.includes(id))
    .map((id) => byId.get(id))
    .filter((def): def is DataColumn<Row> => def?.fold === true);
  // свёрнутые встают под главным столбцом: под узким «№» им негде стоять
  const foldAt = Math.max(
    0,
    ordered.findIndex((column) => byId.get(column.id)?.lead),
  );
  const labelAt = totals ? ordered.findIndex((column) => !(column.id in totals.cells)) : -1;

  if (asCards) {
    return (
      <div className="pf-dt" ref={rootRef}>
        <CardRows
          caption={caption}
          columns={state.columnOrder
            .filter((id) => !(id in state.columnVisibility) || state.autoHidden.includes(id))
            .map((id) => byId.get(id))
            .filter((def): def is DataColumn<Row> => def !== undefined)}
          rows={table.getRowModel().rows.map((row) => row.original)}
          rowKey={rowKey}
          groupBy={groupBy}
          totals={totals}
        />
      </div>
    );
  }

  const columnsMenu = (
    <ColumnsMenu
      columns={columns.map((column) => ({
        id: column.id,
        header: column.header,
        canHide: column.id !== firstId && column.hideable !== false,
      }))}
      order={state.columnOrder}
      hidden={Object.keys(state.columnVisibility).filter((id) => !state.autoHidden.includes(id))}
      pinned={pinnedIds}
      changed={saved !== EMPTY}
      onOrder={(order) => {
        save({ order });
      }}
      onHidden={(hidden) => {
        save({ hidden });
      }}
      onPinned={(pinned) => {
        save({ pinned });
      }}
      onWidth={step}
      onReset={() => {
        reset(key);
      }}
      inRow={Boolean(toolsTarget)}
    />
  );

  return (
    <div className="pf-dt" ref={rootRef}>
      {toolsTarget && !foreignSlot ? (
        createPortal(columnsMenu, toolsTarget)
      ) : toolsTarget === undefined || foreignSlot ? (
        <div className="pf-dt-tools">{columnsMenu}</div>
      ) : null}
      <ScrollRegion label={scrollLabel}>
        <div className="pf-dt-frame">
          <table
            ref={tableRef}
            className={["pf-fixed-table pf-dt-table", narrow && "pf-dt-narrow", className]
              .filter(Boolean)
              .join(" ")}
            style={{ minWidth: tableMinWidth(shownWidths, flexFloor) }}
          >
            <caption className="pf-sr-only">{caption}</caption>
            <TableCols widths={shownWidths} />
            <thead>
              <tr>
                {ordered.map((column) => {
                  const def = byId.get(column.id);
                  if (!def) return null;
                  const canSort = sortable(def) && !def.headerHidden;
                  const active = canSort && sort?.key === def.sortKey ? sort : null;
                  return (
                    <th
                      key={column.id}
                      scope="col"
                      data-col={column.id}
                      data-pinned={column.id === lastPinned ? "last" : undefined}
                      className={def.numeric ? "pf-col-num" : undefined}
                      style={stick(column)}
                      aria-sort={
                        canSort
                          ? active
                            ? active.dir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                          : undefined
                      }
                    >
                      {def.headerHidden ? (
                        <span className="pf-sr-only">{def.header}</span>
                      ) : canSort && def.sortKey ? (
                        <button
                          type="button"
                          className="pf-dt-sort"
                          onClick={() => {
                            changeSort(def.sortKey ?? "");
                          }}
                        >
                          <span className="pf-dt-sort-label">{def.header}</span>
                          {active ? (
                            <span className="pf-dt-sort-arrow" aria-hidden="true">
                              {active.dir === "asc" ? "↑" : "↓"}
                            </span>
                          ) : null}
                        </button>
                      ) : (
                        def.header
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {table.getRowModel().rows.map((row, index, all) => {
                const original = row.original;
                const before = all[index - 1]?.original;
                const continued =
                  groupBy !== undefined &&
                  before !== undefined &&
                  groupBy(before) === groupBy(original);
                const note = rowNote?.(original);
                const line = (
                  <tr
                    key={row.id}
                    {...rowAttrs?.(original)}
                    data-continued={continued || undefined}
                  >
                    {ordered.map((column, cellIndex) => {
                      const def = byId.get(column.id);
                      if (!def) return null;
                      const classes = [
                        def.numeric ? "pf-col-num" : "",
                        def.truncate ? "pf-cell-clip" : "",
                        def.wrap ? "pf-cell-wrap" : "",
                        def.person ? "pf-cell-person" : "",
                        def.cellClassName ?? "",
                      ]
                        .filter(Boolean)
                        .join(" ");
                      const Cell = def.rowHeader ? "th" : "td";
                      return (
                        <Cell
                          key={column.id}
                          scope={def.rowHeader ? "row" : undefined}
                          className={classes || undefined}
                          title={def.cellTitle?.(original)}
                          onMouseEnter={def.truncate ? showClipped : undefined}
                          {...pinned(column)}
                        >
                          {continued && def.group ? null : def.cell(original)}
                          {cellIndex === foldAt && folded.length > 0 ? (
                            // одна сетка на все пары: подписи в одном столбце, значения — от одного левого края
                            <div className="pf-dt-fold">
                              {folded.map((extra) =>
                                continued && extra.group ? null : (
                                  <div
                                    key={extra.id}
                                    className="pf-dt-fold-pair"
                                    data-fold={extra.id}
                                  >
                                    <span className="pf-hint">{extra.header}</span>
                                    <div>{extra.cell(original)}</div>
                                  </div>
                                ),
                              )}
                            </div>
                          ) : null}
                        </Cell>
                      );
                    })}
                  </tr>
                );
                if (!rowNote) return line;
                // The same shape with and without a remark: a row must not remount (and drop focus) when one appears.
                return (
                  <Fragment key={row.id}>
                    {line}
                    {note === null || note === undefined || note === false ? null : (
                      <tr className="pf-dt-note" data-note-of={row.id}>
                        <td colSpan={ordered.length}>
                          <div
                            className="pf-dt-note-body"
                            style={{ "--pf-dt-avail": `${String(avail - 32)}px` } as CSSProperties}
                          >
                            {note}
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
            {totals ? (
              <tfoot>
                <tr className="pf-dt-totals">
                  {ordered.map((column, index) => {
                    const def = byId.get(column.id);
                    if (!def) return null;
                    const value = totals.cells[column.id];
                    const Cell = index === labelAt ? "th" : "td";
                    return (
                      <Cell
                        key={column.id}
                        scope={index === labelAt ? "row" : undefined}
                        data-col={column.id}
                        className={def.numeric ? "pf-col-num" : undefined}
                        {...pinned(column)}
                      >
                        {index === labelAt ? totals.label : value}
                      </Cell>
                    );
                  })}
                </tr>
              </tfoot>
            ) : null}
          </table>
          {edges.map((edge, index) => {
            const def = byId.get(edge.id);
            if (!def) return null;
            return (
              <div
                key={edge.id}
                className="pf-dt-resize"
                // последняя ручка целиком внутри рамки: иначе её 4 px справа дают таблице лишнюю прокрутку
                style={{
                  left: edge.left - (index === edges.length - 1 ? 8 : 4),
                  height: edge.height,
                }}
                // только мышь: с клавиатуры ширину меняют «Уже» и «Шире» в «Столбцах» (подпись разделителя с именем
                // столбца путалась бы с полями формы и заголовком)
                aria-hidden="true"
                title={t("table.resize", { name: def.header })}
                onPointerDown={startDrag(edge.id)}
                onDoubleClick={() => {
                  fit(edge.id);
                }}
              />
            );
          })}
        </div>
      </ScrollRegion>
      {pageSize && pages > 1 ? (
        <Pagination
          className="pf-dt-pager"
          current={current}
          pageSize={pageSize}
          total={rows.length}
          showSizeChanger={false}
          size="small"
          aria-label={t("table.pages", { name: caption })}
          onChange={setPage}
        />
      ) : null}
    </div>
  );
}
