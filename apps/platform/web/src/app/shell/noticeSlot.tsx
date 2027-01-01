import { type ReactNode, createContext, useContext } from "react";
import { createPortal } from "react-dom";

/**
 * Одно место сообщений экрана — над содержимым, выше баннера настройки (SETUP-BANNER-1): предупреждение важнее настройки и
 * под содержимое не уезжает. Экран кладёт свои строки сюда; вне каркаса они остаются на месте.
 */
export const NoticeSlotContext = createContext<HTMLElement | null>(null);

export function ShellNotice({ children }: { children: ReactNode }) {
  const slot = useContext(NoticeSlotContext);
  return slot ? createPortal(children, slot) : <>{children}</>;
}
