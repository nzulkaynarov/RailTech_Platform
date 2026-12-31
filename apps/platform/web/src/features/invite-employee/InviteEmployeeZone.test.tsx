import { fireEvent, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Employee, Zone, ZoneUpdate } from "../../shared/api/generated/model";
import { renderUi } from "../../test/renderUi";
import { ref, rolesHandler } from "../../test/roles";
import { server } from "../../test/server";
import { InviteEmployeeForm } from "./InviteEmployeeForm";

const created: Employee = {
  id: "101",
  name: "Новый Сотрудник",
  initials: "НС",
  email: "new@demo.example",
  roles: [ref("SUPPLY")],
  access: { crm: true, erp: true },
  status: "invited",
  telegram_linked: false,
  telegram: "not_linked",
  erp_sync: "ok",
};

const zone = {
  id: "7",
  code: "docs",
  name: { ru: "Документы", uz: "Hujjatlar", en: "Documents" },
  description: { ru: "", uz: "", en: "" },
  sections: [],
  basis: "",
  active: true,
  problems: [],
  updated_at: "2026-12-01T00:00:00Z",
} satisfies Zone;

let updates: { id: string | readonly string[] | undefined; body: ZoneUpdate }[] = [];

beforeEach(() => {
  updates = [];
  server.use(
    rolesHandler(),
    http.get("*/admin/responsibility-zones", () => HttpResponse.json({ items: [zone] })),
    http.post("*/admin/users/invite", () => HttpResponse.json(created, { status: 201 })),
    http.patch("*/admin/responsibility-zones/:id", async ({ request, params }) => {
      updates.push({ id: params["id"], body: (await request.json()) as ZoneUpdate });
      return HttpResponse.json(zone);
    }),
  );
});

describe("InviteEmployeeForm: зона ответственности", () => {
  it("поле зоны говорит, что ответственным человек становится сразу", async () => {
    renderUi(
      <InviteEmployeeForm
        canAssignZone
        onInvited={vi.fn()}
        onOpenCard={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    expect(
      await screen.findByLabelText("Зона ответственности (необязательно)"),
    ).toHaveAccessibleDescription("Ответственный с момента добавления, ещё до первого входа.");
  });

  it("выбранная зона уходит тем же запросом, что в карточке зоны, с id нового сотрудника", async () => {
    renderUi(
      <InviteEmployeeForm
        canAssignZone
        onInvited={vi.fn()}
        onOpenCard={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    await screen.findByRole("checkbox", { name: /^Менеджер(?!-)/ });
    fireEvent.change(screen.getByLabelText("Имя и фамилия"), {
      target: { value: "Новый Сотрудник" },
    });
    fireEvent.change(screen.getByLabelText("Электронная почта"), {
      target: { value: "new@demo.example" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: /^Снабженец/ }));

    fireEvent.mouseDown(await screen.findByLabelText("Зона ответственности (необязательно)"));
    fireEvent.click(await screen.findByText("Документы"));
    fireEvent.click(screen.getByRole("button", { name: "Отправить приглашение" }));

    await waitFor(() => {
      expect(updates).toEqual([{ id: "7", body: { responsible_id: "101" } }]);
    });
  });

  it("письмо не ушло, сотрудник создан: зона всё равно записывается, а не теряется при сбросе формы", async () => {
    server.use(
      http.post("*/admin/users/invite", () =>
        HttpResponse.json(
          {
            code: "EMAIL_NOT_SENT",
            message: "Письмо не отправлено",
            source: "bff",
            details: { invite: "not_sent", employee_id: "101" },
          },
          { status: 502 },
        ),
      ),
    );
    renderUi(
      <InviteEmployeeForm
        canAssignZone
        onInvited={vi.fn()}
        onOpenCard={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    await screen.findByRole("checkbox", { name: /^Менеджер(?!-)/ });
    fireEvent.change(screen.getByLabelText("Имя и фамилия"), {
      target: { value: "Новый Сотрудник" },
    });
    fireEvent.change(screen.getByLabelText("Электронная почта"), {
      target: { value: "new@demo.example" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: /^Снабженец/ }));
    fireEvent.mouseDown(await screen.findByLabelText("Зона ответственности (необязательно)"));
    fireEvent.click(await screen.findByText("Документы"));
    fireEvent.click(screen.getByRole("button", { name: "Отправить приглашение" }));

    await screen.findByText(/письмо не отправлено/);
    await waitFor(() => {
      expect(updates).toEqual([{ id: "7", body: { responsible_id: "101" } }]);
    });
  });
});
