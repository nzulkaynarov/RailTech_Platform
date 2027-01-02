import type { TFunction } from "i18next";

import { useQueries } from "@tanstack/react-query";
import { useContext } from "react";

import { canSee } from "../../app/access";
import { AuthContext } from "../../app/auth/useAuth";

import { getGetCapabilityHoldersQueryOptions } from "../../shared/api/generated/platform-bff";
import type { CapabilityHolders } from "../../shared/api/generated/model";

/** Сколько имён называет отказ; остальные — «и ещё N». */
const SHOWN = 3;

/**
 * «Вера Бухгалтерова, Олег Счётов и ещё 2»: до трёх имён, дальше счётчик. Должности не называются (CONVENTIONS §2).
 * Держатель без имени (`nameless`, WHO-CAN-TRUE-2) назван словами на языке читающего.
 */
export function holderNames(
  t: TFunction,
  people: readonly { name: string; nameless?: boolean | null | undefined }[],
  mode: "count" | "all" | "shown" = "count",
): string {
  const shown = people
    .slice(0, mode === "all" ? people.length : SHOWN)
    .map((p) => (p.nameless === true ? t("capabilities:denied.nameless") : p.name));
  const rest = people.length - shown.length;
  return rest > 0 && mode === "count"
    ? `${shown.join(", ")} ${t("capabilities:denied.holdersMore", { count: rest })}`
    : shown.join(", ");
}

/**
 * «Кто выдаёт возможность». «Вы можете выдать её себе» — только владельцу платформы (`me.is_owner`): он выдаёт любую, а
 * остальной выдаёт лишь то, что есть у него самого (ADR-0033 п. 6), и в списке выдающих это не видно. Сам читающий среди
 * «Её выдают» не называется. `null` — назвать некого.
 */
export function grantorsSentence(
  t: TFunction,
  grantors: readonly { id: string; name: string; nameless?: boolean | undefined }[],
  me: { id: string; is_owner?: boolean | undefined },
  key: "capabilities:denied.cantGrantors" | "capabilities:denied.actionGrantors",
): string | null {
  if (me.is_owner === true) return t("capabilities:denied.grantSelf");
  const names = holderNames(
    t,
    grantors.filter((person) => person.id !== me.id),
  );
  return names === "" ? null : t(key, { names });
}

/**
 * Назвать некого (WHO-CAN-TRUE-1): если такой человек есть, но по правилу не назван (`unnamed`) — это тот, кто ведёт
 * настройки Платформы (без должности, ui-standard §13); «не может никто» — только когда его правда нет.
 */
export function unnamedOrNobody(t: TFunction, unnamed: boolean | undefined): string {
  return t(
    unnamed === true ? "capabilities:denied.unnamedHolders" : "capabilities:denied.nobodyHolds",
  );
}

/** Человек из «кто может»: `assign` — не держит право, а может его назначить (права не держит никто). */
type Who = {
  name: string;
  nameless?: boolean | null | undefined;
  assign?: boolean | null | undefined;
};

/** «Это могут: …» — держатели права; если право не держит никто, сервер называет тех, кто может его назначить: «Назначить может: …». */
export function whoSentence(t: TFunction, people: readonly Who[]): string {
  const names = holderNames(t, people);
  return people.length > 0 && people.every((p) => p.assign === true)
    ? t("capabilities:denied.assignBy", { names })
    : t("capabilities:denied.holders", { names });
}

/**
 * Кто делает шаг, которого ждёт чужое действие (SHIP-NEXT-1): фраза называет само действие («Счёт выставляют: …»), а не
 * «Это могут», чтобы не читалось, будто эти люди могут то, что стоит на неактивной кнопке. `key` — фраза с `{{names}}`.
 */
export function doersSentence(t: TFunction, people: readonly Who[], key: string): string {
  if (people.length === 0) return t("capabilities:denied.nobodyHolds");
  if (people.every((p) => p.assign === true)) return whoSentence(t, people);
  return t(key, { names: holderNames(t, people) });
}

/**
 * Кто может это сделать — одна фраза отказа (ACCESS-HINT): «Это могут: <имена>.»; назвать некого — тот, кто
 * ведёт настройки, или «не может никто» (`unnamedOrNobody`). `null` — список не пришёл (нет данных, не «никого»): экран говорит прежними словами.
 */
export function holdersSentence(
  t: TFunction,
  holders: CapabilityHolders | undefined,
): string | null {
  if (holders === undefined || !holders.known) return null;
  return holders.items.length === 0
    ? unnamedOrNobody(t, holders.unnamed_holders)
    : t("capabilities:denied.holders", { names: holderNames(t, holders.items) });
}

/** Назвать некого (не названный по правилу или правда никого): подсказке нужна дверь «Написать». */
export function isNoOneNamed(holders: CapabilityHolders | undefined): boolean {
  return holders?.known === true && holders.items.length === 0;
}

/** Слить ответы по нескольким вариантам доступа: люди без повторов, в порядке ответов; список «не известен», если не пришёл ни один. */
export function mergeHolders(
  parts: readonly (CapabilityHolders | undefined)[],
): CapabilityHolders | undefined {
  const known = parts.filter((part): part is CapabilityHolders => part?.known === true);
  if (known.length === 0) return undefined;
  const seen = new Set<string>();
  const items = known
    .flatMap((part) => part.items)
    .filter((person) => !seen.has(person.id) && seen.add(person.id));
  const unnamed = known.some((part) => part.unnamed_holders === true);
  return { known: true, items, ...(unnamed ? { unnamed_holders: true } : {}) };
}

/**
 * Кто может сделать то, на что у сотрудника нет права: по каждому из вариантов доступа (`resources`), ответы сливаются
 * без повторов (`enabled` — только после отказа). Один вариант — один запрос.
 */
export function useHolders(
  resources: readonly string[] | string | undefined,
  need: "read" | "full",
  enabled: boolean,
  /** Не держатели раздела, а те, кто может его ВЫДАТЬ (правило выдачи CRM) */
  grant = false,
) {
  const me = useContext(AuthContext)?.me;
  const asked =
    resources === undefined ? [] : typeof resources === "string" ? [resources] : resources;
  // Список держателей сервер даёт только тому, кому раздела не хватает: владельцу и держателю он отвечает 403 — не спрашиваем
  const list =
    grant || me === undefined
      ? asked
      : me.is_owner === true
        ? []
        : asked.filter((resource) => !canSee(me, { resource, level: need }));
  const results = useQueries({
    queries: list.map((resource) =>
      getGetCapabilityHoldersQueryOptions(
        { resource, need, ...(grant ? { grant: true } : {}) },
        { query: { enabled, retry: false, staleTime: 60_000 } },
      ),
    ),
  });
  return { data: mergeHolders(results.map((result) => result.data)) };
}
