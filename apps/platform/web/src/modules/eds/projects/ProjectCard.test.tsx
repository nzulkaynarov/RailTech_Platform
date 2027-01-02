import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { ProjectAwaiting } from "../../../shared/api/generated/model";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { confirmSend } from "../../../test/confirmDialog";
import { chooseOption } from "../../../test/fields";
import { MOCK_NO_BANK_KEY } from "../../../mocks/fixtures/company";
import { resetMarks, setMark } from "../../../mocks/doNotWorkMarks";
import {
  awaitingOf,
  clientStatusOf,
  readProjects,
  toCard,
  writeProject,
} from "../../../mocks/fixtures/projects";
import i18n from "../../../shared/i18n";
import ruProjects from "../../../shared/i18n/ru/projects.json";
import { server } from "../../../test/server";

import { panelEl, renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;
const PDF = () => new File(["%PDF-1.4 demo scan"], "scan.pdf", { type: "application/pdf" });

/**
 * Кнопка появляется после ответа мока. Ждём её дешёвым запросом по тексту, а не `findByRole`: запрос по роли в цикле
 * ожидания считает доступность каждого узла антовской разметки и занимает поток, пока React не успевает отрисовать ответ.
 */
/** OUTBOX: договор уходит клиенту из окна «Отправка»: дождаться получателей и нажать «Отправить». */
async function confirmWindow() {
  await screen.findByText("Азамат Тестов");
  await confirmSend();
}

async function click(panel: HTMLElement, name: string) {
  await waitFor(() => {
    if (
      within(panel).queryAllByText(name).length === 0 &&
      within(panel).queryAllByLabelText(name).length === 0
    )
      throw new Error(`нет кнопки «${name}»`);
  });
  fireEvent.click(within(panel).getByRole("button", { name }));
}

/** A2: «Согласован клиентом» — канал и лицо со стороны клиента, затем кнопка. */
async function agree(panel: HTMLElement, person = "Каримов А., снабженец") {
  await within(panel).findAllByText("Отметить: согласован клиентом");
  await chooseOption(within(panel).getByLabelText("Как клиент сообщил"), "почта");
  fireEvent.change(within(panel).getByLabelText("Кто со стороны клиента"), {
    target: { value: person },
  });
  fireEvent.click(within(panel).getByRole("button", { name: "Отметить: согласован клиентом" }));
}

/** Наша подпись стоит (подписал уполномоченный в EDS): до неё «Отметить: подписан» не предлагается (КОНТРАКТ-РОЛИ). */
function signedByUs(id: number) {
  const found = readProjects().find((p) => p.id === id);
  if (!found?.contract) throw new Error(`нет проекта ${String(id)}`);
  writeProject({ ...found, contract: { ...found.contract, visas: "signed" } });
}

function pick(input: HTMLElement, file: File) {
  fireEvent.change(input, { target: { files: [file] } });
}

/** Карточка проекта: действия по договору и акту — в строках документов в центре (ЕД-7), «panel» — область документов. */
async function openCard(user: string, n: number) {
  signIn(user);
  const view = renderAt(PR(n));
  const panel = await screen.findByRole("region", { name: "Документы проекта" });
  return { ...view, panel };
}

/** Вкладка бокового окна по имени: «Сведения», «История». */
async function sideTab(name: string): Promise<HTMLElement> {
  const side = await panelEl();
  const tab = await within(side).findByRole("tab", { name });
  fireEvent.click(tab);
  return side;
}

describe("Проект: карточка", () => {
  it("шапка, шкала пути, документы КП · Договор · Счёт · Акт с историей, исполнение, журнал", async () => {
    signIn("accountant@demo.example");
    renderAt(PR(97));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Проект ПР-2026-097" }),
    ).toBeVisible();
    const steps = screen.getByRole("list", { name: /Путь заявки/ });
    expect(within(steps).getAllByRole("listitem")).toHaveLength(7);
    expect(within(steps).getByText("Оплата").closest("li")).toHaveAttribute("aria-current", "step");

    const docs = screen.getByRole("region", { name: "Документы проекта" });
    const rows = within(docs).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("КП-2026/110");
    expect(rows[0]).toHaveTextContent("Принято клиентом");
    expect(rows[1]).toHaveTextContent("ДОГ-2026/097");
    expect(rows[1]).toHaveTextContent("Подписан");
    // события документов — только во вкладке «История», в строке их пересказа нет
    expect(rows[1]).not.toHaveTextContent("Демо Бухгалтеров");
    expect(docs).toHaveTextContent("СЧ-2026/131");
    expect(docs).toHaveTextContent("Оплачен");
    expect(docs).toHaveTextContent("АКТ-2026/051");
    expect(docs).toHaveTextContent("Выставлен");

    const execution = screen.getByRole("heading", { name: "Исполнение" }).closest(".ant-card");
    expect(execution).toHaveTextContent("Отгружено");
    expect(execution).toHaveTextContent("TRK-4471");
    expect(execution).not.toHaveTextContent("Склад · Отгрузки"); // без пересказа процесса (СЦ-8)
    // у бухгалтера раздел «Склад» только для чтения — отметок доставки нет (L0-1)
    expect(
      within(execution as HTMLElement).queryByRole("button", { name: "Доставлено" }),
    ).toBeNull();
    expect(screen.queryByRole("heading", { name: "Журнал документов" })).toBeNull();
  });

  it("каждое сведение — один раз: клиент и сумма только в «Сведениях», статус клиента — в шапке, № КП — в строке", async () => {
    signIn("accountant@demo.example");
    renderAt(PR(97));
    const docs = await screen.findByRole("region", { name: "Документы проекта" });
    const side = await sideTab("Сведения");
    const project = readProjects().find((p) => p.id === 97);
    if (!project) throw new Error("нет проекта 97");

    // клиент и менеджер — в «Сведениях» один раз и больше нигде на странице
    expect(within(side).getAllByText(project.client)).toHaveLength(1);
    expect(within(document.body).getAllByText(project.client)).toHaveLength(1);
    // статус для клиента — только тег шапки; в «Сведениях» его нет
    expect(within(side).queryByText("Клиент видит")).toBeNull();
    expect(screen.getAllByText(ruProjects.clientStatus[clientStatusOf(project)])).toHaveLength(1);
    // номер КП — только в строке документа
    expect(within(docs).getAllByText("КП-2026/110")).toHaveLength(1);
    expect(screen.getAllByText("КП-2026/110")).toHaveLength(1); // и нигде больше на странице
    expect(within(side).queryByText("Из КП")).toBeNull();
    // у договора и акта нет своей копии истории и шапки со статусом
    expect(screen.queryByRole("list", { name: "История договора" })).toBeNull();
    expect(screen.queryByRole("list", { name: "История акта" })).toBeNull();
    // колонки справа внутри страницы больше нет
    expect(document.querySelector(".pf-dec-side")).toBeNull();
  });

  it("СЦ-8: в шапке один статус — проблема, если она есть; без договора клиенту не предлагают его согласовать", async () => {
    signIn("director@demo.example");
    renderAt(PR(104));
    await screen.findByRole("region", { name: "Документы проекта" });
    // проекта договора нет: слово для клиента — «Готовим договор», но при проблеме в шапке только она
    expect(screen.getAllByText("Проекта договора нет")).toHaveLength(1);
    expect(screen.queryByText(ruProjects.clientStatus.contract_preparing)).toBeNull();
    expect(screen.queryByText(ruProjects.clientStatus.contract_review)).toBeNull();
  });

  it("СЦ-8: без проблем в шапке — слово для клиента по факту: договор отправлен — «Согласуйте редакцию»", async () => {
    signIn("director@demo.example");
    renderAt(PR(105));
    await screen.findByRole("region", { name: "Документы проекта" });
    expect(screen.getAllByText(ruProjects.clientStatus.contract_review)).toHaveLength(1);
  });

  it("СЦ-8: у проекта без договора в строке «Акт» — «Акта ещё нет.», без просьбы выставить счёт", async () => {
    signIn("director@demo.example");
    renderAt(PR(104));
    const docs = await screen.findByRole("region", { name: "Документы проекта" });
    expect(within(docs).getByText("Акта ещё нет.")).toBeVisible();
    expect(docs).not.toHaveTextContent("выставьте его");
  });

  it("«История»: журнал проекта один, договор/акт — фильтры; пустые вкладки не показываются", async () => {
    signIn("accountant@demo.example");
    renderAt(PR(97));
    await screen.findByRole("region", { name: "Документы проекта" });
    const side = await panelEl();
    // «Маршрут», «Обсуждение», «Документы» никто не наполняет — вкладок нет
    const names = (await within(side).findAllByRole("tab")).map((tab) => tab.textContent);
    expect(names).toEqual(["Сведения", "История"]);

    await sideTab("История");
    const list = within(side).getByRole("list", { name: "История проекта" });
    const all = within(list).getAllByRole("listitem");
    expect(all.length).toBeGreaterThan(1);
    fireEvent.click(within(side).getByRole("button", { name: "Акт" }));
    const onlyAct = within(
      within(side).getByRole("list", { name: "История проекта" }),
    ).getAllByRole("listitem");
    expect(onlyAct.length).toBeLessThan(all.length);
    onlyAct.forEach((li) => {
      expect(li).toHaveTextContent(/акт/i);
    });
  });

  it("менеджер читает карточку, но действий нет: пометка «Только чтение», в окне договора — пояснение", async () => {
    signIn("engineer@demo.example");
    renderAt(PR(105));

    expect(await screen.findByText("Только чтение")).toBeVisible();
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    expect(await within(panel).findByText("ДОГ-2026/105", { exact: false })).toBeVisible();
    expect(
      within(panel).queryByRole("button", { name: /Отметить: согласован клиентом/ }),
    ).toBeNull();
    expect(within(panel).queryByRole("button", { name: "Клиент отклонил договор…" })).toBeNull();
  });

  it("ПОДПИСЬ-1: на странице «Только чтение» «На подпись» закрыта, причина названа словами", async () => {
    signIn("engineer@demo.example");
    renderAt(PR(105));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    const button = await within(panel).findByRole("button", { name: "На подпись" });
    expect(button).toBeDisabled();
    // причина — в подписи обёртки: что нужно и кто выдаёт; не молчаливая кнопка
    const wrapper = button.closest("span[aria-label]");
    // ACCESS-HINT: кто может — держатели раздела (список приходит отдельным запросом)
    await waitFor(() => {
      expect(wrapper?.getAttribute("aria-label") ?? "").toMatch(
        /^У вас нет возможности работать с договорами\. Это могут: .+\.$/,
      );
    });
    expect(wrapper?.getAttribute("aria-label")).not.toMatch(
      /Нужна возможность|Выдают возможности|«/,
    );
    // «Только чтение» — одна отметка в шапке, без повторов «Только просмотр.» в теле страницы
    expect(screen.queryByText("Только просмотр.")).toBeNull();
  });

  it("у черновика счёта нет «На подпись», а строка говорит, когда она появится", async () => {
    signIn("accountant@demo.example");
    const project = readProjects().find((p) => p.invoices.length > 0);
    if (!project) throw new Error("no project with an invoice in the mocks");
    writeProject({
      ...project,
      invoices: project.invoices.map((i) => ({ ...i, status: "to_issue" })),
    });
    renderAt(PR(project.id));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    expect(
      await within(panel).findByText("«На подпись» — после выставления счёта в «Финансах»", {
        exact: false,
      }),
    ).toBeVisible();
    const row = within(panel)
      .getByText(project.invoices[0]?.number ?? "")
      .closest("li");
    expect(within(row as HTMLElement).queryByRole("button", { name: "На подпись" })).toBeNull();
  });

  it("у возвращённого акта нет «На подпись», вместо неё — когда она появится", async () => {
    signIn("accountant@demo.example");
    const project = readProjects().find((p) => p.act);
    if (!project?.act) throw new Error("no project with an act in the mocks");
    writeProject({ ...project, act: { ...project.act, status: "returned" } });
    renderAt(PR(project.id));
    const hint = await screen.findByText("«На подпись» — после повторного выпуска акта");
    expect(
      within(hint.parentElement as HTMLElement).queryByRole("button", { name: "На подпись" }),
    ).toBeNull();
  });

  it("акт, подписанный нашей стороной и ждущий клиента: вместо «На подпись» — «Уже подписан»", async () => {
    signIn("accountant@demo.example");
    const project = readProjects().find((p) => p.act?.status === "issued");
    if (!project) throw new Error("no project with an issued act in the mocks");
    const card = toCard(project, true);
    if (!card.act) throw new Error("no act on the card");
    const act = { ...card.act, can_request_signing: false, signing_refusal: "ALREADY_SIGNED" };
    server.use(http.get("*/eds/projects/:ref", () => HttpResponse.json({ ...card, act })));
    renderAt(PR(project.id));
    const hint = await screen.findByText("Уже подписан");
    expect(
      within(hint.parentElement as HTMLElement).queryByRole("button", { name: "На подпись" }),
    ).toBeNull();
  });

  function renderContract(refusal: string, patch: Record<string, unknown> = {}) {
    signIn("accountant@demo.example");
    const project = readProjects().find((p) => p.contract);
    if (!project) throw new Error("no project with a contract in the mocks");
    const card = toCard(project, true);
    if (!card.contract) throw new Error("no contract on the card");
    const contract = {
      ...card.contract,
      status: "client_agreed" as const,
      signing_state: null,
      can_request_signing: false,
      signing_refusal: refusal,
      remark: null,
      ...patch,
    };
    server.use(http.get("*/eds/projects/:ref", () => HttpResponse.json({ ...card, contract })));
    renderAt(PR(project.id));
    return card;
  }

  it("договор с открытым замечанием: вместо «На подпись» — что сделать", async () => {
    renderContract("CONTRACT_REMARK_OPEN");
    expect(await screen.findByText("Сначала решите по замечаниям клиента")).toBeVisible();
    expect(screen.queryByRole("button", { name: "На подпись" })).toBeNull();
  });

  it("принята редакция клиента: главная кнопка — новая редакция, замечание видно", async () => {
    renderContract("AGREED_EDITION_OUTSIDE", {
      our_turn: "new_edition",
      actions: ["revise", "reject"],
      agreed_remark: {
        id: 1,
        edition: 1,
        received_at: "2026-10-22T09:00:00Z",
        author_name: "Каримов А.",
        comment: "Замените пункт 2.2",
        file_name: "",
        has_file: false,
        summary: { changed: [], added: [], removed: [], total: 0, comparable: false },
        items: [],
        votes: [],
        awaiting: [],
        deciders: [],
        dispute: false,
        actions: [],
      },
    });
    const button = await screen.findByRole("button", { name: "Подготовить новую редакцию" });
    expect(button).toHaveClass("ant-btn-primary");
    expect(screen.getByText(/подготовьте новую редакцию или внесите/)).toBeVisible();
    const remark = screen.getByTestId("contract-agreed-remark");
    expect(within(remark).getByText("Замените пункт 2.2")).toBeVisible();
    expect(within(remark).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("button", { name: "На подпись" })).toBeNull();
  });

  it("принята редакция клиента, новая не в правах: названо, кто её готовит", async () => {
    const card = renderContract("AGREED_EDITION_OUTSIDE", {
      our_turn: "new_edition",
      actions: [],
    });
    expect(await screen.findByText(/Новую редакцию готовит:/)).toBeVisible();
    expect(card.who_can.request_signing.length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Подготовить новую редакцию" })).toBeNull();
  });

  // CONTRACT-TURN-1: a signature of ours from before the client's edition was accepted makes the refusal «already signed»
  it("ход за нами при нашей подписи: блок не ждёт клиента, обе кнопки на месте", async () => {
    renderContract("ALREADY_SIGNED", {
      our_turn: "new_edition",
      signed_by_us: true,
      signing_state: "signed",
      actions: ["revise", "reject"],
      original_actions: ["record_original"],
    });
    const button = await screen.findByRole("button", { name: "Подготовить новую редакцию" });
    expect(button).toHaveClass("ant-btn-primary");
    expect(screen.getByRole("button", { name: "Внести подписанный оригинал" })).toBeVisible();
    expect(screen.getByText("Принята редакция клиента.")).toBeVisible();
    expect(screen.getByText(/подготовьте новую редакцию или внесите/)).toBeVisible();
    expect(screen.queryByText(/Ждём подписи клиента/)).toBeNull();
  });

  it("замечания без ответа: блок говорит, что ответ за нами, а не что ждём клиента", async () => {
    renderContract("CONTRACT_REMARK_OPEN", {
      status: "project" as const,
      sent_to_client: true,
      our_turn: "answer_remarks",
    });
    expect(await screen.findByText("Клиент прислал замечания: ответ за нами.")).toBeVisible();
    expect(screen.queryByText(/Ждём ответ/)).toBeNull();
  });

  it("наша подпись стоит без запроса подписи: блок ждёт клиента, как и шапка", async () => {
    renderContract("ALREADY_SIGNED", { signed_by_us: true, signing_state: null });
    expect(await screen.findByText(/наша подпись уже есть\. Ждём подписи клиента/)).toBeVisible();
    expect(screen.queryByText("Ждёт нашей подписи.")).toBeNull();
  });

  const extraTerms = {
    deviation: "none",
    text: "",
    current: "",
    approved: false,
    printed: true,
    allowed: true,
    needed: false,
    deciders: [],
    actions: ["request_deviation"],
  };
  const draft = { status: "project", sent_to_client: false, template: null, send_blocker: null };

  it("принятую правку ещё не внесли: главная кнопка — «Добавить условия», отправка обычная", async () => {
    renderContract("", {
      ...draft,
      actions: ["send_to_client"],
      extra_terms: { ...extraTerms, needed: true },
    });
    const add = await screen.findByRole("button", { name: "Добавить условия" });
    expect(add).toHaveClass("ant-btn-primary");
    expect(screen.getByRole("button", { name: "На согласование клиенту" })).not.toHaveClass(
      "ant-btn-primary",
    );
  });

  it("без шаблона причина ожидания сказана один раз, словами о дополнительных условиях", async () => {
    renderContract("", {
      ...draft,
      actions: [],
      send_blocker: {
        code: "CONTRACT_DEVIATION_PENDING",
        message: "x",
        missing: [],
        remark: "",
        settings_link: false,
      },
      extra_terms: { ...extraTerms, deviation: "requested", text: "30 дней", actions: [] },
    });
    expect(await screen.findByText(/Дополнительные условия ждут решения/)).toBeVisible();
    expect(screen.queryByTestId("contract-send-blocker")).toBeNull();
  });

  const templated = {
    name: "Договор поставки",
    edition: 1,
    steps: [],
    deviation: "rejected",
    deviation_text: "Оплата за 60 дней",
    visas_required: true,
    actions: [],
  };

  it("отступление одобрено, следующий запрос отклонён: метка «с отступлением», действующий текст виден", async () => {
    renderContract("", {
      ...draft,
      actions: [],
      template: templated,
      extra_terms: {
        ...extraTerms,
        deviation: "rejected",
        current: "Оплата за 45 дней",
        approved: true,
        actions: [],
      },
    });
    expect(await screen.findByText("По шаблону · с отступлением")).toBeVisible();
    expect(screen.queryByText("По шаблону · без отступлений")).toBeNull();
    const block = screen.getByRole("region", { name: "Договор по шаблону" });
    expect(block).toHaveTextContent("Действуют в договоре: Оплата за 45 дней");
  });

  it("у договора по шаблону текст без решения «Права» не называют действующим", async () => {
    renderContract("", {
      ...draft,
      actions: [],
      template: { ...templated, deviation: "requested", actions: ["decide_deviation"] },
      extra_terms: {
        ...extraTerms,
        deviation: "requested",
        current: "Набрано вручную",
        printed: false,
        actions: [],
      },
    });
    const block = await screen.findByRole("region", { name: "Договор по шаблону" });
    expect(block).toHaveTextContent(
      "Примечания договора — решения «Права» не было, в договоре не печатаются: Набрано вручную",
    );
    expect(block).not.toHaveTextContent("Действуют в договоре");
  });

  it("у договора по шаблону одобренный текст без места в договоре назван непечатаемым", async () => {
    renderContract("", {
      ...draft,
      actions: [],
      template: { ...templated, deviation: "approved", deviation_text: "Оплата за 45 дней" },
      extra_terms: {
        ...extraTerms,
        deviation: "approved",
        current: "Оплата за 45 дней",
        approved: true,
        printed: false,
        actions: [],
      },
    });
    const block = await screen.findByRole("region", { name: "Договор по шаблону" });
    expect(block).toHaveTextContent(
      "Одобрены «Правом», в договоре не печатаются: Оплата за 45 дней",
    );
  });

  it("отказ на «Согласен» по замечаниям у договора по шаблону сказан один раз", async () => {
    renderContract("CONTRACT_REMARK_OPEN", {
      ...draft,
      sent_to_client: true,
      actions: [],
      template: { ...templated, deviation: "none", deviation_text: "", visas_required: false },
      remark: {
        id: 1,
        edition: 1,
        received_at: "2026-10-22T09:00:00Z",
        author_name: "Контактное лицо",
        comment: "Замените пункт 2.2",
        file_name: "",
        has_file: false,
        summary: { changed: [], added: [], removed: [], total: 0, comparable: false },
        items: [],
        votes: [],
        awaiting: [],
        deciders: [],
        dispute: false,
        actions: ["vote"],
      },
    });
    server.use(
      http.post("*/eds/projects/:ref/contract", () =>
        HttpResponse.json(
          { code: "contract_transition_not_allowed", message: "x", source: "erp" },
          { status: 409 },
        ),
      ),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Согласен" }));
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it.each([
    ["ALREADY_REQUESTED", "Уже на подписи"],
    ["ALREADY_SIGNED", "Уже подписан"],
  ])("счёт с отказом %s: вместо «На подпись» — подсказка", async (refusal, text) => {
    signIn("accountant@demo.example");
    const project = readProjects().find((p) => p.invoices.length > 0);
    if (!project) throw new Error("no project with an invoice in the mocks");
    const card = toCard(project, true);
    server.use(
      http.get("*/eds/projects/:ref", () =>
        HttpResponse.json({
          ...card,
          invoices: card.invoices.map((i) => ({
            ...i,
            can_request_signing: false,
            signing_refusal: refusal,
          })),
        }),
      ),
    );
    renderAt(PR(project.id));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    const number = await within(panel).findByText(card.invoices[0]?.number ?? "");
    const row = number.closest("li") as HTMLElement;
    expect(row).toHaveTextContent(text);
    expect(within(row).queryByRole("button", { name: "На подпись" })).toBeNull();
  });

  it("ПОДПИСЬ-1: отказ 403 по «На подпись» показан сообщением со словами, а не молчит", async () => {
    signIn("accountant@demo.example");
    server.use(
      http.post("*/eds/projects/:ref/signing", () =>
        HttpResponse.json(
          {
            code: "FORBIDDEN",
            message: "Раздел или действие не положены вашей роли.",
            source: "bff",
          },
          { status: 403 },
        ),
      ),
    );
    renderAt(PR(105));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    await click(panel, "На подпись");
    expect(
      await screen.findByText(
        /^Не удалось отправить на подпись: у вас нет такой возможности\. Её выдают: .*Демо Админов.*\.$/,
      ),
    ).toBeVisible();
  });

  it("ПОДПИСЬ-1: отказ 403, имён нет в ответе, — сообщение заканчивается на первом предложении", async () => {
    signIn("accountant@demo.example");
    server.use(
      http.post("*/eds/projects/:ref/signing", () =>
        HttpResponse.json({ code: "FORBIDDEN", message: "x", source: "bff" }, { status: 403 }),
      ),
      http.get("*/me/capabilities", () => HttpResponse.json({ groups: [], capabilities: [] })),
    );
    renderAt(PR(105));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    await click(panel, "На подпись");
    expect(
      await screen.findByText("Не удалось отправить на подпись: у вас нет такой возможности."),
    ).toBeVisible();
  });

  // Настоящие отказы ERP при `request-signing` (`signing_outbound.py`, все 409): BFF отдаёт код в `details.reason`
  // строчными. Каждый называется своими словами, а не общим «Договор уже в другом статусе».
  it.each([
    ["not_issued", "Документ ещё не выставлен: на подпись уходит только выставленный."],
    ["no_number", "У документа нет номера."],
    ["already_requested", "Документ уже на подписи."],
    ["already_signed", "Документ уже подписан. Исправление — новый документ."],
    ["document_closed", "Документ отменён — подписывать нечего."],
    [
      "no_crm_user",
      "Ваша учётная запись ещё не связана с профилем сотрудника: отправить на подпись нельзя.",
    ],
  ])("ПОДПИСЬ-1: отказ ERP «%s» назван своими словами", async (reason, text) => {
    signIn("accountant@demo.example");
    server.use(
      http.post("*/eds/projects/:ref/signing", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Объект изменился. Обновите страницу.",
            source: "erp",
            details: { backend_status: 409, backend_code: reason.toUpperCase(), reason },
          },
          { status: 409 },
        ),
      ),
    );
    renderAt(PR(105));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    await click(panel, "На подпись");
    const shown = await screen.findByText(
      new RegExp(
        `Не удалось отправить на подпись: ${text.charAt(0).toLowerCase()}${text.slice(1)}`,
      ),
    );
    expect(shown).toBeVisible();
    expect(shown.textContent).not.toMatch(/уже в другом статусе/);
  });

  it("ПОДПИСЬ-1: 409 без известного кода говорит общими словами, не выдавая их за причину документа", async () => {
    signIn("accountant@demo.example");
    server.use(
      http.post("*/eds/projects/:ref/signing", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "conflict",
            source: "erp",
            details: { reason: "новый_код" },
          },
          { status: 409 },
        ),
      ),
    );
    renderAt(PR(105));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    await click(panel, "На подпись");
    expect(await screen.findByText(/Не удалось отправить на подпись: /)).toBeVisible();
  });

  it("ПОДПИСЬ-1: у счёта «На подпись» закрыта без «Финансов» (ERP: finance.invoice), у договора открыта", async () => {
    // директор: «Проекты» — полный, «Операции · Финансы» — только чтение (platform-rbac.yaml)
    signIn("director@demo.example");
    renderAt(PR(97));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    await within(panel).findAllByText("На подпись");
    const buttons = within(panel).getAllByRole("button", { name: "На подпись" });
    const disabled = buttons.filter((b) => b.hasAttribute("disabled"));
    expect(disabled.length).toBeGreaterThan(0);
    // причина написана один раз над строками счетов — закрытая кнопка ссылается на неё через `aria-describedby`
    expect(disabled[0]?.closest(".pf-signing-denied")).toHaveAccessibleDescription(
      /Финанс|возможност/i,
    );
  });

  it("ACCESS-HINT: отказ по счёту называет тех, кто может его выставить (бухгалтера), а не тех, кто выдаёт права", async () => {
    signIn("director@demo.example");
    renderAt(PR(97));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    await within(panel).findAllByText("На подпись");
    const disabled = within(panel)
      .getAllByRole("button", { name: "На подпись" })
      .filter((b) => b.hasAttribute("disabled"));
    const wrapper = disabled[0]?.closest(".pf-signing-denied");
    await waitFor(() => {
      expect(wrapper).toHaveAccessibleDescription(
        /^У вас нет возможности работать со счетами\. Это могут: .*Бухгалтер.*\.$/,
      );
    });
    expect(wrapper).not.toHaveAccessibleDescription(/Её выдают|Выдают возможности/);
    expect(wrapper).not.toHaveAttribute("aria-label");
  });

  it("Х-8: у компании проекта «Не работать» — полоса с причиной, а договор в работе остаётся на месте", async () => {
    resetMarks();
    setMark("2001", "АО «Демо-Транс»", {
      reason: "Спор по оплате прошлой поставки",
      set_by: "Менеджер Демо",
      set_at: "2026-11-23T09:30:00Z",
      until: null,
    });
    signIn("director@demo.example");
    renderAt(PR(105));
    expect(
      await screen.findByText("С компанией не работаем: Спор по оплате прошлой поставки"),
    ).toBeVisible();
    expect(screen.getByText(/Отметил: Менеджер Демо/)).toBeVisible();
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    expect(await within(panel).findByText("ДОГ-2026/105", { exact: false })).toBeVisible();
    resetMarks();
  });

  it("без отметки полосы нет", async () => {
    resetMarks();
    signIn("director@demo.example");
    renderAt(PR(104));
    await screen.findByRole("region", { name: "Документы проекта" });
    expect(screen.queryByText(/С компанией не работаем/)).toBeNull();
  });

  it("проекта нет — «Проект не найден» со ссылкой на список", async () => {
    signIn("director@demo.example");
    renderAt(PR(999));
    expect(await screen.findByText("Проект не найден")).toBeVisible();
    expect(screen.getByRole("link", { name: "К списку проектов" })).toBeVisible();
  });

  it("номер с чужим годом — тоже «не найден»", async () => {
    signIn("director@demo.example");
    renderAt(`/eds/projects/${encodeURIComponent("ПР-2025-104")}`);
    expect(await screen.findByText("Проект не найден")).toBeVisible();
  });
});

