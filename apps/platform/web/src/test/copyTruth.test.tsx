import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { AuthContext } from "../app/auth/useAuth";
import { aiTaskName, PURPOSE_FUNCTION } from "../features/ai-tasks/taskName";
import { CLERK_TABS, emptyKey, type MailTab, OWN_TABS } from "../modules/eds/mail/mailModel";
import { aiSpendReport, spendReport } from "../mocks/fixtures/integrations";
import { resetImports } from "../mocks/edsImports";
import type { Me } from "../shared/api/generated/model";
import i18n from "../shared/i18n";
import { Forbidden } from "../shared/ui/Forbidden";
import { rawKeys, unknownTabs } from "./copyTruth";
import { renderAt, setupEdsTests, signIn } from "./edsKit";
import { renderUi } from "./renderUi";
import { server } from "./server";

setupEdsTests();

const LANGUAGES = ["ru", "uz", "en"] as const;
const SLOW = { timeout: 5000 };
// Пути от корня приложения `apps/platform/web` (оттуда идут тесты)
const repo = (path: string) => readFileSync(resolve(process.cwd(), "../../..", path), "utf8");

/** Функции всех систем из единого перечня задач ИИ (ADR-0035). */
function passportFunctions(): string[] {
  const schema = JSON.parse(repo("packages/contracts/ai/call-passport.schema.json")) as {
    allOf: { then: { properties: { function: { enum: string[] } } } }[];
  };
  return schema.allOf.flatMap((branch) => branch.then.properties.function.enum);
}

