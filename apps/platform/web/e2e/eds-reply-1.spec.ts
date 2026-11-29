import AxeBuilder from "@axe-core/playwright";
import { type Locator, type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  openAvatarMenu,
  reveal,
  spaGoto,
  waitForMotionEnd,
  companyNoon,
} from "./support/app";
import {
  addAddressee,
  chooseOption,
  expectCompany,
  fillDate,
  openStep,
  pickFiles,
} from "./support/fields";

// EDS-REPLY-1 «Ответ на входящее» на MSW: требование ГНК → поручение «Подготовить ответ» исполнителю без права регистрировать →
// «Подготовить ответ» (форма заполнена из входящего) → «Передать на подпись» → у подписанта (директор) задача «Подписать
// исходящее» и уведомление → «Подписать» (номер — при подписании) → поручение исполнено, ВХ «Исполнено», исполнителю уведомление, связь
// видна с обеих сторон. Второй сценарий: письмо не ушло — метка «Не отправлено», уведомления, «Отправить ещё раз».
// Снимки 1440 и 390 с axe — E2E_SCREENSHOT_DIR (docs/screens/EDS-REPLY-1).
const WIDE = 1440;
const NARROW = 390;
const NUMBER = "IN-109/26";

function companyDay(offset: number): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Tashkent",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(companyNoon().getTime() + offset * 86_400_000));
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

async function at(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
}

/** Текущий экран на обеих ширинах: снимок (если задан каталог) и axe 0; после — снова широкий экран. */
async function both(page: Page, name: string, ready?: (page: Page) => Promise<void>) {
  for (const width of [WIDE, NARROW]) {
    await at(page, width);
    await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 10_000 });
    if (ready) await ready(page);
    await waitForMotionEnd(page);
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir) {
      await page.waitForTimeout(400);
      await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
    }
    await expectNoViolations(page, `${name} ${String(width)}`);
  }
  await at(page, WIDE);
}

async function switchTo(page: Page, email: string): Promise<void> {
  await at(page, WIDE);
  await openAvatarMenu(page);
  await page.getByRole("menuitem", { name: "Выйти" }).click();
  await expect(page).toHaveURL(/\/login/);
  await (await reveal(page.getByLabel("Электронная почта"))).fill(email);
  await (await reveal(page.getByLabel("Пароль"))).fill("demo-pass-1");
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page).toHaveURL(/\/dashboard\/queue$/);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
}

function queueRow(page: Page, text: string): Locator {
  return page
    .getByRole("region", { name: "Что ждёт вас" })
    .getByRole("listitem")
    .filter({ hasText: text });
}

function side(page: Page): Locator {
  return page.locator("#pf-context-panel");
}

/** Делопроизводитель регистрирует требование ГНК с проектом «Подготовить ответ» исполнителю, директор утверждает проект. */
async function incomingWithReplyInstruction(page: Page): Promise<void> {
  await at(page, WIDE);
  await loginAndWait(page, "registrar@demo.example");
  await spaGoto(page, "/eds/register");
  await chooseOption(
    await reveal(page.getByLabel("Вид документа")),
    "Требование или уведомление ГНК",
  );
  await reveal(page.getByLabel("Корреспондент (организация)", { exact: true }));
  await addAddressee(page, "ГНИ Мирабадского района", "305123456", "Корреспондент (организация)");
  await (await reveal(page.getByLabel("Исходящий номер отправителя"))).fill("14-02/3381");
  await (
    await reveal(page.getByLabel("Тема", { exact: true }))
  ).fill("Требование о представлении пояснений по НДС");
  await pickFiles(await reveal(page.getByLabel("Файл документа")), {
    name: "trebovanie.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4 demo"),
  });
  await expect(page.getByText("загружен")).toBeVisible();
  await openStep(page, "Срок, адресат и резолюция");
  await chooseOption(await reveal(page.getByLabel("Тип резолюции")), "Подготовить ответ");
  await chooseOption(
    await reveal(page.getByLabel("Ответственный")),
    "Демо Широков · Менеджер-универсал",
  );
  await fillDate(page.getByLabel("Срок исполнения"), companyDay(3));
  await openStep(page, "Проверка и регистрация");
  await page.getByRole("button", { name: "Зарегистрировать", exact: true }).click();
  await expect(page.getByText(new RegExp(`Зарегистрировано: ${NUMBER}`))).toBeVisible();

  await switchTo(page, "director@demo.example");
  await spaGoto(page, `/eds/inbox/${encodeURIComponent(NUMBER)}?panel=open&tab=resolution`);
  await page.getByRole("button", { name: "Утвердить проект" }).click();
  await expect(page.getByText("Резолюция наложена: поручение ушло исполнителям")).toBeVisible();
}

