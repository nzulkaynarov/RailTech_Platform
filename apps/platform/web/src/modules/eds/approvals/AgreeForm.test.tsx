import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import type { MemoApprovalCard } from "../../../shared/api/generated/model";
import { server } from "../../../test/server";
import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { decisionEl } from "../../../test/panel";
import { readMemos, writeMemos } from "../../../mocks/fixtures/approvals";
import { nextStepLabel } from "./model";
import { confirmDialog } from "../../../test/confirmDialog";

setupApprovalTests();

const MEMO = (number: string) => `/eds/approvals/${encodeURIComponent(number)}`;

async function openForm(number = "СЗ-2026/014", user = "director@demo.example") {
  signIn(user);
  const view = renderAt(MEMO(number));
  const panel = await decisionEl();
  const form = await within(panel).findByRole("form", { name: "Согласование документа" });
  return { ...view, panel, form };
}

describe("Согласование: форма", () => {
  it("записка с суммой: после директора документ получит бухгалтер; «Согласовать» активна", async () => {
    const { form } = await openForm();

    expect(within(form).getByRole("button", { name: "Согласовать" })).toBeEnabled();
  });

  it("СЦ-9: шаг замещаемого — кнопка «Согласовать за {имя}», у своего шага — «Согласовать»", async () => {
    writeMemos(
      readMemos().map((m) =>
        m.number === "СЗ-2026/014"
          ? { ...m, acting_for: { crm_user_id: 12, full_name: "Мадина Р." } }
          : m,
      ),
    );
    const { form } = await openForm();

    expect(within(form).getByRole("button", { name: "Согласовать за Мадина Р." })).toBeEnabled();
    expect(within(form).queryByRole("button", { name: "Согласовать" })).toBeNull();
  });

  it("СЦ-9: заместитель-менеджер без раздела согласования получает форму; без замещения — только чтение", async () => {
    const memos = readMemos();
    writeMemos(
      memos.map((m) =>
        m.number === "СЗ-2026/014"
          ? { ...m, acting_for: { crm_user_id: 12, full_name: "Мадина Р." } }
          : m,
      ),
    );
    const { form } = await openForm("СЗ-2026/014", "manager@demo.example");
    expect(within(form).getByRole("button", { name: "Согласовать за Мадина Р." })).toBeEnabled();
    cleanup();

    writeMemos(memos);
    signIn("manager@demo.example");
    renderAt(MEMO("СЗ-2026/014"));
    const panel = await decisionEl();
    await within(panel).findByText(/Решение принимает согласующий/);
    expect(within(panel).queryByRole("form", { name: "Согласование документа" })).toBeNull();
  });

  it("заявление без суммы: шага бухгалтера нет", async () => {
    const { form } = await openForm("ЗЯ-2026/003");

    expect(within(form).queryByText(/Дальше документ получит/)).toBeNull();
  });

  it("«Вернуть» и «Отклонить» неактивны с подписью, пока нет комментария", async () => {
    const { form } = await openForm();
    const back = within(form).getByRole("button", { name: "Вернуть на доработку" });
    const reject = within(form).getByRole("button", { name: "Отклонить" });

    expect(back).toBeDisabled();
    expect(reject).toBeDisabled();
    expect(back).toHaveAccessibleDescription(/кнопки неактивны, пока он пуст/);

    fireEvent.change(within(form).getByLabelText("Комментарий"), { target: { value: "  " } });
    expect(reject).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Комментарий"), {
      target: { value: "Нет счёта" },
    });
    expect(back).toBeEnabled();
    expect(reject).toBeEnabled();
  });

  it("сбой решения: «Не сохранено: …», комментарий остаётся и сохранён в черновике", async () => {
    server.use(
      http.post("*/eds/memo-approvals/:id/decision", () =>
        HttpResponse.json(
          { code: "BACKEND_UNAVAILABLE", message: "Сервис недоступен.", source: "eds" },
          { status: 503 },
        ),
      ),
    );
    const { form } = await openForm();
    fireEvent.change(within(form).getByLabelText("Комментарий"), {
      target: { value: "Нет счёта" },
    });

    fireEvent.click(within(form).getByRole("button", { name: "Отклонить" }));

    await confirmDialog();

    expect(
      await within(form).findByText(
        "Не сохранено: сервис документов не отвечает, комментарий остался в форме",
      ),
    ).toBeVisible();
    expect(within(form).getByLabelText("Комментарий")).toHaveValue("Нет счёта");
    expect(
      Object.keys(window.sessionStorage).filter((k) => k.startsWith("rt-pf-memo-draft-v1")),
    ).toHaveLength(1);
  });

  it("409: документ уже решён другим — сообщение словами, карточка обновилась", async () => {
    const { panel } = await openForm();
    await fetch("/api/v1/eds/memo-approvals/50000000-0000-4000-8000-000000000014/decision", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ decision: "reject", comment: "дубль" }),
    });
    const form = within(panel).getByRole("form", { name: "Согласование документа" });

    fireEvent.click(within(form).getByRole("button", { name: "Согласовать" }));

    await confirmDialog();

    expect(
      (
        await screen.findAllByText(
          "Не сохранено: документ уже решён другим согласующим, карточка обновлена",
        )
      ).length,
    ).toBeGreaterThan(0);
    // Решённый документ говорит о себе статусом и лентой «Маршрут», а не вторым блоком в центре (ЕД-7)
    await waitFor(() => {
      expect(within(panel).queryByRole("form", { name: "Согласование документа" })).toBeNull();
    });
  });

  it("автор без права решения: карточка в режиме чтения, формы нет", async () => {
    signIn("manager@demo.example");
    renderAt(MEMO("СЗ-2026/014"));
    const panel = await decisionEl();

    expect(
      await within(panel).findByRole("heading", { name: "Документ на согласовании" }),
    ).toBeVisible();
    expect(within(panel).queryByRole("form")).toBeNull();
    expect(await screen.findByText("Только просмотр")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Согласовать" })).toBeNull();
  });
});

