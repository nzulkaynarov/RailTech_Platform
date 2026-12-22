import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { http, HttpResponse } from "msw";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { resetFeedMocks } from "../../../mocks/feedHandlers";
import { readKb, resetKb } from "../../../mocks/fixtures/kb";
import { endSession } from "../../../mocks/mockSession";
import { resetTicketsMock } from "../../../mocks/ticketsStore";
import i18n from "../../../shared/i18n";
import { chooseOption } from "../../../test/fields";
import { renderApp, signInAs } from "../../../test/renderApp";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";
import {
  DEFAULT_VALUES,
  buildPreview,
  readValues,
  sameValues,
  toDraft,
  toValues,
  type Row,
  type Sample,
} from "./model";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
  resetTicketsMock();
  resetKb();
});
afterEach(() => {
  cleanup();
  endSession();
});

const PAGE = "/admin/templates?tab=signature";
const SAMPLE: Sample = {
  name: "Тест",
  position: "Менеджер",
  company: "Демо",
  companyPhone: "1",
  staffPhone: "",
  companyEmail: "c@demo.example",
  staffEmail: "s@demo.example",
  site: "demo.example",
  country: "Страна",
  cabinet: "cab.example",
};

async function set(name: string): Promise<HTMLElement> {
  return screen.findByRole("group", { name: new RegExp(`^${name}`) });
}

describe("модель подписи (SIG-2)", () => {
  it("значения по умолчанию — четыре строки решения; круг «экран — сервер» их не меняет", () => {
    expect(toValues(toDraft(DEFAULT_VALUES))).toEqual(DEFAULT_VALUES);
    expect(readValues(undefined)).toEqual(DEFAULT_VALUES);
    expect(toDraft(DEFAULT_VALUES).rows.map((r) => r.cases)).toEqual([
      ["lead_plain"],
      ["lead_active", "document"],
      ["inbound_known"],
    ]);
  });

  it("убранная строка уходит как «не названо» и строки больше нет; значения с явными случаями читаются как раньше", () => {
    const draft = toDraft(DEFAULT_VALUES);
    const removed = { ...draft, rows: draft.rows.slice(1) };
    const values = toValues(removed);
    expect(values.rules).toMatchObject({
      lead_plain: null,
      lead_active: "direct",
      other: "company",
    });
    expect(toDraft(readValues(values)).rows.map((r) => r.cases)).toEqual([
      ["lead_active", "document"],
      ["inbound_known"],
    ]);
    // убрали строку с тем же набором, что у «Остальных»: это изменение, а не «изменений нет»
    expect(sameValues(values, DEFAULT_VALUES)).toBe(false);
  });

  it("телефон сотрудника пуст — подпись берёт телефон компании; строка без значения не печатается", () => {
    const p = buildPreview(["name", "staff_phone", "staff_email", "cabinet"], "ru", SAMPLE);
    expect(p.lines[0]?.map((c) => c.value)).toEqual(["1", "s@demo.example"]);
    expect(p.lines).toHaveLength(2);
    expect(buildPreview([], "ru", SAMPLE)).toEqual({ name: "", title: [], lines: [] });
  });
});

interface Vector {
  id: string;
  lang: "ru" | "uz" | "en";
  staff: "staff" | "staff_no_phone";
  rows: Row[];
  lines: string[];
}

interface Staff {
  name: string;
  position: string;
  phone: string;
  email: string;
}

// Read at run time, not imported: the web image is built without packages/ (Dockerfile).
const vectors = JSON.parse(
  readFileSync(
    resolve(
      import.meta.dirname,
      "../../../../../../../packages/contracts/mail-signature/preview-vectors.json",
    ),
    "utf8",
  ),
) as {
  staff: Staff;
  staff_no_phone: Staff;
  blank: { brand: string; phone: string; email: string; website: string; country: string };
  cabinet_url: string;
  vectors: Vector[];
};

