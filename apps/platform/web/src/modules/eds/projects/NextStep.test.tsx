import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import {
  type ProjectState,
  readProjects,
  toCard,
  writeProject,
} from "../../../mocks/fixtures/projects";
import { buildMe, readSession } from "../../../mocks/mockSession";
import { server } from "../../../test/server";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const PR97 = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function execution() {
  const heading = await screen.findByRole("heading", { name: "Исполнение" });
  return heading.closest(".ant-card") as HTMLElement;
}

function patch(change: (p: ProjectState) => Partial<ProjectState>) {
  const found = readProjects().find((p) => p.id === 97);
  if (!found) throw new Error("нет проекта 97");
  writeProject({ ...found, ...change(found) });
}

/** SHIP-NEXT-1: следующий шаг поставки — первой строкой «Исполнения». */
describe("Проект: следующий шаг после отгрузки", () => {
  it("подсказка с действием стоит первой в блоке, выше статуса отгрузки", async () => {
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    const next = await within(card).findByTestId("project-next-step");
    expect(next).toHaveTextContent("Следующий шаг — отметить отправку «В пути»");
    expect(within(next).getByRole("button", { name: "Отправлено, в пути" })).toBeVisible();
    const shipment = within(card).getByRole("region", { name: "Отгрузка" });
    expect(next.compareDocumentPosition(shipment) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("ссылка из «Задач» (?mark=) открывает окно отметки сразу", async () => {
    signIn("supply@demo.example");
    renderAt(`${PR97}?mark=in_transit`);
    expect(
      await screen.findByRole("form", { name: "Отправлено клиенту, в пути" }),
    ).toBeInTheDocument();
  });

  it("после отказа 409 карточка перечитывается под окном, причина и ссылка остаются", async () => {
    server.use(
      http.post("*/eds/projects/:ref/delivery", () => {
        // пока окно было открыто, договор отменили: сервер отказывает и отдаёт уже другое состояние
        window.localStorage.setItem("rt-pf-mock-contract-needed", "on");
        return HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Отгрузка и отметки ждут: нужно отметить договор подписанным.",
            details: { reason: "contract_not_signed" },
            next: { action: "open", target: "/eds/projects/PR-97" },
          },
          { status: 409 },
        );
      }),
    );
    signIn("supply@demo.example");
    renderAt(`${PR97}?mark=in_transit`);
    await screen.findByRole("form", { name: "Отправлено клиенту, в пути" });
    const save = screen.getByRole("button", { name: "Сохранить" });
    fireEvent.click(save);
    await waitFor(() => {
      expect(save).toBeDisabled();
    });
    const dialog = screen.getByRole("dialog");
    await waitFor(() => {
      expect(dialog).toHaveTextContent("нужно отметить договор подписанным");
    });
    expect(within(dialog).getByRole("link", { name: "Открыть проект" })).toHaveAttribute(
      "href",
      "/eds/projects/PR-97",
    );
    expect(dialog).toHaveTextContent("Закройте окно");
    // карточка за окном уже показывает новое состояние
    await waitFor(async () => {
      expect(await execution()).toHaveTextContent("Отгрузка — после подписания договора");
    });
    window.localStorage.removeItem("rt-pf-mock-contract-needed");
  });

  it("счёт не выставлен — названо, кто выставляет", async () => {
    window.localStorage.setItem("rt-pf-mock-invoice-needed", "on");
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    const next = await within(card).findByTestId("project-next-step");
    expect(next).toHaveTextContent("после выставления счёта. Счёт выставляют:");
    expect(within(next).queryByRole("button")).not.toBeInTheDocument();
    window.localStorage.removeItem("rt-pf-mock-invoice-needed");
  });

  it("договор не подписан — ждём подписи, отгрузку не предлагают", async () => {
    window.localStorage.setItem("rt-pf-mock-contract-needed", "on");
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    const next = await within(card).findByTestId("project-next-step");
    expect(next).toHaveTextContent(
      "Отгрузка — после подписания договора. Подписанным договор отмечают:",
    );
    expect(within(next).queryByRole("link", { name: /отгрузк/i })).not.toBeInTheDocument();
    expect(within(next).queryByRole("button")).not.toBeInTheDocument();
    window.localStorage.removeItem("rt-pf-mock-contract-needed");
  });

  it("после доставки — одна кнопка «Клиент принял» и без «Если срок изменится»", async () => {
    patch((p) => ({
      fulfillment: p.fulfillment && {
        ...p.fulfillment,
        status: "DELIVERED",
        status_name: "Доставлено",
        delivered_at: "2026-11-25T10:00:00+05:00",
      },
      lines: (p.lines ?? []).slice(0, 1).map((line) => ({ ...line, status: "delivered" })),
    }));
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    const next = await within(card).findByTestId("project-next-step");
    expect(next).toHaveTextContent("клиент принимает поставку");
    expect(within(card).getAllByRole("button", { name: /Клиент принял/ })).toHaveLength(1);
    expect(card).not.toHaveTextContent("Если");
  });

  it("доставлено две позиции — «Клиент принял» одна, у строк — «Принять позицию»", async () => {
    patch((p) => ({
      fulfillment: p.fulfillment && {
        ...p.fulfillment,
        status: "DELIVERED",
        status_name: "Доставлено",
        delivered_at: "2026-11-25T10:00:00+05:00",
      },
      lines: (p.lines ?? []).map((line) => ({ ...line, status: "delivered" })),
    }));
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    await within(card).findByTestId("project-next-step");
    expect(within(card).getAllByRole("button", { name: "Клиент принял" })).toHaveLength(1);
    expect(within(card).getAllByRole("button", { name: /^Принять позицию/ })).toHaveLength(2);
  });

  it("отказ 409 на «Клиент принял»: карточка перечитывается, окно с причиной остаётся", async () => {
    const delivered = (status: string) => {
      patch((p) => ({
        fulfillment: p.fulfillment && {
          ...p.fulfillment,
          status: "DELIVERED",
          status_name: "Доставлено",
          delivered_at: "2026-11-25T10:00:00+05:00",
        },
        lines: (p.lines ?? []).slice(0, 1).map((line) => ({ ...line, status })),
      }));
    };
    delivered("delivered");
    server.use(
      http.post("*/eds/projects/:ref/delivery/client", () => {
        // клиент успел принять сам, пока сотрудник заполнял окно
        delivered("accepted");
        return HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Приёмка по этой поставке уже записана.",
            details: {
              reason: "delivery_line_already_accepted",
              by: "Иван Петров",
              side: "client",
              at: "2026-09-27T10:15:00+05:00",
            },
          },
          { status: 409 },
        );
      }),
    );
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    fireEvent.click(await within(card).findByRole("button", { name: /Клиент принял/ }));
    const form = await screen.findByRole("form", { name: /прин/i });
    fireEvent.mouseDown(within(form).getByRole("combobox"));
    fireEvent.click(await screen.findByTitle("телефон"));
    fireEvent.change(within(form).getByRole("textbox", { name: /Кто/ }), {
      target: { value: "Иван Петров" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(screen.getByRole("dialog")).toHaveTextContent(
        "Клиент уже принял это в Кабинете: Иван Петров.",
      );
    });
    await waitFor(async () => {
      expect(
        within(await execution()).queryByRole("button", { name: /Клиент принял/ }),
      ).not.toBeInTheDocument();
    });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("частичная отгрузка: сколько из скольких и все трек-номера", async () => {
    patch((p) => ({
      trackings: ["TRK-1", "TRK-2"],
      fulfillment: p.fulfillment && {
        ...p.fulfillment,
        status: "PENDING",
        tracking_number: "",
        goods_not_shipped: true,
      },
      lines: [
        {
          line_no: 1,
          title: "Подшипник 6205",
          quantity: 10,
          unit: "шт.",
          status: "assembling",
          eta: null,
          shipped_at: null,
          tracking: "",
          shipped_quantity: 7,
        },
      ],
    }));
    signIn("manager@demo.example");
    renderAt(PR97);
    const card = await execution();
    expect(card).toHaveTextContent("отгружено 7 из 10 шт.");
    expect(card).toHaveTextContent("TRK-1, TRK-2");
  });

  const delivered = () => {
    patch((p) => ({
      fulfillment: p.fulfillment && {
        ...p.fulfillment,
        status: "DELIVERED",
        status_name: "Доставлено",
        delivered_at: "2026-11-25T10:00:00+05:00",
      },
      lines: (p.lines ?? []).map((line) => ({ ...line, status: "delivered" })),
    }));
  };

  it("после доставки без права отмечать: следующий шаг, кого ждём и кто записывает", async () => {
    delivered();
    signIn("manager@demo.example");
    renderAt(PR97);
    const card = await execution();
    const next = await within(card).findByTestId("project-next-step");
    expect(next).toHaveTextContent("клиент принимает поставку");
    expect(next).toHaveTextContent("Ждём: приёмку клиентом");
    expect(next).toHaveTextContent("Приёмку со слов клиента записывают:");
    expect(within(next).queryByRole("button")).not.toBeInTheDocument();
  });

  it("выполненный проект приёмки не ждёт: кнопки остаются, следующий шаг не называется", async () => {
    delivered();
    patch((p) => ({
      invoices: p.invoices.map((invoice) => ({ ...invoice, status: "paid" })),
      act: p.act && { ...p.act, status: "signed" },
    }));
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    expect(await within(card).findByRole("button", { name: "Клиент принял" })).toBeVisible();
    expect(card).not.toHaveTextContent("Следующий шаг");
    expect(card).not.toHaveTextContent("Ждём: приёмку клиентом");
  });

  it("имена в «кто может» — без должностей", async () => {
    window.localStorage.setItem("rt-pf-mock-invoice-needed", "on");
    signIn("supply@demo.example");
    renderAt(PR97);
    const next = await within(await execution()).findByTestId("project-next-step");
    expect(next).toHaveTextContent("Счёт выставляют:");
    expect(next.textContent).not.toContain("(");
    window.localStorage.removeItem("rt-pf-mock-invoice-needed");
  });

  it("часть ушла: статус и подсказка говорят об этом", async () => {
    window.localStorage.setItem("rt-pf-mock-goods-partial", "on");
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    const next = await within(card).findByTestId("project-next-step");
    expect(next).toHaveTextContent("Часть товара уже отгружена, остаток в резерве");
    expect(card).toHaveTextContent("Отгружено частично");
    expect(card).not.toHaveTextContent("Ожидает отгрузки");
    window.localStorage.removeItem("rt-pf-mock-goods-partial");
  });

  it("черновик счёта: шаг ведёт на него, второй счёт — не равное действие", async () => {
    window.localStorage.setItem("rt-pf-mock-invoice-needed", "on");
    signIn("all@demo.example");
    renderAt(PR97);
    const card = await execution();
    const draft = readProjects().find((p) => p.id === 97)?.invoices[0];
    const next = await within(card).findByTestId("project-next-step");
    expect(
      within(next).getByRole("link", { name: `Открыть черновик ${draft?.number ?? ""}` }),
    ).toHaveAttribute("href", `/eds/payments/${String(draft?.id)}?panel=open&tab=payment`);
    expect(screen.queryByRole("button", { name: "Выставить счёт…" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Выставить ещё один счёт…" })).toHaveClass(
      "ant-btn-link",
    );
    window.localStorage.removeItem("rt-pf-mock-invoice-needed");
  });

  it("«резерв» ведёт в расчёт только того, у кого есть «Расчёт»; остальным названо, кто открывает (WAY-TAILS-1)", async () => {
    signIn("supply@demo.example");
    const session = readSession();
    const me = session ? buildMe(session) : undefined;
    if (!me) throw new Error("no session");
    const resources: Record<string, string> = { ...me.resources };
    delete resources["erp.calc"];
    server.use(
      http.get("*/me", () => HttpResponse.json({ ...me, resources })),
      http.get("*/me/capability-holders", () =>
        HttpResponse.json({ known: true, items: [{ id: "7", name: "Вера Расчётова" }] }),
      ),
      http.get("*/eds/projects/:ref", () => {
        const source = readProjects().find((p) => p.id === 97);
        if (!source) throw new Error("no project 97");
        return HttpResponse.json({
          ...toCard(source, true),
          delivery_wait: "reserve",
          delivery_can_act: true,
          delivery_closing: null,
          delivery_needs_contract: false,
        });
      }),
    );
    renderAt(PR97);
    const next = await within(await execution()).findByTestId("project-next-step");
    expect(await within(next).findByTestId("ref-who")).toHaveTextContent(
      "Это могут: Вера Расчётова",
    );
    expect(within(next).queryByRole("link")).toBeNull();
  });

  it("окно отметки не спрашивает записанную накладную и не шлёт её", async () => {
    let sent: string | null = null;
    server.use(
      http.post("*/eds/projects/:ref/delivery", async ({ request }) => {
        sent = JSON.stringify(Object.fromEntries(await request.formData()));
        return HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Статус поставки уже изменился.",
            details: { reason: "delivery_transition_not_allowed" },
          },
          { status: 409 },
        );
      }),
    );
    signIn("supply@demo.example");
    renderAt(`${PR97}?mark=in_transit`);
    const form = await screen.findByRole("form", { name: "Отправлено клиенту, в пути" });
    expect(form).toHaveTextContent("Накладная перевозчика уже записана: TRK-4471");
    expect(within(form).queryByRole("textbox", { name: /накладн/i })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(screen.getByRole("dialog")).toHaveTextContent("Закройте окно");
    });
    expect(screen.getByRole("dialog")).not.toHaveTextContent("Обновите страницу");
    expect(sent).not.toBeNull();
    expect(sent).not.toContain("waybill");
  });
});
