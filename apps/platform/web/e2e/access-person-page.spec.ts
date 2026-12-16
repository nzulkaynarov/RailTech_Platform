import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ACCESS-PERSON-PAGE на MSW: возможности человека правятся на месте, по одной строке (ADR-0033 п. 3, 6).
// Путь «дать сотруднику одну возможность»: список → имя (1) → уровень в строке (2) → «Сохранить» (3) → «Подтвердить» код (4).
// Снимки 1440 и 390 и axe — `E2E_SCREENSHOT_DIR=docs/screens/access-person-page`.
const WIDTHS = [1440, 390] as const;
const PAGE = '[data-testid="cap-page"]';
const BAR = "Несохранённые изменения";

async function scenario(page: Page, limits?: object): Promise<void> {
  // Строка, а не функция: у e2e нет DOM-типов. Свежий код включён, у администратора включён второй фактор.
  await page.addInitScript(`(() => {
    const s = window.localStorage;
    s.setItem("rt-pf-mock-step-up", "1");
    if (!s.getItem("rt-pf-mock-2fa")) s.setItem("rt-pf-mock-2fa", ${JSON.stringify(
      JSON.stringify({
        "u-demo-admin": {
          enabled: true,
          enabledAt: "2026-11-23T09:00:00Z",
          backup: ["A"],
          remembered: true,
        },
      }),
    )});
    ${limits ? `if (!s.getItem("rt-pf-mock-limits")) s.setItem("rt-pf-mock-limits", ${JSON.stringify(JSON.stringify(limits))});` : ""}
  })()`);
}

const row = (page: Page, key: string): Locator =>
  page.locator(PAGE).locator(`[data-capability="${key}"]`);
const level = (page: Page, key: string, name: string): Locator =>
  row(page, key).getByRole("radio", { name });

async function openPerson(page: Page, id: string, name: string): Promise<void> {
  await spaGoto(page, `/admin/org/${id}`);
  await expect(page.locator(PAGE).getByRole("heading", { level: 1, name })).toBeVisible();
  await expect(level(page, "leads", "Работать")).toBeAttached();
}

/** Уровень строки из ответа сервера (мок хранит состояние в памяти страницы: перезагрузка его бы стёрла, поэтому читаем без неё). */
async function savedLevel(page: Page, key: string): Promise<string | undefined> {
  return page.evaluate(async (rowKey) => {
    const res = await fetch("/api/v1/admin/users/u-demo-manager/capabilities");
    const find = (node: unknown): string | undefined => {
      if (Array.isArray(node)) {
        for (const item of node) {
          const hit = find(item);
          if (hit) return hit;
        }
      } else if (node && typeof node === "object") {
        const rec = node as Record<string, unknown>;
        if (rec["key"] === rowKey && typeof rec["level"] === "string") return rec["level"];
        for (const value of Object.values(rec)) {
          const hit = find(value);
          if (hit) return hit;
        }
      }
      return undefined;
    };
    return find(await res.json());
  }, key);
}

