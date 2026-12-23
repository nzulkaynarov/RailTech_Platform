import { useEffect, useState } from "react";
import { NavigationType, useLocation, useNavigationType } from "react-router";

/**
 * Одно правило для всего, что встаёт над содержимым по своему ответу API (баннер настройки, полосы «Главной»): успело к
 * показу экрана — сверху; опоздало — под содержимым, готовый экран не двигается (UX-1c, UX-2b, HOME-SHIFT-1).
 */

/** Сколько экран ждёт такие ответы, прежде чем показаться без них. */
export const SETUP_WAIT_MS = 1200;

/** Ответы пришли (`pending` снят) или ждать их дольше не будем: экран можно показывать. */
export function useKnownWithin(pending: boolean): boolean {
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setWaited(true);
    }, SETUP_WAIT_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, []);
  return !pending || waited;
}

const RELEASED = "\u0000released";

/**
 * Экран уже показан (`shown`), а блока ещё нет (`pending`): на этом адресе блок ставится под содержимым. После перехода на
 * другой адрес он снова сверху, в том числе при возврате.
 */
export function useLateOnPath(shown: boolean, pending: boolean): boolean {
  const { pathname } = useLocation();
  const navigationType = useNavigationType();
  const [latePath, setLatePath] = useState<string | null>(null);
  // Состояние от прошлых отрисовок (react.dev «storing information from previous renders»): адрес, на котором экран
  // показали без ответа, и уход с него.
  if (latePath === null && shown && pending) {
    setLatePath(pathname);
  } else if (latePath !== null && latePath !== RELEASED && latePath !== pathname) {
    // Перенаправление (`replace`: «/dashboard» → «/dashboard/queue») — тот же показанный экран, а не переход человека
    // (НЕСТАБ-1): блок остаётся под экраном; иначе он перепрыгивал наверх и сдвигал готовый экран.
    setLatePath(navigationType === NavigationType.Replace ? pathname : RELEASED);
  }
  return latePath === pathname;
}

/** Признаки «экран ещё грузится» внутри рабочей области: скелетон блока данных, скелетон счётчика, блок с `aria-busy`. */
const BUSY_SELECTOR = '[data-pf-skeleton], .pf-counter-skel, [aria-busy="true"]';
/** Предел ожидания, пока экран над поздним блоком доедет: дольше — блок всё равно показывается. */
export const LATE_BANNER_SETTLE_MS = 5000;

/**
 * Поздний блок (под экраном) показывается, когда экран над ним перестал грузиться: пока блоки данных выше показывают
 * скелетон, их рост по ответам API сдвигал бы его вниз (layout-shift, НЕСТАБ-1: при медленном устройстве чек-лист
 * отвечает позже предела, а данные экрана — ещё позже). `active` — блок вообще нужен в конце экрана.
 */
export function useScreenSettled(active: boolean): boolean {
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    if (!active) return;
    const root = document.getElementById("main-content");
    let frame = 0;
    const check = () => {
      frame = 0;
      if (root === null || root.querySelector(BUSY_SELECTOR) === null) setSettled(true);
    };
    const schedule = () => {
      if (frame === 0) frame = window.requestAnimationFrame(check);
    };
    const observer = new MutationObserver(schedule);
    if (root)
      observer.observe(root, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: ["aria-busy"],
      });
    const cap = window.setTimeout(() => {
      setSettled(true);
    }, LATE_BANNER_SETTLE_MS);
    schedule();
    return () => {
      observer.disconnect();
      window.clearTimeout(cap);
      if (frame !== 0) window.cancelAnimationFrame(frame);
    };
  }, [active]);
  return settled;
}
