import { describe, expect, it } from "vitest";

import { ruleResources } from "../../app/gateRules";
import { MENU, SYSTEM_ROLES } from "../../app/rbac.generated";
import { resources } from "../../shared/i18n";
import { admin } from "./module";
import {
  GROUP_NAMES,
  SETTINGS,
  SETTINGS_GROUPS,
  type SettingEntry,
  langOf,
  searchSettings,
} from "./settingsRegistry";

const LANGS = ["ru", "uz", "en"] as const;
/** Слова, которых нет в текстах Настроек (CONVENTIONS §2 п. 17; ресёрч «Настройки» §4.2). */
const FORBIDDEN = /\b(CRM|ERP|EDS)\b|ансамбл|ansambl|ensemble|бэк-офис|back-?office|воркер|getMe/i;

describe("реестр настроек (SET-IA)", () => {
  it("ключи и адреса уникальны; групп пять, в порядке меню (ЕВ-2а)", () => {
    expect(new Set(SETTINGS.map((s) => s.key)).size).toBe(SETTINGS.length);
    expect(new Set(SETTINGS.map((s) => s.path)).size).toBe(SETTINGS.length);
    expect(SETTINGS_GROUPS).toEqual(["people", "company", "rules", "channels", "journal"]);
    // состав групп — по отчёту 2026-11-22 §8.1
    const of = (group: string) => SETTINGS.filter((s) => s.group === group).map((s) => s.key);
    expect(of("people")).toEqual(["org", "roles", "zones", "signing"]);
    expect(of("company")).toEqual(["company", "numbering", "taxes", "articles", "legal"]);
    expect(of("rules")).toEqual(["sales", "timing", "dictionaries", "templates", "notifications"]);
    expect(of("channels")).toEqual(["telegram", "mail", "forms", "integrations", "spend"]);
    expect(of("journal")).toEqual(["audit", "exports"]);
  });

  it.each(LANGS)(
    "%s: название = подпись меню и страницы (modules:admin.sections), группа = modules:admin.groups",
    (lng) => {
      const admin = resources[lng].modules.admin as {
        sections: Record<string, string>;
        groups: Record<string, string>;
      };
      for (const entry of SETTINGS) {
        expect(admin.sections[entry.key], `${lng}:${entry.key}`).toBe(entry.name[lng]);
      }
      for (const group of SETTINGS_GROUPS) {
        expect(admin.groups[group], `${lng}:${group}`).toBe(GROUP_NAMES[group][lng]);
      }
    },
  );

  it.each(LANGS)(
    "%s: название до 3 слов, строка карточки до 60 знаков, без названий систем",
    (lng) => {
      for (const entry of SETTINGS) {
        const name = entry.name[lng];
        expect(name.split(/\s+/).length, `${lng}:${entry.key} «${name}»`).toBeLessThanOrEqual(3);
        const line = entry.description[lng];
        expect(line.length, `${lng}:${entry.key} «${line}»`).toBeLessThanOrEqual(60);
        expect(`${name} ${line}`, `${lng}:${entry.key}`).not.toMatch(FORBIDDEN);
        expect(entry.keywords[lng].length, `${lng}:${entry.key}`).toBeGreaterThan(0);
      }
    },
  );

  it("подменю Настроек = реестр (тот же порядок), каталог platform-rbac.yaml знает каждый пункт", () => {
    const menu = admin.sections.filter((s) => !s.hidden && s.key !== "overview");
    expect(menu.map((s) => s.key)).toEqual(SETTINGS.map((s) => s.key));
    expect(menu.map((s) => s.path)).toEqual(SETTINGS.map((s) => s.path));
    expect(Object.keys(MENU.admin)).toEqual(["overview", ...SETTINGS.map((s) => s.key)]);
  });

  it("директор не видит страницы фундамента: каналы, ИИ, выгрузки — раздел `admin.system`, коммерческие правила — `company.settings`", () => {
    // своё право страницы — первое названное правилом (у «Форм сайта» вдобавок право на их данные)
    const resourceOf = (key: string) => {
      const access = SETTINGS.find((s) => s.key === key)?.access;
      return access ? ruleResources(access)[0] : null;
    };
    for (const key of ["telegram", "mail", "forms", "integrations", "spend", "exports"]) {
      expect(resourceOf(key), key).toBe("admin.system");
    }
    for (const key of ["sales", "taxes", "company", "numbering"]) {
      expect(resourceOf(key), key).toBe("company.settings");
    }
    // «Шаблоны» открывает правило сервера (TEMPLATE-DOOR-1): настройки компании и те, кому отдают шаблоны договоров
    const templates = SETTINGS.find((s) => s.key === "templates")?.access;
    expect(templates && "anyOf" in templates ? templates.anyOf : []).toEqual([
      "company.settings",
      "eds.projects",
      "eds.visa.legal",
    ]);
    // каталог: директор получает коммерческий раздел полностью, раздела фундамента у него нет вовсе
    expect((SYSTEM_ROLES.DIRECTOR.access as Record<string, string>)["company.settings"]).toBe(
      "full",
    );
    expect(
      (SYSTEM_ROLES.DIRECTOR.access as Record<string, string>)["admin.system"],
    ).toBeUndefined();
    expect((SYSTEM_ROLES.ADMIN.access as Record<string, string>)["admin.system"]).toBe("full");
  });

  it("разделы пунктов: `admin`, `company.settings` и (SIGN-2) `eds.signing.manage` для «Прав подписи»", () => {
    const resourcesOf = (entry: SettingEntry) => ruleResources(entry.access);
    const used = new Set(SETTINGS.flatMap(resourcesOf));
    expect([...used].sort()).toEqual([
      "admin",
      "admin.system",
      "company.settings",
      "eds.projects",
      "eds.signing.manage",
      "eds.visa.legal",
    ]);
  });
});