describe("SIGN-DEPUTY-2: шаг подписи на карточке", () => {
  it("сервер шлёт `block: null` — у подписанта есть «Подписать»", async () => {
    const found = readProjects().find((p) => p.id === 97);
    if (!found?.contract) throw new Error("нет проекта 97");
    const awaiting: ProjectAwaiting = {
      waits_for: "sign",
      signing_step: "sign",
      signing_approval_id: "d1a00000-0000-4000-8000-000000000001",
      who: [{ id: 1, name: "Демо Директоров" }],
      block: null,
    };
    writeProject({ ...found, contract: { ...found.contract, mock_awaiting: awaiting } });
    signIn("director@demo.example");
    renderAt(PR(97));

    expect(await screen.findByRole("button", { name: "Подписать" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Открыть" })).toBeNull();
    expect(screen.queryByTestId("signing-block")).toBeNull();
  });
});

describe("Проект: договор (строка документа)", () => {
  it("весь путь: формирование проекта → у контрагента → согласован → ожидает подписания → одно окно «Внести подписанный оригинал»", async () => {
    // проект договора готов, визы бухгалтера и юриста собраны (Х-1) — его можно отправить клиенту
    const { panel } = await openCard("accountant@demo.example", 111);

    // проект не отправлен клиенту
    expect(
      await within(panel).findByText(/Визы собраны\. Договор ждёт подписи уполномоченного/),
    ).toBeVisible();
    expect(within(panel).queryByTestId("contract-send-blocker")).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "На согласование клиенту" }));
    // OUTBOX: договор уходит клиенту только из общего окна «Отправка» — кому, как, от кого, язык, PDF; до «Отправить» он проект
    await screen.findByText("Азамат Тестов"); // окно сначала грузится, затем заменяется готовым
    const dialog = await screen.findByRole("dialog", { name: /Отправить договор .* клиенту\?/ });
    expect(within(dialog).getByText("Азамат Тестов")).toBeInTheDocument();
    expect(within(dialog).getByText("Почта, Кабинет")).toBeInTheDocument();
    expect(within(dialog).getByText("Демо Менеджеров")).toBeInTheDocument();
    expect(within(dialog).getByText("Русский")).toBeInTheDocument();
    expect(within(panel).queryByText(/Договор у контрагента\./)).toBeNull();
    await confirmSend();
    // SEND-TRUE-2: письмо в этот момент только поставлено в отправку
    expect(
      await screen.findByText("Договор поставлен в отправку клиенту на согласование."),
    ).toBeInTheDocument();

    expect(await within(panel).findByText(/Договор у контрагента\./)).toBeVisible();
    signedByUs(111); // подписал уполномоченный: теперь договор ждёт подписи клиента
    await agree(panel);

    expect(await within(panel).findByText(/наша подпись уже есть/)).toBeVisible();
    expect(within(panel).getAllByText("Подписан нами").length).toBeGreaterThan(0);
    // OBL-PAPER-FIX: подпись клиента вносит одно окно; формы «Отметить: подписан» со сканом или заметкой нет
    expect(
      within(panel).getAllByRole("button", { name: "Внести подписанный оригинал" }),
    ).toHaveLength(1);
    expect(within(panel).queryByRole("button", { name: "Отметить: подписан" })).toBeNull();
    expect(within(panel).queryByLabelText("Или заметка")).toBeNull();
  });

  it("Х-1: новый проект договора — «На согласование клиенту» не предлагается, причина словами; «На подпись» собирает визы", async () => {
    const { panel } = await openCard("accountant@demo.example", 104);
    fireEvent.click(
      await within(panel).findByRole("button", { name: "Сформировать проект договора по КП" }),
    );

    // договор не на визах: действия «На согласование клиенту» нет, причина — рядом
    const blocker = await within(panel).findByTestId("contract-send-blocker");
    expect(blocker).toHaveTextContent("Нужны визы. Нажмите «На подпись»");
    expect(within(panel).queryByRole("button", { name: "На согласование клиенту" })).toBeNull();
    expect(within(panel).queryByText("Только просмотр.")).toBeNull();

    // «На подпись» открывает круг виз: причина называет, чьих виз не хватает
    fireEvent.click(within(panel).getByRole("button", { name: "На подпись" }));
    await waitFor(() => {
      expect(within(panel).getByTestId("contract-send-blocker")).toHaveTextContent(
        "Нужны визы: финансы, право",
      );
    });
    expect(within(panel).queryByRole("button", { name: "На согласование клиенту" })).toBeNull();
  });

  it("Х-1: визы возвращены — замечание визирующего в причине", async () => {
    const returned = readProjects().find((p) => p.id === 111);
    if (!returned?.contract) throw new Error("нет проекта 111");
    writeProject({ ...returned, contract: { ...returned.contract, visas: "returned" } });
    const { panel } = await openCard("accountant@demo.example", 111);
    const blocker = await within(panel).findByTestId("contract-send-blocker");
    expect(blocker).toHaveTextContent("Визы возвращены: финансы");
    expect(blocker).toHaveTextContent("Замечание: Нет графика платежей");
    expect(within(panel).queryByRole("button", { name: "На согласование клиенту" })).toBeNull();
  });

  it("Х-1: некому визировать — администратору ссылка на «Сотрудники», без тупика", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("нет проекта 111");
    writeProject({ ...found, contract: { ...found.contract, visas: "no_holder" } });
    const { panel } = await openCard("all@demo.example", 111);
    const noHolder = await within(panel).findByTestId("contract-send-blocker");
    expect(noHolder).toHaveTextContent("Визу «Право» поставить некому.");
    expect(within(noHolder).getByRole("link", { name: "Сотрудники" })).toHaveAttribute(
      "href",
      "/admin/org",
    );
  });

  it("Х-1: некому визировать — тому, у кого нет доступа к «Сотрудникам», вместо ссылки слова, кого просить", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("нет проекта 111");
    writeProject({ ...found, contract: { ...found.contract, visas: "no_holder" } });
    const { panel } = await openCard("accountant@demo.example", 111);
    const noHolder = await within(panel).findByTestId("contract-send-blocker");
    expect(noHolder).toHaveTextContent("Визу «Право» поставить некому.");
    expect(within(noHolder).queryByRole("link")).toBeNull();
    // WAY-1b #9: без «попросите администратора» — роль и кто может её назначить (имя из ERP, без должности)
    expect(noHolder).toHaveTextContent("Назначить может: Дарья Директорова.");
    expect(noHolder).not.toHaveTextContent("Назначьте роль");
    expect(noHolder).not.toHaveTextContent("администратор");
  });

  it("Х-1: визы собираются — «На подпись» не предлагается (повтор отказал бы), причина по факту открытого запроса", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("нет проекта 111");
    writeProject({ ...found, contract: { ...found.contract, visas: "pending" } });
    const { panel } = await openCard("accountant@demo.example", 111);
    expect(await within(panel).findByTestId("contract-send-blocker")).toHaveTextContent(
      "Нужны визы: финансы, право",
    );
    expect(within(panel).queryByRole("button", { name: "На подпись" })).toBeNull();
  });

  it("ДОГОВОР-ПОДПИСЬ: визы собраны — называем настоящий шаг, «На подпись» нет, «На согласование клиенту» есть", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("нет проекта 111");
    writeProject({ ...found, contract: { ...found.contract, visas: "collected" } });
    const { panel } = await openCard("accountant@demo.example", 111);
    expect(await within(panel).findByText(/Визы собраны\. Договор ждёт подписи/)).toBeVisible();
    expect(within(panel).queryByText("Проект ещё не отправлен клиенту.")).toBeNull();
    expect(within(panel).queryByRole("button", { name: "На подпись" })).toBeNull();
    expect(within(panel).getByRole("button", { name: "На согласование клиенту" })).toBeVisible();
  });

  describe("ДОГОВОР-ПОДПИСЬ: «черновик → визы → на подписи → подписан» — один факт на метку, шапку и слово", () => {
    const steps = [
      {
        visas: "pending",
        label: "На визах",
        header: "Договор на визах",
        // слово шага — блокировка с ролями, второго текста о том же нет
        note: null,
        blocker: "Нужны визы: финансы, право",
      },
      {
        visas: "collected",
        label: "На подписи",
        header: "Договор на подписи",
        note: "Визы собраны. Договор ждёт подписи уполномоченного компании.",
        blocker: null,
      },
      {
        visas: "signed",
        label: "Подписан нами",
        header: "Договор подписан, отправьте клиенту",
        note: "Договор подписан от компании: Рахимов А., директор. Осталось отправить его клиенту на согласование.",
        blocker: null,
      },
    ] as const;

    it.each(steps)("шаг «$label»: строка договора, шапка и слово в карточке", async (step) => {
      const found = readProjects().find((p) => p.id === 111);
      if (!found?.contract) throw new Error("нет проекта 111");
      writeProject({ ...found, contract: { ...found.contract, visas: step.visas } });
      const { panel } = await openCard("accountant@demo.example", 111);
      await within(panel).findAllByText(step.label, { exact: true });
      expect(screen.getByText(step.header, { exact: true })).toBeVisible();
      expect(screen.queryByText("Готовим договор")).toBeNull();
      expect(within(panel).queryByText("Черновик", { exact: true })).toBeNull();
      if (step.note) expect(within(panel).getByText(step.note)).toBeVisible();
      // строка полей не спорит со словом шага: «Подписан нами» с подписантом только на шаге «подписан нами», иначе «обеими сторонами» — «—»
      if (step.label === "Подписан нами") {
        const ours = within(panel).getByText("Подписан нами", { selector: "dt" });
        expect(ours.nextElementSibling).toHaveTextContent("Рахимов А., директор");
        expect(within(panel).queryByText("Подписан обеими сторонами")).toBeNull();
      } else {
        const both = within(panel).getByText("Подписан обеими сторонами");
        expect(both.nextElementSibling).toHaveTextContent("—");
        expect(within(panel).queryByText("Подписан нами", { selector: "dt" })).toBeNull();
      }
      if (step.blocker)
        expect(within(panel).getByTestId("contract-send-blocker")).toHaveTextContent(step.blocker);
      expect(within(panel).queryByRole("button", { name: "На подпись" })).toBeNull();
    });

    // Любой порядок подписи нашей стороны и согласования клиента: однострочное состояние называет, чего не хватает,
    // обе строки полей («Согласован клиентом», «Подписан нами») говорят только факты.
    const SIGNED_AT = "21.11.2026";
    const agreedAt = "2026-11-20T10:00:00Z";
    const cabinetEntry = {
      at: agreedAt,
      code: "contract.client_agreed",
      text: "Редакция договора согласована клиентом",
      actor_name: "",
      document: "contract" as const,
      number: "ДОГ-2026/001",
      reason: "",
      on_behalf: null,
    };
    const staffEntry = {
      ...cabinetEntry,
      actor_name: "Демо Бухгалтеров",
      on_behalf: { channel: "phone" as const, counterparty_person: "Каримов А., снабженец" },
    };
    const orders = [
      {
        name: "только визы собираются",
        contract: { visas: "pending" as const },
        line: null,
        ours: null,
        agreed: null,
      },
      {
        name: "визы собраны, подписи ещё нет",
        contract: { visas: "collected" as const },
        line: /Визы собраны\. Договор ждёт подписи уполномоченного/,
        ours: null,
        agreed: null,
      },
      {
        name: "визы и наша подпись, клиенту не отправлено (одной строкой)",
        contract: { visas: "signed" as const },
        line: /Договор подписан от компании: Рахимов А\., директор\. Осталось отправить/,
        ours: "Рахимов А., директор",
        agreed: null,
      },
      {
        name: "наша подпись, отправлено клиенту — ждёт согласования клиента",
        contract: { visas: "signed" as const, sent_to_client: true },
        line: /Подписан нами\. Ждёт согласования клиента\./,
        ours: "Рахимов А., директор",
        agreed: null,
      },
      {
        name: "клиент согласовал сам, нашей подписи нет — ждёт нашей подписи",
        contract: {
          visas: "collected" as const,
          status: "client_agreed" as const,
          sent_to_client: true,
          client_agreed_at: agreedAt,
        },
        journal: [cabinetEntry],
        line: /Ждёт нашей подписи\./,
        ours: null,
        agreed: /20\.11\.2026/,
      },
      {
        name: "клиент согласовал и мы подписали (клиент первым)",
        contract: {
          visas: "signed" as const,
          status: "client_agreed" as const,
          sent_to_client: true,
          client_agreed_at: agreedAt,
        },
        journal: [cabinetEntry],
        line: /наша подпись уже есть\. Ждём подписи клиента/,
        ours: "Рахимов А., директор",
        agreed: /\d{2}\.\d{2}\.\d{4}/,
      },
      {
        name: "согласование записал сотрудник, нашей подписи нет",
        contract: {
          visas: "collected" as const,
          status: "client_agreed" as const,
          sent_to_client: true,
          client_agreed_at: agreedAt,
        },
        journal: [staffEntry],
        line: /Ждёт нашей подписи\./,
        ours: null,
        agreed: /Отмечено сотрудником/,
      },
      {
        name: "согласование записал сотрудник, и мы подписали",
        contract: {
          visas: "signed" as const,
          status: "client_agreed" as const,
          sent_to_client: true,
          client_agreed_at: agreedAt,
        },
        journal: [staffEntry],
        line: /наша подпись уже есть\. Ждём подписи клиента/,
        ours: "Рахимов А., директор",
        agreed: /Каримов А\., снабженец/,
      },
    ];

    it.each(orders)("любой порядок: $name", async (o) => {
      const found = readProjects().find((p) => p.id === 111);
      if (!found?.contract) throw new Error("нет проекта 111");
      writeProject({
        ...found,
        contract: { ...found.contract, ...o.contract },
        journal: [...found.journal, ...(o.journal ?? [])],
      });
      const { panel } = await openCard("accountant@demo.example", 111);
      const agreed = await within(panel).findByText("Согласован клиентом", { selector: "dt" });
      if (o.line) expect(within(panel).getByText(o.line)).toBeVisible();
      // строка «Согласован клиентом»: дата и как пришло, либо «—»
      if (o.agreed) expect(agreed.nextElementSibling).toHaveTextContent(o.agreed);
      else expect(agreed.nextElementSibling).toHaveTextContent("—");
      // F3: канала («по ссылке» / «в Кабинете») сервер по решению не отдаёт — слов канала нет
      expect(agreed.nextElementSibling).not.toHaveTextContent(/по ссылке|в Кабинете/);
      // строка «Подписан нами»: подписант и дата, либо её нет (до подписи)
      const ours = within(panel).queryByText("Подписан нами", { selector: "dt" });
      if (o.ours) {
        expect(ours?.nextElementSibling).toHaveTextContent(o.ours);
        expect(ours?.nextElementSibling).toHaveTextContent(SIGNED_AT);
      } else {
        expect(ours).toBeNull();
      }
      // ни одного состояния, которое называет не ту сторону: «Ожидает подписания» как единственное слово без подписанта
      if (!o.ours) expect(within(panel).queryByText(/Подписан нами\./)).toBeNull();
    });

    it("оба события до «Подписан»: договор подписан обеими сторонами — состояние «Договор подписан», одна строка", async () => {
      const found = readProjects().find((p) => p.id === 111);
      if (!found?.contract) throw new Error("нет проекта 111");
      writeProject({
        ...found,
        contract: {
          ...found.contract,
          visas: "signed",
          status: "signed",
          sent_to_client: true,
          client_agreed_at: agreedAt,
          signed_at: "2026-11-22T10:00:00Z",
        },
        journal: [...found.journal, cabinetEntry],
      });
      const { panel } = await openCard("accountant@demo.example", 111);
      expect(await within(panel).findByText("Договор подписан.")).toBeVisible();
      const both = within(panel).getByText("Подписан обеими сторонами", { selector: "dt" });
      expect(both.nextElementSibling).toHaveTextContent("22.11.2026");
      expect(within(panel).queryByText("Подписан нами", { selector: "dt" })).toBeNull();
      expect(within(panel).queryByText(/Ждёт/)).toBeNull();
    });

    it("без запроса подписи — «Черновик» и «Готовим договор», «На подпись» есть", async () => {
      const found = readProjects().find((p) => p.id === 111);
      if (!found?.contract) throw new Error("нет проекта 111");
      writeProject({ ...found, contract: { ...found.contract, visas: "none" } });
      const { panel } = await openCard("accountant@demo.example", 111);
      await within(panel).findByText("Черновик", { exact: true });
      expect(screen.getByText("Готовим договор", { exact: true })).toBeVisible();
      expect(within(panel).getByRole("button", { name: "На подпись" })).toBeVisible();
    });

    it("договор по утверждённому шаблону: запрос с неполными визами — «На визах», а не «Визы собраны»", async () => {
      // `send_blocker` по шаблону без отступления визы не проверяет (null), но запрос идёт через визы EDS
      const found = readProjects().find((p) => p.id === 111);
      if (!found?.contract) throw new Error("нет проекта 111");
      writeProject({
        ...found,
        contract: {
          ...found.contract,
          visas: "pending",
          template: {
            id: 1,
            name: "Договор с клиентом · поставка",
            edition: 3,
            deviation: "none",
            deviation_text: "",
            signed_ours_at: "2026-11-21T10:00:00+05:00",
          },
        },
      });
      const { panel } = await openCard("accountant@demo.example", 111);
      expect(within(panel).queryByTestId("contract-send-blocker")).toBeNull();
      expect(await within(panel).findByText(/Договор на визах/)).toBeVisible();
      expect(within(panel).queryByText(/Визы собраны/)).toBeNull();
      expect(within(panel).queryByRole("button", { name: "На подпись" })).toBeNull();
    });

    it("«На подпись» по договору — одно сообщение: слово шага на карточке, без всплывающего «отправлен»", async () => {
      const { panel } = await openCard("accountant@demo.example", 104);
      fireEvent.click(
        await within(panel).findByRole("button", { name: "Сформировать проект договора по КП" }),
      );
      fireEvent.click(await within(panel).findByRole("button", { name: "На подпись" }));
      await within(panel).findByText("На визах", { exact: true });
      expect(screen.getByText("Договор на визах", { exact: true })).toBeVisible();
      expect(screen.queryByText("Документ отправлен на подпись")).toBeNull();
    });
  });

  it("Х-1: визы возвращены — запроса по текущей редакции нет, «На подпись» можно повторить", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("нет проекта 111");
    writeProject({ ...found, contract: { ...found.contract, visas: "returned" } });
    const { panel } = await openCard("accountant@demo.example", 111);
    expect(await within(panel).findByRole("button", { name: "На подпись" })).toBeVisible();
  });

  it("Х-1: запрос открыт, а проекция виз ещё не пришла — «Визы собираются», без пустого хвоста", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("нет проекта 111");
    writeProject({ ...found, contract: { ...found.contract, visas: "collecting" } });
    const { panel } = await openCard("accountant@demo.example", 111);
    const blocker = await within(panel).findByTestId("contract-send-blocker");
    expect(blocker).toHaveTextContent("Визы собираются.");
    expect(blocker).not.toHaveTextContent("Нужны визы:");
  });

  it("Х-1: роли виз названы на языке сотрудника, а не словами EDS", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("нет проекта 111");
    writeProject({ ...found, contract: { ...found.contract, visas: "pending" } });
    const { panel } = await openCard("accountant@demo.example", 111);
    await within(panel).findByTestId("contract-send-blocker");
    try {
      await act(async () => {
        await i18n.changeLanguage("en");
      });
      const blocker = await within(panel).findByTestId("contract-send-blocker");
      expect(blocker).toHaveTextContent("Visas needed: finance, legal");
      expect(blocker).not.toHaveTextContent("бухгалтер");
    } finally {
      await i18n.changeLanguage("ru");
    }
  });

  it("Х-1: визы собраны — действие есть, причины нет; сервер отказывает, если визы пропали (кто-то опередил)", async () => {
    const { panel } = await openCard("accountant@demo.example", 111);
    const button = await within(panel).findByRole("button", { name: "На согласование клиенту" });
    expect(within(panel).queryByTestId("contract-send-blocker")).toBeNull();

    // карточка устарела: за это время визу вернули — отказ словами, договор у клиента не появился
    const stale = readProjects().find((p) => p.id === 111);
    if (!stale?.contract) throw new Error("нет проекта 111");
    writeProject({ ...stale, contract: { ...stale.contract, visas: "pending" } });
    fireEvent.click(button);
    await confirmWindow();
    expect(await screen.findByText(/сначала нужны визы/i)).toBeInTheDocument();
    expect(readProjects().find((p) => p.id === 111)?.contract?.sent_to_client).toBe(false);
  });

  it("БЕЗ-КАНАЛА-1: у клиента нет адреса — «На согласование клиенту» говорит, что договор не дошёл, и что делать дальше", async () => {
    const { panel } = await openCard("accountant@demo.example", 111);
    const stale = readProjects().find((p) => p.id === 111);
    if (!stale?.contract) throw new Error("нет проекта 111");
    writeProject({ ...stale, contract: { ...stale.contract, unreachable: true } });

    await click(panel, "На согласование клиенту");
    await confirmWindow();

    // тост и подпись под статусом не говорят «у клиента на согласовании / клиент отвечает в Кабинете»
    expect(await screen.findByText(/Договор не отправлен: у клиента нет e-mail/)).toBeVisible();
    expect(within(panel).getByText(/Клиенту не отправлено: нет e-mail/)).toBeVisible();
    expect(screen.queryByText("Договор на согласовании у клиента.")).toBeNull();
    expect(within(panel).queryByText(/Ждём ответ/)).toBeNull();
    // следующий шаг — передать самим и отметить ответ
    expect(
      within(panel).getByRole("button", { name: "Отметить: согласован клиентом" }),
    ).toBeVisible();
  });

  it("A2: «Согласован клиентом» — без канала и лица не отмечается; в истории — «Отмечено сотрудником»", async () => {
    const { panel } = await openCard("accountant@demo.example", 111);
    await click(panel, "На согласование клиенту");
    await confirmWindow();
    await click(panel, "Отметить: согласован клиентом");

    expect(await within(panel).findByText("Укажите, как клиент сообщил")).toBeVisible();
    expect(within(panel).getByText("Укажите, кто подтвердил")).toBeVisible();
    expect(within(panel).getByText(/Договор у контрагента\./)).toBeVisible();

    await agree(panel, "Юсупова Н., юрист");
    expect(await within(panel).findByText(/Ждёт нашей подписи\./)).toBeVisible();
    const side = await sideTab("История");
    const history = await within(side).findByRole("list", { name: "История проекта" });
    const last = within(history).getAllByRole("listitem")[0];
    expect(last).toHaveTextContent("Редакция договора согласована клиентом");
    expect(last).toHaveTextContent("Отмечено сотрудником");
    expect(last).toHaveTextContent("почта · подтвердил: Юсупова Н., юрист");
  });

  it("отклонение клиентом: причина обязательна, потом «Вернуть в проект»", async () => {
    const { panel } = await openCard("accountant@demo.example", 105);
    await click(panel, "Клиент отклонил договор…");

    const form = within(panel).getByRole("form", { name: "Клиент отклонил договор" });
    const submit = within(form).getByRole("button", { name: "Записать отклонение" });
    expect(submit).toBeDisabled();
    expect(submit).toHaveAccessibleDescription(
      "Кнопка станет доступной, когда вы напишете причину.",
    );
    fireEvent.change(within(form).getByLabelText("Причина отклонения"), {
      target: { value: "  " },
    });
    expect(submit).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Причина отклонения"), {
      target: { value: "Срок оплаты 5 дней" },
    });
    fireEvent.click(submit);

    expect(
      await within(panel).findByText(/Клиент отклонил договор\. Исправьте проект/),
    ).toBeVisible();
    // причина отказа — в «Истории», у договора её копии нет
    const side = await sideTab("История");
    expect(await within(side).findByText(/Срок оплаты 5 дней/)).toBeVisible();
    fireEvent.click(within(panel).getByRole("button", { name: "Вернуть в проект" }));
    // редакция та же — визы остались собранными (ADR-0025), слово — настоящий шаг
    expect(
      await within(panel).findByText(/Визы собраны\. Договор ждёт подписи уполномоченного/),
    ).toBeVisible();
  });

  it("недопустимый переход (кто-то опередил): слова вместо кода, карточка остаётся", async () => {
    server.use(
      http.post("*/eds/projects/:ref/contract", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Объект изменился. Обновите страницу.",
            source: "erp",
            details: { backend_status: 409, reason: "contract_transition_not_allowed" },
          },
          { status: 409 },
        ),
      ),
    );
    const { panel } = await openCard("accountant@demo.example", 105);
    await agree(panel);

    expect(
      await within(panel).findByText(
        "Не получилось: договор уже в другом статусе. Обновите страницу.",
      ),
    ).toBeVisible();
    expect(within(panel).getByText(/Договор у контрагента\./)).toBeVisible();
  });
});

