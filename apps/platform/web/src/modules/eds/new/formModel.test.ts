import { describe, expect, it } from "vitest";

import {
  EMPTY_FORM,
  type FormValues,
  consequenceKey,
  emailIn,
  fromDocument,
  kindFromParam,
  parseAmount,
  replyPrefill,
  replyRef,
  routeKind,
  todayInCompanyZone,
  toCreateBody,
  toUpdateBody,
  validate,
  validateDraft,
} from "./formModel";
import { paragraphOf } from "../../../shared/ui/BodyEditor/bodyModel";

const FILLED: FormValues = { ...EMPTY_FORM, subject: "Закупка", text: "Прошу согласовать." };

describe("formModel", () => {
  it("тип из адреса: statement -> заявление, letter -> письмо, остальное — служебная записка", () => {
    expect(kindFromParam("memo")).toBe("memo");
    expect(kindFromParam("statement")).toBe("application");
    expect(kindFromParam("report")).toBe("report");
    expect(kindFromParam("letter")).toBe("letter_out");
    expect(kindFromParam("contract")).toBe("memo");
    expect(kindFromParam(null)).toBe("memo");
  });

  it("сумма из поля: пробелы разрядов, запятая, два знака; нуль и мусор — ошибка; пусто — суммы нет", () => {
    expect(parseAmount("")).toEqual({ ok: true, value: null });
    expect(parseAmount("  ")).toEqual({ ok: true, value: null });
    expect(parseAmount("1 500 000")).toEqual({ ok: true, value: "1500000.00" });
    expect(parseAmount("1 500 000,5")).toEqual({ ok: true, value: "1500000.50" });
    expect(parseAmount("2500.75")).toEqual({ ok: true, value: "2500.75" });
    expect(parseAmount("007")).toEqual({ ok: true, value: "7.00" });
    for (const bad of ["0", "0,00", "-5", "12,345", "abc", "1e6"]) {
      expect(parseAmount(bad), bad).toEqual({ ok: false });
    }
  });

  it("обязательны тема и текст; сумма больше нуля; «нужно до» не в прошлом", () => {
    expect(validate(EMPTY_FORM, "2026-10-27")).toEqual({ subject: true, text: true });
    expect(validate({ ...FILLED, amount: "0" }, "2026-10-27")).toEqual({ amount: true });
    expect(validate({ ...FILLED, dueDate: "2026-10-26" }, "2026-10-27")).toEqual({
      due_date: true,
    });
    expect(validate({ ...FILLED, dueDate: "2026-10-27" }, "2026-10-27")).toEqual({});
    expect(
      validate(
        { ...FILLED, amount: "1 500 000", dueDate: "2026-11-05", invoiceLater: true },
        "2026-10-27",
      ),
    ).toEqual({});
  });

  it("служебка с суммой: нужен счёт партнёра — файл или отметка «придёт позже» (Б-9)", () => {
    const withAmount: FormValues = { ...FILLED, amount: "1 500 000" };
    expect(validate(withAmount, "2026-10-27")).toEqual({ invoice: true });
    expect(validate({ ...withAmount, invoiceLater: true }, "2026-10-27")).toEqual({});
    expect(
      validate(
        {
          ...withAmount,
          attachments: [{ key: "a", name: "schet.pdf", size: 1, status: "done", id: "f-1" }],
        },
        "2026-10-27",
      ),
    ).toEqual({});
    // файл ещё грузится или не загрузился — счёта нет
    expect(
      validate(
        {
          ...withAmount,
          attachments: [{ key: "a", name: "schet.pdf", size: 1, status: "error", error: "x" }],
        },
        "2026-10-27",
      ),
    ).toEqual({ invoice: true });
    // без суммы, заявление и отчёт — счёта не требуем; для черновика он не нужен
    expect(validate(FILLED, "2026-10-27")).toEqual({});
    expect(validate({ ...withAmount, kind: "application" }, "2026-10-27")).toEqual({});
    expect(validateDraft(withAmount, "2026-10-27")).toEqual({});
  });

  it("у письма обязательны адресат и тело на бланке, почта — похожая на адрес; сумма и срок не проверяются", () => {
    const letter: FormValues = {
      ...FILLED,
      kind: "letter_out",
      amount: "0",
      dueDate: "2020-01-01",
    };
    // текст письма — блоки на бланке, а не поле «Текст» записки
    expect(validate(letter, "2026-10-27")).toEqual({ recipient: true, text: true });
    const filled: FormValues = {
      ...letter,
      recipientName: "ООО «Пример»",
      body: { type: "doc", content: [paragraphOf("Сообщаем.")] },
    };
    // СУЩ-2.6: название без выбора из контрагентов — не адресат
    expect(validate(filled, "2026-10-27")).toEqual({ recipient: true });
    expect(validate({ ...filled, recipientCompanyId: "7" }, "2026-10-27")).toEqual({});
    Object.assign(filled, { recipientCompanyId: "7" });
    expect(validate({ ...filled, recipientEmail: "не адрес" }, "2026-10-27")).toEqual({
      recipient_email: true,
    });
    expect(validate({ ...filled, recipientEmail: "office@example.uz" }, "2026-10-27")).toEqual({});
  });

  it("ЕД-6: выбранный подписант уходит id, а вписанная должность — «и. о.»; без выбора — null", () => {
    const base: FormValues = { ...FILLED, kind: "letter_out", recipientName: "ГНИ" };
    const chosen = toCreateBody(
      { ...base, signerId: "3", signatoryName: "Рустам", signatoryPosition: "И. о. директора" },
      false,
    );
    expect(chosen.letter).toMatchObject({
      signer_crm_user_id: 3,
      signatory_name: "Рустам",
      signatory_position: "И. о. директора",
    });
    expect(toCreateBody(base, false).letter).toMatchObject({ signer_crm_user_id: null });
  });

  it("письмо на бланке: тело контракта, производный текст, «кому», почта, подписант; отправка адресату только с регистрацией", () => {
    const form: FormValues = {
      ...FILLED,
      kind: "letter_out",
      subject: "Ответ на требование",
      recipientName: "ГНИ Мирабадского района",
      recipientAttention: " Начальнику ГНИ ",
      recipientEmail: "gni@example.uz",
      signatoryName: "",
      inReplyTo: "ВХ-112/26",
      body: {
        type: "doc",
        content: [
          paragraphOf("Сообщаем следующее."),
          {
            type: "bulletList",
            content: [{ type: "listItem", content: [paragraphOf("декларация")] }],
          },
        ],
      },
    };
    const body = toCreateBody(form, { submit: true, send: true }, "uz");
    expect(body).toMatchObject({
      kind: "letter_out",
      in_reply_to_number: "ВХ-112/26",
      text: "Сообщаем следующее.\n\n• декларация",
      submit: true,
      send: true,
      letter: {
        recipient_attention: "Начальнику ГНИ",
        recipient_email: "gni@example.uz",
        signatory_name: null,
        signatory_position: null,
        body: {
          version: 1,
          lang: "uz",
          doc: {
            type: "doc",
            content: [
              { type: "paragraph", content: [{ type: "text", text: "Сообщаем следующее." }] },
              {
                type: "bulletList",
                content: [
                  {
                    type: "listItem",
                    content: [
                      { type: "paragraph", content: [{ type: "text", text: "декларация" }] },
                    ],
                  },
                ],
              },
            ],
          },
        },
      },
    });
    // черновик адресату не отправляется
    expect(toUpdateBody(form, { submit: false, send: true })).not.toHaveProperty("send");
  });

  it("«счёт придёт позже» уходит в запросе, пока файла счёта нет, и возвращается из документа (Б-9)", () => {
    const memo: FormValues = { ...FILLED, amount: "1 500 000", invoiceLater: true };
    expect(toCreateBody(memo, false).invoice_later).toBe(true);
    expect(toUpdateBody(memo, false).invoice_later).toBe(true);
    // приложили счёт — отметка не нужна; без суммы и у письма её нет
    const withFile: FormValues = {
      ...memo,
      attachments: [{ key: "a", name: "schet.pdf", size: 1, status: "done", id: "f-1" }],
    };
    expect(toCreateBody(withFile, false).invoice_later).toBe(false);
    expect(toCreateBody({ ...memo, amount: "" }, false).invoice_later).toBe(false);
  });

  it("тело запроса: деньги строкой с двумя знаками, пустое — null, письмо несёт адресата и не несёт сумму", () => {
    const form: FormValues = {
      ...FILLED,
      subject: "  Закупка  ",
      amount: "1 500 000",
      dueDate: "2026-11-05",
      deal: { erp_deal_id: 904, label: "ЗВ-2026-104" },
      attachments: [
        { key: "a", name: "a.pdf", size: 1, status: "done", id: "f-1" },
        { key: "b", name: "b.pdf", size: 1, status: "uploading" },
        { key: "c", name: "c.pdf", size: 1, status: "error", error: "x" },
      ],
    };
    expect(toCreateBody(form, true)).toEqual({
      kind: "memo",
      subject: "Закупка",
      text: "Прошу согласовать.",
      amount: { amount: "1500000.00", currency: "UZS" },
      due_date: "2026-11-05",
      invoice_later: false,
      file_ids: ["f-1"],
      erp_deal_id: 904,
      approvers: [],
      watchers: [],
      submit: true,
    });
    // пункт 1.6: согласующие и получатели копии уходят при отправке числами, по порядку выбора
    expect(toCreateBody({ ...form, approvers: ["11", "7"], watchers: ["9"] }, true)).toMatchObject({
      approvers: ["11", "7"],
      watchers: ["9"],
    });
    expect(toUpdateBody(FILLED, false)).toEqual({
      subject: "Закупка",
      text: "Прошу согласовать.",
      amount: null,
      due_date: null,
      invoice_later: false,
      file_ids: [],
      erp_deal_id: null,
      submit: false,
    });
    const letter = toCreateBody(
      {
        ...FILLED,
        kind: "letter_out",
        amount: "500",
        recipientName: " ООО «Пример» ",
        recipientInn: "",
        recipientCompanyId: "7",
        recipientContactId: "41",
      },
      true,
    );
    // адресат — ссылкой (СУЩ-2.6): название и ИНН возьмёт BFF из карточки компании
    expect(letter).toMatchObject({
      kind: "letter_out",
      amount: null,
      due_date: null,
      recipient: { company_id: "7", contact_id: "41" },
    });
  });

  it("маршрут и «Что произойдёт»: с суммой записка идёт ещё и бухгалтеру; у заявления и отчёта сумма маршрут не меняет", () => {
    expect(routeKind(FILLED)).toBe("plain");
    expect(consequenceKey(FILLED)).toBe("memo");
    expect(routeKind({ ...FILLED, amount: "100" })).toBe("withAmount");
    expect(consequenceKey({ ...FILLED, amount: "100" })).toBe("memoAmount");
    expect(routeKind({ ...FILLED, kind: "application", amount: "100" })).toBe("plain");
    expect(consequenceKey({ ...FILLED, kind: "report" })).toBe("report");
    expect(routeKind({ ...FILLED, kind: "letter_out" })).toBe("letter");
    expect(consequenceKey({ ...FILLED, kind: "letter_out" })).toBe("letter");
  });

  it("сегодня — по часовому поясу компании: в 23:30 UTC в Ташкенте уже следующий день", () => {
    expect(todayInCompanyZone(new Date("2026-10-27T23:30:00Z"))).toBe("2026-10-28");
    expect(todayInCompanyZone(new Date("2026-10-27T10:00:00Z"))).toBe("2026-10-27");
  });

  it("черновик -> форма: сумма без «.00», вложения закреплены, связь с проектом подписана номером", () => {
    const values = fromDocument({
      id: "d-1",
      content_mark: "0".repeat(64),
      kind: "memo",
      number: "СЗ-2026/033",
      status: "draft",
      version: 1,
      subject: "Ремонт",
      text: "Нужно заменить компрессор.",
      author: { crm_user_id: 1, full_name: "Демо Менеджеров" },
      addressee: null,
      amount: { amount: "1200000.00", currency: "UZS" },
      due_date: "2026-11-05",
      invoice_later: true,
      files: [{ id: "f-1", name: "schet.pdf", content_type: "application/pdf", size: 10 }],
      deal: { erp_deal_id: 904, number: "ЗВ-2026-104" },
      recipient: null,
      route: [],
      decisions: [],
      can_edit: true,
      created_at: "2026-10-27T07:45:00Z",
      updated_at: "2026-10-27T07:45:00Z",
    });
    expect(values.amount).toBe("1200000");
    expect(values.dueDate).toBe("2026-11-05");
    expect(values.invoiceLater).toBe(true);
    expect(values.deal).toEqual({
      erp_deal_id: 904,
      label: "ЗВ-2026-104",
      number: "ЗВ-2026-104",
    });
    expect(values.attachments).toEqual([
      { key: "f-1", name: "schet.pdf", size: 10, status: "done", id: "f-1", existing: true },
    ]);
  });
});

