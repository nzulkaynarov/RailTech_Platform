import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";
import { readProjects, toCard } from "../../../mocks/fixtures/projects";

setupProjectTests();

const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

const HOLDERS = [
  {
    crm_user_id: 41,
    erp_person_id: null,
    full_name: "Борис Пример",
    position: "Директор",
    signs_off_system: false,
  },
  {
    crm_user_id: null,
    erp_person_id: 4107,
    full_name: "Анна Пример",
    position: "Директор",
    signs_off_system: true,
  },
];

function refuse(reason: string) {
  return http.post("*/eds/projects/:ref/signing", () =>
    HttpResponse.json(
      {
        code: "CONFLICT",
        message: "x",
        source: "erp",
        details: { reason, signers: HOLDERS },
      },
      { status: 409 },
    ),
  );
}

async function press(name: string) {
  const panel = await screen.findByRole("region", { name: "Документы проекта" });
  await waitFor(() => {
    expect(within(panel).queryAllByText(name).length).toBeGreaterThan(0);
  });
  fireEvent.click(within(panel).getByRole("button", { name }));
}

describe("OBL-1b: выбор подписанта", () => {
  it("несколько держателей: окно со списком, человек без учётной записи помечен и недоступен", async () => {
    signIn("accountant@demo.example");
    server.use(refuse("signer_choice_required"));
    renderAt(PR(105));
    await press("На подпись");
    const dialog = await screen.findByRole("dialog", { name: "Кто подписывает" });
    expect(within(dialog).getByText(/Борис Пример/)).toBeInTheDocument();
    const off = within(dialog).getByRole("radio", { name: /Анна Пример/ });
    expect(off).toBeDisabled();
    expect(within(dialog).getAllByText(/вне системы/)[0]).toBeInTheDocument();
    expect(await within(dialog).findByRole("button", { name: /На подпись/ })).toBeDisabled();
    expect(
      within(dialog).getByText(/Подпись человека без учётной записи ставится вне системы/),
    ).toBeInTheDocument();
  });

  it("все держатели с учётной записью: подсказки про подпись вне системы нет", async () => {
    signIn("accountant@demo.example");
    server.use(
      http.post("*/eds/projects/:ref/signing", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: {
              reason: "signer_choice_required",
              signers: [HOLDERS[0], { ...HOLDERS[0], crm_user_id: 42, full_name: "Вера Пример" }],
            },
          },
          { status: 409 },
        ),
      ),
    );
    renderAt(PR(105));
    await press("На подпись");
    const dialog = await screen.findByRole("dialog", { name: "Кто подписывает" });
    expect(within(dialog).getByText(/Вера Пример/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/без учётной записи ставится вне системы/)).toBeNull();
  });

  it("выбранный подписант уходит в запросе как signer_crm_user_id", async () => {
    signIn("accountant@demo.example");
    const bodies: unknown[] = [];
    server.use(
      http.post("*/eds/projects/:ref/signing", async ({ request }) => {
        const body = (await request.json()) as { signer_crm_user_id?: number };
        bodies.push(body);
        if (body.signer_crm_user_id === undefined) {
          return HttpResponse.json(
            {
              code: "CONFLICT",
              message: "x",
              source: "erp",
              details: { reason: "signer_choice_required", signers: HOLDERS },
            },
            { status: 409 },
          );
        }
        return HttpResponse.json({}, { status: 500 });
      }),
    );
    renderAt(PR(105));
    await press("На подпись");
    const dialog = await screen.findByRole("dialog", { name: "Кто подписывает" });
    fireEvent.click(within(dialog).getByRole("radio", { name: /Борис Пример/ }));
    fireEvent.click(await within(dialog).findByRole("button", { name: /На подпись/ }));
    await waitFor(() => {
      expect(bodies).toHaveLength(2);
    });
    expect(bodies[1]).toMatchObject({ signer_crm_user_id: 41 });
  });

  it("единственный держатель вне системы: отказ «подпись вне системы» и путь «внести оригинал»", async () => {
    signIn("accountant@demo.example");
    server.use(refuse("signing_off_system"));
    renderAt(PR(105));
    await press("На подпись");
    const dialog = await screen.findByRole("dialog", { name: "Подпись вне системы" });
    expect(within(dialog).getByText(/Подпишите на бумаге и внесите скан/)).toBeInTheDocument();
    expect(
      within(dialog).getByRole("button", { name: "Внести подписанный оригинал" }),
    ).toBeInTheDocument();
  });
});

