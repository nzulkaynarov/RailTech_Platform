import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { forgetStepUp } from "../../shared/api/stepUp";
import type { Employee } from "../../shared/api/generated/model";
import { ref } from "../../test/roles";
import { server } from "../../test/server";
import { renderUi } from "../../test/renderUi";
import { DisableEmployee } from "../assign-role/DisableEmployee";
import { ResendInvite } from "../invite-employee/ResendInvite";
import { ResetPassword } from "../reset-password/ResetPassword";
import { ResetSecondFactor } from "../reset-second-factor/ResetSecondFactor";

const employee: Employee = {
  id: "11",
  name: "Анна Демова",
  initials: "АД",
  email: "anna@demo.example",
  roles: [ref("MANAGER")],
  access: { crm: true, erp: true },
  status: "active",
  telegram_linked: false,
  telegram: "not_linked",
  erp_sync: "ok",
};

/** Заголовки свежего кода, с которыми действие доходило до сервера. */
let tokens: (string | null)[] = [];

function guarded(path: string, method: "post" | "patch", ok: () => Response) {
  return http[method](path, ({ request }) => {
    const token = request.headers.get("x-step-up-token");
    tokens.push(token);
    if (token === "fresh") return ok();
    return HttpResponse.json(
      {
        code: "STEP_UP_REQUIRED",
        message: "Введите свежий код.",
        details: { reason: "step_up_required" },
      },
      { status: 403 },
    );
  });
}

async function confirmCode() {
  const code = await screen.findByLabelText("Код из приложения или резервный");
  fireEvent.change(code, { target: { value: "123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить" }));
  await waitFor(() => {
    expect(tokens).toEqual([null, "fresh"]);
  });
}

const click = (name: string) => {
  fireEvent.click(screen.getByRole("button", { name }));
};

beforeEach(() => {
  tokens = [];
  forgetStepUp();
  server.use(
    http.post("*/me/second-factor/step-up", () =>
      HttpResponse.json({ token: "fresh", expires_in: 300 }),
    ),
    guarded("*/admin/users/:id/temporary-password", "post", () =>
      HttpResponse.json({ employee, temporary_password: "Demo-pass-1" }),
    ),
    guarded("*/admin/users/:id/reset-password/email", "post", () =>
      HttpResponse.json({ email_log_id: "1", status: "queued" }),
    ),
    guarded("*/admin/users/:id/invite", "post", () => HttpResponse.json(employee)),
    guarded(
      "*/admin/users/:id/second-factor/reset",
      "post",
      () => new HttpResponse(null, { status: 204 }),
    ),
    guarded("*/admin/users/:id", "patch", () => HttpResponse.json(employee)),
  );
});

describe("действия с чужим входом спрашивают свежий код и повторяются", () => {
  it("временный пароль", async () => {
    renderUi(<ResetPassword employee={employee} selfId="7" />);
    click("Сбросить пароль");
    fireEvent.click(screen.getByRole("radio", { name: /Временным паролем/ }));
    click("Выдать пароль");
    await confirmCode();
    expect(await screen.findByRole("button", { name: "Готово: пароль передан" })).toBeVisible();
  });

  it("ссылка по почте", async () => {
    renderUi(<ResetPassword employee={employee} selfId="7" />);
    click("Сбросить пароль");
    click("Сбросить и отправить письмо");
    await confirmCode();
  });

  it("приглашение снова", async () => {
    renderUi(<ResendInvite employee={{ ...employee, status: "invited" }} />);
    click("Отправить приглашение снова");
    await confirmCode();
  });

  it("сброс второго фактора", async () => {
    renderUi(<ResetSecondFactor employee={employee} selfId="7" />);
    click("Сбросить второй фактор");
    const group = screen.getByRole("group");
    fireEvent.change(within(group).getByRole("textbox"), { target: { value: "потерян" } });
    click("Сбросить");
    await confirmCode();
  });

  it("включение сотрудника", async () => {
    renderUi(
      <DisableEmployee
        employee={{ ...employee, status: "disabled" }}
        selfId="7"
        otherActiveAdmins={1}
      />,
    );
    click("Включить сотрудника");
    click("Включить");
    await confirmCode();
  });
});
