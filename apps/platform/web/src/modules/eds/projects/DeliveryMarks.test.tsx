import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import { panelEl, renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const PR97 = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function execution() {
  const heading = await screen.findByRole("heading", { name: "Исполнение" });
  return heading.closest(".ant-card") as HTMLElement;
}

async function openDialog(card: HTMLElement, button: string, title: string) {
  await within(card).findByRole("button", { name: button });
  fireEvent.click(within(card).getByRole("button", { name: button }));
  return screen.findByRole("form", { name: title });
}

/** L0-1: «Отправлено, в пути» и «Доставлено» в карточке проекта — у того, кому положен склад. */
describe("Проект: отметки доставки", () => {
  it("снабженец отмечает «в пути», затем «доставлено» с файлом", async () => {
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    expect(card).toHaveTextContent("Отгружено");
    expect(within(card).getByRole("button", { name: "Отправлено, в пути" })).toBeVisible();

    const transit = await openDialog(card, "Отправлено, в пути", "Отправлено клиенту, в пути");
    expect(within(transit).queryByLabelText("Подтверждение доставки")).toBeNull(); // файл — только к «доставлено»
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(within(card).queryByRole("button", { name: "Отправлено, в пути" })).toBeNull();
    });
    expect(card).toHaveTextContent("Товар в пути");

    const delivered = await openDialog(card, "Доставлено", "Доставлено клиенту");
    // записанную накладную окно не спрашивает и не переписывает
    expect(within(delivered).queryByLabelText("№ накладной перевозчика или трек")).toBeNull();
    expect(within(delivered).getByTestId("project-mark-waybills")).toHaveTextContent("TRK-4471");
    const file = new File(["%PDF-1.4 pod"], "pod.pdf", { type: "application/pdf" });
    fireEvent.change(within(delivered).getByLabelText("Подтверждение доставки"), {
      target: { files: [file] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    await waitFor(() => {
      expect(within(card).getByRole("link", { name: "pod.pdf" })).toBeVisible();
    });
    expect(card).toHaveTextContent("TRK-4471");
    expect(within(card).queryByRole("button", { name: "Доставлено" })).toBeNull();
    const lines = within(card).getByRole("region", { name: "Строки поставки" });
    expect(lines).toHaveTextContent("Доставлено");
    // событие — одно, во вкладке «История» бокового окна
    const side = await panelEl();
    fireEvent.click(await within(side).findByRole("tab", { name: "История" }));
    expect(await within(side).findByRole("list", { name: "История проекта" })).toHaveTextContent(
      "Доставлено клиенту",
    );
  });

  it("источник отметки необязателен и уходит на сервер, когда выбран", async () => {
    signIn("supply@demo.example");
    const sent: (string | null)[] = [];
    server.use(
      http.post("*/eds/projects/:ref/delivery", async ({ request }) => {
        const form = await request.formData();
        sent.push(form.get("channel") as string | null);
        return HttpResponse.json({ code: "STOP", message: "x", source: "bff" }, { status: 400 });
      }),
    );
    renderAt(PR97);
    const card = await execution();
    const dialog = await openDialog(card, "Отправлено, в пути", "Отправлено клиенту, в пути");
    fireEvent.mouseDown(within(dialog).getByRole("combobox", { name: "Откуда известно" }));
    fireEvent.click(await screen.findByText("телефон"));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить", hidden: true }));
    await waitFor(() => {
      expect(sent).toEqual(["phone"]);
    });
  });

  it("менеджер видит исполнение без отметок", async () => {
    signIn("manager@demo.example");
    renderAt(PR97);
    const card = await execution();
    expect(card).toHaveTextContent("Отгружено");
    expect(within(card).queryByRole("button", { name: "Доставлено" })).toBeNull();
    expect(within(card).queryByRole("button", { name: "Отправлено, в пути" })).toBeNull();
  });

  it("отказ 403 по отметке говорит законченной фразой с именами тех, кто выдаёт", async () => {
    signIn("supply@demo.example");
    server.use(
      http.post("*/eds/projects/:ref/delivery", () =>
        HttpResponse.json({ code: "FORBIDDEN", message: "x", source: "bff" }, { status: 403 }),
      ),
    );
    renderAt(PR97);
    const card = await execution();
    await openDialog(card, "Отправлено, в пути", "Отправлено клиенту, в пути");
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /^У вас нет такой возможности\. Её выдают: .*Демо Админов.*\.$/,
      );
    });
  });
});
