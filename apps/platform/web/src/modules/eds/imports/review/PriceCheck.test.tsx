import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { resetImports } from "../../../../mocks/edsImports";
import { resetImportReviewMock } from "../../../../mocks/erpImportReview";
import { renderAt, setupEdsTests, signIn } from "../../../../test/edsKit";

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
      "Не попадёт в каталог: цена не число",
    );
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
