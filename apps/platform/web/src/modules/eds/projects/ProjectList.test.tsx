import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { patchProfile } from "../../../mocks/profileStore";
import { server } from "../../../test/server";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

async function table() {
  return screen.findByRole("table", { name: /Проекты: номер, клиент/ });
}

describe("Проекты: список", () => {
  it("строки с ПР-номером, клиентом, шагом, статусом для клиента, документами и ответственным", async () => {
    signIn("director@demo.example");
    renderAt("/eds/projects");

    const rows = within(await table()).getAllByRole("row");
    // шапка + проекты мока (111 — договор с собранными визами, Х-1; 113 и 114 — «Ждём» с длинным списком и сравнение замечаний)
    expect(rows).toHaveLength(12);
    const first = rows.find((r) => r.textContent.includes("ПР-2026-105"));
    expect(first).toBeDefined();
    const row = within(first as HTMLElement);
    expect(row.getByRole("link", { name: "ПР-2026-105" })).toBeVisible();
    expect(first).toHaveTextContent("АО «Демо-Транс»");
    expect(first).toHaveTextContent("Ждём клиента: согласование редакции договора");
    expect(first).toHaveTextContent("Договор");
    expect(first).toHaveTextContent("На согласовании у клиента");
    expect(first).toHaveTextContent("Демо Помощников");
    expect(row.getByRole("link", { name: "Открыть проект ПР-2026-105" })).toBeVisible();
  });

  it("проект без договора помечен проблемой; «С проблемами» оставляет только такие", async () => {
    signIn("accountant@demo.example");
    renderAt("/eds/projects");
    await table();

    fireEvent.click(screen.getByRole("checkbox", { name: "С проблемами" }));

    await waitFor(() => {
      const rows = within(screen.getByRole("table")).getAllByRole("row");
      expect(rows).toHaveLength(3); // шапка + 104 (нет договора) + 81 (отклонён)
    });
    const body = screen.getByRole("table");
    expect(body).toHaveTextContent("Проекта договора нет");
    expect(body).toHaveTextContent("Договор отклонён клиентом");
    expect(body).not.toHaveTextContent("ПР-2026-097");
  });

  it("фильтр «Мои» оставляет проекты, где сотрудник — менеджер", async () => {
    signIn("manager@demo.example");
    renderAt("/eds/projects");
    await table();

    fireEvent.click(screen.getByText("Мои"));

    await waitFor(() => {
      expect(screen.getByRole("table")).not.toHaveTextContent("ПР-2026-105");
    });
    expect(screen.getByRole("table")).toHaveTextContent("ПР-2026-104");
  });

  it("шаг «Выполнено» и поиск по ПР-номеру", async () => {
    signIn("director@demo.example");
    renderAt("/eds/projects?step=DONE");

    await waitFor(() => {
      expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(2);
    });
    expect(screen.getByRole("table")).toHaveTextContent("ПР-2026-072");
    // акт принят клиентом в кабинете без файла: слово «скан» только при файле (СЦ-8)
    expect(screen.getByRole("table")).toHaveTextContent(/АктПринят клиентом/);
    expect(screen.getByRole("table")).not.toHaveTextContent(/АктПодписан \(скан\)/);

    renderAt("/eds/projects?q=ПР-2026-097");
    await waitFor(() => {
      expect(screen.getAllByRole("table").at(-1)).toHaveTextContent("ПР-2026-097");
    });
  });

  it("пустой список — слова и подсказка, с фильтрами — «сбросить»", async () => {
    server.use(
      http.get("*/eds/projects", () =>
        HttpResponse.json({ items: [], total: 0, offset: 0, limit: 25 }),
      ),
    );
    signIn("director@demo.example");
    renderAt("/eds/projects");
    expect(await screen.findByText("Проектов пока нет")).toBeVisible();
    expect(screen.getByText(/Проект появляется, когда клиент принимает КП/)).toBeVisible();
  });

  it.each([
    [false, /Тестовые компании скрыты, их включают в профиле\./],
    [true, /Сейчас нет открытых вам проектов\.$/],
  ])(
    "пустой список при «Показывать тестовые» = %s говорит правду про скрытые тестовые",
    async (showTest, text) => {
      patchProfile("u-demo-director", { showTest });
      server.use(
        http.get("*/eds/projects", () =>
          HttpResponse.json({ items: [], total: 0, offset: 0, limit: 25 }),
        ),
      );
      signIn("director@demo.example");
      renderAt("/eds/projects");
      expect(await screen.findByText(text)).toBeVisible();
      expect(screen.queryByText(/Тестовые компании скрыты/) === null).toBe(showTest);
    },
  );

  it("с фильтрами и пустой выдачей предлагает сбросить фильтры", async () => {
    server.use(
      http.get("*/eds/projects", () =>
        HttpResponse.json({ items: [], total: 0, offset: 0, limit: 25 }),
      ),
    );
    signIn("director@demo.example");
    renderAt("/eds/projects?problems=1");
    expect(await screen.findByText("По фильтрам проектов нет")).toBeVisible();
    expect(screen.getByRole("button", { name: "Сбросить фильтры" })).toBeVisible();
  });

  it("Х-15: щелчок по «Срок» уходит серверу как sort, порядок из адреса — тоже, чужое поле не уходит", async () => {
    const asked: (string | null)[] = [];
    server.use(
      http.get("*/eds/projects", ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("sort"));
        return HttpResponse.json({ items: [], total: 0, offset: 0, limit: 25 });
      }),
    );
    signIn("director@demo.example");
    renderAt("/eds/projects?sort=-due_date");
    await waitFor(() => {
      expect(asked).toContain("-due_date");
    });

    asked.length = 0;
    cleanup();
    renderAt("/eds/projects?sort=company__name");
    await waitFor(() => {
      expect(asked.length).toBeGreaterThan(0);
    });
    expect(asked).toEqual([null]);
  });

  it("Данные не загрузились — слова и «Повторить», не пустая таблица", async () => {
    server.use(
      http.get("*/eds/projects", () =>
        HttpResponse.json(
          { code: "BACKEND_UNAVAILABLE", message: "x", source: "erp" },
          { status: 503 },
        ),
      ),
    );
    signIn("director@demo.example");
    renderAt("/eds/projects");
    expect(await screen.findByText("Данные не загрузились")).toBeVisible();
    expect(screen.getByRole("button", { name: "Повторить" })).toBeVisible();
  });

  it("админ без раздела — «Нет доступа»", async () => {
    signIn("admin@demo.example");
    renderAt("/eds/projects");
    const denied = await screen.findByText(/Нет доступа/);
    // Администратору рабочая область видна после ответа чек-листа настройки (UX-1c, S10)
    await waitFor(() => {
      expect(denied).toBeVisible();
    });
    expect(screen.queryByRole("table")).toBeNull();
  });
});