describe("Проект: договор — «Ожидает подписания» и замечания контрагента (ДП-1)", () => {
  const person = (id: number, name: string) => ({ id, name });
  const remark = (votes: { agree: boolean }[] = []) => ({
    id: 1,
    edition: 1,
    received_at: "2026-11-26T10:02:00+05:00",
    author_name: "Ш. Юсупов",
    comment: "Бюджет закрыт, 50 % сразу не проведём.",
    file_name: "редакция.docx",
    has_file: true,
    summary: { changed: ["2.2"], added: ["3.3"], removed: ["5.2"], total: 3, comparable: true },
    items: [
      {
        point: "2.2",
        kind: "changed" as const,
        ours: "Предоплата 50 %",
        theirs: "Предоплата 30 %",
        segments: [
          { op: "equal" as const, text: "Предоплата " },
          { op: "del" as const, text: "50" },
          { op: "ins" as const, text: "30" },
          { op: "equal" as const, text: " %" },
        ],
      },
    ],
    votes: votes.map((v, i) => ({
      user: person(10 + i, `Сотрудник ${String(i)}`),
      agree: v.agree,
      comment: v.agree ? "" : "Пеню оставляем",
      at: "2026-11-26T10:40:00+05:00",
    })),
    deciders: [person(3, "Д. Назаров")],
  });

  it("КОНТРАКТ-РОЛИ: клиент согласовал раньше нашей подписи — «Отметить: подписан» и скан не предлагаются, сказано, чего ждём и от кого", async () => {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    writeProject({
      ...project,
      contract: { ...project.contract, status: "client_agreed", visas: "none" },
    });
    const { panel } = await openCard("accountant@demo.example", 105);
    expect(await within(panel).findByText(/Ждёт нашей подписи\./)).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Отметить: подписан" })).toBeNull();
    expect(within(panel).queryByLabelText("Скан подписанного договора")).toBeNull();
    expect(await screen.findByTestId("project-awaiting")).toHaveTextContent(
      "Ждём: отправить договор на визы — Демо Бухгалтеров, Демо Директоров",
    );
  });

  it("КОНТРАКТ-РОЛИ: шаг черновика — из той же проверки отправки, что и кнопка «Отправить клиенту»", () => {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    const draft = { ...project.contract, status: "project" as const, sent_to_client: false };
    const tpl = (template: object, extra: object = {}) =>
      awaitingOf({ ...draft, template, ...extra } as never)?.waits_for;
    expect(tpl({ deviation: "none", signed_ours_at: "2026-11-21T09:30:00Z" })).toBe(
      "send_to_client",
    );
    expect(tpl({ deviation: "none", signed_ours_at: null })).toBe("sign_ours");
    expect(tpl({ deviation: "requested", signed_ours_at: null })).toBe("deviation");
    expect(
      awaitingOf({ ...draft, template: undefined, visas: "collected" } as never)?.waits_for,
    ).toBe("send_to_client");
    expect(awaitingOf({ ...draft, template: undefined, visas: "none" } as never)?.waits_for).toBe(
      "request_signing",
    );
  });

  it("КОНТРАКТ-РОЛИ: у закрытых действий причина видна строкой и называет, кто может", async () => {
    signIn("engineer@demo.example");
    renderAt(PR(105));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    const why = await within(panel).findAllByTestId("signing-why");
    expect(why[0]).toBeVisible();
    expect(why[0]).toHaveTextContent("Отправляет на визы: Демо Бухгалтеров, Демо Директоров");
    expect(within(panel).getByText("Выпускает акт: Демо Бухгалтеров")).toBeVisible();
    expect(within(panel).queryByText("Недостаточно прав.")).toBeNull();
  });

  it("CONTRACT-ROLE F2: без права «Проекты · Работать» указание «Нажмите «На подпись»» и строка «Ждём» скрыты, у права — видны", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("fixture");
    writeProject({ ...found, contract: { ...found.contract, visas: "none" } });

    const { panel } = await openCard("engineer@demo.example", 111);
    expect(await within(panel).findByRole("button", { name: "На подпись" })).toBeDisabled();
    expect(within(panel).queryByTestId("contract-send-blocker")).toBeNull();
    expect(screen.queryByTestId("project-awaiting")).toBeNull();
  });

  it("CONTRACT-ROLE F2: тот, у кого право есть, видит и указание, и «Ждём»", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("fixture");
    writeProject({ ...found, contract: { ...found.contract, visas: "none" } });

    const { panel } = await openCard("accountant@demo.example", 111);
    expect(await within(panel).findByTestId("contract-send-blocker")).toHaveTextContent(
      "Нажмите «На подпись»",
    );
    expect(await screen.findByTestId("project-awaiting")).toHaveTextContent("Ждём:");
  });

  it("CONTRACT-ROLE: менеджер (шаблон «Менеджер») ведёт проект: кнопка «На подпись» открыта", async () => {
    signIn("manager@demo.example");
    renderAt(PR(105));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    expect(await within(panel).findByRole("button", { name: "На подпись" })).toBeEnabled();
    expect(screen.queryByText("Только чтение")).toBeNull();
  });

  it("замечания: разбор и сравнение видны, «Не согласен» без слов не уходит; все согласны — нужна новая редакция", async () => {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    writeProject({
      ...project,
      contract: { ...project.contract, remark: remark(), remark_awaiting: [person(1, "Вы")] },
    });
    const { panel } = await openCard("accountant@demo.example", 105);
    const block = await within(panel).findByTestId("contract-remark");
    expect(within(block).getByText("Бюджет закрыт, 50 % сразу не проведём.")).toBeVisible();
    expect(within(block).getByTestId("remark-summary")).toHaveTextContent(
      "Изменены п. 2.2; Добавлены п. 3.3; Удалены п. 5.2",
    );
    expect(within(block).getByText("50").tagName).toBe("DEL");
    expect(within(block).getByText("30").tagName).toBe("INS");
    // решающий голос закрывает замечания, не дожидаясь тех, кто не ответил
    expect(
      within(block).getByRole("button", { name: "Принять редакцию контрагента" }),
    ).toBeVisible();
    // основная кнопка «согласован клиентом» при замечаниях не предлагается
    expect(
      within(panel).queryByRole("button", { name: "Отметить: согласован клиентом" }),
    ).toBeNull();

    fireEvent.click(within(block).getByRole("button", { name: "Не согласен" }));
    expect(await within(block).findByText("Напишите, с чем не согласны.")).toBeVisible();
    fireEvent.click(within(block).getByRole("button", { name: "Согласен" }));
    // принят файл клиента: подписывать нечего, пока его правки нет в тексте договора
    expect(
      await within(panel).findByRole("button", { name: "Подготовить новую редакцию" }),
    ).toBeVisible();
    const contract = readProjects().find((p) => p.id === 105)?.contract;
    expect(contract?.status).toBe("client_agreed");
    expect(contract?.our_turn).toBe("new_edition");
  });

  it("решающего голоса нет ни у кого: сказано, где его выдать, а не пустое «решает: »", async () => {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    writeProject({
      ...project,
      contract: { ...project.contract, remark: { ...remark(), deciders: [] }, remark_awaiting: [] },
    });
    const { panel } = await openCard("director@demo.example", 105);
    const block = await within(panel).findByTestId("contract-remark");
    expect(within(block).queryByTestId("remark-deciders")).toBeNull();
    expect(within(block).getByTestId("remark-no-decider")).toHaveTextContent(
      "Решающий голос не назначен",
    );
    expect(
      within(block).queryByRole("button", { name: "Принять редакцию контрагента" }),
    ).toBeNull();
  });

  it("разногласие: решение за директором — принять редакцию контрагента или ответить своей", async () => {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    writeProject({
      ...project,
      contract: { ...project.contract, remark: remark([{ agree: true }, { agree: false }]) },
    });
    const { panel } = await openCard("director@demo.example", 105);
    const block = await within(panel).findByTestId("contract-remark");
    expect(within(block).getByText("Решающий голос: Д. Назаров")).toBeVisible();
    fireEvent.click(within(block).getByRole("button", { name: "Ответить своей редакцией" }));
    const send = within(block).getByRole("button", { name: "Отправить ответ" });
    expect(send).toBeDisabled();
    fireEvent.change(within(block).getByLabelText("Что отвечаем контрагенту"), {
      target: { value: "Предоплата 40 %" },
    });
    fireEvent.click(send);
    await waitFor(() => {
      expect(readProjects().find((p) => p.id === 105)?.contract?.remark).toBeUndefined();
    });
    expect(readProjects().find((p) => p.id === 105)?.contract?.status).toBe("project");
  });
});

