import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { resetInboundMailMock } from "../../../mocks/inboundMail";
import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";
import { server } from "../../../test/server";

// Редактор в jsdom не принимает ввод (contenteditable): поле с той же подписью, как в `MailView.test`.
vi.mock("../../../shared/ui/BodyEditor/BodyEditor", async () => {
  const { paragraphOf } = await import("../../../shared/ui/BodyEditor/bodyModel");
  return {
    BodyEditor: ({
      label,
      revision = 0,
      onChange,
    }: {
      label: string;
      revision?: number;
      onChange: (doc: unknown) => void;
    }) => (
      <textarea
        key={revision}
        aria-label={label}
        onChange={(event) => {
          onChange({ type: "doc", content: [paragraphOf(event.target.value)] });
        }}
      />
    ),
  };
});

setupLetterTests();
beforeEach(() => {
  resetInboundMailMock();
});

const FIRST = "Цена для вас — двенадцать миллионов, скидка только на этой неделе.";
const SECOND = "Подтверждаем получение вашего запроса.";
const heading = (name: string) => screen.findByRole("heading", { level: 1, name });

describe("Ответ на письмо остаётся у своего письма", () => {
  it("набранное одному отправителю не уходит другому", async () => {
    signIn("registrar@demo.example");
    const sent: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST")
        void request
          .clone()
          .text()
          .then((body) => sent.push(body));
    });
    const { router } = renderAt("/eds/mail/18");
    const go = async (id: number, subject: string) => {
      await act(() => router.navigate(`/eds/mail/${String(id)}`));
      await heading(subject);
    };
    // Оба письма уже открывали: переход между ними не проходит через заглушку загрузки
    await heading("Запрос КП на насосные агрегаты");
    await go(17, "Акт сверки за октябрь");
    fireEvent.change(await screen.findByLabelText("Текст ответа"), { target: { value: FIRST } });

    await go(18, "Запрос КП на насосные агрегаты");
    expect(screen.getByLabelText("Текст ответа")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Отправить ответ" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Текст ответа"), { target: { value: SECOND } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить ответ" }));
    await waitFor(() => {
      expect(sent.join("\n")).toContain(SECOND);
    });
    expect(sent.join("\n")).not.toContain(FIRST);
    server.events.removeAllListeners();
  });
});
