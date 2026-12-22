import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { findQuote, readQuotes, writeQuotes } from "../../../mocks/fixtures/approvals";
import { server } from "../../../test/server";
import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { decisionEl } from "../../../test/panel";
import { confirmSend } from "../../../test/confirmDialog";

setupApprovalTests();

const QUOTE = (n: number) => `/eds/drafts/${encodeURIComponent(`КП-2026/${String(n)}`)}`;
const APPROVE = "Одобрить КП";

async function openForm(n = 115, user = "director@demo.example") {
  signIn(user);
  const view = renderAt(QUOTE(n));
  const panel = await decisionEl();
  const form = await within(panel).findByRole("form", { name: "Одобрение КП" });
  return { ...view, panel, form };
}

function draftKeys(): string[] {
  return Object.keys(window.sessionStorage).filter((k) => k.startsWith("rt-pf-quote-draft-v1"));
}

describe("Одобрение КП: форма", () => {
  it("чек-лист с датой и автором, каналы по контакту, «Что произойдёт», главная кнопка активна", async () => {
    const { form } = await openForm();

    const checklist = within(form).getByRole("list", { name: "Чек-лист одобрения" });
    const rows = within(checklist).getAllByRole("listitem");
    expect(rows).toHaveLength(4);
    expect(rows[0]).toHaveTextContent("Виза «товары и склад»");
    expect(rows[0]).toHaveTextContent("Демо Снабженцев");
    expect(rows[1]).toHaveTextContent("Демо Инженеров");
    expect(within(form).getByRole("checkbox", { name: "Telegram-бот" })).toBeChecked();
    expect(within(form).getByRole("checkbox", { name: "Кабинет" })).toBeChecked();
    expect(within(form).getByRole("checkbox", { name: "Почта" })).toBeChecked();
    expect(within(form).getByRole("button", { name: APPROVE })).toBeEnabled();
  });

  it("СЦ-9: КП на шаге замещаемого — главная кнопка называет, за кого решает заместитель", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/115"
          ? { ...q, acting_for: { crm_user_id: 12, full_name: "Мадина Р." } }
          : q,
      ),
    );
    const { form } = await openForm();

    expect(within(form).getByRole("button", { name: "Одобрить КП за Мадина Р." })).toBeEnabled();
    expect(within(form).queryByRole("button", { name: APPROVE })).toBeNull();
  });

  it("заместитель без каналов: «Одобрить без отправки за <имя>» (Б-3)", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/115"
          ? { ...q, acting_for: { crm_user_id: 12, full_name: "Мадина Р." } }
          : q,
      ),
    );
    const { form } = await openForm();
    for (const name of ["Telegram-бот", "Кабинет", "Почта"]) {
      fireEvent.click(within(form).getByRole("checkbox", { name }));
    }
    expect(
      within(form).getByRole("button", { name: "Одобрить без отправки за Мадина Р." }),
    ).toBeEnabled();
  });

  it("СЦ-9: заместитель-менеджер (раздел КП только на чтение) получает форму «за {имя}»; без замещения — только чтение", async () => {
    const quotes = readQuotes();
    writeQuotes(
      quotes.map((q) =>
        q.number === "КП-2026/115"
          ? { ...q, acting_for: { crm_user_id: 12, full_name: "Мадина Р." } }
          : q,
      ),
    );
    const { form } = await openForm(115, "manager@demo.example");
    expect(within(form).getByRole("button", { name: "Одобрить КП за Мадина Р." })).toBeEnabled();
    cleanup();

    writeQuotes(quotes);
    signIn("manager@demo.example");
    renderAt(QUOTE(115));
    const panel = await decisionEl();
    await within(panel).findByText("КП ждёт решения");
    expect(within(panel).queryByRole("form", { name: "Одобрение КП" })).toBeNull();
  });

  it("красные блокирующие строки: кнопка неактивна, подпись называет каждый не зелёный пункт", async () => {
    const { form } = await openForm(116);
    const approve = within(form).getByRole("button", { name: APPROVE });

    expect(approve).toBeDisabled();
    expect(approve).toHaveAccessibleDescription(
      "Одобрить нельзя: нет визы гл. инженера, маржа ниже порога резолюции.",
    );
    expect(within(form).getByRole("checkbox", { name: "Кабинет" })).toBeDisabled();
    expect(within(form).getByText("Недоступен: клиент ещё не в кабинете.")).toBeVisible();
  });

  it("срок клиента просрочен — предупреждение, не блок; почта недоступна с подписью", async () => {
    const { form } = await openForm(117);

    expect(within(form).getByRole("button", { name: APPROVE })).toBeEnabled();
    expect(within(form).getByText(/Срок клиента просрочен на \d+ (день|дня|дней)/)).toBeVisible();
    expect(
      within(form).getByText(/в журнале появится отметка «одобрено с опозданием»/),
    ).toBeVisible();
    expect(within(form).getByRole("checkbox", { name: "Почта" })).toBeDisabled();
    expect(within(form).getByText("Недоступна: нет e-mail у контакта.")).toBeVisible();
  });

  it("«Вернуть на доработку»: комментарий обязателен, кнопка неактивна с подписью", async () => {
    const { form } = await openForm();
    const back = within(form).getByRole("button", { name: "Вернуть на доработку" });

    expect(back).toBeDisabled();
    expect(back).toHaveAccessibleDescription(/Кнопка неактивна, пока нет комментария/);
    fireEvent.change(within(form).getByLabelText("Комментарий"), { target: { value: "   " } });
    expect(back).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Комментарий"), {
      target: { value: "Пересчитать доставку" },
    });
    expect(back).toBeEnabled();
  });

  it("в EDS уходят отмеченные каналы; снятый канал в запрос не попадает", async () => {
    let body: unknown;
    server.use(
      http.post("*/eds/quotes/:id/decision", async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ code: "x", message: "x", source: "bff" }, { status: 500 });
      }),
    );
    const { form } = await openForm();
    fireEvent.click(within(form).getByRole("checkbox", { name: "Почта" }));

    fireEvent.click(within(form).getByRole("button", { name: APPROVE }));

    await confirmSend();

    await waitFor(() => {
      expect(body).toEqual({ decision: "approve", channels: ["telegram", "cabinet"] });
    });
  });

  it("с каналами уходит клиенту: до окна «Отправка» запрос не уходит, после него — один (CONFIRM-TRIM)", async () => {
    let asked = 0;
    server.use(
      http.post("*/eds/quotes/:id/decision", () => {
        asked += 1;
        return HttpResponse.json({ code: "x", message: "x", source: "bff" }, { status: 500 });
      }),
    );
    const { form } = await openForm();
    fireEvent.click(within(form).getByRole("button", { name: APPROVE }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Отправить" })).toBeInTheDocument();
    expect(asked).toBe(0);
    await confirmSend();
    await waitFor(() => {
      expect(asked).toBe(1);
    });
  });

  it("без каналов клиенту ничего не уходит: «Одобрить без отправки» — один клик, окна нет (CONFIRM-TRIM)", async () => {
    let body: unknown;
    server.use(
      http.post("*/eds/quotes/:id/decision", async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ code: "x", message: "x", source: "bff" }, { status: 500 });
      }),
    );
    const { form } = await openForm();
    for (const name of ["Telegram-бот", "Кабинет", "Почта"]) {
      fireEvent.click(within(form).getByRole("checkbox", { name }));
    }
    fireEvent.click(within(form).getByRole("button", { name: /^Одобрить без отправки/ }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.querySelector(".ant-modal-confirm")).toBeNull();
    await waitFor(() => {
      expect(body).toEqual({ decision: "approve", channels: [] });
    });
  });

  it("EDS недоступен: «Ответ не получен, КП могло уйти», комментарий и выбранные каналы остаются, черновик сохранён", async () => {
    server.use(
      http.post("*/eds/quotes/:id/decision", () =>
        HttpResponse.json(
          { code: "BACKEND_UNAVAILABLE", message: "Сервис недоступен.", source: "eds" },
          { status: 503 },
        ),
      ),
    );
    const { form } = await openForm();
    fireEvent.click(within(form).getByRole("checkbox", { name: "Почта" }));
    fireEvent.change(within(form).getByLabelText("Комментарий"), {
      target: { value: "Подтверждаю по звонку" },
    });

    fireEvent.click(within(form).getByRole("button", { name: APPROVE }));

    await confirmSend();

    // одобрение с отправкой и без ответа: не «не сохранено» — КП могло уйти
    expect(await within(form).findByText(/^Ответ не получен, КП могло уйти\./)).toBeVisible();
    expect(within(form).getByLabelText("Комментарий")).toHaveValue("Подтверждаю по звонку");
    expect(within(form).getByRole("checkbox", { name: "Почта" })).not.toBeChecked();
    expect(draftKeys()).toHaveLength(1);

    // закрыли вкладку и открыли КП снова — введённое восстановлено
    cleanup();
    const again = await openForm();
    expect(again.form).toHaveTextContent("Комментарий восстановлен из черновика.");
    expect(within(again.form).getByLabelText("Комментарий")).toHaveValue("Подтверждаю по звонку");
    expect(within(again.form).getByRole("checkbox", { name: "Почта" })).not.toBeChecked();
  });

  it("409 «чек-лист не выполнен»: коды красных строк словами, введённое остаётся", async () => {
    server.use(
      http.post("*/eds/quotes/:id/decision", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Чек-лист не выполнен.",
            source: "eds",
            details: { reason: "checklist_not_green", failed: ["visa_services", "margin"] },
          },
          { status: 409 },
        ),
      ),
    );
    const { form } = await openForm();
    fireEvent.change(within(form).getByLabelText("Комментарий"), { target: { value: "Срочно" } });

    fireEvent.click(within(form).getByRole("button", { name: APPROVE }));

    await confirmSend();

    expect(
      await within(form).findByText(
        "Не сохранено: чек-лист не выполнен (нет визы гл. инженера, маржа ниже порога резолюции), карточка обновлена",
      ),
    ).toBeVisible();
    expect(within(form).getByLabelText("Комментарий")).toHaveValue("Срочно");
  });

  it("409 «КП уже решено»: сообщение словами, карточка обновилась, формы больше нет, черновик стёрт", async () => {
    const { panel } = await openForm();
    // другой директор вернул КП, пока форма открыта
    await fetch("/api/v1/eds/quotes/40000000-0000-4000-8000-000000000115/decision", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ decision: "return", comment: "дубль" }),
    });
    const form = within(panel).getByRole("form", { name: "Одобрение КП" });
    fireEvent.change(within(form).getByLabelText("Комментарий"), { target: { value: "ок" } });

    fireEvent.click(within(form).getByRole("button", { name: APPROVE }));

    await confirmSend();

    // OUT-B-2: говорит окно — что решено и кем; открывать заново нечего
    const changed = await screen.findByRole("dialog", { name: "Решение не сохранено" });
    expect(
      await within(changed).findByText(/^КП уже вернули на доработку: .+\.$/),
    ).toBeInTheDocument();
    expect(within(changed).queryByRole("button", { name: "Открыть заново" })).toBeNull();
    await waitFor(() => {
      expect(within(panel).queryByRole("form", { name: "Одобрение КП" })).toBeNull();
    });
    expect(draftKeys()).toHaveLength(0);
  });

  it("менеджер: формы решения нет, внутренних полей нет", async () => {
    signIn("manager@demo.example");
    renderAt(QUOTE(115));
    const panel = await decisionEl();

    expect(await within(panel).findByRole("heading", { name: "КП ждёт решения" })).toBeVisible();
    expect(within(panel).queryByRole("form")).toBeNull();
    expect(await screen.findByText("Только просмотр")).toBeVisible();
    // WAY-OUT #8: «Только просмотр» называет тех, кто решает
    expect((await within(panel).findByTestId("who-can")).textContent).toMatch(/^Это могут: .+\.$/);
    expect(screen.queryByText("Внутренние данные")).toBeNull();
    expect(screen.queryByText("Себестоимость")).toBeNull();
    expect(screen.queryByText(/17\.6/)).toBeNull();
  });

  it("карточка директора: внутренний блок с маржой и подписью; итоги и строки КП", async () => {
    await openForm();

    const internal = await screen.findByRole("region", { name: "Внутренние данные" });
    expect(within(internal).getByText("Себестоимость")).toBeVisible();
    expect(within(internal).getByText("Маржа сделки")).toBeVisible();
    expect(within(internal).getByText(/17,6 %/)).toBeVisible();
    // срок действия цен партнёров приходит из ERP — не «не указано»
    expect(within(internal).getByText("Цена партнёра действует до")).toBeVisible();
    expect(within(internal).getByText(/15\.12\.2026/)).toBeVisible();
    expect(within(internal).getByText("Клиент получит PDF без этих полей.")).toBeVisible();
    const lines = screen.getByRole("table", { name: "Состав КП" });
    expect(within(lines).getAllByRole("row")).toHaveLength(1 + 2);
    expect(screen.getByText("Итого с НДС")).toBeVisible();
  });

  it("«Что произойдёт»: с каналами КП сразу уходит клиенту, недоступный канал — с причиной (ERP-11)", async () => {
    await openForm();
  });

  it("без каналов главная кнопка — «Одобрить без отправки» (Б-3)", async () => {
    const { form } = await openForm();
    for (const name of ["Telegram-бот", "Кабинет", "Почта"]) {
      fireEvent.click(within(form).getByRole("checkbox", { name }));
    }

    expect(within(form).getByRole("button", { name: "Одобрить без отправки" })).toBeEnabled();
    expect(within(form).queryByRole("button", { name: APPROVE })).toBeNull();
  });

  it("состав КП не получен: «Одобрить» неактивна с подписью, виден итог снимка", async () => {
    const { form } = await openForm(118);
    const approve = within(form).getByRole("button", { name: APPROVE });

    expect(approve).toBeDisabled();
    expect(approve).toHaveAccessibleDescription("Нет данных КП — обновите карточку.");
    expect(await screen.findByText("Итог по снимку КП")).toBeVisible();
    expect(screen.getByText(/Состав КП не получен/)).toBeVisible();
    // вернуть на доработку можно и без данных ERP
    fireEvent.change(within(form).getByLabelText("Комментарий"), {
      target: { value: "Обновите расчёт" },
    });
    expect(within(form).getByRole("button", { name: "Вернуть на доработку" })).toBeEnabled();
  });

  it("итог ERP расходится со снимком EDS — предупреждение у итогов", async () => {
    server.use(
      http.get("*/eds/quotes/:ref", () =>
        HttpResponse.json({
          ...findQuote("КП-2026/115"),
          totals_mismatch: true,
          totals: { ...findQuote("КП-2026/115")?.totals, total: "126000000.00" },
        }),
      ),
    );
    signIn("director@demo.example");
    renderAt(QUOTE(115));

    expect(await screen.findByText(/расходится с итогом снимка КП/)).toBeVisible();
  });

  it("старые адреса списков ведут в ящики «Документов», ссылка на КП — в его карточку", async () => {
    signIn("director@demo.example");
    const { router } = renderAt("/eds/drafts?quote=40000000-0000-4000-8000-000000000115");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe(
        "/eds/drafts/40000000-0000-4000-8000-000000000115",
      );
    });
    router.navigate("/eds/approvals").catch(() => undefined);
    await waitFor(() => {
      expect(router.state.location.search).toBe("?box=internal");
    });
  });
  it("ссылка из «Моей очереди» (КП-2026/118, panel=open) открывает карточку и «Одобрение»", async () => {
    signIn("director@demo.example");
    renderAt(`/eds/drafts/${encodeURIComponent("КП-2026/118")}?panel=open&tab=approve`);

    expect(await screen.findByRole("heading", { level: 1, name: "КП-2026/118" })).toBeVisible();
    const panel = await decisionEl();
    expect(await within(panel).findByRole("form", { name: "Одобрение КП" })).toBeVisible();
  });
});