describe("поиск по настройкам", () => {
  const keys = (query: string, allowed?: (e: SettingEntry) => boolean) =>
    searchSettings(query, "ru", allowed).map((hit) => hit.entry.key);

  it("условия КП и напоминания о счёте находят свои страницы, а не «Шаблоны документов»", () => {
    expect(keys("условия кп")[0]).toBe("sales");
    expect(keys("условия кп")).not.toContain("templates");
    expect(keys("просрочка")).toContain("notifications");
    expect(keys("просрочка")).not.toContain("templates");
    expect(keys("напоминание")).not.toContain("templates");
  });

  it("по названию — первым: «почта» → «Почта»; «справоч» → «Справочники»", () => {
    expect(keys("почта")[0]).toBe("mail");
    expect(keys("справоч")[0]).toBe("dictionaries");
  });

  it("по словам внутри страницы, с подсказкой, чем найдено: «курс», «sla», «причины отказа», «imap»", () => {
    expect(keys("курс")).toContain("taxes");
    expect(keys("sla")).toEqual(["timing"]);
    expect(keys("причины отказа")[0]).toBe("dictionaries");
    const imap = searchSettings("imap", "ru");
    expect(imap.map((h) => h.entry.key)).toEqual(["mail"]);
    expect(imap[0]?.matchedBy).toBe("imap");
  });

  it("на любом из трёх языков и без «ё»; каждое слово запроса обязательно", () => {
    expect(keys("mail")).toContain("mail");
    expect(keys("poçta")).toContain("mail");
    expect(keys("расчетный")).toContain("company");
    expect(keys("почта курс")).toEqual([]);
  });

  it("короткий запрос ничего не ищет; недоступное ролям не находится", () => {
    expect(keys("п")).toEqual([]);
    expect(keys("")).toEqual([]);
    expect(keys("почта", (e) => e.key !== "mail")).not.toContain("mail");
  });

  it("язык интерфейса: uz, en; прочее — ru", () => {
    expect(langOf("uz")).toBe("uz");
    expect(langOf("en-US")).toBe("en");
    expect(langOf("de")).toBe("ru");
    expect(langOf(undefined)).toBe("ru");
  });
});
