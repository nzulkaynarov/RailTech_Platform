import { describe, expect, it } from "vitest";

import i18n from "../../shared/i18n";
import type { Me, QueueItem } from "../../shared/api/generated/model";
import { isUrgent, queueEmptyKinds } from "./queue";
import {
  acquaintLetterId,
  actionKeyOf,
  ageOf,
  canRemind,
  chipsOf,
  groupOf,
  groupsOf,
  quickActionOf,
} from "./queueModel";

const me = (resources: Record<string, "read" | "full">): Me =>
  ({ resources, modules: [], roles: [] }) as unknown as Me;

describe("queueEmptyKinds: пустое состояние — по разделам каталога, не по кодам ролей", () => {
  it.each([
    ["письма и резолюции", { "eds.inbox": "full" }, ["director"]],
    [
      "одобрение КП и платёжки",
      { "eds.drafts": "full", "eds.payments": "full" },
      ["director", "accountant"],
    ],
    ["согласование служебок", { "eds.memo.approve": "full" }, ["director"]],
    [
      "продажи, расчёт, счета и оплаты (менеджер-универсал)",
      { "crm.leads": "full", "erp.calc": "full", "eds.payments": "full", "eds.inbox": "read" },
      ["universal"],
    ],
    ["платёжки", { "eds.payments": "full", "erp.calc": "read" }, ["accountant"]],
    ["виза товаров и склада", { "erp.calc.goods": "full", "erp.stock": "full" }, ["supply"]],
    ["виза услуг", { "erp.calc.services": "full", "erp.stock": "full" }, ["engineer"]],
    ["лиды", { "crm.leads": "full", "eds.inbox": "read" }, ["manager"]],
    ["настройки", { admin: "full" }, ["admin"]],
    ["только чтение", { "crm.leads": "read", "eds.payments": "read" }, ["default"]],
    ["ничего", {}, ["default"]],
  ] as const)("%s → %s", (_name, resources, expected) => {
    expect(queueEmptyKinds(me({ ...resources }))).toEqual(expected);
  });

  // ЕВ-5а: делопроизводитель, юрист и подписант — свои тексты по разделам, а не «по умолчанию»
  it.each([
    ["регистрация входящих", { "eds.inbox": "read", "eds.inbox.register": "full" }, ["registrar"]],
    ["первая линия по лидам", { "crm.leads": "read", "crm.leads.triage": "full" }, ["registrar"]],
    ["виза юриста", { "eds.visa.legal": "full", "crm.clients": "read" }, ["lawyer"]],
    ["права подписи", { "eds.signing.manage": "full" }, ["signer"]],
    ["только чтение этих разделов", { "eds.visa.legal": "read" }, ["default"]],
  ] as const)("%s → %s", (_name, resources, expected) => {
    expect(queueEmptyKinds(me({ ...resources }))).toEqual(expected);
  });

  it("несколько разделов — тексты по каждому: основной вид и добавленные", () => {
    const resources = {
      "crm.leads": "full",
      "crm.leads.triage": "full",
      "eds.visa.legal": "full",
      "eds.signing.manage": "full",
    } as const;
    expect(queueEmptyKinds(me({ ...resources }))).toEqual([
      "manager",
      "registrar",
      "lawyer",
      "signer",
    ]);
  });

  it("решающий директор сохраняет свой вид: регистрация и резолюция — один текст", () => {
    const director = {
      "eds.inbox": "full",
      "eds.inbox.register": "full",
      "eds.drafts": "full",
      "eds.memo.approve": "full",
      "erp.calc.goods": "full",
    } as const;
    expect(queueEmptyKinds(me({ ...director }))).toEqual(["director"]);
  });

  it("сочетания каталожных ролей: основной вид плюс виды разделов, которые он не покрывает", () => {
    const managerAll = { "crm.leads": "full", "erp.calc": "full", "eds.payments": "full" } as const;
    expect(queueEmptyKinds(me({ ...managerAll, admin: "full" }))).toEqual(["universal", "admin"]);
    expect(
      queueEmptyKinds(me({ "eds.inbox": "full", "eds.memo.approve": "full", admin: "full" })),
    ).toEqual(["director", "admin"]);
    expect(queueEmptyKinds(me({ "eds.payments": "full", "erp.calc.goods": "full" }))).toEqual([
      "accountant",
      "supply",
    ]);
    expect(queueEmptyKinds(me({ "erp.calc.goods": "full", "erp.calc.services": "full" }))).toEqual([
      "supply",
      "engineer",
    ]);
  });

  it("директор с лидами на чтение и клиентами: вида «менеджер» нет", () => {
    expect(
      queueEmptyKinds(
        me({
          "eds.inbox": "full",
          "eds.memo.approve": "full",
          "crm.leads": "read",
          "crm.clients": "full",
        }),
      ),
    ).toEqual(["director"]);
  });

  it("администратор: права подписи покрыты его текстом, отдельного «подписанта» нет", () => {
    expect(queueEmptyKinds(me({ admin: "full", "eds.signing.manage": "full" }))).toEqual(["admin"]);
  });
});

describe("isUrgent: primary у «сегодня» и «просрочено»", () => {
  it.each([
    ["overdue", true],
    ["today", true],
    ["tomorrow", false],
    ["later", false],
    ["memo", false],
  ] as const)("%s → %s", (label, expected) => {
    expect(isUrgent({ due_label: label })).toBe(expected);
  });
});