/** Строка отменённого документа: номер зачёркнут (`pf-doc--cancelled`), ждём, пока она появится. */
async function cancelledRow(panel: HTMLElement, number: string): Promise<HTMLElement> {
  return await waitFor(() => {
    const row = within(panel).getByText(number).closest("li");
    expect(row).toHaveClass("pf-doc--cancelled");
    return row as HTMLElement;
  });
}

describe("Проект: отмена договора, счёта и акта (DOC-CANCEL)", () => {
  it("договор: причина обязательна, после отмены в проекте снова «Проекта договора ещё нет»", async () => {
    const { panel } = await openCard("accountant@demo.example", 105);
    await click(panel, "Отменить договор…");
    const form = within(panel).getByRole("form", { name: "Отменить договор" });
    const submit = within(form).getByRole("button", { name: "Отменить договор" });
    expect(submit).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Причина отмены"), {
      target: { value: "Клиент передумал" },
    });
    fireEvent.click(submit);

    expect(await within(panel).findByText("Проекта договора ещё нет.")).toBeVisible();
    const side = await sideTab("История");
    expect(await within(side).findByText(/Клиент передумал/)).toBeVisible();
  });

  it("подписанный договор не отменяется: кнопки нет", async () => {
    const { panel } = await openCard("accountant@demo.example", 97);
    await within(panel).findAllByText(/Договор подписан/);
    expect(within(panel).queryByRole("button", { name: "Отменить договор…" })).toBeNull();
  });

  it("менеджер (чтение) кнопок отмены не видит", async () => {
    const { panel } = await openCard("engineer@demo.example", 105);
    await within(panel).findAllByText(/ДОГ-/);
    expect(within(panel).queryByRole("button", { name: "Отменить договор…" })).toBeNull();
  });

  it("счёт без оплат: причина обязательна, отменённый остаётся зачёркнутым со статусом «Отменён»; оплаченный не отменяется", async () => {
    const project = readProjects().find((p) => p.id === 97);
    const paid = project?.invoices[0];
    if (!project || !paid) throw new Error("fixture");
    writeProject({
      ...project,
      invoices: [
        { ...paid, id: 4490, number: "СЧ-2026/190", status: "issued" },
        { ...paid, id: 4491, number: "СЧ-2026/191", status: "paid" },
      ],
    });
    const { panel } = await openCard("accountant@demo.example", 97);
    expect(await within(panel).findByText("СЧ-2026/191")).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Отменить счёт СЧ-2026/191" })).toBeNull();
    fireEvent.click(
      await within(panel).findByRole("button", { name: "Отменить счёт СЧ-2026/190" }),
    );
    const form = await within(panel).findByRole("form", { name: "Отменить счёт" });
    const submit = within(form).getByRole("button", { name: "Отменить счёт" });
    expect(submit).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Причина отмены"), {
      target: { value: "Двойной счёт" },
    });
    fireEvent.click(submit);

    // Счёт остался в проекте: зачёркнутый номер, «Отменён» и причина; кнопки отмены у него уже нет
    const row = await cancelledRow(panel, "СЧ-2026/190");
    expect(within(row).getByText(/Двойной счёт/)).toBeVisible();
    expect(within(row).getByText("СЧ-2026/190")).toBeVisible();
    expect(within(row).getByText("Отменён")).toBeVisible();
    // STAND21-FIX H5: слово статуса одно — в метке, в пояснении только дата и причина
    expect(row.textContent.match(/отменён/gi)).toHaveLength(1);
    expect(within(panel).queryByRole("button", { name: "Отменить счёт СЧ-2026/190" })).toBeNull();
    expect(within(panel).getByText("СЧ-2026/191")).toBeVisible();
  });

  it("живой счёт уже есть (предоплата) — сумма КП в новый счёт не подставляется: двойного счёта не будет", async () => {
    const project = readProjects().find((p) => p.id === 97);
    const paid = project?.invoices[0];
    if (!project || !paid) throw new Error("fixture");
    writeProject({
      ...project,
      act: null,
      invoices: [{ ...paid, id: 4491, number: "СЧ-2026/192", status: "issued" }],
    });
    const { panel } = await openCard("accountant@demo.example", 97);
    fireEvent.click(await within(panel).findByRole("button", { name: "Выставить счёт…" }));
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    expect(within(form).getByLabelText("Сумма без НДС")).toHaveValue("");
  });

  it("единственный счёт отменили — выставить новый можно тут же: сумма, назначение, срок", async () => {
    const project = readProjects().find((p) => p.id === 97);
    const paid = project?.invoices[0];
    if (!project || !paid) throw new Error("fixture");
    writeProject({
      ...project,
      act: null,
      invoices: [{ ...paid, id: 4490, number: "СЧ-2026/190", status: "issued" }],
    });
    const { panel } = await openCard("accountant@demo.example", 97);
    fireEvent.click(
      await within(panel).findByRole("button", { name: "Отменить счёт СЧ-2026/190" }),
    );
    const cancelForm = await within(panel).findByRole("form", { name: "Отменить счёт" });
    fireEvent.change(within(cancelForm).getByLabelText("Причина отмены"), {
      target: { value: "Не тому покупателю" },
    });
    fireEvent.click(within(cancelForm).getByRole("button", { name: "Отменить счёт" }));
    const gone = await cancelledRow(panel, "СЧ-2026/190");
    expect(within(gone).getByText(/Не тому покупателю/)).toBeVisible();

    fireEvent.click(await within(panel).findByRole("button", { name: "Выставить счёт…" }));
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    const submit = within(form).getByRole("button", { name: "Выставить счёт" });
    // QUOTE-V2-CLIENT: сумма уже стоит — это сумма принятого КП без НДС; назначения нет, поэтому отправить нельзя
    expect(within(form).getByLabelText("Сумма без НДС")).toHaveValue(
      (Number(project.total.amount) / 1.12).toFixed(2),
    );
    expect(submit).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Сумма без НДС"), { target: { value: "0" } });
    fireEvent.change(within(form).getByLabelText("Назначение"), {
      target: { value: "Предоплата" },
    });
    expect(submit).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Сумма без НДС"), {
      target: { value: "1 000,50" },
    });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);

    // Новый счёт появился рядом с отменённым; НДС и номер поставил сервер
    expect(await within(panel).findByText("СЧ-2026/201")).toBeVisible();
    expect(within(panel).getByText("СЧ-2026/190")).toBeVisible();
    expect(within(panel).queryByRole("form", { name: "Выставить счёт" })).toBeNull();
  });

  it("нет реквизитов компании: отказ называет, чего не хватает, и ведёт в «Реквизиты и бланк» (LIST 8)", async () => {
    const project = readProjects().find((p) => p.id === 97);
    if (!project) throw new Error("fixture");
    writeProject({ ...project, act: null, invoices: [] });
    window.localStorage.setItem(MOCK_NO_BANK_KEY, "all");
    const { panel } = await openCard("accountant@demo.example", 97);
    fireEvent.click(await within(panel).findByRole("button", { name: "Выставить счёт…" }));
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.change(within(form).getByLabelText("Сумма без НДС"), { target: { value: "1000" } });
    fireEvent.change(within(form).getByLabelText("Назначение"), {
      target: { value: "Предоплата" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));

    const alert = await within(form).findByRole("alert");
    expect(alert).toHaveTextContent("Счёт не выставлен: у компании не заполнено");
    const items = within(alert)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(items).toEqual(["ИНН", "Юридический адрес", "Расчётный счёт и МФО"]);
    // бухгалтер Раздел настроек компании не правит: ссылки нет, сказано, к кому идти
    expect(within(alert).queryByRole("link")).toBeNull();
    expect(alert).toHaveTextContent("Их заполняет тот, у кого есть доступ");
  });

  it("нет реквизитов компании: у того, кто правит раздел, в отказе есть ссылка в «Реквизиты и бланк»", async () => {
    const project = readProjects().find((p) => p.id === 97);
    if (!project) throw new Error("fixture");
    writeProject({ ...project, act: null, invoices: [] });
    window.localStorage.setItem(MOCK_NO_BANK_KEY, "1");
    const { panel } = await openCard("all@demo.example", 97);
    fireEvent.click(await within(panel).findByRole("button", { name: "Выставить счёт…" }));
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.change(within(form).getByLabelText("Сумма без НДС"), { target: { value: "1000" } });
    fireEvent.change(within(form).getByLabelText("Назначение"), {
      target: { value: "Предоплата" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));

    const alert = await within(form).findByRole("alert");
    expect(
      within(alert)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["Расчётный счёт и МФО"]);
    expect(
      within(alert).getByRole("link", { name: "Открыть «Реквизиты и бланк»" }),
    ).toHaveAttribute("href", "/admin/company?section=bank");
  });

  it("STAND21-FIX H3: выставленный счёт без PDF — кнопка «PDF» появляется сама, когда файл готов", async () => {
    const project = readProjects().find((p) => p.id === 97);
    const base = project?.invoices[0];
    if (!project || !base) throw new Error("fixture");
    writeProject({
      ...project,
      act: null,
      invoices: [{ ...base, id: 4490, number: "СЧ-2026/190", status: "issued", has_pdf: false }],
    });
    const { panel } = await openCard("accountant@demo.example", 97);
    const row = (await within(panel).findByText("СЧ-2026/190")).closest("li") as HTMLElement;
    expect(within(row).queryByRole("button", { name: "PDF" })).toBeNull();

    writeProject({
      ...project,
      act: null,
      invoices: [{ ...base, id: 4490, number: "СЧ-2026/190", status: "issued", has_pdf: true }],
    });
    expect(
      await within(row).findByRole("button", { name: "PDF" }, { timeout: 6000 }),
    ).toBeVisible();
  }, 15000);

  it("роль без права на счета кнопок «Отменить» и «Выставить счёт» не видит", async () => {
    const { panel } = await openCard("engineer@demo.example", 97);
    await within(panel).findAllByText(/СЧ-/);
    expect(within(panel).queryByRole("button", { name: /Отменить счёт/ })).toBeNull();
    expect(within(panel).queryByRole("button", { name: "Выставить счёт…" })).toBeNull();
  });

  it("акт: причина обязательна, после аннулирования акт остаётся зачёркнутым со статусом «Отменён»", async () => {
    const { panel } = await openCard("accountant@demo.example", 97);
    await click(panel, "Аннулировать акт…");
    const form = within(panel).getByRole("form", { name: "Аннулировать акт" });
    const submit = within(form).getByRole("button", { name: "Аннулировать акт" });
    expect(submit).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Причина аннулирования"), {
      target: { value: "Ошибка в сумме" },
    });
    fireEvent.click(submit);

    const row = await cancelledRow(panel, "АКТ-2026/051");
    expect(within(row).getByText(/Ошибка в сумме/)).toBeVisible();
    expect(within(row).getByText("Отменён")).toBeVisible();
    const side = await sideTab("История");
    expect(await within(side).findByText(/Ошибка в сумме/)).toBeVisible();
  });
});

