import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";
import { chooseOption } from "./support/fields";

// КОНТРАКТ-РОЛИ: пока нашей подписи нет, бухгалтеру нечего отмечать (ни «Отметить: подписан», ни скана); менеджеру без права
// каждое закрытое действие говорит, кто его делает, а шапка — чего ждёт сделка; заметка при отметке подписи видна в карточке.
// Снимки — 1512×982 и 390×844 в `E2E_SCREENSHOT_DIR`, axe на обеих ширинах.
const DOCS = { role: "region", name: "Документы проекта" } as const;
const WIDTHS = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
];
const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;
const NOTE = "Подписан в офисе, оригинал у юриста";

async function evidence(page: Page, name: string): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  for (const size of WIDTHS) {
    await page.setViewportSize(size);
    await shot(page, `${name}-${String(size.width)}`);
    await waitForMotionEnd(page);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(
      results.violations.map(
        (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`,
      ),
      `${name}, ${String(size.width)}`,
    ).toEqual([]);
  }
  await page.setViewportSize(WIDTHS[0] ?? { width: 1512, height: 982 });
}

async function openProject(page: Page, n: number): Promise<void> {
  await spaGoto(page, PR(n));
  await expect(
    page.getByRole("heading", { level: 1, name: `Проект ПР-2026-${String(n).padStart(3, "0")}` }),
  ).toBeVisible();
}

test.describe("Договор: кто что делает", () => {
  test.skip(({ isMobile }) => isMobile, "ширины 1512 и 390 переключаются внутри сценария");

  test("клиент согласовал раньше нашей подписи: бухгалтеру отмечать нечего, после подписи — заметка видна", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await page.setViewportSize(WIDTHS[0] ?? { width: 1512, height: 982 });
    await openProject(page, 111);
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await panel.getByRole("button", { name: "На согласование клиенту" }).click();
    await expect(panel.getByText(/Договор у контрагента\./)).toBeVisible();
    await chooseOption(panel.getByLabel("Как клиент сообщил"), "почта");
    await panel.getByLabel("Кто со стороны клиента").fill("Каримов А., снабженец");
    await panel.getByRole("button", { name: "Отметить: согласован клиентом" }).click();

    // нашей подписи нет: ни отметки, ни скана; шапка называет, чего ждёт сделка
    await expect(panel.getByText(/Ждёт нашей подписи\./)).toBeVisible();
    await expect(panel.getByRole("button", { name: "Отметить: подписан" })).toHaveCount(0);
    await expect(panel.getByLabel("Скан подписанного договора")).toHaveCount(0);
    await expect(page.getByTestId("project-awaiting")).toHaveText("Ждём: подпись уполномоченного");
    await evidence(page, "ctroles-before-our-signature");

    // подписал уполномоченный: отметка появилась; заметка видна в карточке рядом с датой
    const status = await page.evaluate(() =>
      fetch("/api/v1/eds/projects/111/mock/signing-step", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ visas: "signed" }),
      }).then((r) => r.status),
    );
    expect(status).toBe(200);
    await page.waitForTimeout(5_500); // кеш карточки живёт `staleTime` клиента
    await spaGoto(page, "/eds/projects");
    await expect(page.getByRole("heading", { level: 1, name: /Проекты/ })).toBeVisible();
    await openProject(page, 111);
    await expect(page.getByTestId("project-awaiting")).toHaveText(
      "Ждём: отметку о подписи клиента — Демо Бухгалтеров, Демо Директоров",
    );
    await panel.getByLabel("Или заметка").fill(NOTE);
    await panel.getByRole("button", { name: "Отметить: подписан" }).click();
    await expect(panel.getByText("Договор подписан.").first()).toBeVisible();
    await expect(panel.locator("dd", { hasText: "Подписан обеими" })).toHaveCount(0);
    await expect(panel.locator("dd", { hasText: `заметка: ${NOTE}` })).toBeVisible();
    await evidence(page, "ctroles-signed-with-note");
  });

  test("без права «Проекты · Работать»: закрытые действия называют, кто их делает; указаний и «Ждём» нет", async ({
    page,
  }) => {
    await loginAndWait(page, "engineer@demo.example");
    await page.setViewportSize(WIDTHS[0] ?? { width: 1512, height: 982 });
    await openProject(page, 105);
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await expect(page.getByText("Только чтение", { exact: true })).toBeVisible();
    // CONTRACT-ROLE F2: «Ждём: …» — тем, кто может действовать; без права строки нет
    await expect(page.getByTestId("project-awaiting")).toHaveCount(0);
    await expect(panel.getByTestId("signing-why").first()).toHaveText(
      "Отправляет на визы: Демо Бухгалтеров, Демо Директоров",
    );
    await expect(panel.getByText("Недостаточно прав.")).toHaveCount(0);
    await evidence(page, "ctroles-manager-readonly");
  });

  test("юрист с правом «Проекты · Работать» ведёт договор: «Только чтения» нет, шапка говорит, чего ждём", async ({
    page,
  }) => {
    await loginAndWait(page, "lawyer@demo.example");
    await page.setViewportSize(WIDTHS[0] ?? { width: 1512, height: 982 });
    await openProject(page, 105);
    // LAWYER-PROJECTS: у шаблона «Юрист» раздел «Проекты» — «Работать»
    await expect(page.getByText("Только чтение", { exact: true })).toHaveCount(0);
    await expect(page.getByTestId("project-awaiting")).toContainText("Ждём:");
    await evidence(page, "ctroles-lawyer-works");
  });
});
