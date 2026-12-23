import type { Locator, Page } from "@playwright/test";
import { expect } from "@playwright/test";

import { checkGeometry, trackRequests } from "./geometry";

export const DEMO_PASSWORD = "demo-pass-1";

/**
 * Часы e2e (ЧАСЫ-1). Мок-данные считаются «сейчас минус N минут» от часов страницы, а интерфейс пишет «сегодня» и «вчера» по
 * календарю компании (`Asia/Tashkent`). В первые часы после полуночи «90 минут назад» — это вчера, и спек, проверявший «вчера нет»,
 * краснел только ночью. Поэтому каждый вход (`login`) ставит странице часы, которые идут, но стартуют с сегодняшнего полудня по Ташкенту (подменяется только `Date`),
 * считая день по настоящим часам: от часа запуска ничего не зависит, а календарь остаётся сегодняшним (даты, зашитые в моках
 * «после сегодня», работают как прежде). Спеку, которому нужно своё время, — `holdClock(page, момент)` или `holdClock(page)`
 * (тогда часами управляет он сам, например `page.clock.install()`); вызывать до входа.
 */
const CLOCK_HELD = new WeakSet<Page>();
const COMPANY_UTC_OFFSET_HOURS = 5;

/** Сегодняшний полдень по Ташкенту, считая день по часам `real`. */
export function companyNoon(real: Date = new Date()): Date {
  const shifted = new Date(real.getTime() + COMPANY_UTC_OFFSET_HOURS * 3_600_000);
  const noonUtc = Date.UTC(
    shifted.getUTCFullYear(),
    shifted.getUTCMonth(),
    shifted.getUTCDate(),
    12 - COMPANY_UTC_OFFSET_HOURS,
  );
  return new Date(noonUtc);
}

/** Год по календарю компании — тот, что видит страница с часами `login`. */
export function companyYear(): number {
  return companyNoon().getUTCFullYear();
}

/** Страница сама распоряжается временем: вход не трогает часы. С `time` — фиксирует этот момент. */
export async function holdClock(page: Page, time?: Date): Promise<void> {
  CLOCK_HELD.add(page);
  if (time) await page.clock.setFixedTime(time);
}

/**
 * Часы страницы идут как обычно, но отсчёт начинается с сегодняшнего полудня по Ташкенту: подменяется только `Date`, таймеры и
 * анимации остаются настоящими. Фиксированное время (`setFixedTime`) ломало спеки, которым нужен ход времени (группировка
 * событий, двухфакторный вход), а `clock.install` подменяет и таймеры — тогда antd не закрывает выпадающие списки.
 */
async function startClockAtCompanyNoon(page: Page): Promise<void> {
  const offsetMs = companyNoon().getTime() - Date.now();
  await page.addInitScript((offset: number) => {
    const RealDate = Date;
    const shifted = (): number => RealDate.now() + offset;
    const FakeDate = new Proxy(RealDate, {
      construct(target, args: unknown[], newTarget) {
        return Reflect.construct(
          target,
          args.length === 0 ? [shifted()] : args,
          newTarget,
        ) as object;
      },
      apply() {
        return new RealDate(shifted()).toString();
      },
      get(target, prop) {
        if (prop === "now") return shifted;
        return Reflect.get(target, prop, target) as unknown;
      },
    });
    globalThis.Date = FakeDate;
  }, offsetMs);
}

/** Вход через экран «Вход» (MSW принимает любой непустой пароль кроме `wrong-password`). */
export async function login(page: Page, email: string): Promise<void> {
  trackRequests(page);
  if (!CLOCK_HELD.has(page)) {
    await startClockAtCompanyNoon(page);
    CLOCK_HELD.add(page);
  }
  await page.goto("/login");
  await page.getByLabel("Электронная почта").fill(email);
  await page.getByLabel("Пароль").fill(DEMO_PASSWORD);
  // Возвращаемся, когда вход отвечен: клик ответа не ждёт, и следующий `fetch` или `goto` спека под нагрузкой уходил без сессии.
  const answered = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" && response.url().endsWith("/api/v1/auth/login"),
  );
  await page.getByRole("button", { name: "Войти" }).click();
  await answered;
}

export async function loginAndWait(page: Page, email: string): Promise<void> {
  await login(page, email);
  await expect(page).toHaveURL(/\/dashboard\/queue$/);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
}

export function railLinks(page: Page) {
  return page
    .getByRole("navigation", { name: "Модули" })
    .getByRole("link")
    .filter({ hasNotText: /^RT$/ });
}

export async function openAvatarMenu(page: Page): Promise<void> {
  await page
    .getByRole("button", { name: /профиль и настройки|profil va sozlamalar|profile and settings/i })
    .click();
}