describe("Проект: акт (строка документа)", () => {
  it("скан подписанного акта → «Подписан», проект «Выполнено»", async () => {
    const { panel } = await openCard("accountant@demo.example", 97);

    expect(await within(panel).findByText(/Акт у клиента на приёмке/)).toBeVisible();
    const submit = within(panel).getByRole("button", { name: "Прикрепить скан" });
    expect(submit).toBeDisabled();
    pick(within(panel).getByLabelText("Скан подписанного акта"), PDF());
    await waitFor(() => {
      expect(submit).toBeEnabled();
    });
    fireEvent.click(submit);

    expect(await within(panel).findByText("Акт подписан, скан сохранён.")).toBeVisible();
    // проект закрыт: шаг «Выполнено», статус для клиента «Выполнено», запись в журнале
    expect(
      await screen.findByText("Проект выполнен: акт принят, все счета оплачены."),
    ).toBeVisible();
    const side = await sideTab("История");
    expect(await within(side).findByText("Проект выполнен")).toBeVisible();
  });

  it("принят клиентом в кабинете, файла нет → «Принят клиентом», слова «скан» нет (СЦ-8)", async () => {
    const { panel } = await openCard("accountant@demo.example", 72);

    expect(
      await within(panel).findByText("Клиент принял акт в кабинете. Скана нет."),
    ).toBeVisible();
    const detail = within(panel)
      .getByText("Клиент принял акт в кабинете. Скана нет.")
      .closest("li") as HTMLElement;
    expect(within(detail).getByText("Принят")).toBeVisible(); // поле даты
    expect(detail).not.toHaveTextContent("Подписан");
    expect(detail).not.toHaveTextContent("скан сохранён");
    const docs = screen.getByRole("region", { name: "Документы проекта" });
    expect(docs).toHaveTextContent("АКТ-2026/044");
    const actRow = within(docs).getByText("АКТ-2026/044").closest("li") as HTMLElement;
    expect(actRow).toHaveTextContent("Принят клиентом");
    expect(actRow).not.toHaveTextContent("скан");
  });

  it("возврат заказчиком с причиной → «Возвращён с замечаниями» → выпустить заново", async () => {
    const { panel } = await openCard("accountant@demo.example", 97);
    await click(panel, "Заказчик вернул акт…");
    const form = within(panel).getByRole("form", { name: "Заказчик вернул акт" });
    const submit = within(form).getByRole("button", { name: "Записать возврат" });
    expect(submit).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Причина возврата"), {
      target: { value: "Опечатка в сумме" },
    });
    fireEvent.click(submit);

    expect(await within(panel).findByText(/Клиент вернул акт с причиной/)).toBeVisible();
    expect(within(panel).getByText("Причина возврата: Опечатка в сумме")).toBeVisible();
    fireEvent.click(within(panel).getByRole("button", { name: "Выпустить заново" }));
    // Клиенту ничего не уходит, пока не нажато «Отправить» в окне (OUT-C). Окно «грузится» и готовое — разные модалки.
    expect(await screen.findByText(/Выпустить заново и отправить акт/)).toBeInTheDocument();
    expect(within(panel).getByText(/Клиент вернул акт с причиной/)).toBeVisible();
    fireEvent.click(await screen.findByText("Отправить", { selector: "button span" }));
    expect(await within(panel).findByText(/Акт у клиента на приёмке/)).toBeVisible();
  });

  it("акта нет и счёта нет: подпись объясняет, когда его можно выпустить", async () => {
    const { panel } = await openCard("accountant@demo.example", 105);
    // факт — `act_blocker = no_invoice`: подпись называет причину и следующий шаг, а не общую фразу
    expect(await within(panel).findByText(/Счёт пока не выставлен\.$/)).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Выпустить акт по проекту" })).toBeNull();
  });

  it("счёт есть, товар не доставлен: вместо кнопки — «после доставки»; доставлен — кнопка есть (СЦ-9)", async () => {
    const project = readProjects().find((p) => p.id === 97);
    if (!project) throw new Error("нет проекта 97");
    writeProject({ ...project, act: null });
    const { panel } = await openCard("accountant@demo.example", 97);
    expect(await within(panel).findByText(/Акт — после доставки/)).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Выпустить акт по проекту" })).toBeNull();
  });

  it("доставлено: акт можно выпустить", async () => {
    const project = readProjects().find((p) => p.id === 97);
    if (!project?.fulfillment) throw new Error("нет исполнения проекта 97");
    writeProject({
      ...project,
      act: null,
      fulfillment: { ...project.fulfillment, status: "DELIVERED", status_name: "Доставлено" },
    });
    const { panel } = await openCard("accountant@demo.example", 97);
    expect(
      await within(panel).findByRole("button", { name: "Выпустить акт по проекту" }),
    ).toBeVisible();
  });

  it("получателей нет: «Только выпустить», акт помечен неотправленным и его можно отправить (OUT-C)", async () => {
    const project = readProjects().find((p) => p.id === 97);
    if (!project?.fulfillment) throw new Error("нет исполнения проекта 97");
    writeProject({
      ...project,
      act: null,
      fulfillment: { ...project.fulfillment, status: "DELIVERED", status_name: "Доставлено" },
    });
    window.localStorage.setItem("rt-pf-mock-act-nobody", "on");
    try {
      const { panel } = await openCard("accountant@demo.example", 97);
      fireEvent.click(
        await within(panel).findByRole("button", { name: "Выпустить акт по проекту" }),
      );
      fireEvent.click(
        await screen.findByText(
          "Только выпустить",
          { selector: "button span" },
          { timeout: 5_000 },
        ),
      );
      expect(
        await within(panel).findByText("Акт выпущен. Клиенту он ещё не отправлен."),
      ).toBeVisible();
      expect(screen.getByText("Акт выпущен, не отправлен клиенту")).toBeVisible();
      expect(within(panel).getByRole("button", { name: /^Отправить клиенту акт/ })).toBeVisible();
    } finally {
      window.localStorage.removeItem("rt-pf-mock-act-nobody");
    }
  });
});

