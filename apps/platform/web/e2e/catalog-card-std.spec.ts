import { expect, test } from "@playwright/test";

import { loginAndWait, openAvatarMenu, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";

// CATALOG-CARD-STD на MSW: «Добавить» бренд внутри выбора, виды документов товара как справочник «Справочники»
// (новый вид виден в форме загрузки, скрытый — нет), подсказки полей карточки. Снимки 1440 и 390 с axe —
// E2E_SCREENSHOT_DIR (docs/screens/catalog-card-std).
const WIDTHS = [1440, 390] as const;

for (const width of WIDTHS) {
  test(`карточка товара по стандарту · ${String(width)} px`, async ({ page }) => {
    test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    const shot = async (name: string) => {
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
    };

    // --- справочник видов документов: добавить вид, скрыть другой
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/dictionaries?list=doc%3Adocument-kinds");
    await expect(page.getByText("Паспорт изделия", { exact: true }).first()).toBeVisible();
    await shot("document-kinds");
    await expectNoViolations(page, "виды документов товара");

    await page.getByRole("button", { name: "Добавить значение" }).click();
    const form = page.getByRole("region", { name: "Новое значение" });
    await form.getByRole("textbox", { name: "Код" }).fill("quality-cert");
    await form
      .getByRole("textbox", { name: "Название по-русски" })
      .fill("Сертификат качества изготовителя");
    await form.getByRole("checkbox", { name: "Имеет срок действия" }).check();
    await shot("document-kinds-add");
    await expectNoViolations(page, "вид документа: форма");
    await form.getByRole("button", { name: "Сохранить" }).click();
    await expect(
      page.getByText("Сертификат качества изготовителя", { exact: true }).first(),
    ).toBeVisible();

    const hide = page.getByRole("button", { name: "Действия: Инструкция" });
    await hide.click();
    await page.getByRole("menuitem", { name: "Скрыть" }).click();
    await expect(page.getByText("Скрыто").first()).toBeVisible();

    // --- карточка товара снабженца: подсказки, бренд, форма загрузки
    await openAvatarMenu(page);
    await page.getByRole("menuitem", { name: "Выйти" }).click();
    await expect(page).toHaveURL(/\/login/);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/catalog?item=1");
    const card = page.getByRole("dialog", { name: "Кабель силовой ВВГнг 3×2,5" });
    await expect(card.getByText(/Номер стандарта или чертёж изготовителя/)).toBeVisible();
    await expect(card.getByText(/В КП идёт цена расчёта/)).toBeVisible();
    await expect(card.getByText(/После таможенного оформления, для КП не нужен/)).toBeVisible();
    if (width === 1440) {
      // подсказка — одна строка: высота не больше одной строки с запасом
      const lines = await card
        .locator(".pf-dl-hint")
        .evaluateAll((els) =>
          els.map(
            (el) => el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight),
          ),
        );
      expect(lines.length).toBeGreaterThanOrEqual(4);
      for (const n of lines) expect(n).toBeLessThan(1.5);
    }
    await shot("card-hints");
    await expectNoViolations(page, "карточка: подсказки полей");

    // форма загрузки документа: новый вид есть, скрытый «Инструкция» — нет
    await card.getByRole("button", { name: "Добавить документ" }).click();
    const upload = page.getByRole("dialog", { name: "Добавить документ" });
    await upload.getByRole("combobox", { name: "Вид" }).focus();
    await page.keyboard.press("ArrowDown");
    await expect(
      page
        .locator(".ant-select-item-option")
        .filter({ hasText: "Сертификат качества изготовителя" }),
    ).toHaveCount(1);
    await expect(
      page.locator(".ant-select-item-option").filter({ hasText: "Инструкция" }),
    ).toHaveCount(0);
    await shot("upload-kinds");
    // список antd закрывается до axe: его строки — известное исключение библиотеки, а форма вокруг проверяется
    await page.keyboard.press("Escape");
    await expectNoViolations(page, "форма загрузки документа: виды из справочника");
    await page.keyboard.press("Escape");

    // бренд: «Добавить» внутри выбора
    await spaGoto(page, "/erp/catalog?item=1");
    await card.getByRole("button", { name: "Изменить позицию" }).click();
    const edit = page.getByRole("dialog", { name: "Изменить позицию" });
    const brand = edit.getByRole("combobox", { name: "Изготовитель (бренд)" });
    await brand.focus();
    await page.keyboard.press("ArrowDown");
    await page.keyboard.type("Демо-Бренд");
    await expect(page.getByText("Добавить «Демо-Бренд»")).toBeVisible();
    await shot("brand-add-option");
    await expectNoViolations(page, "бренд: «Добавить» в выборе");
    await page.getByText("Добавить «Демо-Бренд»").click();
    const sheet = page.getByRole("dialog", { name: "Новый бренд" });
    await chooseOption(sheet.getByRole("combobox", { name: "Страна" }), "Германия");
    await shot("brand-add-sheet");
    await expectNoViolations(page, "бренд: форма «Добавить»");
    await sheet.getByRole("button", { name: "Добавить" }).click();
    await expect(sheet).toBeHidden();
    await expect(edit.locator(".ant-select-selection-item[title='Демо-Бренд']")).toBeVisible();
  });
}