for (const width of WIDTHS) {
  test.describe(`страница человека: возможности, ${String(width)}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    });

    test("повысить: «вместе с этим», код, сохранилось", async ({ page }) => {
      await scenario(page);
      await loginAndWait(page, "admin@demo.example");
      await openPerson(page, "u-demo-manager", "Демо Менеджеров");
      // галочек ролей нет; единственная — отметка-ограничение строки «Каталог»
      await expect(page.getByTestId("cap-rows").getByRole("checkbox")).toHaveCount(1);
      await settledScreenshot(page, "person-page");

      await level(page, "quote", "Решать").check({ force: true });
      const bar = page.getByRole("region", { name: BAR });
      await expect(bar).toContainText("Изменено: 1");
      await expect(bar.getByRole("button", { name: "Сохранить" })).toBeEnabled();
      await bar.getByRole("button", { name: "Сохранить" }).scrollIntoViewIfNeeded();
      await expectNoViolations(page, `person bar ${String(width)}`);
      await settledScreenshot(page, "person-page-bar");

      await bar.getByRole("button", { name: "Сохранить" }).click();
      const dialog = page.getByRole("dialog", { name: "Введите код из приложения" });
      await expect(dialog).toBeVisible();
      await dialog.getByLabel("Код из приложения или резервный").fill("123456");
      await settledScreenshot(page, "person-page-code");
      await dialog.getByRole("button", { name: "Подтвердить" }).click();
      await expect(page.getByText("Сохранено")).toBeVisible();
      await expect(page.getByRole("region", { name: BAR })).toHaveCount(0);

      await expect(level(page, "quote", "Решать")).toBeChecked();
      expect(await savedLevel(page, "quote")).toBe("decide");
    });

    test("каталог: только свои карточки и назначенные поставщики; код не нужен", async ({
      page,
    }) => {
      await scenario(page);
      await loginAndWait(page, "admin@demo.example");
      await openPerson(page, "u-demo-manager", "Демо Менеджеров");
      const box = page.getByRole("checkbox", {
        name: "Каталог: свои карточки и назначенные поставщики",
      });
      await expect(box).not.toBeChecked();
      await box.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "catalog-scope");

      await box.check();
      const bar = page.getByRole("region", { name: BAR });
      await expect(bar).toContainText("Изменено: 1");
      await expect(bar.getByRole("button", { name: "Сохранить" })).toBeEnabled();
      await expectNoViolations(page, `catalog scope ${String(width)}`);
      await settledScreenshot(page, "catalog-scope-bar");

      await bar.getByRole("button", { name: "Сохранить" }).click();
      await expect(page.getByText("Сохранено")).toBeVisible();
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await expect(box).toBeChecked();
      await settledScreenshot(page, "catalog-scope-saved");
    });

    test("понизить: код не спрашивается, «вместе с этим» видно до сохранения", async ({ page }) => {
      await scenario(page);
      await loginAndWait(page, "admin@demo.example");
      await openPerson(page, "u-demo-manager", "Демо Менеджеров");

      await level(page, "requests", "Смотреть").check({ force: true });
      const bar = page.getByRole("region", { name: BAR });
      await expect(page.getByTestId("cap-together")).toContainText("Вместе с этим изменится:");
      await expect(bar.getByRole("button", { name: "Сохранить" })).toBeEnabled();
      await settledScreenshot(page, "person-page-together");
      await bar.getByRole("button", { name: "Сохранить" }).click();
      await expect(page.getByText("Сохранено")).toBeVisible();
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await expect(level(page, "requests", "Смотреть")).toBeChecked();
      expect(await savedLevel(page, "requests")).toBe("view");
    });

    test("человек без личной строки: одна строка «Добавится», даже понижение просит код", async ({
      page,
    }) => {
      await scenario(page, {
        cannotManage: [],
        cannotGrant: [],
        noPersonalRow: ["u-demo-manager"],
      });
      await loginAndWait(page, "admin@demo.example");
      await openPerson(page, "u-demo-manager", "Демо Менеджеров");
      await expect(page.getByText("ещё не заведены")).toHaveCount(0);
      await expect(level(page, "requests", "Смотреть")).toBeEnabled();
      await settledScreenshot(page, "person-page-no-row");

      // Понижение: у готовой строки код не спрашивают, при заведении строки спрашивают
      await level(page, "requests", "Смотреть").check({ force: true });
      const bar = page.getByRole("region", { name: BAR });
      await expect(page.getByTestId("cap-adds")).toHaveText(
        "Сохранение заведёт личные права. Добавится: загрузка файлов, просмотр людей и компаний",
      );
      await expect(bar.getByRole("button", { name: "Сохранить" })).toBeEnabled();
      await bar.getByRole("button", { name: "Сохранить" }).scrollIntoViewIfNeeded();
      await expectNoViolations(page, `person no row ${String(width)}`);
      await settledScreenshot(page, "person-page-no-row-bar");
      await bar.getByRole("button", { name: "Сохранить" }).click();
      const dialog = page.getByRole("dialog", { name: "Введите код из приложения" });
      await expect(dialog).toBeVisible();
      await dialog.getByLabel("Код из приложения или резервный").fill("123456");
      await settledScreenshot(page, "person-page-no-row-code");
      await dialog.getByRole("button", { name: "Подтвердить" }).click();
      await expect(page.getByText("Сохранено")).toBeVisible();
      await expect(level(page, "requests", "Смотреть")).toBeChecked();
      expect(await savedLevel(page, "requests")).toBe("view");
    });

    test("права меняются набором ролей: только объяснение со ссылкой на роли", async ({ page }) => {
      await scenario(page, {
        cannotManage: [],
        cannotGrant: [],
        accessRefusal: { "u-demo-manager": "admin" },
      });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/org/u-demo-manager");
      const note = page.getByTestId("cap-not-editable");
      await expect(note).toHaveText(
        "Права задаёт набор ролей — измените его в разделе Роли и права",
      );
      await expect(note.getByRole("link", { name: "Роли и права" })).toHaveAttribute(
        "href",
        "/admin/roles",
      );
      await expect(page.locator(PAGE).getByRole("radio")).toHaveCount(0);
      await expect(page.getByText("Ведёт")).toHaveCount(0);
      await expect(page.getByRole("region", { name: BAR })).toHaveCount(0);
      await expectNoViolations(page, `person not derivable ${String(width)}`);
      await settledScreenshot(page, "person-page-refusal");
    });

    test("затенённая строка: причина одной строкой, выбрать нельзя", async ({ page }) => {
      await scenario(page, { cannotManage: [], cannotGrant: [], capMax: { quote: "work" } });
      await loginAndWait(page, "admin@demo.example");
      await openPerson(page, "u-demo-manager", "Демо Менеджеров");

      await expect(level(page, "quote", "Решать")).toBeDisabled();
      await expect(level(page, "quote", "Смотреть")).toBeEnabled();
      await expect(row(page, "quote").getByText("Доступ выше вашего")).toBeVisible();
      await expect(level(page, "exceptional", "Нет")).toBeDisabled();
      await expect(page.getByRole("region", { name: BAR })).toHaveCount(0);
      await expectNoViolations(page, `person shaded ${String(width)}`);
      await settledScreenshot(page, "person-page-shaded");
    });

    test("человек выше уровня читающего: вся шкала затенена", async ({ page }) => {
      await scenario(page, { cannotManage: ["u-demo-director"], cannotGrant: [] });
      await loginAndWait(page, "admin@demo.example");
      await openPerson(page, "u-demo-director", "Демо Директоров");
      for (const radio of await page.locator(PAGE).getByRole("radio").all())
        await expect(radio).toBeDisabled();
    });

    test("отказ сервера «выше своего уровня»: текст правила выдачи, правки остаются", async ({
      page,
    }) => {
      await scenario(page);
      await loginAndWait(page, "admin@demo.example");
      await openPerson(page, "u-demo-manager", "Демо Менеджеров");
      await level(page, "quote", "Решать").check({ force: true });
      const bar = page.getByRole("region", { name: BAR });
      await expect(bar.getByRole("button", { name: "Сохранить" })).toBeEnabled();
      // права читающего изменились, пока страница была открыта: подсказки устарели
      await page.evaluate(
        `window.localStorage.setItem("rt-pf-mock-limits", ${JSON.stringify(
          JSON.stringify({ cannotManage: [], cannotGrant: [], capMax: { quote: "work" } }),
        )})`,
      );
      await bar.getByRole("button", { name: "Сохранить" }).click();
      await expect(bar.getByRole("alert")).toContainText(
        "Вы не можете выдать больше, чем имеете сами:",
      );
      await expectNoViolations(page, `person denial ${String(width)}`);
      await settledScreenshot(page, "person-page-denial");
    });
  });
}
