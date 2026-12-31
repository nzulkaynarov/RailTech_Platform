import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { readCompanyMock } from "../../../mocks/fixtures/company";
import { readErpCatalog } from "../../../mocks/fixtures/erpCatalog";
import { findModal, renderAt, setupCatalogTests, signIn } from "../../../test/catalogKit";
import { chooseOption } from "../../../test/fields";
import { server } from "../../../test/server";

setupCatalogTests();

/** CATALOG-REVIEW-BATCH-1: очередь проверки партнёров пачками — выбор, категория, публикация, возврат. */
const TABLE = "Очередь проверки партнёров";
const BAR = "Выбранные позиции";

async function openQueue(email = "supply@demo.example") {
  signIn(email);
  renderAt("/erp/catalog?review=waiting");
  return screen.findByRole("table", { name: TABLE });
}

const statusOf = (id: string) => readErpCatalog().items.find((i) => i.id === id)?.status;
const bar = () => screen.findByRole("region", { name: BAR });

async function pickAllOnPage() {
  fireEvent.click(await screen.findByRole("checkbox", { name: "Выбрать все на странице" }));
  return bar();
}

/** Очередь из `count` карточек одного партнёра: пакет больше страницы и больше предела. */
function crowd(count: number) {
  const state = readErpCatalog();
  const sample = state.items.find((i) => i.id === "7");
  if (!sample) throw new Error("нет образца");
  for (let n = 0; n < count; n += 1) {
    state.items.push({
      ...sample,
      id: String(1000 + n),
      sku: `T-${String(n)}`,
      name: `Кружка ${String(n)}`,
    });
  }
}

describe("Очередь проверки: пачкой", () => {
  it("выбрать все на странице, затем снять; смена партнёра сбрасывает выбор", async () => {
    await openQueue();
    const panel = await pickAllOnPage();
    expect(within(panel).getByText("Выбрано: 3")).toBeVisible();
    await chooseOption(screen.getByRole("combobox", { name: "Партнёр" }), "АО «Южный Металл»");
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: BAR })).toBeNull();
    });
  });

  it("категория: выбирается из справочника и пишется всем выбранным, выбор остаётся", async () => {
    let sent: unknown = null;
    server.use(
      http.post("*/erp/catalog/items/bulk-category", async ({ request }) => {
        sent = await request.clone().json();
        return undefined;
      }),
    );
    await openQueue();
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Указать категорию" }));
    const modal = await findModal("Категория для карточек: 3");
    const ok = within(modal).getByRole("button", { name: "Указать" });
    expect(ok).toBeDisabled();
    const category = readCompanyMock().categories.at(-1);
    await chooseOption(
      within(modal).getByRole("combobox", { name: "Категория" }),
      category?.name ?? "",
    );
    fireEvent.click(ok);
    expect(await screen.findByText("Категория указана: 3")).toBeVisible();
    expect(sent).toMatchObject({ category_id: category?.id });
    expect(readErpCatalog().items.find((i) => i.id === "6")?.categoryId).toBe(category?.id);
    expect(within(await bar()).getByText("Выбрано: 3")).toBeVisible();
  });

  it("публикация: сначала сказано, что уйдёт партнёру; отказанные названы с причиной и остаются выбранными", async () => {
    await openQueue();
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Опубликовать" }));
    const modal = await findModal("Опубликовать карточки: 3");
    expect(await within(modal).findByText("Будут опубликованы: 1")).toBeInTheDocument();
    expect(within(modal).getByTestId("client-receives")).toHaveTextContent(
      "Партнёру уйдёт: «Карточка «Шайба пружинная 20» опубликована» — Отдел продаж (письмо).",
    );
    expect(statusOf("7")).toBe("REVIEW");
    fireEvent.click(within(modal).getByRole("button", { name: "Опубликовать" }));

    const report = await screen.findByText(/Опубликовано: 1 · Не прошли: 2/);
    expect(report).toBeVisible();
    expect(screen.getByText("Болт М20×80 оцинкованный — нет кода товара")).toBeVisible();
    expect(screen.getByText(/— не на проверке$/)).toBeVisible();
    expect(statusOf("7")).toBe("PUBLISHED");
    expect(within(await bar()).getByText("Выбрано: 2")).toBeVisible();
    expect(
      screen.getByRole("checkbox", { name: "Выбрать: Болт М20×80 оцинкованный" }),
    ).toBeChecked();
  });

  it("возврат: без комментария нельзя; комментарий уходит один на все", async () => {
    let sent: { reason?: string } = {};
    server.use(
      http.post("*/erp/catalog/items/bulk-return", async ({ request }) => {
        sent = (await request.clone().json()) as { reason?: string };
        return undefined;
      }),
    );
    await openQueue();
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Вернуть партнёру" }));
    const modal = await findModal("Вернуть партнёру карточки: 3");
    expect(await within(modal).findByText("Будут возвращены: 2")).toBeInTheDocument();
    const ok = within(modal).getByRole("button", { name: "Вернуть" });
    expect(ok).toBeDisabled();
    fireEvent.change(within(modal).getByLabelText("Общий комментарий"), {
      target: { value: "Нет фото" },
    });
    fireEvent.click(ok);
    expect(await screen.findByText(/Возвращено: 2 · Не прошли: 1/)).toBeVisible();
    expect(sent.reason).toBe("Нет фото");
    expect(statusOf("6")).toBe("RETURNED");
  });

  it("«Выбрать все N» берёт всю очередь, а сверх предела говорит, сколько уйдёт за раз", async () => {
    crowd(510);
    let sent: { ids: string[] } = { ids: [] };
    server.use(
      http.post("*/erp/catalog/items/bulk-decision-preview", () =>
        HttpResponse.json({ count: 500, partners: [] }),
      ),
      http.post("*/erp/catalog/items/bulk-publish", async ({ request }) => {
        sent = (await request.clone().json()) as { ids: string[] };
        return HttpResponse.json({ done: sent.ids, skipped: [] });
      }),
    );
    await openQueue();
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Выбрать все 513" }));
    expect(within(panel).getByText("Выбрано: 513")).toBeVisible();
    expect(within(panel).getByText("За один раз — первые 500 из 513.")).toBeVisible();
    fireEvent.click(within(panel).getByRole("button", { name: "Опубликовать" }));
    const modal = await findModal("Опубликовать карточки: 500");
    expect(await within(modal).findByText("Партнёрам ничего не уйдёт.")).toBeInTheDocument();
    fireEvent.click(within(modal).getByRole("button", { name: "Опубликовать" }));
    expect(await screen.findByText("Опубликовано: 500")).toBeVisible();
    expect(sent.ids).toHaveLength(500);
    expect(within(await bar()).getByText("Выбрано: 13")).toBeVisible();
  });

  it("кнопки — по ответу сервера: без права публиковать остаётся только категория", async () => {
    server.use(
      http.get("*/erp/catalog/review-scope", () =>
        HttpResponse.json({ partners: [], ids: ["6"], can_edit: true, can_publish: false }),
      ),
    );
    await openQueue();
    const panel = await pickAllOnPage();
    expect(within(panel).getByRole("button", { name: "Указать категорию" })).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Опубликовать" })).toBeNull();
    expect(within(panel).queryByRole("button", { name: "Вернуть партнёру" })).toBeNull();
  });

  it("без права на изменение флажков нет", async () => {
    await openQueue("manager@demo.example");
    expect(screen.queryByRole("checkbox", { name: /Выбрать/ })).toBeNull();
  });
});
