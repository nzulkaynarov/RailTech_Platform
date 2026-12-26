import { fireEvent, screen } from "@testing-library/react";
import { http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { SecondFactorSection } from "../../features/profile/SecondFactorSection";
import { StepUpDialog } from "../../features/step-up/StepUpDialog";
import { DEMO_LOCKED_CODE, DEMO_LOCKED_PASSWORD, lockedAnswer } from "../../mocks/locked";
import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { renderUi } from "../../test/renderUi";
import { server } from "../../test/server";

const WITH_TIME = "Учётная запись временно заблокирована — повторите через 14 мин.";
const NO_TIME = "Учётная запись временно заблокирована — повторите позже.";
const FACTOR_ON = JSON.stringify({
  "u-demo-manager": {
    enabled: true,
    enabledAt: "2026-11-23T09:00:00Z",
    backup: [],
    remembered: false,
  },
});

beforeEach(() => {
  window.localStorage.clear();
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
  window.localStorage.clear();
});

const type = (label: string, value: string) => {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
};
// Профиль — всё приложение и несколько запросов: под нагрузкой секунды по умолчанию не хватает.
const LOADED = { timeout: 5000 };
const press = (name: string) => {
  fireEvent.click(screen.getByRole("button", { name }));
};

async function passwordStep(password: string) {
  await screen.findByLabelText("Электронная почта", undefined, LOADED);
  type("Электронная почта", "manager@demo.example");
  type("Пароль", password);
  press("Войти");
}

describe("текст блокировки говорит, когда повторить", () => {
  it("вход: шаг пароля — минуты из Retry-After, округлённые вверх", async () => {
    server.use(http.post("*/auth/login", () => lockedAnswer("781")));
    renderApp("/login");
    await passwordStep("demo-password");
    expect(await screen.findByRole("alert")).toHaveTextContent(WITH_TIME);
  });

  it("вход: без заголовка — прежний текст", async () => {
    server.use(http.post("*/auth/login", () => lockedAnswer(null)));
    renderApp("/login");
    await passwordStep("demo-password");
    expect(await screen.findByRole("alert")).toHaveTextContent(NO_TIME);
  });

  it("вход: шаг кода", async () => {
    window.localStorage.setItem("rt-pf-mock-2fa", FACTOR_ON);
    renderApp("/login");
    await passwordStep("demo-password");
    await screen.findByLabelText("Код");
    type("Код", DEMO_LOCKED_CODE);
    press("Войти");
    expect(await screen.findByRole("alert")).toHaveTextContent(WITH_TIME);
  });

  it("смена пароля в сессии", async () => {
    signInAs("manager@demo.example");
    renderApp("/change-password");
    await screen.findByLabelText("Текущий пароль", undefined, LOADED);
    type("Текущий пароль", DEMO_LOCKED_PASSWORD);
    type("Новый пароль", "new-password-1");
    type("Повторите новый пароль", "new-password-1");
    press("Сменить пароль");
    expect(await screen.findByRole("alert")).toHaveTextContent(WITH_TIME);
  });

  it("выключение входа с кодом в профиле", async () => {
    window.localStorage.setItem("rt-pf-mock-2fa", FACTOR_ON);
    signInAs("manager@demo.example");
    // Блок профиля без остального приложения: текст отказа живёт в нём, а целая страница под нагрузкой грузится дольше ожидания.
    renderUi(<SecondFactorSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Отключить" }, LOADED));
    type("Код из приложения или резервный код", DEMO_LOCKED_CODE);
    const buttons = screen.getAllByRole("button", { name: "Отключить" });
    fireEvent.click(buttons[buttons.length - 1] as HTMLElement);
    expect(await screen.findByRole("alert")).toHaveTextContent(WITH_TIME);
  });

  it("включение входа с кодом в профиле", async () => {
    signInAs("manager@demo.example");
    renderUi(<SecondFactorSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Включить" }, LOADED));
    await screen.findByLabelText("Код из приложения");
    type("Код из приложения", DEMO_LOCKED_CODE);
    press("Подтвердить");
    expect(await screen.findByRole("alert")).toHaveTextContent(WITH_TIME);
  });

  it("окно «свежий код»", async () => {
    signInAs("manager@demo.example");
    renderUi(<StepUpDialog pending={{ retry: () => {}, notEnrolled: false }} onClose={() => {}} />);
    type("Код из приложения или резервный", DEMO_LOCKED_CODE);
    press("Подтвердить");
    expect(await screen.findByRole("alert")).toHaveTextContent(WITH_TIME);
  });
});