/** Типы, которые может зарегистрировать BFF (`TYPE_CAPABILITY`), и все, что знает словарь окна «Импорт». */
function importTypes(): string[] {
  const source = repo("apps/platform/bff/app/import_types.py");
  const codes = new Map(
    [...source.matchAll(/^(\w+): Final = "(\w+)"$/gm)].map((m) => [m[1], m[2]]),
  );
  const map = /TYPE_CAPABILITY[^{]*\{([\s\S]*?)\n\}/.exec(source)?.[1] ?? "";
  const registrable = [...map.matchAll(/^\s+([A-Z_]+):/gm)].map((m) => codes.get(m[1]) ?? "");
  const bundle = i18n.getResourceBundle("ru", "imports") as { types: Record<string, string> };
  const named = Object.keys(bundle.types);
  return [...new Set([...registrable, ...named])].filter((code) => code !== "other");
}

describe("сторож: слова вместо ключей и кодов", () => {
  it("у каждого типа импорта, который может завести BFF, есть название на трёх языках", () => {
    const codes = importTypes();
    expect(codes).toEqual(expect.arrayContaining(["price_list", "request", "dictionary"]));
    for (const language of LANGUAGES)
      for (const code of codes)
        expect(i18n.exists(`imports:types.${code}`, { lng: language }), `${language} ${code}`).toBe(
          true,
        );
  });

  it("у каждой задачи ИИ есть название на трёх языках; коды расходов бота CRM сведены к тому же перечню", () => {
    const functions = passportFunctions();
    expect(functions.length).toBeGreaterThan(20);
    for (const language of LANGUAGES)
      for (const code of functions)
        expect(
          i18n.exists(`integrations:spend.task.${code}`, { lng: language }),
          `${language} ${code}`,
        ).toBe(true);
    const source = repo("apps/crm/backend/app/integrations/llm_usage.py");
    const map = /FEATURE_BY_PURPOSE[^{]*\{([\s\S]*?)\n\}/.exec(source)?.[1] ?? "";
    const pairs = [...map.matchAll(/"([\w-]+)": "([\w-]+)"/g)];
    expect(pairs.length).toBeGreaterThan(8);
    for (const [, purpose = "", feature = ""] of pairs)
      expect(PURPOSE_FUNCTION[purpose] ?? purpose, purpose).toBe(feature);
    expect(aiTaskName(i18n.t, "brand_new_code")).toBe("Другая задача");
  });
});

describe("сторож: «Импорт» называет «Откуда» и «Тип» словами", () => {
  beforeEach(() => {
    resetImports();
  });

  it("строки всех типов и незнакомый тип — без единого ключа", async () => {
    const codes = [...importTypes(), "brand_new_type"];
    window.localStorage.setItem(
      "rt-pf-mock-imports",
      JSON.stringify(
        codes.map((code, index) => ({
          id: `c0000000-0000-4000-8000-0000000009${String(index).padStart(2, "0")}`,
          number: `IMP-2026-09${String(index).padStart(2, "0")}`,
          fileName: "demo.xlsx",
          size: 10,
          typeCode: code,
          state: "done",
          unreadReason: null,
          source: "platform",
          sourceRef: `section:${code}`,
          authorId: "me",
          createdAt: new Date().toISOString(),
          links: [],
        })),
      ),
    );
    signIn("registrar@demo.example");
    renderAt("/eds/imports");
    const table = await screen.findByRole("table", {}, SLOW);
    await waitFor(() => {
      expect(within(table).getAllByRole("row")).toHaveLength(codes.length + 1);
    }, SLOW);
    expect(rawKeys()).toEqual([]);
    expect(table).not.toHaveTextContent(/brand.new.type/i);
    expect(within(table).getAllByText(/Другой тип/).length).toBeGreaterThan(0);
    expect(within(table).getAllByText(/Справочник/).length).toBeGreaterThan(1);
  });
});

describe("сторож: «Настройки · ИИ» называет задачи словами", () => {
  it("расходы бота и всех систем: ни кодов, ни ключей; код — только в подсказке", async () => {
    const functions = passportFunctions();
    const purposes = ["probe", "assist_improve", "embed_query", "brand_new_code"];
    server.use(
      http.get("*/admin/integrations/spend", () =>
        HttpResponse.json({
          ...spendReport(7),
          by_purpose: purposes.map((key) => ({ key, cost_usd: 1, calls: 1 })),
        }),
      ),
      http.get("*/admin/integrations/ai-spend", () => {
        const report = aiSpendReport("feature");
        const [row] = report.rows;
        return HttpResponse.json({
          ...report,
          rows: functions.map((key) => ({ ...row, key })),
        });
      }),
    );
    signIn("admin@demo.example");
    renderAt("/admin/ai-spend");
    // код — только в подсказке: и назначение бота CRM, и функция шлюза
    expect(await screen.findByTitle("assist_improve", {}, SLOW)).toHaveTextContent(
      "Улучшение текста",
    );
    expect(await screen.findByText("Перевод письма", {}, SLOW)).toBeVisible();
    for (const code of [...purposes, ...functions])
      expect(screen.queryByText(code, { exact: true }), code).toBeNull();
    expect(rawKeys()).toEqual([]);
  });
});

describe("сторож: «История» называет документ, а не ссылку", () => {
  it("ссылки всех видов — словами; номер и переход — там, где их можно построить", async () => {
    const references = [
      "project:PRJ-2026-0107",
      "invoice:41",
      "contract:7",
      "act:8",
      "quote:9",
      "brand:1",
    ];
    server.use(
      http.get("*/admin/audit", () =>
        HttpResponse.json({
          items: references.map((id, index) => ({
            id: String(index + 1),
            at: new Date().toISOString(),
            actor_type: "user",
            actor_name: "Демо Админов",
            action: "mail_signature.choose",
            entity_type: "outgoing_document",
            entity_id: id,
          })),
          total: references.length,
          limit: 50,
          offset: 0,
        }),
      ),
    );
    signIn("admin@demo.example");
    renderAt("/admin/audit");
    const table = await screen.findByRole("table", {}, SLOW);
    await within(table).findByText("Документ клиенту: проект PRJ-2026-0107", {}, SLOW);
    expect(within(table).getByText("Документ клиенту: счёт")).toHaveAttribute(
      "title",
      "invoice:41",
    );
    for (const raw of references) expect(table).not.toHaveTextContent(raw);
    expect(rawKeys()).toEqual([]);
  });
});

/** Пустая очередь писем с настроенным ящиком. */
function emptyMailbox() {
  server.use(
    http.get("*/inbound-mail", () =>
      HttpResponse.json({
        items: [],
        total: 0,
        counts: { new: 0, history: 0, mine: 0, in_work: 0, done: 0, spam: 0, all: 0 },
        mailbox: {
          configured: true,
          enabled: true,
          address: "inbox@demo.example",
          personal_label: "Лично",
          last_poll_at: null,
        },
      }),
    ),
  );
}

describe("сторож: пустая «Почта» зовёт только на те вкладки, что есть", () => {
  it.each([
    ["registrar@demo.example", "/eds/mail?tab=mine", "на вкладке «Новые»"],
    ["manager@demo.example", "/eds/my-mail", "вам передали"],
    ["manager@demo.example", "/eds/mail?tab=all", "адресовали лично"],
  ])("%s %s", async (email, path, phrase) => {
    emptyMailbox();
    signIn(email);
    renderAt(path);
    const text = await screen.findByText(new RegExp(phrase), {}, SLOW);
    const tabs = screen.getAllByRole("tab").map((tab) => tab.textContent);
    expect(unknownTabs(text.textContent, tabs)).toEqual([]);
    expect(rawKeys()).toEqual([]);
  });

  it("на трёх языках: тексты обоих режимов называют только свои вкладки", () => {
    for (const language of LANGUAGES) {
      const t = i18n.getFixedT(language, "letters");
      for (const own of [false, true]) {
        const tabs: readonly MailTab[] = own ? OWN_TABS : CLERK_TABS;
        const names = tabs.map((tab) =>
          t(own && tab === "all" ? "mail.tabs.ownAll" : `mail.tabs.${tab}`),
        );
        for (const tab of tabs) {
          const key = `mail.empty.${emptyKey({ own, tab, searching: false, show: "all" })}`;
          expect(i18n.exists(`letters:${key}.text`, { lng: language }), key).toBe(true);
          expect(
            unknownTabs(t(`${key}.text`), names, language),
            `${language} ${String(own)} ${tab}`,
          ).toEqual([]);
        }
      }
    }
  });
});

describe("сторож: пустые тексты «про своё» и отказы — без роли", () => {
  it("у сотрудника без первой линии пустые тексты не говорят про общий ящик", () => {
    for (const language of LANGUAGES) {
      const t = i18n.getFixedT(language, "letters");
      for (const tab of OWN_TABS) {
        const key = `mail.empty.${emptyKey({ own: true, tab, searching: false, show: "all" })}`;
        expect(t(`${key}.text`), `${language} ${tab}`).not.toMatch(/общ|shared|umumiy/i);
      }
    }
  });

  it("«не найдено» и «нет доступа» не ссылаются на роль читающего", () => {
    // Справка («С чего начать») рассказывает о делах по ролям — это не отказ
    const bundles = import.meta.glob<Record<string, unknown>>("../shared/i18n/*/*.json", {
      eager: true,
      import: "default",
    });
    const found: string[] = [];
    const walk = (value: unknown, path: string) => {
      if (typeof value === "string") {
        if (/ваш\p{L}* рол|your roles?\b|(?<!öz )\b(rolingiz|rollaringiz)/iu.test(value))
          found.push(path);
      } else if (value && typeof value === "object") {
        for (const [key, item] of Object.entries(value)) walk(item, `${path}.${key}`);
      }
    };
    for (const [file, dictionary] of Object.entries(bundles))
      if (!file.endsWith("/help.json")) walk(dictionary, file);
    expect(Object.keys(bundles).length).toBeGreaterThan(60);
    expect(found).toEqual([]);
  });
});

describe("сторож: пустой вид «Импорта» не просит сбросить фильтры, которых нет", () => {
  beforeEach(() => {
    resetImports();
    window.localStorage.setItem("rt-pf-mock-imports", "[]");
  });

  it.each([
    ["", "Импортов нет"],
    ["?view=waiting", "Проверять нечего"],
    ["?view=mine", "Ваших импортов пока нет"],
    ["?view=partners", "От партнёров пока ничего не приходило"],
    ["?view=unread", "Непрочитанных файлов нет"],
    ["?view=partners&q=zzz", "Ничего не найдено"],
  ])("«%s»", async (search, title) => {
    signIn("registrar@demo.example");
    renderAt(`/eds/imports${search}`);
    expect(await screen.findByText(title, {}, SLOW)).toBeVisible();
    if (!search.includes("q=")) expect(screen.queryByText(/сбросьте фильтры/)).toBeNull();
  });
});

describe("сторож: пустой вид «Контрагентов» говорит про себя", () => {
  it.each([
    ["all", "Контрагентов пока нет", true],
    ["clients", "Клиентов пока нет", true],
    ["partners", "Партнёров пока нет", false],
    ["do_not_work", "Компаний с отметкой «Не работать» нет", false],
    ["test", "Тестовых компаний нет", false],
  ])("%s", async (view, title, offersRequest) => {
    server.use(
      http.get("*/crm/counterparties", () =>
        HttpResponse.json({ items: [], total: 0, page: 1, page_size: 50, view }),
      ),
    );
    signIn("manager@demo.example");
    renderAt(`/crm/clients?view=${view}`);
    const heading = await screen.findByRole("heading", { name: title }, SLOW);
    const empty = heading.parentElement as HTMLElement;
    expect(within(empty).queryAllByRole("link", { name: "Новая заявка" })).toHaveLength(
      offersRequest ? 1 : 0,
    );
    expect(rawKeys()).toEqual([]);
  });
});

describe("сторож: сам признак вкладки", () => {
  it("видит чужую вкладку на трёх языках", () => {
    expect(unknownTabs("Возьмите письмо из «Новых»", ["Новые · 2"])).toEqual(["Новых"]);
    expect(unknownTabs("на вкладке «Новые»", ["Новые 2"])).toEqual([]);
    expect(unknownTabs("«Yangi» yorliğida", ["Mening"], "uz")).toEqual(["Yangi"]);
    expect(unknownTabs("on the “New” tab", ["Mine"], "en")).toEqual(["New"]);
  });
});

describe("сторож: «Нет доступа» не предлагает просить у себя", () => {
  const missing = (grantors: { id: string; name: string; initials: string }[]) => {
    server.use(
      http.get("*/me/capabilities", () =>
        HttpResponse.json({
          groups: [
            {
              key: "g",
              rows: [
                {
                  key: "summary",
                  name: { ru: "Сводка по компании", uz: "", en: "" },
                  level: "none",
                  levels: [
                    {
                      level: "view",
                      actions: [{ key: "read", gates: ["dashboard.summary:read"], on: false }],
                    },
                  ],
                },
              ],
            },
          ],
          grantors,
        }),
      ),
    );
  };
  const self = { id: "7", name: "Демо Читателев", initials: "ДЧ" };
  const show = (owner: boolean) =>
    renderUi(
      <AuthContext.Provider
        value={{
          me: { id: "7", is_owner: owner, resources: {} } as unknown as Me,
          mustChangePassword: false,
        }}
      >
        <Forbidden rule={{ resource: "dashboard.summary" }} />
      </AuthContext.Provider>,
    );
  const title = { name: "У вас нет возможности «Сводка по компании»" };

  it("владелец выдаёт себе сам: ссылка на свою страницу вместо просьбы", async () => {
    missing([self]);
    show(true);
    expect(await screen.findByRole("heading", title)).toBeVisible();
    expect(screen.getByText(/Вы можете выдать её себе/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Выдать себе" })).toHaveAttribute(
      "href",
      "/admin/org/7",
    );
    expect(screen.queryByRole("button", { name: "Попросить возможность" })).toBeNull();
  });

  it("кроме читающего выдавать некому: своё имя не называется и просьбы себе нет", async () => {
    server.use(
      http.get("*/capability-holders", () => HttpResponse.json({ known: false, items: [] })),
    );
    missing([self]);
    show(false);
    expect(
      await screen.findByText(/Выдать эту возможность может тот, у кого она уже есть\./),
    ).toBeVisible();
    expect(screen.queryByText(/Демо Читателев/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Попросить возможность" })).toBeNull();
  });
});
