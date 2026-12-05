import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { resetInboundMailMock } from "../../../mocks/inboundMail";
import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";
import { grantRegistrarReview } from "../../../test/edsKit";

setupLetterTests();
beforeEach(() => {
  resetInboundMailMock();
});

const REGISTRAR = "registrar@demo.example";

describe("Письмо в единый импорт: действие сотрудника (ИМП-4)", () => {
  it("«Импорт» берёт письмо в работу и показывает номер и «Открыть проверку»; повтор кнопки не нужен", async () => {
    grantRegistrarReview();
    signIn(REGISTRAR);
    renderAt("/eds/mail/18");
    expect(await screen.findByRole("heading", { level: 3, name: "Импорт" })).toBeVisible();
    // само письмо в импорт не ушло: пока никто не нажал, номера нет
    expect(screen.queryByText(/Письмо в импорте/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Импорт" }));

    expect(await screen.findByText("Письмо в импорте IMP-2026-0042.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Импорт" })).toBeNull();
    expect(screen.getByRole("link", { name: "Открыть проверку" })).toHaveAttribute(
      "href",
      "/eds/imports?review=3f6c9b2e-41a7-4d85-9e0b-7c2a5d8f1b64",
    );
    // импорт берёт письмо в работу, как любое действие первой линии: «Взять в работу» больше не нужна
    expect(await screen.findByText("В работе", { selector: ".ant-tag *, .ant-tag" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Взять в работу" })).toBeNull();
  });

  it("без права на снабжение «Открыть проверку» в карточке письма нет (F7); номер и «Импорт» остаются", async () => {
    signIn(REGISTRAR);
    renderAt("/eds/mail/18");
    fireEvent.click(await screen.findByRole("button", { name: "Импорт" }));
    expect(await screen.findByText("Письмо в импорте IMP-2026-0042.")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Открыть проверку" })).toBeNull();
  });
});
