import { screen } from "@testing-library/react";
import dayjs from "dayjs";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { AuthContext } from "../../app/auth/useAuth";
import type { Me, SignatureBar, SigningBlock } from "../../shared/api/generated/model";
import { server } from "../../test/server";
import { renderUi } from "../../test/renderUi";
import { ReplacementGapNote } from "./ReplacementGapNote";
import { SignatureBarNote } from "./SignatureBarNote";
import { SigningBlockNote } from "./SigningBlockNote";

const BLOCK: SigningBlock = {
  signer: { id: 3, name: "Демо Директоров" },
  deputy: { id: 4, name: "Демо Заместителев" },
  until: "2026-12-31",
  cause: "no_authority",
  grant_by: [{ id: 9, name: "Демо Хранителев" }],
};

function show(ui: React.ReactElement, id: string, resources: Record<string, string>) {
  server.use(
    http.get("*/capabilities/holders", () => HttpResponse.json({ known: true, items: [] })),
  );
  return renderUi(
    <AuthContext.Provider
      value={{ me: { id, resources } as unknown as Me, mustChangePassword: false }}
    >
      {ui}
    </AuthContext.Provider>,
  );
}

describe("Подписать может только замещённый (SIGN-DEPUTY-2, -3)", () => {
  it("с правом: причина и ссылка туда, где выдают право заместителю", () => {
    show(<SigningBlockNote block={BLOCK} />, "7", { "eds.signing.manage": "full" });

    const note = screen.getByTestId("signing-block");
    expect(note).toHaveTextContent("Подписать может только Демо Директоров");
    expect(note).toHaveTextContent("подписывает сам. У заместителя Демо Заместителев нет права");
    expect(
      screen.getByRole("link", { name: "Выдать право подписи заместителю Демо Заместителев" }),
    ).toHaveAttribute("href", "/admin/signing");
  });

  it("без права: тех, кто может, называет по именам и никуда не ведёт", () => {
    show(<SigningBlockNote block={BLOCK} />, "7", {});

    expect(screen.getByTestId("signing-block")).toHaveTextContent(
      "Выдать заместителю право подписи может: Демо Хранителев",
    );
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("мешает лимит: сумму не называет, предлагает поднять, а не выдать право", () => {
    show(<SigningBlockNote block={{ ...BLOCK, cause: "limit" }} />, "7", {
      "eds.signing.manage": "full",
    });

    expect(screen.getByTestId("signing-block")).toHaveTextContent("меньше суммы документа");
    expect(screen.getByRole("link", { name: /Поднять лимит права подписи/ })).toBeInTheDocument();
  });

  it.each([
    ["deputy_absent", "тоже отсутствует"],
    ["deputy_disabled", "отключена"],
    ["assigned", "Шаг назначен лично"],
  ] as const)("причина %s — своя, выдавать нечего", (cause, why) => {
    show(<SigningBlockNote block={{ ...BLOCK, cause }} />, "7", { "eds.signing.manage": "full" });

    expect(screen.getByTestId("signing-block")).toHaveTextContent(why);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("заместитель сам замещён и права не имеет — выдавать его не предлагают", () => {
    show(<SigningBlockNote block={{ ...BLOCK, deputy_away: true }} />, "7", {
      "eds.signing.manage": "full",
    });

    expect(screen.getByTestId("signing-block")).toHaveTextContent("нет права подписи");
    expect(screen.queryByRole("link", { name: /Выдать право/ })).not.toBeInTheDocument();
  });

  it("при сохранении замещения предупреждает, но не запрещает, и спрашивает про даты формы", async () => {
    const asked: string[] = [];
    server.use(
      http.get("*/eds/signing/replacement-gap", ({ request }) => {
        asked.push(new URL(request.url).search);
        return HttpResponse.json({ gap: true, cause: "no_authority", grant_by: BLOCK.grant_by });
      }),
    );
    show(
      <ReplacementGapNote
        holder={{ id: "3", name: "Демо Директоров" }}
        deputy={{ id: "4", name: "Демо Заместителев" }}
        from={dayjs("2027-01-10")}
        to={dayjs("2027-01-20")}
      />,
      "7",
      {},
    );

    expect(await screen.findByTestId("replacement-gap")).toHaveTextContent(
      "подписывать сможет только Демо Директоров",
    );
    expect(screen.getByTestId("replacement-gap")).toHaveTextContent("может: Демо Хранителев");
    expect(asked[0]).toContain("date_from=2027-01-10&date_to=2027-01-20");
  });
});

describe("Виза за замещаемого и подпись — разные люди (SIGN-DEPUTY-3)", () => {
  const BAR: SignatureBar = {
    signer: { id: 3, name: "Демо Директоров" },
    visas_for: [{ id: 6, name: "Демо Бухгалтеров" }],
    own_visa_by: [{ id: 6, name: "Демо Бухгалтеров" }],
    other_signers: [],
    end_replacement_by: [],
    grant_by: [{ id: 9, name: "Демо Хранителев" }],
  };

  it("самому подписанту: почему, что сделать и кто может", () => {
    show(<SignatureBarNote bar={BAR} />, "3", {});

    const note = screen.getByTestId("signature-bar");
    expect(note).toHaveTextContent("Подписать вам нельзя");
    expect(note).toHaveTextContent("Вы поставили визу за Демо Бухгалтеров");
    expect(note).toHaveTextContent("Откажите в подписи");
    expect(note).toHaveTextContent("визу поставит сам Демо Бухгалтеров");
    expect(note).toHaveTextContent("Выдать право подписи другому может: Демо Хранителев");
  });

  it("остальным: о подписанте в третьем лице и кого выбрать вместо него", () => {
    show(
      <SignatureBarNote
        bar={{ ...BAR, grant_by: [], other_signers: [{ id: 5, name: "Демо Менеджеров" }] }}
      />,
      "7",
      {},
    );

    const note = screen.getByTestId("signature-bar");
    expect(note).toHaveTextContent("Демо Директоров не может подписать");
    expect(note).toHaveTextContent("Подписантом можно выбрать: Демо Менеджеров");
    expect(note).not.toHaveTextContent("Другого подписанта");
  });

  it("подпись на бумаге: отказывать нечего; вне системы называются вместе с остальными", () => {
    show(
      <SignatureBarNote
        bar={{
          ...BAR,
          refusable: false,
          off_system_signers: ["Демо Учредителева"],
          other_signers: [{ id: 5, name: "Демо Менеджеров" }],
        }}
      />,
      "3",
      {},
    );

    const note = screen.getByTestId("signature-bar");
    expect(note).toHaveTextContent("Назвать вас подписантом нельзя");
    expect(note).not.toHaveTextContent("Откажите");
    expect(note).not.toHaveTextContent("поставит сам");
    expect(note).toHaveTextContent("можно выбрать: Демо Менеджеров, Демо Учредителева");
  });

  it("две визы за других: множественное число", () => {
    show(
      <SignatureBarNote
        bar={{ ...BAR, own_visa_by: [...BAR.own_visa_by, { id: 7, name: "Демо Юристов" }] }}
      />,
      "3",
      {},
    );

    expect(screen.getByTestId("signature-bar")).toHaveTextContent(
      "визы поставят сами Демо Бухгалтеров, Демо Юристов",
    );
  });

  it("окна выбора на этом маршруте нет: других не называют и не говорят, что выбрать некого", () => {
    show(<SignatureBarNote bar={{ ...BAR, grant_by: [], choosable: false }} />, "3", {});

    const note = screen.getByTestId("signature-bar");
    expect(note).toHaveTextContent("визу поставит сам Демо Бухгалтеров");
    expect(note).not.toHaveTextContent("выбрать");
  });

  it("шаг у заместителя: сказано, что подписывает он, — ни отказывать, ни выбирать не советуют", () => {
    const deputy = { id: 5, name: "Демо Менеджеров" };
    show(<SignatureBarNote bar={{ ...BAR, deputy_signs: deputy }} />, "3", {});

    const note = screen.getByTestId("signature-bar");
    expect(note).toHaveTextContent("Подписать вам нельзя");
    expect(note).toHaveTextContent("Подписывает заместитель: Демо Менеджеров.");
    expect(note).not.toHaveTextContent("Откажите");
    expect(note).not.toHaveTextContent("поставит сам");
    expect(note).not.toHaveTextContent("выбрать");
  });

  it("заместителю под запретом называют того, кто подписать может, а отказывать не советуют", () => {
    const holder = { id: 5, name: "Демо Менеджеров" };
    show(<SignatureBarNote bar={{ ...BAR, holder_signs: holder }} />, "3", {});

    const note = screen.getByTestId("signature-bar");
    expect(note).toHaveTextContent("Подписать вам нельзя");
    expect(note).toHaveTextContent("Подписать может Демо Менеджеров.");
    expect(note).not.toHaveTextContent("Откажите");
    expect(note).not.toHaveTextContent("выбрать");
  });
});
