import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, renderHook, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it } from "vitest";

import { AuthContext } from "../../app/auth/useAuth";
import { visibleSteps } from "../../entities/setup/steps";
import { StepRefusal } from "../../modules/admin/setup/StepRefusal";
import { WaitingNow } from "../../modules/erp/calc/WaitingNow";
import { actionReason, useDescribeAction, whoCanSentence } from "../../shared/api/actionError";
import { toApiError } from "../../shared/api/errors";
import type { Me, SetupChecklist } from "../../shared/api/generated/model";
import i18n from "../../shared/i18n";
import { AddPersonLink } from "../../shared/ui/AddPersonLink";
import { Forbidden } from "../../shared/ui/Forbidden";
import { renderUi } from "../../test/renderUi";
import { server } from "../../test/server";
import { mergeHolders } from "./holders";
import { RefWho } from "./RefLink";
import { useDeniedReason } from "./useDeniedReason";
import { WhoCan } from "./WhoCan";

/** WHO-CAN-TRUE-1: «никто не может» говорится только когда это правда. Три ответа сервера на каждом потребителе. */
const NOBODY = /Сейчас этого не может никто\./;
const ADMIN = /Это может тот, кто ведёт настройки Платформы, — напишите ему\./;

const CASES = [
  {
    name: "названы",
    people: [{ id: "3", name: "Анна Демова" }],
    unnamed: false,
    says: /Анна Демова/,
  },
  { name: "есть, но не названы", people: [], unnamed: true, says: ADMIN },
  { name: "никого", people: [], unnamed: false, says: NOBODY },
] as const;

const viewer = {
  id: "1",
  name: "Демо",
  resources: {},
  roles: [],
  is_owner: false,
} as unknown as Me;

/** «Мои возможности»: строка, по которой «Нет доступа» называет недостающую возможность. */
const PAYMENTS = {
  rows: [
    {
      key: "payments",
      name: { ru: "Платежи", en: "Payments", uz: "Tölovlar" },
      level: "none",
      levels: [{ level: "work", actions: [{ gates: ["eds.payments:full"] }] }],
    },
  ],
};

const signedIn = (children: ReactNode) => (
  <AuthContext.Provider value={{ me: viewer, mustChangePassword: false }}>
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {children}
    </QueryClientProvider>
  </AuthContext.Provider>
);

beforeEach(async () => {
  await i18n.changeLanguage("ru");
});

describe.each(CASES)("кто может: $name", ({ people, unnamed, says }) => {
  const flag = unnamed ? { unnamed_holders: true } : {};
  const listed = [...people];
  // назвать некого (по правилу или правда никого) — подсказке нужна дверь
  const nooneNamed = listed.length === 0;

  beforeEach(() => {
    server.use(
      http.get("*/me/capability-holders", () =>
        HttpResponse.json({ known: true, items: listed, ...flag }),
      ),
      http.get("*/me/capabilities", () => HttpResponse.json({ groups: [PAYMENTS], grantors: [] })),
    );
  });

  it("строка у неактивного действия, ссылка на объект, «Добавить человека»", async () => {
    renderUi(
      signedIn(
        <>
          <WhoCan resource="eds.payments" />
          <RefWho path="/eds/projects/1" />
          <AddPersonLink companyId={1} label="Добавить" />
        </>,
      ),
    );
    await waitFor(() => {
      expect(screen.getByTestId("who-can")).toHaveTextContent(says);
    });
    await waitFor(() => {
      expect(screen.getByTestId("ref-who")).toHaveTextContent(says);
    });
    // «Добавить человека» при названных говорит своей фразой
    await waitFor(() => {
      expect(screen.getByTestId("who-can").parentElement).toHaveTextContent(says);
    });
    expect(
      [screen.getByTestId("who-can"), screen.getByTestId("ref-who")].map(
        (line) => within(line).queryByRole("button", { name: "Написать" }) !== null,
      ),
    ).toEqual([nooneNamed, nooneNamed]);
  });

  it("страница «Нет доступа»", async () => {
    renderUi(signedIn(<Forbidden rule={{ resource: "eds.payments", level: "full" }} />));
    expect(await screen.findByText(says)).toBeVisible();
    expect(screen.getByRole("button", { name: "Попросить возможность" })).toBeVisible();
  });

  it("причина закрытой кнопки (`useDeniedReason`)", async () => {
    const { result } = renderHook(() => useDeniedReason("eds.payments", "full"), {
      wrapper: ({ children }) => signedIn(children),
    });
    await waitFor(() => {
      expect(result.current).toMatch(says);
    });
  });

  it("отказ действия: список из ответа и список, запрошенный после отказа", async () => {
    const error = toApiError(403, {
      code: "FORBIDDEN",
      message: "x",
      details: { resource: "eds.payments", need: "full" },
      who_can: people.map(({ name }) => ({ name })),
      ...flag,
    });
    const t = i18n.getFixedT("ru", ["common", "ui"]);
    expect(whoCanSentence(i18n.t.bind(i18n), error)).toMatch(says);
    expect(actionReason(t, error, "ui")).toMatch(says);

    error.whoCan = null; // сервер никого не назвал: экран спрашивает сам
    const { result } = renderHook(() => useDescribeAction("ui", { grantors: true }), {
      wrapper: ({ children }) => signedIn(children),
    });
    await expect(result.current(error, false)).resolves.toMatch(says);
  });

  it("шаг «Первого запуска»", () => {
    renderUi(
      <StepRefusal
        step={{ whoCan: people.map(({ name }) => ({ name })), unnamedHolders: unnamed }}
      />,
    );
    expect(screen.getByTestId("who-can")).toHaveTextContent(says);
    expect(screen.queryByRole("button", { name: "Написать" }) !== null).toBe(nooneNamed);
  });

  it("«Сейчас ждём» у шага без человека в ERP", () => {
    renderUi(
      signedIn(
        <WaitingNow
          number="ЗВ-1"
          waiting={{
            step: "resolution",
            holders: [],
            missing_zones: [],
            since: null,
            last_reminded_at: null,
            remind_available_at: null,
            remindable: false,
            who_can: people.map(({ name }) => ({ name })),
            ...flag,
          }}
        />,
      ),
    );
    const card = screen.getByRole("region", { name: /Сейчас ждём/ });
    if (people.length > 0 || unnamed) expect(card).toHaveTextContent(says);
    // «никого» у этого шага молчит, как и прежде: он не говорит ни о ком
    else expect(card).not.toHaveTextContent(/напишите ему/);
  });
});

