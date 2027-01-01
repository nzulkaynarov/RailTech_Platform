import { describe, expect, it } from "vitest";

import { MODULES } from "../modules/registry";
import type { AccessRule } from "../modules/types";
import type { Me } from "../shared/api/generated/model";
import { canSee } from "./access";
import { canRead } from "./gates";
import PAGE_READS from "./pageReads.json";
import { RESOURCES } from "./rbac.generated";
import { ROUTE_GATES, type Gate, type ReadOperation } from "./routeGates.generated";
import TAB_READS from "./templateTabReads.json";

/**
 * Страница открыта тем и только тем, кому сервер отдаёт её данные (TEMPLATE-DOOR-1). Для каждого раздела меню сравнивается
 * правило страницы и правила маршрутов BFF (`ROUTE_GATES`, собраны из охранников) на всех сочетаниях уровней разделов,
 * которые оба называют. Что раздел читает — `pageReads.json`; новый раздел без строки там или здесь роняет тест.
 */
const reads: Readonly<Record<string, readonly string[]>> = PAGE_READS;

/** Разделы без одного списка, по которому открывается страница. */
const NO_OWN_READ: Readonly<Record<string, string>> = {
  "admin.overview": "сводка: каждая карточка читает своё и прячется сама",
  "admin.exports": "только скачивание файла — маршрута чтения для экрана нет",
  "eds.tasks": "карточка одного поручения из «Задач»; участие решает EDS по письму",
  "eds.new": "форма создания: до отправки ничего не читает по праву раздела",
};

/**
 * Расхождения, которые тест нашёл и которые пока оставлены. `wider` — страница открыта тому, кому сервер откажет;
 * `narrower` — сервер отдаёт, а страница закрыта. Новая пара «раздел — сторона» роняет тест.
 */
const KNOWN: Readonly<Record<string, { side: readonly ("wider" | "narrower")[]; reason: string }>> =
  {
    // Решено намеренно
    "admin.dictionaries": {
      side: ["narrower"],
      reason:
        "список справочников открыт любому: чей справочник, решает владелец вида (BFF OWNERS)",
    },
    "eds.mail": {
      side: ["narrower"],
      reason: "входящие письма BFF отдаёт любому, чьи строки видны, решает CRM; ящик — разбирающим",
    },
    "eds.mymail": {
      side: ["narrower"],
      reason: "свои письма читает каждый (строки решает CRM); страница — у кого есть «Задачи»",
    },
    "eds.register": {
      side: ["narrower"],
      reason: "виды писем читает и читатель «Входящих»; форма регистрации — только регистрирующим",
    },
    // Найдено тестом и пока не исправлено (TEMPLATE-DOOR-1, список в PR)
    "admin.forms": {
      side: ["narrower", "wider"],
      reason: "страница — `admin.system`, а настройки бота BFF отдаёт по `admin`",
    },
    "admin.setup": {
      side: ["wider"],
      reason: "страница открыта на чтение `admin`, список шагов сервер отдаёт только с полным",
    },
    "chats.all": {
      side: ["narrower", "wider"],
      reason: "макет без сообщений: внутренних чатов сервер не отдаёт",
    },
    "dashboard.summary": {
      side: ["narrower", "wider"],
      reason: "у «Сводки» своё право, а карточки BFF отдаёт по праву «Задач»",
    },
    "eds.documents": {
      side: ["wider"],
      reason: "страница открыта с `eds.inbox.register`, реестр документов BFF с ним не отдаёт",
    },
    "eds.imports": {
      side: ["narrower", "wider"],
      reason: "правило раздела и охранник списка импортов разошлись по разделам и уровням",
    },
  };

/** Уровни раздела по каталогу: «читать» у раздела только с полным доступом не бывает. */
function levelsOf(resource: string): (undefined | "read" | "full")[] {
  const known = (RESOURCES as Record<string, { levels: readonly ("read" | "full")[] }>)[resource];
  return [undefined, ...(known ? known.levels : (["read"] as const))];
}

function resourcesOf(rule: AccessRule, operations: readonly string[]): string[] {
  const own = "resource" in rule ? [rule.resource] : rule.anyOf;
  const server = operations.flatMap((operation) =>
    (ROUTE_GATES[operation as ReadOperation] as Gate).flatMap(([, rules]) => rules.map(([r]) => r)),
  );
  // Лишний раздел — сотрудник без названных: «любой раздел» для сервера не значит «никакой»
  return [...new Set([...own, ...server, "other.section"])];
}

/** Все сочетания уровней по названным разделам. */
function* people(resources: readonly string[]): Generator<Me> {
  const choices = resources.map(levelsOf);
  const total = choices.reduce((size, levels) => size * levels.length, 1);
  for (let n = 0; n < total; n += 1) {
    const access: Record<string, "read" | "full"> = {};
    let rest = n;
    resources.forEach((resource, index) => {
      const levels = choices[index] ?? [];
      const level = levels[rest % levels.length];
      rest = Math.floor(rest / levels.length);
      if (level) access[resource] = level;
    });
    yield { resources: access } as unknown as Me;
  }
}

export function gateSides(rule: AccessRule, operations: readonly string[]) {
  const found = new Map<"wider" | "narrower", string>();
  for (const me of people(resourcesOf(rule, operations))) {
    const page = canSee(me, rule);
    const server = operations.some((operation) => canRead(me, operation as ReadOperation));
    if (page === server) continue;
    const side = page ? "wider" : "narrower";
    if (!found.has(side)) found.set(side, JSON.stringify(me.resources));
  }
  return found;
}

const sections = MODULES.flatMap((module) =>
  module.sections.map((section) => ({ ref: `${module.code}.${section.key}`, section })),
);

describe("ворота страницы = ворота сервера", () => {
  it("у каждого раздела названо, что он читает, или причина, почему нечего", () => {
    const unnamed = sections
      .map(({ ref }) => ref)
      .filter((ref) => !(ref in reads) && !(ref in NO_OWN_READ));
    expect(unnamed).toEqual([]);
    const refs = new Set(sections.map(({ ref }) => ref));
    expect(
      [...Object.keys(reads), ...Object.keys(NO_OWN_READ)].filter((r) => !refs.has(r)),
    ).toEqual([]);
  });

  it("страница не уже и не шире сервера, кроме записанных расхождений", () => {
    const actual: Record<string, string> = {};
    const expected: Record<string, string> = {};
    for (const { ref, section } of sections) {
      const operations = reads[ref];
      if (!operations) continue;
      const found = [...gateSides(section.access, operations).keys()].sort().join(",");
      const known = [...(KNOWN[ref]?.side ?? [])].sort().join(",");
      if (found !== known) {
        actual[ref] = `${found} ${[...gateSides(section.access, operations).values()].join(" ")}`;
        expected[ref] = known;
      }
    }
    expect(actual).toEqual(expected);
  });

  it("прежнее правило «Шаблонов» — только настройки компании — было бы уже сервера", () => {
    const old: AccessRule = { resource: "company.settings" };
    expect([...gateSides(old, reads["admin.templates"] ?? []).keys()]).toEqual(["narrower"]);
  });

  it("у каждой вкладки «Шаблонов» есть операция, по которой сервер решает", () => {
    for (const operation of Object.values(TAB_READS)) expect(ROUTE_GATES).toHaveProperty(operation);
  });
});
