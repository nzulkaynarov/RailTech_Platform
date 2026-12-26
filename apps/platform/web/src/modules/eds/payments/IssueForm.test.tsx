import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { MOCK_NO_BANK_KEY } from "../../../mocks/fixtures/company";
import { sentInvoices } from "../../../mocks/edsPayments";
import { findInvoice } from "../../../mocks/fixtures/payments";
import { confirmSend } from "../../../test/confirmDialog";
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

  it("«Выставить счёт» открывает общее окно «Отправка»: кому, как, от кого, язык, PDF; без «Отправить» счёт остаётся черновиком (OUTBOX)", async () => {
    const panel = await openDraft("accountant@demo.example");

    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));

    await screen.findByText("Азамат Тестов"); // окно сначала грузится, затем заменяется готовым
    const dialog = await screen.findByRole("dialog", {
      name: "Выставить и отправить счёт клиенту?",
    });
    expect(within(dialog).getByText("Азамат Тестов")).toBeInTheDocument();
    expect(within(dialog).getByText("azamat@client.example", { exact: false })).toBeInTheDocument();
    expect(within(dialog).getByText("Почта, Кабинет")).toBeInTheDocument();
    expect(within(dialog).getByText("Демо Бухгалтеров")).toBeInTheDocument();
    expect(within(dialog).getByText("Русский")).toBeInTheDocument();
    expect(within(dialog).getByText(/PDF формируется при выставлении/)).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(findInvoice(143)?.status).toBe("draft");
    expect(sentInvoices).not.toContain(143);
  });

  it("отправлять некому: окно говорит об этом и даёт «Только выставить» — счёт выставляется без отправки", async () => {
    server.use(
      http.get("*/eds/payments/:id/send-window", ({ params }) =>
        HttpResponse.json({
          kind: "invoice",
          number: "СЧ-2026/143",
          title: "Счёт № СЧ-2026/143 на оплату",
          recipients: [],
          channels: [],
          reaches_nobody: true,
          unreachable: [],
          from_name: "Демо Бухгалтеров",
          reply_to: [],
          reply_to_company_mailbox: true,
          language: "ru",
          attachment_pdf: true,
          token: `invoice-${String(params["id"])}-nobody`,
        }),
      ),
    );
    const panel = await openDraft("accountant@demo.example");
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));

    await screen.findByText("Получателей нет: отправлять некому."); // окно сначала грузится, затем заменяется готовым
    const dialog = await screen.findByRole("dialog");
    // единственное действие — выставить: заголовок не обещает отправку
    expect(dialog).toHaveAccessibleName("Выставить счёт?");
    expect(within(dialog).queryByRole("button", { name: "Отправить" })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Только выставить" }));

    await waitFor(() => {
      expect(findInvoice(143)?.status).toBe("issued");
    });
    expect(sentInvoices).not.toContain(143);
  });

  it("отправка отказана после клика (409): карточка перечитывается, а не остаётся устаревшей", async () => {
    let reads = 0;
    server.use(
      http.get("*/eds/payments/:id", () => {
        reads += 1;
        return undefined;
      }),
      http.post("*/eds/payments/:id/issue", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: { reason: "send_window_stale" },
          },
          { status: 409 },
        ),
      ),
    );
    const panel = await openDraft("accountant@demo.example");
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));
    await screen.findByText("Азамат Тестов");
    const before = reads;
    await confirmSend();

    await waitFor(() => {
      expect(reads).toBeGreaterThan(before);
    });
  });

  it("черновика уже нет, пока окно открыто (404): окно говорит, что документ изменился", async () => {
    server.use(
      http.post("*/eds/payments/:id/issue", () =>
        HttpResponse.json(
          { code: "NOT_FOUND", message: "Счёт не найден.", source: "erp", details: {} },
          { status: 404 },
        ),
      ),
    );
    const panel = await openDraft("accountant@demo.example");
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));
    await screen.findByText("Азамат Тестов");
    await confirmSend();

    const changed = await screen.findByRole("dialog", { name: "Документ изменился" });
    fireEvent.click(within(changed).getByRole("button", { name: "Закрыть" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });

  it("директор (счета только читает): кнопки нет, черновик объяснён словами", async () => {
    const panel = await openDraft("director@demo.example");

    expect(await within(panel).findByText("Счёт ещё не выставлен")).toBeVisible();
    // кто выставляет — названы поимённо тем же механизмом, что и остальные отказы (WAY-OUT)
    expect((await within(panel).findByTestId("who-can")).textContent).toMatch(
      /^Счёт выставляют: .+\.$/,
    );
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
    await screen.findByText("Азамат Тестов");
    await confirmSend();

    const alert = await within(form).findByRole("alert");
    expect(
      within(alert)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["Юридический адрес", "Расчётный счёт и МФО"]);
    expect(within(alert).getByRole("link", { name: "Открыть «Реквизиты и бланк»" })).toBeVisible();
  });
});
