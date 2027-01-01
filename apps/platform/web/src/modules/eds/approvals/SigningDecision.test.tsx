import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { type ReactElement, useCallback, useState } from "react";
import { useLocation } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { AuthContext } from "../../../app/auth/useAuth";
import type { Me } from "../../../shared/api/generated/model";
import { getListSigningApprovalsQueryKey } from "../../../shared/api/generated/platform-bff";
import { server } from "../../../test/server";
import { renderUi as renderBare } from "../../../test/renderUi";
import { SigningDecision } from "./SigningDecision";

// pdf.js does not run in jsdom: the viewer is replaced, the bytes and the address are real
vi.mock("../../../shared/ui/PdfViewer", () => ({
  default: ({ name, data }: { name: string; data: ArrayBuffer }) => (
    <div>
      viewer {name} {data.byteLength}
    </div>
  ),
}));

function Where() {
  const { pathname, search } = useLocation();
  return <output data-testid="where">{pathname + search}</output>;
}

/** The window lives under the sign-in gate: it asks whether the person may read projects. */
function renderUi(ui: ReactElement, projects: "read" | null = "read") {
  const me = { resources: projects ? { "eds.projects": projects } : {} } as unknown as Me;
  return renderBare(
    <AuthContext.Provider value={{ me, mustChangePassword: false }}>
      {ui}
      <Where />
    </AuthContext.Provider>,
    { route: "/dashboard/queue?signing=x" },
  );
}

const ID = "40000000-0000-4000-8000-000000000116";
const ROW = {
  id: ID,
  kind: "contract",
  number: "Д-501",
  title: "Договор Д-501",
  amount: null,
  currency: null,
  created_at: "2026-11-14T08:00:00Z",
};

function listWith(extra: object) {
  server.use(
    http.get("*/api/v1/eds/signing-approvals", () =>
      HttpResponse.json({ items: [{ ...ROW, ...extra }] }),
    ),
  );
}

function documentIs(kind: string) {
  server.use(
    http.get("*/api/v1/eds/signing-approvals/:id/document", () =>
      HttpResponse.json({ kind, number: "X-1", client_name: "ООО Клиент", deal_number: null }),
    ),
    http.get("*/api/v1/eds/signing-approvals/:id/file", () =>
      HttpResponse.arrayBuffer(new ArrayBuffer(4)),
    ),
  );
}

