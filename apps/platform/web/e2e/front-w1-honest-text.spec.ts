import { type Locator, type Page, expect, test } from "@playwright/test";

import { chooseOrAddAddressee, fillDate } from "./support/fields";
import {
  companyYear,
  loginAndWait,
  partnerCard,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";
import { expectNoViolations } from "./support/axe";

// ФРОНТ-1.6 «честный текст» на MSW, 1512 и 390 px, axe WCAG 2.1 AA: «отправлено» и «принято клиентом» — только по факту.
// Письмо-приглашение и запрос цены партнёру показывают итог почты (в очереди / не отправлено — почта не настроена);
// колокольчик называет приёмку и претензию, записанные сотрудником, «отмечено сотрудником». Снимки — E2E_SCREENSHOT_DIR.
const ORDER = `ЗП-${String(companyYear())}-030`;
const WIDTHS = [1512, 390] as const;

/** Кадр на контактах блока: боковое окно прокручивается внутри, список контактов — в начало кадра. */
async function contactsShot(page: Page, line: Locator, name: string): Promise<void> {
  await page.waitForTimeout(800); // карточка догружает «Предложения по позициям» и сбрасывает прокрутку
  await line.scrollIntoViewIfNeeded();
  await settledScreenshot(page, name);
}

async function size(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
}

for (const width of WIDTHS) {
  test(`запрос цены без почты: «не отправлено — почта не настроена», не «передан», ${String(width)}`, async ({
    page,
  }) => {
    await size(page, width);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/stock?view=orders");
    await page.getByRole("link", { name: "Создать заказ" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: "Новый заказ партнёру" }),
    ).toBeVisible();
    const create = page.getByRole("main");
    await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Партнёр");
    await create.getByRole("button", { name: /^Строки/, expanded: false }).click();
    const product = create.getByRole("combobox", { name: "Товар, строка 1" });
    await product.click();
    await product.pressSequentially("насос");
    await page.getByTitle(/Насос центробежный Н65 марки 1\/11/).click();
    await create.getByRole("spinbutton", { name: "Количество, строка 1" }).fill("4");
    await create.getByRole("button", { name: "Создать черновик" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
    ).toBeVisible();

    await page.getByRole("button", { name: "Запросить цену" }).click();
    const dialog = page.getByRole("dialog", { name: `Запросить цену · ${ORDER}` });
    await expect(dialog.getByText("В запрос войдёт 1 строка без цены.")).toBeVisible();
    // метка стенда: письмо не ушло — почта не настроена
    await dialog.getByLabel("Комментарий партнёру").fill("[mail-down]");
    await dialog.getByRole("button", { name: "Отправить запрос" }).click();
    // и в плашке заказа, и в журнале запросов — словами, без кода причины
    await expect(
      page.getByText("Запрос цены партнёру: не отправлено — почта не настроена"),
    ).toHaveCount(2);
    await expect(page.getByText("smtp_not_configured")).toHaveCount(0);
    // одно событие — одно сообщение: тост не повторяет и не отсылает к плашке, которая уже на экране
    await expect(page.getByText(/Запрос цены не отправлен/)).toHaveCount(0);
    await expect(page.getByText("Запрос цены передан")).toHaveCount(0);
    await expect(page.getByText(/Запрос цены передан .* — ждём ответа\./)).toHaveCount(0);
    await expectNoViolations(page, `запрос цены не отправлен, ${String(width)}`);
    await settledScreenshot(page, "price-request-not-sent");
  });

  test(`письмо партнёру: в очереди, затем «не отправлено — почта не настроена», ${String(width)}`, async ({
    page,
  }) => {
    await size(page, width);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/stock?view=orders");
    await page.getByRole("link", { name: "Создать заказ" }).click();
    const create = page.getByRole("main");
    await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Партнёр");
    await create.getByRole("button", { name: /^Строки/, expanded: false }).click();
    const product = create.getByRole("combobox", { name: "Товар, строка 1" });
    await product.click();
    await product.pressSequentially("насос");
    await page.getByTitle(/Насос центробежный Н65 марки 1\/11/).click();
    await create.getByRole("spinbutton", { name: "Количество, строка 1" }).fill("4");
    await create.getByRole("textbox", { name: "Цена партнёра за единицу, строка 1" }).fill("250");
    await fillDate(create.getByLabel("Ожидаемая дата"), "2099-01-10");
    await create.getByRole("button", { name: "Создать черновик" }).click();
    await page.getByRole("button", { name: "Отправить партнёру" }).click();
    await page
      .getByRole("dialog", { name: `Отправить заказ ${ORDER} партнёру` })
      .getByRole("button", { name: "Отправить письмо" })
      .click();
    await expect(
      page.getByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
    ).toBeVisible();
    // на 390 «Сведения» свёрнуты в панель — строка «Письмо партнёру» видна на широком экране
    const queued = page.getByText("в очереди почты — итог появится здесь");
    if (width === 1512) await expect(queued).toBeVisible();
    await expect(page.getByText("Письмо партнёру: отправлено")).toHaveCount(0);
    await expectNoViolations(page, `письмо партнёру в очереди, ${String(width)}`);
    await settledScreenshot(page, "partner-letter-queued");

    // почтовый сервис вернул итог: почта не настроена
    await page.evaluate(
      `(() => {
        const key = "rt-pf-mock-stock-v1";
        const state = JSON.parse(window.localStorage.getItem(key) ?? "{}");
        const order = state.orders.find((o) => o.number === ${JSON.stringify(ORDER)});
        if (order) order.mail = { state: "failed", reason: "smtp_not_configured" };
        window.localStorage.setItem(key, JSON.stringify(state));
      })()`,
    );
    await page.reload();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
    ).toBeVisible();
    await expect(page.getByText("Письмо партнёру не ушло: почта не настроена.")).toBeVisible();
    if (width === 1512) await expect(queued).toHaveCount(0);
    await expectNoViolations(page, `письмо партнёру не отправлено, ${String(width)}`);
    await settledScreenshot(page, "partner-letter-not-sent");
  });

  test(`приглашение в кабинет: итог письма у контакта — в очереди и не отправлено, ${String(width)}`, async ({
    page,
  }) => {
    await size(page, width);
    await loginAndWait(page, "supply@demo.example");

    // контакт, которому письмо не ушло: «не отправлено — почта не настроена»
    await spaGoto(page, "/erp/catalog?part=suppliers&supplier=3");
    const failedCard = partnerCard(page, "ИП «Восточный склад»");
    const failedBlock = failedCard.getByRole("region", { name: "Доступ в кабинет" });
    await expect(
      failedBlock.getByText("Письмо-приглашение: не отправлено — почта не настроена"),
    ).toBeVisible();
    const hide = page.locator("#pf-context-panel .pf-panel-hide");
    if (width === 390 && (await hide.isVisible())) await hide.click();
    await expectNoViolations(page, `приглашение не отправлено, ${String(width)}`);
    await contactsShot(
      page,
      failedBlock.getByText("Письмо-приглашение: не отправлено — почта не настроена"),
      "invite-not-sent",
    );

    // только что приглашённому: передано почте, итога пока нет — не «отправлено»
    await spaGoto(page, "/erp/catalog?part=suppliers&supplier=1");
    const card = partnerCard(page, "ООО «Поставщик Север»");
    const block = card.getByRole("region", { name: "Доступ в кабинет" });
    await expect(block.getByText("Не открыт")).toBeVisible();
    if (width === 390 && (await hide.isVisible())) await hide.click();
    await block.getByRole("button", { name: "Пригласить: Азиз Тошматов" }).click();
    const ask = page.getByRole("dialog", { name: "Отправить приглашение в Кабинет?" });
    await ask.getByRole("button", { name: "Отправить", exact: true }).click();
    await expect(ask).toBeHidden();
    await expect(
      block.getByText("Письмо-приглашение: в очереди почты, итога пока нет"),
    ).toBeVisible();
    await expect(block.getByText("Приглашение передано на отправку.")).toBeVisible();
    await expectNoViolations(page, `приглашение в очереди, ${String(width)}`);
    await contactsShot(
      page,
      block.getByText("Письмо-приглашение: в очереди почты, итога пока нет"),
      "invite-queued",
    );
  });

  test(`колокольчик менеджера: приёмка и претензия, записанные сотрудником, ${String(width)}`, async ({
    page,
  }) => {
    await size(page, width);
    await loginAndWait(page, "manager@demo.example");
    await expect
      .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
      .toBeGreaterThan(0);
    await page.waitForTimeout(300);
    // тексты — те, что отдаёт ERP (`deal_notifications`, `delivery_lines`); мок только доставляет их в колокольчик
    for (const note of [
      { title: "Поставка принята: отмечено сотрудником", subtitle: "Сделка D-2026-014" },
      { title: "Акт принят: отмечено сотрудником", subtitle: "АКТ-2026/014" },
      { title: "Поставка оспорена: отмечено сотрудником", subtitle: "Сделка D-2026-014, строка 1" },
      { title: "Клиент оспорил поставку", subtitle: "Сделка D-2026-021, строка 2 · из Кабинета" },
    ]) {
      await page.evaluate(
        `window.__rtMockPushNotification?.(${JSON.stringify({ tab: "decisions", needs_action: false, ...note })})`,
      );
    }
    await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
    const center = page.getByRole("dialog", { name: "Центр уведомлений" });
    await expect(center.getByText("Поставка принята: отмечено сотрудником")).toBeVisible();
    await expect(center.getByText("Акт принят: отмечено сотрудником")).toBeVisible();
    await expect(center.getByText("Поставка оспорена: отмечено сотрудником")).toBeVisible();
    // претензию подал сам клиент в Кабинете — без пометки
    await expect(center.getByText("Клиент оспорил поставку")).toBeVisible();
    await waitForMotionEnd(page);
    await expectNoViolations(page, `колокольчик, отмечено сотрудником, ${String(width)}`);
    await settledScreenshot(page, "bell-marked-by-staff");
  });
}
