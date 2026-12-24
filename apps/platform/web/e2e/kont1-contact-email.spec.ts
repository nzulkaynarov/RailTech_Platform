import { expect, test } from "@playwright/test";

import { confirmSend, loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// КОНТ-1 на MSW: в карточке клиента у контакта без e-mail — пометка и «Добавить e-mail»; адрес вводится тут же, после
// сохранения пометка исчезает. Подсказка КП «Добавить e-mail» ведёт сюда (`?contact=`). Длинное название — без прокрутки вбок.
// Снимки — в E2E_SCREENSHOT_DIR, если он задан.

const LONG_NAME =
  "Ташкентский машиностроительный завод имени Узбекского объединения тяжёлого оборудования и транспортного машиностроения";

for (const width of [1512, 390]) {
  test(`контакт без e-mail: добавить в карточке — пометка исчезает (${String(width)})`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширину задаёт сам спек");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
    // Три контакта, у одного нет ни e-mail, ни должности; название — больше 90 знаков
    const person = {
      is_primary: false,
      has_cabinet: false,
      can_act: false,
      has_phone: true,
      photo_url: null,
    };
    const shape = {
      id: "1003",
      name: LONG_NAME,
      people: [
        {
          ...person,
          id: "31",
          name: "Бобур Снабженцев",
          position: null,
          is_primary: true,
          has_email: false,
        },
        { ...person, id: "32", name: "Лола Бухгалтерова", position: "Бухгалтер", has_email: true },
        { ...person, id: "33", name: "Шохрух Мирзаалиев", position: "Инженер", has_email: true },
      ],
    };
    await page.addInitScript(
      `window.localStorage.setItem("rt-pf-mock-card-shape", ${JSON.stringify(JSON.stringify(shape))})`,
    );
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/clients?partner=1003&panel=open&tab=card");
    const panel =
      width === 390 ? page.getByRole("dialog").last() : page.locator("#pf-context-panel");
    await expect(panel.getByRole("heading", { name: LONG_NAME })).toBeVisible();
    await panel.getByRole("tab", { name: "Обзор" }).click();
    await expect(panel.getByText(/нет e-mail/)).toHaveCount(1);
    expect(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")).toBe(
      true,
    );
    await settledScreenshot(page, "kont1-card-people");

    await panel.getByRole("button", { name: "Добавить e-mail: Бобур Снабженцев" }).click();
    await panel.getByLabel("E-mail").fill("bobur@rel.example");
    await panel.getByLabel("Должность").fill("Начальник снабжения");
    await settledScreenshot(page, "kont1-card-editor");
    // ERP не отвечает: отказ назван, набранное в форме остаётся
    await panel.getByLabel("E-mail").fill("erp-down@rel.example");
    await panel.getByRole("button", { name: "Сохранить" }).click();
    await expect(panel.getByText(/Учёт не отвечает/)).toBeVisible();
    await expect(panel.getByLabel("E-mail")).toHaveValue("erp-down@rel.example");
    await expect(panel.getByLabel("Должность")).toHaveValue("Начальник снабжения");
    await settledScreenshot(page, "kont1-card-erp-down");
    await panel.getByLabel("E-mail").fill("bobur@rel.example");
    await panel.getByRole("button", { name: "Сохранить" }).click();

    await expect(panel.getByText(/нет e-mail/)).toHaveCount(0);
    await expect(panel.getByLabel("E-mail")).toHaveCount(0);
    await settledScreenshot(page, "kont1-card-saved");
  });

  test(`«Люди»: компания клиента подписана «Клиент» (${String(width)})`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширину задаёт сам спек");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/chats/contacts");
    await expect(page.getByRole("heading", { level: 1, name: "Люди" })).toBeVisible();
    await expect(page.getByText("Демо Клиентов").first()).toBeVisible();
    await settledScreenshot(page, "kont1-people");
  });
}

test("подсказка КП ведёт к форме контакта без e-mail", async ({ page, isMobile }) => {
  test.skip(isMobile, "ширину задаёт сам спек");
  await page.setViewportSize({ width: 1512, height: 982 });
  await loginAndWait(page, "manager@demo.example");
  await spaGoto(page, "/crm/clients?partner=1003&contact=31&panel=open&tab=card");
  const panel = page.locator("#pf-context-panel");
  await panel.getByRole("tab", { name: "Обзор" }).click();
  await expect(panel.getByLabel("E-mail")).toBeVisible();
});

for (const width of [1512, 390]) {
  test(`КП: подсказка «нет e-mail» со ссылкой «Добавить e-mail» (${String(width)})`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширину задаёт сам спек");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(
      page,
      "/eds/drafts/" + encodeURIComponent("КП-2026/117") + "?panel=open&tab=approve",
    );
    const form = page.getByRole("form", { name: "Одобрение КП" });
    await expect(form.getByRole("link", { name: "Добавить e-mail" })).toBeVisible();
    await settledScreenshot(page, "kont1-quote-hint");
    await form.getByRole("button", { name: "Одобрить КП" }).click();
    await confirmSend(page);
    const report = page.getByRole("list", { name: "Каналы отправки" });
    await expect(report.getByRole("link", { name: "Добавить e-mail" })).toHaveAttribute(
      "href",
      "/crm/clients?partner=1003&contact=31&panel=open&tab=card",
    );
  });
}

for (const width of [1440, 390]) {
  test(`человек один на обеих вкладках карточки (${String(width)})`, async ({ page, isMobile }) => {
    test.skip(isMobile, "ширину задаёт сам спек");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/clients/3?panel=open&tab=card");
    const panel =
      width === 390 ? page.getByRole("dialog").last() : page.locator("#pf-context-panel");
    // вкладка клиента открыта первой и остаётся смонтированной
    await expect(panel.getByText("Начальник снабжения")).toBeVisible();
    const overview = panel.getByRole("tabpanel", { name: "Обзор" });
    const requests = panel.getByRole("tabpanel", { name: "Заявки и проекты" });
    await panel.getByRole("tab", { name: "Обзор" }).click();
    await overview.getByRole("button", { name: "Добавить e-mail: Бобур Снабженцев" }).click();
    await overview.getByLabel("Должность").fill("Директор по закупкам");
    await overview.getByLabel("E-mail").fill("bobur@relservice.example");
    await overview.getByRole("button", { name: "Сохранить" }).click();
    await expect(overview.getByLabel("E-mail")).toHaveCount(0);
    await expect(overview.getByText(/Директор по закупкам/)).toBeVisible();
    await settledScreenshot(page, "tabs-overview");
    await expectNoViolations(page, `tabs ${String(width)}`);

    await panel.getByRole("tab", { name: "Заявки и проекты" }).click();
    const person = requests.getByText("Директор по закупкам");
    await expect(person).toBeVisible();
    await expect(requests.getByText(/bobur@relservice\.example/)).toBeVisible();
    await expect(requests.getByText("Начальник снабжения")).toHaveCount(0);
    await person.scrollIntoViewIfNeeded();
    expect(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")).toBe(
      true,
    );
    await settledScreenshot(page, "tabs-requests");
    await expectNoViolations(page, `tabs ${String(width)}`);
  });
}
