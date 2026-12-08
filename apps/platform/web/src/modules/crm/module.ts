import type { ModuleConfig } from "../types";

export const crm: ModuleConfig = {
  code: "crm",
  sections: [
    {
      key: "leads",
      path: "/crm/leads",
      // Адрес `/crm/leads/:id` — перенаправление на `?lead=` (`legacyRedirects`); поле нужно каркасу: у раздела есть карточка
      // объекта, и кнопка окна есть и в списке
      detail: "/crm/leads/:id",
      access: { anyOf: ["crm.leads", "crm.leads.triage"] },
      // Одна карточка лида справа (ЛИД-3): «Переписка» · «О лиде» · «Похожие»; адрес `/crm/leads/:id` — перенаправление
      tabs: [{ key: "dialog" }, { key: "lead" }, { key: "similar" }],
      defaults: { panelOpen: false },
    },
    {
      key: "clients",
      path: "/crm/clients",
      detail: "/crm/clients/:id",
      // 0.3 (FR-13): снабженец без `crm.clients` видит здесь партнёров каталога (`erp.stock`), клиентов — нет.
      access: { anyOf: ["crm.clients", "erp.stock"] },
      actionTo: "/crm/leads",
    },
    // База знаний: читают лиды (`crm.leads`) и администратор (`admin`, он её ведёт — `kb:write`), W13-A5
    {
      key: "kb",
      path: "/crm/kb",
      access: { anyOf: ["crm.leads", "admin"] },
      // В подменю Клиентов — менеджеру; администратор входит из Настроек · Telegram-бот (W15-H4)
      menuAccess: { resource: "crm.leads" },
      defaults: { panelOpen: false },
    },
  ],
};