/** Исполнитель: «Подготовить ответ» → форма заполнена из входящего → текст → «Передать на подпись». */
async function executorHandsOver(page: Page, email: string, screens: boolean): Promise<void> {
  await switchTo(page, "universal@demo.example");
  await queueRow(page, `Подготовить ответ на письмо ${NUMBER}`)
    .getByRole("link", { name: /^(?!Открыть документ)[А-ЯЁ][а-яё ]+: / })
    .click();
  await page.getByRole("link", { name: "Ответить" }).click();
  await expect(page).toHaveURL(/\/eds\/new\?type=letter&reply_to=.*&reply_id=[0-9a-f-]{36}/);

  // Поля заполнены из входящего (корреспондент, ИНН, тема); почты в письме нет — пусто, вводит исполнитель.
  await expectCompany(page, "ГНИ Мирабадского района");
  await expect(page.getByLabel("Тема", { exact: true })).toHaveValue(
    /^На № 14-02\/3381 от \d{2}\.\d{2}\.\d{4}: Требование о представлении пояснений по НДС$/,
  );
  await expect(page.getByLabel("В ответ на входящее")).toHaveValue(NUMBER);
  await expect(page.getByLabel("Почта адресата")).toHaveValue("");
  await expect(
    page.getByText(/Заполнено из IN-109\/26: проверьте корреспондента, почту и тему/),
  ).toBeVisible();
  if (screens) await both(page, "reply-form-prefilled");

  // корреспондент связан с компанией при регистрации — он сразу адресат ответа, ИНН из карточки (СУЩ-2.6)
  await expect(page.getByText("ИНН 305123456", { exact: true })).toBeVisible();
  await (await reveal(page.getByLabel("Почта адресата"))).fill(email);
  await openStep(page, "Текст и вложения");
  await (
    await reveal(page.getByLabel("Текст", { exact: true }))
  ).fill(
    "На требование № 14-02/3381 сообщаем: расхождения вызваны поступлением счетов-фактур после отчётной даты.",
  );
  await openStep(page, "Проверка и отправка");
  await page.getByRole("button", { name: "Передать на подпись" }).click();
  await expect(page.getByText("Передано на подпись.")).toBeVisible();

  // На рабочем экране поручения: ответ передан, второго «Ответить» нет.
  await spaGoto(page, `/eds/tasks/${encodeURIComponent(NUMBER)}`);
  const block = page.getByRole("heading", { level: 2, name: "Ответ на письмо" });
  await expect(block).toBeVisible();
  await expect(page.getByText("Черновик передан на подпись.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Ответить" })).toHaveCount(0);
  if (screens) await both(page, "task-reply-handed");
}