describe("Решение по подписи и визе из строки очереди (ADR-0025, ГЛ-1)", () => {
  it("виза: «Завизировать» и «Вернуть с замечанием» с замечанием, а не «Подписать»", async () => {
    let sent: unknown = null;
    listWith({ action: "visa", step: "Виза бухгалтера" });
    server.use(
      http.post("*/api/v1/eds/signing-approvals/:id/decision", async ({ request }) => {
        sent = await request.json();
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const onClose = vi.fn();
    renderUi(<SigningDecision id={ID} onClose={onClose} />);
    const window = await screen.findByRole("dialog", { name: "Договор Д-501" });
    expect(within(window).getByText("Виза бухгалтера")).toBeInTheDocument();
    expect(within(window).queryByRole("button", { name: "Подписать" })).toBeNull();
    fireEvent.click(within(window).getByRole("button", { name: "Вернуть с замечанием" }));
    const reasonWindow = await screen.findByRole("dialog", { name: "Замечание" });
    fireEvent.change(within(reasonWindow).getByLabelText("Причина, её увидит автор"), {
      target: { value: "Нет графика платежей" },
    });
    fireEvent.click(within(reasonWindow).getByRole("button", { name: "Вернуть с замечанием" }));
    await screen.findByText("Решение сохранено");
    expect(sent).toEqual({ decision: "return", comment: "Нет графика платежей" });
    expect(onClose).toHaveBeenCalled();
  });

  it("замещение кончилось под открытым окном: окно называет, кто ставит визу, и закрывается", async () => {
    listWith({ action: "visa", step: "Виза бухгалтера" });
    server.use(
      http.post("*/api/v1/eds/signing-approvals/:id/decision", () =>
        HttpResponse.json(
          {
            code: "FORBIDDEN",
            message: "Нет доступа.",
            source: "eds",
            details: { reason: "replacement_ended", holder: "Демо Бухгалтеров" },
          },
          { status: 403 },
        ),
      ),
    );
    const onClose = vi.fn();
    renderUi(<SigningDecision id={ID} onClose={onClose} />);
    const window = await screen.findByRole("dialog", { name: "Договор Д-501" });
    fireEvent.click(within(window).getByRole("button", { name: "Завизировать" }));
    await screen.findByText("Замещение закончилось — визу ставит Демо Бухгалтеров");
    expect(onClose).toHaveBeenCalled();
  });

  it("подпись: «Подписать» и «Отказать»; сумма — с разрядами и словом валюты", async () => {
    listWith({
      kind: "act",
      title: "Акт АКТ-2026/001",
      amount: "604800000.00",
      currency: "UZS",
      action: "sign",
      step: "Подписать",
    });
    documentIs("act");
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    const window = await screen.findByRole("dialog", { name: "Акт АКТ-2026/001" });
    expect(within(window).getByRole("button", { name: "Подписать" })).toBeInTheDocument();
    expect(within(window).getByRole("button", { name: "Отказать" })).toBeInTheDocument();
    expect(within(window).queryByText(/604800000\.00/)).toBeNull();
    expect(await within(window).findByText(/604\s800\s000\sсум/)).toBeInTheDocument();
  });

  it("«Завизировать» — один клик: решение уходит сразу, второго окна «Завизировать?» нет", async () => {
    let sent: unknown = null;
    let asked = 0;
    listWith({ action: "visa", step: "Виза юриста" });
    server.use(
      http.post("*/api/v1/eds/signing-approvals/:id/decision", async ({ request }) => {
        asked += 1;
        sent = await request.json();
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    const window = await screen.findByRole("dialog", { name: "Договор Д-501" });
    fireEvent.click(within(window).getByRole("button", { name: "Завизировать" }));
    expect(screen.queryByRole("dialog", { name: /\?$/ })).toBeNull();
    await screen.findByText("Решение сохранено");
    expect(sent).toEqual({ decision: "approve" });
    expect(asked).toBe(1);
  });

  it("«Подписать» необратимо: до подтверждения запрос не уходит, подтверждение заменяет окно, а не ложится поверх", async () => {
    let sent: unknown = null;
    let asked = 0;
    listWith({ action: "sign", step: "Подписать" });
    server.use(
      http.post("*/api/v1/eds/signing-approvals/:id/decision", async ({ request }) => {
        asked += 1;
        sent = await request.json();
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    const window = await screen.findByRole("dialog", { name: "Договор Д-501" });
    fireEvent.click(within(window).getByRole("button", { name: "Подписать" }));
    const confirm = await screen.findByRole("dialog", { name: "Подписать Договор Д-501?" });
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(asked).toBe(0);
    fireEvent.click(within(confirm).getByRole("button", { name: "Отмена" }));
    await screen.findByRole("dialog", { name: "Договор Д-501" });
    expect(asked).toBe(0);
    fireEvent.click(screen.getByRole("button", { name: "Подписать" }));
    const again = await screen.findByRole("dialog", { name: "Подписать Договор Д-501?" });
    fireEvent.click(within(again).getByRole("button", { name: "Подписать" }));
    await screen.findByText("Решение сохранено");
    expect(sent).toEqual({ decision: "approve" });
    expect(asked).toBe(1);
  });

  it("шаг уже решён без вас — окно закрывается само, лишнего не показывает", async () => {
    server.use(http.get("*/api/v1/eds/signing-approvals", () => HttpResponse.json({ items: [] })));
    const onClose = vi.fn();
    renderUi(<SigningDecision id={ID} onClose={onClose} />);
    await vi.waitFor(() => {
      expect(onClose).toHaveBeenCalled();
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("без адреса `?signing=` ничего не показывает и список не запрашивает", () => {
    const asked = vi.fn();
    server.use(
      http.get("*/api/v1/eds/signing-approvals", () => {
        asked();
        return HttpResponse.json({ items: [] });
      }),
    );
    renderUi(<SigningDecision id={null} onClose={() => undefined} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(asked).not.toHaveBeenCalled();
  });

  it.each([
    ["quote", "КП № X-1"],
    ["contract", "Договор № X-1"],
    ["invoice", "Счёт № X-1"],
    ["act", "Акт № X-1"],
  ] as const)(
    "%s: окна визы и подписи показывают клиента, номер, сумму и сам документ",
    async (kind, shown) => {
      for (const action of ["visa", "sign"] as const) {
        listWith({ kind, action, step: "Шаг", amount: "1000.00", currency: "UZS" });
        documentIs(kind);
        const view = renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
        const window = await screen.findByRole("dialog", { name: "Договор Д-501" });
        expect(await within(window).findByText("ООО Клиент")).toBeInTheDocument();
        expect(within(window).getByText(shown)).toBeInTheDocument();
        expect(within(window).getByText(/1\s000\sсум/)).toBeInTheDocument();
        expect(await within(window).findByText("viewer Договор Д-501 4")).toBeInTheDocument();
        view.unmount();
      }
    },
  );

  it("подтверждение подписи повторяет, что и кому подписывают", async () => {
    listWith({ action: "sign", step: "Подписать" });
    documentIs("contract");
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    const window = await screen.findByRole("dialog", { name: "Договор Д-501" });
    fireEvent.click(within(window).getByRole("button", { name: "Подписать" }));
    const confirm = await screen.findByRole("dialog", { name: "Подписать Договор Д-501?" });
    expect(await within(confirm).findByText("ООО Клиент")).toBeInTheDocument();
  });

  it("документ не открылся: сказано словами, решение не пропадает", async () => {
    listWith({ action: "visa", step: "Виза юриста" });
    documentIs("contract");
    server.use(
      http.get("*/api/v1/eds/signing-approvals/:id/file", () =>
        HttpResponse.json({}, { status: 503 }),
      ),
    );
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    const window = await screen.findByRole("dialog", { name: "Договор Д-501" });
    expect(await within(window).findByText("Не удалось открыть документ")).toBeInTheDocument();
    expect(within(window).getByRole("button", { name: "Завизировать" })).toBeEnabled();
  });
});

describe("SIGN-NEXT-1: окно и список из кэша", () => {
  it("шага ещё нет в кэше — окно ждёт свежий список и открывается, а не закрывается молча", async () => {
    documentIs("act");
    listWith({ kind: "act", action: "sign", step: "Подписать" });
    const client = new QueryClient();
    client.setQueryData(getListSigningApprovalsQueryKey(), { items: [] }); // read before the step appeared
    const onClose = vi.fn();
    renderUi(
      <QueryClientProvider client={client}>
        <SigningDecision id={ID} onClose={onClose} />
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("dialog", { name: "Договор Д-501" })).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("SIGN-NEXT-1: окно не открывается молча", () => {
  const list = "*/api/v1/eds/signing-approvals";

  it("шаг уже решил другой — «Уже решено», карточка перечитывается, окно закрывается", async () => {
    server.use(http.get(list, () => HttpResponse.json({ items: [] })));
    const onClose = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    renderUi(
      <QueryClientProvider client={client}>
        <SigningDecision id={ID} onClose={onClose} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Уже решено.")).toBeInTheDocument();
    expect(onClose).toHaveBeenCalled();
    expect(invalidate).toHaveBeenCalled();
  });

  it("пока список читается — окно уже открыто и показывает загрузку", async () => {
    server.use(http.get(list, () => new Promise<never>(() => undefined)));
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    const window = await screen.findByRole("dialog", { name: "Визы и подписи" });
    expect(window.querySelector(".ant-skeleton")).not.toBeNull();
  });

  it("список не прочитался — речь об открытии, а не о сохранении, и есть «Повторить»", async () => {
    let down = true;
    server.use(
      http.get(list, () => {
        return down
          ? HttpResponse.json(
              { code: "BACKEND_UNAVAILABLE", message: "x", details: {} },
              { status: 503 },
            )
          : HttpResponse.json({ items: [{ ...ROW, action: "sign", step: "Подписать" }] });
      }),
    );
    documentIs("contract");
    const onClose = vi.fn();
    renderUi(<SigningDecision id={ID} onClose={onClose} />);
    const window = await screen.findByRole("dialog", { name: "Визы и подписи" });
    expect(await within(window).findByText("Не удалось открыть документ")).toBeInTheDocument();
    expect(screen.queryByText(/Не сохранено/)).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    down = false;
    fireEvent.click(within(window).getByRole("button", { name: "Повторить" }));
    expect(await screen.findByRole("button", { name: "Подписать" })).toBeEnabled();
  });

  it("записанный подписант ставит визу за другого (409): причина и кто поставит, окно не закрыто", async () => {
    listWith({ action: "visa", step: "Виза бухгалтера" });
    documentIs("contract");
    server.use(
      http.post("*/api/v1/eds/signing-approvals/:id/decision", () =>
        HttpResponse.json(
          { code: "CONFLICT", message: "x", details: { reason: "recorded_signer_visa" } },
          { status: 409 },
        ),
      ),
    );
    const onClose = vi.fn();
    renderUi(<SigningDecision id={ID} onClose={onClose} />);
    fireEvent.click(await screen.findByRole("button", { name: "Завизировать" }));
    expect(
      await screen.findByText(/визу за замещаемого поставить нельзя.*другой заместитель/),
    ).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });

  it.each([
    ["коллега уже дал визу (403 «не ваш шаг»)", 403, "FORBIDDEN", "not_your_step"],
    ["маршрут уже закрыт (409)", 409, "CONFLICT", "route_closed"],
  ])(
    "решение отклонено: %s — «Уже решено», окно закрыто, карточка перечитана",
    async (_name, status, code, reason) => {
      listWith({ action: "visa", step: "Виза бухгалтера" });
      documentIs("contract");
      server.use(
        http.post("*/api/v1/eds/signing-approvals/:id/decision", () =>
          HttpResponse.json({ code, message: "x", details: { reason } }, { status }),
        ),
      );
      const onClose = vi.fn();
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const invalidate = vi.spyOn(client, "invalidateQueries");
      renderUi(
        <QueryClientProvider client={client}>
          <SigningDecision id={ID} onClose={onClose} />
        </QueryClientProvider>,
      );
      fireEvent.click(await screen.findByRole("button", { name: "Завизировать" }));
      expect(await screen.findByText("Уже решено.")).toBeInTheDocument();
      expect(screen.queryByText(/Не сохранено/)).toBeNull();
      expect(onClose).toHaveBeenCalled();
      expect(invalidate).toHaveBeenCalled();
    },
  );

  it("виза за другого пришла под открытым окном (409): окно читает строку заново и говорит почему", async () => {
    let refused = false;
    const bar = {
      signer: { id: 3, name: "Демо Директоров" },
      visas_for: [{ id: 6, name: "Демо Бухгалтеров" }],
      own_visa_by: [{ id: 6, name: "Демо Бухгалтеров" }],
      other_signers: [],
      end_replacement_by: [],
      grant_by: [{ id: 9, name: "Демо Хранителев" }],
    };
    documentIs("contract");
    server.use(
      http.get("*/api/v1/eds/signing-approvals", () =>
        HttpResponse.json({
          items: [
            { ...ROW, action: "sign", step: "Подписать", signature_bar: refused ? bar : null },
          ],
        }),
      ),
      http.get("*/capabilities/holders", () => HttpResponse.json({ known: true, items: [] })),
      http.post("*/api/v1/eds/signing-approvals/:id/decision", () => {
        refused = true;
        return HttpResponse.json(
          { code: "CONFLICT", message: "x", details: { reason: "own_deputy_visa" } },
          { status: 409 },
        );
      }),
    );
    const onClose = vi.fn();
    renderUi(<SigningDecision id={ID} onClose={onClose} />);
    fireEvent.click(await screen.findByRole("button", { name: "Подписать" }));
    fireEvent.click(
      within(await screen.findByRole("dialog", { name: /^Подписать / })).getByRole("button", {
        name: "Подписать",
      }),
    );

    const note = await screen.findByTestId("signature-bar");
    expect(note).toHaveTextContent("визу за Демо Бухгалтеров");
    expect(screen.queryByRole("button", { name: "Подписать" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отказать" })).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("SIGN-DEPUTY-3: what the signing window says about a replacement", () => {
  const marked = () => {
    server.use(
      http.get("*/api/v1/eds/signing-approvals/:id/document", () =>
        HttpResponse.json({
          kind: "contract",
          number: "X-1",
          client_name: "ООО Клиент",
          deal_number: null,
          client_receives: {
            code: "contract_waits",
            title: "Договор ждёт вашей подписи",
            attachment_pdf: false,
            recipients: [{ name: "Клиент Пример", channels: ["cabinet"] }],
            reaches_nobody: false,
          },
        }),
      ),
    );
  };

  it("задача у заместителя: сказано у кого, подписать можно и самому", async () => {
    listWith({ action: "sign", step: "Подписать", held_by: "Демо Заместителев" });
    documentIs("contract");
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    expect(await screen.findByTestId("signing-held")).toHaveTextContent(
      "Задача у заместителя: Демо Заместителев. Подписать можете и вы.",
    );
    expect(screen.getByRole("button", { name: "Подписать" })).toBeInTheDocument();
  });

  it("подписать нельзя, а задача у заместителя: «подписать можете и вы» не говорится", async () => {
    const person = { id: 6, name: "Демо Бухгалтеров" };
    listWith({
      action: "sign",
      step: "Подписать",
      held_by: "Демо Заместителев",
      signature_bar: {
        signer: { id: 3, name: "Демо Директоров" },
        visas_for: [person],
        own_visa_by: [],
        other_signers: [],
        end_replacement_by: [],
        grant_by: [],
        deputy_signs: { id: 4, name: "Демо Заместителев" },
      },
    });
    documentIs("contract");
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    expect(await screen.findByTestId("signature-bar")).toHaveTextContent(
      "Подписывает заместитель: Демо Заместителев.",
    );
    expect(screen.queryByTestId("signing-held")).toBeNull();
  });

  it("перед визой за другого: после неё подписать этот документ будет нельзя", async () => {
    listWith({ action: "visa", step: "Виза бухгалтера", visa_bars_signature: true });
    documentIs("contract");
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    expect(await screen.findByTestId("visa-bars-signature")).toHaveTextContent(
      "После этой визы вы не сможете подписать этот документ.",
    );
  });

  it.each([
    [false, true],
    [true, false],
  ])("подписать нельзя (%s): «что увидит клиент» показано — %s", async (barred, shown) => {
    const person = { id: 6, name: "Демо Бухгалтеров" };
    listWith({
      action: "sign",
      step: "Подписать",
      signature_bar: barred
        ? {
            signer: { id: 3, name: "Демо Директоров" },
            visas_for: [person],
            own_visa_by: [],
            other_signers: [],
            end_replacement_by: [],
            grant_by: [],
          }
        : null,
    });
    documentIs("contract");
    marked();
    renderUi(<SigningDecision id={ID} onClose={() => undefined} />);
    expect(await screen.findByText("ООО Клиент")).toBeInTheDocument();
    expect(screen.queryByText(/ждёт вашей подписи/) !== null).toBe(shown);
  });
});

describe("SIGN-NEXT-2: a decided row leads to the document", () => {
  const list = "*/api/v1/eds/signing-approvals";

  function decided(deal: string | null) {
    server.use(
      http.get(list, () => HttpResponse.json({ items: [] })),
      http.get("*/api/v1/eds/signing-approvals/:id/document", () =>
        HttpResponse.json({ kind: "contract", number: "X-1", client_name: "A", deal_number: deal }),
      ),
    );
  }

  it("opens the project card instead of refusing", async () => {
    decided("ПР-2026/031");
    const onClose = vi.fn();
    renderUi(<SigningDecision id={ID} onClose={onClose} />);
    await vi.waitFor(() => {
      expect(screen.getByTestId("where").textContent).toBe(
        `/eds/projects/${encodeURIComponent("ПР-2026/031")}`,
      );
    });
    expect(screen.queryByText("Уже решено.")).toBeNull();
  });

  it("without the right to read projects says once that it is decided", async () => {
    decided("ПР-2026/031");
    const onClose = vi.fn();
    renderUi(<SigningDecision id={ID} onClose={onClose} />, null);
    expect(await screen.findByText("Уже решено.")).toBeInTheDocument();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("one event, one message: a parent that re-renders with a new callback does not repeat it", async () => {
    decided(null);
    let closed = 0;
    function Parent() {
      const [, setTick] = useState(0);
      return (
        <SigningDecision
          id={ID}
          onClose={() => {
            closed += 1;
            if (closed < 4) setTick((tick) => tick + 1);
          }}
        />
      );
    }
    renderUi(<Parent />);
    expect(await screen.findByText("Уже решено.")).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(screen.getAllByText("Уже решено.")).toHaveLength(1);
    expect(closed).toBe(1);
  });
});

describe("SIGN-NEXT-2: the window held by the project card never stays armed", () => {
  const list = "*/api/v1/eds/signing-approvals";

  // The same state the project card keeps
  function Card() {
    const [signingId, setSigningId] = useState<string | null>(null);
    const close = useCallback(() => {
      setSigningId(null);
    }, []);
    return (
      <>
        <button
          type="button"
          onClick={() => {
            setSigningId(ID);
          }}
        >
          open
        </button>
        <output data-testid="held">{signingId ?? "none"}</output>
        <SigningDecision id={signingId} onClose={close} onCard />
      </>
    );
  }

  it("a colleague decided first: one message, the window is closed, the next press asks again", async () => {
    let asked = 0;
    let waiting = false;
    server.use(
      http.get("*/api/v1/eds/signing-approvals/:id/document", () =>
        HttpResponse.json({
          kind: "contract",
          number: "X-1",
          client_name: "A",
          deal_number: "ПР-2026/031",
        }),
      ),
      http.get(list, () => {
        asked += 1;
        return HttpResponse.json({
          items: waiting ? [{ ...ROW, action: "visa", step: "s" }] : [],
        });
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderUi(
      <QueryClientProvider client={client}>
        <Card />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    expect(await screen.findByText("Уже решено.")).toBeInTheDocument();
    expect(screen.getAllByText("Уже решено.")).toHaveLength(1);
    expect(screen.getByTestId("held")).toHaveTextContent("none");
    expect(screen.getByTestId("where")).toHaveTextContent("/dashboard/queue");

    const first = asked;
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    await vi.waitFor(() => {
      expect(asked).toBeGreaterThan(first);
      expect(screen.getByTestId("held")).toHaveTextContent("none");
    });

    // the route becomes mine again and the list is read again: nothing opens by itself
    waiting = true;
    await client.invalidateQueries();
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("подписант замещён (SIGN-DEPUTY-3): заместитель видит, что подписывает только он, а решать ему нечего", async () => {
    listWith({
      action: "sign",
      step: "Подписать",
      block: {
        signer: { id: 3, name: "Демо Директоров" },
        deputy: { id: 4, name: "Демо Заместителев" },
        until: "2026-12-31",
        cause: "no_authority",
        grant_by: [{ id: 9, name: "Демо Хранителев" }],
      },
    });
    server.use(
      http.get("*/capabilities/holders", () => HttpResponse.json({ known: true, items: [] })),
    );
    renderUi(<SigningDecision id={ID} onClose={vi.fn()} />);

    const note = await screen.findByTestId("signing-block");
    expect(note).toHaveTextContent("Подписать может только Демо Директоров");
    expect(note).toHaveTextContent("У заместителя Демо Заместителев нет права подписи");
    expect(note).toHaveTextContent("может: Демо Хранителев");
    expect(screen.queryByRole("button", { name: "Подписать" })).not.toBeInTheDocument();
  });
});
