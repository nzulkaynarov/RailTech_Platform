import { useEffect, useRef, type MouseEvent, type ReactNode } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';

import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { DESKTOP_QUERY, useMediaQuery } from '@/hooks/useMediaQuery';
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
  /** Не показывать в карточке телефона (например, повтор заголовка). */
  mobileHidden?: boolean;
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
  rowClassName?: (row: T) => string | undefined;
}

const INTERACTIVE = 'a, button, input, select, textarea, label, [role="button"], [role="checkbox"]';

function fromControl(event: MouseEvent): boolean {
  const target = event.target as Element | null;
  const control = target?.closest(INTERACTIVE);
  return Boolean(control && control !== event.currentTarget);
}

/** Классы выделенной строки (`?focus=<id>` — ссылка уведомления колокольчика и `start_param` Mini App, NOTIFY-2). */
const FOCUSED_ROW = 'ring-2 ring-primary ring-inset bg-accent/60';

/**
 * Строка из `?focus=<id>`: выделена и прокручена в видимую область один раз, когда список отрисован. Нет такой строки
 * (объект скрыт, ещё не выставлен) — просто список.
 */
function useFocusedRow(): string | null {
  const [params] = useSearchParams();
  const focus = params.get('focus');
  const scrolled = useRef<string | null>(null);
  useEffect(() => {
    if (!focus || scrolled.current === focus) return;
    const row = document.querySelector<HTMLElement>('[data-focused-row="true"]');
    if (!row) return;
    scrolled.current = focus;
    row.scrollIntoView?.({ block: 'center' });
  });
  return focus;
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
 * КАБ-ДЕЙСТВИЯ · действия строки всегда видны целиком (ui-standard §16.3): ячейка прижата к правому краю и не уезжает
 * при горизонтальной прокрутке таблицы, кнопки при нехватке места переносятся на вторую строку, а не обрезаются.
 */
const ACTIONS_CELL = 'sticky right-0 z-10 bg-card text-right whitespace-normal shadow-[-8px_0_8px_-8px_rgb(0_0_0/0.12)]';
const ACTIONS_CELL_HEAD = 'sticky right-0 z-10 bg-card text-right';

function DesktopTable<T>({ label, rows, getRowId, title, rowHref, columns, actions, rowClassName }: ResponsiveListProps<T>) {
  const navigate = useNavigate();
  const focus = useFocusedRow();
  return (
    <div className="rounded-lg border bg-card">
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            <TableHead>{title.header}</TableHead>
            {columns.map((column) => (
              <TableHead key={column.id} className={column.className}>
                {column.header}
              </TableHead>
            ))}
            {actions ? <TableHead className={ACTIONS_CELL_HEAD}>{actions.header}</TableHead> : null}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => {
            const href = rowHref?.(row);
            return (
              <TableRow
                key={getRowId(row)}
                data-focused-row={focus === String(getRowId(row)) ? 'true' : undefined}
                aria-current={focus === String(getRowId(row)) ? 'true' : undefined}
                className={cn(href && 'cursor-pointer', rowClassName?.(row), focus === String(getRowId(row)) && FOCUSED_ROW)}
                onClick={href ? (event) => !fromControl(event) && navigate(href) : undefined}
              >
                <TableCell className={cn('min-w-48 whitespace-normal', title.className)}>
                  <TitleLink href={href}>{title.cell(row)}</TitleLink>
                </TableCell>
                {columns.map((column) => (
                  <TableCell key={column.id} className={column.className}>
                    {column.cell(row)}
                  </TableCell>
                ))}
                {actions ? (
                  <TableCell className={ACTIONS_CELL}>
                    <div data-slot="row-actions" className="ml-auto flex max-w-80 flex-wrap items-center justify-end gap-2">
                      {actions.cell(row)}
                    </div>
                  </TableCell>
                ) : null}
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

function MobileCards<T>({ label, rows, getRowId, title, rowHref, columns, actions, rowClassName }: ResponsiveListProps<T>) {
  const focus = useFocusedRow();
  return (
    <ul aria-label={label} className="flex flex-col gap-3">
      {rows.map((row) => {
        const href = rowHref?.(row);
        const actionNodes = actions?.cell(row);
        return (
          <li
            key={getRowId(row)}
            data-focused-row={focus === String(getRowId(row)) ? 'true' : undefined}
            aria-current={focus === String(getRowId(row)) ? 'true' : undefined}
            className={cn(
              'relative flex min-w-0 flex-col gap-2 rounded-lg border bg-card p-4',
              rowClassName?.(row),
              focus === String(getRowId(row)) && FOCUSED_ROW,
            )}
          >
            <div className="min-w-0 text-sm break-words">
              <TitleLink href={href} stretched>
                {title.cell(row)}
              </TitleLink>
            </div>
            {columns
              .filter((column) => !column.mobileHidden)
              .map((column) => (
                <div key={column.id} className="flex min-w-0 items-baseline justify-between gap-3">
                  <span className="shrink-0 text-xs text-muted-foreground">{column.header}</span>
                  <span className="min-w-0 text-right text-sm break-words">{column.cell(row)}</span>
                </div>
              ))}
            {actionNodes ? (
              <div className="relative z-10 flex flex-wrap justify-end gap-2 border-t pt-3">{actionNodes}</div>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
