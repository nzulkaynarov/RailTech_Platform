import { Alert, Button, Form, type FormItemProps, Skeleton } from "antd";
import {
  cloneElement,
  type ReactElement,
  type ReactNode,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { ApiError } from "../api/errors";
import { isThrottled } from "../api/throttle";
import { useShownKey } from "../lib/useShownKey";
import { DataBlock, ListSkeleton } from "./DataBlock";
import { EmptyState } from "./EmptyState";
import { ThrottledState } from "./ThrottleState";

import "./form-parts.css";

/** Поле формы с видимой подписью (`label for`) и подсказкой под ним. */
export function FormField({
  id,
  label,
  hint,
  error,
  group = false,
  required = false,
  children,
}: {
  id: string;
  label: ReactNode;
  hint?: ReactNode;
  /** Причина отказа под самим полем; id — `<id>-error` */
  error?: ReactNode;
  /** Под подписью не одно поле, а группа (радиокнопки): подпись — не `label`, группа берёт имя из `<id>-label` */
  group?: boolean;
  /** Обязательное поле: у подписи видна звёздочка из CSS, текст подписи не меняется. Скринридеру обязательность сообщает `aria-required` самого поля, где оно допустимо (`Input`); у `Select` antd его не принимает (axe `aria-allowed-attr`), там остаются звёздочка и подсказка об ошибке */
  required?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="pf-fp-field">
      {group ? (
        <span className="pf-fp-label" id={`${id}-label`}>
          {label}
        </span>
      ) : (
        <label htmlFor={id} data-required={required || undefined}>
          {label}
        </label>
      )}
      {children}
      {error ? (
        <span className="pf-fp-error" id={`${id}-error`} role="alert">
          {error}
        </span>
      ) : null}
      {hint ? (
        <span className="pf-hint" id={`${id}-hint`}>
          {hint}
        </span>
      ) : null}
    </div>
  );
}

/** Пропсы Form.Item (значение, обработчики) — полю; связь с подписью, подсказкой и отказом — своя. */
function Bound({ control, own, ...injected }: { control: ReactElement<object>; own: object }) {
  return cloneElement(control, { ...injected, ...own });
}

/**
 * Поле формы antd на `FormField`: значение и проверки держит форма, а подпись, подсказка и отказ — общие. Своих
 * отступов у поля нет: их дают колонка (`pf-fp-stack`) или сетка полей.
 */
export function FormItemField({
  name,
  rules,
  label,
  hint,
  error,
  children,
}: {
  name: string | (string | number)[];
  rules?: FormItemProps["rules"];
  label: ReactNode;
  hint?: ReactNode;
  /** Отказ, который считает экран, а не проверки формы */
  error?: ReactNode;
  children: ReactElement<object>;
}) {
  const id = useId();
  return (
    <Form.Item noStyle shouldUpdate>
      {({ getFieldError }) => {
        const shown = error ?? getFieldError(name)[0];
        const described = [shown ? `${id}-error` : null, hint ? `${id}-hint` : null]
          .filter(Boolean)
          .join(" ");
        return (
          <FormField id={id} label={label} hint={hint} error={shown}>
            <Form.Item name={name} rules={rules} noStyle>
              <Bound
                control={children}
                own={{
                  id,
                  status: shown ? "error" : undefined,
                  "aria-invalid": shown ? true : undefined,
                  "aria-describedby": described || undefined,
                }}
              />
            </Form.Item>
          </FormField>
        );
      }}
    </Form.Item>
  );
}

/** Ошибка операции словами (`role="alert"`); текст готовит экран из кода и подкода ошибки. */
export function ErrorNote({
  message,
  children,
}: {
  message: string | null;
  /** Что сделать после отказа: кнопки внутри той же плашки, а не строкой под ней */
  children?: ReactNode;
}) {
  if (!message) return null;
  return (
    <Alert
      type="error"
      showIcon
      role="alert"
      message={message}
      description={children || undefined}
    />
  );
}

/** Таблица, прокручиваемая по горизонтали на узком экране: область доступна с клавиатуры (WCAG 2.1.1). */
export function ScrollRegion({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="pf-fp-scroll" role="region" tabIndex={0} aria-label={label}>
      {children}
    </div>
  );
}

/**
 * Действия блока (стандарт интерфейса §4): главная кнопка первой, затем вторичные; ширина по тексту, высота одна, зазор
 * 8 px, перенос на новую строку; на телефоне — столбиком во всю ширину. Кнопки `block` и свои зазоры не нужны.
 */
export function ActionRow({
  long = false,
  pairs = false,
  children,
}: {
  /** Кнопки, не входящие в блок одной строкой, стоят столбиком и одной ширины, а не переносятся вразнобой */
  long?: boolean;
  /** Много равноправных действий: на телефоне по две в ряд одной ширины (одинокая — во всю), а не высоким столбиком */
  pairs?: boolean;
  children: ReactNode;
}) {
  const row = (
    <div className={pairs ? "pf-fp-row pf-fp-actions pf-fp-pairs" : "pf-fp-row pf-fp-actions"}>
      {children}
    </div>
  );
  return long ? <StackWhenWrapped>{row}</StackWhenWrapped> : row;
}

/** Строки под кнопками (причина отказа): в счёт переноса не идут */
const ROW_NOTES = ".pf-disabled-reason, .pf-hint";

function stackIfWrapped(box: HTMLDivElement | null) {
  if (!box) return;
  box.classList.remove("pf-fp-stacked");
  const items = [...(box.firstElementChild?.children ?? [])].filter(
    (el): el is HTMLElement => el instanceof HTMLElement && !el.matches(ROW_NOTES),
  );
  const first = items[0];
  const last = items.at(-1);
  if (first && last && last.offsetTop >= first.offsetTop + first.offsetHeight) {
    box.classList.add("pf-fp-stacked");
  }
}

/** Ряд переносится — значит, не помещается: тогда столбик одной ширины. Одним CSS это не выразить: ширину задают подписи. */
function StackWhenWrapped({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    stackIfWrapped(ref.current);
  });
  useEffect(() => {
    const box = ref.current;
    if (!box) return;
    const observer = new ResizeObserver(() => {
      stackIfWrapped(box);
    });
    observer.observe(box);
    return () => {
      observer.disconnect();
    };
  }, []);
  return (
    <div ref={ref} className="pf-fp-actions-long">
      {children}
    </div>
  );
}

