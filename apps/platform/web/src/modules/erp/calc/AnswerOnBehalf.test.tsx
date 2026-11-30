import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { chooseOption, pickCompany } from "../../../test/fields";
import { server } from "../../../test/server";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";

setupCalcTests();

const NUMBER = "ЗВ-2026-097";
const PATH = `/erp/calc/${encodeURIComponent(NUMBER)}`;
const PARTNER = "ООО «Вымышленная Сталь»";

async function openJournal(note?: string): Promise<HTMLElement> {
  signIn("supply@demo.example");
  renderAt(PATH);
  expect(
    await screen.findByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
  ).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Запросить цену у партнёра" }));
  const request = await screen.findByRole("region", { name: /^Запросить цену у партнёра/ });
  await pickCompany(within(request).getByRole("combobox", { name: "Партнёр" }), "Сталь", PARTNER);
  if (note) {
    fireEvent.change(within(request).getByRole("textbox", { name: "Комментарий партнёру" }), {
      target: { value: note },
    });
  }
  const send = within(request).getByRole("button", { name: "Отправить запрос" });
  await waitFor(() => {
    expect(send).toBeEnabled();
  });
  fireEvent.click(send);
  return screen.findByRole("list", { name: "Запросы цены у партнёров" });
}

describe("Расчёт · «Внести ответ партнёра» (ПАРТНЁР-ЗА-1)", () => {
  it("цена, «нет предложения», откуда пришло: запрос отвечен, результат и источник видны в журнале", async () => {
    const sent: unknown[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.url.endsWith("/answer-on-behalf")) sent.push(await request.clone().json());
    });
    const log = await openJournal();
    fireEvent.click(
      await within(log).findByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }),
    );
    const form = await screen.findByRole("dialog", { name: `Ответ партнёра · ${PARTNER}` });
    const save = within(form).getByRole("button", { name: "Сохранить ответ" });
    // пока форма открыта, кнопки под запросом спрятаны
    expect(
      within(log).queryByRole("button", { name: /Внести ответ партнёра|Ответ получен: партнёр/ }),
    ).not.toBeInTheDocument();

    // пустая форма не сохраняется, причина названа
    fireEvent.click(save);
    expect(await within(form).findByText("Заполните хотя бы одну строку.")).toBeInTheDocument();

    fireEvent.change(within(form).getByRole("textbox", { name: "Цена за ед., строка 1" }), {
      target: { value: "12,50" },
    });
    // цена без валюты не уходит
    fireEvent.click(save);
    expect(await within(form).findByText("Выберите валюту цен.")).toBeInTheDocument();
    await chooseOption(within(form).getByRole("combobox", { name: "Валюта" }), "USD");
    await chooseOption(within(form).getByRole("combobox", { name: "Наличие" }), "Под заказ");
    fireEvent.change(within(form).getByRole("textbox", { name: "Срок, дн." }), {
      target: { value: "14" },
    });
    fireEvent.change(within(form).getByRole("textbox", { name: "Аналог" }), {
      target: { value: "Контактор КМ-40 аналог" },
    });

    // откуда пришёл ответ обязателен
    fireEvent.click(save);
    expect(await within(form).findByText("Укажите, как пришло")).toBeInTheDocument();
    await chooseOption(within(form).getByRole("combobox", { name: "Как пришло" }), "Звонок");
    fireEvent.change(within(form).getByRole("textbox", { name: "От кого" }), {
      target: { value: "Иванов И." },
    });
    fireEvent.click(save);

    expect(await screen.findByText("Ответ партнёра внесён")).toBeVisible();
    await waitFor(() => {
      expect(within(log).getByText("Ответ получен")).toBeVisible();
    });
    const result = within(log).getByRole("list", { name: "Ответ партнёра по строкам" });
    expect(within(result).getByText(/12,50\s*USD/)).toBeVisible();
    expect(within(result).getByText(/14 дн\./)).toBeVisible();
    expect(within(result).getByText(/Под заказ/)).toBeVisible();
    expect(within(result).getByText(/аналог: Контактор КМ-40 аналог/)).toBeVisible();
    expect(within(log).getByText(/Внёс Демо Снабженцев · Звонок · Иванов И\./)).toBeVisible();
    expect(
      within(log).queryByRole("button", { name: /Внести ответ партнёра/ }),
    ).not.toBeInTheDocument();
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({
      currency: "USD",
      channel: "phone",
      from_name: "Иванов И.",
      lines: [
        {
          unit_price: "12.50",
          lead_days: 14,
          availability: "to_order",
          analogue: "Контактор КМ-40 аналог",
        },
      ],
    });
  });

  it("«Нет предложения» гасит остальные поля строки и уходит без цены", async () => {
    const sent: unknown[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.url.endsWith("/answer-on-behalf")) sent.push(await request.clone().json());
    });
    const log = await openJournal();
    fireEvent.click(
      await within(log).findByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }),
    );
    const form = await screen.findByRole("dialog", { name: `Ответ партнёра · ${PARTNER}` });
    fireEvent.click(within(form).getByRole("checkbox", { name: "Нет предложения" }));
    expect(within(form).getByRole("textbox", { name: "Цена за ед., строка 1" })).toBeDisabled();
    await chooseOption(within(form).getByRole("combobox", { name: "Как пришло" }), "Бумага");
    fireEvent.change(within(form).getByRole("textbox", { name: "От кого" }), {
      target: { value: "Склад партнёра" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить ответ" }));
    await waitFor(() => {
      expect(within(log).getByText(/Нет предложения/)).toBeVisible();
    });
    expect(sent[0]).toMatchObject({ channel: "paper", lines: [{ no_offer: true }] });
    expect(sent[0]).not.toHaveProperty("currency");
  });

  it("отказ сервера (ответ уже внесён) показан словами, форма остаётся открытой", async () => {
    server.use(
      http.post("*/api/v1/erp/price-requests/:id/answer-on-behalf", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Ответ партнёра уже отмечен.",
            details: { reason: "already_answered" },
          },
          { status: 409 },
        ),
      ),
    );
    const log = await openJournal();
    fireEvent.click(
      await within(log).findByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }),
    );
    const form = await screen.findByRole("dialog", { name: `Ответ партнёра · ${PARTNER}` });
    fireEvent.click(
      within(form).getAllByRole("checkbox", { name: "Нет предложения" })[0] as HTMLElement,
    );
    await chooseOption(within(form).getByRole("combobox", { name: "Как пришло" }), "Письмо");
    fireEvent.change(within(form).getByRole("textbox", { name: "От кого" }), {
      target: { value: "Отдел продаж" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить ответ" }));
    expect(await within(form).findByText(/уже/i)).toBeInTheDocument();
    expect(form).toBeInTheDocument();
  });
});

