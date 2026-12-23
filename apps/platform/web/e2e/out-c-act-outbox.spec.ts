import { type Page, expect, test } from "@playwright/test";

import { confirmSend, loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// OUT-C: акт уходит клиенту только из окна «Отправка» (ПР-2026-097, MSW). Выпуск, «Только выпустить», отправка позже и
// «Выпустить заново» после возврата; до нажатия «Отправить» запрос акта не уходит. Снимки 1512/1280/390 и axe —
// docs/screens/out-c/.
const WIDTHS = [1512, 1280, 390] as const;
const NUMBER = "ПР-2026-097";

async function openProject(page: Page): Promise<void> {
  await spaGoto(page, `/eds/projects/${encodeURIComponent(NUMBER)}`);
  await expect(page.getByRole("heading", { level: 1, name: `Проект ${NUMBER}` })).toBeVisible();
}

const documents = (page: Page) => page.getByRole("region", { name: "Документы проекта" });

/** Тела запросов действий по акту: пока окно не подтверждено, их нет. */
function actRequests(page: Page): string[] {
  const bodies: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/eds\/projects\/[^/]+\/act$/.test(request.url())) {
      bodies.push(request.postData() ?? "");
    }
  });
  return bodies;
}

async function shot(page: Page, name: string): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await settledScreenshot(page, name);
}

async function cancelAct(page: Page): Promise<void> {
  const docs = documents(page);
  await docs.getByRole("button", { name: "Аннулировать акт…" }).click();
  await docs.getByLabel("Причина аннулирования").fill("Ошибка в сумме");
  await docs.getByRole("button", { name: "Аннулировать акт", exact: true }).click();
  await expect(docs.getByRole("button", { name: "Выпустить акт по проекту" })).toBeVisible();
}

for (const width of WIDTHS) {
  test(`акт: только из окна «Отправка», ${String(width)} px`, async ({ page, isMobile }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "accountant@demo.example");
    const sent = actRequests(page);
    await page.evaluate(`window.localStorage.setItem("rt-pf-mock-act-delivered", "on")`);
    await openProject(page);
    const docs = documents(page);
    await expect(docs.getByRole("button", { name: /^Отправить повторно акт/ })).toBeVisible();
    await docs.getByRole("button", { name: /^Отправить повторно акт/ }).scrollIntoViewIfNeeded();
    await shot(page, "act-row-sent");
    await expectNoViolations(page, "строка акта: отправлен");

    // «Выпустить»: сначала окно, запроса акта ещё нет
    await cancelAct(page);
    sent.length = 0;
    await docs.getByRole("button", { name: "Выпустить акт по проекту" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText("Выпустить и отправить акт клиенту?")).toBeVisible();
    await expect(dialog.getByText(/azamat@client\.example/)).toBeVisible();
    expect(sent).toEqual([]);
    await shot(page, "window-issue");
    await expectNoViolations(page, "окно «Отправка»: выпуск акта");
    await confirmSend(page);
    await expect(docs.getByText(/Отправлен клиенту/).last()).toBeVisible();
    expect(sent).toHaveLength(1);
    expect(sent[0]).toContain("send_token");

    // получателей нет: «Только выпустить», клиенту ничего
    await cancelAct(page);
    await page.evaluate(`window.localStorage.setItem("rt-pf-mock-act-nobody", "on")`);
    sent.length = 0;
    await docs.getByRole("button", { name: "Выпустить акт по проекту" }).click();
    await expect(dialog.getByText("Выпустить акт?")).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Отправить", exact: true })).toHaveCount(0);
    await shot(page, "window-release-only");
    await expectNoViolations(page, "окно «Отправка»: только выпустить");
    await dialog.getByRole("button", { name: "Только выпустить" }).click();
    await expect(docs.getByText("Клиент этот акт ещё не видит.")).toBeVisible();
    expect(sent).toHaveLength(1);
    expect(sent[0]).not.toContain("send_token");
    const send = docs.getByRole("button", { name: /^Отправить клиенту акт/ });
    await send.scrollIntoViewIfNeeded();
    await shot(page, "act-row-not-sent");
    await expectNoViolations(page, "строка акта: не отправлен");

    // получатели появились: отправка той же строкой и тем же окном
    await page.evaluate(`window.localStorage.removeItem("rt-pf-mock-act-nobody")`);
    await send.click();
    await expect(dialog.getByText(/Отправить акт .* клиенту\?/)).toBeVisible();
    await confirmSend(page);
    await expect(docs.getByText("Клиент этот акт ещё не видит.")).toHaveCount(0);

    // возврат и «Выпустить заново» — тем же окном
    await docs.getByRole("button", { name: "Заказчик вернул акт…" }).click();
    await docs.getByLabel("Причина возврата").fill("Опечатка в сумме");
    await docs.getByRole("button", { name: "Записать возврат" }).click();
    await docs.getByRole("button", { name: "Выпустить заново" }).click();
    await expect(dialog.getByText(/Выпустить заново и отправить акт/)).toBeVisible();
    await shot(page, "window-reissue");
    await confirmSend(page);
    await expect(docs.getByText(/Отправлен клиенту/).last()).toBeVisible();

    expect(
      await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"),
      "без горизонтальной прокрутки",
    ).toBe(true);
  });
}
