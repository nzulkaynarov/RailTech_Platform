import { useEffect, useState } from "react";
import { NavigationType, useLocation, useNavigationType } from "react-router";

/**
 * Одно правило для всего, что встаёт над содержимым по своему ответу API (баннер настройки, полосы «Главной»): место
 * решается к показу экрана и только сверху. Не успело — на этом экране блока нет, он появится со следующего перехода;
 * готовый экран не двигается и под содержимое блок не уезжает (UX-1c, HOME-SHIFT-1, SETUP-BANNER-1).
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

/**
 * Экран уже показан (`shown`), а показать в блоке было нечего (`absent`): на этом адресе блок не вставляется. Другой адрес —
 * решаем заново; перенаправление (`replace`: «/dashboard» → «/dashboard/queue») — тот же экран (НЕСТАБ-1).
 */
export function useHeldBack(shown: boolean, absent: boolean): boolean {
  const { pathname } = useLocation();
  const navigationType = useNavigationType();
  const [screen, setScreen] = useState<{ path: string; held: boolean } | null>(null);
  // Состояние от прошлых отрисовок (react.dev «storing information from previous renders»)
  if (shown && screen?.path !== pathname) {
    setScreen({
      path: pathname,
      held: screen !== null && navigationType === NavigationType.Replace ? screen.held : absent,
    });
  }
  return screen?.path === pathname && screen.held;
}
