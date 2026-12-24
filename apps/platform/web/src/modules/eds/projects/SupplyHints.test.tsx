import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { MOCK_WHO_CAN, readProjects, writeProject } from "../../../mocks/fixtures/projects";

import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const PR97 = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;
const PR98 = `/eds/projects/${encodeURIComponent("ПР-2026-098")}`;

async function execution() {
  const heading = await screen.findByRole("heading", { name: "Исполнение" });
  return heading.closest(".ant-card") as HTMLElement;
}

/** SUPPLY-STUCK: F4 — что не закрыто по позициям и что делать; F5 — кто ставит отметки доставки. */
describe("Проект: исполнение не молчит о тупике", () => {
  it("снабженец видит каждую позицию без склада и заказа и кнопку «Заказать у партнёра»", async () => {
    signIn("supply@demo.example");
    renderAt(PR98);
    const card = await execution();
    const block = await within(card).findByTestId("project-missing-items");
    expect(block).toHaveTextContent("Не хватает");
    expect(block).toHaveTextContent("Подшипник 6205 · 20 шт.");
    expect(block).toHaveTextContent("Кабель ВВГ 3x2.5 · 150 м");
    const orders = within(block).getAllByRole("link", { name: "Заказать у партнёра" });
    expect(orders).toHaveLength(2);
    expect(block).toHaveTextContent("Зарезервируйте позицию со склада");
    expect(block).not.toHaveTextContent("уберите");
    expect(orders[0]).toHaveAttribute(
      "href",
      `/erp/stock/new?mode=shortage&request=${encodeURIComponent("ПР-2026-098")}`,
    );
    expect(within(card).queryByTestId("project-marks-by")).toBeNull(); // отметки ставит он сам
  });

  it("менеджер видит позиции и «это делает: …» вместо кнопки, а также кто ставит отметки доставки", async () => {
    signIn("manager@demo.example");
    renderAt(PR98);
    const card = await execution();
    const block = await within(card).findByTestId("project-missing-items");
    expect(within(block).queryByRole("link", { name: "Заказать у партнёра" })).toBeNull();
    expect(block).toHaveTextContent("это делает: Демо Складов");
    expect(block).not.toHaveTextContent("уберите");
    expect(within(block).queryByText(/Зарезервируйте/)).toBeNull(); // резерв — не его право
    expect(within(card).getByTestId("project-marks-by")).toHaveTextContent(
      "Отметки ставит: Демо Складов",
    );
  });

  it("STAND28 F4: товар доставлен — «Отметки ставит» не показывается", async () => {
    const found = readProjects().find((p) => p.id === 98);
    if (!found?.fulfillment) throw new Error("нет исполнения проекта 98");
    writeProject({
      ...found,
      fulfillment: {
        ...found.fulfillment,
        status: "DELIVERED",
        status_name: "Доставлено",
        delivered_at: "2026-11-25T10:00:00+05:00",
      },
    });
    signIn("manager@demo.example");
    renderAt(PR98);
    const card = await execution();
    expect((await within(card).findAllByText("Доставлено")).length).toBeGreaterThan(0);
    expect(within(card).queryByTestId("project-marks-by")).toBeNull();
  });

  function awaitingShipment(): void {
    const found = readProjects().find((p) => p.id === 98);
    if (!found?.fulfillment) throw new Error("нет исполнения проекта 98");
    writeProject({
      ...found,
      missing: [],
      fulfillment: { ...found.fulfillment, status: "PENDING", goods_not_shipped: true },
    });
  }

  it("WAY-3: товар в резерве — менеджер читает, что сначала отгрузка и кто это делает", async () => {
    awaitingShipment();
    signIn("manager@demo.example");
    renderAt(PR98);
    const card = await execution();
    const wait = await within(card).findByTestId("project-delivery-wait");
    expect(wait).toHaveTextContent("Товар в резерве и ждёт отгрузки");
    expect(within(wait).queryByRole("link")).toBeNull(); // действие — не его
    expect(within(card).getByTestId("project-marks-by")).toHaveTextContent(
      "Отгружает и ставит отметки: Демо Складов",
    );
    expect(within(card).queryByRole("button", { name: "Доставлено" })).toBeNull();
  });

  it("WAY-3: тому, кто отгружает, рядом с причиной — переход к отгрузке", async () => {
    awaitingShipment();
    signIn("supply@demo.example");
    renderAt(PR98);
    const card = await execution();
    const wait = await within(card).findByTestId("project-delivery-wait");
    expect(within(wait).getByRole("link", { name: "Отгрузить со склада" })).toHaveAttribute(
      "href",
      `/erp/stock?view=shipments&request=${encodeURIComponent("ПР-2026-098")}`,
    );
    expect(within(card).queryByTestId("project-marks-by")).toBeNull();
  });

  it("WAY-3: счёта ещё нет — отметки после счёта", async () => {
    const found = readProjects().find((p) => p.id === 98);
    if (!found) throw new Error("нет проекта 98");
    writeProject({ ...found, fulfillment: null, invoices: [] });
    signIn("manager@demo.example");
    renderAt(PR98);
    const card = await execution();
    expect(await within(card).findByTestId("project-delivery-wait")).toHaveTextContent(
      "после выставления счёта",
    );
  });

  const STEPS = [
    ["reserve", null, "не в резерве", "Зарезервировать в расчёте", /\/erp\/calc\//],
    ["send_order", "ЗП-2026-040", "ещё не отправлен", "Открыть заказ ЗП-2026-040", /040/],
    ["confirm", "ЗП-2026-040", "Ждём подтверждения", "Открыть заказ ЗП-2026-040", /040/],
    ["receipt", "ЗП-2026-040", "ещё не принят", "Открыть заказ ЗП-2026-040", /040/],
  ] as const;

  function atStep(wait: (typeof STEPS)[number][0], order: string | null) {
    const found = readProjects().find((p) => p.id === 98);
    if (!found) throw new Error("нет проекта 98");
    writeProject({
      ...found,
      missing: [],
      delivery_step: { wait, order },
      fulfillment: found.fulfillment && {
        ...found.fulfillment,
        status: "PENDING",
        goods_not_shipped: true,
      },
    });
  }

  it.each(STEPS)(
    "WAY-3: шаг %s — тому, кто его делает, ссылка туда, где он делается",
    async (wait, order, text, link, href) => {
      atStep(wait, order);
      signIn("supply@demo.example");
      renderAt(PR98);
      const card = await execution();
      const block = await within(card).findByTestId("project-delivery-wait");
      expect(block).toHaveTextContent(text);
      expect(within(block).getByRole("link", { name: link }).getAttribute("href")).toMatch(href);
    },
  );

  it.each(STEPS)(
    "WAY-3: шаг %s — без права шага ссылки нет, названо, кто может",
    async (wait, order, text) => {
      atStep(wait, order);
      signIn("manager@demo.example");
      renderAt(PR98);
      const card = await execution();
      const block = await within(card).findByTestId("project-delivery-wait");
      expect(block).toHaveTextContent(text);
      expect(within(block).queryByRole("link")).toBeNull();
      expect(block).toHaveTextContent("Демо Складов");
    },
  );

  it("всё закрыто — блока «Не хватает» нет", async () => {
    signIn("supply@demo.example");
    renderAt(PR97);
    const card = await execution();
    expect(within(card).queryByTestId("project-missing-items")).toBeNull();
  });

  describe("право на заказ не выдано никому", () => {
    const supply = MOCK_WHO_CAN.supply;
    afterEach(() => {
      MOCK_WHO_CAN.supply = supply;
    });

    it("подсказка называет право как в матрице «Кто что может», а не словом из кода", async () => {
      MOCK_WHO_CAN.supply = [];
      signIn("manager@demo.example");
      renderAt(PR98);
      const card = await execution();
      const block = await within(card).findByTestId("project-missing-items");
      await waitFor(() => {
        expect(block).toHaveTextContent("«Закупки и поставщики» · «Работать»");
      });
      expect(block).not.toHaveTextContent("снабжения");
    });
  });
});