describe("OBL-1b: список уполномоченных и путь «внести оригинал»", () => {
  it.each([
    [403, "FORBIDDEN"],
    [503, "BACKEND_UNAVAILABLE"],
  ])(
    "ответ %i при чтении списка: слова причины, а не «Нет уполномоченных»",
    async (status, code) => {
      signIn("accountant@demo.example");
      server.use(
        refuse("signer_choice_required"),
        http.get("*/eds/projects/:ref/contract/signers", () =>
          HttpResponse.json(
            { code, message: "x", source: "erp", details: { reason: "signing_registry" } },
            { status },
          ),
        ),
      );
      renderAt(PR(105));
      await press("На подпись");
      const dialog = await screen.findByRole("dialog", { name: "Кто подписывает" });
      fireEvent.click(within(dialog).getByRole("button", { name: "Внести подписанный оригинал" }));
      const original = await screen.findByRole("dialog", { name: "Подписанный оригинал" });
      expect(within(original).getByText("Кто подписал")).toBeInTheDocument();
      await waitFor(() => {
        expect(within(original).getByRole("alert")).toBeInTheDocument();
      });
      expect(within(original).queryByText("Нет уполномоченных")).not.toBeInTheDocument();
    },
  );
});

describe("OBL-PAPER-FIX: одно окно и честная причина", () => {
  it("реестр не подключён: окно говорит «Повтор не поможет», а не «Повторите позже»", async () => {
    signIn("accountant@demo.example");
    server.use(
      refuse("signer_choice_required"),
      http.get("*/eds/projects/:ref/contract/signers", () =>
        HttpResponse.json(
          {
            code: "BACKEND_UNAVAILABLE",
            message: "x",
            source: "erp",
            details: { reason: "signing_registry_not_configured" },
          },
          { status: 503 },
        ),
      ),
    );
    renderAt(PR(105));
    await press("На подпись");
    const dialog = await screen.findByRole("dialog", { name: "Кто подписывает" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Внести подписанный оригинал" }));
    const original = await screen.findByRole("dialog", { name: "Подписанный оригинал" });
    expect(
      await within(original).findByText(/Реестр полномочий не подключён\. Повтор не поможет/),
    ).toBeInTheDocument();
    expect(within(original).queryByText(/Повторите позже/)).not.toBeInTheDocument();
  });

  it("реестр временно недоступен: прежний текст «Повторите позже»", async () => {
    signIn("accountant@demo.example");
    server.use(
      refuse("signer_choice_required"),
      http.get("*/eds/projects/:ref/contract/signers", () =>
        HttpResponse.json(
          {
            code: "BACKEND_UNAVAILABLE",
            message: "x",
            source: "erp",
            details: { reason: "signing_registry" },
          },
          { status: 503 },
        ),
      ),
    );
    renderAt(PR(105));
    await press("На подпись");
    const dialog = await screen.findByRole("dialog", { name: "Кто подписывает" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Внести подписанный оригинал" }));
    const original = await screen.findByRole("dialog", { name: "Подписанный оригинал" });
    expect(await within(original).findByText(/Повторите позже/)).toBeInTheDocument();
  });

  it("договор ждёт подписания: на странице одно действие «Внести подписанный оригинал», второй формы со сканом нет", async () => {
    signIn("accountant@demo.example");
    // договор выставлен и ждёт подписания, наша подпись стоит: раньше здесь была вторая форма «Отметить: подписан»
    renderAt(PR(106));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    await waitFor(() => {
      expect(
        within(panel).getAllByRole("button", { name: "Внести подписанный оригинал" }),
      ).toHaveLength(1);
    });
    expect(within(panel).queryByRole("button", { name: "Отметить: подписан" })).toBeNull();
    expect(within(panel).queryByLabelText("Скан подписанного договора")).toBeNull();
    expect(within(panel).queryByRole("form", { name: "Ожидает подписания" })).toBeNull();
  });

  it("наша подпись уже стоит: окно просит только скан клиента и дату — без подписанта и без обращения к реестру", async () => {
    signIn("accountant@demo.example");
    let registryCalls = 0;
    server.use(
      http.get("*/eds/projects/:ref/contract/signers", () => {
        registryCalls += 1;
        return HttpResponse.json({ items: [] });
      }),
    );
    renderAt(PR(106));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    const open = await within(panel).findByRole("button", { name: "Внести подписанный оригинал" });
    fireEvent.click(open);
    const dialog = await screen.findByRole("dialog", { name: "Скан, подписанный клиентом" });
    expect(within(dialog).queryByText("Кто подписал")).toBeNull();
    expect(within(dialog).getByText(/Наша подпись уже стоит/)).toBeInTheDocument();
    expect(registryCalls).toBe(0);
  });

  it("нашей подписи ещё нет: окно спрашивает подписанта из реестра", async () => {
    signIn("accountant@demo.example");
    renderAt(PR(105));
    const panel = await screen.findByRole("region", { name: "Документы проекта" });
    const open = await within(panel).findByRole("button", { name: "Внести подписанный оригинал" });
    fireEvent.click(open);
    const dialog = await screen.findByRole("dialog", { name: "Подписанный оригинал" });
    expect(within(dialog).getByText("Кто подписал")).toBeInTheDocument();
  });
});

describe("SIGN-DEPUTY-3: замещённый держатель и поставивший визу за другого", () => {
  const replaced = { replaced_by: "Вера Пример", replaced_until: "2026-12-31" };

  it("замещённый помечен в списке и выбирается", async () => {
    signIn("accountant@demo.example");
    server.use(
      http.post("*/eds/projects/:ref/signing", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: {
              reason: "signer_choice_required",
              signers: [{ ...HOLDERS[0], ...replaced }, HOLDERS[1]],
            },
          },
          { status: 409 },
        ),
      ),
    );
    renderAt(PR(105));
    await press("На подпись");
    const dialog = await screen.findByRole("dialog", { name: "Кто подписывает" });
    const mine = within(dialog).getByRole("radio", { name: /Борис Пример/ });
    expect(mine).toBeEnabled();
    expect(within(dialog).getByText(/замещающий — Вера Пример, по/)).toBeInTheDocument();
  });

  it("на бумаге поставившего визу назвать нельзя: недоступен, причина рядом с полем", async () => {
    signIn("accountant@demo.example");
    const person = { id: 6, name: "Вера Пример" };
    const bar = {
      signer: { id: 41, name: "Борис Пример" },
      visas_for: [person],
      own_visa_by: [],
      other_signers: [],
      off_system_signers: ["Анна Пример"],
      refusable: false,
      end_replacement_by: [],
      grant_by: [],
    };
    server.use(
      refuse("signer_choice_required"),
      http.get("*/eds/projects/:ref/contract/signers", () =>
        HttpResponse.json({ items: [{ ...HOLDERS[0], signature_bar: bar }, HOLDERS[1]] }),
      ),
    );
    renderAt(PR(105));
    await press("На подпись");
    const choice = await screen.findByRole("dialog", { name: "Кто подписывает" });
    fireEvent.click(within(choice).getByRole("button", { name: "Внести подписанный оригинал" }));
    const original = await screen.findByRole("dialog", { name: "Подписанный оригинал" });
    expect(await within(original).findByTestId("signature-bar")).toHaveTextContent(
      "Подписантом можно выбрать: Анна Пример",
    );
    fireEvent.mouseDown(within(original).getByRole("combobox"));
    const option = await screen.findByTitle("Борис Пример");
    expect(option).toHaveClass("ant-select-item-option-disabled");
  });

  it("на карточке сказано, почему вас не назвать подписантом", async () => {
    signIn("director@demo.example");
    const project = readProjects().find((p) => p.contract);
    if (!project) throw new Error("no project with a contract in the mocks");
    const bar = {
      signer: { id: 41, name: "Борис Пример" },
      visas_for: [{ id: 6, name: "Вера Пример" }],
      own_visa_by: [],
      other_signers: [],
      refusable: false,
      end_replacement_by: [],
      grant_by: [],
    };
    server.use(
      http.get("*/eds/projects/:ref", () =>
        HttpResponse.json({ ...toCard(project, true), signer_bar: bar }),
      ),
    );
    renderAt(PR(project.id));
    expect(await screen.findByTestId("signature-bar")).toHaveTextContent("Борис Пример");
  });
});
