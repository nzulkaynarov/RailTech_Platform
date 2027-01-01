import { fireEvent, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { AccessMail, Employee } from "../../shared/api/generated/model";
import { server } from "../../test/server";
import { renderUi } from "../../test/renderUi";
import { AccessMailState } from "./AccessMailState";

const employee: Employee = {
  id: "101",
  name: "Новый Сотрудник",
  initials: "НС",
  email: "new@demo.example",
  roles: [],
  access: { crm: true, erp: false },
  status: "invited",
  telegram_linked: false,
  telegram: "not_linked",
  erp_sync: "not_applicable",
};

function show(mail: AccessMail) {
  renderUi(<AccessMailState employee={employee} mail={mail} />);
}

describe("Письмо сотруднику со ссылкой входа (SEND-TRUE-1)", () => {
  it("в отправке — без кнопки", () => {
    show({ kind: "invite", state: "queued", reason: null });

    expect(screen.getByText("Приглашение · Поставлено в отправку")).toBeVisible();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it.each([
    ["invite", "*/admin/users/:id/invite", "Приглашение", "Приглашение поставлено в отправку"],
    [
      "password_reset",
      "*/admin/users/:id/reset-password/email",
      "Сброс пароля",
      "Письмо со ссылкой поставлено в отправку на",
    ],
  ] as const)("%s не доставлено — повтор тем же действием", async (kind, path, label, toast) => {
    let calls = 0;
    server.use(
      http.post(path, () => {
        calls += 1;
        return HttpResponse.json({ ...employee, email_log_id: 1, status: "queued" });
      }),
    );
    show({ kind, state: "failed", reason: "unreachable" });

    expect(screen.getByText(`${label} · Не дошло. Почтовый сервер не отвечает`)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Отправить ещё раз" }));

    expect(await screen.findByText(new RegExp(toast))).toBeVisible();
    await waitFor(() => {
      expect(calls).toBe(1);
    });
  });

  it("срок ссылки прошёл — об этом и сказано, с повтором, а не «принято»", () => {
    show({ kind: "invite", state: "sent", reason: null, link_expired: true });

    expect(screen.getByText("Приглашение · Срок ссылки истёк")).toBeVisible();
    expect(screen.queryByText(/Принято почтовым сервером/)).toBeNull();
    expect(screen.getByRole("button", { name: "Отправить ещё раз" })).toBeEnabled();
  });
});
