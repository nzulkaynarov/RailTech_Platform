import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { failImapMock, resetImapMock } from "../../../mocks/inboundMail";
import { openCard, signIn, setupIntegrationsTests } from "./testkit";

setupIntegrationsTests();
beforeEach(() => {
  resetImapMock();
});

/** Почта — своя страница Настроек «Каналы связи · Почта» (SET-IA), а не боковое окно «Подключений». */
async function mailPanel(email = "admin@demo.example"): Promise<HTMLElement> {
  signIn(email);
  const main = await openCard("mail");
  await screen.findByRole("heading", { name: "Приём: общий ящик (IMAP)" });
  return main;
}

describe("карточка «Почта» · приём (W18A-P2)", () => {
  it("админ видит ящик, пароль приложения — только маской; «Проверить приём» — итог словами", async () => {
    const side = await mailPanel();
    expect(await within(side).findByText("imap.mail.example:993")).toBeVisible();
    expect(within(side).getByText("•••• x7Qa")).toBeVisible();
    expect(within(side).getByText("Включён — по кнопке «Подсказать»")).toBeVisible();
    fireEvent.click(within(side).getByRole("button", { name: "Проверить приём" }));
    expect(await within(side).findByText("Ящик открывается: писем в папке — 128")).toBeVisible();
  });

  it("форма приёма: пароль приложения и выключатель помощника, без «Что произойдёт» (сохранение настройки)", async () => {
    const side = await mailPanel();
    fireEvent.click(await within(side).findByRole("button", { name: "Настроить приём" }));
    const form = within(side).getByRole("form", { name: "Приём почты" });
    expect(within(form).getByLabelText("Пароль приложения")).toHaveAttribute("type", "password");
    expect(within(side).getByText(/на сервере они не меняются/)).toBeVisible();
    expect(within(form).queryByRole("group", { name: "Что произойдёт" })).toBeNull();
    expect(within(form).getByRole("checkbox", { name: /Помощник канцелярии/ })).toBeChecked();
  });

  it("правило «адресовано лично»: включено по умолчанию, пометку можно сменить и сохранить", async () => {
    const side = await mailPanel();
    expect(
      await within(side).findByText("Сразу сотруднику — пометка «Адресовано лично»"),
    ).toBeVisible();
    fireEvent.click(await within(side).findByRole("button", { name: "Настроить приём" }));
    const form = within(side).getByRole("form", { name: "Приём почты" });
    const rule = within(form).getByRole("checkbox", { name: /Письмо сотруднику в «Кому»/ });
    expect(rule).toBeChecked();
    const label = within(form).getByLabelText("Пометка у такого письма");
    expect(label).toHaveValue("Адресовано лично");
    fireEvent.change(label, { target: { value: "Лично вам" } });
    fireEvent.change(within(form).getByLabelText("Ваш пароль администратора"), {
      target: { value: "admin-pass" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить настройки" }));
    expect(await within(side).findByText("Сразу сотруднику — пометка «Лично вам»")).toBeVisible();

    fireEvent.click(await within(side).findByRole("button", { name: "Настроить приём" }));
    const again = within(side).getByRole("form", { name: "Приём почты" });
    fireEvent.click(within(again).getByRole("checkbox", { name: /Письмо сотруднику в «Кому»/ }));
    expect(within(again).queryByLabelText("Пометка у такого письма")).toBeNull();
  });

  it("доверенные серверы почты: хост не провайдера — никому; хост Яндекса — серверы Яндекса; свой список заменяет вывод", async () => {
    const side = await mailPanel();
    // демо-хост imap.mail.example — не известный провайдер: никому не верим
    expect(
      await within(side).findByText(/Нет — хост IMAP не у известного провайдера/),
    ).toBeVisible();
    fireEvent.click(await within(side).findByRole("button", { name: "Настроить приём" }));
    const form = within(side).getByRole("form", { name: "Приём почты" });
    const password = within(form).getByLabelText("Ваш пароль администратора");
    fireEvent.change(password, { target: { value: "admin-pass" } });
    fireEvent.change(within(form).getByLabelText("Сервер IMAP"), {
      target: { value: "imap.yandex.ru" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить настройки" }));
    expect(await within(side).findByText("По хосту IMAP: yandex.ru, yandex.net")).toBeVisible();

    fireEvent.click(await within(side).findByRole("button", { name: "Настроить приём" }));
    const again = within(side).getByRole("form", { name: "Приём почты" });
    fireEvent.change(within(again).getByLabelText("Доверенные серверы почты"), {
      target: { value: "mx.corp-demo.example\nyandex.ru" },
    });
    fireEvent.change(within(again).getByLabelText("Ваш пароль администратора"), {
      target: { value: "admin-pass" },
    });
    fireEvent.click(within(again).getByRole("button", { name: "Сохранить настройки" }));
    expect(
      await within(side).findByText("Заданы вручную: mx.corp-demo.example, yandex.ru"),
    ).toBeVisible();
  });

  it("«Найти папки» подсказывает «Спам» по флагу сервера; сохранение — с папками", async () => {
    const side = await mailPanel();
    fireEvent.click(await within(side).findByRole("button", { name: "Настроить приём" }));
    const form = within(side).getByRole("form", { name: "Приём почты" });
    fireEvent.click(within(form).getByRole("button", { name: "Найти папки" }));
    expect(await within(form).findByText("Найдено папок: 4")).toBeVisible();
    const spam = within(form).getByLabelText("Папка «Спам»");
    await waitFor(() => {
      expect(spam.closest(".ant-select")).toHaveTextContent("Spam");
    });
    fireEvent.change(within(form).getByLabelText("Ваш пароль администратора"), {
      target: { value: "admin-pass" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить настройки" }));
    expect(await within(side).findByText("INBOX, Spam (спам)")).toBeVisible();
  });

  it("«Загрузить письма за период»: ход и итог «загружено N»", async () => {
    const side = await mailPanel();
    // на странице «Почта» есть и другие кнопки «Загрузить» — берём ту, что в блоке «Загрузить письма за период»
    const block = within(side).getByRole("region", { name: "Загрузить письма за период" });
    fireEvent.click(await within(block).findByRole("button", { name: "Загрузить" }));
    expect(
      await within(side).findByText(/Загружено новых писем: 2 из 3/, {}, { timeout: 15000 }),
    ).toBeVisible();
    expect(within(side).getByText(/Повторная загрузка безопасна/)).toBeVisible();
  }, 20000);
});

describe("STAND28 F5: «Состояние» приходит с сервера и не говорит «Подключён» при сбое", () => {
  it("сервер: сбой сети в пределах порога — «Подключён» и время удачного опроса, без «Сбой»", async () => {
    failImapMock("ok", "unavailable", 4);
    const side = await mailPanel();
    expect(await within(side).findByText("Подключён")).toBeVisible();
    expect(within(side).getByText(/^Удачно, /)).toBeVisible();
    expect(within(side).queryByText(/Сбой/)).toBeNull();
  });

  it("сервер: порог CRM шире 15 минут — 20 минут сбоя ещё «Подключён» (клиент порог не считает)", async () => {
    failImapMock("ok", "unavailable", 20);
    const side = await mailPanel();
    expect(await within(side).findByText("Подключён")).toBeVisible();
    expect(within(side).queryByText("Не отвечает")).toBeNull();
  });

  it("сервер: сбой за порогом — «Не отвечает» и «Сбой», «Подключён» нет", async () => {
    failImapMock("fail", "unavailable", 20);
    const side = await mailPanel();
    expect(await within(side).findByText("Не отвечает")).toBeVisible();
    expect(within(side).getByText(/^Сбой: /)).toBeVisible();
    expect(within(side).queryByText("Подключён")).toBeNull();
    // the reason is said once, in «Последний опрос», not repeated in a banner under the list
    const said = within(side)
      .getByText(/^Сбой: /)
      .textContent.replace("Сбой: ", "");
    expect(within(side).getAllByText((text) => text.includes(said))).toHaveLength(1);
  });

  it("сервер: неверный пароль — «Не отвечает» сразу", async () => {
    failImapMock("fail", "auth_failed", 1);
    const side = await mailPanel();
    expect(await within(side).findByText("Не отвечает")).toBeVisible();
    expect(within(side).queryByText("Подключён")).toBeNull();
  });

  it("сервер: опрос давно не шёл, сбоя нет (воркер стоит) — «Давно не опрашивался», не «Подключён»", async () => {
    failImapMock("warn", null, 12, 12);
    const side = await mailPanel();
    expect(await within(side).findByText("Давно не опрашивался")).toBeVisible();
    expect(within(side).queryByText("Подключён")).toBeNull();
    expect(within(side).queryByText(/Сбой/)).toBeNull();
  });
});
