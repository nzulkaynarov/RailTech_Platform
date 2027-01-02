import type { ModuleConfig } from "../types";

/** «Чатов» как экрана нет: прежние адреса `/chats` ведут к переписке в лидах — `legacyRedirects.ts`. */
export const chats: ModuleConfig = {
  code: "chats",
  sections: [
    {
      key: "calendar",
      path: "/chats/calendar",
      access: { resource: "dashboard.queue" },
      hidden: true,
      defaults: { panelOpen: false },
    },
    {
      key: "contacts",
      path: "/chats/contacts",
      // Как в секции `menu` каталога: «Контакты» — по разделу внутреннего чата.
      access: { resource: "chats.internal" },
      // Карточка человека в общем боковом окне; чата и документов у человека нет
      tabs: [{ key: "card" }],
    },
  ],
};
