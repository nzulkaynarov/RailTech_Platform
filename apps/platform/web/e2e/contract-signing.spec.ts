import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";

// ДОГОВОР-ПОДПИСЬ: проект договора не отправлен клиенту — строка договора, шапка и слово в карточке называют один и тот же шаг
// пути «черновик → визы → на подписи → подписан» (поле `signing_state` ERP). Шаги EDS (визы поставлены, подписал
// уполномоченный) в моке двигает служебный запрос `mock/signing-step`: экран их не вызывает. Снимки — 1512 и 390.
const DOCS = { role: "region", name: "Документы проекта" } as const;
const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

async function settled(page: Page, name: string): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await shot(page, name);
}

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

async function openProject(page: Page, n: number): Promise<void> {
  await spaGoto(page, PR(n));
  await expect(
    page.getByRole("heading", { level: 1, name: `Проект ПР-2026-${String(n).padStart(3, "0")}` }),
  ).toBeVisible();
}

/** Ход дел в EDS без участия экрана; карточку читаем заново — уходим на список и возвращаемся. */
async function edsStep(page: Page, n: number, visas: "collected" | "signed"): Promise<void> {
  const status = await page.evaluate(
    ({ id, step }) =>
      fetch(`/api/v1/eds/projects/${String(id)}/mock/signing-step`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ visas: step }),
      }).then((r) => r.status),
    { id: n, step: visas },
  );
  expect(status).toBe(200);
  // кеш карточки живёт `staleTime` клиента (5 с): ждём, чтобы возврат на карточку прочитал её заново
  await page.waitForTimeout(5_500);
  await spaGoto(page, "/eds/projects");
  await expect(page.getByRole("heading", { level: 1, name: /Проекты/ })).toBeVisible();
  await openProject(page, n);
}

test.describe("Договор: путь подписи нашей стороны", () => {
  test.skip(({ isMobile }) => isMobile, "ширины 1512 и 390 переключаются внутри сценария");

  test("черновик → на визах → на подписи → подписан: метка, шапка и слово совпадают", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 104);
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await panel.getByRole("button", { name: "Сформировать проект договора по КП" }).click();

    // черновик: запроса подписи нет
    await expect(panel.getByText("Черновик", { exact: true })).toBeVisible();
    await expect(page.getByText("Готовим договор", { exact: true })).toBeVisible();

    // «На подпись»: одно сообщение — слово шага на карточке, всплывающего «отправлен» нет
    await panel.getByRole("button", { name: "На подпись" }).click();
    await expect(panel.getByText("На визах", { exact: true })).toBeVisible();
    await expect(page.getByText("Договор на визах", { exact: true })).toBeVisible();
    await expect(panel.getByTestId("contract-send-blocker")).toContainText("Нужны визы");
    await expect(panel.getByText("Черновик", { exact: true })).toHaveCount(0);
    await expect(panel.getByRole("button", { name: "На подпись" })).toHaveCount(0);
    await expect(page.getByText("Документ отправлен на подпись")).toHaveCount(0);
    for (const width of [1512, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await settled(page, "step-visas");
    }
    await expectNoViolations(page, "договор: на визах");

    // визы поставлены: ждёт подписи уполномоченного
    await page.setViewportSize({ width: 1512, height: 900 });
    await edsStep(page, 104, "collected");
    await expect(panel.getByText("На подписи", { exact: true })).toBeVisible();
    await expect(page.getByText("Договор на подписи", { exact: true })).toBeVisible();
    await expect(
      panel.getByText("Визы собраны. Договор ждёт подписи уполномоченного компании."),
    ).toBeVisible();
    await expect(panel.getByRole("button", { name: "На подпись" })).toHaveCount(0);
    for (const width of [1512, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await settled(page, "step-on-signature");
    }
    await expectNoViolations(page, "договор: на подписи");

    // подписал уполномоченный: имя подписанта, дальше — клиенту
    await page.setViewportSize({ width: 1512, height: 900 });
    await edsStep(page, 104, "signed");
    await expect(panel.getByText("Подписан нами", { exact: true }).first()).toBeVisible();
    await expect(panel.locator("dt", { hasText: "Подписан нами" })).toBeVisible();
    await expect(panel.getByText("Подписан обеими сторонами")).toHaveCount(0);
    await expect(
      page.getByText("Договор подписан, отправьте клиенту", { exact: true }),
    ).toBeVisible();
    await expect(
      panel.getByText(/Договор подписан от компании: Рахимов А\., директор/),
    ).toBeVisible();
    await expect(panel.getByRole("button", { name: "На подпись" })).toHaveCount(0);
    for (const width of [1512, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await settled(page, "step-signed");
    }
    await expectNoViolations(page, "договор: подписан нами");
  });
});