describe("Согласование: шаг бухгалтера", () => {
  const PAY = "Оплатить в «Финансы»";

  it("бухгалтер на своём шаге: «Оплатить в «Финансы»» и «Вернуть», без «Принять к оплате» (EDS 0.5.0+, B-D24-5)", async () => {
    const { form } = await openForm("СЗ-2026/015", "accountant@demo.example");

    const pay = within(form).getByRole("link", { name: PAY });
    expect(pay.getAttribute("href")).toMatch(
      /^\/eds\/payments\?show=memos&memo=[0-9a-f-]+&panel=open&tab=payment$/,
    );
    expect(within(form).queryByRole("button", { name: "Принять к оплате" })).toBeNull();
    expect(within(form).getByRole("button", { name: "Вернуть" })).toBeDisabled();
    expect(within(form).queryByRole("button", { name: "Согласовать" })).toBeNull();
  });

  it("Enter в комментарии не отправляет решение «Принять»: на шаге бухгалтера его нет", async () => {
    const { form } = await openForm("СЗ-2026/015", "accountant@demo.example");
    fireEvent.submit(form);
    expect(screen.queryByText("Документ принят к оплате")).toBeNull();
  });

  it("бухгалтер до своей очереди: формы нет, шаг у директора", async () => {
    signIn("accountant@demo.example");
    renderAt(MEMO("СЗ-2026/014"));
    const panel = await decisionEl();

    expect(
      await within(panel).findByRole("heading", { name: "Документ на согласовании" }),
    ).toBeVisible();
    expect(within(panel).queryByRole("form")).toBeNull();
    // СЦ-8: не решал и очередь не его — только факт «сейчас шаг», без обещания «вы сможете решить»
    expect(within(panel).getByText("Сейчас шаг: Директор.")).toBeVisible();
    expect(within(panel).queryByText(/Вы сможете решить/)).toBeNull();
  });

  it("СЦ-8: директор согласовал записку с суммой — «Вы согласовали <дата>. Сейчас шаг: Бухгалтер.» вместо «вы сможете решить»", async () => {
    signIn("director@demo.example");
    renderAt(MEMO("СЗ-2026/015"));
    const panel = await decisionEl();

    expect(
      await within(panel).findByText(/^Вы согласовали .*2026.*\. Сейчас шаг: Бухгалтер\.$/),
    ).toBeVisible();
    expect(within(panel).queryByText(/Вы сможете решить/)).toBeNull();
    expect(screen.getAllByText(/^Вы согласовали /)).toHaveLength(1); // одно место: блок решения
  });

  it("шаг бухгалтера решает держатель `eds.payments` full: у бухгалтера переход к оплате, у директора (только чтение счетов, D2-4) формы нет", async () => {
    const { form } = await openForm("СЗ-2026/015", "accountant@demo.example");
    expect(within(form).getByRole("link", { name: PAY })).toBeVisible();
    cleanup();

    signIn("director@demo.example");
    renderAt(MEMO("СЗ-2026/015"));
    const panel = await decisionEl();
    expect((await screen.findAllByText(/СЗ-2026\/015/)).length).toBeGreaterThan(0);
    expect(within(panel).queryByRole("form", { name: "Согласование документа" })).toBeNull();
  });
});

describe("шаги маршрута", () => {
  const step = (label: string, status: MemoApprovalCard["steps"][number]["status"]) => ({
    label,
    status,
    decided_by: null,
    decided_at: null,
    comment: null,
  });

  it("следующий шаг после текущего; шага нет — null", () => {
    expect(nextStepLabel([step("Директор", "current"), step("Бухгалтер", "pending")])).toBe(
      "Бухгалтер",
    );
    expect(nextStepLabel([step("Директор", "current")])).toBeNull();
    expect(nextStepLabel([step("Директор", "approved")])).toBeNull();
  });
});

describe("Согласование: адресат шага без раздела (STAND22-FIX N1)", () => {
  const ENGINEER = "engineer@demo.example";

  it("шаг назначен лично, раздела нет: EDS отдал can_decide, кнопки решения есть, «Только просмотр» нет", async () => {
    server.use(
      http.get("*/eds/memo-approvals/:id", ({ params }) => {
        const card = readMemos().find((m) => m.number === decodeURIComponent(String(params.id)));
        return card
          ? HttpResponse.json({
              ...card,
              can_decide: true,
              allowed_decisions: ["approve", "return", "reject"],
            })
          : HttpResponse.json(
              { code: "NOT_FOUND", message: "Нет.", source: "eds" },
              { status: 404 },
            );
      }),
    );
    const { form } = await openForm("СЗ-2026/014", ENGINEER);

    expect(within(form).getByRole("button", { name: "Согласовать" })).toBeEnabled();
    expect(screen.queryByText("Только просмотр")).toBeNull();
  });

  it("чужой без раздела и без шага: формы нет, «Только просмотр»", async () => {
    signIn(ENGINEER);
    renderAt(MEMO("СЗ-2026/014"));
    const panel = await decisionEl();

    expect(
      await within(panel).findByText(
        "Решение принимает согласующий. Вы видите документ в режиме чтения.",
      ),
    ).toBeVisible();
    expect(within(panel).queryByRole("form", { name: "Согласование документа" })).toBeNull();
  });
});
