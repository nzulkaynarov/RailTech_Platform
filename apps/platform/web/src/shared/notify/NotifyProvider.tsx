import { App, Button } from "antd";
import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  type HTMLAttributes,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";

import { CloseIcon } from "../ui/lucide";
import { watchPhoneWindows } from "./phoneToasts";

/** Всплывающее уведомление слоя: ключ дедуплицирует, `duration: 0` — остаётся, пока его не закроют. */
export interface PushOptions {
  key: string;
  title: string;
  text?: string | undefined;
  /** Секунды до автозакрытия; 0 — не закрывать само («требует вашего действия») */
  duration: number;
  /** Одна кнопка действия: открыть объект */
  action?: { label: string; onClick: () => void } | undefined;
  onClose?: (() => void) | undefined;
}

export interface Notify {
  success: (text: string) => void;
  info: (text: string) => void;
  warning: (text: string) => void;
  error: (text: string) => void;
  push: (options: PushOptions) => void;
  close: (key: string) => void;
}

const NotifyContext = createContext<Notify | null>(null);

const TOAST_SELECTOR = ".ant-notification-notice[data-toast-key]";

/** Таймер автозакрытия окна: стоит, пока на окне мышь или фокус клавиатуры (rc-notification паузит только по мыши). */
interface ToastTimer {
  remaining: number;
  startedAt: number | null;
  handle: number | null;
  close: () => void;
}

const toastKeyOf = (target: EventTarget | null): string | null =>
  target instanceof Element
    ? (target.closest<HTMLElement>(TOAST_SELECTOR)?.dataset["toastKey"] ?? null)
    : null;

/**
 * Единый слой уведомлений Платформы (УВЕД-1): короткие подтверждения («Сохранено») и всплывающие уведомления о событиях идут
 * только отсюда. `antd` `message` и `notification` вне `src/shared/notify` не используются (ui-guards/notify-layer.test.ts).
 * Внизу справа, левее открытой правой панели (`--pf-toast-inset`, стили — styles/toast.css); на телефоне — внизу над панелью модулей, без сжатия экрана и не поверх окон (phoneToasts).
 */
export function NotifyProvider({ children }: { children: ReactNode }) {
  const { message, notification } = App.useApp();
  const { t } = useTranslation("shell");
  const closeLabel = t("panel.close");
  const timers = useRef(new Map<string, ToastTimer>());
  const hover = useRef<string | null>(null);
  const focus = useRef<string | null>(null);
  // A phone window is open: the stack is hidden and nothing counts down (phoneToasts)
  const held = useRef(false);

  useEffect(() => {
    const run = (key: string, timer: ToastTimer) => {
      if (timer.handle !== null || timer.remaining <= 0) return;
      timer.startedAt = Date.now();
      timer.handle = window.setTimeout(timer.close, timer.remaining);
      timers.current.set(key, timer);
    };
    const hold = (timer: ToastTimer) => {
      if (timer.handle === null) return;
      window.clearTimeout(timer.handle);
      timer.handle = null;
      timer.remaining -= Date.now() - (timer.startedAt ?? Date.now());
    };
    const sync = () => {
      for (const [key, timer] of timers.current) {
        if (held.current || hover.current === key || focus.current === key) hold(timer);
        else run(key, timer);
      }
    };
    const onOver = (e: Event) => {
      hover.current = toastKeyOf(e.target);
      sync();
    };
    const onIn = (e: Event) => {
      focus.current = toastKeyOf(e.target);
      sync();
    };
    const onOut = (e: Event) => {
      if (e.type === "focusout") focus.current = toastKeyOf((e as FocusEvent).relatedTarget);
      else hover.current = toastKeyOf((e as MouseEvent).relatedTarget);
      sync();
    };
    document.addEventListener("mouseover", onOver);
    document.addEventListener("mouseout", onOut);
    document.addEventListener("focusin", onIn);
    document.addEventListener("focusout", onOut);
    const unwatch = watchPhoneWindows((next) => {
      held.current = next;
      sync();
    });
    const all = timers.current;
    return () => {
      unwatch();
      document.removeEventListener("mouseover", onOver);
      document.removeEventListener("mouseout", onOut);
      document.removeEventListener("focusin", onIn);
      document.removeEventListener("focusout", onOut);
      for (const timer of all.values()) hold(timer);
      all.clear();
    };
  }, []);

  const value = useMemo<Notify>(
    () => ({
      success: (text) => void message.success(text),
      info: (text) => void message.info(text),
      warning: (text) => void message.warning(text),
      error: (text) => void message.error(text),
      push: ({ key, title, text, duration, action, onClose }) => {
        const old = timers.current.get(key);
        if (old?.handle != null) window.clearTimeout(old.handle);
        timers.current.delete(key);
        if (duration > 0) {
          const timer: ToastTimer = {
            remaining: duration * 1000,
            startedAt: null,
            handle: null,
            close: () => {
              timers.current.delete(key);
              notification.destroy(key);
              onClose?.();
            },
          };
          timers.current.set(key, timer);
          // окно, под которым уже мышь или фокус, сразу ставится на паузу
          if (!held.current && hover.current !== key && focus.current !== key) {
            timer.startedAt = Date.now();
            timer.handle = window.setTimeout(timer.close, timer.remaining);
          }
        }
        notification.open({
          key,
          message: title,
          description: text,
          // автозакрытие — собственным таймером выше (пауза по мыши и по фокусу)
          duration: 0,
          placement: "bottomRight",
          // antd names the close button «Close»: the object replaces that name, so it carries the icon as well
          closable: {
            "aria-label": closeLabel,
            // a named `<a>` without a link needs the role, or the name is prohibited (axe)
            // spread: antd types only the `aria-*` keys, rc-notification passes `role` through as well
            ...{ role: "button" },
            closeIcon: (
              <span className="ant-notification-notice-close-x">
                <CloseIcon className="ant-notification-notice-close-icon" />
              </span>
            ),
          },
          props: { "data-toast-key": key } as HTMLAttributes<HTMLDivElement>,
          ...(action
            ? {
                actions: (
                  <Button
                    type="primary"
                    size="small"
                    onClick={() => {
                      action.onClick();
                      notification.destroy(key);
                    }}
                  >
                    {action.label}
                  </Button>
                ),
              }
            : {}),
          onClose: () => {
            const timer = timers.current.get(key);
            if (timer?.handle != null) window.clearTimeout(timer.handle);
            timers.current.delete(key);
            onClose?.();
          },
        });
      },
      close: (key) => {
        const timer = timers.current.get(key);
        if (timer?.handle != null) window.clearTimeout(timer.handle);
        timers.current.delete(key);
        notification.destroy(key);
      },
    }),
    [message, notification, closeLabel],
  );
  return <NotifyContext.Provider value={value}>{children}</NotifyContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components -- хук рядом со своим провайдером
export function useNotify(): Notify {
  const value = useContext(NotifyContext);
  if (!value) throw new Error("Уведомления недоступны вне оболочки приложения");
  return value;
}
