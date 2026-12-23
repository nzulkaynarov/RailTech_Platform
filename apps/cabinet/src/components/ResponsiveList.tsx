import { Fragment, useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode, type RefObject } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { DESKTOP_QUERY, useMediaQuery } from '@/hooks/useMediaQuery';
import { FOCUSED_ROW, useFocusedRow } from '@/lib/focusedRow';
import { cn } from '@/lib/utils';

/**
 * Адаптивный список (по образцу B2B `ResponsiveDataTable`): таблица от `lg`, ниже — карточки
 * «подпись: значение», чтобы на 390 px ничего не уезжало вбок. Отрисовывается одна раскладка
 * (media-запрос), а не обе со скрытием — в дереве доступности нет дублей.
 *
 * Клавиатура: строка открывается настоящей ссылкой в заголовке (`rowHref`) — Tab + Enter; клик мышью
 * по любой части строки ведёт туда же (кроме кликов по кнопкам и ссылкам внутри). На карточке ссылка
 * растянута на всю карточку, действия лежат поверх неё.
 */
export interface ListColumn<T> {
  id: string;
  header: string;
  cell: (row: T) => ReactNode;
  /** Классы ячейки и заголовка таблицы (`text-right`, ширина). */
  className?: string;
  /** Значение не обрезается ни на одной ступени сжатия (пилюля статуса): колонка не отдаёт ширину. */
  whole?: boolean;
  /** Не показывать в карточке телефона (например, повтор заголовка). */
  mobileHidden?: boolean;
  /** Строка, у которой колонка не имеет смысла (остаток отменённого счёта): в карточке нет и подписи. */
  emptyFor?: (row: T) => boolean;
}

export interface ResponsiveListProps<T> {
  /** Подпись списка для экранных дикторов (`aria-label` таблицы / списка карточек). */
  label: string;
  rows: T[];
  getRowId: (row: T) => string | number;
  /**
   * Заголовок строки: первая колонка таблицы и шапка карточки. `className` — классы ячейки таблицы (по умолчанию
   * `min-w-48` под суть запроса; короткому номеру счёта столько не нужно — таблица на 1280 без прокрутки вбок).
   */
  title: { header: string; cell: (row: T) => ReactNode; className?: string };
  /** Куда ведёт строка; без него строка не кликабельна. */
  rowHref?: (row: T) => string;
  columns: ListColumn<T>[];
  /** Действия строки (кнопки) — последняя колонка таблицы и низ карточки. */
  actions?: { header: string; cell: (row: T) => ReactNode };
  /**
   * Full-width block under the row (payment proofs of an invoice): a second table row over all columns, on the phone —
   * a block of the card. `null` — the row has none.
   */
  detail?: (row: T) => ReactNode;
  rowClassName?: (row: T) => string | undefined;
}

const INTERACTIVE = 'a, button, input, select, textarea, label, [role="button"], [role="checkbox"]';

function fromControl(event: MouseEvent): boolean {
  const target = event.target as Element | null;
  const control = target?.closest(INTERACTIVE);
  return Boolean(control && control !== event.currentTarget);
}

export function ResponsiveList<T>(props: ResponsiveListProps<T>) {
  const desktop = useMediaQuery(DESKTOP_QUERY);
  return desktop ? <DesktopTable {...props} /> : <MobileCards {...props} />;
}

function TitleLink({ href, children, stretched }: { href?: string; children: ReactNode; stretched?: boolean }) {
  if (!href) return <>{children}</>;
  return (
    <Link
      to={href}
      className={cn(
        'rounded-sm font-medium text-foreground underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring',
        stretched && 'after:absolute after:inset-0 after:rounded-lg after:content-[""] focus-visible:ring-0 focus-visible:after:ring-2 focus-visible:after:ring-ring',
      )}
    >
      {children}
    </Link>
  );
}

/**
 * КАБ-ДЕЙСТВИЯ · таблица всегда укладывается в ширину области (без прокрутки вбок), ничего не лежит под соседней
 * колонкой. Обычные ячейки переносятся по словам (не больше трёх строк, дальше — многоточие), ячейки с
 * `whitespace-nowrap` (даты, суммы) остаются в одну строку с потолком ширины и многоточием; полное значение обрезанной
 * ячейки — в подсказке при наведении (`title`). Заголовки колонок не обрезаются. Кнопки колонки «Действия» стоят в
 * один ряд: место им уступают ячейки с текстом (ui-standard §16.3).
 */
const ACTIONS_CELL = 'text-right';
const ACTIONS_CELL_HEAD = 'text-right';