test.describe("EDS-REPLY-1: ответ на входящее", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("поручение → «Подготовить ответ» → «Передать на подпись» → задача подписанту → ИСХ → поручение исполнено", async ({
    page,
  }) => {
    test.setTimeout(240_000);
    await incomingWithReplyInstruction(page);
    await executorHandsOver(page, "gni-mirabad@example.uz", true);

    // Подписант (по реестру — директор): уведомление и строка «Подписать исходящее» в «Моих задачах»; «Зарегистрировать» нет.
    await switchTo(page, "director@demo.example");
    const row = queueRow(page, `Подписать исходящее: ответ на ${NUMBER}`);
    await expect(row).toBeVisible();
    await expect(queueRow(page, "Зарегистрировать исходящее")).toHaveCount(0);
    await both(page, "queue-sign-reply");
    await spaGoto(page, "/dashboard/queue?panel=open&tab=notifications");
    await expect(page.getByText(`Подпишите ответ на ${NUMBER}`).first()).toBeVisible();
    await spaGoto(page, "/dashboard/queue");
    await queueRow(page, "Подписать исходящее")
      .getByRole("link", { name: /^(?!Открыть документ)[А-ЯЁ][а-яё ]+: / })
      .click();
    const card = side(page);
    await expect(card.getByText(/Передано на подпись: Демо Широков/)).toBeVisible();
    // Связь видна из ИСХ: «В ответ на IN-109/26» со ссылкой.
    await expect(card.getByText("В ответ на", { exact: true })).toBeVisible();
    await expect(card.getByRole("link", { name: new RegExp(NUMBER) })).toBeVisible();
    await both(page, "outgoing-draft-reply-to");
    // Регистрации без подписи нет (решение 2026-11-21 (3)): номер — при подписании.
    await expect(card.getByRole("button", { name: /Зарегистрировать/ })).toHaveCount(0);
    await card.getByRole("button", { name: "Подписать", exact: true }).click();
    await page.getByRole("button", { name: "Подписать письмо" }).click();
    await expect(page.getByText(/Письмо подписано: OUT-\d{3}\/26/)).toBeVisible();
    const log = card.getByRole("list", { name: "Журнал отправки" });
    await expect(log.getByRole("listitem").filter({ hasText: "Отправлено" })).toBeVisible({
      timeout: 30_000,
    });
    // Задача ушла сама.
    await spaGoto(page, "/dashboard/queue");
    await expect(queueRow(page, "Подписать исходящее")).toHaveCount(0);

    // Исполнитель: уведомление о регистрации, поручение исполнено, ответ виден в блоке «Ответ на письмо».
    await switchTo(page, "universal@demo.example");
    await expect(queueRow(page, `Подготовить ответ на письмо ${NUMBER}`)).toHaveCount(0);
    await spaGoto(page, "/dashboard/queue?panel=open&tab=notifications");
    await expect(page.getByText(/Ответ подписан: OUT-\d{3}\/26/).first()).toBeVisible();
    await spaGoto(page, `/eds/tasks/${encodeURIComponent(NUMBER)}`);
    await expect(page.getByText(/OUT-\d{3}\/26 отправлен адресату\./)).toBeVisible();
    await expect(page.getByRole("form", { name: "Отметить исполнение" })).toHaveCount(0);
    await both(page, "task-reply-sent");

    // Директор: ВХ «Исполнено», в карточке ВХ — тот же блок со ссылкой на ИСХ.
    await switchTo(page, "director@demo.example");
    await spaGoto(page, `/eds/inbox/${encodeURIComponent(NUMBER)}`);
    await expect(page.getByRole("heading", { level: 2, name: "Ответ на письмо" })).toBeVisible();
    await expect(page.getByText(/OUT-\d{3}\/26 отправлен адресату\./)).toBeVisible();
    await both(page, "inbox-reply-block");
    await spaGoto(page, "/eds/inbox?status=executed");
    await expect(
      page.getByRole("link", { name: `Показать письмо ${NUMBER} в боковом окне` }),
    ).toBeVisible();
  });

  test("письмо не ушло: метка «Не отправлено» в ИСХ и ВХ, уведомления автору и делопроизводителю, «Отправить ещё раз»", async ({
    page,
  }) => {
    test.setTimeout(240_000);
    await incomingWithReplyInstruction(page);
    await executorHandsOver(page, "office@nosmtp.example", false);

    await switchTo(page, "director@demo.example");
    await queueRow(page, "Подписать исходящее")
      .getByRole("link", { name: /^(?!Открыть документ)[А-ЯЁ][а-яё ]+: / })
      .click();
    const card = side(page);
    await card.getByRole("button", { name: "Подписать", exact: true }).click();
    await page.getByRole("button", { name: "Подписать письмо" }).click();
    await expect(
      card.getByText("Не отправлено: Почта не настроена — Настройки · Подключения · Почта"),
    ).toBeVisible({ timeout: 30_000 });
    await expect(card.getByText("Не отправлено", { exact: true })).toBeVisible();
    await both(page, "outgoing-not-sent");
    // Исполнитель тоже знает: уведомление и метка «Не отправлено» в блоке «Ответ на письмо».
    await switchTo(page, "universal@demo.example");
    await spaGoto(page, "/dashboard/queue?panel=open&tab=notifications");
    await expect(page.getByText(/Не отправлено: OUT-\d{3}\/26/).first()).toBeVisible();
    await spaGoto(page, `/eds/tasks/${encodeURIComponent(NUMBER)}`);
    const block = page
      .getByRole("heading", { level: 2, name: "Ответ на письмо" })
      .locator(
        "xpath=ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' ant-card ')][1]",
      );
    await expect(block.getByText("Не отправлено", { exact: true })).toBeVisible();
    await expect(block.getByText(/не ушёл адресату: Почта не настроена/)).toBeVisible();
    await both(page, "task-reply-not-sent");

    // Делопроизводитель тоже получил уведомление и может отправить ещё раз тем же путём — кнопка в карточке ИСХ.
    await switchTo(page, "registrar@demo.example");
    await spaGoto(page, "/dashboard/queue?panel=open&tab=notifications");
    await expect(page.getByText(/Не отправлено: OUT-\d{3}\/26/).first()).toBeVisible();
    await spaGoto(page, "/eds/documents?scope=all&kind=letter_out");
    await page
      .getByRole("link", { name: /^Открыть документ:/ })
      .first()
      .click();
    await expect(
      side(page).getByRole("button", { name: "Отправить адресату ещё раз" }),
    ).toBeVisible();
    // СЦ-1: исход — вверху карточки: письмо не ушло, причина и два действия; в списке строка с меткой «Не отправлено»
    await expect(side(page).getByText("Письмо не ушло адресату")).toBeVisible();
    await expect(side(page).getByRole("button", { name: "Вручено иначе" })).toBeVisible();
    await both(page, "letter-undelivered");
    await side(page).getByRole("button", { name: "Вручено иначе" }).click();
    await expect(side(page).getByText("Письмо не ушло адресату")).toHaveCount(0);
  });
});