export interface ToggleItem {
  key: string;
  label: string;
  open: boolean;
  onToggle: (open: boolean) => void;
  content: ReactNode;
  danger?: boolean;
  disabled?: boolean;
  /** Полное имя кнопки для скринридера, когда одинаковых кнопок несколько */
  ariaLabel?: string;
}

/**
 * Несколько раскрывающихся действий в одном ряду кнопок; открыта одна форма, она стоит под рядом. Раз открытая форма
 * только прячется: введённое переживает переключение. Для другой записи задайте ряду другой `key`.
 */
export function ToggleRow({
  items,
  before,
  after,
  long = true,
  size,
}: {
  items: readonly ToggleItem[];
  /** Обычные кнопки того же ряда: перед раскрывающими и после них */
  before?: ReactNode;
  after?: ReactNode;
  /** `false` — ряд не складывается в столбик (маленькие кнопки строки документа) */
  long?: boolean;
  size?: "small";
}) {
  const id = useId();
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  if (items.length === 0 && !before && !after) return null;
  const toggle = (item: ToggleItem) => {
    const others = items.filter((other) => other.key !== item.key && other.open);
    setOpened((seen) => new Set([...seen, item.key, ...others.map((other) => other.key)]));
    if (!item.open) {
      for (const other of others) other.onToggle(false);
    }
    item.onToggle(!item.open);
  };
  return (
    <div className="pf-fp-form">
      <ActionRow long={long}>
        {before}
        {items.map((item) => (
          <Button
            key={item.key}
            danger={item.danger ?? false}
            disabled={item.disabled ?? false}
            size={size ?? "middle"}
            aria-label={item.ariaLabel}
            className={item.open ? "pf-fp-toggle-open" : ""}
            aria-expanded={item.open}
            aria-controls={item.open ? `${id}-${item.key}` : undefined}
            onClick={() => {
              toggle(item);
            }}
          >
            {item.label}
          </Button>
        ))}
        {after}
      </ActionRow>
      {items.map((item) =>
        item.open || opened.has(item.key) ? (
          <div key={item.key} id={`${id}-${item.key}`} hidden={!item.open}>
            {item.content}
          </div>
        ) : null,
      )}
    </div>
  );
}

