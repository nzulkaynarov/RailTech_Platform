import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useKnownWithin, useLateOnPath } from "../../shared/lib/useLateArrival";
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
export function useSetupKnown(): boolean {
  const { me } = useAuth();
  const allowed = canEdit(me, "admin");
  const hidden = useBannerHidden(me.id);
  const pending = useSetupProgress(allowed && !hidden).pending;
  return useKnownWithin(allowed && !hidden && pending);
}

/**
 * Чек-лист ответил уже после показа экрана (`shown` — рабочая область видна, а чек-лист ещё грузится): баннер встаёт в конец
 * рабочей области (`useLateOnPath`; UX-2b — флейк «Мои задачи администратора на 390»).
 */
export function useLateSetupBanner(shown: boolean): boolean {
  const { me } = useAuth();
  const allowed = canEdit(me, "admin");
  const hidden = useBannerHidden(me.id);
  const pending = useSetupProgress(allowed && !hidden).pending;
  return useLateOnPath(shown, allowed && !hidden && pending);
}