export async function screenshot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
}

/**
 * Точка снимка экрана. Всегда проверяет геометрию видимого (UI-GEOM-1, `support/geometry.ts`); файл пишет только с
 * E2E_SCREENSHOT_DIR — после переходов antd (200–300 мс), чтобы кадр не ловил анимацию.
 */
export async function settledScreenshot(page: Page, name: string): Promise<void> {
  await checkGeometry(page, name);
  if (!process.env["E2E_SCREENSHOT_DIR"]) return;
  await page.waitForTimeout(500);
  await screenshot(page, name);
}

/**
 * Переход внутри SPA без перезагрузки страницы: `pushState` + `popstate` (react-router слушает его). Полная загрузка dev-сервера
 * vite с нераспакованным antd — секунды на медленном раннере CI; циклы по десяткам адресов ходят этим способом.
 */
export async function spaGoto(page: Page, path: string): Promise<void> {
  await page.evaluate(
    `(() => { window.history.pushState({}, "", ${JSON.stringify(path)}); window.dispatchEvent(new PopStateEvent("popstate")); })()`,
  );
  await page.waitForFunction(SCREEN_FOLLOWED_ADDRESS);
}

/**
 * Адрес меняется раньше экрана (ленивый раздел, переход React): пока новый экран не отрисован, проверки идут по старому и
 * проходят или краснеют случайно. Признак «экран сменился» — адрес, с которым React отрисовал приложение (`useLocation`,
 * то есть `LocationContext` react-router), совпал с адресом в браузере. Читаем его из отрисованного дерева React, без правки
 * кода приложения; если внутренности React или роутера изменятся, ожидание не выполнится ни разу и спек покраснеет явно.
 */
const SCREEN_FOLLOWED_ADDRESS = `(() => {
  const root = document.getElementById("root");
  const key = root && Object.keys(root).find((name) => name.startsWith("__reactContainer$"));
  if (!key) return false;
  const stack = [root[key].stateNode.current];
  while (stack.length > 0) {
    const fiber = stack.pop();
    const value = fiber.memoizedProps?.value;
    if (value?.navigationType && value.location) {
      return decodeURI(value.location.pathname + value.location.search) === decodeURI(window.location.pathname + window.location.search);
    }
    if (fiber.sibling) stack.push(fiber.sibling);
    if (fiber.child) stack.push(fiber.child);
  }
  return false;
})()`;

/**
 * Ждёт конца анимаций antd (появление, исчезновение): во время fade-in/out `opacity` меняет вычисленный цвет, и axe
 * ловит «нарушение контраста» у закрывающегося выпадающего меню под модальным окном (на медленном Linux-раннере — стабильно).
 */
export async function waitForMotionEnd(page: Page): Promise<void> {
  await page.waitForFunction(
    // классы движения antd пропали и нет бегущих CSS-переходов (Drawer выезжает transform'ом уже после смены классов)
    `() => !document.querySelector('[class*="-appear"], [class*="-enter"], [class*="-leave"]') &&
      document.getAnimations().every((a) => a.playState !== "running")`,
  );
}

/** Нажать главную кнопку открытого окна подтверждения. */
export async function confirmDialog(page: Page): Promise<void> {
  await page.locator(".ant-modal-confirm-btns .ant-btn-primary").click();
}

/** Карточка партнёра: боковое окно, на телефоне — лист на весь экран. */
export function partnerCard(page: Page, name: string): Locator {
  return page
    .locator("#pf-context-panel, .pf-crm-sheet")
    .filter({ has: page.getByRole("heading", { name, level: 3 }) });
}

/**
 * Формы секциями (`StepSections`, platform-frontend.md §4.1a): открыть секцию, в которой лежит поле, если она свёрнута.
 * Возвращает тот же локатор — удобно в цепочке: `(await reveal(form.getByLabel("Тема"))).fill(...)`.
 */
export async function reveal(locator: Locator): Promise<Locator> {
  await locator.first().waitFor({ state: "attached" });
  const body = locator.locator("xpath=ancestor::*[contains(@class, 'pf-fstep-body')][1]");
  if ((await body.count()) > 0 && (await body.getAttribute("hidden")) !== null) {
    const head = await body.getAttribute("aria-labelledby");
    if (head) await locator.page().locator(`[id="${head}"]`).click();
  }
  return locator;
}

/** Окно «Отправить клиенту?» (отправка КП): нажать «Отправить». */
export async function confirmSend(page: Page): Promise<void> {
  await page.getByRole("dialog").getByRole("button", { name: "Отправить", exact: true }).click();
}