describe("Проект: ссылки на записи и подсветка строки (ФРОНТ-1.9)", () => {
  it("последняя крошка называет проект номером, а «Финансы» из строки счёта ведёт к этому счёту", async () => {
    const { panel } = await openCard("accountant@demo.example", 97);
    const crumbs = screen.getByRole("navigation", { name: "Хлебные крошки" });
    expect(await within(crumbs).findByText("ПР-2026-097")).toBeVisible();
    const link = within(panel).getAllByRole("link", { name: "Финансы" })[0];
    expect(link).toHaveAttribute("href", "/eds/payments/4401?panel=open&tab=payment");
  });

  it.each([
    ["contract:301", "ДОГ-2026/097"],
    ["act:510", "АКТ-2026/051"],
  ])("?focus=%s из поиска выделяет строку документа и только её", async (focus, number) => {
    signIn("accountant@demo.example");
    renderAt(`${PR(97)}?focus=${focus}`);
    const docs = await screen.findByRole("region", { name: "Документы проекта" });
    await waitFor(() => {
      expect(within(docs).getByText(number).closest("li")).toHaveAttribute("aria-current", "true");
    });
    expect(docs.querySelectorAll("[data-focused-row]")).toHaveLength(1);
  });

  it.each(["contract:299", "act:1", "contract", "act:301"])(
    "?focus=%s — запись не текущая в проекте: ничего не выделено",
    async (focus) => {
      signIn("accountant@demo.example");
      renderAt(`${PR(97)}?focus=${focus}`);
      const docs = await screen.findByRole("region", { name: "Документы проекта" });
      await within(docs).findByText("ДОГ-2026/097");
      expect(docs.querySelectorAll("[data-focused-row]")).toHaveLength(0);
    },
  );

  it("без ?focus= ни одна строка не выделена", async () => {
    const { panel } = await openCard("accountant@demo.example", 97);
    expect(panel.querySelectorAll("[data-focused-row]")).toHaveLength(0);
  });
});

