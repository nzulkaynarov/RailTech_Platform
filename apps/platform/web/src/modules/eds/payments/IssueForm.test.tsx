import { fireEvent, screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { MOCK_NO_BANK_KEY } from "../../../mocks/fixtures/company";
import { findInvoice } from "../../../mocks/fixtures/payments";
import { server } from "../../../test/server";
import { panelEl, renderAt, setupPaymentTests, signIn } from "../../../test/paymentsKit";

setupPaymentTests();

/** Счёт-черновик мока «К выставлению» (D2-4). */
const DRAFT = "СЧ-2026/143";

async function openDraft(user: string) {
  signIn(user);
  renderAt("/eds/payments?show=to_issue");
  fireEvent.click(
    await screen.findByRole("link", { name: `Показать счёт ${DRAFT} в боковом окне` }),
  );
  return panelEl();
}

describe("«Выставить счёт» из Платформы (B-D24-4)", () => {
  it("бухгалтер: черновик — кнопка «Выставить счёт» с правдой о том, что сделает ERP", async () => {
    const panel = await openDraft("accountant@demo.example");

    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    expect(within(form).getByRole("button", { name: "Выставить счёт" })).toBeEnabled();
  });

  it("до нажатия видно, что получит клиент: решение сервера, а не правило экрана (OUT-A2)", async () => {
    const panel = await openDraft("accountant@demo.example");

    const line = await within(panel).findByTestId("client-receives");
    expect(line).toHaveTextContent(
      "Клиенту уйдёт: «Счёт № СЧ-2026/143 на оплату» — Азамат Тестов (письмо с PDF, Кабинет, Мессенджер, если клиент подключён).",
    );
  });

  it("«Выставить счёт» переводит черновик в «Выставлен» с датой выставления", async () => {
    const panel = await openDraft("universal@demo.example");

    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));

    expect((await screen.findAllByText(`Счёт ${DRAFT} выставлен.`)).length).toBeGreaterThan(0);
    const card = findInvoice(143);
    expect(card?.status).toBe("issued");
    expect(card?.issued_at).not.toBeNull();
    expect(within(panel).queryByRole("form", { name: "Выставить счёт" })).toBeNull();
  });

  it("директор (счета только читает): кнопки нет, черновик объяснён словами", async () => {
    const panel = await openDraft("director@demo.example");

    expect(await within(panel).findByText("Счёт ещё не выставлен")).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Выставить счёт" })).toBeNull();
  });

  it("WAY-OUT #10: нет реквизитов и нет доступа к ним — плашка называет, кто их заполняет", async () => {
    window.localStorage.setItem(MOCK_NO_BANK_KEY, "1");
    signIn("accountant@demo.example");
    renderAt("/eds/payments?show=to_issue");

    const main = await screen.findByRole("main");
    expect((await within(main).findByTestId("who-can")).textContent).toMatch(/^Это могут: .+\.$/);
  });

  it("нет банковских реквизитов: плашка до клика — на вкладке «К выставлению» и у кнопки, кнопка неактивна; ссылки в закрытые Настройки у менеджера нет (D26G-6)", async () => {
    window.localStorage.setItem(MOCK_NO_BANK_KEY, "1");
    signIn("universal@demo.example");
    renderAt("/eds/payments?show=to_issue");

    const main = await screen.findByRole("main");
    const notice = await within(main).findByText(
      "Нет реквизитов компании (ИНН, юридический адрес или расчётный счёт) — счёт не выставить.",
    );
    expect(notice).toBeVisible();
    expect(within(main).queryByRole("link", { name: "Открыть «Реквизиты и бланк»" })).toBeNull();

    fireEvent.click(
      await screen.findByRole("link", { name: `Показать счёт ${DRAFT} в боковом окне` }),
    );
    const form = await within(await panelEl()).findByRole("form", { name: "Выставить счёт" });
    expect(
      within(form).getByText(
        "Нет реквизитов компании (ИНН, юридический адрес или расчётный счёт) — счёт не выставить.",
      ),
    ).toBeVisible();
    expect(within(form).getByRole("button", { name: "Выставить счёт" })).toBeDisabled();
    expect(findInvoice(143)?.status).toBe("draft");
  });

  it("реквизиты есть — плашки нет ни на вкладке, ни у кнопки", async () => {
    const panel = await openDraft("accountant@demo.example");

    await within(panel).findByRole("form", { name: "Выставить счёт" });
    expect(
      screen.queryByText(
        "Нет реквизитов компании (ИНН, юридический адрес или расчётный счёт) — счёт не выставить.",
      ),
    ).toBeNull();
  });

  it("ERP отказала по реквизитам после клика: список недостающего и ссылка в «Реквизиты и бланк» (LIST 8)", async () => {
    server.use(
      http.post("*/eds/payments/:id/issue", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: {
              reason: "bank_details_required",
              missing: ["legal_address", "bank_account"],
            },
          },
          { status: 409 },
        ),
      ),
    );
    const panel = await openDraft("all@demo.example");
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));

    const alert = await within(form).findByRole("alert");
    expect(
      within(alert)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["Юридический адрес", "Расчётный счёт и МФО"]);
    expect(within(alert).getByRole("link", { name: "Открыть «Реквизиты и бланк»" })).toBeVisible();
  });
});