/** Кнопка, раскрывающая форму под собой: вторичные действия не превращают панель в стену полей. */
export function ActionToggle({
  label,
  open,
  onToggle,
  danger = false,
  disabled = false,
  ariaLabel,
  hideWhenOpen = false,
  quiet = false,
  children,
}: {
  label: string;
  /** Полное имя кнопки для скринридера, когда одинаковых кнопок несколько («Отменить счёт СЧ-142») */
  ariaLabel?: string;
  open: boolean;
  onToggle: (open: boolean) => void;
  danger?: boolean;
  disabled?: boolean;
  /** Форма сама несёт «Отменить»: пока она открыта, кнопка-раскрывашка не дублирует заголовок формы */
  hideWhenOpen?: boolean;
  /** Не равное действие рядом с главным (второй счёт при черновике): кнопкой-ссылкой */
  quiet?: boolean;
  children: ReactNode;
}) {
  const regionId = useId();
  return (
    <div className="pf-fp-form">
      {hideWhenOpen && open ? null : (
        <div className="pf-fp-row pf-fp-actions">
          <Button
            type={quiet ? "link" : "default"}
            className={quiet ? "pf-fp-link" : undefined}
            danger={danger}
            disabled={disabled}
            aria-label={ariaLabel}
            aria-expanded={open}
            aria-controls={open ? regionId : undefined}
            onClick={() => {
              onToggle(!open);
            }}
          >
            {label}
          </Button>
        </div>
      )}
      {open ? <div id={regionId}>{children}</div> : null}
    </div>
  );
}

export interface QueryLike<T> {
  isPending: boolean;
  isError: boolean;
  error: unknown;
  data: T | undefined;
  refetch: () => unknown;
  /** Прежние данные на время загрузки с новыми условиями (`keepSamePathData`, UX-1c) */
  isPlaceholderData?: boolean;
  /** Ключ запроса (хуки orval отдают его): по нему список перестраивается при новых условиях */
  queryKey?: unknown;
}

export interface QueryStateLabels {
  retry: string;
  loadError: { title: string; text: string };
  unavailable: { title: string; text: string };
  forbidden: { title: string; text: string };
}

/**
 * Загрузка, «нет права» и сбой словами; данные получает функция-потомок. `level` — заголовок пустого состояния.
 * Скелетон — только при первой загрузке без данных (UX-1c, S8): при смене фильтра, вкладки и страницы видны прежние
 * данные (`isPlaceholderData`). `rows` — список: блок данных (`DataBlock`) с полосой загрузки поверх прежних строк и
 * скелетон высотой в страницу (`rows` — её размер).
 */
export function QueryState<T>({
  query,
  labels,
  level = 2,
  compact = false,
  rows,
  children,
}: {
  query: QueryLike<T>;
  labels: QueryStateLabels;
  level?: 2 | 3;
  compact?: boolean;
  rows?: number;
  children: (data: T) => ReactNode;
}) {
  const placeholder = query.isPlaceholderData === true;
  const shownKey = useShownKey(query.queryKey, placeholder);
  const content = queryContent({ query, labels, level, compact, rows, children });
  if (rows === undefined) return <>{content}</>;
  return (
    <DataBlock busy={placeholder} resetKey={shownKey}>
      {content}
    </DataBlock>
  );
}

function queryContent<T>({
  query,
  labels,
  level,
  compact,
  rows,
  children,
}: {
  query: QueryLike<T>;
  labels: QueryStateLabels;
  level: 2 | 3;
  compact: boolean;
  rows: number | undefined;
  children: (data: T) => ReactNode;
}): ReactNode {
  if (query.isPending) {
    return rows === undefined ? (
      <div data-pf-skeleton="">
        <Skeleton active paragraph={{ rows: 4 }} title={false} />
      </div>
    ) : (
      <ListSkeleton rows={rows} />
    );
  }
  // put off on a re-read: what is already shown stays as it was (the shell says the wait)
  if (query.data !== undefined && isThrottled(query.error)) return children(query.data);
  if (query.isError || query.data === undefined) {
    const error = query.error;
    if (isThrottled(error)) {
      return <ThrottledState error={error} retry={query.refetch} level={level} compact={compact} />;
    }
    const text =
      error instanceof ApiError && error.status === 403
        ? labels.forbidden
        : error instanceof ApiError && error.status >= 500
          ? labels.unavailable
          : labels.loadError;
    return (
      <EmptyState
        level={level}
        compact={compact}
        title={text.title}
        text={text.text}
        action={
          error instanceof ApiError && error.status === 403 ? undefined : (
            <Button
              onClick={() => {
                void query.refetch();
              }}
            >
              {labels.retry}
            </Button>
          )
        }
      />
    );
  }
  return children(query.data);
}
