import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { readLetters, writeLetters } from "../mocks/fixtures/letters";
import { resetMessages } from "../mocks/fixtures/messages";
import { renderAt, setupLetterTests, signIn } from "../test/lettersKit";
import { panelEl } from "../test/panel";
import { recordRouteKey } from "./recordRouteKey";

setupLetterTests();
beforeEach(() => {
  resetMessages();
});

describe("recordRouteKey", () => {
  it("меняется только с номером записи в адресе", () => {
    const card = recordRouteKey("/eds/mail/18", "");
    expect(card).toBe("eds.mail/18");
    expect(recordRouteKey("/eds/mail/18", "?panel=open&tab=history")).toBe(card);
    expect(recordRouteKey("/eds/mail/17", "")).not.toBe(card);
  });

  it("у списка ключ один при любых фильтрах и выбранной строке — фильтры не теряются", () => {
    for (const [path, search] of [
      ["/eds/mail", "?tab=done"],
      ["/eds/inbox", "?status=all&letter=X"],
      ["/crm/leads", "?lead=L-2070&q=abc"],
      ["/crm/clients", "?q=abc&page=2"],
      // карточка справа от списка: список остаётся на месте
      ["/crm/clients/42", ""],
      ["/admin/tickets/OB-1", ""],
    ] as const) {
      expect(recordRouteKey(path, search)).toBe("");
    }
  });

  it("набранный, но не отправленный поиск списка переживает открытие записи сбоку", async () => {
    signIn("manager@demo.example");
    const { router } = renderAt("/crm/leads");
    const search = await screen.findByLabelText<HTMLInputElement>(/Поиск/);
    fireEvent.change(search, { target: { value: "насос" } });
    await act(() => router.navigate("/crm/leads?lead=L-2070&panel=open&tab=dialog"));
    expect(search).toBeInTheDocument();
    expect(search).toHaveValue("насос");
  });
});

/** Запись сбоку от списка выбирается query-параметром: ключ по адресу её не закрывает, ключ даёт само окно. */
describe("боковая панель списка", () => {
  const MESSAGE = /Сообщение клиенту|Заметка для команды/;

  it("?lead: сообщение клиенту не переходит в соседний лид", async () => {
    signIn("manager@demo.example");
    const { router } = renderAt("/crm/leads?lead=L-2050&panel=open&tab=dialog");
    const open = async (lead: string) => {
      await act(() => router.navigate(`/crm/leads?lead=${lead}&panel=open&tab=dialog`));
      const panel = await panelEl();
      await within(panel).findByText(lead, { exact: false });
      return within(panel).findByLabelText<HTMLTextAreaElement>(MESSAGE);
    };
    await open("L-2050");
    const first = await open("L-2070");
    fireEvent.change(first, { target: { value: "Ваша цена — двенадцать миллионов." } });
    expect(await open("L-2050")).toHaveValue("");
  });

  it("?letter: резолюция не переходит в соседнее письмо, а свой черновик письма остаётся", async () => {
    const letters = readLetters();
    const source = letters.find((l) => l.number === "ВХ-104/26");
    if (!source) throw new Error("fixture");
    writeLetters([...letters, { ...source, id: "900900", number: "ВХ-900/26" }]);
    signIn("director@demo.example");
    const path = (number: string) =>
      `/eds/inbox?letter=${encodeURIComponent(number)}&panel=open&tab=resolution`;
    const { router } = renderAt(path("ВХ-900/26"));
    const open = async (number: string) => {
      await act(() => router.navigate(path(number)));
      const panel = await panelEl();
      await within(panel).findByText(number, { exact: false });
      return within(panel).findByLabelText("Текст резолюции");
    };
    await open("ВХ-900/26");
    fireEvent.change(await open("ВХ-104/26"), { target: { value: "Посчитать с запасом." } });
    expect(await open("ВХ-900/26")).toHaveValue("");
    await waitFor(async () => {
      expect(await open("ВХ-104/26")).toHaveValue("Посчитать с запасом.");
    });
  });
});
