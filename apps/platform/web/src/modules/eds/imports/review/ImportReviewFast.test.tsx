import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { resetImports } from "../../../../mocks/edsImports";
import {
  BIG_PRICE,
  delayImportJobs,
  resetImportReviewMock,
  restartImportJobs,
} from "../../../../mocks/erpImportReview";
import { renderAt, setupEdsTests, signIn } from "../../../../test/edsKit";
import { server } from "../../../../test/server";
import { sourceRefText } from "../../../../shared/ui/LegacyImportLink";

setupEdsTests();
beforeEach(() => {
  resetImports();
  resetImportReviewMock();
});

const SLOW = { timeout: 8000 };

/**
 * Строки таблицы (шапка и страница) — обычным обходом DOM: `getAllByRole("row")` на сотнях строк считает для каждой
 * доступность через `getComputedStyle` jsdom и повторяется на каждое изменение — тест упирался в свои 20 с.
 */
const rows = () => Array.from(document.querySelectorAll("table tr:not([aria-hidden])"));
/** По той же причине кнопку берём по тексту, а не по роли: поиск по роли обходит всю таблицу. */
const moreButton = (label: string) => screen.getByText(label).closest("button") as HTMLElement;

async function openBig() {
  signIn("registrar@demo.example");
  renderAt(`/eds/imports?review=${BIG_PRICE}`);
  await screen.findByRole("table");
}

/** Какие работы запускало окно: `check` / `apply` в порядке запросов */
function recordJobs(): string[] {
  const kinds: string[] = [];
  server.events.on("request:start", ({ request }) => {
    if (request.method === "POST" && new URL(request.url).pathname.endsWith("/jobs")) {
      void request
        .clone()
        .json()
        .then((body: { kind: string }) => kinds.push(body.kind));
    }
  });
  return kinds;
}

describe("Окно проверки на 1000 строк (IMPORT-REVIEW-FAST)", () => {
  it("строки приходят страницей: сразу сотня, остальные — «Ещё N», итоги по всем строкам", async () => {
    await openBig();
    expect(rows()).toHaveLength(101); // шапка + страница
    expect(screen.getByText(/Строк: 1000/)).toBeVisible();
    fireEvent.click(moreButton("Ещё 900"));
    await waitFor(() => {
      expect(rows()).toHaveLength(201);
    });
  });

  it("«Изменится в карточках»: 1000 строк — список идёт страницами по «Ещё N», число — по всем расхождениям", async () => {
    await openBig();
    const report = await screen.findByTestId("price-report-check", {}, SLOW);
    expect(report).toHaveTextContent("Изменится в карточках: 45");
    const list = within(report).getByTestId("card-changes");
    expect(within(list).getAllByRole("listitem")).toHaveLength(20);
    fireEvent.click(within(report).getByRole("button", { name: "Ещё 25" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(40);
    fireEvent.click(within(report).getByRole("button", { name: "Ещё 5" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(45);
    expect(within(report).queryByRole("button", { name: /^Ещё/ })).toBeNull();
  });

  it("цена «договорная» видна целиком и с причиной, а не обрезанной в поле", async () => {
    await openBig();
    const note = screen.getAllByTestId("price-value-note")[0];
    expect(note).toHaveTextContent("Цена: договорная");
  });

  it("проверка называет повтор строки и «нет цены» в самой строке", async () => {
    await openBig();
    await waitFor(() => {
      expect(document.querySelector('[data-check="warning"]')).not.toBeNull();
    }, SLOW);
    const text = Array.from(document.querySelectorAll('[data-check="warning"]'))
      .map((node) => node.textContent)
      .join(" | ");
    expect(text).toMatch(/повтор строки 89/);
    expect(text).toMatch(/нет цены/);
  });

  it("ход проверки: «строк: N из M»", async () => {
    delayImportJobs(3);
    await openBig();
    const status = await screen.findByTestId("review-checking", {}, SLOW);
    await waitFor(() => {
      expect(status).toHaveTextContent(/строк: \d+ из 1000/);
    }, SLOW);
  });

  it("потерянная работа запущена снова: «Продолжаю…», а не отказ", async () => {
    delayImportJobs(3);
    restartImportJobs(true);
    await openBig();
    const status = await screen.findByTestId("review-checking", {}, SLOW);
    await waitFor(() => {
      expect(status).toHaveTextContent("Продолжаю…");
    }, SLOW);
    expect(screen.queryByText(/Не получилось выполнить/)).toBeNull();
  });

  it("во время записи проверка не запускается, ход записи виден, второй работы нет", async () => {
    const kinds = recordJobs();
    delayImportJobs(2);
    await openBig();
    fireEvent.click(await screen.findByRole("button", { name: "Создать карточки и цены" }));
    const status = await screen.findByTestId("review-applying", {}, SLOW);
    await waitFor(() => {
      expect(status).toHaveTextContent(/Идёт запись… строк: \d+ из 1000/);
    }, SLOW);
    expect(screen.queryByTestId("review-checking")).toBeNull();
    await screen.findByTestId("price-report-done", {}, SLOW);
    expect(kinds.filter((kind) => kind === "apply")).toHaveLength(1);
    // окно завершённого импорта — только просмотр: полей для правки нет
    expect(within(rows()[1] as HTMLElement).queryByRole("textbox")).toBeNull();
  });
});

describe("Откуда в архиве", () => {
  it("ключ окна «Импорт» названо словами", () => {
    const t = (key: string) => key;
    expect(sourceRefText("section:price_list", t)).toBe("legacy.section.price_list");
    expect(sourceRefText("section:request", t)).toBe("legacy.section.request");
    expect(sourceRefText("legacy:price", t)).toBe("legacy.price");
  });
});