describe("кто может: дверь «Написать»", () => {
  it("открывает то же окно обращения с темой «доступ»", async () => {
    renderUi(signedIn(<StepRefusal step={{ whoCan: [], unnamedHolders: true }} />));
    fireEvent.click(screen.getByRole("button", { name: "Написать" }));
    const window = await screen.findByRole("dialog", { name: "Написать" });
    expect(window).toHaveTextContent(/доступ/i);
    expect(window).not.toHaveTextContent(/администратор/i);
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  });
});

describe("кто может: признак доходит до шага", () => {
  it("`visibleSteps` берёт его из ответа мастера", () => {
    const step = { state: "todo", ready: false, can: false, who_can: [] } as const;
    const checklist = {
      wizard: {
        steps: [
          { ...step, key: "bot", unnamed_holders: true },
          { ...step, key: "mail" },
        ],
      },
    } as unknown as SetupChecklist;
    expect(visibleSteps(checklist).map((s) => s.unnamedHolders)).toEqual([true, false]);
  });
});

describe("кто может: слияние вариантов доступа", () => {
  it("признак неназванного не теряется", () => {
    const part = { known: true, items: [] };
    expect(mergeHolders([part, { ...part, unnamed_holders: true }])?.unnamed_holders).toBe(true);
    expect(mergeHolders([part, part])?.unnamed_holders).toBeUndefined();
  });

  it("владельцу Платформы при «никто» писать некому: выдаёт он сам", () => {
    renderUi(
      <AuthContext.Provider value={{ me: { ...viewer, is_owner: true } } as never}>
        <StepRefusal step={{ whoCan: [], unnamedHolders: false }} />
      </AuthContext.Provider>,
    );
    expect(screen.getByTestId("who-can")).toHaveTextContent(NOBODY);
    expect(screen.queryByRole("button", { name: "Написать" })).toBeNull();
  });
});

describe("кто может: держатель без имени", () => {
  it.each([
    ["ru", "Это могут: Сотрудник без имени."],
    ["uz", "Buni qila oladiganlar: Ismsiz xodim."],
    ["en", "An employee without a name"],
  ])("назван словами языка читающего (%s)", (language, says) => {
    renderUi(
      signedIn(
        <StepRefusal step={{ whoCan: [{ name: "", nameless: true }], unnamedHolders: false }} />,
      ),
      { language },
    );
    expect(screen.getByTestId("who-can")).toHaveTextContent(says);
  });
});