describe("ответ на входящее: заготовка формы (EDS-REPLY-1)", () => {
  it("почта — только та, что есть в контакте письма; имя без почты не подставляется как адрес", () => {
    expect(emailIn("Алия Демо <aliya@client.example>")).toBe("aliya@client.example");
    expect(emailIn("zakaz@client-demo.example, +998 90 000 00 00")).toBe(
      "zakaz@client-demo.example",
    );
    expect(emailIn("Алия Демо")).toBe("");
    expect(emailIn(null)).toBe("");
  });

  it("корреспондент, ИНН, почта и тема из письма; чего нет в письме — пусто", () => {
    const filled = replyPrefill(
      {
        subject: "Запрос коммерческого предложения",
        sender: {
          name: "ООО «Демо-Трейд»",
          inn: "300123456",
          contact: "a@demo-trade.example",
          company_id: "7",
          contact_id: "41",
        },
      },
      "На ВХ-104/26 от 24.10.2026",
    );
    expect(filled).toEqual({
      subject: "На ВХ-104/26 от 24.10.2026: Запрос коммерческого предложения",
      recipientName: "ООО «Демо-Трейд»",
      recipientInn: "300123456",
      recipientEmail: "a@demo-trade.example",
      // СУЩ-2.6: отправитель, связанный при регистрации, — сразу адресат ответа
      recipientCompanyId: "7",
      recipientContactId: "41",
    });
    const bare = replyPrefill(
      {
        subject: "Т",
        sender: { name: null, inn: null, contact: null, company_id: null, contact_id: null },
      },
      "На ВХ-1/26 от 01.01.2026",
    );
    expect(bare.recipientName).toBe("");
    expect(bare.recipientInn).toBe("");
    expect(bare.recipientEmail).toBe("");
    expect(bare.recipientCompanyId).toBe("");
    expect(
      replyPrefill({ subject: "я".repeat(400), sender: bare as never }, "На ВХ").subject,
    ).toHaveLength(300);
  });

  it("СЦ-11: ответ ссылается на номер и дату отправителя, а наш ВХ — только если своего номера у него нет", () => {
    const texts = {
      theirs: (number: string, date: string | null) =>
        date ? `На № ${number} от ${date}` : `На № ${number}`,
      ours: "На IN-002/26 от 19.11.2026",
    };
    expect(replyRef({ sender_ref: { number: "01-12/345", date: "2026-11-10" } }, texts)).toBe(
      "На № 01-12/345 от 2026-11-10",
    );
    expect(replyRef({ sender_ref: { number: " 01-12/345 ", date: null } }, texts)).toBe(
      "На № 01-12/345",
    );
    expect(replyRef({ sender_ref: { number: null, date: "2026-11-10" } }, texts)).toBe(
      "На IN-002/26 от 19.11.2026",
    );
  });
});
