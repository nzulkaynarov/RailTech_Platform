import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";

// ЛИД-ФАЙЛ-1: файл клиента не теряется до расчёта. «Создать · Лид» принимает файл и кладёт его в переписку лида;
// форма «Создать заявку» берёт файл клиента из переписки сама (без «В заявку» и без второй загрузки); дальше он идёт
// в исходники заявки (серверные шаги — тесты ERP и CRM). 1440 и 390 px, axe.
const WIDTHS = [1440, 390];
const PDF = {
  name: "запрос-клиента.pdf",
  mimeType: "application/pdf",
  buffer: Buffer.from("%PDF-1.4 x"),
};

async function violations(page: Page): Promise<string[]> {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  return results.violations.map((v) => v.id);
}

for (const width of WIDTHS) {
  test(`«Создать · Лид» с файлом клиента: лид создан, файл ушёл к нему, ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?new=1&panel=open&tab=card");
    const requests: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && /\/crm\/leads(\/[^/]+\/files)?$/.test(request.url()))
        requests.push(new URL(request.url()).pathname);
    });
    await page.getByLabel("Имя").fill("Файл Клиентов");
    await page.getByLabel("Телефон").fill("+998 90 555 01 01");
    await page.getByLabel("Файл клиента").setInputFiles(PDF);
    await expect(page.getByText("запрос-клиента.pdf")).toBeVisible();
    await settledScreenshot(page, "lid-file-1-new-lead");
    expect(await violations(page)).toEqual([]);
    await page.getByRole("button", { name: "Создать лид" }).click();
    await expect(page).toHaveURL(/lead=L-\d+/);
    expect(requests.map((r) => r.replace(/L-\d+/, "L-N"))).toEqual([
      "/api/v1/crm/leads",
      "/api/v1/crm/leads/L-N/files",
    ]);
  });

  test(`CRM не приняла файл: лид остаётся, форма говорит об этом, ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await page.addInitScript("window.localStorage.setItem('rt-pf-mock-lead-file-down', '1')");
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?new=1&panel=open&tab=card");
    await page.getByLabel("Имя").fill("Файл Сбойный");
    await page.getByLabel("Телефон").fill("+998 90 555 02 02");
    await page.getByLabel("Файл клиента").setInputFiles(PDF);
    await page.getByRole("button", { name: "Создать лид" }).click();
    await expect(page.getByText(/Лид создан, но файл не приложился/)).toBeVisible();
    await expect(page.getByRole("link", { name: "Открыть лид" })).toBeVisible();
    await settledScreenshot(page, "lid-file-1-file-failed");
    expect(await violations(page)).toEqual([]);
    await page.evaluate("window.localStorage.removeItem('rt-pf-mock-lead-file-down')");
    await page.getByRole("button", { name: /Приложить ещё раз/ }).click();
    await expect(page).toHaveURL(/lead=L-\d+/);
  });

  test(`заявка из лида с файлом клиента: файл уже приложен, ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    const form = page.getByRole("form", { name: "Создать заявку" });
    await form.getByRole("button", { name: /^Запрос/, expanded: false }).click();
    await expect(form.getByText("Загружено: письмо-директору.pdf")).toBeVisible();
    await settledScreenshot(page, "lid-file-1-request-form");
    expect(await violations(page)).toEqual([]);
  });

  test(`файл, приложенный к лиду, виден в его переписке, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await loginAndWait(page, "manager@demo.example");
    // тот же вызов, что делает «Создать · Лид»; мок кладёт файл в переписку, как CRM. До открытия переписки: уже открытая
    // тот же адрес не перечитывает
    const status = await page.evaluate(async () => {
      const body = new FormData();
      body.append(
        "file",
        new File(["%PDF-1.4 x"], "договор-клиента.pdf", { type: "application/pdf" }),
      );
      const response = await fetch("/api/v1/crm/leads/L-2041/files", { method: "POST", body });
      return response.status;
    });
    expect(status).toBe(201);
    await spaGoto(page, "/crm/leads?lead=L-2041&panel=open&tab=dialog");
    await expect(page.getByText("договор-клиента.pdf").first()).toBeVisible();
    await settledScreenshot(page, "lid-file-1-thread");
    expect(await violations(page)).toEqual([]);
  });
}
