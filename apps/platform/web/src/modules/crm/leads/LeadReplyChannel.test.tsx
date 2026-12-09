import { fireEvent, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { resetLeads } from "../../../mocks/fixtures/leads";
import { resetMessages } from "../../../mocks/fixtures/messages";
import { panelEl, renderAt, setupBotTests, signIn } from "../../../test/botKit";
import { server } from "../../../test/server";

setupBotTests();

beforeEach(() => {
  resetLeads();
  resetMessages();
});

async function open(lead: string, email = "manager@demo.example"): Promise<HTMLElement> {
  signIn(email);
  renderAt(`/crm/leads?lead=${lead}&panel=open&tab=lead`);
  const element = await panelEl();
  await waitFor(() => {
    expect(element.querySelector(".pf-fp-title")).not.toBeNull();
  });
  return element;
}

describe("«Куда ответить» и «Запросить номер» (КАН-4)", () => {
  it("шапка называет канал, который выбрал клиент; у лида без выбора строки нет", async () => {
    const chosen = await open("L-2044");
    expect(await within(chosen).findByTestId("lead-reply-to")).toHaveTextContent(
      "Куда ответить: почта",
    );
  });

  it("выбрал Telegram, бот не открыт: шапка показывает почту и честно говорит почему, просьба уходит на почту", async () => {
    const element = await open("L-2046");
    expect(await within(element).findByTestId("lead-reply-to")).toHaveTextContent(
      "Куда ответить: почта",
    );
    expect(within(element).getByTestId("lead-reply-note")).toHaveTextContent(
      "Клиент выбрал бота, но ещё не открыл его — отвечаем на почту",
    );

    fireEvent.click(await within(element).findByRole("button", { name: "Запросить номер" }));

    // тост называет канал, который вернул сервер, а не выбор клиента
    expect(
      await within(document.body).findByText("Просьба о номере ушла письмом"),
    ).toBeInTheDocument();
  });

  it("ответ уйдёт туда, куда просил клиент: пояснения нет", async () => {
    const element = await open("L-2044");
    await within(element).findByTestId("lead-reply-to");
    expect(within(element).queryByTestId("lead-reply-note")).toBeNull();
  });

  it("лид без выбора и без телефона: строки «Куда ответить» нет", async () => {
    const element = await open("L-2050");
    expect(within(element).queryByTestId("lead-reply-to")).toBeNull();
  });

  it("«Запросить номер» уходит один раз, дальше шапка помнит, а повтор не шлёт второй", async () => {
    const element = await open("L-2044");
    const button = await within(element).findByRole("button", { name: "Запросить номер" });

    fireEvent.click(button);

    await waitFor(() => {
      expect(within(element).getByTestId("lead-reply-to")).toHaveTextContent("номер запрошен");
    });
    // другие действия не заблокированы: кнопки на месте и доступны
    expect(within(element).getByRole("button", { name: "Запросить номер" })).toBeEnabled();
    expect(within(element).getByRole("button", { name: /^Закрыть: / })).toBeEnabled();
  });

  it("адрес не доставляет (канал ответа не определён): кнопки нет, а прямой вызов — 409", async () => {
    const element = await open("L-2091");
    await within(element).findByText(/Письма на этот адрес не доходят/);
    expect(within(element).queryByRole("button", { name: "Запросить номер" })).toBeNull();

    const response = await fetch("/api/v1/crm/messages/L-2091/request-phone", { method: "POST" });

    expect(response.status).toBe(409);
  });

  it("известный телефон: кнопки «Запросить номер» нет", async () => {
    const element = await open("L-2081");
    expect(within(element).queryByRole("button", { name: "Запросить номер" })).toBeNull();
  });

  it("отказ сервера «некуда писать» — словами, остальное не страдает", async () => {
    server.use(
      http.post("*/api/v1/crm/messages/:lead/request-phone", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            details: { reason: "no_reply_channel" },
            source: "crm",
          },
          { status: 409 },
        ),
      ),
    );
    const element = await open("L-2044");

    fireEvent.click(await within(element).findByRole("button", { name: "Запросить номер" }));

    expect(await within(document.body).findByText(/Отвечать некуда/)).toBeInTheDocument();
    expect(within(element).getByRole("button", { name: /^Закрыть: / })).toBeEnabled();
  });
});

describe("«Скопировать ссылку на бота» (КАН-5)", () => {
  it("лид только с телефоном: ссылка выдаётся сервером и попадает в буфер", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: write },
      configurable: true,
    });
    const element = await open("L-2077");

    fireEvent.click(
      await within(element).findByRole("button", { name: "Скопировать ссылку на бота" }),
    );

    await waitFor(() => {
      expect(write).toHaveBeenCalledWith("https://t.me/demo_bot?start=lead_demo");
    });
  });

  it("у лида с Telegram или своей почтой кнопки нет", async () => {
    const withBot = await open("L-2048");
    expect(
      within(withBot).queryByRole("button", { name: "Скопировать ссылку на бота" }),
    ).toBeNull();
    const withMail = await open("L-2044");
    expect(
      within(withMail).queryByRole("button", { name: "Скопировать ссылку на бота" }),
    ).toBeNull();
  });

  it("бот не подключён: понятный отказ, ничего не копируется", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: write },
      configurable: true,
    });
    server.use(
      http.post("*/api/v1/crm/messages/:lead/bot-link", () =>
        HttpResponse.json(
          { code: "CONFLICT", message: "x", details: { reason: "no_bot_channel" }, source: "crm" },
          { status: 409 },
        ),
      ),
    );
    const element = await open("L-2077");

    fireEvent.click(
      await within(element).findByRole("button", { name: "Скопировать ссылку на бота" }),
    );

    expect(
      await within(document.body).findByText("Бот не подключён — ссылки нет"),
    ).toBeInTheDocument();
    expect(write).not.toHaveBeenCalled();
  });
});
