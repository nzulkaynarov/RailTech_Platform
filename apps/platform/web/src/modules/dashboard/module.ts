import type { ModuleConfig } from "../types";

export const dashboard: ModuleConfig = {
  code: "dashboard",
  sections: [
    {
      key: "queue",
      path: "/dashboard/queue",
      access: { resource: "dashboard.queue" },
      tabs: [{ key: "today" }, { key: "notifications" }],
      actionTo: "/eds/projects",
    },
    {
      // RESP-3b: открывается плиткой «Без ответственного» на Главной, в подменю нет
      key: "unowned",
      path: "/dashboard/unowned",
      access: { resource: "dashboard.queue" },
      hidden: true,
      actionTo: "/dashboard/queue",
    },
    {
      key: "summary",
      path: "/dashboard/summary",
      access: { resource: "dashboard.summary" },
      actionTo: "/dashboard/queue",
    },
  ],
};