/** Письмо из почты зарегистрировано с проектом «К исполнению» универсалу, директор утвердил — номер ВХ. */
async function mailLetterInExecution(page: Page): Promise<string> {
  await at(page, WIDE);
  await loginAndWait(page, "registrar@demo.example");
  await spaGoto(page, "/eds/mail/17");
  await page.getByRole("link", { name: "Зарегистрировать как ВХ" }).click();
  await expect(page.getByText("акт-сверки-октябрь.pdf")).toBeVisible();
  // корреспондент из письма — текст; его заводят организацией из контрагентов (СУЩ-2.6)
  await reveal(page.getByLabel("Корреспондент (организация)", { exact: true }));
  await addAddressee(page, "ООО «Демо-Поставка»", "", "Корреспондент (организация)");
  await openStep(page, "Срок, адресат и резолюция");
  await chooseOption(await reveal(page.getByLabel("Тип резолюции")), "К исполнению");
  await chooseOption(
    await reveal(page.getByLabel("Ответственный")),
    "Демо Широков · Менеджер-универсал",
  );
  await fillDate(page.getByLabel("Срок исполнения"), companyDay(3));
  await openStep(page, "Проверка и регистрация");
  await page.getByRole("button", { name: "Зарегистрировать", exact: true }).click();
  const done = page.getByText(/Зарегистрировано: IN-\d+\/\d+/);
  await expect(done).toBeVisible();
  const number = /IN-\d+\/\d+/.exec((await done.textContent()) ?? "")?.[0] ?? "";

  await switchTo(page, "director@demo.example");
  await spaGoto(page, `/eds/inbox/${encodeURIComponent(number)}?panel=open&tab=resolution`);
  await page.getByRole("button", { name: "Утвердить проект" }).click();
  await expect(page.getByText("Резолюция наложена: поручение ушло исполнителям")).toBeVisible();
  return number;
}