type Squeeze = 0 | 1 | 2 | 3;

/**
 * Таблица сначала раскладывается по содержимому (демо и обычные данные видны целиком). Если она всё же шире области —
 * ступень 1: ячейки «в одну строку» (даты, суммы) переносятся по пробелам (число внутри не рвётся); если и этого мало — ступень 2:
 * все ячейки данных делят оставшуюся ширину (`max-w-0`), длинное уходит в многоточие (суммы и даты — тоже); ступень 3, последняя:
 * кнопки действий встают в два ряда (до неё они всегда в одном). Ступень сбрасывается при смене ширины области и набора строк —
 * и измеряется заново.
 */
function useSqueeze(rows: unknown): { ref: RefObject<HTMLDivElement>; level: Squeeze } {
  const ref = useRef<HTMLDivElement>(null);
  const [level, setLevel] = useState<Squeeze>(0);
  const width = useRef(0);
  const [tick, setTick] = useState(0);
  const [measure, setMeasure] = useState(0);
  // новые строки или другая ширина области — измерять с нуля (состояние подправляется при рендере, не в эффекте)
  const [seen, setSeen] = useState({ rows, tick });
  if (seen.rows !== rows || seen.tick !== tick) {
    setSeen({ rows, tick });
    setLevel(0);
  }
  useLayoutEffect(() => {
    const container = ref.current?.querySelector<HTMLElement>('[data-slot="table-container"]');
    if (level < 3 && container && container.scrollWidth > container.clientWidth + 1) setLevel((level + 1) as Squeeze);
  }, [level, measure, seen]);
  useEffect(() => {
    const node = ref.current;
    if (!node || typeof ResizeObserver === 'undefined') return undefined;
    // ширина области изменилась — раскладка заново с нулевой ступени; таблица выросла от нового содержимого — только измерить
    const area = new ResizeObserver(([entry]) => {
      const next = Math.round(entry.contentRect.width);
      if (next !== width.current) {
        width.current = next;
        setTick((t) => t + 1);
      }
    });
    const table = new ResizeObserver(() => setMeasure((m) => m + 1));
    area.observe(node);
    const tableNode = node.querySelector('table');
    if (tableNode) table.observe(tableNode);
    return () => {
      area.disconnect();
      table.disconnect();
    };
  }, []);
  return { ref, level };
}

/** Обрезанное значение (многоточие или `line-clamp`) получает подсказку с полным текстом — только когда оно реально обрезано. */
function showFullText(event: MouseEvent<HTMLElement>): void {
  const el = event.currentTarget;
  const clipped = el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1;
  if (clipped) el.title = (el.textContent ?? '').trim();
  else el.removeAttribute('title');
}

function Clip({ wrap, children }: { wrap: boolean; children: ReactNode }) {
  return (
    <div
      data-slot="clip"
      onMouseEnter={showFullText}
      // 4 px below the last line: an underline of a link there is painted outside the line box and would be cut.
      // In the clamped cell the room is a block after the content, so it never uncovers a fourth line.
      className={cn('-mb-1 min-w-0', wrap ? "line-clamp-3 break-words after:block after:h-1 after:content-['']" : 'truncate pb-1')}
    >
      {children}
    </div>
  );
}

