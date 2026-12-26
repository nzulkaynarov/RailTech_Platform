import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { findProject, writeProject } from "../../../mocks/fixtures/projects";
import { chooseOption } from "../../../test/fields";
import { panelEl, renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const PR97 = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function execution() {
  const heading = await screen.findByRole("heading", { name: "Исполнение" });
  return heading.closest(".ant-card") as HTMLElement;
}

async function source(form: HTMLElement, person = "Каримов А.") {
  await chooseOption(within(form).getByLabelText("Как клиент сообщил"), "телефон");
  fireEvent.change(within(form).getByLabelText("Кто со стороны клиента"), {
    target: { value: person },
  });
}

/** Доставлено сотрудником: после этого у строк появляются действия за клиента. */
async function delivered() {
  const card = await execution();
  await within(card).findByRole("button", { name: "Доставлено" });
  fireEvent.click(within(card).getByRole("button", { name: "Доставлено" }));
  await screen.findByRole("form", { name: "Доставлено клиенту" });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await within(card).findByRole("button", {
    name: "Претензия клиента: Светофор постоянного света",
  });
  return card;
}

/** КЛИЕНТ-ЗА-2: поставка и акт за клиента в карточке проекта. */
describe("Проект: поставка и акт за клиента", () => {
  it("претензия по строке, её закрытие и приёмка остальных строк — с источником", async () => {
    signIn("supply@demo.example");
    renderAt(PR97);
    await delivered();
    const card = await execution();

    fireEvent.click(
      within(card).getByRole("button", { name: "Претензия клиента: Светофор постоянного света" }),
    );
    const claim = await screen.findByRole("form", { name: "Претензия клиента" });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await within(claim).findAllByText("Заполните поле")).not.toHaveLength(0);
    await source(claim);
    fireEvent.change(within(claim).getByLabelText("Что не так"), {
      target: { value: "Два светофора с трещиной" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    const lines = within(card).getByRole("region", { name: "Строки поставки" });
    await waitFor(() => {
      expect(lines).toHaveTextContent("Претензия: Два светофора с трещиной");
    });
    expect(lines).toHaveTextContent("Каримов А.");
    expect(lines).toHaveTextContent("Есть замечания клиента");

    fireEvent.click(
      within(card).getByRole("button", { name: "Претензия закрыта: Светофор постоянного света" }),
    );
    const settle = await screen.findByRole("form", { name: "Претензия закрыта" });
    await chooseOption(within(settle).getByLabelText("Итог"), "Заменено");
    fireEvent.change(within(settle).getByLabelText("Заметка"), {
      target: { value: "Привезли новые" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(lines).toHaveTextContent("Закрыто: Заменено. Привезли новые");
    });
    expect(within(card).queryByRole("button", { name: /Претензия закрыта: Светофор/ })).toBeNull();

    // вся оставшаяся поставка разом
    fireEvent.click(within(card).getByRole("button", { name: "Клиент принял" }));
    const accept = await screen.findByRole("form", { name: "Клиент принял поставку" });
    await source(accept, "Каримов А.");
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(within(card).queryByRole("button", { name: "Клиент принял" })).toBeNull();
    });
  });

  it.each(["Клиент принял", "Претензия клиента: Светофор постоянного света"])(
    "«%s»: пока окно было открыто, строку решил клиент — отказ называет это и кто, повтор закрыт",
    async (button) => {
      signIn("supply@demo.example");
      renderAt(PR97);
      await delivered();
      const card = await execution();
      fireEvent.click(within(card).getByRole("button", { name: button }));
      const form = await screen.findByRole("form", {
        name: button === "Клиент принял" ? "Клиент принял поставку" : "Претензия клиента",
      });
      await source(form);
      const note = within(form).queryByLabelText("Что не так");
      if (note) fireEvent.change(note, { target: { value: "Скол" } });
      window.localStorage.setItem("rt-pf-mock-accept-stale", "on");
      fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

      expect(
        await within(form).findByText("Клиент уже принял это в Кабинете: Азамат Тестов."),
      ).toBeInTheDocument();
      expect(form).toHaveTextContent("Закройте окно: карточка покажет текущее состояние.");
      expect(form).not.toHaveTextContent("Обновите страницу");
      expect(screen.getByRole("button", { name: /Сохранить$/, hidden: true })).toBeDisabled();
      window.localStorage.removeItem("rt-pf-mock-accept-stale");
    },
  );

  it("окно на всю поставку называет строки, которых ждали при открытии: чужая претензия не проходит молча", async () => {
    signIn("supply@demo.example");
    renderAt(PR97);
    await delivered();
    const card = await execution();
    fireEvent.click(within(card).getByRole("button", { name: "Клиент принял" }));
    const form = await screen.findByRole("form", { name: "Клиент принял поставку" });
    await source(form);
    // пока окно открыто, по первой позиции записали претензию
    const project = findProject("ПР-2026-097");
    if (!project) throw new Error("нет проекта ПР-2026-097");
    writeProject({
      ...project,
      lines: (project.lines ?? []).map((line, index) =>
        index === 0 ? { ...line, status: "disputed" as const } : line,
      ),
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent("Претензия по этой позиции");
    expect(screen.queryByText("Записано: клиент принял")).not.toBeInTheDocument();
    expect(findProject("ПР-2026-097")?.lines?.map((l) => l.status)).toEqual([
      "disputed",
      "delivered",
    ]);
  });

  it("история проекта называет решение по каждой позиции и чьими словами оно записано", async () => {
    signIn("supply@demo.example");
    renderAt(PR97);
    await delivered();
    const card = await execution();
    fireEvent.click(within(card).getByRole("button", { name: "Клиент принял" }));
    const accept = await screen.findByRole("form", { name: "Клиент принял поставку" });
    await source(accept);
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    const side = await panelEl();
    fireEvent.click(await within(side).findByRole("tab", { name: "История" }));
    const history = await within(side).findByRole("list", { name: "История проекта" });
    await waitFor(() => {
      expect(history).toHaveTextContent("Позиция принята клиентом: Светофор постоянного света");
    });
    expect(history).toHaveTextContent("Каримов А.");
  });

  it("менеджер без права склада не видит действий за клиента", async () => {
    signIn("manager@demo.example");
    renderAt(PR97);
    const card = await execution();
    expect(within(card).queryByRole("button", { name: "Клиент принял" })).toBeNull();
    expect(within(card).queryByRole("button", { name: /Претензия клиента/ })).toBeNull();
  });

  it("акт: «Клиент принял» заметкой — проект «Выполнено», источник в истории акта", async () => {
    signIn("accountant@demo.example");
    renderAt(PR97);
    const button = await screen.findByRole("button", { name: "Клиент принял" });
    fireEvent.click(button);
    const form = await screen.findByRole("form", { name: "Клиент принял акт" });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await within(form).findByText("Нужна заметка или скан")).toBeInTheDocument();
    await source(form, "Каримов А.");
    fireEvent.change(within(form).getByLabelText("Заметка"), {
      target: { value: "Подтвердил по телефону" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(
      await screen.findByText("Проект выполнен: акт принят, все счета оплачены."),
    ).toBeVisible();
    // Клиент в кабинет не входил: на экране акта — «заметка» и источник, а не «в кабинете».
    expect(await screen.findByText("Клиент принял акт (заметка). Скана нет.")).toBeVisible();
    expect(screen.queryByText(/в кабинете/)).toBeNull();
    expect(screen.getAllByText(/Каримов А\./).length).toBeGreaterThan(0);
  });
});
