import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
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

  it("категория: пишется только ждущим проверки, остальные названы с причиной, выбор остаётся", async () => {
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
    const category = readCompanyMock().categories.at(1);
    await chooseOption(
      within(modal).getByRole("combobox", { name: "Категория" }),
      category?.name ?? "",
    );
    fireEvent.click(ok);
    const published = readErpCatalog().items.find((i) => i.id === "8")?.categoryId;
    expect(await screen.findByText("Категория указана: 2 · Не прошли: 1")).toBeVisible();
    expect(screen.getByText(/— не на проверке$/)).toBeVisible();
    expect(sent).toMatchObject({ category_id: category?.id });
    expect(readErpCatalog().items.find((i) => i.id === "6")?.categoryId).toBe(category?.id);
    expect(readErpCatalog().items.find((i) => i.id === "8")?.categoryId).toBe(published);
    expect(published).not.toBe(category?.id);
    expect(within(await bar()).getByText("Выбрано: 3")).toBeVisible();
  });

  it("публикация: сначала сказано, что уйдёт партнёру; отказанные названы с причиной и остаются выбранными", async () => {
    await openQueue();
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Опубликовать" }));
    const modal = await findModal("Опубликовать карточки: 3");
    expect(await within(modal).findByText("Будут опубликованы: 1")).toBeInTheDocument();
    expect(within(modal).getByText("Не пройдут: 2")).toBeInTheDocument();
    expect(within(modal).getByText("нет кода товара — 1")).toBeInTheDocument();
    expect(within(modal).getByText("не на проверке — 1")).toBeInTheDocument();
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
        HttpResponse.json({ count: 500, partners: [], skipped: [] }),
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

  it("партнёру писать некому: до нажатия назван выход — кто добавит адрес", async () => {
    window.localStorage.setItem("rt-pf-mock-no-partner-contacts", "1");
    await openQueue();
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Опубликовать" }));
    const modal = await findModal("Опубликовать карточки: 3");
    const [note] = await within(modal).findAllByTestId("partner-unreachable");
    if (!note) throw new Error("no note");
    expect(note).toHaveTextContent("Письмо партнёру не уйдёт");
    expect(note).toHaveTextContent(/Добавить адрес|Добавить может|добав/i);
    expect(within(modal).getByRole("button", { name: "Опубликовать" })).toBeEnabled();
  });

  it("пока не сказано, что уйдёт партнёру, и после отказа в этом ответе отправить нельзя", async () => {
    server.use(
      http.post("*/erp/catalog/items/bulk-decision-preview", async ({ request }) => {
        const { decision } = (await request.json()) as { decision: string };
        if (decision === "published") await delay("infinite");
        return HttpResponse.json({ code: "internal" }, { status: 500 });
      }),
    );
    await openQueue();
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Опубликовать" }));
    const publish = await findModal("Опубликовать карточки: 3");
    expect(within(publish).getByRole("button", { name: "Опубликовать" })).toBeDisabled();
    fireEvent.click(within(publish).getByRole("button", { name: "Отмена" }));
    fireEvent.click(within(panel).getByRole("button", { name: "Вернуть партнёру" }));
    const back = await findModal("Вернуть партнёру карточки: 3");
    fireEvent.change(within(back).getByLabelText("Общий комментарий"), {
      target: { value: "Нет фото" },
    });
    await within(back).findByRole("alert");
    expect(within(back).getByRole("button", { name: "Вернуть" })).toBeDisabled();
  });

  it("двойное нажатие — один пакет", async () => {
    let calls = 0;
    server.use(
      http.post("*/erp/catalog/items/bulk-publish", () => {
        calls += 1;
        return undefined;
      }),
    );
    await openQueue();
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Опубликовать" }));
    const modal = await findModal("Опубликовать карточки: 3");
    await within(modal).findByText("Будут опубликованы: 1");
    const ok = within(modal).getByRole("button", { name: "Опубликовать" });
    fireEvent.click(ok);
    fireEvent.click(ok);
    expect(await screen.findByText(/Опубликовано: 1/)).toBeVisible();
    expect(calls).toBe(1);
  });

  it("фильтры, скрытые в очереди, не действуют: в списке то же, что берёт «Выбрать все»", async () => {
    const asked: URLSearchParams[] = [];
    server.use(
      http.get("*/erp/catalog/items", ({ request }) => {
        asked.push(new URL(request.url).searchParams);
        return undefined;
      }),
    );
    signIn("supply@demo.example");
    renderAt("/erp/catalog");
    const category = readCompanyMock().categories.at(-1);
    await chooseOption(
      await screen.findByRole("combobox", { name: "Категория" }),
      category?.name ?? "",
    );
    await chooseOption(screen.getByRole("combobox", { name: "Вид списка" }), "Ждут проверки · 3");
    const panel = await pickAllOnPage();
    expect(within(panel).getByText("Выбрано: 3")).toBeVisible();
    expect(within(panel).queryByRole("button", { name: /Выбрать все \d/ })).toBeNull();
    const last = asked.filter((p) => p.get("review") === "waiting" && p.get("page_size") !== "1");
    expect(last.at(-1)?.has("category_id")).toBe(false);
  });

  it("выбор не переходит по ссылке «Товары» в общий список и не возвращается «назад»", async () => {
    signIn("supply@demo.example");
    const { router } = renderAt("/erp/catalog?review=waiting");
    await screen.findByRole("table", { name: TABLE });
    expect(within(await pickAllOnPage()).getByText("Выбрано: 3")).toBeVisible();
    await act(() => router.navigate("/erp/catalog"));
    await screen.findByRole("checkbox", { name: "Выбрать все на странице" });
    expect(screen.queryByRole("region", { name: BAR })).toBeNull();
    await act(() => router.navigate(-1));
    await screen.findByRole("table", { name: TABLE });
    expect(screen.queryByRole("region", { name: BAR })).toBeNull();
  });

  it("строки, отмеченные, пока поиск не применился, не остаются выбранными без них", async () => {
    await openQueue();
    fireEvent.change(
      screen.getByRole("searchbox", { name: "Поиск по названию, артикулу и чертежу" }),
      {
        target: { value: "Шайба" },
      },
    );
    expect(within(await pickAllOnPage()).getByText("Выбрано: 3")).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: BAR })).toBeNull();
    });
  });

  it("ответ пакета после ухода из очереди не трогает выбор в другом списке", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let answered = false;
    server.use(
      http.post("*/erp/catalog/items/bulk-publish", async () => {
        await held;
        answered = true;
        return HttpResponse.json({
          done: [],
          skipped: [{ product_id: "6", name: "Болт", error: "refused", missing: [] }],
        });
      }),
    );
    signIn("supply@demo.example");
    const { router } = renderAt("/erp/catalog?review=waiting");
    await screen.findByRole("table", { name: TABLE });
    const panel = await pickAllOnPage();
    fireEvent.click(within(panel).getByRole("button", { name: "Опубликовать" }));
    const modal = await findModal("Опубликовать карточки: 3");
    await within(modal).findByText("Будут опубликованы: 1");
    fireEvent.click(within(modal).getByRole("button", { name: "Опубликовать" }));
    await act(() => router.navigate("/erp/catalog"));
    await waitFor(() => {
      expect(screen.queryByRole("table", { name: TABLE })).toBeNull();
    });
    fireEvent.click(await screen.findByRole("checkbox", { name: "Выбрать все на странице" }));
    const own = (await bar()).textContent;
    release();
    await waitFor(() => {
      expect(answered).toBe(true);
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 100)));
    expect((await bar()).textContent).toBe(own);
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