describe("«Что ждёт вас»: группы, чипы, быстрые действия (ГЛ-1)", () => {
  const item = (over: Partial<QueueItem>): QueueItem => ({
    id: "x",
    role_id: "1",
    kind: "approve_memo",
    title: "t",
    subtitle: "",
    due_label: "later",
    object: { kind: "memo", number: "СЗ-1", path: "/eds/approvals/СЗ-1" },
    ...over,
  });

  it("группа берётся у BFF; без неё — из срока: просрочено, сегодня, остальное «позже»", () => {
    expect(groupOf(item({ group: "today", due_label: "later" }))).toBe("today");
    expect(groupOf(item({ due_label: "overdue" }))).toBe("overdue");
    expect(groupOf(item({ due_label: "today" }))).toBe("today");
    expect(groupOf(item({ due_label: "tomorrow" }))).toBe("later");
    expect(groupOf(item({ due_label: "memo" }))).toBe("later");
  });

  it("чипы: счётчик каждого вида = число его строк; пустых видов нет; порядок — решения первыми", () => {
    const chips = chipsOf([
      item({ category: "lead" }),
      item({ category: "sign" }),
      item({ category: "sign" }),
      item({}),
    ]);
    expect(chips).toEqual([
      { category: "sign", count: 2 },
      { category: "lead", count: 1 },
      { category: "other", count: 1 },
    ]);
  });

  it("группы: пустые не показываются, порядок просрочено → сегодня → позже", () => {
    const blocks = groupsOf([
      item({ id: "a", group: "later" }),
      item({ id: "b", group: "overdue" }),
      item({ id: "c", group: "later" }),
    ]);
    expect(blocks.map((b) => [b.group, b.items.map((i) => i.id)])).toEqual([
      ["overdue", ["b"]],
      ["later", ["a", "c"]],
    ]);
  });

  it("быстрое действие — только «Ознакомлен» и «Взять», и не у строки «за {имя}»", () => {
    expect(quickActionOf(item({ kind: "acquaint" }))).toBe("acknowledge");
    expect(quickActionOf(item({ kind: "take_lead" }))).toBe("take");
    expect(quickActionOf(item({ kind: "sign_document" }))).toBeNull();
    expect(quickActionOf(item({ kind: "answer_lead" }))).toBeNull();
    expect(
      quickActionOf(item({ kind: "acquaint", on_behalf_of: { id: "12", name: "Мадина" } })),
    ).toBeNull();
    expect(acquaintLetterId("acquaint:abc")).toBe("abc");
  });

  it("«ждёт»: минуты, часы, дни; «Напомнить» — когда можно и срок после прошлого вышел", () => {
    const now = Date.parse("2027-01-15T08:00:00Z");
    expect(ageOf("2027-01-15T07:20:00Z", now)).toEqual({ unit: "minutes", count: 40 });
    expect(ageOf("2027-01-15T05:00:00Z", now)).toEqual({ unit: "hours", count: 3 });
    expect(ageOf("2027-01-13T08:00:00Z", now)).toEqual({ unit: "days", count: 2 });
    expect(canRemind({ remindable: true }, now)).toBe(true);
    expect(canRemind({ remindable: false }, now)).toBe(false);
    expect(canRemind({ remindable: true, remind_available_at: "2027-01-15T09:00:00Z" }, now)).toBe(
      false,
    );
    expect(canRemind({ remindable: true, remind_available_at: "2027-01-15T07:00:00Z" }, now)).toBe(
      true,
    );
  });
});

describe("actionKeyOf: подпись кнопки строки — из i18n по виду, не из русского глагола BFF", () => {
  it("виза отличается от подписи категорией, шаг — признаком сервера", () => {
    expect(actionKeyOf({ kind: "sign_document", category: "sign" })).toBe("sign_document");
    expect(actionKeyOf({ kind: "sign_document", category: "approve" })).toBe("visa");
    expect(
      actionKeyOf({
        kind: "instruction",
        category: "instruction",
        action_key: "instruction_reply",
      }),
    ).toBe("instruction_reply");
    const order = { kind: "send_supplier_order", category: "supply" } as const;
    expect(actionKeyOf({ ...order, action_key: "choose_supplier" })).toBe("choose_supplier");
    expect(actionKeyOf(order)).toBe("send_supplier_order");
    // неизвестный шаг не подменяется подписью вида: остаётся глагол сервера
    expect(actionKeyOf({ ...order, action_key: "something_new" })).toBeNull();
  });

  it("отгрузка и отметки — разные дела одного вида: подпись даёт только BFF", () => {
    expect(actionKeyOf({ kind: "ship_project", category: "supply" })).toBeNull();
  });

  it.each(["ru", "en", "uz"])("у каждого ключа есть текст на языке %s", async (lang) => {
    await i18n.changeLanguage(lang);
    const keys = [
      "sign_document",
      "visa",
      "acquaint",
      "take_lead",
      "instruction_reply",
      "choose_supplier",
    ];
    for (const key of keys) {
      expect(i18n.exists(`modules:dashboard.queue.actions.${key}`)).toBe(true);
    }
    const t = i18n.getFixedT(lang);
    expect(t("modules:dashboard.queue.actions.sign_document")).toBe(
      { ru: "Подписать", en: "Sign", uz: "Imzolaş" }[lang],
    );
    await i18n.changeLanguage("ru");
  });
});

describe("SIGN-DEPUTY-2: застрявшая подпись", () => {
  it("строку открывают: «Подписать» на ней нет", () => {
    const row = { kind: "sign_document", category: "sign" } as const;
    expect(actionKeyOf({ ...row, blocked: true })).toBeNull();
    expect(actionKeyOf(row)).toBe("sign_document");
  });
});
