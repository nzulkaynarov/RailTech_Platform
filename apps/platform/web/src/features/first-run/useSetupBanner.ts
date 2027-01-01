import { useEffect, useMemo } from "react";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { bankDetailsMissing, canDoStep, nextDoable } from "../../entities/setup/steps";
import type { SetupChecklist } from "../../shared/api/generated/model";
import { useKnownWithin } from "../../shared/lib/useLateArrival";
import { useBannerHidden } from "./hidden";
import { type SetupCount, type SetupSnapshot, readSnapshot, writeSnapshot } from "./snapshot";
import { useSetupChecklist } from "./useSetupChecklist";

/** Счёт «готово N из M»: полный ответ — он, иначе последний известный той же длины или ничего. */
export function setupCount(
  checklist: SetupChecklist | undefined,
  last: SetupSnapshot | null,
): SetupCount | null {
  const wizard = checklist?.wizard;
  if (!wizard) return last?.count ?? null;
  if (wizard.complete) return { done: wizard.done, total: wizard.total };
  return last?.count?.total === wizard.total ? last.count : null;
}

/** Что показать по свежему чек-листу и прошлому показу; `null` — пока ничего не известно. */
export function bannerSnapshot(
  checklist: SetupChecklist | undefined,
  last: SetupSnapshot | null,
): SetupSnapshot | null {
  if (!checklist) return last;
  const next = nextDoable(checklist) ?? null;
  // Источник молчит — его шаг «неизвестен»: прежнее «Дальше» не пропадает из-за этого.
  if (next === null && !checklist.wizard.complete && last?.next) return last;
  return {
    count: setupCount(checklist, last),
    next,
    company: checklist.company?.required === true && canDoStep(checklist, "company"),
    bank: bankDetailsMissing(checklist) && canDoStep(checklist, "bank"),
  };
}

/** Чек-лист администратора и то, что о нём помнит браузер; остальным запрос не уходит (BFF ответил бы 403). */
export function useSetupBannerState(options: { fresh?: boolean } = {}) {
  const { me } = useAuth();
  const allowed = canEdit(me, "admin");
  const checklist = useSetupChecklist(allowed, options);
  const data = allowed ? checklist.data : undefined;
  const view = useMemo(
    () => (allowed ? bannerSnapshot(data, readSnapshot(me.id)) : null),
    [allowed, data, me.id],
  );
  useEffect(() => {
    if (data && view) writeSnapshot(me.id, view);
  }, [data, view, me.id]);
  return { allowed, checklist, view };
}

/**
 * Баннер для каркаса: `view` — что в нём написать (`null` — баннера нет), `known` — можно показывать экран. Пока чек-лист
 * не ответил и прошлого показа нет, экран ждёт не дольше `SETUP_WAIT_MS` (UX-1c): дальше он открывается без баннера, и тот
 * появится только со следующего перехода (`useHeldBack`), а не над готовым экраном и не под ним.
 */
export function useSetupBanner() {
  const { me } = useAuth();
  const hidden = useBannerHidden(me.id);
  const { allowed, checklist, view } = useSetupBannerState();
  const known = useKnownWithin(allowed && !hidden && view === null && checklist.isLoading);
  const shown = view !== null && view.next !== null ? view : null;
  return { known, view: shown, hidden };
}
