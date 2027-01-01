import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useLayoutEffect,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { useLocation } from "react-router";

/**
 * Одно место сообщений экрана — над содержимым, выше баннера настройки (SETUP-BANNER-1): предупреждение важнее настройки и
 * под содержимое не уезжает. Экран кладёт свои строки сюда; вне каркаса они остаются на месте. Пока строки экрана
 * неизвестны, каркас не показывает то, что стоит под ними: видимое потом не сдвигается.
 */
export const NoticeSlotContext = createContext<HTMLElement | null>(null);

type Report = (state: { path: string; known: boolean } | null) => void;
export const NoticeReportContext = createContext<Report | null>(null);

/** Адреса экранов со своими строками над баннером («Задачи» и входы, которые на них ведут). */
const NOTICE_SCREENS = ["/", "/dashboard", "/dashboard/queue"];

/**
 * Каркас: ждать ли строки экрана на этом адресе (`pending`). `expected` — экран вообще откроется этому сотруднику.
 */
export function useNoticeGate(expected: boolean): { pending: boolean; report: Report } {
  const { pathname } = useLocation();
  const [state, setState] = useState<{ path: string; known: boolean } | null>(null);
  const report = useCallback<Report>((next) => {
    setState(next);
  }, []);
  const pending =
    expected && NOTICE_SCREENS.includes(pathname) && !(state?.path === pathname && state.known);
  return { pending, report };
}

/** Экран: его строки известны (или ждать их дольше не будут). До отрисовки кадра, а не после. */
export function useReportNotices(known: boolean): void {
  const report = useContext(NoticeReportContext);
  const { pathname } = useLocation();
  useLayoutEffect(() => {
    report?.({ path: pathname, known });
    return () => {
      report?.(null);
    };
  }, [report, pathname, known]);
}

export function ShellNotice({ children }: { children: ReactNode }) {
  const slot = useContext(NoticeSlotContext);
  return slot ? createPortal(children, slot) : <>{children}</>;
}
