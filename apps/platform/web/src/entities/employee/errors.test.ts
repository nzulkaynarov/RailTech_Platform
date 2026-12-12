import i18n from "i18next";
import { describe, expect, it } from "vitest";

import { ApiError } from "../../shared/api/errors";
import "../../shared/i18n";
import { employeeErrorText } from "./errors";

const t = i18n.t.bind(i18n);

describe("employeeErrorText", () => {
  it("LAST_ADMIN — понятный текст про последнего администратора", () => {
    const error = new ApiError(409, "LAST_ADMIN", "x", "crm");
    expect(employeeErrorText(t, error)).toMatch(/последнего администратора/);
  });

  it("grant_exceeds_own — права владельца отдельно, не больше трёх разделов с уровнем, затем «и ещё N»", () => {
    const error = new ApiError(403, "FORBIDDEN", "x", "crm", {
      reason: "grant_exceeds_own",
      sections: ["owner", "crm.leads", "crm.clients", "eds.projects", "eds.payments", "admin"],
      fields: ["cost_margin"],
      levels: {
        "crm.leads": "full",
        "crm.clients": "read",
        "eds.projects": "full",
        "eds.payments": "full",
        admin: "full",
      },
    });
    const text = employeeErrorText(t, error);
    expect(text).toBe(
      "Вы не можете выдать больше, чем имеете сами: права владельца платформы; " +
        "Контакты · Лиды, Ждут ответа, База знаний — полный доступ; " +
        "Контакты · Контрагенты, создать заявку — только чтение; " +
        "Документы · Проекты: договор, счёт, акт, сканы — полный доступ; и ещё 3.",
    );
    expect(text).not.toMatch(/Главная · Проекты/); // группа — модуль раздела, а не префикс подписи каталога
    expect(text).not.toMatch(/crm\.clients|owner/);
  });

  it("grant_exceeds_own — один владелец без разделов и разделы без уровня", () => {
    const owner = new ApiError(403, "FORBIDDEN", "x", "crm", {
      reason: "grant_exceeds_own",
      sections: ["owner"],
      fields: [],
    });
    expect(employeeErrorText(t, owner)).toBe(
      "Вы не можете выдать больше, чем имеете сами: права владельца платформы.",
    );
    const bare = new ApiError(403, "FORBIDDEN", "x", "crm", {
      reason: "grant_exceeds_own",
      sections: ["crm.leads"],
    });
    expect(employeeErrorText(t, bare)).toMatch(/: Контакты · Лиды, Ждут ответа, База знаний\.$/);
  });

  it("grant_exceeds_own на трёх языках, без «и ещё» при трёх и меньше", async () => {
    const error = new ApiError(403, "FORBIDDEN", "x", "crm", {
      reason: "grant_exceeds_own",
      sections: ["owner", "crm.leads"],
      levels: { "crm.leads": "full" },
    });
    try {
      await i18n.changeLanguage("uz");
      const uz = employeeErrorText(t, error);
      expect(uz).toMatch(/platforma egasining huquqlari; Kontaktlar · .* — töliq kiriş\.$/);
      expect(uz).not.toMatch(/\b(hec|yoq)\b|[Oo]ʻ|[Gg]ʻ/); // новая азбука: Ö Ğ Ş Ç
      await i18n.changeLanguage("en");
      expect(employeeErrorText(t, error)).toMatch(
        /platform owner rights; Contacts · .* — full access\.$/,
      );
    } finally {
      await i18n.changeLanguage("ru");
    }
  });

  it("grant_exceeds_own для чужой карточки и набора — что именно нельзя, без разделов", () => {
    const details = { reason: "grant_exceeds_own", sections: ["owner"], fields: [] };
    expect(
      employeeErrorText(
        t,
        new ApiError(403, "FORBIDDEN", "x", "crm", { ...details, kind: "target" }),
      ),
    ).toBe("Нельзя менять сотрудника с доступом выше вашего.");
    expect(
      employeeErrorText(
        t,
        new ApiError(403, "FORBIDDEN", "x", "crm", { ...details, kind: "holder" }),
      ),
    ).toMatch(/Эту роль держит сотрудник/);
  });

  it("ROLES_REQUIRED (BFF 0.6.0) — хотя бы одна роль, закрыть доступ — отключить", () => {
    const error = new ApiError(422, "ROLES_REQUIRED", "x", "bff", { fields: ["role_ids"] });
    expect(employeeErrorText(t, error)).toBe(
      "Нужна хотя бы одна роль. Чтобы закрыть сотруднику доступ, отключите его.",
    );
  });

  it("EMAIL_EXISTS", () => {
    expect(employeeErrorText(t, new ApiError(409, "EMAIL_EXISTS", "x", "crm"))).toBe(
      "Сотрудник с такой почтой уже есть.",
    );
  });

  it("CONFLICT с лидами в работе (backend_code CRM) — отдельный текст", () => {
    const error = new ApiError(409, "CONFLICT", "x", "crm", {
      backend_code: "user_has_active_leads",
    });
    expect(employeeErrorText(t, error)).toMatch(/лиды в работе/);
  });

  it("прочий CONFLICT и не-ошибка API — общий текст", () => {
    expect(employeeErrorText(t, new ApiError(409, "CONFLICT", "x"))).toMatch(/Не удалось/);
    expect(employeeErrorText(t, new Error("boom"))).toMatch(/Не удалось/);
  });

  it("недоступность и права", () => {
    expect(employeeErrorText(t, new ApiError(503, "BACKEND_UNAVAILABLE", "x", "crm"))).toMatch(
      /Сервер не отвечает/,
    );
    expect(employeeErrorText(t, new ApiError(403, "FORBIDDEN", "x"))).toMatch(/Недостаточно прав/);
  });
});
