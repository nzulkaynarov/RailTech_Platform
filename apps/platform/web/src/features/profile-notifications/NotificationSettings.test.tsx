import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../app/shell/panelsStore";
import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";
import { testErrorKey } from "./errors";
import { ApiError } from "../../shared/api/errors";

beforeEach(() => {
  window.localStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
});

async function openProfile() {
  renderApp("/dashboard/queue");
  fireEvent.click(await screen.findByRole("button", { name: /профиль и настройки/i }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Профиль" }));
  // Профиль — страница `/me`; подписки — её блок «Уведомления» (W15-H6).
  const section = await screen.findByRole("region", { name: "Уведомления" });
  await within(section).findByRole("switch", { name: "Лиды, которые ждут меня" });
  return section;
}

describe("Профиль /me → Уведомления", () => {
  it("менеджер с Telegram: подписка сохраняется, системных оповещений нет, тест отправляется", async () => {
    signInAs("manager@demo.example");
    const dialog = await openProfile();

    expect(within(dialog).queryByText("Системные оповещения")).toBeNull();
    const leads = within(dialog).getByRole("switch", { name: "Лиды, которые ждут меня" });
    expect(leads).toBeChecked();

    fireEvent.click(leads);
    await waitFor(() => {
      expect(
        within(dialog).getByRole("switch", { name: "Лиды, которые ждут меня" }),
      ).not.toBeChecked();
    });

    fireEvent.click(within(dialog).getByRole("button", { name: "Тестовое уведомление" }));
    expect(await screen.findByText("Тестовое сообщение отправлено в Telegram")).toBeInTheDocument();
  });

  it("администратору предлагаются системные оповещения", async () => {
    signInAs("admin@demo.example");
    const dialog = await openProfile();

    const system = await within(dialog).findByRole("switch", { name: "Системные оповещения" });
    expect(system).not.toBeChecked();
    fireEvent.click(system);
    await waitFor(() => {
      expect(within(dialog).getByRole("switch", { name: "Системные оповещения" })).toBeChecked();
    });
  });

  it("Telegram не привязан: правдивая плашка, сигнал о лидах включается и выключается, «только Telegram» заблокированы с причиной", async () => {
    signInAs("manager@demo.example");
    const bodies: unknown[] = [];
    server.use(
      http.get("*/me/notification-settings", () =>
        HttpResponse.json({
          telegram_linked: false,
          handles_leads: true,
          notify_system: false,
          notify_leads: true,
          notify_decisions: true,
          notify_tasks: false,
        }),
      ),
      http.patch("*/me/notification-settings", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        return HttpResponse.json({
          telegram_linked: false,
          handles_leads: true,
          notify_system: false,
          notify_leads: body.notify_leads ?? true,
          notify_decisions: true,
          notify_tasks: false,
        });
      }),
    );
    const dialog = await openProfile();

    expect(
      await within(dialog).findByText(/сигналы о лидах идут письмом и в колокольчик/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/подписки не работают/)).toBeNull();

    const leads = within(dialog).getByRole("switch", { name: "Лиды, которые ждут меня" });
    expect(leads).toBeEnabled();
    expect(
      within(dialog).getByText(/Запрос с сайта, за который отвечаете вы: письмом и в колокольчик/),
    ).toBeInTheDocument();
    fireEvent.click(leads);
    await waitFor(() => {
      expect(bodies).toEqual([{ notify_leads: false }]);
    });
    await waitFor(() => {
      expect(
        within(dialog).getByRole("switch", { name: "Лиды, которые ждут меня" }),
      ).not.toBeChecked();
    });
    fireEvent.click(within(dialog).getByRole("switch", { name: "Лиды, которые ждут меня" }));
    await waitFor(() => {
      expect(bodies).toEqual([{ notify_leads: false }, { notify_leads: true }]);
    });

    // Переключатели одного Telegram — заблокированы, причина рядом.
    for (const name of [/^Решения:/, /^Прочие задачи:/]) {
      expect(within(dialog).getByRole("switch", { name })).toBeDisabled();
    }
    expect(within(dialog).getByRole("button", { name: "Тестовое уведомление" })).toBeDisabled();
    expect(within(dialog).getAllByText(/Работает только с Telegram/).length).toBeGreaterThan(0);
  });

  it("сотрудник, который не ведёт лиды: переключатель «Лиды…» заблокирован, причина рядом", async () => {
    signInAs("engineer@demo.example");
    const dialog = await openProfile();
    const leads = within(dialog).getByRole("switch", { name: "Лиды, которые ждут меня" });
    expect(leads).toBeDisabled();
    expect(leads).not.toBeChecked();
    expect(within(dialog).getByText("Приходит тем, кто ведёт лиды")).toBeInTheDocument();
    // Плашка без Telegram не обещает им сигналы о лидах.
    expect(within(dialog).queryByText(/сигналы о лидах идут письмом/)).toBeNull();
    expect(within(dialog).getByText(/^Telegram не привязан\. Привяжите его/)).toBeInTheDocument();
  });

  it("сотрудник, который ведёт лиды: переключатель доступен без оговорок", async () => {
    signInAs("manager@demo.example");
    const dialog = await openProfile();
    expect(within(dialog).getByRole("switch", { name: "Лиды, которые ждут меня" })).toBeEnabled();
    expect(within(dialog).queryByText("Приходит тем, кто ведёт лиды")).toBeNull();
  });

  it("доставка не удалась: предупреждение со временем; тест снимает его", async () => {
    signInAs("accountant@demo.example");
    const dialog = await openProfile();
    expect(
      await within(dialog).findByText(/Последнее сообщение бота не дошло/),
    ).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Тестовое уведомление" }));

    await waitFor(() => {
      expect(within(dialog).queryByText(/Последнее сообщение бота не дошло/)).toBeNull();
    });
  });

  it("Telegram отказал: понятная ошибка, не «что-то пошло не так»", async () => {
    server.use(
      http.post("*/me/test-notification", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "crm",
            details: { reason: "telegram_refused" },
          },
          { status: 409 },
        ),
      ),
    );
    signInAs("manager@demo.example");
    const dialog = await openProfile();

    fireEvent.click(await within(dialog).findByRole("button", { name: "Тестовое уведомление" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Telegram не принял сообщение",
    );
  });

  it("ключи ошибок тестового уведомления", () => {
    const err = (code: string, details: Record<string, unknown> = {}) =>
      new ApiError(409, code, "x", "crm", details);
    expect(testErrorKey(err("NOT_CONFIGURED"))).toBe("NOT_CONFIGURED");
    expect(testErrorKey(err("CONFLICT", { reason: "telegram_not_linked" }))).toBe("NOT_LINKED");
    expect(testErrorKey(err("CONFLICT", { reason: "telegram_refused" }))).toBe("REFUSED");
    expect(testErrorKey(err("BACKEND_UNAVAILABLE"))).toBe("BACKEND_UNAVAILABLE");
    expect(testErrorKey(new Error("x"))).toBe("DEFAULT");
  });
});