function DesktopTable<T>({ label, rows, getRowId, title, rowHref, columns, actions, detail, rowClassName }: ResponsiveListProps<T>) {
  const navigate = useNavigate();
  const focus = useFocusedRow();
  const { ref, level } = useSqueeze(rows);
  const shrink = level >= 2 ? 'max-w-0' : undefined;
  return (
    <div ref={ref} className="rounded-lg border bg-card">
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            <TableHead className="whitespace-normal">{title.header}</TableHead>
            {columns.map((column) => (
              <TableHead key={column.id} className={cn('whitespace-normal', column.className)}>
                {column.header}
              </TableHead>
            ))}
            {actions ? <TableHead className={ACTIONS_CELL_HEAD}>{actions.header}</TableHead> : null}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => {
            const href = rowHref?.(row);
            const detailNode = detail?.(row);
            return (
              <Fragment key={getRowId(row)}>
              <TableRow
                data-focused-row={focus === String(getRowId(row)) ? 'true' : undefined}
                aria-current={focus === String(getRowId(row)) ? 'true' : undefined}
                className={cn(href && 'cursor-pointer', detailNode && 'border-b-0', rowClassName?.(row), focus === String(getRowId(row)) && FOCUSED_ROW)}
                onClick={href ? (event) => !fromControl(event) && navigate(href) : undefined}
              >
                <TableCell className={cn('min-w-40 whitespace-normal', title.className, shrink)}>
                  <Clip wrap>
                    <TitleLink href={href}>{title.cell(row)}</TitleLink>
                  </Clip>
                </TableCell>
                {columns.map((column) => {
                  const nowrapColumn = /whitespace-nowrap/.test(column.className ?? '');
                  const wrap = level === 1 || !nowrapColumn;
                  return (
                    <TableCell key={column.id} className={cn(column.className, wrap && 'whitespace-normal', !column.whole && shrink)}>
                      <Clip wrap={wrap}>{column.cell(row)}</Clip>
                    </TableCell>
                  );
                })}
                {actions ? (
                  <TableCell className={ACTIONS_CELL}>
                    <div data-slot="row-actions" className={cn('flex items-center justify-end gap-2', level === 3 && 'ml-auto max-w-64 flex-wrap [&>div]:flex-wrap [&>div]:justify-end')}>
                      {actions.cell(row)}
                    </div>
                  </TableCell>
                ) : null}
              </TableRow>
              {detailNode ? (
                <TableRow data-slot="row-detail" className={cn(rowClassName?.(row), focus === String(getRowId(row)) && 'bg-accent/60')}>
                  <TableCell colSpan={1 + columns.length + (actions ? 1 : 0)} className="pt-0 pb-3 whitespace-normal">
                    {detailNode}
                  </TableCell>
                </TableRow>
              ) : null}
              </Fragment>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

function MobileCards<T>({ label, rows, getRowId, title, rowHref, columns, actions, detail, rowClassName }: ResponsiveListProps<T>) {
  const focus = useFocusedRow();
  return (
    <ul aria-label={label} className="flex flex-col gap-3">
      {rows.map((row) => {
        const href = rowHref?.(row);
        const actionNodes = actions?.cell(row);
        const detailNode = detail?.(row);
        return (
          <li
            key={getRowId(row)}
            data-focused-row={focus === String(getRowId(row)) ? 'true' : undefined}
            aria-current={focus === String(getRowId(row)) ? 'true' : undefined}
            className={cn(
              'group/card relative flex min-w-0 flex-col gap-2 rounded-lg border bg-card p-4',
              rowClassName?.(row),
              focus === String(getRowId(row)) && FOCUSED_ROW,
            )}
          >
            <div className="min-w-0 text-sm [overflow-wrap:anywhere] group-has-[[data-slot=card-actions]>[aria-haspopup=menu]:only-child]/card:pr-12 [&_*]:whitespace-normal">
              <TitleLink href={href} stretched>
                {title.cell(row)}
              </TitleLink>
            </div>
            {columns
              .filter((column) => !column.mobileHidden && !column.emptyFor?.(row))
              .map((column) => (
                <div key={column.id} className="flex min-w-0 items-baseline justify-between gap-3">
                  <span className="shrink-0 text-xs text-muted-foreground">{column.header}</span>
                  {/* every line of a value ends at the card's right edge, whatever alignment the cell has in the table */}
                  <span data-slot="card-value" className="min-w-0 text-right text-sm [overflow-wrap:anywhere] [&_*]:text-right! [&_*]:whitespace-normal [&_.flex-col]:items-end [&_.flex-wrap:not(.flex-col)]:justify-end">
                    {column.cell(row)}
                  </span>
                </div>
              ))}
            {detailNode ? <div className="relative z-10 min-w-0 border-t pt-3">{detailNode}</div> : null}
            {actionNodes ? (
              // two or more buttons with a menu do not fit one line of a phone: a column of one width, the menu beside the last
              // one (the visual order stays the DOM order). A menu alone takes no line of its own: it stands beside the title
              <div data-slot="card-actions" className="relative z-10 flex flex-wrap justify-end gap-2 border-t pt-3 has-[>[aria-haspopup=menu]:only-child]:absolute has-[>[aria-haspopup=menu]:only-child]:top-2 has-[>[aria-haspopup=menu]:only-child]:right-2 has-[>[aria-haspopup=menu]:only-child]:border-t-0 has-[>[aria-haspopup=menu]:only-child]:pt-0 has-[>:nth-child(3)]:grid has-[>:nth-child(3)]:grid-cols-[minmax(0,1fr)_2rem] has-[>:nth-child(3)]:*:col-start-1 has-[>:nth-child(3)]:[&>[aria-haspopup=menu]]:col-start-2">
                {actionNodes}
              </div>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
