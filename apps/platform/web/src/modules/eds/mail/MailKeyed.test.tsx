import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { resetInboundMailMock } from "../../../mocks/inboundMail";
import { chooseOption, selectedLabel } from "../../../test/fields";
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

  it("выбранный получатель и «Ждём ответа» не переходят в другое письмо", async () => {
    signIn("registrar@demo.example");
    // Два письма одной цепочки участников: один и тот же второй адрес есть в «Кому» обоих
    const shared = "buh.copy@company.example";
    const cards = new Map<number, Record<string, unknown>>();
    for (const id of [17, 18]) {
      const response = await fetch(new URL(`/api/v1/inbound-mail/${String(id)}`, location.href));
      const card = (await response.json()) as { reply_to: string };
      cards.set(id, { ...card, reply_options: [card.reply_to, shared] });
    }
    server.use(
      http.get("*/api/v1/inbound-mail/:id", ({ params }) =>
        HttpResponse.json(cards.get(Number(params["id"]))),
      ),
    );
    const posted: { to: string; awaiting: boolean; reply_all: boolean }[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST" && request.url.endsWith("/reply")) {
        void request
          .clone()
          .json()
          .then((body) => posted.push(body as (typeof posted)[number]));
      }
    });
    const { router } = renderAt("/eds/mail/18");
    const go = async (id: number, subject: string) => {
      await act(() => router.navigate(`/eds/mail/${String(id)}`));
      await heading(subject);
    };
    await heading("Запрос КП на насосные агрегаты");
    await go(17, "Акт сверки за октябрь");
    await chooseOption(await screen.findByLabelText("Кому"), shared);
    fireEvent.click(screen.getByRole("checkbox", { name: /Ждём ответа/ }));

    await go(18, "Запрос КП на насосные агрегаты");
    const own = String(cards.get(18)?.["reply_to"]);
    expect(selectedLabel(screen.getByLabelText("Кому"))).toBe(own);
    expect(screen.getByRole("checkbox", { name: /Ждём ответа/ })).not.toBeChecked();
    fireEvent.change(screen.getByLabelText("Текст ответа"), { target: { value: SECOND } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить ответ" }));
    await waitFor(() => {
      expect(posted).toHaveLength(1);
    });
    expect(posted[0]).toMatchObject({ to: own, awaiting: false, reply_all: false });
    server.events.removeAllListeners();
  });

  it("повторная загрузка, ?panel и ?tab того же письма набранное не сбрасывают", async () => {
    signIn("registrar@demo.example");
    const { router, queryClient } = renderAt("/eds/mail/18");
    await heading("Запрос КП на насосные агрегаты");
    const field = await screen.findByLabelText("Текст ответа");
    fireEvent.change(field, { target: { value: FIRST } });

    await act(() => queryClient.invalidateQueries());
    await act(() => router.navigate("/eds/mail/18?panel=open&tab=history"));
    await act(() => router.navigate("/eds/mail/18?panel=closed"));
    expect(screen.getByLabelText("Текст ответа")).toBe(field);
    expect(field).toHaveValue(FIRST);
  });
});
