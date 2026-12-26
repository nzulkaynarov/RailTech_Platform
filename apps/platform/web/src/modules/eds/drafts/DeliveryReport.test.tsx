import { fireEvent, screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { readQuotes, writeQuotes } from "../../../mocks/fixtures/approvals";
import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { confirmSend } from "../../../test/confirmDialog";
import { server } from "../../../test/server";

// D17G-2 (гейт D1-7): после одобрения в карточке КП — отчёт «Отправка клиенту» по каналам с причиной; тот, кто отправляет
// КП (раздел «Клиенты» полный), может отправить по невыбранному каналу и повторно — по не сработавшему.
setupApprovalTests(1440);

const APPROVED = `/eds/drafts/${encodeURIComponent("КП-2026/113")}`;

describe("Отправка клиенту: отчёт по каналам", () => {
  it("менеджер видит, что ушло и что нет, и отправляет почту повторно", async () => {
    signIn("manager@demo.example");
    renderAt(APPROVED);

    const report = await screen.findByRole("list", { name: "Каналы отправки" });
    expect(within(report).getByText("Telegram-бот — не выбрано при одобрении")).toBeVisible();
    expect(within(report).getByText("Кабинет — опубликовано")).toBeVisible();
    expect(within(report).getByText("Почта — не отправлено: письмо не ушло")).toBeVisible();

    fireEvent.click(within(report).getByRole("button", { name: "Отправить повторно: Почта" }));
    await confirmSend();

    expect(
      await within(report).findByText("Почта — передано почтовому сервису, итог ещё не пришёл"),
    ).toBeVisible();
    expect(within(report).queryByRole("button", { name: /Почта/ })).toBeNull();
    expect(within(report).getByRole("button", { name: "Отправить: Telegram-бот" })).toBeVisible();
  });

  it("директор (раздел «Клиенты» полный, C1-G-4) тоже может отправить", async () => {
    signIn("director@demo.example");
    renderAt(APPROVED);
    const report = await screen.findByRole("list", { name: "Каналы отправки" });
    expect(within(report).getByText("Почта — не отправлено: письмо не ушло")).toBeVisible();
    expect(within(report).getAllByRole("button")).toHaveLength(2);
  });

  it("СЦ-8: ни один канал не донёс КП — заголовок не говорит «отправлено клиенту», у кабинета причина", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.delivery
          ? {
              ...q,
              delivery: {
                ...q.delivery,
                lines: [
                  {
                    channel: "telegram",
                    status: "skipped",
                    reason: "no_telegram",
                    can_send: false,
                  },
                  { channel: "cabinet", status: "skipped", reason: "no_cabinet", can_send: false },
                  { channel: "email", status: "failed", reason: "mail_failed", can_send: true },
                ],
              },
            }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);

    const report = await screen.findByRole("list", { name: "Каналы отправки" });
    expect(screen.getByText("КП выпущено, но клиенту не дошло ни по одному каналу.")).toBeVisible();
    expect(screen.queryByText("КП отправлено клиенту.")).toBeNull();
    expect(
      within(report).getByText(
        "Кабинет — не отправлено: клиент ещё не в кабинете — пригласите из карточки клиента",
      ),
    ).toBeVisible();
  });

  it("БЕЗ-КАНАЛА-1: у клиента только почта — недоступные Telegram и Кабинет нейтральны, красное только у настоящего сбоя", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.delivery
          ? {
              ...q,
              delivery: {
                ...q.delivery,
                lines: [
                  {
                    channel: "telegram",
                    status: "skipped",
                    reason: "no_telegram",
                    can_send: false,
                  },
                  { channel: "cabinet", status: "skipped", reason: "no_cabinet", can_send: false },
                  { channel: "email", status: "failed", reason: "mail_failed", can_send: true },
                ],
              },
            }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);

    const report = await screen.findByRole("list", { name: "Каналы отправки" });
    const rows = within(report).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    const [telegram, cabinet, email] = rows as [HTMLElement, HTMLElement, HTMLElement];
    // Telegram и Кабинет никто не пробовал: «Не пробовали» (нейтрально), не «Не выполнено»
    expect(within(telegram).getByText("Не пробовали:")).toBeInTheDocument();
    expect(within(cabinet).getByText("Не пробовали:")).toBeInTheDocument();
    expect(within(telegram).queryByText("Не выполнено:")).toBeNull();
    // почта реально не дошла — красная
    expect(within(email).getByText("Не выполнено:")).toBeInTheDocument();
  });

  it("СЦ-8: нет данных об отправке (unknown) — заголовок не утверждает «не дошло»", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.delivery
          ? {
              ...q,
              delivery: {
                ...q.delivery,
                lines: [
                  { channel: "telegram", status: "unknown", reason: null, can_send: false },
                  { channel: "cabinet", status: "skipped", reason: "no_cabinet", can_send: false },
                  { channel: "email", status: "unknown", reason: null, can_send: false },
                ],
              },
            }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);

    await screen.findByRole("list", { name: "Каналы отправки" });
    expect(screen.getByText("КП отправлено клиенту.")).toBeVisible();
    expect(screen.queryByText(/не дошло ни по одному каналу/)).toBeNull();
  });

  it("одобрение без почты у клиента: почта выключена с причиной, после одобрения — «не отправлено» с причиной и без кнопки", async () => {
    signIn("director@demo.example");
    renderAt(`/eds/drafts/${encodeURIComponent("КП-2026/117")}?panel=open&tab=approve`);

    const form = await screen.findByRole("form", { name: "Одобрение КП" });
    expect(within(form).getByRole("checkbox", { name: "Почта" })).toBeDisabled();
    expect(within(form).getByText("Недоступна: нет e-mail у контакта.")).toBeVisible();
    fireEvent.click(within(form).getByRole("button", { name: "Одобрить КП" }));
    await confirmSend();

    const report = await screen.findByRole("list", { name: "Каналы отправки" });
    expect(within(report).getByText("Telegram-бот — отправлено")).toBeVisible();
    expect(within(report).getByText("Кабинет — опубликовано")).toBeVisible();
    expect(within(report).getByText("Почта — не отправлено: нет e-mail у контакта")).toBeVisible();
    // подсказка ведёт в карточку клиента сразу к форме этого контакта (КОНТ-1)
    expect(within(report).getByRole("link", { name: "Добавить e-mail" })).toHaveAttribute(
      "href",
      "/crm/clients?partner=1003&contact=31&panel=open&tab=card",
    );
    expect(screen.getByText("КП отправлено клиенту.")).toBeVisible();
    expect(within(report).queryByRole("button")).toBeNull();
  });

  it("КП отозвали под открытым окном: окно говорит, что документ изменился", async () => {
    server.use(
      http.post("*/eds/quotes/:id/send", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: { reason: "invalid_status" },
          },
          { status: 409 },
        ),
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);
    const report = await screen.findByRole("list", { name: "Каналы отправки" });
    fireEvent.click(within(report).getByRole("button", { name: "Отправить повторно: Почта" }));
    await confirmSend();

    // по тексту, а не по имени окна: в тестах antd даёт всем окнам один id заголовка
    const said = await screen.findByText("Этим нажатием ничего не отправлено.");
    const changed = said.closest<HTMLElement>('[role="dialog"]');
    if (!changed) throw new Error("нет окна");
    expect(within(changed).getByRole("button", { name: "Открыть заново" })).toBeInTheDocument();
  });

  it("ответ не получен: не «не удалось», а «КП могло уйти» и где проверить", async () => {
    server.use(
      http.post("*/eds/quotes/:id/send", () =>
        HttpResponse.json(
          { code: "BACKEND_UNAVAILABLE", message: "x", source: "erp", details: {} },
          { status: 502 },
        ),
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);
    const report = await screen.findByRole("list", { name: "Каналы отправки" });
    fireEvent.click(within(report).getByRole("button", { name: "Отправить повторно: Почта" }));
    await confirmSend();

    expect(await screen.findByText(/^Ответ не получен, КП могло уйти\./)).toBeInTheDocument();
  });
});

describe("WAY-TAILS-1: кнопок нет — названо, кто отправляет", () => {
  const withWho = (who: { name: string }[]) => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.delivery
          ? {
              ...q,
              delivery: {
                ...q.delivery,
                can_hand_over: false,
                lines: q.delivery.lines.map((l) => ({ ...l, can_send: false })),
                send_who_can: who,
              },
            }
          : q,
      ),
    );
  };

  it("сервер назвал людей — фраза под отчётом", async () => {
    withWho([{ name: "Вера Счетова" }]);
    signIn("manager@demo.example");
    renderAt(APPROVED);
    expect(await screen.findByTestId("quote-send-who")).toHaveTextContent("Вера Счетова");
  });

  it("людей нет в ответе — фразы нет", async () => {
    withWho([]);
    signIn("manager@demo.example");
    renderAt(APPROVED);
    await screen.findByRole("list", { name: "Каналы отправки" });
    expect(screen.queryByTestId("quote-send-who")).toBeNull();
  });
});
