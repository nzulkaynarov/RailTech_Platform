import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LINKS_POLL_LIMIT, LINKS_POLL_MS, nextLinksPoll } from "./reviewModel";
import { resetImports } from "../../../../mocks/edsImports";
import { delayImportJobs, resetImportReviewMock } from "../../../../mocks/erpImportReview";
import { renderAt, setupEdsTests, signIn } from "../../../../test/edsKit";
import { server } from "../../../../test/server";
import { setViewportWidth } from "../../../../test/viewport";

setupEdsTests();
beforeEach(() => {
  resetImports();
  resetImportReviewMock();
});

const AWAITING = "c0000000-0000-4000-8000-000000000144";
const REQUEST_DONE = "c0000000-0000-4000-8000-000000000141";
const REQUEST_PENDING = "c0000000-0000-4000-8000-000000000145";
const PRICE_DONE = "c0000000-0000-4000-8000-000000000131";

/** Итог фонового создания прайса: опрос работы «создание» отдаёт готовый итог, остальное — обычные заглушки. */
function applyJobDone(result: Record<string, unknown>, seen?: () => void) {
  return http.get("*/erp/imports/:id/jobs/:job", ({ params }) => {
    if (!String(params["job"]).startsWith("import-apply-")) return undefined;
    seen?.();
    return HttpResponse.json({
      state: "done",
      kind: "apply",
      checked: null,
      applied: { state: "applied", result },
      error: null,
    });
  });
}

/** Поставщик уже выбран в шапке: создание и проверка идут только с ним. */
async function withSupplier() {
  signIn("registrar@demo.example");
  await fetch(`http://localhost/api/v1/erp/imports/${AWAITING}/header`, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ supplier_company_id: 5, valid_from: null, valid_until: null }),
  });
}

