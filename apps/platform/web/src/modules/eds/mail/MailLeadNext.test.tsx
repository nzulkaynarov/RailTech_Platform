import { cleanup, fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, onTestFinished } from "vitest";

import { readRoles, writeRoles } from "../../../mocks/fixtures/roles";
import { resetInboundMailMock } from "../../../mocks/inboundMail";
import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";

setupLetterTests();
beforeEach(() => {
  resetInboundMailMock();
});

const heading = (name: string) => screen.findByRole("heading", { level: 1, name });

describe("Письмо стало лидом: следующий шаг рядом", () => {
  it("«Создать заявку» — ссылка на форму заявки по этому лиду; только тому, у кого есть право на клиентов", async () => {
    signIn("registrar@demo.example");
    renderAt("/eds/mail/18");
    expect(await heading("Запрос КП на насосные агрегаты")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Создать заявку" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Создать лид" }));
    const [, confirm] = screen.getAllByRole("button", { name: "Создать лид" });
    if (!confirm) throw new Error("нет кнопки подтверждения");
    fireEvent.click(confirm);
    expect(await screen.findByText(/Лид L-2068 создан/)).toBeVisible();
    cleanup();

    // делопроизводитель без права на клиентов следующего шага не видит
    renderAt("/eds/mail/18");
    expect(await heading("Запрос КП на насосные агрегаты")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Создать заявку" })).toBeNull();
    cleanup();

    // ему дали право на клиентов: роли мока лежат в localStorage страницы, после теста убираем
    writeRoles(
      readRoles().map((role) =>
        role.code === "tpl:REGISTRAR"
          ? { ...role, access: { ...role.access, "crm.clients": "full" } }
          : role,
      ),
    );
    onTestFinished(() => {
      window.localStorage.removeItem("rt-pf-mock-roles");
    });
    renderAt("/eds/mail/18");
    const link = await screen.findByRole("link", { name: "Создать заявку" });
    expect(link).toHaveAttribute("href", expect.stringContaining("lead=L-2068&create=1"));
  });
});
