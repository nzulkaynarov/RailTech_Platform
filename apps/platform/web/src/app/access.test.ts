import { describe, expect, it } from "vitest";

import type { Me } from "../shared/api/generated/model";
import {
  canEdit,
  canEditSystem,
  canSee,
  homePath,
  landingPath,
  levelForRule,
  unmetOf,
} from "./access";
import { alsoNeeds, readBy } from "./gateRules";

const me = {
  resources: { "crm.clients": "read", "crm.leads": "full", admin: "read" },
} as unknown as Me;

describe("доступ по Me.resources", () => {
  it("скрытый ресурс — нет в resources", () => {
    expect(canSee(me, { resource: "eds.inbox" })).toBe(false);
  });

  it("уровень ресурса и правило «любой из» берут максимум", () => {
    expect(levelForRule(me, { resource: "crm.clients" })).toBe("read");
    expect(levelForRule(me, { anyOf: ["crm.clients", "crm.leads"] })).toBe("full");
    expect(levelForRule(me, { anyOf: ["eds.inbox", "erp.calc"] })).toBeUndefined();
  });

  it("раздел с level: full не виден при чтении (Admin · Журнал интеграций)", () => {
    expect(canSee(me, { resource: "admin" })).toBe(true);
    expect(canSee(me, { resource: "admin", level: "full" })).toBe(false);
    expect(canSee(me, { resource: "crm.leads", level: "full" })).toBe(true);
    expect(canSee(me, { anyOf: ["crm.clients", "crm.leads"], level: "full" })).toBe(true);
  });

  it("запись — только при full", () => {
    expect(canEdit(me, "crm.leads")).toBe(true);
    expect(canEdit(me, "crm.clients")).toBe(false);
    expect(canEdit(me, "erp.calc")).toBe(false);
  });
});

describe("страницы раздела admin.system", () => {
  it("менять — только при «admin» и «admin.system» уровня full вместе, как требует сервер", () => {
    const both = { resources: { admin: "full", "admin.system": "full" } } as unknown as Me;
    const noSystem = { resources: { admin: "full" } } as unknown as Me;
    const systemRead = { resources: { admin: "full", "admin.system": "read" } } as unknown as Me;
    const adminRead = { resources: { admin: "read", "admin.system": "full" } } as unknown as Me;
    expect(canEditSystem(both)).toBe(true);
    expect(canEditSystem(noSystem)).toBe(false);
    expect(canEditSystem(systemRead)).toBe(false);
    expect(canEditSystem(adminRead)).toBe(false);
  });
});

function meWith(resources: Record<string, "read" | "full">): Me {
  return { resources, modules: [] } as unknown as Me;
}

describe("стартовый адрес сотрудника (homePath)", () => {
  it("есть «Главная» — её «Моя очередь», как раньше", () => {
    expect(homePath(meWith({ "dashboard.queue": "full", "crm.leads": "full" }))).toBe(
      "/dashboard/queue",
    );
  });

  it("нет «Главной», есть другие разделы — первый пункт меню, а не «Нет доступа»", () => {
    const only = meWith({ "crm.leads": "read", "eds.drafts": "read" });
    expect(homePath(only)).toBe("/crm/leads");
    expect(homePath(meWith({ "eds.drafts": "read" }))).not.toBe("/dashboard/queue");
  });

  it("ничего нет — «Нет доступа» по прежнему адресу", () => {
    expect(homePath(meWith({}))).toBe("/dashboard/queue");
  });
});

describe("адрес после входа (landingPath)", () => {
  const leadsOnly = meWith({ "crm.leads": "read" });

  it("без сохранённого адреса — «домой»", () => {
    expect(landingPath(leadsOnly, null)).toBe("/crm/leads");
  });

  it("сохранённый адрес доступного раздела уважается", () => {
    expect(landingPath(leadsOnly, "/crm/leads?lead=L-1")).toBe("/crm/leads?lead=L-1");
  });

  it("сохранённый адрес недоступного раздела — «домой»", () => {
    expect(landingPath(leadsOnly, "/dashboard/queue")).toBe("/crm/leads");
    expect(landingPath(leadsOnly, "/eds/projects")).toBe("/crm/leads");
  });

  it("якорь в адресе доступ не обходит", () => {
    expect(landingPath(leadsOnly, "/dashboard/queue#x")).toBe("/crm/leads");
  });

  it("адрес не из разделов (профиль) и чужой адрес — как раньше", () => {
    expect(landingPath(leadsOnly, "/me")).toBe("/me");
    expect(landingPath(leadsOnly, "//evil.example")).toBe("/crm/leads");
  });
});

describe("составное правило раздела (GATES-KNOWN-1)", () => {
  const person = (resources: Record<string, "read" | "full">) => ({ resources }) as unknown as Me;

  it("уровни у «любого из» разные: архив импортов открывает чтение входящих или полный доступ к типу", () => {
    const imports = readBy("listEdsImports");
    expect(canSee(person({ "erp.stock": "read" }), imports)).toBe(false);
    expect(canSee(person({ "erp.stock": "full" }), imports)).toBe(true);
    expect(canSee(person({ "eds.inbox": "read" }), imports)).toBe(true);
    // в отказе называется самый низкий уровень: с ним уже открыто
    expect(unmetOf(person({ "erp.stock": "read" }), imports)).toEqual({
      resources: ["eds.inbox"],
      level: "read",
    });
  });

  it("нужны оба условия — называется невыполненное", () => {
    const forms = alsoNeeds("admin.system", readBy("getBotSettings"));
    expect(canSee(person({ "admin.system": "full" }), forms)).toBe(false);
    expect(canSee(person({ admin: "read" }), forms)).toBe(false);
    expect(canSee(person({ admin: "read", "admin.system": "full" }), forms)).toBe(true);
    expect(unmetOf(person({ "admin.system": "full" }), forms)).toEqual({
      resources: ["admin"],
      level: "read",
    });
    expect(unmetOf(person({ admin: "full" }), forms)).toEqual({
      resources: ["admin.system"],
      level: "read",
    });
  });
});