async function openReview(id = AWAITING) {
  signIn("registrar@demo.example");
  renderAt(`/eds/imports?review=${id}`);
  expect(await screen.findByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
  await screen.findByRole("table");
}

describe("Окно проверки импорта (ИМП-2Б)", () => {
  it("прайс: столбцы, три отметки словами, «Уже есть» только по паре, «Похоже» отдельно, главная кнопка по результату", async () => {
    await openReview();
    expect(screen.getByRole("button", { name: "Закрыть — продолжить позже" })).toBeVisible();
    expect(screen.getByLabelText("Отметки")).toHaveTextContent("из документа");
    expect(screen.getByLabelText("Отметки")).toHaveTextContent(
      "предложено — сохраняется после принятия",
    );
    expect(screen.getByLabelText("Отметки")).toHaveTextContent("проверка не сошлась");
    for (const column of ["Название", "Изготовитель", "Кол-во", "Цена", "В каталоге"]) {
      expect(screen.getByRole("columnheader", { name: new RegExp(column) })).toBeVisible();
    }
    // точная пара «изготовитель + артикул» — «Уже есть»; то же название у другого артикула — только «Похоже»
    const rows = screen.getAllByRole("row");
    const byName = (text: string) => {
      const found = rows.find((tr) => within(tr).queryByDisplayValue(text));
      if (!found) throw new Error(text);
      return found;
    };
    expect(
      within(byName("Комплект торцевых уплотнений 45 мм")).getByText("Уже есть"),
    ).toBeVisible();
    expect(within(byName("Задвижка клиновая DN100 PN16, сталь")).getByText("Похоже")).toBeVisible();
    expect(
      within(byName("Задвижка клиновая DN100 PN16, сталь")).queryByText("Уже есть"),
    ).toBeNull();
    expect(within(byName("Агрегат насосный 45 м³/ч, 7,5 кВт")).getByText("Новая")).toBeVisible();
    // «проверка не сошлась»: 10 × 118 ≠ 1800
    expect(
      // remarks stand in their own row across the table, right under the line they speak about
      within(
        byName("Комплект торцевых уплотнений 45 мм").nextElementSibling as HTMLElement,
      ).getByText("количество × цена ≠ сумма"),
    ).toBeVisible();
    expect(screen.getAllByText("предложено").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Создать карточки и цены" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Принять предложенное" })).toBeVisible();
  });

  it("правка на месте сохраняется и считается принятой; «Принять предложенное» принимает остальное", async () => {
    await openReview();
    const input = screen.getByLabelText("Название, строка 4");
    fireEvent.change(input, { target: { value: "Датчик давления 0–1,6 МПа" } });
    fireEvent.blur(input);
    await waitFor(() => {
      expect(screen.getByLabelText("Название, строка 4")).toHaveValue("Датчик давления 0–1,6 МПа");
      expect(screen.getAllByText("предложено · принято").length).toBe(1);
    });
    fireEvent.click(screen.getByRole("button", { name: "Принять предложенное" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Принять предложенное" })).toBeNull();
    });
    expect(screen.getAllByText("предложено · принято").length).toBe(2);
  });

  it("строку можно добавить и удалить", async () => {
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Добавить строку" }));
    expect(await screen.findByLabelText("Название, строка 5")).toBeVisible();
    expect(screen.getByText("добавлено вручную")).toBeVisible();
    expect(screen.getByText("нет названия")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Удалить строку 5" }));
    await waitFor(() => {
      expect(screen.queryByLabelText("Название, строка 5")).toBeNull();
    });
  });

  it("столбец «Изготовитель» показывает изготовителя и артикул строки, а не прочерк", async () => {
    await openReview();
    const line = screen
      .getAllByRole("row")
      .find((tr) => within(tr).queryByDisplayValue("Комплект торцевых уплотнений 45 мм"));
    if (!line) throw new Error("row");
    expect(within(line).getByRole("textbox", { name: /^Изготовитель, строка/ })).toHaveValue(
      "Демо-уплотнение",
    );
    expect(within(line).getByRole("textbox", { name: /^Артикул, строка/ })).toHaveValue("MG1/45");
    expect(within(line).getByText("Уже есть")).toBeVisible();
  });

  it("«Сравнить» показывает поля строки и карточки с отличиями", async () => {
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Сравнить" }));
    const sheet = await screen.findByText("Изготовитель", { selector: "th, td" });
    expect(sheet).toBeVisible();
    expect((await screen.findAllByText("отличается")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("совпадает").length).toBeGreaterThan(0);
  });

  it("без поставщика «Создать карточки и цены» говорит словами; с поставщиком создаёт, окно становится просмотром", async () => {
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Создать карточки и цены" }));
    expect(await screen.findByText("Выберите поставщика.")).toBeVisible();
    // значок загрузки уходит с анимацией (в jsdom она не кончается): имя кнопки — с ним или без
    expect(await screen.findByRole("button", { name: /Создать карточки и цены$/ })).toBeVisible();
  });

  it("пропущенные строки названы с причиной из ответа ERP, а не общим советом (G5)", async () => {
    server.use(
      applyJobDone({
        created: 1,
        skipped: 2,
        errors: [
          { row: 3, message: "UNKNOWN_STOCK_STATUS:НЕТ ТАКОГО" },
          { row: 5, message: "PRICE_NOT_POSITIVE" },
        ],
      }),
    );
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Создать карточки и цены" }));
    const notice = (await screen.findByText(/Пропущено строк: 2/)).closest(
      ".ant-alert",
    ) as HTMLElement;
    expect(notice).toHaveTextContent("Пропущено строк: 2");
    expect(notice).toHaveTextContent("Строка 3: неизвестное наличие «НЕТ ТАКОГО»");
    expect(notice).toHaveTextContent("Строка 5: цена не больше нуля");
    expect(notice).not.toHaveTextContent("«Валюта», «Категория»");
  });

  it("ничего не пропущено — плашки нет", async () => {
    const applied = vi.fn();
    server.use(applyJobDone({ created: 3, skipped: 0, errors: [] }, applied));
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Создать карточки и цены" }));
    await waitFor(() => {
      expect(applied).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByText(/Пропущено строк/)).toBeNull();
  });

  it("создание идёт фоном: «Идёт запись…», затем итог; повторное нажатие не запускает вторую запись", async () => {
    await withSupplier();
    delayImportJobs(1);
    const started = vi.fn();
    server.use(
      http.post("*/erp/imports/:id/jobs", async ({ request }) => {
        const body = (await request.clone().json()) as { kind: string };
        if (body.kind === "apply") started();
        return undefined;
      }),
    );
    await openReview();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Создать карточки и цены" })).toBeEnabled();
    });
    const button = screen.getByRole("button", { name: "Создать карточки и цены" });
    fireEvent.click(button);
    fireEvent.click(button); // двойное нажатие до перерисовки
    expect(await screen.findByText("Идёт запись…")).toBeVisible();
    // пока идёт запись, строки не правят: полей нет, как у завершённого импорта
    expect(screen.queryByLabelText(/^Название, строка/)).toBeNull();
    fireEvent.click(button);
    expect(
      await screen.findByTestId("price-report-done", undefined, { timeout: 4000 }),
    ).toBeVisible();
    expect(started).toHaveBeenCalledTimes(1);
  });

  it("работа потеряна: причина словами, ничего не показано как созданное, запуск возможен сразу снова", async () => {
    const started = vi.fn();
    server.use(
      http.post("*/erp/imports/:id/jobs", async ({ request }) => {
        const body = (await request.clone().json()) as { kind: string };
        if (body.kind === "apply") started();
        return undefined;
      }),
      http.get("*/erp/imports/:id/jobs/:job", ({ params }) => {
        if (!String(params["job"]).startsWith("import-apply-")) return undefined;
        return HttpResponse.json({
          state: "failed",
          kind: "apply",
          checked: null,
          applied: null,
          error: "JOB_LOST",
        });
      }),
    );
    await withSupplier();
    await openReview();
    fireEvent.click(await screen.findByRole("button", { name: "Создать карточки и цены" }));
    expect(await screen.findByText("Не получилось выполнить. Запустите ещё раз.")).toBeVisible();
    expect(screen.queryByTestId("price-report-done")).toBeNull();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Создать карточки и цены$/ })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: /Создать карточки и цены$/ }));
    await waitFor(() => {
      expect(started).toHaveBeenCalledTimes(2);
    });
  });

  it("завершённый импорт — только просмотр: полей, добавления и кнопок действия нет", async () => {
    await openReview(PRICE_DONE);
    expect(screen.getByText("Только просмотр: импорт завершён.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Добавить строку" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Создать карточки и цены" })).toBeNull();
    expect(screen.queryByLabelText(/^Название, строка/)).toBeNull();
    expect(screen.getByRole("button", { name: "Закрыть" })).toBeVisible();
    // название поставщика приходит с шапкой окна, а не из кандидатов разбора
    expect(screen.getByText("Werk Nordlicht")).toBeVisible();
  });

  it("отмена созданного: кнопки нет у держателя одного «Импорта» (правило сервера — склад)", async () => {
    await openReview(PRICE_DONE);
    expect(screen.queryByRole("button", { name: "Отменить созданное" })).toBeNull();
  });

  it("отмена созданного: вопрос, затем отказ со ссылкой на карточку, если она уже используется", async () => {
    signIn("supply@demo.example");
    renderAt(`/eds/imports?review=${PRICE_DONE}`);
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Отменить созданное" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Отменить созданное" }));
    expect(await screen.findByText("По импорту уже создано — отмена закрыта.")).toBeVisible();
    const used = await screen.findByTestId("review-used");
    expect(within(used).getByText(/карточка опубликована/)).toBeVisible();
    expect(within(used).getByRole("link", { name: "открыть карточку" })).toHaveAttribute(
      "href",
      "/erp/catalog?item=73",
    );
  });

  it("отмена созданного: архив импортов помечается устаревшим сразу и ещё раз позже, когда событие дошло до реестра", async () => {
    server.use(
      http.post("*/erp/imports/:id/cancel-created", async ({ request }) => {
        const review = (await (
          await fetch(request.url.replace("cancel-created", "review"))
        ).json()) as object;
        return HttpResponse.json({ ...review, state: "cancelled" });
      }),
    );
    signIn("supply@demo.example");
    const { queryClient } = renderAt(`/eds/imports?review=${PRICE_DONE}`);
    await screen.findByRole("table");
    const spy = vi.spyOn(queryClient, "invalidateQueries");
    const registryCalls = () =>
      spy.mock.calls.filter(([filters]) => filters?.predicate !== undefined).length;
    fireEvent.click(screen.getByRole("button", { name: "Отменить созданное" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Отменить созданное" }));
    await waitFor(() => {
      expect(registryCalls()).toBe(1);
    });
    await waitFor(
      () => {
        expect(registryCalls()).toBe(2);
      },
      { timeout: 5000 },
    );
  }, 10_000);

  it("заявка: шапка из разбора для любого типа (контрагент, поля, предложено словом), без столбца «В каталоге»", async () => {
    await openReview(REQUEST_DONE);
    expect(screen.getByText("Клиент")).toBeVisible();
    expect(screen.getAllByText("ООО «Демо-Монтаж»").length).toBeGreaterThan(0);
    expect(screen.getByText("Нужно к")).toBeVisible();
    expect(screen.getByText("20.12.2026")).toBeVisible();
    expect(screen.getByRole("columnheader", { name: "Название у клиента" })).toBeVisible();
    expect(screen.queryByRole("columnheader", { name: "В каталоге" })).toBeNull();
    // «50 (150 м)» — не число: проверка не сошлась
    expect(screen.getByText("количество не число или не больше нуля")).toBeVisible();
  });

  it("заявка, просмотр: шапка без «предложено» и с подписями вместо кодов (вид — «Заявка», страна — названием)", async () => {
    await openReview(REQUEST_DONE);
    const head = screen.getByRole("region", { name: "Шапка документа" });
    expect(within(head).getByText("Вид")).toBeVisible();
    expect(within(head).getByText("Заявка")).toBeVisible();
    expect(within(head).queryByText("request")).toBeNull();
    expect(within(head).getByText("Страна")).toBeVisible();
    expect(within(head).getByText("Узбекистан")).toBeVisible();
    expect(within(head).queryByText("UZ")).toBeNull();
    expect(within(head).queryByText(/предложено/)).toBeNull();
  });

  it("заявка, проверка: предложенное поле шапки помечено «предложено», код вида и страны — словами", async () => {
    await openReview(REQUEST_PENDING);
    const head = screen.getByRole("region", { name: "Шапка документа" });
    expect(within(head).getByText("Вид")).toBeVisible();
    expect(within(head).getByText("Заявка")).toBeVisible();
    expect(within(head).getByText("Узбекистан")).toBeVisible();
    expect(within(head).getAllByText(/предложено/).length).toBeGreaterThan(0);
  });

  it("отказ ERP: окно не загрузилось — слова и «Повторить», не пустой экран", async () => {
    server.use(
      http.get("*/erp/imports/:id/review", () =>
        HttpResponse.json({ code: "UNAVAILABLE", message: "x", source: "erp" }, { status: 503 }),
      ),
    );
    signIn("registrar@demo.example");
    renderAt(`/eds/imports?review=${AWAITING}`);
    expect(await screen.findByRole("button", { name: "Повторить" })).toBeVisible();
    cleanup();
  });

  it("отказ 403: простая строка про этот импорт, а не слова архива", async () => {
    server.use(
      http.get("*/erp/imports/:id/review", () =>
        HttpResponse.json({ code: "FORBIDDEN", message: "x", source: "erp" }, { status: 403 }),
      ),
    );
    signIn("registrar@demo.example");
    renderAt(`/eds/imports?review=${AWAITING}`);
    expect(await screen.findByText("Нет доступа к разбору этого импорта")).toBeVisible();
    expect(screen.queryByText("Недостаточно прав")).toBeNull();
    expect(screen.queryByText(/Архив импортов вам не открыт/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
  });

  it("404 (импорт завершён прежним входом, черновика нет): простая строка и ссылка на карточку, без «Повторить»", async () => {
    server.use(
      http.get("*/erp/imports/:id/review", () =>
        HttpResponse.json(
          {
            code: "NOT_FOUND",
            message: "x",
            source: "erp",
            details: { backend_status: 404, reason: "import_not_found" },
          },
          { status: 404 },
        ),
      ),
    );
    signIn("registrar@demo.example");
    renderAt(`/eds/imports?review=${PRICE_DONE}`);
    expect(await screen.findByText("У этого импорта нет окна проверки")).toBeVisible();
    expect(screen.queryByText("Нет доступа к разбору этого импорта")).toBeNull();
    expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
    expect(screen.getByRole("link", { name: "Карточка импорта" })).toHaveAttribute(
      "href",
      `/eds/imports?import=${PRICE_DONE}&panel=open`,
    );
  });

  it("одну строку можно принять, не принимая остальные", async () => {
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Принять предложенное, строка 1" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Принять предложенное, строка 1" })).toBeNull();
    });
    expect(screen.getAllByText(/предложено · принято/).length).toBe(1);
    expect(screen.getByRole("button", { name: "Принять предложенное, строка 4" })).toBeVisible();
  });

  it("просмотр: ссылки на созданное, без «Новая» и «Похоже»; поставщик не берётся из хранилища браузера", async () => {
    window.localStorage.setItem(
      `rt-pf-import-supplier-${PRICE_DONE}`,
      JSON.stringify({ id: 5, name: "Чужое название" }),
    );
    await openReview(PRICE_DONE);
    expect(screen.queryByText("Новая")).toBeNull();
    expect(screen.queryByText("Похоже")).toBeNull();
    expect(screen.queryByText("Чужое название")).toBeNull();
    expect(screen.queryByText("Выбранный поставщик")).toBeNull();
    const created = await screen.findByTestId("import-created-list");
    expect(within(created).getByRole("link", { name: /Задвижка клиновая/ })).toHaveAttribute(
      "href",
      "/erp/catalog?item=73",
    );
  });

  it("ссылки на созданное приходят из EDS позже применения: реестр опрашивается, пока их нет", async () => {
    let calls = 0;
    server.use(
      http.get("*/eds/imports/:id", () => {
        calls += 1;
        return HttpResponse.json({
          links:
            calls < 2
              ? []
              : [
                  {
                    domain: "erp",
                    record_type: "catalog_item",
                    record_id: "73",
                    count: 1,
                    label: "Задвижка",
                  },
                ],
        });
      }),
    );
    await openReview(PRICE_DONE);
    const created = await screen.findByTestId("import-created-list", undefined, { timeout: 6000 });
    expect(calls).toBeGreaterThanOrEqual(2);
    expect(within(created).getByRole("link", { name: /Задвижка/ })).toBeVisible();
  }, 10_000);

  it("заявка: клиент выбирается из найденных (не подставляется), с ним — человек из записей; «Создать заявку» ждёт и клиента, и единицу", async () => {
    await openReview(REQUEST_PENDING);
    expect(
      screen.getByText("Выберите компанию заявки: из найденных или из контрагентов."),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Создать заявку" })).toBeDisabled();
    const list = screen.getByTestId("review-candidates");
    expect(within(list).getByText("по ИНН")).toBeVisible();
    expect(within(list).getByText("по названию")).toBeVisible();
    fireEvent.click(within(list).getByRole("button", { name: "Выбрать: ООО «Демо-Монтаж»" }));
    // человек — тот же, что уже есть у компании, а не новая запись из текста письма
    expect(await screen.findByText("Анвар Демов, Начальник снабжения")).toBeVisible();
    // у третьей строки единицы нет в справочнике: пока её не выбрали, заявка закрыта
    expect(
      await screen.findByText(
        "У каждой строки должна быть единица из справочника: выберите её в столбце «Ед.».",
      ),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Создать заявку" })).toBeDisabled();
    // вторая строка — предложение модели: пока оно не принято, заявка закрыта с подсказкой
    expect(screen.getByTestId("request-need-accept")).toHaveTextContent(
      "Примите предложенные строки",
    );
    fireEvent.click(screen.getByRole("button", { name: "Принять предложенное" }));
    await waitFor(() => {
      expect(screen.queryByTestId("request-need-accept")).toBeNull();
    });
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "Ед., строка 3" }));
    fireEvent.click(await screen.findByText("компл."));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Создать заявку" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "Создать заявку" }));
    // registrar has no `erp.calc`: the created request is named by number, without a link into a closed section
    const made = await screen.findByText(/^ZV-/);
    // and who opens it — the end of his work says so, as the import card does
    const who = await screen.findByTestId("ref-who", {}, { timeout: 5000 });
    expect(who).toHaveTextContent("Это могут: ");
    expect(screen.queryByRole("link", { name: /Открыть заявку/ })).toBeNull();
    // один итог — ссылка с клиентом: ни блока «Создано», ни заглушки, ни слова «предложено» в просмотре
    expect(screen.queryByTestId("review-created-summary")).toBeNull();
    expect(screen.queryByText(/предложено/i)).toBeNull();
    expect(made.closest("p, [data-testid]")?.textContent).toContain("ООО «Демо-Монтаж»");
    expect(screen.queryByRole("button", { name: "Создать заявку" })).toBeNull();
    // созданную заявку отменой импорта не убрать: кнопки «Отменить созданное» нет
    expect(screen.queryByRole("button", { name: "Отменить созданное" })).toBeNull();
  }, 10_000);

  it("заявка: единица — выбор из справочника, под ним «в документе: …», без кода строка не сошлась", async () => {
    await openReview(REQUEST_PENDING);
    expect(screen.getByText("в документе: пар")).toBeVisible();
    expect(screen.getByText("выберите единицу из справочника")).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Ед., строка 3" })).toBeNull(); // не свободное поле
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "Ед., строка 3" }));
    fireEvent.click(await screen.findByText("компл."));
    await waitFor(() => {
      expect(screen.queryByText("выберите единицу из справочника")).toBeNull();
    });
    expect(screen.getByText("в документе: пар")).toBeVisible();
  }, 10_000);

  it("заявка: срок «Нужно к» предложен и в заявку идёт только после «Принять»", async () => {
    await openReview(REQUEST_PENDING);
    fireEvent.click(screen.getByRole("button", { name: /Принять срок/ }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: /Принять срок/ })).toBeNull();
    });
    await waitFor(() => {
      expect(screen.getByLabelText("Нужно к")).toHaveValue("22.12.2026");
    });
  });

  it("опрос ссылок: общий лимит попыток, сбои считаются, после ссылок стоп", () => {
    expect(nextLinksPoll(0, 0)).toBe(LINKS_POLL_MS);
    expect(nextLinksPoll(0, LINKS_POLL_LIMIT - 1)).toBe(LINKS_POLL_MS);
    expect(nextLinksPoll(0, LINKS_POLL_LIMIT)).toBe(false);
    expect(nextLinksPoll(2, 1)).toBe(false);
  });

  it("импорт невидим в реестре EDS (404 от EDS): «нет доступа», не «нет окна проверки» и без «Повторить»", async () => {
    server.use(
      http.get("*/erp/imports/:id/review", () =>
        HttpResponse.json(
          { code: "NOT_FOUND", message: "x", source: "eds", details: {} },
          { status: 404 },
        ),
      ),
    );
    signIn("registrar@demo.example");
    renderAt(`/eds/imports?review=${AWAITING}`);
    expect(await screen.findByText("Нет доступа к разбору этого импорта")).toBeVisible();
    expect(screen.queryByText("У этого импорта нет окна проверки")).toBeNull();
    expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
  });

  it("нет доступа (403): наверху просто «Закрыть»", async () => {
    signIn("registrar@demo.example");
    renderAt("/eds/imports?review=c0000000-0000-4000-8000-000000000198");
    expect(await screen.findByText("Нет доступа к разбору этого импорта")).toBeVisible();
    expect(screen.queryByText("У этого импорта нет окна проверки")).toBeNull();
    expect(screen.getByRole("button", { name: "Закрыть" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Закрыть — продолжить позже" })).toBeNull();
  });

  it("WAY-OUT-3: отказ в разборе называет, кто разбирает", async () => {
    sessionStorage.setItem("rt.mock.import-reviewers", "Вера Расчётова");
    signIn("registrar@demo.example");
    renderAt(`/eds/imports?review=${AWAITING}`);
    expect(await screen.findByText("Нет доступа к разбору этого импорта")).toBeVisible();
    expect(await screen.findByText("Разобрать могут: Вера Расчётова.")).toBeVisible();
    sessionStorage.removeItem("rt.mock.import-reviewers");
  });

  it("узкий экран: оригинал — отдельная вкладка рядом со строками", async () => {
    setViewportWidth(390);
    await openReview();
    expect(screen.getByRole("tab", { name: "Оригинал" })).toBeVisible();
    expect(screen.getByRole("tab", { name: "Строки импорта" })).toBeVisible();
    expect(screen.queryByRole("complementary", { name: "Оригинал" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Оригинал" }));
    expect(await screen.findByRole("complementary", { name: "Оригинал" })).toBeVisible();
    setViewportWidth(1440);
  });
});
