import { act, cleanup, screen, within } from "@testing-library/react";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { endSession } from "../../mocks/mockSession";
import { mockChecklist } from "../../mocks/setupHandlers";
import { resetSetup, startFreshSetup } from "../../mocks/setupState";
import type { SetupChecklist, SetupWizardStepKey } from "../../shared/api/generated/model";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

/** SETUP-BANNER-1: баннер предлагает только свой шаг, счёт не падает от молчащего источника, место — только сверху. */
const BANNER = { name: "Настройка Платформы" };
const HOLDER = "Анна Демова";

beforeEach(() => {
  window.localStorage.clear();
  resetSetup();
  startFreshSetup();
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  cleanup();
  endSession();
});

/** Ответ чек-листа мока с правками: закрытые сотруднику шаги и неполный счёт. */
function answer(patch: { closed?: SetupWizardStepKey[]; complete?: boolean; done?: number }) {
  server.use(
    http.get("*/setup/checklist", () => {
      const body: SetupChecklist = mockChecklist();
      const closed = new Set(patch.closed ?? []);
      body.wizard.steps = body.wizard.steps.map((step) =>
        closed.has(step.key) ? { ...step, can: false, who_can: [{ name: HOLDER }] } : step,
      );
      body.wizard.complete = patch.complete ?? true;
      body.wizard.done = patch.done ?? body.wizard.done;
      return HttpResponse.json(body);
    }),
  );
}

function open(path = "/admin/org") {
  signInAs("admin@demo.example");
  return renderApp(path);
}

const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 200));
  });

describe("баннер настройки: только свой шаг", () => {
  it("называет первый шаг, который сотрудник может сделать", async () => {
    answer({ closed: ["erp", "company", "bot"] });
    open();
    const banner = await screen.findByRole("region", BANNER);
    expect(within(banner).getByText(/Дальше: Адрес кабинета клиента/)).toBeVisible();
    expect(within(banner).queryByText(/своей компании/i)).toBeNull();
  });

  it("сделать нечего — баннера нет", async () => {
    answer({
      closed: [
        "erp",
        "company",
        "bank",
        "cabinet",
        "bot",
        "mail",
        "models",
        "first_employee",
        "signing",
      ],
    });
    open();
    await screen.findByRole("heading", { level: 1, name: "Сотрудники" });
    await settle();
    expect(screen.queryByRole("region", BANNER)).toBeNull();
  });
});

describe("счёт не падает, когда источник не ответил", () => {
  it("остаётся последнее известное число", async () => {
    answer({ done: 5 });
    open();
    const first = await screen.findByRole("region", BANNER);
    const title = within(first).getByText(/готово 5 из/).textContent;
    cleanup();

    answer({ done: 3, complete: false });
    open();
    const banner = await screen.findByRole("region", BANNER);
    await settle();
    expect(within(banner).getByText(title)).toBeVisible();
    expect(within(banner).queryByText(/готово 3 из/)).toBeNull();
  });

  it("известного числа нет — баннер без числа", async () => {
    answer({ done: 3, complete: false });
    open();
    const banner = await screen.findByRole("region", BANNER);
    expect(within(banner).getByText("Настройка Платформы не завершена")).toBeVisible();
    expect(within(banner).queryByText(/готово/)).toBeNull();
  });

  it("чек-лист отказал совсем — остаётся прошлый показ", async () => {
    open();
    await screen.findByRole("region", BANNER);
    cleanup();

    server.use(http.get("*/setup/checklist", () => HttpResponse.json({}, { status: 503 })));
    open();
    expect(await screen.findByRole("region", BANNER)).toBeVisible();
  });
});

describe("место баннера", () => {
  it("по прошлому показу он сразу на месте, экран не ждёт медленный чек-лист", async () => {
    open();
    await screen.findByRole("region", BANNER);
    cleanup();

    server.use(
      http.get("*/setup/checklist", async () => {
        await delay("infinite");
        return HttpResponse.json({});
      }),
    );
    open();
    const banner = await screen.findByRole("region", BANNER);
    const heading = await screen.findByRole("heading", { level: 1, name: "Сотрудники" });
    expect(banner.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("на телефоне — короткая строка с теми же двумя действиями", async () => {
    setViewportWidth(390);
    open();
    const banner = await screen.findByRole("region", BANNER);
    expect(within(banner).getByText(/^Настройка: \d+ из \d+$/)).toBeVisible();
    expect(within(banner).getByRole("link", { name: "Продолжить" })).toBeVisible();
    expect(
      within(banner).getByRole("button", { name: "Скрыть до завтра: баннер настройки" }),
    ).toHaveAttribute("title", "Скрыть до завтра");
    expect(within(banner).queryByText(/Дальше/)).toBeNull();
  });
});

describe("мастер: чужой шаг", () => {
  it("без кнопки, называет тех, кто может, и окно по адресу не открывается", async () => {
    answer({ closed: ["erp", "bot", "mail", "models"] });
    open("/admin/setup?step=bot&panel=open");
    const list = await screen.findByRole("list", { name: "Шаги настройки" });
    const bot = within(list)
      .getAllByRole("listitem")
      .find((item) => item.getAttribute("data-step") === "bot") as HTMLElement;
    expect(within(bot).queryByRole("link")).toBeNull();
    expect(within(bot).getByTestId("who-can")).toHaveTextContent(HOLDER);
    await settle();
    expect(screen.queryByRole("region", { name: /^Шаг \d+ из \d+/ })).toBeNull();
    expect(screen.queryByText("Недоступно вашей роли")).toBeNull();
    // кнопки «Подключить ERP» тоже нет — ни в карточке ERP, ни в «Вашей компании»
    expect(screen.queryByRole("link", { name: "Подключить ERP" })).toBeNull();
  });
});
