import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { endSession } from "../../../mocks/mockSession";
import i18n from "../../../shared/i18n";
import { renderApp, signInAs } from "../../../test/renderApp";
import { server } from "../../../test/server";
import { panelEl } from "../../../test/botKit";
import { setViewportWidth } from "../../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
});

describe("Органайзер · Люди", () => {
  it("общий список: сотрудники, лиды, люди клиентов и партнёров; фильтр, поиск и карточка", async () => {
    server.use(
      http.get("*/staff", () =>
        HttpResponse.json({
          items: [
            {
              id: "7",
              name: "Анна Сотрудник",
              position: "Юрист",
              avatar_url: null,
              active: true,
              roles: ["Делопроизводитель"],
            },
          ],
        }),
      ),
      http.get("*/people/leads", () =>
        HttpResponse.json({
          items: [
            {
              lead: "L-1001",
              name: "Борис Лид",
              status: "new",
              channel: "telegram",
              language: "ru",
              company: null,
              assigned: null,
              need: null,
              has_phone: false,
              has_email: false,
              has_telegram: false,
            },
          ],
          total: 1,
        }),
      ),
    );
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    expect(await screen.findByRole("button", { name: "Анна Сотрудник" })).toBeVisible();
    expect(await screen.findByRole("button", { name: "Борис Лид" })).toBeVisible();

    fireEvent.click(screen.getByText("Лиды", { selector: ".ant-segmented-item-label" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Анна Сотрудник" })).toBeNull();
    });

    fireEvent.click(screen.getByRole("button", { name: "Борис Лид" }));
    const leadCard = await panelEl();
    await within(leadCard).findByRole("heading", { level: 2, name: "Борис Лид" });
    // у лида без контактов «Показать» нет — прочерк, а не «скоро»
    expect(within(leadCard).queryByRole("button", { name: /Показать/ })).toBeNull();
  });

  it("лид (PL-1): компания, канал, язык и потребность видны; контакты — значки, значения по «Показать»; открыть лид", async () => {
    let reveals = 0;
    let asked: string | null = null;
    server.use(
      http.get("*/staff", () => HttpResponse.json({ items: [] })),
      http.get("*/people/contacts", () => HttpResponse.json({ items: [], total: 0 })),
      http.get("*/people/leads", ({ request }) => {
        asked = new URL(request.url).searchParams.get("closed");
        return HttpResponse.json({
          items: [
            {
              lead: "L-0101",
              name: "Борис Лид",
              company: "ООО Ромашка",
              status: asked === "true" ? "lost" : "dialog",
              channel: "web",
              language: "uz",
              assigned: null,
              need: "Насосы Н65, 40 т",
              has_phone: true,
              has_email: false,
              has_telegram: true,
            },
          ],
          total: 1,
        });
      }),
      http.post("*/people/leads/L-0101/reveal", () => {
        reveals += 1;
        return HttpResponse.json({
          lead: "L-0101",
          phone: "+998901112233",
          email: null,
          telegram: "@boris",
        });
      }),
    );
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    // в таблице: компания лида и значки «есть телефон» и «есть Telegram», без значений
    expect(await screen.findByText("ООО Ромашка")).toBeVisible();
    expect(screen.getByRole("img", { name: "Телефон" })).toBeVisible();
    expect(screen.getByRole("img", { name: "Telegram" })).toBeVisible();
    expect(screen.queryByRole("img", { name: "Почта" })).toBeNull();
    expect(document.body.textContent).not.toContain("+998901112233");

    fireEvent.click(screen.getByRole("button", { name: "Борис Лид" }));
    const card = await panelEl();
    await within(card).findByRole("heading", { level: 2, name: "Борис Лид" });
    expect(within(card).getByText("Веб-форма")).toBeVisible();
    expect(within(card).getByText("Özbekça")).toBeVisible();
    expect(within(card).getByText("Насосы Н65, 40 т")).toBeVisible();
    expect(reveals).toBe(0);

    fireEvent.click(within(card).getByRole("button", { name: "Показать контакты" }));
    expect(await within(card).findByRole("link", { name: "+998901112233" })).toBeVisible();
    expect(within(card).getByText("@boris")).toBeVisible();
    expect(reveals).toBe(1);
    expect(within(card).getByRole("button", { name: "Открыть лид L-0101" })).toBeVisible();
  });

  it("закрытые лиды скрыты, пока не включён «Показать закрытые» (PL-1, G7)", async () => {
    const asked: (string | null)[] = [];
    server.use(
      http.get("*/staff", () => HttpResponse.json({ items: [] })),
      http.get("*/people/contacts", () => HttpResponse.json({ items: [], total: 0 })),
      http.get("*/people/leads", ({ request }) => {
        const closed = new URL(request.url).searchParams.get("closed");
        asked.push(closed);
        return HttpResponse.json({
          items:
            closed === "true"
              ? [
                  {
                    lead: "L-0102",
                    name: "Спам Закрыт",
                    company: null,
                    status: "lost",
                    channel: "email",
                    language: "ru",
                    assigned: null,
                    need: null,
                    has_phone: false,
                    has_email: true,
                    has_telegram: false,
                  },
                ]
              : [],
          total: closed === "true" ? 1 : 0,
        });
      }),
    );
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    expect(await screen.findByText("Никого не найдено")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Спам Закрыт" })).toBeNull();
    fireEvent.click(screen.getByRole("switch", { name: "Показать закрытые" }));
    expect(await screen.findByRole("button", { name: "Спам Закрыт" })).toBeVisible();
    expect(screen.getByText("Лиды · закрыт")).toBeVisible();
    expect(asked).toContain("true");
  });

  it("люди клиентов и партнёров (FR-11): компания и должность; телефон и почта — по нажатию", async () => {
    server.use(
      http.get("*/staff", () => HttpResponse.json({ items: [] })),
      http.get("*/people/leads", () => HttpResponse.json({ items: [], total: 0 })),
    );
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    expect(await screen.findByRole("button", { name: "Демо Клиентов" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Демо Партнёров" })).toBeVisible();
    expect(screen.getByText("АО «Демо-Путь»")).toBeVisible();

    fireEvent.click(screen.getByText("Люди партнёров", { selector: ".ant-segmented-item-label" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Демо Клиентов" })).toBeNull();
    });

    // контакты в списке не раскрыты — только по нажатию «Показать» (показ пишется в журнал)
    expect(screen.queryByText("partner@demo.example")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Демо Партнёров" }));
    const card = await panelEl();
    await within(card).findByRole("heading", { level: 2, name: "Демо Партнёров" });
    expect(within(card).getByText("ООО «Поставщик Север»")).toBeVisible();
    // в карточке одна кнопка «Показать контакты» на телефон и почту
    fireEvent.click(within(card).getByRole("button", { name: "Показать контакты" }));
    expect(await within(card).findByRole("link", { name: "partner@demo.example" })).toHaveAttribute(
      "href",
      "mailto:partner@demo.example",
    );
  });

  it("КОНТР-1б: «Кто это» идёт по ролям компании; держит обе — человек на обеих вкладках", async () => {
    server.use(
      http.get("*/staff", () => HttpResponse.json({ items: [] })),
      http.get("*/people/leads", () => HttpResponse.json({ items: [], total: 0 })),
      http.get("*/people/contacts", () =>
        HttpResponse.json({
          items: [
            {
              id: "51",
              name: "Демо Обоюдов",
              position: null,
              has_email: false,
              has_phone: false,
              is_primary: true,
              company: { id: "5", name: "ООО «Демо-Оба»" },
              kind: "client",
              roles: ["client", "partner"],
            },
            {
              id: "52",
              name: "Демо Заявкин",
              position: null,
              has_email: false,
              has_phone: false,
              is_primary: true,
              company: { id: "6", name: "ООО «Демо-Заявка»" },
              kind: "partner",
              roles: ["partner"],
            },
          ],
          total: 2,
          page: 1,
          page_size: 100,
        }),
      ),
    );
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    expect(await screen.findByRole("button", { name: "Демо Обоюдов" })).toBeVisible();
    expect(screen.getByText("Клиент · Партнёр")).toBeVisible();

    fireEvent.click(screen.getByText("Люди клиентов", { selector: ".ant-segmented-item-label" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Демо Заявкин" })).toBeNull();
    });
    expect(screen.getByRole("button", { name: "Демо Обоюдов" })).toBeVisible();

    fireEvent.click(screen.getByText("Люди партнёров", { selector: ".ant-segmented-item-label" }));
    expect(await screen.findByRole("button", { name: "Демо Заявкин" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Демо Обоюдов" })).toBeVisible();
  });

  it("фото контакта (СУЩ-3): в строке — круг с фото, без фото — инициалы; адрес на BFF с версией", async () => {
    server.use(
      http.get("*/staff", () => HttpResponse.json({ items: [] })),
      http.get("*/people/leads", () => HttpResponse.json({ items: [], total: 0 })),
      http.get("*/people/contacts", () =>
        HttpResponse.json({
          items: [
            {
              id: "41",
              name: "Демо Клиентов",
              position: null,
              has_email: false,
              has_phone: false,
              is_primary: true,
              company: { id: "7", name: "АО «Демо-Путь»" },
              kind: "client",
              roles: ["client"],
              photo_url: "/api/v1/people/contacts/41/photo?v=abc",
            },
            {
              id: "42",
              name: "Демо Партнёров",
              position: null,
              has_email: false,
              has_phone: false,
              is_primary: false,
              company: { id: "9", name: "ООО «Поставщик Север»" },
              kind: "partner",
              roles: ["partner"],
              photo_url: null,
            },
          ],
          total: 2,
          page: 1,
          page_size: 100,
        }),
      ),
    );
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    const withPhoto = (await screen.findByRole("button", { name: "Демо Клиентов" })).closest(
      ".pf-entity",
    ) as HTMLElement;
    expect(withPhoto.querySelector("img")).toHaveAttribute(
      "src",
      "/api/v1/people/contacts/41/photo?v=abc",
    );
    const without = screen
      .getByRole("button", { name: "Демо Партнёров" })
      .closest(".pf-entity") as HTMLElement;
    expect(without.querySelector("img")).toBeNull();
    expect(without).toHaveTextContent("ДП");
  });

  it("ЕД-3: компания контакта — логотип или буквы названия; ответственный за лид — ячейка сотрудника без должности", async () => {
    server.use(
      http.get("*/staff", () => HttpResponse.json({ items: [] })),
      http.get("*/people/leads", () =>
        HttpResponse.json({
          items: [
            {
              lead: "L-1001",
              name: "Борис Лид",
              status: "new",
              channel: "telegram",
              language: "ru",
              company: null,
              assigned: { id: "u-demo-manager", name: "Демо Менеджеров", initials: "ДМ" },
              need: null,
              has_phone: false,
              has_email: false,
              has_telegram: false,
            },
          ],
          total: 1,
        }),
      ),
      http.get("*/people/contacts", () =>
        HttpResponse.json({
          items: [
            {
              id: "41",
              name: "Демо Клиентов",
              position: null,
              has_email: false,
              has_phone: false,
              is_primary: true,
              company: { id: "7", name: "АО «Демо-Путь»" },
              kind: "client",
              roles: ["client"],
              photo_url: null,
              company_logo_url: "/api/v1/people/counterparties/7/logo?v=v7",
            },
            {
              id: "42",
              name: "Демо Партнёров",
              position: null,
              has_email: false,
              has_phone: false,
              is_primary: false,
              company: { id: "9", name: "ООО «Поставщик Север»" },
              kind: "partner",
              roles: ["partner"],
              photo_url: null,
              company_logo_url: null,
            },
          ],
          total: 2,
          page: 1,
          page_size: 100,
        }),
      ),
    );
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    const withLogo = (await screen.findByText("АО «Демо-Путь»")).closest(
      ".pf-entity",
    ) as HTMLElement;
    expect(withLogo.querySelector("img")).toHaveAttribute(
      "src",
      "/api/v1/people/counterparties/7/logo?v=v7",
    );
    const letters = screen.getByText("ООО «Поставщик Север»").closest(".pf-entity") as HTMLElement;
    expect(letters.querySelector("img")).toBeNull();
    expect(letters.querySelector(".pf-entity__pic--square")).not.toBeNull();
    const owner = screen.getByText("Демо Менеджеров").closest(".pf-entity") as HTMLElement;
    expect(owner).toHaveTextContent("ДМ");
    expect(owner.querySelector(".pf-entity__caption")).toBeNull();
  });

  it("список — в общей рамке: карточка, скелетон на загрузке, пустое состояние словами", async () => {
    server.use(
      http.get("*/staff", async () => {
        await delay(150);
        return HttpResponse.json({ items: [] });
      }),
      http.get("*/people/leads", () => HttpResponse.json({ items: [], total: 0 })),
      http.get("*/people/contacts", () => HttpResponse.json({ items: [], total: 0 })),
    );
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    // пока грузится — скелетон внутри карточки, а не голый блок
    await screen.findByRole("heading", { level: 1, name: "Люди" });
    const frame = document.querySelector(".ant-card");
    expect(frame?.querySelector("[data-pf-skeleton]")).not.toBeNull();

    // нет людей — одна строка словами в той же рамке, без «Данные появятся здесь»
    expect(await screen.findByText("Никого не найдено")).toBeVisible();
    expect(frame?.contains(screen.getByText("Никого не найдено"))).toBe(true);
    expect(screen.queryByText("Данные появятся здесь")).toBeNull();
  });

  it("таблица в рамке карточки на общем DataTable; кнопок без действия («Написать», «Позвонить») нет", async () => {
    signInAs("all@demo.example");
    renderApp("/chats/contacts");

    fireEvent.click(await screen.findByRole("button", { name: "Демо Клиентов" }));
    const card = await panelEl();
    await within(card).findByRole("heading", { level: 2, name: "Демо Клиентов" });
    expect(within(card).queryByRole("button", { name: /Написать|Позвонить/ })).toBeNull();
    expect(document.querySelector(".ant-card table.pf-dt-table")).not.toBeNull();
  });

  it.each(["manager", "director", "supply", "engineer", "accountant", "registrar", "admin"])(
    "сотрудники видны любой роли с доступом к «Людям»: %s читает имя, должность и роли без контактов",
    async (who) => {
      server.use(
        http.get("*/staff", () =>
          HttpResponse.json({
            items: [
              {
                id: "7",
                name: "Анна Сотрудник",
                position: "Юрист",
                avatar_url: null,
                active: true,
                roles: ["Делопроизводитель"],
              },
              {
                id: "8",
                name: "Ушёл Давно",
                position: null,
                avatar_url: null,
                active: false,
                roles: [],
              },
            ],
          }),
        ),
        http.get("*/people/leads", () => HttpResponse.json({ items: [], total: 0 })),
      );
      signInAs(`${who}@demo.example`);
      renderApp("/chats/contacts");

      fireEvent.click(await screen.findByRole("button", { name: "Анна Сотрудник" }));
      const card = await panelEl();
      expect(
        await within(card).findByRole("heading", { level: 2, name: "Анна Сотрудник" }),
      ).toBeVisible();
      // отключённого в «Людях» нет; в списке и в карточке телефона и почты до нажатия нет
      expect(screen.queryByRole("button", { name: "Ушёл Давно" })).toBeNull();
      expect(within(card).getByText("Делопроизводитель")).toBeVisible();
      expect(document.body.textContent).not.toMatch(/@demo\.example|\+99890/);
    },
  );

  it("карточка сотрудника: «Показать контакты» вызывает сервер один раз и показывает телефон и почту", async () => {
    let calls = 0;
    server.use(
      http.get("*/staff", () =>
        HttpResponse.json({
          items: [
            {
              id: "7",
              name: "Анна Сотрудник",
              position: "Юрист",
              avatar_url: null,
              active: true,
              roles: [],
            },
          ],
        }),
      ),
      http.get("*/people/leads", () => HttpResponse.json({ items: [], total: 0 })),
      http.post("*/people/staff/:id/reveal", ({ params }) => {
        calls += 1;
        return HttpResponse.json({
          id: String(params["id"]),
          phone: "+998901234567",
          email: "anna@demo.example",
        });
      }),
    );
    signInAs("manager@demo.example");
    renderApp("/chats/contacts");

    fireEvent.click(await screen.findByRole("button", { name: "Анна Сотрудник" }));
    const heading = await screen.findByRole("heading", { level: 2, name: "Анна Сотрудник" });
    expect(calls).toBe(0);
    expect(screen.queryByText("anna@demo.example")).toBeNull();
    const card = heading.closest(".pf-people-card");
    if (!(card instanceof HTMLElement)) throw new Error("нет карточки");
    fireEvent.click(within(card).getByRole("button", { name: "Показать контакты" }));
    expect(await within(card).findByRole("link", { name: "anna@demo.example" })).toHaveAttribute(
      "href",
      "mailto:anna@demo.example",
    );
    expect(within(card).getByRole("link", { name: "+998901234567" })).toBeVisible();
    expect(calls).toBe(1);
    expect(within(card).queryByRole("button", { name: "Показать контакты" })).toBeNull();
  });

  it("журнал не принял показ — контактов нет, сказано словами", async () => {
    server.use(
      http.get("*/staff", () =>
        HttpResponse.json({
          items: [
            {
              id: "7",
              name: "Анна Сотрудник",
              position: null,
              avatar_url: null,
              active: true,
              roles: [],
            },
          ],
        }),
      ),
      http.get("*/people/leads", () => HttpResponse.json({ items: [], total: 0 })),
      http.post("*/people/staff/:id/reveal", () =>
        HttpResponse.json({ code: "BACKEND_UNAVAILABLE", message: "x" }, { status: 503 }),
      ),
    );
    signInAs("manager@demo.example");
    renderApp("/chats/contacts");
    fireEvent.click(await screen.findByRole("button", { name: "Анна Сотрудник" }));
    fireEvent.click(await screen.findByRole("button", { name: "Показать контакты" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Контакты не показаны");
    expect(document.body.textContent).not.toMatch(/@demo\.example/);
  });

  it("выгрузки людей нет: ни CSV, ни Excel, ни «Экспорт»", async () => {
    signInAs("admin@demo.example");
    renderApp("/chats/contacts");
    await screen.findByRole("button", { name: "Демо Клиентов" });
    expect(screen.queryByRole("button", { name: /экспорт|выгруз|csv|excel/i })).toBeNull();
    expect(screen.queryByRole("link", { name: /экспорт|выгруз|csv|excel/i })).toBeNull();
  });

  it("вкладка «Лиды» только у тех, кто читает лиды; люди клиентов и партнёров — у читающих их область", async () => {
    server.use(
      http.get("*/staff", () => HttpResponse.json({ items: [] })),
      http.get("*/people/leads", () => HttpResponse.json({ items: [], total: 0 })),
    );
    signInAs("supply@demo.example");
    renderApp("/chats/contacts");
    expect(await screen.findByRole("button", { name: "Демо Клиентов" })).toBeVisible();
    expect(
      screen.getByText("Люди клиентов", { selector: ".ant-segmented-item-label" }),
    ).toBeVisible();
    expect(screen.queryByText("Лиды", { selector: ".ant-segmented-item-label" })).toBeNull();
  });
});
