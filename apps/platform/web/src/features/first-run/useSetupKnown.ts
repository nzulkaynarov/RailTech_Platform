import { useEffect, useState } from "react";
import { NavigationType, useLocation, useNavigationType } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useBannerHidden } from "./hidden";
import { useSetupProgress } from "./useSetupProgress";

/**
 * Известно ли, нужен ли баннер «Настройка Платформы» (UX-1c, аудит 2026-10-30, S10). Пока чек-лист администратора не
 * ответил, рабочая область не показывается (`visibility: hidden`, экран уже грузит свои данные), чтобы баннер (~95 px)
 * не вставился над готовым экраном и не столкнул его вниз. Не администратору, при скрытом до завтра баннере и после
 * ответа (или сбоя — тогда баннера нет) — известно сразу. «Ответ» — все запросы, из которых баннер строится (чек-лист,
 * обзор «Сервисов», адрес кабинета, права подписи): иначе при медленной сети чек-лист ответил, а обзор ещё нет, экран
 * открылся, и баннер встал над ним (НЕСТАБ-1). Запрос общий с баннером и пунктом меню (тот же кэш).
 * Предел ожидания — `SETUP_WAIT_MS`: чек-лист завис (медленный BFF или CRM, сеть) — экран показывается без него, а баннер,
 * если придёт позже, встаёт под экраном этого адреса, а не над ним (`useLateSetupBanner`, UX-2b): готовый экран не
 * сдвигается; со следующего перехода баннер — на своём месте сверху.
 */
export const SETUP_WAIT_MS = 1200;

export function useSetupKnown(): boolean {
  const { me } = useAuth();
  const allowed = canEdit(me, "admin");
  const hidden = useBannerHidden(me.id);
  const pending = useSetupProgress(allowed && !hidden).pending;
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setWaited(true);
    }, SETUP_WAIT_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, []);
  return !allowed || hidden || !pending || waited;
}

const RELEASED = "\u0000released";

/**
 * Чек-лист ответил уже после показа экрана (`shown` — рабочая область видна, а чек-лист ещё грузится): на этом адресе баннер
 * ставится в конец рабочей области, чтобы не столкнуть готовый экран вниз (layout-shift, UX-2b — флейк «Мои задачи
 * администратора на 390»). После перехода на другой адрес баннер снова сверху, в том числе при возврате.
 */
export function useLateSetupBanner(shown: boolean): boolean {
  const { me } = useAuth();
  const { pathname } = useLocation();
  const navigationType = useNavigationType();
  const allowed = canEdit(me, "admin");
  const hidden = useBannerHidden(me.id);
  const pending = useSetupProgress(allowed && !hidden).pending;
  const [latePath, setLatePath] = useState<string | null>(null);
  // Состояние от прошлых отрисовок (react.dev «storing information from previous renders»): адрес, на котором экран
  // показали без ответа чек-листа, и уход с него.
  if (latePath === null && shown && allowed && !hidden && pending) {
    setLatePath(pathname);
  } else if (latePath !== null && latePath !== RELEASED && latePath !== pathname) {
    // Перенаправление (`replace`: «/dashboard» → «/dashboard/queue») — тот же показанный экран, а не переход человека
    // (НЕСТАБ-1): баннер остаётся под экраном; иначе он перепрыгивал наверх и сдвигал готовый экран.
    setLatePath(navigationType === NavigationType.Replace ? pathname : RELEASED);
  }
  return latePath === pathname;
}
