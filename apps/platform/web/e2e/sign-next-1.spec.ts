import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-NEXT-1: карточка проекта называет подписанта и даёт ему «Подписать» — то же окно, что из «Задач».
// Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-next-1`.
test.describe("SIGN-NEXT-1", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  const APPROVAL = "d1a00000-0000-4000-8000-000000000111";
  const STATES = [
    {
      name: "visas collected, sending allowed",
      shot: "project-sign",
      user: "director@demo.example",
      visas: "collected",
      awaiting: { waits_for: "sign", signing_step: "sign", who: "Демо Директоров" },
      line: "Ждём подпись: Демо Директоров",
      button: "Подписать",
    },
    {
      name: "visas are being collected",
      shot: "project-visa",
      user: "accountant@demo.example",
      visas: "pending",
      awaiting: { waits_for: "visas", signing_step: "visa", who: "Демо Бухгалтеров" },
      line: "Ждём: визы по договору — Демо Бухгалтеров",
      button: "Завизировать",
    },
    {
      name: "the line is about the client, the signature is still awaited",
      shot: "project-client",
      user: "director@demo.example",
      visas: "collected",
      awaiting: { waits_for: "client", signing_step: "sign", who: null },
      signers: "Демо Директоров",
      line: "Ждём: согласие клиента по договору",
      button: "Подписать",
    },
  ] as const;

  for (const state of STATES) {
    for (const width of [1440, 390] as const) {
      test(`${state.name}, ${String(width)}`, async ({ page }) => {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
        await loginAndWait(page, state.user);
        // Только мок: состояние маршрута подписи по договору проекта
        await page.evaluate(
          (body) =>
            fetch("/api/v1/eds/projects/111/mock/signing-step", {
              method: "POST",
              headers: { "content-type": "application/json" },
              body,
            }),
          JSON.stringify({
            visas: state.visas,
            number: "CT-2026-111",
            awaiting: {
              ...state.awaiting,
              who: state.awaiting.who === null ? [] : [{ id: 3, name: state.awaiting.who }],
              signing_who: "signers" in state ? [{ id: 3, name: state.signers }] : [],
              signing_approval_id: APPROVAL,
            },
          }),
        );
        await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
        await expect(page.getByTestId("project-awaiting")).toHaveText(state.line);
        if ("signers" in state) {
          await expect(page.getByTestId("project-signers")).toHaveText(
            `Ждём подпись: ${state.signers}`,
          );
        }
        await expect(page.locator(".ant-btn-primary:visible")).toHaveText([state.button]);
        await expectNoViolations(page, `${state.shot} ${String(width)}`);
        await settledScreenshot(page, state.shot);

        await page.getByRole("button", { name: state.button, exact: true }).click();
        const window = page.getByRole("dialog");
        await expect(window.locator("canvas").first()).toBeVisible();
        await expect(window).toContainText("CT-2026-111");
        await expectNoViolations(page, `${state.shot} window ${String(width)}`);
        await settledScreenshot(page, `${state.shot}-window`);
      });
    }
  }
});
