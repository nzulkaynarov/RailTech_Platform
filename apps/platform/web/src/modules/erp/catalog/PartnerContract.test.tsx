import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  findModal,
  modalClosed,
  renderAt,
  setupCatalogTests,
  signIn,
} from "../../../test/catalogKit";
import { chooseOption } from "../../../test/fields";
import { clickRowAction } from "./rowActionTest";

setupCatalogTests();

// ПД-1: договор партнёра без тупика — подготовка (шаблон или свой файл), решение «Право», что мешает отправить.

async function openApplications(email: string) {
  signIn(email);
  const view = renderAt("/crm/clients?view=waiting");
  expect(await screen.findByRole("heading", { level: 1, name: "Контрагенты" })).toBeVisible();
  // очередь «Ждут решения» открывается на ждущих; решённые заявки — под «Все заявки»
  fireEvent.click(await screen.findByRole("radio", { name: "Все заявки" }));
  expect(await screen.findByText("Nanjing Jichuang Co.")).toBeVisible();
  return view;
}

function rowOf(name: string): HTMLElement {
  const row = screen.getByText(name).closest("tr");
  if (!row) throw new Error(`Row ${name} not found`);
  return row;
}

describe("Договор кандидата в партнёры (ПД-1)", () => {
  it("заявка без договора называет, чего не хватает, и даёт ссылку на библиотеку шаблонов", async () => {
    await openApplications("supply@demo.example");
    const row = rowOf("Nanjing Jichuang Co.");

    expect(within(row).getByText(/Договор не подготовлен/)).toBeVisible();
    expect(within(row).getByRole("link", { name: "Шаблоны договоров" })).toHaveAttribute(
      "href",
      "/eds/contract-templates",
    );
    // отправлять нечего: кнопки «Отправить договор» у такой заявки нет
    expect(within(row).queryByRole("button", { name: "Отправить договор" })).toBeNull();
    expect(within(row).getByRole("button", { name: "Подготовить договор" })).toBeVisible();
  });

  it("договор по умолчанию из настроек готовится без согласования и открывает отправку", async () => {
    await openApplications("supply@demo.example");
    fireEvent.click(
      within(rowOf("Nanjing Jichuang Co.")).getByRole("button", { name: "Подготовить договор" }),
    );
    const modal = await findModal(/Договор для кандидата: Nanjing Jichuang Co\./);

    // шаблон по умолчанию выбран, язык — язык кандидата (английский: у шаблона есть такой текст)
    expect(await within(modal).findByText(/Договор с партнёром · ред\. 2/)).toBeVisible();
    expect(within(modal).getByText(/Согласование не нужно/)).toBeVisible();
    fireEvent.click(within(modal).getByRole("button", { name: "Подготовить договор" }));
    await modalClosed(/Договор для кандидата/);

    const row = rowOf("Nanjing Jichuang Co.");
    expect(await within(row).findByText("Готов к отправке")).toBeVisible();
    expect(within(row).getByRole("button", { name: "Отправить договор" })).toBeVisible();
  });

  it("свой файл или отступление уходят на решение «Право» и блокируют отправку", async () => {
    await openApplications("supply@demo.example");
    fireEvent.click(
      within(rowOf("Nanjing Jichuang Co.")).getByRole("button", { name: "Подготовить договор" }),
    );
    const modal = await findModal(/Договор для кандидата/);
    await within(modal).findByText(/Договор с партнёром · ред\. 2/);
    fireEvent.change(within(modal).getByLabelText(/Чем отличается от шаблона/), {
      target: { value: "Срок оплаты 45 дней" },
    });
    expect(within(modal).getByText(/Решит: Анвар Юристов/)).toBeVisible();
    fireEvent.click(within(modal).getByRole("button", { name: "Подготовить договор" }));
    await modalClosed(/Договор для кандидата/);

    const row = rowOf("Nanjing Jichuang Co.");
    expect(await within(row).findByText("Ждёт решения: Анвар Юристов")).toBeVisible();
    expect(within(row).queryByRole("button", { name: "Отправить договор" })).toBeNull();
  });

  it("решение «Право» видит только держатель зоны; возврат требует замечания", async () => {
    await openApplications("supply@demo.example");
    // Zhengzhou: свой файл ждёт решения; у снабжения кнопки решения нет
    expect(
      within(rowOf("Zhengzhou Pump Parts")).queryByRole("button", { name: "Решить по договору" }),
    ).toBeNull();
    expect(
      within(rowOf("Zhengzhou Pump Parts")).getByText("Ждёт решения: Анвар Юристов"),
    ).toBeVisible();
  });

  it("держатель зоны «Право» возвращает договор с замечанием и согласует", async () => {
    window.localStorage.setItem("rt-pf-mock-legal-holder", "1");
    await openApplications("supply@demo.example");
    fireEvent.click(
      within(rowOf("Zhengzhou Pump Parts")).getByRole("button", { name: "Решить по договору" }),
    );
    const modal = await findModal(/Решение по договору: Zhengzhou Pump Parts/);
    fireEvent.click(within(modal).getByText("Вернуть", { selector: ".ant-segmented-item-label" }));
    const ok = within(modal).getByRole("button", { name: "Вернуть на доработку" });
    expect(ok).toBeDisabled();
    fireEvent.change(within(modal).getByLabelText("Замечание"), {
      target: { value: "Нет пункта об ответственности" },
    });
    fireEvent.click(ok);
    await modalClosed(/Решение по договору/);
    await waitFor(() => {
      expect(
        within(rowOf("Zhengzhou Pump Parts")).getByText(/Возвращён: Нет пункта об ответственности/),
      ).toBeVisible();
    });
  });

  it("нет утверждённого шаблона: сказано словами, есть ссылка и свой файл", async () => {
    window.localStorage.setItem("rt-pf-mock-no-partner-template", "1");
    await openApplications("supply@demo.example");
    fireEvent.click(
      within(rowOf("Nanjing Jichuang Co.")).getByRole("button", { name: "Подготовить договор" }),
    );
    const modal = await findModal(/Договор для кандидата/);
    expect(
      await within(modal).findByText(/Нет утверждённого шаблона партнёрского договора/),
    ).toBeVisible();
    expect(within(modal).getByRole("link", { name: "Открыть шаблоны договоров" })).toHaveAttribute(
      "href",
      "/eds/contract-templates",
    );
    expect(within(modal).getByLabelText("Файл договора")).toBeInTheDocument();
    expect(within(modal).getByRole("button", { name: "Подготовить договор" })).toBeDisabled();
  });

  it("отметка «подписан» без согласия — с причиной, а скан или заметка — на выбор", async () => {
    await openApplications("supply@demo.example");
    const row = rowOf("ООО «Восток Снаб»");
    await clickRowAction(row, "Отметить: подписан без согласия");
    const modal = await findModal(/Договор подписан/);
    expect(within(modal).getByLabelText(/Причина одобрения без согласия/)).toBeVisible();
    expect(within(modal).getByLabelText("Заметка вместо скана")).toBeVisible();
  });

  it("держатель «Право» без раздела снабжения видит заявки и решает, но не готовит договор", async () => {
    window.localStorage.setItem("rt-pf-mock-legal-holder", "1");
    await openApplications("lawyer@demo.example");
    const row = rowOf("Zhengzhou Pump Parts");
    expect(within(row).getByRole("button", { name: "Решить по договору" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Подготовить договор" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Отклонить" })).toBeNull();
  });

  it("единственный держатель решает по своему договору только после подтверждения", async () => {
    window.localStorage.setItem("rt-pf-mock-legal-holder", "1");
    window.localStorage.setItem("rt-pf-mock-sole-holder", "1");
    await openApplications("supply@demo.example");
    fireEvent.click(
      within(rowOf("Zhengzhou Pump Parts")).getByRole("button", { name: "Решить по договору" }),
    );
    const modal = await findModal(/Решение по договору: Zhengzhou Pump Parts/);
    const ok = within(modal).getByRole("button", { name: "Согласовать договор" });
    expect(ok).toBeDisabled();
    fireEvent.click(within(modal).getByLabelText(/Других держателей нет/));
    expect(ok).not.toBeDisabled();
  });

  it("пакет базовых документов: роль без шаблона названа фразой со ссылкой, кнопка не действует (ОСН-1)", async () => {
    window.localStorage.setItem("rt-pf-mock-package", "missing");
    await openApplications("supply@demo.example");
    fireEvent.click(
      within(rowOf("Nanjing Jichuang Co.")).getByRole("button", { name: "Подготовить договор" }),
    );
    const modal = await findModal(/Договор для кандидата: Nanjing Jichuang Co\./);

    expect(
      await within(modal).findByText(/Нет утверждённого шаблона: Соглашение о неразглашении\./),
    ).toBeVisible();
    expect(within(modal).getByRole("link", { name: "Шаблоны договоров" })).toHaveAttribute(
      "href",
      "/eds/contract-templates",
    );
    expect(within(modal).getByRole("button", { name: "Подготовить договор" })).toBeDisabled();
  });

  it("пакет базовых документов: готовится одним действием, документы видны в строке заявки (ОСН-1)", async () => {
    window.localStorage.setItem("rt-pf-mock-package", "ready");
    await openApplications("supply@demo.example");
    fireEvent.click(
      within(rowOf("Nanjing Jichuang Co.")).getByRole("button", { name: "Подготовить договор" }),
    );
    const modal = await findModal(/Договор для кандидата: Nanjing Jichuang Co\./);

    expect(await within(modal).findByText(/Договор о партнёрстве · ред. 1/)).toBeVisible();
    expect(within(modal).getByText(/Соглашение о неразглашении · ред. 1/)).toBeVisible();
    expect(within(modal).getByText(/пакет готов к отправке/)).toBeVisible();
    // отступлений в пакете нет: поля отступления на экране нет
    expect(within(modal).queryByLabelText(/Чем отличается от шаблона/)).toBeNull();
    fireEvent.click(within(modal).getByRole("button", { name: "Подготовить договор" }));
    await modalClosed(/Договор для кандидата/);

    const row = rowOf("Nanjing Jichuang Co.");
    expect(
      await within(row).findByText(/Пакет: Договор о партнёрстве, Соглашение о неразглашении/),
    ).toBeVisible();
    expect(within(row).getByRole("button", { name: "Соглашение о неразглашении" })).toBeVisible();
    expect(within(row).getByRole("button", { name: "Отправить договор" })).toBeVisible();
  });

  it("«Уже подписано на бумаге»: пакет вносится подписанным, дата обязательна и не из будущего (ОСН-1)", async () => {
    window.localStorage.setItem("rt-pf-mock-package", "ready");
    await openApplications("supply@demo.example");
    await clickRowAction(rowOf("Nanjing Jichuang Co."), "Уже подписано на бумаге");
    const modal = await findModal(/Уже подписано на бумаге: Nanjing Jichuang Co\./);

    expect(await within(modal).findByText("Соглашение о неразглашении")).toBeVisible();
    const submit = within(modal).getByRole("button", { name: "Внести" });
    expect(submit).toBeDisabled();
    const input = within(modal).getByLabelText("Когда подписано");
    fireEvent.mouseDown(input);
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: "14.03.2025" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => {
      expect(submit).toBeEnabled();
    });
    fireEvent.click(submit);
    await modalClosed(/Уже подписано на бумаге/);

    const row = rowOf("Nanjing Jichuang Co.");
    expect(await within(row).findByText("Внесено из архива")).toBeVisible();
    expect(within(row).getByText(/Договор о партнёрстве: до/)).toBeVisible();
    expect(within(row).getByText(/Соглашение о неразглашении: тайна ещё 3 л\./)).toBeVisible();
    expect(within(row).queryByRole("button", { name: "Отправить договор" })).toBeNull();
  });

  it("договор — пакет из двух документов: замечание относится к названному документу, без него не записать (ПАРТНЁР-ЗАМЕЧАНИЯ)", async () => {
    window.localStorage.setItem("rt-pf-mock-package", "ready");
    await openApplications("supply@demo.example");
    await clickRowAction(rowOf("ООО «Восток Снаб»"), "Записать замечания партнёра");
    const modal = await findModal(/Замечания партнёра к договору: ООО «Восток Снаб»/);
    const submit = within(modal).getByRole("button", { name: "Записать" });

    await chooseOption(within(modal).getByLabelText("Как партнёр сообщил"), "почта");
    fireEvent.change(within(modal).getByLabelText("Замечания"), {
      target: { value: "Тайна — 5 лет" },
    });
    fireEvent.click(submit);
    expect(
      await within(modal).findByText("Выберите документ, к которому относятся замечания"),
    ).toBeVisible();

    await chooseOption(
      within(modal).getByLabelText("Документ пакета"),
      "Соглашение о неразглашении",
    );
    fireEvent.click(submit);
    await modalClosed(/Замечания партнёра к договору/);
    expect(await within(rowOf("ООО «Восток Снаб»")).findByText(/Кандидат вернул/)).toBeVisible();
  });

  it("замечания партнёра без Кабинета записывает сотрудник: канал, кто и когда обязательны (ПАРТНЁР-ЗАМЕЧАНИЯ)", async () => {
    await openApplications("supply@demo.example");
    await clickRowAction(rowOf("ООО «Восток Снаб»"), "Записать замечания партнёра");
    const modal = await findModal(/Замечания партнёра к договору: ООО «Восток Снаб»/);
    const submit = within(modal).getByRole("button", { name: "Записать" });

    // кто у партнёра подставлен из заявки; без канала и текста записать нельзя
    expect(within(modal).getByLabelText("Кто у партнёра")).toHaveValue("Алишер Умаров");
    fireEvent.click(submit);
    expect(await within(modal).findByText("Укажите, как партнёр сообщил")).toBeVisible();
    expect(
      within(modal).getByText(/Напишите замечания или приложите редакцию партнёра/),
    ).toBeVisible();

    await chooseOption(within(modal).getByLabelText("Как партнёр сообщил"), "почта");
    fireEvent.change(within(modal).getByLabelText("Замечания"), {
      target: { value: "Срок оплаты 60 дней" },
    });
    fireEvent.click(submit);
    await modalClosed(/Замечания партнёра к договору/);

    const row = rowOf("ООО «Восток Снаб»");
    expect(await within(row).findByText(/Кандидат вернул: Срок оплаты 60 дней/)).toBeVisible();
    expect(
      within(row).getByText(/Замечания записал Снабженец со слов партнёра: почта, Алишер Умаров/),
    ).toBeVisible();
  });

  it("запись замечаний не предлагается тому, кто не ведёт снабжение", async () => {
    window.localStorage.setItem("rt-pf-mock-legal-holder", "1");
    await openApplications("lawyer@demo.example");

    expect(screen.queryByRole("button", { name: "Записать замечания партнёра" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Записать замечания партнёра" })).toBeNull();
  });

  it("без возможности решать сказано, кто может; владельцу — ссылка выдать себе (RESP-OWNER-1)", async () => {
    await openApplications("supply@demo.example");
    const note = screen.getByTestId("decide-who");
    expect(note).toHaveTextContent("решать по заявкам партнёров");
    expect(within(note).queryByRole("link", { name: /выдать её себе/ })).toBeNull();
  });

  it("владельцу без возможности — ссылка на свою карточку (RESP-OWNER-1)", async () => {
    await openApplications("all@demo.example");
    const link = within(screen.getByTestId("decide-who")).getByRole("link", {
      name: /выдать её себе/,
    });
    expect(link.getAttribute("href")).toMatch(/^\/admin\/org\//);
  });

  it("у кого возможность есть, подсказки нет", async () => {
    await openApplications("lawyer@demo.example");
    expect(screen.queryByTestId("decide-who")).toBeNull();
  });
});
