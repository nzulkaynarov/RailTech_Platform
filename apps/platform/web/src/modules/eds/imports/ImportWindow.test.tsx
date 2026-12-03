import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { resetImports } from "../../../mocks/edsImports";
import { renderAt, setupEdsTests, signIn } from "../../../test/edsKit";
import { server } from "../../../test/server";

setupEdsTests();
beforeEach(() => {
  resetImports();
});

async function openWindow() {
  signIn("registrar@demo.example");
  const view = renderAt("/dashboard/queue");
  const rail = await screen.findByRole("navigation", { name: "Модули" });
  fireEvent.click(within(rail).getByRole("button", { name: "Создать" }));
  const create = await screen.findByRole("dialog", { name: "Создать" });
  fireEvent.click(within(create).getByRole("button", { name: /Импорт документа/ }));
  const dialog = await screen.findByRole("dialog", { name: "Импорт" });
  return { dialog, ...view };
}

const pdf = (name = "КП нового поставщика.pdf") =>
  new File(["%PDF-1.4"], name, { type: "application/pdf" });

describe("«+» → «Импорт документа»: окно «Импорт» (доска 149)", () => {
  it("зона перетаскивания, «Выбрать файл», «или вставить текст», внизу — ждут проверки и ссылка на архив", async () => {
    const { dialog } = await openWindow();
    expect(within(dialog).getByText("Перетащите файл или письмо сюда")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Выбрать файл" })).toHaveClass(
      "ant-btn-primary",
    );
    expect(within(dialog).getByRole("button", { name: "или вставить текст" })).toBeInTheDocument();
    expect(await within(dialog).findByText("Ждут проверки: 2")).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Документы → Импорт" })).toHaveAttribute(
      "href",
      "/eds/imports",
    );
  });

  it("после загрузки — номер, имя файла и состояние, ссылка на строку архива; окно закрывается на любом шаге", async () => {
    const { dialog } = await openWindow();
    fireEvent.change(within(dialog).getByLabelText("Выбрать файл"), {
      target: { files: [pdf()] },
    });
    expect(await within(dialog).findByText(/Импорт IMP-\d+-0145/)).toBeInTheDocument();
    expect(within(dialog).getByText("КП нового поставщика.pdf")).toBeInTheDocument();
    // Один заголовок: номер стоит в названии окна, а не во втором заголовке внутри
    expect(within(dialog).queryByRole("heading", { name: /IMP-/, level: 3 })).toBeNull();
    expect(within(dialog).getByText("Разбирается")).toBeInTheDocument();
    expect(within(dialog).queryByText(/уже импортирован/)).toBeNull();
    const open = within(dialog).getByRole("link", { name: "Открыть в архиве" });
    expect(open.getAttribute("href")).toMatch(/^\/eds\/imports\?import=[0-9a-f-]{36}&panel=open$/);
    fireEvent.keyDown(dialog, { key: "Escape", keyCode: 27 });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Импорт" })).toBeNull();
    });
  });

  it("состояние в окне не застывает на «Разбирается»: окно опрашивает реестр и показывает итог", async () => {
    const { dialog } = await openWindow();
    fireEvent.change(within(dialog).getByLabelText("Выбрать файл"), {
      target: { files: [pdf("Прайс опрос.pdf")] },
    });
    expect(await within(dialog).findByText("Разбирается")).toBeInTheDocument();
    server.use(
      http.get("*/eds/imports/:id", ({ params }) =>
        HttpResponse.json({
          id: params["id"],
          number: "IMP-2026-0145",
          state: "awaiting_review",
          file: { name: "Прайс опрос.pdf" },
          created_at: "2026-12-03T09:00:00Z",
          updated_at: "2026-12-03T09:00:05Z",
        }),
      ),
    );
    expect(
      await within(dialog).findByText("Ждёт проверки", {}, { timeout: 6000 }),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText("Разбирается")).toBeNull();
  }, 10_000);

  it("тот же файл второй раз: подсказка «Этот файл уже импортирован» со ссылкой, новый импорт не заблокирован", async () => {
    const { dialog } = await openWindow();
    fireEvent.change(within(dialog).getByLabelText("Выбрать файл"), { target: { files: [pdf()] } });
    await within(dialog).findByText(/Импорт IMP-\d+-0145/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Загрузить ещё" }));
    fireEvent.change(within(dialog).getByLabelText("Выбрать файл"), { target: { files: [pdf()] } });
    expect(await within(dialog).findByText(/Импорт IMP-\d+-0146/)).toBeInTheDocument();
    expect(
      within(dialog).getByText(/Этот файл уже импортирован: IMP-\d+-0145/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Открыть прежний" })).toBeInTheDocument();
  });

  it("вставленный текст получает номер", async () => {
    const { dialog } = await openWindow();
    fireEvent.click(within(dialog).getByRole("button", { name: "или вставить текст" }));
    const send = within(dialog).getByRole("button", { name: "Импортировать" });
    expect(send).toBeDisabled();
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Текст" }), {
      target: { value: "Болт М8 — 100 шт." },
    });
    fireEvent.click(send);
    expect(await within(dialog).findByText(/Импорт IMP-\d+-0145/)).toBeInTheDocument();
    expect(within(dialog).getByText("Вставленный текст")).toBeInTheDocument();
  });

  it("отказ EDS и слишком большой файл показываются словами, окно остаётся", async () => {
    const { dialog } = await openWindow();
    fireEvent.change(within(dialog).getByLabelText("Выбрать файл"), {
      target: { files: [new File(["MZ"], "setup.exe")] },
    });
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Такой файл не принимается.",
    );
    const big = new File(["x"], "big.pdf", { type: "application/pdf" });
    Object.defineProperty(big, "size", { value: 26 * 1024 * 1024 });
    fireEvent.change(within(dialog).getByLabelText("Выбрать файл"), { target: { files: [big] } });
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Файл больше 25 МБ.");
  });
});