describe("Проект: окно «Отправка» и признак «клиенту» (OUT-B-2)", () => {
  const issuedOn97 = () => {
    const project = readProjects().find((p) => p.id === 97);
    const paid = project?.invoices[0];
    if (!project || !paid) throw new Error("fixture");
    writeProject({
      ...project,
      act: null,
      invoices: [
        {
          ...paid,
          id: 4492,
          number: "СЧ-2026/192",
          status: "issued",
          sent_to_client: false,
          sent_to_client_on: null,
        },
      ],
    });
  };
  const contract111 = () => {
    const project = readProjects().find((p) => p.id === 111);
    if (!project?.contract) throw new Error("нет проекта 111");
    return { project, contract: project.contract };
  };

  it("строка счёта: клиент не видит — «Отправить клиенту»; после отправки — когда и «Отправить повторно»", async () => {
    issuedOn97();
    const { panel } = await openCard("accountant@demo.example", 97);
    expect(await within(panel).findByText(/Клиент этот счёт ещё не видит\./)).toBeVisible();

    fireEvent.click(
      within(panel).getByRole("button", { name: "Отправить клиенту счёт СЧ-2026/192" }),
    );
    await screen.findByRole("dialog", { name: "Отправить счёт СЧ-2026/192 клиенту?" });
    await confirmWindow();

    expect(await within(panel).findByText(/Отправлен клиенту \d\d\.\d\d\.\d{4}\./)).toBeVisible();
    expect(
      within(panel).getByRole("button", { name: "Отправить повторно счёт СЧ-2026/192" }),
    ).toBeVisible();
  });

  it("«Выставить счёт…»: сказано, что клиент не видит, и кнопка открывает то же окно тут же", async () => {
    issuedOn97();
    const { panel } = await openCard("accountant@demo.example", 97);
    fireEvent.click(await within(panel).findByRole("button", { name: "Выставить счёт…" }));
    const form = await within(panel).findByRole("form", { name: "Выставить счёт" });
    fireEvent.change(within(form).getByLabelText("Сумма без НДС"), { target: { value: "100" } });
    fireEvent.change(within(form).getByLabelText("Назначение"), {
      target: { value: "Предоплата" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Выставить счёт" }));

    const said = await screen.findByText("Счёт выставлен. Клиент его ещё не видит.");
    const toast = said.closest<HTMLElement>(".ant-notification-notice");
    if (!toast) throw new Error("нет уведомления");
    fireEvent.click(within(toast).getByRole("button", { name: "Отправить клиенту" }));
    expect(
      await screen.findByRole("dialog", { name: /^Отправить счёт .+ клиенту\?$/ }),
    ).toBeInTheDocument();
  });

  it("договор отменили под открытым окном: окно говорит об этом, карточка обновилась, открыть нечего", async () => {
    const { panel } = await openCard("accountant@demo.example", 111);
    await click(panel, "На согласование клиенту");
    await screen.findByText("Азамат Тестов");
    const { project, contract } = contract111();
    writeProject({ ...project, contract: null });
    await confirmSend();

    const changed = await screen.findByRole("dialog", { name: "Документ изменился" });
    await waitFor(() => {
      expect(within(panel).queryByText(contract.number)).toBeNull();
    });
    expect(within(changed).getByText("Договор отменён.")).toBeInTheDocument();
    expect(within(changed).queryByRole("button", { name: "Открыть заново" })).toBeNull();
  });

  it("договор отправил коллега, пока окно открыто: когда ушёл, открывать заново нечего", async () => {
    const { panel } = await openCard("accountant@demo.example", 111);
    await click(panel, "На согласование клиенту");
    await screen.findByText("Азамат Тестов");
    const { contract } = contract111();
    // коллега отправил тот же договор из своего окна
    const colleague = await fetch(
      `/api/v1/eds/projects/${encodeURIComponent("ПР-2026-111")}/contract`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          action: "send_to_client",
          send_token: `contract-${String(contract.id)}-azamat`,
        }),
      },
    );
    expect(colleague.status).toBe(200);
    await confirmSend();

    const changed = await screen.findByRole("dialog", { name: "Документ изменился" });
    expect(
      within(changed).getByText(/^Уже отправлен клиенту \d\d\.\d\d\.\d{4}\.$/),
    ).toBeInTheDocument();
    expect(within(changed).getByText("Этим нажатием ничего не отправлено.")).toBeInTheDocument();
    expect(within(changed).queryByRole("button", { name: "Открыть заново" })).toBeNull();
  });

  it("ответ не получен: «договор мог уйти» и где проверить", async () => {
    server.use(
      http.post("*/eds/projects/:ref/contract", () =>
        HttpResponse.json(
          { code: "BACKEND_UNAVAILABLE", message: "x", source: "erp", details: {} },
          { status: 502 },
        ),
      ),
    );
    const { panel } = await openCard("accountant@demo.example", 111);
    await click(panel, "На согласование клиенту");
    await confirmWindow();

    expect(await screen.findByText(/^Ответ не получен, договор мог уйти\./)).toBeInTheDocument();
  });

  it("договор перерисовали под открытым окном: старая подпись не проходит, «Открыть заново» показывает новый", async () => {
    const { panel } = await openCard("accountant@demo.example", 111);
    await click(panel, "На согласование клиенту");
    await screen.findByText("Азамат Тестов");
    const { project, contract } = contract111();
    writeProject({ ...project, contract: { ...contract, id: contract.id + 900, number: "ДОГ-9" } });
    await confirmSend();

    const changed = await screen.findByRole("dialog", { name: "Документ изменился" });
    expect(readProjects().find((p) => p.id === 111)?.contract?.sent_to_client).toBe(false);
    fireEvent.click(within(changed).getByRole("button", { name: "Открыть заново" }));
    await screen.findByRole("dialog", {
      name: "Отправить договор ДОГ-9 клиенту?",
    });
    // PDF — нынешнего договора, а не того, у которого нажали кнопку
    await screen.findByText("Азамат Тестов");
    const asked: string[] = [];
    server.use(
      http.get("*/eds/projects/:ref/files/contract/:docId", ({ params }) => {
        asked.push(String(params["docId"]));
        return new HttpResponse("pdf", { headers: { "content-type": "application/pdf" } });
      }),
    );
    fireEvent.click(
      within(screen.getByRole("dialog", { name: /ДОГ-9/ })).getByRole("button", { name: /PDF/ }),
    );
    await waitFor(() => {
      expect(asked).toEqual([String(contract.id + 900)]);
    });
  });
});

