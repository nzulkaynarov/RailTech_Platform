import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderUi } from "../../test/renderUi";
import { NotificationList } from "./NotificationList";

describe("Уведомление без объекта своего вида (SEND-TRUE-1)", () => {
  it("ведёт по link — на карточку сотрудника, чьё письмо не доставлено", () => {
    renderUi(
      <NotificationList
        label="Уведомления"
        onOpen={vi.fn()}
        items={[
          {
            id: "crm:5",
            tab: "decisions",
            title: "Приглашение не доставлено: Новый Сотрудник",
            link: "/admin/org/101",
            created_at: "2026-12-16T09:00:00Z",
            read: false,
          },
        ]}
      />,
    );

    expect(screen.getByRole("link", { name: /Приглашение не доставлено/ })).toHaveAttribute(
      "href",
      "/admin/org/101",
    );
  });
});
