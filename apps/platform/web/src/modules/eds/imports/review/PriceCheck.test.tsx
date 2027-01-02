import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { resetImports } from "../../../../mocks/edsImports";
import { resetImportReviewMock } from "../../../../mocks/erpImportReview";
import { renderAt, setupEdsTests, signIn } from "../../../../test/edsKit";
import { server } from "../../../../test/server";

setupEdsTests();
beforeEach(() => {
  resetImports();
  resetImportReviewMock();
});

const AWAITING = "c0000000-0000-4000-8000-000000000144";

/** Поставщик уже выбран в шапке: проверка до записи идёт только с ним */
async function withSupplier() {
  await fetch(`http://localhost/api/v1/erp/imports/${AWAITING}/header`, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ supplier_company_id: 5, valid_from: null, valid_until: null }),
  });
}

async function openReview() {
  signIn("registrar@demo.example");
  await withSupplier();
  renderAt(`/eds/imports?review=${AWAITING}`);
  await screen.findByRole("table");
}

describe("Прайс: проверка до записи (ИМП-6, прежний вход → общее окно)", () => {
  it("строка с ошибкой помечена причиной до кнопки «Создать», итог проверки назван, ничего не записано", async () => {
    await openReview();
    // r3: цена «118,00» годится; ломаем строку правкой цены на не-число
    const rows = screen.getAllByRole("row");
    const bad = rows.find((tr) =>
      within(tr).queryByDisplayValue("Агрегат насосный 45 м³/ч, 7,5 кВт"),
    );
    if (!bad) throw new Error("row");
    const price = within(bad).getByLabelText(/^Цена, строка/);
    fireEvent.change(price, { target: { value: "abc" } });
    fireEvent.blur(price);
    const report = await screen.findByTestId("price-report-check");
    await waitFor(() => {
      expect(screen.getByTestId("price-report-check")).toHaveTextContent(
        "пропустим из-за ошибок: 1",
      );
    });
    expect(report).toHaveTextContent("Проверка — ничего не записано");
    expect(screen.getByTestId("price-report-check")).toHaveTextContent("будет создано карточек: 1");
    expect(screen.getByTestId("price-report-check")).toHaveTextContent(
      "Опубликовать сейчас нельзя карточек: 1",
    );
    await waitFor(() => {
      expect(document.querySelector('[data-check="error"]')).not.toBeNull();
    });
    expect(document.querySelector('[data-check="error"]')).toHaveTextContent(
      "Не попадёт в каталог: цена не число или читается двояко: «abc»",
    );
    // та же причина у строки названа один раз: прежняя «цена не число или не больше нуля» под ней не повторяется
    await waitFor(() => {
      const note = bad.nextElementSibling as HTMLElement;
      expect(within(note).getAllByText(/цена не число/)).toHaveLength(1);
    });
    // кнопка создания не заблокирована ошибкой одной строки: годные идут, ошибочная пропускается
    expect(screen.getByRole("button", { name: "Создать карточки и цены" })).toBeEnabled();
  });

  it("после создания — полный итог: создано, цены, расхождения, «нельзя опубликовать»", async () => {
    await openReview();
    fireEvent.click(await screen.findByRole("button", { name: "Создать карточки и цены" }));
    const done = await screen.findByTestId("price-report-done");
    expect(done).toHaveTextContent("Итог");
    expect(done).toHaveTextContent("создано карточек: 2");
    expect(done).toHaveTextContent("новых цен: 2");
    expect(done).toHaveTextContent("Опубликовать сейчас нельзя карточек: 2");
  });
});

describe("Прайс: что изменится в карточках (IMPORT-PRICE-2)", () => {
  it("проверка называет «карточка · поле · было → стало» страницами, после записи список тот же", async () => {
    await openReview();
    const report = await screen.findByTestId("price-report-check");
    await waitFor(() => {
      expect(report).toHaveTextContent("Изменится в карточках: 2");
    });
    const list = within(report).getByTestId("card-changes");
    const first = within(list).getAllByRole("listitem")[0];
    expect(first).toHaveTextContent(
      "Хомут кабельный 200 мм HK-200 · Наименование · было Реле РП-21 → стало Реле промежуточное РП-21",
    );
    const names = within(list)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    fireEvent.click(await screen.findByRole("button", { name: "Создать карточки и цены" }));
    const done = await screen.findByTestId("price-report-done");
    expect(done).toHaveTextContent("Ждут решения в карточках: 2");
    expect(
      within(within(done).getByTestId("card-changes"))
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(names);
    // путь от итога к решению: название ведёт в карточку, внизу — позиции на одобрении
    expect(within(done).getByRole("link", { name: "Хомут кабельный 200 мм" })).toHaveAttribute(
      "href",
      "/erp/catalog?item=8",
    );
    expect(
      within(done).getByRole("link", { name: "Открыть позиции на одобрении" }),
    ).toHaveAttribute("href", "/erp/catalog?part=items&proposals=pending");
  });
});

/** Открыть окно проверки так, как это делает карточка партнёра: поставщик едет в состоянии перехода. */
async function openFromPartner() {
  signIn("supply@demo.example");
  const { router } = renderAt("/eds/imports");
  await router.navigate(`/eds/imports?review=${AWAITING}`, {
    state: { supplier: { id: "5", name: "Werk Nordlicht" } },
  });
  await screen.findByRole("table");
}

describe("Поставщик из карточки партнёра в шапке проверки", () => {
  it("роль «поставщик» ставится тем же путём, что при выборе вручную, и поле показывает записанное", async () => {
    const roles = vi.fn();
    server.use(
      http.post("*/people/counterparties/:id/roles", async ({ params, request }) => {
        roles(params["id"], await request.clone().json());
        return undefined;
      }),
    );
    await openFromPartner();
    await waitFor(() => {
      expect(roles).toHaveBeenCalledWith("5", { role: "supplier", on: true });
    });
    expect(await screen.findByTitle("Werk Nordlicht")).toBeVisible();
  });

  it("ERP отказала записать шапку: поле пустое, причина рядом — экран не говорит неправду", async () => {
    server.use(
      http.put("*/erp/imports/:id/header", () =>
        HttpResponse.json({ code: "FORBIDDEN", message: "Нет доступа." }, { status: 403 }),
      ),
    );
    await openFromPartner();
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.queryByTitle("Werk Nordlicht")).toBeNull();
  });
});