describe("Расчёт · ответ партнёра при неотправленном письме", () => {
  it("письмо не ушло: ответ вносится, метка меняется на «Ответ получен», причина письма остаётся", async () => {
    const log = await openJournal("[mail-down]");
    expect(await screen.findByText(/Запрос цены создан. Итог письма/)).toBeVisible();
    // итог письма — «не отправлен»; кнопки ответа всё равно есть
    await waitFor(() => {
      expect(within(log).getByText("Не отправлен")).toBeVisible();
    });
    expect(within(log).getByText(/не отправлено — почта не настроена/)).toBeVisible();
    fireEvent.click(
      within(log).getByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }),
    );
    const form = await screen.findByRole("dialog", { name: `Ответ партнёра · ${PARTNER}` });
    fireEvent.click(
      within(form).getAllByRole("checkbox", { name: "Нет предложения" })[0] as HTMLElement,
    );
    await chooseOption(within(form).getByRole("combobox", { name: "Как пришло" }), "Звонок");
    fireEvent.change(within(form).getByRole("textbox", { name: "От кого" }), {
      target: { value: "Иванов И." },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить ответ" }));
    await waitFor(() => {
      expect(within(log).getByText("Ответ получен")).toBeVisible();
    });
    await waitFor(() => {
      expect(within(log).queryByText("Не отправлен")).not.toBeInTheDocument();
    });
    // ответ внесён, а письмо так и не ушло: строка со сбоем остаётся, ссылки партнёра в Кабинете нет
    expect(
      within(log).getByText(/Запрос цены партнёру: не отправлено — почта не настроена/),
    ).toBeVisible();
    expect(within(log).queryByText(/Ссылка партнёра в Кабинете/)).not.toBeInTheDocument();
  });

  it("письмо не ушло сразу: одно сообщение с причиной и подсказкой, что ответ можно внести", async () => {
    const failed = {
      id: "900",
      supplier: { id: "6", name: PARTNER },
      request: NUMBER,
      order: null,
      requested_at: new Date().toISOString(),
      requested_by: null,
      to_email: "sales@steel.example",
      subject: "Запрос цены",
      note: null,
      status: "failed",
      error: "smtp_not_configured",
      answered_at: null,
      answered_by: null,
      answer_note: null,
      answer_currency: null,
      answer_source: null,
      lines: [],
    };
    server.use(
      http.post("*/api/v1/erp/calc/:number/price-requests", () => HttpResponse.json(failed)),
      http.get("*/api/v1/erp/calc/:number/price-requests", () =>
        HttpResponse.json({ items: [failed] }),
      ),
    );
    await openJournal();
    expect(
      await screen.findByText(
        "Запрос цены партнёру: не отправлено — почта не настроена. Ответ партнёра можно внести в журнале запросов.",
      ),
    ).toBeVisible();
  });
});
