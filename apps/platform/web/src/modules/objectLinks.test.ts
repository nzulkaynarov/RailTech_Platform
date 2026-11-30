import { describe, expect, it } from "vitest";

import {
  DECISION_TABS,
  INVOICES_TO_ISSUE_PATH,
  invoiceCardPath,
  objectIdOf,
  objectLink,
  routeTarget,
} from "./objectLinks";

const seg = encodeURIComponent;
const UUID = "5f0c7a52-3b1e-4c53-9d0a-1c6a1f0e2b77";

describe("переходы: адрес и вкладка бокового окна по виду объекта (D1-6)", () => {
  it.each([
    // письмо -> «Входящие», вкладка «Резолюция»
    [
      "письмо: полный адрес BFF не меняется",
      {
        kind: "letter",
        number: "ВХ-104/26",
        path: `/eds/inbox/${seg("ВХ-104/26")}?panel=open&tab=resolution`,
      },
      `/eds/inbox/${seg("ВХ-104/26")}?panel=open&tab=resolution`,
    ],
    [
      "письмо: адрес без окна достраивается до вкладки «Резолюция»",
      { kind: "letter", number: "ВХ-104/26", path: `/eds/inbox/${seg("ВХ-104/26")}` },
      `/eds/inbox/${seg("ВХ-104/26")}?panel=open&tab=resolution`,
    ],
    [
      "письмо: адрес по id (UUID) тоже открывает вкладку",
      { kind: "letter", number: "ВХ-104/26", path: `/eds/inbox/${UUID}` },
      `/eds/inbox/${UUID}?panel=open&tab=resolution`,
    ],
    [
      "письмо: BFF прислал список — карточка строится из бизнес-номера",
      { kind: "letter", number: "ВХ-104/26", path: "/eds/inbox" },
      `/eds/inbox/${seg("ВХ-104/26")}?panel=open&tab=resolution`,
    ],
    // КП на одобрении -> «Черновик», вкладка «Одобрение»
    [
      "КП: черновик открывается на вкладке «Одобрение»",
      { kind: "quote", number: "КП-2026/118", path: `/eds/drafts/${seg("КП-2026/118")}` },
      `/eds/drafts/${seg("КП-2026/118")}?panel=open&tab=approve`,
    ],
    [
      "КП: вкладка из адреса BFF сохраняется",
      {
        kind: "quote",
        number: "КП-2026/118",
        path: `/eds/drafts/${seg("КП-2026/118")}?panel=open&tab=chat`,
      },
      `/eds/drafts/${seg("КП-2026/118")}?panel=open&tab=chat`,
    ],
    // записка -> «На согласовании», вкладка «Согласование»
    [
      "записка: вкладка «Согласование»",
      { kind: "memo", number: "СЗ-2026/031", path: `/eds/approvals/${seg("СЗ-2026/031")}` },
      `/eds/approvals/${seg("СЗ-2026/031")}?panel=open&tab=agree`,
    ],
    [
      "записка без номера в пути: из номера объекта",
      { kind: "memo", number: "СЗ-2026/031", path: "/eds/approvals?panel=open" },
      `/eds/approvals/${seg("СЗ-2026/031")}?panel=open&tab=agree`,
    ],
  ] as const)("%s", (_name, object, expected) => {
    expect(objectLink(object)).toBe(expected);
  });

  it.each([
    [
      "сообщение клиента (передача) — диалог в «Ждут ответа», номер лида в адресе",
      { kind: "lead", number: "L-2041", path: "/crm/messages?lead=L-2041" },
    ],
    [
      "лид из поиска — карточка в «Все лиды»",
      { kind: "lead", number: "L-2041", path: "/crm/leads?lead=L-2041&panel=open&tab=card" },
    ],
    [
      "свой документ — реестр с карточкой в окне",
      { kind: "memo", number: "СЗ-2026/040", path: `/eds/documents?doc=${UUID}` },
    ],
    [
      "отправленное КП — «Исходящие» без родного экрана: адрес не трогаем",
      {
        kind: "quote",
        number: "КП-2026/118",
        path: `/eds/outbox/${seg("КП-2026/118")}?panel=open&tab=card`,
      },
    ],
    [
      "счёт — раздел без экрана",
      {
        kind: "invoice",
        number: "СЧ-2026/142",
        path: `/eds/payments/${seg("СЧ-2026/142")}?panel=open&tab=payment`,
      },
    ],
    ["адрес не из карты Платформы", { kind: "letter", number: "ВХ-1/26", path: "/somewhere/else" }],
  ] as const)("без правки: %s", (_name, object) => {
    expect(objectLink(object)).toBe(object.path);
  });

  it("раздел «Входящие» не открывает КП из списка: чужой вид объекта адрес не достраивает", () => {
    const object = { kind: "quote", number: "КП-2026/118", path: "/eds/inbox" } as const;
    expect(objectLink(object)).toBe("/eds/inbox");
  });

  it("номер объекта из адреса: карточка — :id, список — ?lead= / ?request=, иначе нет объекта", () => {
    expect(objectIdOf({ objectId: "ВХ-104/26" }, "")).toBe("ВХ-104/26");
    expect(objectIdOf({}, "?lead=L-2041&panel=open")).toBe("L-2041");
    expect(objectIdOf({}, "?request=ЗВ-2026-104")).toBe("ЗВ-2026-104");
    expect(objectIdOf({}, "?panel=open")).toBeUndefined();
  });

  it("routeTarget: раздел и объект из пути или ?lead=; адрес не из карты — undefined", () => {
    expect(routeTarget("/crm/leads?lead=L-2041&panel=open")).toMatchObject({
      module: "crm",
      section: "leads",
      objectId: "L-2041",
    });
    expect(routeTarget("/eds/drafts/%D0%9A%D0%9F-2026%2F118")?.objectId).toBe("КП-2026/118");
    expect(routeTarget("/nowhere")).toBeUndefined();
  });
});

describe("ЕД-7: метки блока решения в ссылках совпадают с картами раздела", () => {
  it("«Резолюция», «Одобрение», «Согласование» — метки `DecisionCenter` на карточках (форма в центре, а не вкладка окна)", () => {
    expect(Object.fromEntries(Object.entries(DECISION_TABS).map(([k, v]) => [k, v.tab]))).toEqual({
      "eds.inbox": "resolution",
      "eds.drafts": "approve",
      "eds.approvals": "agree",
    });
  });
});

describe("адреса записей: один помощник на сторону", () => {
  it("карточка счёта по id и «К выставлению» — те же адреса, что отдаёт BFF (`invoice_ref`)", () => {
    expect(invoiceCardPath(4401)).toBe("/eds/payments/4401?panel=open&tab=payment");
    expect(INVOICES_TO_ISSUE_PATH).toBe("/eds/payments?show=to_issue");
  });
});
