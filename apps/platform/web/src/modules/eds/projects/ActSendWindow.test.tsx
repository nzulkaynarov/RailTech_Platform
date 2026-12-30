import { fireEvent, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { AuthContext } from "../../../app/auth/useAuth";
import { renderUi } from "../../../test/renderUi";
import { server } from "../../../test/server";
import type { Me, OutboxWindow } from "../../../shared/api/generated/model";
import { ActSendWindow } from "./ActSendWindow";

const me = { resources: {} } as unknown as Me;

// SIG-3: у акта, которого ещё нет, номер пустой — журнал получает ссылку на проект, переключение проходит
describe("«Выпустить акт»: подпись письма", () => {
  it("переключается: ссылка на проект, а не пустой номер", async () => {
    window.localStorage.removeItem("rt-pf-mock-mail-signature");
    const unreleased: OutboxWindow = {
      kind: "act",
      number: "",
      title: "Акт ждёт вашего ответа",
      recipients: [
        {
          name: "Алия Демо",
          address: "aliya@demo.example",
          channels: ["email"],
          document_letter: true,
        },
      ],
      channels: ["email"],
      reaches_nobody: false,
      company_id: 7,
      unreachable: [],
      from_name: "",
      signature_executor_id: null,
      reply_to: [],
      reply_to_company_mailbox: true,
      language: "ru",
      attachment_pdf: true,
      token: "token-123",
    };
    server.use(
      http.get("*/eds/projects/:ref/act/send-window", () => HttpResponse.json(unreleased)),
    );
    let sent: unknown;
    server.events.on("request:start", ({ request }) => {
      if (request.method === "PUT" && request.url.endsWith("/mail-signature")) {
        void request
          .clone()
          .json()
          .then((body) => {
            sent = body;
          });
      }
    });
    renderUi(
      <AuthContext.Provider value={{ me, mustChangePassword: false }}>
        <ActSendWindow objectId="ПР-2026-107" mode="issue" act={null} onClose={() => undefined} />
      </AuthContext.Provider>,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Подпись: Прямой контакт" }, { timeout: 10_000 }),
    );
    fireEvent.click(screen.getByRole("radio", { name: /Лицо компании/ }));
    expect(
      await screen.findByRole("button", { name: "Подпись: Лицо компании" }, { timeout: 10_000 }),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(sent).toMatchObject({
        about: { kind: "outgoing_document", id: expect.stringMatching(/^project:.+/) },
      });
    });
    expect(screen.queryByRole("alert")).toBeNull();
    server.events.removeAllListeners();
  }, 20_000);
});
