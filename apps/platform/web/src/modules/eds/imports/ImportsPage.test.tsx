import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { handOverImport, registerLegacyImport, resetImports } from "../../../mocks/edsImports";
import {
  grantRegistrarReview,
  panelEl,
  renderAt,
  setupEdsTests,
  signIn,
} from "../../../test/edsKit";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";

setupEdsTests();
beforeEach(() => {
  resetImports();
});

async function openArchive(email = "registrar@demo.example", search = "") {
  signIn(email);
  const view = renderAt(`/eds/imports${search}`);
  expect(await screen.findByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
  await screen.findByRole("link", { name: /Открыть импорт IMP-\d+-0144/ });
  return view;
}

function row(number: RegExp): HTMLElement {
  const link = screen.getByRole("link", { name: number });
  const tr = link.closest("tr");
  if (!tr) throw new Error("нет строки");
  return tr;
}

describe("«Документы → Импорт»: автор без права на архив (IMP-OWN)", () => {
  it("снабженец без «Импорт» открывает архив: видит только свои импорты и грузит по своему разделу", async () => {
    signIn("supply@demo.example");
    // Прайс проверен на прежнем экране: у снабженца появился свой импорт (чужих демо-записей у него нет).
    const registered = await registerLegacyImport(null, "legacy:price", "Насос, 120");
    expect(registered).toBeDefined();
    renderAt("/eds/imports");
    expect(await screen.findByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
    await screen.findByRole("link", {
      name: new RegExp(`Открыть импорт ${registered?.number ?? ""}`),
    });
    expect(screen.queryByRole("link", { name: /Открыть импорт IMP-\d+-0144/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Открыть импорт IMP-\d+-0141/ })).toBeNull();
    // дверь та же, что у «Каталога»: сервер разрешает снабжению прайс — кнопка есть
    expect(await screen.findByRole("button", { name: "Импорт" })).toBeVisible();
  });
});

describe("«Документы → Импорт»: импорт «Разбор заявки» (CALC-PARSE-REQUEST-FILE)", () => {
  it("карточка называет тип «Заявка» и ведёт к расчёту, а не к окну проверки", async () => {
    signIn("supply@demo.example");
    const registered = await registerLegacyImport(null, "legacy:request:RQ-2026-097", "Насос 2 шт");
    expect(registered).toBeDefined();
    renderAt(`/eds/imports?import=${registered?.import_id ?? ""}&panel=open`);
    const panel = await panelEl();
    expect(await within(panel).findByText("Заявка клиента")).toBeVisible();
    expect(within(panel).getByText(/Платформа · Разбор заявки/)).toBeVisible();
    const open = within(panel).getByRole("link", { name: "Открыть расчёт" });
    expect(open).toHaveAttribute("href", "/erp/calc/RQ-2026-097");
    expect(within(panel).queryByRole("link", { name: "Открыть проверку" })).toBeNull();
  });
});

describe("«Документы → Импорт»: архив (доска 150)", () => {
  it("виды со счётчиками, колонки и состояния словами; причина «Не прочитан»; тип «—», пока не известен", async () => {
    await openArchive();
    const tabs = screen.getByRole("tablist");
    expect(within(tabs).getByRole("tab", { name: "Все 8" })).toBeVisible();
    expect(within(tabs).getByRole("tab", { name: "Ждут проверки 2" })).toBeVisible();
    expect(within(tabs).getByRole("tab", { name: "Мои 5" })).toBeVisible();
    // из Кабинета в этот реестр ничего не приходит — такого вида нет
    expect(within(tabs).queryByRole("tab", { name: /От партнёров/ })).toBeNull();
    expect(within(tabs).getByRole("tab", { name: "Не прочитаны 2" })).toBeVisible();
    for (const column of ["Номер и файл", "Тип", "Откуда", "Кто и когда", "Состояние", "Создано"]) {
      expect(screen.getByRole("columnheader", { name: column })).toBeVisible();
    }
    const unread = row(/Открыть импорт IMP-\d+-0140/);
    expect(within(unread).getByText("Не прочитан")).toBeVisible();
    expect(within(unread).getByText("файл не удалось прочитать")).toBeVisible();
    expect(within(unread).getByText("Прайс", { selector: "td" })).toBeVisible();
    expect(within(row(/Открыть импорт IMP-\d+-0144/)).getByText("Ждёт проверки")).toBeVisible();
    expect(within(row(/Открыть импорт IMP-\d+-0143/)).getByText("Разбирается")).toBeVisible();
    expect(
      within(row(/Открыть импорт IMP-\d+-0138/)).getByText("Ждёт вашего решения"),
    ).toBeVisible();
    // registrar has no `erp.calc`: the number is read, not a link into a closed section (WAY-TAILS-1)
    const made = within(row(/Открыть импорт IMP-\d+-0141/)).getByTestId("import-open-request");
    expect(made).toHaveTextContent(/^ЗВ-/);
    expect(within(made).queryByRole("link")).toBeNull();
  });

  it("«Открыть проверку» нет в строках архива: проверка открывается из бокового окна", async () => {
    await openArchive();
    expect(screen.queryByRole("button", { name: /Открыть проверку/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Открыть проверку/ })).toBeNull();
  });

  it("вид «Ждут проверки» оставляет два импорта, поиск — по имени файла", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("tab", { name: /Ждут проверки/ }));
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: /IMP-\d+-0141/ })).toBeNull();
    });
    expect(screen.getAllByRole("link", { name: /Открыть импорт/ })).toHaveLength(2);
    fireEvent.click(screen.getByRole("tab", { name: /Все/ }));
    fireEvent.change(screen.getByRole("searchbox", { name: /Название файла, номер/ }), {
      target: { value: "спецификация" },
    });
    await waitFor(() => {
      expect(screen.getAllByRole("link", { name: /Открыть импорт/ })).toHaveLength(1);
    });
    expect(screen.getByRole("link", { name: /IMP-\d+-0140/ })).toBeVisible();
  });

  it("поиск без совпадений — одна строка, а не пустая таблица", async () => {
    await openArchive();
    fireEvent.change(screen.getByRole("searchbox", { name: /Название файла, номер/ }), {
      target: { value: "нет-такого-файла" },
    });
    expect(await screen.findByText("Ничего не найдено")).toBeVisible();
  });

  it("строка открывает боковое окно: номер, файл, «Скачать исходный файл», «Отменить импорт» у своего", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }));
    const panel = await panelEl();
    expect(await within(panel).findByText(/IMP-\d+-0144/)).toBeVisible();
    expect(within(panel).getByText("КП Демо-насосы 28.11.pdf")).toBeVisible();
    expect(within(panel).getByRole("button", { name: "Скачать исходный файл" })).toBeVisible();
    expect(within(panel).getByText("Ждёт проверки")).toBeVisible();
    expect(within(panel).getByText("Вы")).toBeVisible();
    expect(within(panel).getByRole("button", { name: "Отменить импорт" })).toBeVisible();
    // «Ждёт проверки» ведёт в окно проверки (ИМП-2Б)
    expect(within(panel).getByRole("link", { name: "Открыть проверку" })).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/eds\/imports\?review=c0000000-/),
    );
  });

  it("автор без права на снабжение открывает проверку своего импорта: ERP пускает автора (F7)", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }));
    const panel = await panelEl();
    expect(await within(panel).findByRole("link", { name: "Открыть проверку" })).toBeVisible();
    expect(within(panel).queryByTestId("import-review-by")).toBeNull();
  });

  it("чужой импорт без права на снабжение: вместо «Открыть проверку» — подпись, кто проверяет (автор), не роль", async () => {
    handOverImport("c0000000-0000-4000-8000-000000000144");
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }));
    const panel = await panelEl();
    const hint = await within(panel).findByTestId("import-review-by");
    expect(hint).toHaveTextContent(/^Проверяет .+\.$/);
    expect(hint).not.toHaveTextContent("снабжение");
    expect(within(panel).queryByRole("link", { name: "Открыть проверку" })).toBeNull();
  });

  it("WAY-OUT-3: автор, которому окно не открывается, видит, кто разбирает", async () => {
    sessionStorage.setItem("rt.mock.import-reviewers", "Вера Расчётова");
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }));
    const panel = await panelEl();
    expect(await within(panel).findByTestId("import-review-by")).toHaveTextContent(
      "Разобрать могут: Вера Расчётова.",
    );
    expect(within(panel).queryByRole("link", { name: "Открыть проверку" })).toBeNull();
    sessionStorage.removeItem("rt.mock.import-reviewers");
  });

  it("N2: право раздела есть, но ERP окно не откроет (`can_review: false`) — кнопки нет, как бы ни считал клиент", async () => {
    grantRegistrarReview();
    handOverImport("c0000000-0000-4000-8000-000000000144");
    server.use(
      http.get("*/eds/imports/:id", () =>
        HttpResponse.json({
          id: "c0000000-0000-4000-8000-000000000144",
          number: "IMP-2026-0144",
          file: null,
          type_code: "price_list",
          type_confirmed: false,
          state: "awaiting_review",
          unread_reason: null,
          source: "platform",
          source_ref: null,
          author: { id: "9", name: "Коллега Автор", initials: "КА" },
          mine: false,
          created_at: "2026-12-01T08:00:00Z",
          updated_at: "2026-12-01T08:00:00Z",
          links: [],
          parts: [],
          can_cancel: false,
          can_reread: false,
          can_review: false,
        }),
      ),
    );
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }));
    const panel = await panelEl();
    expect(await within(panel).findByTestId("import-review-by")).toBeVisible();
    expect(within(panel).queryByRole("link", { name: "Открыть проверку" })).toBeNull();
  });

  it("чужой импорт с правом на снабжение: «Открыть проверку» есть", async () => {
    grantRegistrarReview();
    handOverImport("c0000000-0000-4000-8000-000000000144");
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }));
    const panel = await panelEl();
    expect(await within(panel).findByRole("link", { name: "Открыть проверку" })).toBeVisible();
  });

  it("чужой и завершённый импорт отменить нельзя: кнопки нет, созданное названо", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0141/ }));
    const panel = await panelEl();
    expect(await within(panel).findByTestId("import-open-request")).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Отменить импорт" })).toBeNull();
  });

  it("завершённый импорт (создано из окна проверки): «Открыть проверку» есть, «Не тот тип?» и «Отменить импорт» нет", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0131/ }));
    const panel = await panelEl();
    expect(await within(panel).findByRole("link", { name: "Открыть проверку" })).toBeVisible();
    expect(within(panel).getByText("Завершён")).toBeVisible();
    expect(within(panel).queryByText("Не тот тип?")).toBeNull();
    expect(within(panel).queryByRole("button", { name: "Отменить импорт" })).toBeNull();
    expect(within(panel).queryByTestId("import-reread")).toBeNull();
  });

  it("тип не определён — тупика нет: «Что это за файл?», один выбор, и импорт уходит на проверку с этим типом", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0142/ }));
    const panel = await panelEl();
    expect(await within(panel).findByText("тип файла не определён")).toBeVisible();
    expect(within(panel).getByText("Что это за файл?")).toBeVisible();
    expect(within(panel).getByRole("button", { name: "Заявка клиента" })).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Прочитать заново" })).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "Прайс поставщика" }));
    expect(await within(panel).findByText("Ждёт проверки")).toBeVisible();
    expect(within(panel).getByText("Прайс")).toBeVisible();
    expect(within(panel).queryByText("Что это за файл?")).toBeNull();
    expect(within(panel).queryByText("тип файла не определён")).toBeNull();
    // Карточка не оставляет «Ждёт проверки» без пути: «Открыть проверку» ведёт в окно, тип можно сменить, но не перечитать тем же
    expect(within(panel).getByRole("link", { name: "Открыть проверку" })).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/eds\/imports\?review=/),
    );
    expect(within(panel).getByRole("button", { name: "Прайс поставщика" })).toBeDisabled();
    expect(within(panel).getByRole("button", { name: "Заявка клиента" })).toBeEnabled();
    expect(within(panel).queryByRole("button", { name: "Прочитать заново" })).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "Заявка клиента" }));
    await waitFor(
      () => {
        expect(within(panel).getByRole("button", { name: /Заявка клиента/ })).toBeDisabled();
      },
      { timeout: 4000 },
    );
  });

  it("не прочитан по другой причине: «Прочитать заново», у чужого и завершённого импорта кнопок нет", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0140/ }));
    let panel = await panelEl();
    expect(await within(panel).findByRole("button", { name: "Прочитать заново" })).toBeVisible();
    cleanup();
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0141/ }));
    panel = await panelEl();
    await within(panel).findByTestId("import-open-request");
    expect(within(panel).queryByRole("button", { name: "Прочитать заново" })).toBeNull();
    expect(within(panel).queryByText("Что это за файл?")).toBeNull();
  });

  it("не прочитан с известным типом: «Открыть проверку» открывает пустую таблицу, строку можно добавить; без типа или чужой — действия нет", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0142/ }));
    let panel = await panelEl();
    await within(panel).findByText("Что это за файл?");
    expect(within(panel).queryByRole("button", { name: "Открыть проверку" })).toBeNull();
    expect(within(panel).queryByRole("button", { name: /вручную/ })).toBeNull();
    cleanup();
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0140/ }));
    panel = await panelEl();
    fireEvent.click(await within(panel).findByRole("button", { name: "Открыть проверку" }));
    expect(await screen.findByRole("button", { name: "Добавить строку" })).toBeVisible();
    cleanup();
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0141/ }));
    panel = await panelEl();
    await within(panel).findByTestId("import-open-request");
    expect(within(panel).queryByRole("button", { name: "Открыть проверку" })).toBeNull();
  });

  it("отмена своего импорта: подтверждение, затем состояние «Отменён» без кнопки", async () => {
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0143/ }));
    const panel = await panelEl();
    fireEvent.click(await within(panel).findByRole("button", { name: "Отменить импорт" }));
    const dialog = await screen.findByRole("dialog", { name: /Отменить импорт IMP-\d+-0143\?/ });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отменить импорт" }));
    await waitFor(() => {
      expect(within(panel).queryByRole("button", { name: "Отменить импорт" })).toBeNull();
    });
    expect(within(panel).getByText("Отменён")).toBeVisible();
  });

  it("отказ EDS показывается его словами", async () => {
    server.use(
      http.post("*/eds/imports/:id/cancel", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "По импорту уже создано — отмена закрыта.",
            source: "eds",
            details: { reason: "import_in_use" },
          },
          { status: 409 },
        ),
      ),
    );
    await openArchive();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0143/ }));
    const panel = await panelEl();
    fireEvent.click(await within(panel).findByRole("button", { name: "Отменить импорт" }));
    const dialog = await screen.findByRole("dialog", { name: /Отменить импорт/ });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отменить импорт" }));
    expect(await within(panel).findByRole("alert")).toHaveTextContent(
      "По импорту уже создано — отмена закрыта.",
    );
  });

  it("читающий архив без возможности «Импорт»: грузит по своему разделу, «Отменить» чужого нет", async () => {
    await openArchive("manager@demo.example");
    // расчёт открыт ему полностью — сервер разрешает загрузить заявку, дверь та же
    expect(await screen.findByRole("button", { name: "Импорт" })).toBeVisible();
    fireEvent.click(screen.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }));
    const panel = await panelEl();
    await within(panel).findByText(/IMP-\d+-0144/);
    expect(within(panel).queryByRole("button", { name: "Отменить импорт" })).toBeNull();
  });

  it("на телефоне — список карточек, строка открывает лист", async () => {
    setViewportWidth(390);
    await openArchive();
    expect(screen.getByRole("list", { name: "Импорты" })).toBeVisible();
    cleanup();
  });
});

describe("«Документы → Импорт»: вид «Мои на проверке» (OWN-COUNTERS-1)", () => {
  it("есть у того, кто чужие черновики не проверяет и имеет свои на проверке", async () => {
    await openArchive("registrar@demo.example");
    expect(await screen.findByRole("tab", { name: /^Мои на проверке \d+$/ })).toBeVisible();
  });

  it("нет у проверяющего чужие черновики: его число — «Ждут проверки»", async () => {
    signIn("supply@demo.example");
    await registerLegacyImport(null, "legacy:price", "Насос, 120");
    renderAt("/eds/imports");
    expect(await screen.findByRole("tab", { name: /^Ждут проверки/ })).toBeVisible();
    await screen.findByRole("link", { name: /Открыть импорт/ });
    expect(screen.queryByRole("tab", { name: /^Мои на проверке/ })).toBeNull();
  });
});