/** ЕД-3: компания строки — логотип по адресу BFF с версией, а без логотипа — буквы названия, та же ячейка везде. */
function expectCompanyPictures(scope: HTMLElement) {
  const logos = Array.from(scope.querySelectorAll<HTMLImageElement>("img"));
  expect(logos.length).toBeGreaterThan(0);
  for (const img of logos) {
    expect(img.getAttribute("src")).toMatch(
      /^\/api\/v1\/people\/counterparties\/\d+\/logo\?v=\w+$/,
    );
  }
  expect(
    scope.querySelectorAll('.pf-entity__pic--square[data-photo="false"]').length,
  ).toBeGreaterThan(0);
}

describe("Проекты: логотип клиента в строке (ЕД-3)", () => {
  it("логотип по адресу с версией или буквы названия — в каждой строке", async () => {
    signIn("director@demo.example");
    renderAt("/eds/projects");
    expectCompanyPictures(await table());
  });
});

describe("Проекты: фото ответственного в строке (ЕД-3)", () => {
  it("ответственный — общая ячейка человека: фото из справочника по id, иначе инициалы", async () => {
    server.use(
      http.get("*/staff", () =>
        HttpResponse.json({
          items: [
            {
              id: "7",
              name: "Демо Помощников",
              position: null,
              avatar_url: "/api/v1/staff/7/avatar?v=3",
              active: true,
              roles: [],
            },
          ],
        }),
      ),
    );
    signIn("director@demo.example");
    renderAt("/eds/projects");

    const body = await table();
    await waitFor(() => {
      const photos = Array.from(body.querySelectorAll<HTMLImageElement>("img")).map((img) =>
        img.getAttribute("src"),
      );
      expect(photos).toContain("/api/v1/staff/7/avatar?v=3");
    });
    // менеджер без фото в справочнике остаётся с инициалами
    expect(
      body.querySelectorAll('.pf-entity__pic--round[data-photo="false"]').length,
    ).toBeGreaterThan(0);
  });
});
