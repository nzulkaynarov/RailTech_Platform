import { screen } from "@testing-library/react";
import dayjs from "dayjs";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { AuthContext } from "../../app/auth/useAuth";
import type { Me, SigningBlock } from "../../shared/api/generated/model";
import { server } from "../../test/server";
import { renderUi } from "../../test/renderUi";
import { ReplacementGapNote } from "./ReplacementGapNote";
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

/** CRM отвечает, вправе ли вошедший администратор править подписанта (`can_manage`). */
function signerCard(canManage: boolean) {
  server.use(
    http.get("*/admin/users/:id", () =>
      HttpResponse.json({ id: "3", name: "Демо Директоров", can_manage: canManage }),
    ),
  );
}

describe("Подписать пока некому из-за замещения (SIGN-DEPUTY-2)", () => {
  it("с правом: причина и ссылки туда, где это исправляют", async () => {
    signerCard(true);
    show(<SigningBlockNote block={BLOCK} />, "7", { "eds.signing.manage": "full", admin: "full" });

    const note = screen.getByTestId("signing-block");
    expect(note).toHaveTextContent("Подписать пока некому");
    expect(note).toHaveTextContent("у заместителя Демо Заместителев нет права подписи");
    expect(
      screen.getByRole("link", { name: "Выдать право подписи заместителю Демо Заместителев" }),
    ).toHaveAttribute("href", "/admin/signing");
    expect(
      await screen.findByRole("link", { name: "Снять замещение: Демо Директоров" }),
    ).toHaveAttribute("href", "/admin/org/3");
  });

  it("администратору, которому CRM не даёт править подписанта, ссылки на его карточку нет", async () => {
    signerCard(false);
    show(<SigningBlockNote block={BLOCK} />, "7", { admin: "full" });

    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(screen.getByTestId("signing-block")).toHaveTextContent(
      "Снять замещение может Демо Директоров в «Профиле».",
    );
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("без права: тех, кто может, называет по именам и никуда не ведёт", () => {
    show(<SigningBlockNote block={BLOCK} />, "7", {});

    const note = screen.getByTestId("signing-block");
    expect(note).toHaveTextContent("Выдать заместителю право подписи может: Демо Хранителев");
    expect(note).toHaveTextContent("Снять замещение может Демо Директоров");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("самому подписанту: «вы», и путь к своему замещению", () => {
    show(<SigningBlockNote block={BLOCK} />, "3", {});

    expect(screen.getByTestId("signing-block")).toHaveTextContent(
      "Вы замещены по 31.12.2026 и подписать не можете, а у вашего заместителя",
    );
    expect(screen.getByRole("link", { name: "Снять своё замещение" })).toHaveAttribute(
      "href",
      "/me?part=deputy",
    );
  });

  it("мешает лимит: сумму не называет, предлагает поднять, а не выдать право", () => {
    const block: SigningBlock = {
      ...BLOCK,
      cause: "limit",
    };
    show(<SigningBlockNote block={block} />, "7", { "eds.signing.manage": "full" });

    expect(screen.getByTestId("signing-block")).toHaveTextContent("меньше суммы документа");
    expect(screen.getByRole("link", { name: /Поднять лимит права подписи/ })).toBeInTheDocument();
  });

  it.each([
    ["deputy_absent", "тоже отсутствует", "одно из двух замещений"],
    ["deputy_disabled", "отключена", "Выбрать другого заместителя может Демо Директоров"],
    ["assigned", "Шаг назначен лично", "откажет в подписи"],
  ] as const)("причина %s — свой совет, выдавать нечего", (cause, why, advice) => {
    show(<SigningBlockNote block={{ ...BLOCK, cause }} />, "7", { "eds.signing.manage": "full" });

    expect(screen.getByTestId("signing-block")).toHaveTextContent(why);
    expect(screen.getByTestId("signing-block")).toHaveTextContent(advice);
    expect(screen.queryByRole("link", { name: /Выдать право/ })).not.toBeInTheDocument();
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
      "подписать не сможет ни Демо Директоров, ни Демо Заместителев",
    );
    expect(screen.getByTestId("replacement-gap")).toHaveTextContent("может: Демо Хранителев");
    expect(asked[0]).toContain("date_from=2027-01-10&date_to=2027-01-20");
  });
});