test.describe("Исполнение письма из почты (решение владельца 2026-11-11)", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("«К исполнению»: исполнитель видит само письмо и «Ответить»", async ({ page }) => {
    const number = await mailLetterInExecution(page);

    await switchTo(page, "universal@demo.example");
    await spaGoto(page, `/eds/tasks/${encodeURIComponent(number)}`);
    const letter = page.getByRole("heading", { level: 2, name: "Письмо" });
    await expect(letter).toBeVisible();
    await expect(page.getByText(/акт сверки взаимных расчётов/).first()).toBeVisible();
    await expect(page.getByRole("link", { name: "Ответить" })).toHaveAttribute(
      "href",
      /\/eds\/new\?type=letter&reply_to=/,
    );
    await both(page, "task-execute-letter");
  });
  test("«Закрыть без ответа» с причиной, автор резолюции возвращает в работу", async ({ page }) => {
    const number = await mailLetterInExecution(page);

    await switchTo(page, "universal@demo.example");
    await spaGoto(page, `/eds/tasks/${encodeURIComponent(number)}`);
    await page.getByRole("button", { name: "Ещё" }).click();
    await page.getByRole("menuitem", { name: "Закрыть без ответа" }).click();
    const dialog = page.getByRole("dialog", { name: `${number}: закрыть без ответа` });
    await chooseOption(await reveal(dialog.getByLabel("Причина")), "Недобросовестный контрагент");
    await (
      await reveal(dialog.getByLabel("Пояснение (обязательно)"))
    ).fill("Срывал поставки в 2025 году");
    await both(page, "task-close-dialog");
    await dialog.getByRole("button", { name: "Закрыть", exact: true }).click();
    await expect(
      page.getByText("Закрыто без ответа: Недобросовестный контрагент", { exact: true }),
    ).toBeVisible();

    await switchTo(page, "director@demo.example");
    await spaGoto(page, `/eds/tasks/${encodeURIComponent(number)}`);
    await expect(page.getByText("Срывал поставки в 2025 году", { exact: true })).toBeVisible();
    await both(page, "task-closed-author");
    await page.getByRole("button", { name: "Вернуть в работу" }).click();
    await expect(page.getByText(`${number} снова в работе`)).toBeVisible();
  });

  test("ответственный привлекает соисполнителя (план 1.9)", async ({ page }) => {
    const number = await mailLetterInExecution(page);

    await switchTo(page, "universal@demo.example");
    await spaGoto(page, `/eds/tasks/${encodeURIComponent(number)}`);
    await page.getByRole("button", { name: "Ещё" }).click();
    await page.getByRole("menuitem", { name: "Привлечь соисполнителя" }).click();
    const dialog = page.getByRole("dialog", { name: `${number}: соисполнитель` });
    await chooseOption(
      await reveal(dialog.getByLabel("Сотрудник")),
      "Демо Бухгалтеров · Бухгалтер",
    );
    await dialog.getByLabel("Что сделать").fill("Сверить акт с оборотами по счёту");
    await both(page, "task-co-executor-dialog");
    await dialog.getByRole("button", { name: "Привлечь" }).click();
    await expect(page.getByText(`Соисполнитель привлечён: ${number}`)).toBeVisible();
    await expect(page.getByText("Демо Бухгалтеров", { exact: true }).first()).toBeVisible();
  });
  test("«Передать в работу» служебной запиской: поручение закрыто, связь в карточке письма (план 1.9)", async ({
    page,
  }) => {
    const number = await mailLetterInExecution(page);

    await switchTo(page, "universal@demo.example");
    await spaGoto(page, `/eds/tasks/${encodeURIComponent(number)}`);
    await page.getByRole("button", { name: "Ещё" }).click();
    await page.getByRole("menuitem", { name: "Передать в работу" }).click();
    const dialog = page.getByRole("dialog", { name: `${number}: передать в работу` });
    await dialog.getByLabel("Служебная записка").check();
    await both(page, "task-hand-over-dialog");
    await dialog.getByRole("button", { name: "Продолжить" }).click();

    await expect(page).toHaveURL(/\/eds\/new\?type=memo&handover=/);
    await page.getByLabel("Тема").fill("Сверка взаимных расчётов с банком");
    await openStep(page, "Текст и вложения");
    await page
      .getByRole("textbox", { name: "Текст" })
      .fill("Прошу поручить бухгалтерии сверку по акту банка.");
    await openStep(page, "Проверка и отправка");
    await page.getByRole("button", { name: "Отправить на согласование" }).click();
    await expect(page.getByText(new RegExp(`письмо ${number} передано в работу`))).toBeVisible();

    await spaGoto(page, `/eds/tasks/${encodeURIComponent(number)}`);
    await expect(page.getByText("Передано в работу", { exact: true })).toBeVisible();
    await both(page, "task-handed-over");
  });

  test("«Передать в работу» подключением партнёра: заявка в очереди, поручение закрыто (план 1.9)", async ({
    page,
  }) => {
    const number = await mailLetterInExecution(page);

    await switchTo(page, "universal@demo.example");
    await spaGoto(page, `/eds/tasks/${encodeURIComponent(number)}`);
    await page.getByRole("button", { name: "Ещё" }).click();
    await page.getByRole("menuitem", { name: "Передать в работу" }).click();
    const choose = page.getByRole("dialog", { name: `${number}: передать в работу` });
    await choose.getByLabel("Подключение партнёра").check();
    await choose.getByRole("button", { name: "Продолжить" }).click();
    const form = page.getByRole("dialog", { name: `${number}: подключение партнёра` });
    await form.getByLabel("Контактное лицо").fill("Анвар Колёсов");
    await form.getByLabel("Почта").fill("wheels@example.com");
    await both(page, "task-hand-over-partner");
    await form.getByRole("button", { name: "Создать заявку" }).click();
    await expect(page.getByText(`Письмо ${number} передано в работу`)).toBeVisible();
    await expect(page.getByText("Передано в работу", { exact: true })).toBeVisible();
  });
});