describe("просмотр и сборщик письма в CRM отвечают одинаково (общие векторы)", () => {
  it.each(vectors.vectors)("$id", (v) => {
    const staff = vectors[v.staff];
    const blank = vectors.blank;
    const p = buildPreview(v.rows, v.lang, {
      name: staff.name,
      position: staff.position,
      company: blank.brand,
      companyPhone: blank.phone,
      staffPhone: staff.phone,
      companyEmail: blank.email,
      staffEmail: staff.email,
      site: blank.website.replace(/^https?:\/\//, "").replace(/\/$/, ""),
      country: blank.country,
      cabinet: vectors.cabinet_url,
    });
    const text = [
      p.name,
      p.title.join(" · "),
      ...p.lines.map((line) =>
        line.map((c) => (c.label ? `${c.label}: ${c.value}` : c.value)).join(" · "),
      ),
    ].filter((x) => x !== "");
    expect(text).toEqual(v.lines);
  });
});

describe("Настройки · Шаблоны · Подпись (SIG-2)", () => {
  it("два набора галочками, правило «кому какой набор», живой просмотр; последняя строка без «удалить»", async () => {
    signInAs("admin@demo.example");
    renderApp(PAGE);
    const face = within(await set("Лицо компании"));
    expect(face.getByRole("checkbox", { name: /^Имя/ })).toBeChecked();
    expect(face.getByRole("checkbox", { name: /Почта сотрудника/ })).not.toBeChecked();
    const direct = within(await set("Прямой контакт"));
    expect(direct.getByRole("checkbox", { name: /Кабинет клиента/ })).toBeChecked();
    expect(screen.getByText("Остальные письма")).toBeInTheDocument();
    // три строки правила с «удалить»; у последней его нет
    expect(screen.getAllByRole("button", { name: "Удалить строку" })).toHaveLength(3);
    // просмотр сразу меняется от галочки
    expect(screen.queryByText(/manager@demo\.example/)).toBeInTheDocument();
    fireEvent.click(direct.getByRole("checkbox", { name: /Почта сотрудника/ }));
    await waitFor(() => {
      expect(screen.queryByText(/manager@demo\.example/)).not.toBeInTheDocument();
    });
  });

  it("сохраняет состав набора", async () => {
    signInAs("admin@demo.example");
    renderApp(PAGE);
    const direct = within(await set("Прямой контакт"));
    fireEvent.click(direct.getByRole("checkbox", { name: /Кабинет клиента/ }));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(readKb().settings["mail_signature"]?.["direct_rows"]).not.toContain("cabinet");
    });
    expect(await screen.findByText("Изменений нет")).toBeInTheDocument();
  });

  it("личные телефон и почта в «Лице компании» не включаются: галочка недоступна, причина рядом", async () => {
    signInAs("admin@demo.example");
    renderApp(PAGE);
    const face = within(await set("Лицо компании"));
    for (const name of [/Телефон сотрудника/, /Почта сотрудника/]) {
      const box = face.getByRole("checkbox", { name });
      expect(box).toBeDisabled();
      fireEvent.click(box);
      expect(box).not.toBeChecked();
    }
    expect(face.getAllByText(/только в «Прямом контакте»/)).toHaveLength(2);
    // в «Прямом контакте» те же строки включаются
    const direct = within(await set("Прямой контакт"));
    expect(direct.getByRole("checkbox", { name: /Почта сотрудника/ })).toBeEnabled();
  });

  it("убрал строку, сохранил, открыл снова — строки нет; «Остальные» поменял — случай идёт за ними", async () => {
    signInAs("admin@demo.example");
    renderApp(PAGE);
    await set("Лицо компании");
    fireEvent.click(screen.getAllByRole("button", { name: "Удалить строку" })[0] as HTMLElement);
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      const rules = readKb().settings["mail_signature"]?.["rules"] as Record<string, unknown>;
      expect(rules["lead_plain"]).toBeNull();
      expect(rules["lead_active"]).toBe("direct");
    });
    expect(await screen.findByText("Изменений нет")).toBeInTheDocument();
    cleanup();
    renderApp(PAGE);
    await set("Лицо компании");
    expect(screen.queryByText("Лид без заявки и сделки")).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Удалить строку" })).toHaveLength(2);
    // «Остальные письма» → «Прямой контакт»: убранный случай следует за ними на сервере
    const otherRow = screen.getByText("Остальные письма").closest("li") as HTMLElement;
    await chooseOption(within(otherRow).getByRole("combobox", { name: "Набор" }), "Прямой контакт");
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      const rules = readKb().settings["mail_signature"]?.["rules"] as Record<string, unknown>;
      expect(rules["other"]).toBe("direct");
      expect(rules["lead_plain"]).toBeNull();
    });
  });

  it("правка не теряется при переходе на соседнюю вкладку: спрашивает, остаться или выйти", async () => {
    signInAs("admin@demo.example");
    renderApp(PAGE);
    const direct = within(await set("Прямой контакт"));
    fireEvent.click(direct.getByRole("checkbox", { name: /Кабинет клиента/ }));
    fireEvent.click(screen.getByRole("tab", { name: "Письма" }));
    expect(await screen.findAllByText("Выйти без сохранения?")).not.toHaveLength(0);
    fireEvent.click(screen.getAllByRole("button", { name: /Остаться/ })[0] as HTMLElement);
    expect(screen.getByRole("tab", { name: "Подпись" })).toHaveAttribute("aria-selected", "true");
    expect(direct.getByRole("checkbox", { name: /Кабинет клиента/ })).not.toBeChecked();
  });

  it("отказ сервера при сохранении показан над кнопкой, правка остаётся", async () => {
    signInAs("admin@demo.example");
    server.use(
      http.put("*/admin/bot/settings/:key", () =>
        HttpResponse.json(
          { code: "BACKEND_UNAVAILABLE", message: "x", details: {}, request_id: "r1" },
          { status: 503 },
        ),
      ),
    );
    renderApp(PAGE);
    const direct = within(await set("Прямой контакт"));
    fireEvent.click(direct.getByRole("checkbox", { name: /Кабинет клиента/ }));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Сервер не отвечает");
    expect(direct.getByRole("checkbox", { name: /Кабинет клиента/ })).not.toBeChecked();
  });

  it("без права «Настройки» — только просмотр, с причиной", async () => {
    signInAs("director@demo.example");
    renderApp(PAGE);
    const face = within(await set("Лицо компании"));
    expect(face.getByRole("checkbox", { name: /^Имя/ })).toBeDisabled();
    // правило — словами, не заблокированными полями
    expect(screen.queryByRole("combobox", { name: "Набор" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("combobox", { name: "Получатель или письмо" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Остальные письма")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
    expect(await screen.findByText(/Это действие вам недоступно/)).toBeVisible();
  });
});
