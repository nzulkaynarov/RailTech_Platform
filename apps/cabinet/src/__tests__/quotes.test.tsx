import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { http, HttpResponse } from "msw";

import type { Schemas } from "@/api/portal";
import i18n from "@/i18n";
import { contracts, MOCK_ACCEPT_CODE, quotes } from "@/mocks/fixtures";
import { portalServer } from "@/mocks/server";
import { renderApp, signedIn } from "@/test/render";
import {
  captureBody,
  expectNoAxeViolations,
  failWith,
  heading,
  requestLog,
} from "@/test/screens";

describe("КП", () => {
  it("список: все версии, сумма, срок, «ждут решения»", async () => {
    signedIn();
    renderApp("/quotes");
    await heading("Коммерческие предложения");
    expect(
      await screen.findByText("2 предложения ждут вашего решения"),
    ).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Коммерческие предложения" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(5);
    const first = within(list).getAllByRole("listitem")[0];
    expect(
      within(first).getByRole("link", { name: "KP-2026-0042 · версия 2" }),
    ).toHaveAttribute("href", "/quotes/301");
    expect(within(first).getByText("54 432 000 сум")).toBeInTheDocument();
    expect(within(first).getByText("25 окт. 2026 г.")).toBeInTheDocument();
    expect(within(list).getAllByText("Срок истёк")).toHaveLength(1);
    await expectNoAxeViolations();
  });

  it("карточка: разделы, позиции, заметки, обещанные даты, итог", async () => {
    signedIn();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    const lines = screen.getByRole("list", { name: "Состав предложения" });
    expect(within(lines).getByText("Товары")).toBeInTheDocument();
    expect(within(lines).getByText("Подшипник 6205-2RS")).toBeInTheDocument();
    // ЕД-4: позиция каталога — миниатюра с версией фото; код один, как в PDF (обозначение в описании), внутреннего рядом нет
    expect(within(lines).queryByText("RT-01001")).not.toBeInTheDocument();
    expect(
      lines.querySelector(
        'img[src*="/api/portal/v1/items/1001/thumbnail?v=1"]',
      ),
    ).not.toBeNull();
    expect(within(lines).getByText("200 шт")).toBeInTheDocument();
    expect(within(lines).getByText("165 000 сум")).toBeInTheDocument();
    expect(within(lines).getByText("5 нояб. 2026 г.")).toBeInTheDocument();
    expect(
      within(lines).getByText("Доставка до склада клиента в Ташкенте включена"),
    ).toBeInTheDocument();
    expect(screen.getAllByText("54 432 000 сум").length).toBeGreaterThanOrEqual(
      2,
    );
    expect(
      screen.getByRole("button", { name: "Скачать: KP-2026-0042" }),
    ).toBeInTheDocument();
  });

  it("0.5 (FR-16): условия оплаты и срок поставки — как в PDF; пустые не показываются", async () => {
    signedIn();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    expect(screen.getByText("Условия оплаты")).toBeInTheDocument();
    expect(
      screen.getByText("50% предоплата, 50% по поставке"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("до 45 дней · после предоплаты"),
    ).toBeInTheDocument();
  });

  it("0.5: КП без условий — строк «Условия оплаты» и «Срок поставки» нет", async () => {
    signedIn();
    renderApp("/quotes/300");
    await heading("Коммерческое предложение KP-2026-0042");
    expect(screen.queryByText("Условия оплаты")).toBeNull();
    expect(screen.queryByText("Срок поставки")).toBeNull();
  });

  it("итоги КП 0.3.0: «Итого без НДС», «НДС», «Итого» (subtotal + vat = total)", async () => {
    signedIn();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    const totals = screen.getByRole("group", { name: "Состав итога" });
    expect(within(totals).getByText("Итого без НДС")).toBeInTheDocument();
    expect(within(totals).getByText("48 600 000 сум")).toBeInTheDocument();
    expect(within(totals).getByText("НДС")).toBeInTheDocument();
    expect(within(totals).getByText("5 832 000 сум")).toBeInTheDocument();
    expect(within(totals).getByText("Итого")).toBeInTheDocument();
    expect(within(totals).getByText("54 432 000 сум")).toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it.each([
    ["uz", "QQSsiz jami", "QQS", "Jami"],
    ["en", "Subtotal excl. VAT", "VAT", "Total"],
  ])("итоги КП на %s", async (lang, subtotal, vat, total) => {
    signedIn();
    window.localStorage.setItem("cabinet.language", lang);
    await i18n.changeLanguage(lang);
    renderApp("/quotes/301");
    const totals = await screen.findByRole("group", {
      name: lang === "uz" ? "Jami tarkibi" : "Totals",
    });
    expect(within(totals).getByText(subtotal)).toBeInTheDocument();
    expect(within(totals).getByText(vat)).toBeInTheDocument();
    expect(within(totals).getByText(total)).toBeInTheDocument();
  });

  it("этапы услуги: КП по этапам с копейками", async () => {
    signedIn();
    renderApp("/quotes/310");
    await heading("Коммерческое предложение KP-2026-0057");
    expect(
      screen.getByText("Этап 1. Обследование площадки и проект"),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Этап")).toHaveLength(3);
    expect(
      screen.getAllByText("21 000 000,56 сум").length,
    ).toBeGreaterThanOrEqual(1);
  });

  it("принять: «Получить код» → канал → неверный код → верный → «договор формируется»", async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    const body = captureBody("/quotes/301/accept");
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    await user.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = await screen.findByRole("dialog", {
      name: "Принять предложение KP-2026-0042",
    });

    // Шаг 1: кода ещё нет — поля ввода нет, есть «Получить код»; запроса кода ещё не было.
    expect(
      within(dialog).queryByLabelText("Код подтверждения"),
    ).not.toBeInTheDocument();
    expect(log).not.toContain("POST /quotes/301/request-code");
    await user.click(
      within(dialog).getByRole("button", { name: "Получить код" }),
    );

    // Шаг 2: ERP ответил каналом — показываем его и поле ввода.
    expect(
      await within(dialog).findByText(
        "Отправляем код в Telegram. Действует 15 мин.",
      ),
    ).toBeInTheDocument();
    expect(log).toContain("POST /quotes/301/request-code");
    expect(log).not.toContain("POST /quotes/301/accept");

    await user.type(within(dialog).getByLabelText("Код подтверждения"), "12");
    await user.click(
      within(dialog).getByRole("button", { name: "Принять предложение" }),
    );
    expect(
      within(dialog).getByText("Код — не короче 4 символов."),
    ).toBeInTheDocument();

    await user.clear(within(dialog).getByLabelText("Код подтверждения"));
    await user.type(
      within(dialog).getByLabelText("Код подтверждения"),
      "000000",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Принять предложение" }),
    );
    expect(
      await within(dialog).findByText(/Код неверен или не запрошен/),
    ).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Код подтверждения")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    await expectNoAxeViolations();

    await user.clear(within(dialog).getByLabelText("Код подтверждения"));
    await user.type(
      within(dialog).getByLabelText("Код подтверждения"),
      ` ${MOCK_ACCEPT_CODE.slice(0, 3)} ${MOCK_ACCEPT_CODE.slice(3)} `,
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Принять предложение" }),
    );

    expect(await screen.findByText("Предложение принято")).toBeInTheDocument();
    expect(body.current).toEqual({ code: MOCK_ACCEPT_CODE });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByText("Принято")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Принять" }),
    ).not.toBeInTheDocument();
    // Договор ERP создал сам — панель берёт номер из списка договоров.
    expect(
      await screen.findByText(/Договор D-2026-0042 готов/),
    ).toBeInTheDocument();
    // Ссылка ведёт к этому договору, а не к списку
    expect(screen.getByRole("link", { name: "К договорам" })).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/contracts\?focus=\d+$/),
    );
  });

  it("SIGN-NEXT-1: замечания у нас — принятое КП не просит согласовать договор", async () => {
    signedIn();
    const quote = quotes.find((item) => item.id === 301)!;
    portalServer.use(
      http.get("*/api/portal/v1/contracts", () =>
        HttpResponse.json([
          {
            ...contracts[0],
            deal: { ...contracts[0].deal, id: quote.deal.id },
            status: "sent",
            awaits_client_acceptance: false,
          },
        ]),
      ),
      http.get("*/api/portal/v1/quotes/301", () =>
        HttpResponse.json({ ...quote, status: "accepted" }),
      ),
    );
    renderApp("/quotes/301");
    expect(
      await screen.findByText(`Договор ${contracts[0].number} оформлен.`),
    ).toBeInTheDocument();
    expect(screen.queryByText(/согласуйте его/)).not.toBeInTheDocument();
  });

  it("0.10 (FR-12): письмо не ушло — «Код не отправлен» с понятным действием, а не «отправлен»", async () => {
    signedIn();
    portalServer.use(
      http.post("*/api/portal/v1/quotes/301/request-code", () =>
        HttpResponse.json(
          {
            channel: "email",
            sent_to: "a***@toshlog.example",
            expires_in: 900,
            delivery: "8",
          },
          { status: 202 },
        ),
      ),
      http.get("*/api/portal/v1/quotes/301/code-delivery/8", () =>
        HttpResponse.json({ state: "failed", reason: "smtp_not_configured" }),
      ),
    );
    const user = userEvent.setup();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    await user.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Получить код" }),
    );
    expect(
      await within(dialog).findByText(
        "Код не отправлен. Напишите менеджеру — он поможет.",
      ),
    ).toBeInTheDocument();
    // устройство нашей почты клиенту не показываем
    expect(
      within(dialog).queryByText(/smtp|почтов|почта компании/i),
    ).toBeNull();
    expect(within(dialog).queryByText(/Код отправлен на/)).toBeNull();
  });

  it("канал e-mail: показан замаскированный адрес из ответа ERP", async () => {
    signedIn();
    portalServer.use(
      http.post("*/api/portal/v1/quotes/301/request-code", () =>
        HttpResponse.json(
          {
            channel: "email",
            sent_to: "a***@toshlog.example",
            expires_in: 900,
            delivery: "7",
          },
          { status: 202 },
        ),
      ),
      http.get("*/api/portal/v1/quotes/301/code-delivery/7", () =>
        HttpResponse.json({ state: "sent", reason: null }),
      ),
    );
    const user = userEvent.setup();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    await user.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Получить код" }),
    );
    expect(
      await within(dialog).findByText(
        "Код отправлен на почту a***@toshlog.example. Действует 15 мин.",
      ),
    ).toBeInTheDocument();

    // Мессенджер: «отправлен» не говорим.
    portalServer.use(
      http.post("*/api/portal/v1/quotes/301/request-code", () =>
        HttpResponse.json(
          {
            channel: "telegram",
            sent_to: "@a***",
            expires_in: 600,
            delivery: null,
          },
          { status: 202 },
        ),
      ),
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Отправить код ещё раз" }),
    );
    expect(
      await within(dialog).findByText(
        "Отправляем код в Telegram. Действует 10 мин.",
      ),
    ).toBeInTheDocument();
  });

  it("в мессенджер код не ушёл, а e-mail есть: запрос повторяется сам и код идёт на почту", async () => {
    signedIn();
    const user = userEvent.setup();
    let asked = 0;
    portalServer.use(
      http.post("*/api/portal/v1/quotes/301/request-code", () => {
        asked += 1;
        return HttpResponse.json(
          asked === 1
            ? {
                channel: "telegram",
                sent_to: "@a***",
                expires_in: 900,
                delivery: "0",
              }
            : {
                channel: "email",
                sent_to: "a***@toshlog.example",
                expires_in: 900,
                delivery: null,
              },
          { status: 202 },
        );
      }),
      http.get("*/api/portal/v1/quotes/301/code-delivery/0", () =>
        HttpResponse.json({ state: "failed", reason: "messenger_unavailable" }),
      ),
    );
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    await user.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Получить код" }),
    );

    expect(
      await within(dialog).findByText(
        "Код отправлен на почту a***@toshlog.example. Действует 15 мин.",
      ),
    ).toBeInTheDocument();
    expect(asked).toBe(2);
  });

  it("в мессенджер код не ушёл и e-mail нет: честный отказ с выходом", async () => {
    signedIn();
    const user = userEvent.setup();
    portalServer.use(
      http.post("*/api/portal/v1/quotes/301/request-code", () =>
        HttpResponse.json(
          {
            channel: "telegram",
            sent_to: "@a***",
            expires_in: 900,
            delivery: "0",
          },
          { status: 202 },
        ),
      ),
      http.get("*/api/portal/v1/quotes/301/code-delivery/0", () =>
        HttpResponse.json({ state: "failed", reason: "no_channel" }),
      ),
    );
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    await user.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Получить код" }),
    );

    expect(
      await within(dialog).findByText(
        "Не удалось отправить код. Напишите менеджеру — он поможет.",
      ),
    ).toBeInTheDocument();
  });

  it("код можно запросить ещё раз — второй запрос уходит в ERP", async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    await user.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Получить код" }),
    );
    await user.click(
      await within(dialog).findByRole("button", {
        name: "Отправить код ещё раз",
      }),
    );
    await waitFor(() =>
      expect(
        log.filter((entry) => entry === "POST /quotes/301/request-code"),
      ).toHaveLength(2),
    );
  });

  it("повторная отправка кода упала (429) — поле кода на месте, уже полученный код вводится и принимается", async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    await user.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Получить код" }),
    );
    expect(
      await within(dialog).findByLabelText("Код подтверждения"),
    ).toBeInTheDocument();

    // Повтор упёрся в общий лимит (портал считает запрос кода и акцепт одним ведром).
    failWith("post", "/quotes/301/request-code", 429, "TOO_MANY_REQUESTS");
    await user.click(
      within(dialog).getByRole("button", { name: "Отправить код ещё раз" }),
    );
    expect(
      await within(dialog).findByText(/Слишком много запросов/),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByLabelText("Код подтверждения"),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText("Отправляем код в Telegram. Действует 15 мин."),
    ).toBeInTheDocument();

    await user.type(
      within(dialog).getByLabelText("Код подтверждения"),
      MOCK_ACCEPT_CODE,
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Принять предложение" }),
    );
    expect(await screen.findByText("Предложение принято")).toBeInTheDocument();
  });

  it.each([
    ["CONTACT_CHANNEL_REQUIRED", 422, /Нам некуда отправить код/],
    ["QUOTE_EXPIRED", 409, /Срок действия предложения истёк/],
    ["QUOTE_FINALIZED", 409, /Предложение уже принято или отклонено/],
    ["TOO_MANY_REQUESTS", 429, /Слишком много запросов/],
    ["FORBIDDEN", 403, /нет права на это действие/],
    ["NOT_FOUND", 404, /Не найдено/],
  ])(
    "запрос кода: %s (%i) — текст в диалоге, ввода кода нет",
    async (code, status, text) => {
      signedIn();
      failWith("post", "/quotes/301/request-code", status, code);
      const user = userEvent.setup();
      renderApp("/quotes/301");
      await heading("Коммерческое предложение KP-2026-0042");
      await user.click(screen.getByRole("button", { name: "Принять" }));
      const dialog = await screen.findByRole("dialog");
      await user.click(
        within(dialog).getByRole("button", { name: "Получить код" }),
      );
      expect(await within(dialog).findByText(text)).toBeInTheDocument();
      expect(
        within(dialog).queryByLabelText("Код подтверждения"),
      ).not.toBeInTheDocument();
      expect(
        within(dialog).getByRole("button", { name: "Получить код" }),
      ).toBeEnabled();
    },
  );

  it.each([
    [
      "QUOTE_FINALIZED",
      409,
      "Предложение уже принято или отклонено — обновите страницу.",
    ],
    ["QUOTE_EXPIRED", 409, /Срок действия предложения истёк/],
    ["TOO_MANY_REQUESTS", 429, /Слишком много запросов/],
  ])("accept: %s (%i) — сообщение в диалоге", async (code, status, text) => {
    signedIn();
    failWith("post", "/quotes/301/accept", status, code);
    const user = userEvent.setup();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    await user.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Получить код" }),
    );
    await user.type(
      await within(dialog).findByLabelText("Код подтверждения"),
      MOCK_ACCEPT_CODE,
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Принять предложение" }),
    );
    expect(await within(dialog).findByText(text)).toBeInTheDocument();
  });

  it("КП в статусе «просмотрено» тоже можно принять", async () => {
    signedIn();
    renderApp("/quotes/310");
    await heading("Коммерческое предложение KP-2026-0057");
    expect(screen.getByRole("button", { name: "Принять" })).toBeInTheDocument();
  });

  it("отклонить: причина обязательна, уходит в ERP", async () => {
    signedIn();
    const user = userEvent.setup();
    const body = captureBody("/quotes/310/reject");
    renderApp("/quotes/310");
    await heading("Коммерческое предложение KP-2026-0057");
    await user.click(screen.getByRole("button", { name: "Отклонить" }));
    const dialog = await screen.findByRole("dialog", {
      name: "Отклонить предложение KP-2026-0057",
    });
    await user.click(
      within(dialog).getByRole("button", { name: "Отклонить предложение" }),
    );
    expect(within(dialog).getByText(/Укажите причину/)).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Причина"), "Дорого");
    await user.click(
      within(dialog).getByRole("button", { name: "Отклонить предложение" }),
    );
    expect(
      await screen.findByText("Предложение отклонено"),
    ).toBeInTheDocument();
    expect(screen.getByText("Причина: Дорого")).toBeInTheDocument();
    expect(body.current).toEqual({ reason: "Дорого" });
  });

  it("истёкшее КП — объяснение вместо кнопок", async () => {
    signedIn();
    renderApp("/quotes/330");
    await heading("Коммерческое предложение KP-2026-0033");
    expect(
      screen.getByText("Срок действия предложения истёк"),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Принять" }),
    ).not.toBeInTheDocument();
  });

  it("can_act=false: принять и отклонить видны, недоступны и называют коллегу", async () => {
    const user = userEvent.setup();
    signedIn("viewer");
    window.localStorage.setItem("cabinet.language", "ru");
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    expect(screen.getByText("Ждёт вашего решения")).toBeInTheDocument();
    const accept = screen.getByRole("button", { name: "Принять" });
    expect(accept).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("button", { name: "Отклонить" })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
    await user.click(accept);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument(); // действие не начинается
    const reason = await screen.findByTestId("no-right");
    expect(reason).toHaveTextContent(
      "Кто может: Алишер Каримов, Нигора Рахимова",
    );
    expect(reason).not.toHaveTextContent(/@|\+998/); // только имена
    expect(
      screen.queryByRole("button", { name: "Получить код" }),
    ).not.toBeInTheDocument();
  });

  it("чужое КП (404) — «не найдено» без подробностей", async () => {
    signedIn();
    renderApp("/quotes/999");
    expect(await heading("Страница не найдена")).toBeInTheDocument();
  });

  describe("версии КП после «Отозвать и исправить» (QUOTE-V2-CLIENT)", () => {
    const v1: Schemas["Quote"] = {
      ...quotes[2],
      id: 340,
      number: "KP-2026-0060",
      version: 1,
      status: "withdrawn",
      public_url: "https://cabinet.example.com/q/kp-2026-0060-v1",
      pdf_document_id: null,
      rejected_reason: null,
      replaced_by: null,
      previous_version: null,
    };
    const v2: Schemas["Quote"] = {
      ...quotes[0],
      id: 341,
      number: "KP-2026-0060",
      version: 2,
      status: "sent",
      replaced_by: null,
      previous_version: null,
    };
    const listItem = (quote: Schemas["Quote"]) => {
      // eslint-disable-next-line @typescript-eslint/no-unused-vars
      const {
        lines,
        public_url,
        pdf_document_id,
        rejected_reason,
        comments,
        previous_version,
        ...item
      } = quote;
      return item;
    };
    const serve = (all: Array<Schemas["Quote"]>) =>
      portalServer.use(
        http.get("*/api/portal/v1/quotes", () =>
          HttpResponse.json(all.map(listItem)),
        ),
        http.get("*/api/portal/v1/quotes/:id", ({ params }) => {
          const found = all.find((quote) => quote.id === Number(params.id));
          return found
            ? HttpResponse.json(found)
            : HttpResponse.json({ detail: "NOT_FOUND" }, { status: 404 });
        }),
      );

    it("отозвана, новой версии ещё нет: в списке — «Отозвано — готовится новая версия», страница открывается на чтение", async () => {
      serve([v1]);
      signedIn();
      renderApp("/quotes");
      await heading("Коммерческие предложения");
      expect(
        await screen.findByText("Отозвано — готовится новая версия"),
      ).toBeInTheDocument();
      expect(
        screen.queryByText(/ждут? вашего решения/),
      ).not.toBeInTheDocument();
    });

    it("страница отозванной версии открывается на чтение: без «Принять» и без «Страница не найдена»", async () => {
      serve([v1]);
      signedIn();
      renderApp("/quotes/340");
      await heading("Коммерческое предложение KP-2026-0060");
      expect(
        screen.getAllByText("Отозвано — готовится новая версия").length,
      ).toBeGreaterThanOrEqual(1);
      expect(
        screen.queryByRole("button", { name: "Принять" }),
      ).not.toBeInTheDocument();
      expect(
        screen.queryByRole("button", { name: "Отклонить" }),
      ).not.toBeInTheDocument();
      expect(screen.queryByText("Страница не найдена")).not.toBeInTheDocument();
      await expectNoAxeViolations();
    });

    it("новая версия отправлена: старая — «Версия 1 — заменена» со ссылкой на новую, у новой — ссылка на старую", async () => {
      const replaced: Schemas["Quote"] = {
        ...v1,
        status: "superseded",
        replaced_by: { id: 341, version: 2 },
      };
      const current = { ...v2, previous_version: { id: 340, version: 1 } };
      serve([current, replaced]);
      signedIn();
      renderApp("/quotes/340");
      await heading("Коммерческое предложение KP-2026-0060");
      expect(screen.getByText("Версия 1 — заменена")).toBeInTheDocument();
      expect(
        screen.getByRole("link", { name: "Открыть версию 2" }),
      ).toHaveAttribute("href", "/quotes/341");
      expect(
        screen.queryByRole("button", { name: "Принять" }),
      ).not.toBeInTheDocument();
      await expectNoAxeViolations();
    });

    it("страница новой версии: ссылка «Версия 1 — заменена» ведёт на старую, принять новую можно", async () => {
      const current = { ...v2, previous_version: { id: 340, version: 1 } };
      serve([
        current,
        { ...v1, status: "superseded", replaced_by: { id: 341, version: 2 } },
      ]);
      signedIn();
      renderApp("/quotes/341");
      await heading("Коммерческое предложение KP-2026-0060");
      expect(
        screen.getByRole("link", { name: "Версия 1 — заменена" }),
      ).toHaveAttribute("href", "/quotes/340");
      expect(
        await screen.findByRole("button", { name: "Принять" }),
      ).toBeInTheDocument();
    });
  });

  it("срок строки — тот же, что в PDF: «до N дней» из lead_time_days; обещанной даты нет, «—» не остаётся", async () => {
    const dated = structuredClone(quotes[0]);
    const goods = dated.lines.find((line) => line.kind === "item");
    if (!goods) throw new Error("fixture");
    goods.promised_date = null;
    goods.lead_time_days = 12;
    portalServer.use(
      http.get("*/api/portal/v1/quotes/301", () => HttpResponse.json(dated)),
    );
    signedIn();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    const lines = screen.getByRole("list", { name: "Состав предложения" });
    expect(within(lines).getByText("до 12 дней")).toBeInTheDocument();
  });

  it("срок строки — одно правило с PDF: «до N дней» важнее обещанной даты; «уточняется» из ERP, а не прочерк", async () => {
    const quote = structuredClone(quotes[0]);
    const goods = quote.lines.filter((line) => line.kind === "item");
    if (goods.length < 2) throw new Error("fixture");
    goods[0].promised_date = "2026-11-05";
    goods[0].lead_time_days = 30;
    goods[1].promised_date = null;
    goods[1].lead_time_days = null;
    goods[1].lead_pending = true;
    portalServer.use(
      http.get("*/api/portal/v1/quotes/301", () => HttpResponse.json(quote)),
    );
    signedIn();
    renderApp("/quotes/301");
    await heading("Коммерческое предложение KP-2026-0042");
    const lines = screen.getByRole("list", { name: "Состав предложения" });
    expect(within(lines).getByText("до 30 дней")).toBeInTheDocument();
    expect(
      within(lines).queryByText("5 нояб. 2026 г."),
    ).not.toBeInTheDocument();
    expect(within(lines).getByText("Уточняется")).toBeInTheDocument();
  });

  it("пусто — пустое состояние", async () => {
    signedIn("actor", "empty");
    renderApp("/quotes");
    expect(await screen.findByText("Предложений нет")).toBeInTheDocument();
  });

  it("комментарий к КП: текст обязателен, уходит в ERP, появляется в ленте; КП ждёт решения как прежде", async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    const body = captureBody("/quotes/310/comments");
    renderApp("/quotes/310");
    await heading("Коммерческое предложение KP-2026-0057");
    const section = screen.getByRole("region", { name: "Комментарии" });
    expect(
      within(section).queryByText("Комментариев пока нет."),
    ).not.toBeInTheDocument();
    expect(
      within(section).getByText(/Предложение при этом не меняется/),
    ).toBeInTheDocument();

    await user.click(
      within(section).getByRole("button", { name: "Отправить комментарий" }),
    );
    expect(
      within(section).getByText("Напишите текст комментария."),
    ).toBeInTheDocument();
    expect(log).not.toContain("POST /quotes/310/comments");

    await user.type(
      within(section).getByLabelText("Ваш комментарий"),
      "  Можно оплату в два этапа?  ",
    );
    await user.click(
      within(section).getByRole("button", { name: "Отправить комментарий" }),
    );
    expect(
      await screen.findByText("Комментарий отправлен менеджеру"),
    ).toBeInTheDocument();
    expect(body.current).toEqual({ text: "Можно оплату в два этапа?" });
    const feed = await within(section).findByRole("list", {
      name: "Комментарии к предложению KP-2026-0057",
    });
    expect(
      within(feed).getByText("Можно оплату в два этапа?"),
    ).toBeInTheDocument();
    expect(within(feed).getByText("Вы")).toBeInTheDocument();
    expect(within(section).getByLabelText("Ваш комментарий")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Принять" })).toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it("решённое КП: лента с ответом менеджера, поля для комментария нет", async () => {
    signedIn();
    renderApp("/quotes/300");
    await heading("Коммерческое предложение KP-2026-0042");
    const feed = await screen.findByRole("list", {
      name: "Комментарии к предложению KP-2026-0042",
    });
    expect(
      within(feed).getByText("Менеджер · Дилноза Юсупова"),
    ).toBeInTheDocument();
    expect(
      within(feed).getByText(/поставить ремни за 30 дней/),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Ваш комментарий")).not.toBeInTheDocument();
  });

  it("комментарий к КП с истёкшим сроком (409) — текст ошибки у поля", async () => {
    signedIn();
    failWith("post", "/quotes/310/comments", 409, "QUOTE_EXPIRED");
    const user = userEvent.setup();
    renderApp("/quotes/310");
    await heading("Коммерческое предложение KP-2026-0057");
    const section = screen.getByRole("region", { name: "Комментарии" });
    await user.type(
      within(section).getByLabelText("Ваш комментарий"),
      "Вопрос",
    );
    await user.click(
      within(section).getByRole("button", { name: "Отправить комментарий" }),
    );
    expect(
      await within(section).findByText(/Срок действия предложения истёк/),
    ).toBeInTheDocument();
  });

  it("can_act=false: комментировать нельзя", async () => {
    signedIn("viewer");
    window.localStorage.setItem("cabinet.language", "ru");
    renderApp("/quotes/310");
    await heading("Коммерческое предложение KP-2026-0057");
    expect(
      screen.queryByText("Комментариев пока нет."),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("region", { name: "Комментарии" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Ваш комментарий")).not.toBeInTheDocument();
  });

  it("axe: карточка КП", async () => {
    signedIn();
    renderApp("/quotes/310");
    await heading("Коммерческое предложение KP-2026-0057");
    await expectNoAxeViolations();
  });
});
