import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { readDocLinks } from "../../../mocks/fixtures/projects";
import { confirmDialog } from "../../../test/confirmDialog";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";
import { server } from "../../../test/server";

// ДК-3б: «Ссылка клиента на документ» в карточке проекта — у договора, счёта и акта; отзыв — у того, кто их отправляет.
setupProjectTests();

const PR97 = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function open(user: string) {
  signIn(user);
  renderAt(PR97);
  await screen.findByRole("region", { name: "Документы проекта" });
}

/** Блоки «Ссылка клиента на документ» — по одному на договор, счёт и акт (порядок строк документов). */
async function blocks(count = 3): Promise<[HTMLElement, HTMLElement, HTMLElement]> {
  await waitFor(() => {
    expect(screen.getAllByRole("heading", { name: "Ссылка клиента на документ" })).toHaveLength(
      count,
    );
  });
  const cards = screen
    .getAllByRole("heading", { name: "Ссылка клиента на документ" })
    .map((h) => h.closest<HTMLElement>(".ant-card"));
  const [contract, invoice, act] = cards;
  if (!contract || !invoice || !act) throw new Error("нет блока ссылки у договора, счёта или акта");
  return [contract, invoice, act];
}

describe("Ссылка клиента на договор, счёт и акт", () => {
  it("бухгалтер видит у каждого документа получателей без полного адреса и открытие", async () => {
    await open("accountant@demo.example");
    const [contract, invoice, act] = await blocks();
    // договор: два получателя, один открывал, второй нет
    expect(within(contract).getByText("Получатель — d***@demo-signal.example.")).toBeVisible();
    expect(within(contract).getByText("Получатель — b***@demo-signal.example.")).toBeVisible();
    expect(within(contract).getByText(/Клиент открывал: /)).toBeVisible();
    expect(within(contract).getByText("Клиент ещё не открывал.")).toBeVisible();
    expect(within(invoice).getByText("Клиент ещё не открывал.")).toBeVisible();
    expect(within(act).getByText(/Клиент открывал: /)).toBeVisible();
    expect(document.body.textContent).not.toMatch(/[a-z]{2,}@demo-signal/);
  });

  it("отзыв гасит ссылки только этого документа, после одного подтверждения", async () => {
    await open("accountant@demo.example");
    const [contract, invoice, act] = await blocks();

    fireEvent.click(within(invoice).getByRole("button", { name: "Отозвать ссылку" }));
    expect(
      await screen.findByRole("dialog", { name: "Отозвать ссылку на счёт?" }),
    ).toBeInTheDocument();
    await confirmDialog();

    expect(
      await within(invoice).findByText(/Ссылка отозвана: клиент по ней ничего не откроет/),
    ).toBeVisible();
    expect(within(invoice).queryByRole("button", { name: "Отозвать ссылку" })).toBeNull();
    // договор и акт — не тронуты
    expect(within(contract).getByRole("button", { name: "Отозвать ссылку" })).toBeVisible();
    expect(within(act).getByRole("button", { name: "Отозвать ссылку" })).toBeVisible();
    expect(readDocLinks("invoice", 4401).map((l) => l.state)).toEqual(["revoked"]);
    expect(readDocLinks("contract", 301).map((l) => l.state)).toEqual(["active", "active"]);
  });

  it("WAY-OUT-3: после отзыва блок называет кнопку в строке документа и свою не ставит", async () => {
    await open("accountant@demo.example");
    const [, invoice] = await blocks();
    fireEvent.click(within(invoice).getByRole("button", { name: "Отозвать ссылку" }));
    await confirmDialog();

    expect(
      await within(invoice).findByText(/«Отправить повторно» в строке документа выше/),
    ).toBeVisible();
    expect(within(invoice).queryByRole("button")).toBeNull();
  });

  it("отказ в подтверждении ничего не отзывает", async () => {
    await open("accountant@demo.example");
    const [contract] = await blocks();
    fireEvent.click(within(contract).getByRole("button", { name: "Отозвать ссылку" }));
    fireEvent.click(await screen.findByRole("button", { name: "Отмена" }));
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(readDocLinks("contract", 301).map((l) => l.state)).toEqual(["active", "active"]);
  });

  it("СНАБ-1: права на отзыв сняли — отказ называет причину, а кнопка после обновления пропадает", async () => {
    await open("accountant@demo.example");
    const [contract] = await blocks();
    let asked = 0;
    server.use(
      http.post("*/eds/projects/:ref/documents/contract/:docId/revoke-links", () =>
        HttpResponse.json(
          {
            code: "FORBIDDEN",
            message: "Действие не положено вашей роли.",
            source: "erp",
            details: {
              backend_status: 403,
              backend_code: "ROLE_NOT_PERMITTED",
              reason: "role_not_permitted",
            },
          },
          { status: 403 },
        ),
      ),
      http.get("*/eds/projects/:ref/documents/contract/:docId/client-links", () => {
        asked += 1;
        return HttpResponse.json({ links: [], can_revoke: false });
      }),
    );
    fireEvent.click(within(contract).getByRole("button", { name: "Отозвать ссылку" }));
    fireEvent.click(await screen.findByRole("button", { name: "Отозвать" }));
    expect(
      await screen.findByText(/^Не удалось отозвать ссылку: у вас нет такой возможности\./),
    ).toBeVisible();
    await waitFor(() => {
      expect(asked).toBeGreaterThan(0);
    });
  });

  it("сотрудник без права отправлять документы блока не видит", async () => {
    await open("engineer@demo.example");
    await waitFor(() => {
      expect(screen.getByText("ДОГ-2026/097")).toBeVisible();
    });
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(screen.queryByRole("heading", { name: "Ссылка клиента на документ" })).toBeNull();
  });

  it("истёкшая и отозванная ссылки — короткая строка состояния без кнопки", async () => {
    server.use(
      http.get("*/eds/projects/:ref/documents/contract/:docId/client-links", () =>
        HttpResponse.json({
          links: [
            {
              recipient_hint: "d***@demo-signal.example",
              sent_at: "2026-09-01T10:00:00+05:00",
              first_opened_at: null,
              last_opened_at: null,
              expires_at: "2026-10-01T10:00:00+05:00",
              state: "expired",
            },
          ],
          can_revoke: false,
        }),
      ),
    );
    await open("accountant@demo.example");
    const [contract] = await blocks();
    expect(within(contract).getByText("Срок ссылки вышел.")).toBeVisible();
    expect(within(contract).queryByRole("button")).toBeNull();
  });

  it("сбой загрузки не прячет блок: строка ошибки и «Повторить»", async () => {
    let fail = true;
    server.use(
      http.get("*/eds/projects/:ref/documents/contract/:docId/client-links", () =>
        fail
          ? HttpResponse.json({ code: "BACKEND_UNAVAILABLE", message: "x" }, { status: 503 })
          : HttpResponse.json({ links: [], can_revoke: false }),
      ),
    );
    await open("accountant@demo.example");
    const alert = await screen.findByText("Не удалось загрузить ссылки клиента.");
    expect(alert).toBeVisible();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    await waitFor(() => {
      expect(screen.queryByText("Не удалось загрузить ссылки клиента.")).toBeNull();
    });
  });

  it("OUT-D: до получателя не дошло — причина в блоке, оговорка в строке, повтор один — в строке", async () => {
    window.localStorage.setItem("rt-pf-mock-link-failed", "on");
    await open("accountant@demo.example");
    const [, invoice] = await blocks();
    expect(within(invoice).getByText("Не дошло: мессенджер не подключён.")).toBeVisible();
    // ссылка при отказе бота действует: её можно отозвать, а второй кнопки повтора в блоке нет
    expect(within(invoice).getByRole("button", { name: "Отозвать ссылку" })).toBeVisible();
    expect(within(invoice).queryByRole("button", { name: /Отправить/ })).toBeNull();
    expect(screen.getByText("Дошло не до всех.")).toBeVisible();
    window.localStorage.removeItem("rt-pf-mock-link-failed");
  });
});