describe("SIGN-NEXT-1: подписать из карточки", () => {
  it("тому, чей шаг, карточка даёт «Подписать» с тем же окном, другим — только имя", async () => {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    const awaiting = {
      waits_for: "sign_ours" as const,
      who: [{ id: 3, name: "Демо Директоров" }],
    };
    writeProject({
      ...project,
      contract: {
        ...project.contract,
        mock_awaiting: { ...awaiting, signing_approval_id: "d1a00000-0000-4000-8000-000000000001" },
      },
    });
    signIn("director@demo.example");
    renderAt(PR(105));
    expect(await screen.findByTestId("project-awaiting")).toHaveTextContent(
      "Ждём подпись: Демо Директоров",
    );
    // одна главная кнопка на экран: действие договора рядом с чужой очередью не спорит с «Подписать»
    expect(document.querySelectorAll(".ant-btn-primary")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Подписать" }));
    // сначала окно показывает загрузку списка шагов, затем документ
    await waitFor(() => {
      expect(screen.getByRole("dialog")).toHaveTextContent("Договор поставки");
    });
  });

  it("чужой шаг — без кнопки", async () => {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    writeProject({
      ...project,
      contract: {
        ...project.contract,
        mock_awaiting: { waits_for: "sign", who: [{ id: 3, name: "Демо Директоров" }] },
      },
    });
    signIn("accountant@demo.example");
    renderAt(PR(105));
    expect(await screen.findByTestId("project-awaiting")).toHaveTextContent(
      "Ждём подпись: Демо Директоров",
    );
    expect(screen.queryByRole("button", { name: "Подписать" })).toBeNull();
  });

  it("SIGN-NEXT-2: the step was decided while the card was open — said once, the button works again", async () => {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    writeProject({
      ...project,
      contract: {
        ...project.contract,
        mock_awaiting: {
          waits_for: "sign",
          who: [{ id: 3, name: "Демо Директоров" }],
          signing_approval_id: "d1a00000-0000-4000-8000-000000000999",
        },
      },
    });
    server.use(
      http.get("*/api/v1/eds/signing-approvals/:id/document", () =>
        HttpResponse.json({
          kind: "contract",
          number: project.contract?.number,
          client_name: "A",
          deal_number: "ПР-2026/105",
        }),
      ),
    );
    signIn("director@demo.example");
    renderAt(PR(105));
    fireEvent.click(await screen.findByRole("button", { name: "Подписать" }));
    expect(await screen.findByText("Уже решено.")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    fireEvent.click(screen.getByRole("button", { name: "Подписать" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it.each(["visas", "sign", "sign_ours"] as const)(
    "SIGN-NEXT-2: whose visa or signature is awaited (%s) is said to a reader of the card too",
    async (waits_for) => {
      const project = readProjects().find((p) => p.id === 105);
      if (!project?.contract) throw new Error("fixture");
      writeProject({
        ...project,
        contract: {
          ...project.contract,
          mock_awaiting: { waits_for, who: [{ id: 3, name: "Демо Директоров" }] },
        },
      });
      signIn("engineer@demo.example");
      renderAt(PR(105));
      expect(await screen.findByTestId("project-awaiting")).toHaveTextContent("Демо Директоров");
      expect(screen.queryByRole("button", { name: "Подписать" })).toBeNull();
    },
  );
});

describe("SIGN-NEXT-1: шаг решает сервер", () => {
  function open105(mock_awaiting: ProjectAwaiting, email: string) {
    const project = readProjects().find((p) => p.id === 105);
    if (!project?.contract) throw new Error("fixture");
    writeProject({ ...project, contract: { ...project.contract, mock_awaiting } });
    signIn(email);
    renderAt(PR(105));
  }
  const approval = "d1a00000-0000-4000-8000-000000000001";

  it("пока собираются визы — «Завизировать», а не «Подписать»", async () => {
    open105(
      {
        waits_for: "visas",
        signing_step: "visa",
        signing_approval_id: approval,
        who: [{ id: 2, name: "Демо Бухгалтеров" }],
      },
      "accountant@demo.example",
    );
    expect(await screen.findByRole("button", { name: "Завизировать" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Подписать" })).toBeNull();
    expect(screen.getByTestId("project-awaiting")).toHaveTextContent("Ждём: визы по договору");
  });

  it("подписанту кнопка есть и тогда, когда строка говорит о клиенте", async () => {
    open105(
      { waits_for: "client", signing_step: "sign", signing_approval_id: approval, who: [] },
      "director@demo.example",
    );
    expect(await screen.findByRole("button", { name: "Подписать" })).toBeInTheDocument();
    expect(document.querySelectorAll(".ant-btn-primary")).toHaveLength(1);
  });

  it("на шаге клиента у кнопки названо, чью подпись ждут, а строка о клиенте остаётся", async () => {
    open105(
      {
        waits_for: "client",
        signing_step: "sign",
        signing_approval_id: approval,
        who: [],
        signing_who: [{ id: 1, name: "Демо Директоров" }],
      },
      "director@demo.example",
    );
    const signers = await screen.findByTestId("project-signers");
    expect(signers).toHaveTextContent("Ждём подпись: Демо Директоров");
    expect(signers.parentElement).toContainElement(
      screen.getByRole("button", { name: "Подписать" }),
    );
    expect(screen.getByTestId("project-awaiting")).toHaveTextContent("клиент");
  });

  it("чью подпись ждут, видит и тот, кому решать нечего", async () => {
    open105(
      {
        waits_for: "client",
        signing_step: "sign",
        signing_approval_id: null,
        who: [],
        signing_who: [{ id: 1, name: "Демо Директоров" }],
      },
      "accountant@demo.example",
    );
    expect(await screen.findByTestId("project-signers")).toHaveTextContent(
      "Ждём подпись: Демо Директоров",
    );
    expect(screen.queryByRole("button", { name: "Подписать" })).toBeNull();
  });
});
