import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it, onTestFinished } from "vitest";

import { server } from "../../../test/server";
import { renderAt, setupPaymentTests, signIn } from "../../../test/paymentsKit";

setupPaymentTests();

const PATH = "/crm/clients?view=waiting";

async function card() {
  const list = await screen.findByRole("list", { name: "Запросы на смену реквизитов" });
  return within(list).getByRole("listitem");
}

describe("Счета и оплаты · смена реквизитов", () => {
  it("фильтр с числом, запрос показывает старые и новые реквизиты", async () => {
    signIn("accountant@demo.example");
    renderAt(PATH);

    // число вида — заявки партнёров и смена реквизитов вместе (КОНТР-1)
    expect(await screen.findByRole("tab", { name: /^Ждут решения \d+$/ })).toBeVisible();
    const row = await card();
    expect(within(row).getByText(/20208000123456789001/)).toBeVisible();
    expect(within(row).getByText(/20208000555566667777/)).toBeVisible();
    expect(within(row).getByText("На проверке")).toBeVisible();
  });

  it("подтверждение спрашивает и убирает запрос из очереди", async () => {
    signIn("accountant@demo.example");
    renderAt(PATH);
    const row = await card();

    fireEvent.click(within(row).getByRole("button", { name: "Подтвердить" }));
    const dialog = await screen.findByRole("dialog");
    // реестр рисков М1: номер для проверки звонком — из карточки компании
    expect(
      within(dialog).getByText(/позвоните по номеру из карточки компании: \+998 71 200 00 01/),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить" }));

    expect(await screen.findByText("Запросов на проверке нет")).toBeVisible();
  });

  it("свежий код второго фактора заменяет окно подтверждения, а не встаёт поверх него", async () => {
    window.localStorage.setItem("rt-pf-mock-step-up", "1");
    onTestFinished(() => {
      window.localStorage.removeItem("rt-pf-mock-step-up");
    });
    signIn("accountant@demo.example");
    renderAt(PATH);
    const row = await card();

    fireEvent.click(within(row).getByRole("button", { name: "Подтвердить" }));
    const confirm = await screen.findByRole("dialog");
    fireEvent.click(within(confirm).getByRole("button", { name: "Подтвердить" }));

    await screen.findByText("Сначала включите вход с кодом");
    // окно подтверждения скрыто: на экране одно окно, а не два друг на друге
    await waitFor(() => {
      expect(screen.getAllByRole("dialog")).toHaveLength(1);
    });
    expect(screen.getByRole("dialog")).toHaveTextContent("Сначала включите вход с кодом");
  });

  it("отклонение требует причину и показывает её", async () => {
    signIn("accountant@demo.example");
    renderAt(PATH);
    const row = await card();

    fireEvent.click(within(row).getByRole("button", { name: "Отклонить" }));
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Отклонить" });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Причина отказа"), {
      target: { value: "Нет письма банка" },
    });
    fireEvent.click(confirm);

    expect(await screen.findByText("Запросов на проверке нет")).toBeVisible();
    const filter = screen.getByLabelText("Показать запросы");
    fireEvent.click(within(filter).getByText("Все"));
    expect(await screen.findByText(/Нет письма банка/)).toBeVisible();
  });

  it("устаревший запрос нельзя подтвердить, ошибка конфликта показывается словами", async () => {
    server.use(
      http.get("*/eds/payments/bank-changes", () =>
        HttpResponse.json({
          items: [
            {
              id: "1",
              company_id: "2",
              company_name: "ООО Старый",
              company_inn: "",
              company_archived: false,
              status: "pending",
              stale: true,
              old_bank_details: "р/с 1",
              new_bank_details: "р/с 2",
              requested_by_name: "Имя",
              requested_by_email: "",
              requested_ip: null,
              created_at: "2026-11-08T10:15:00+05:00",
              decided_at: null,
              decided_by_name: null,
              reject_reason: null,
            },
          ],
          pending_count: 1,
        }),
      ),
    );
    signIn("accountant@demo.example");
    renderAt(PATH);
    const row = await card();

    expect(within(row).getByRole("button", { name: "Подтвердить" })).toBeDisabled();
    expect(within(row).getByText(/подтвердить нельзя/)).toBeVisible();
  });

  it("счёт, внесённый сотрудником со слов партнёра, помечен: как сообщил, кто и когда (ПАРТНЁР-ЗАМЕЧАНИЯ)", async () => {
    server.use(
      http.get("*/eds/payments/bank-changes", () =>
        HttpResponse.json({
          items: [
            {
              id: "2",
              company_id: "3",
              company_name: "ООО Партнёр",
              company_inn: "",
              company_phone: "",
              company_archived: false,
              status: "pending",
              stale: false,
              old_bank_details: "р/с 1",
              new_bank_details: "р/с 2",
              requested_by_name: "Снабженец Демо",
              requested_by_email: "",
              requested_ip: null,
              on_behalf: {
                source: "phone",
                person: "Ли Вэй",
                occurred_on: "2026-12-04",
                recorded_by: "Снабженец Демо",
                comment: "Звонил из бухгалтерии",
              },
              created_at: "2026-12-05T10:00:00+05:00",
              decided_at: null,
              decided_by_name: null,
              reject_reason: null,
            },
          ],
          pending_count: 1,
        }),
      ),
    );
    signIn("accountant@demo.example");
    renderAt(PATH);
    const row = await card();

    expect(within(row).getByText("Со слов партнёра")).toBeVisible();
    expect(within(row).getByText(/телефон, Ли Вэй, .*Звонил из бухгалтерии/)).toBeVisible();
  });

  it("счёт, внесённый со слов клиента, помечен «Со слов клиента»", async () => {
    server.use(
      http.get("*/eds/payments/bank-changes", () =>
        HttpResponse.json({
          items: [
            {
              id: "3",
              company_id: "4",
              company_name: "ООО Клиент",
              company_inn: "",
              company_phone: "",
              company_archived: false,
              status: "pending",
              stale: false,
              old_bank_details: "р/с 1",
              new_bank_details: "р/с 2",
              requested_by_name: "Менеджер Демо",
              requested_by_email: "",
              requested_ip: null,
              created_at: "2026-12-05T10:00:00+05:00",
              decided_at: null,
              decided_by_name: null,
              reject_reason: null,
              on_behalf: {
                source: "email",
                person: "Ш. Юсупов",
                occurred_on: "2026-12-04",
                recorded_by: "Менеджер",
                comment: "",
                party: "client",
              },
            },
          ],
          pending_count: 1,
        }),
      ),
    );
    signIn("accountant@demo.example");
    renderAt(PATH);
    const row = await card();

    expect(within(row).getByText("Со слов клиента")).toBeVisible();
    expect(within(row).queryByText("Со слов партнёра")).toBeNull();
  });

  it("без полного доступа кнопок решения нет", async () => {
    signIn("manager@demo.example");
    renderAt(PATH);
    const row = await card();

    expect(within(row).queryByRole("button", { name: "Подтвердить" })).toBeNull();
    await waitFor(() => {
      expect(within(row).queryByRole("button", { name: "Отклонить" })).toBeNull();
    });
  });
});
