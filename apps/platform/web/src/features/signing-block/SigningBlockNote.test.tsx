import { screen } from "@testing-library/react";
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
  deputy_authorized: false,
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

describe("Подпись стоит из-за замещения (SIGN-DEPUTY-2)", () => {
  it("с правом: причина и ссылки туда, где это исправляют", () => {
    show(<SigningBlockNote block={BLOCK} />, "7", { "eds.signing.manage": "full", admin: "full" });

    const note = screen.getByTestId("signing-block");
    expect(note).toHaveTextContent("Демо Директоров отсутствует по");
    expect(note).toHaveTextContent("у заместителя Демо Заместителев нет права подписи");
    expect(
      screen.getByRole("link", { name: "Выдать право подписи: Демо Заместителев" }),
    ).toHaveAttribute("href", "/admin/signing");
    expect(screen.getByRole("link", { name: "Снять замещение: Демо Директоров" })).toHaveAttribute(
      "href",
      "/admin/org/3",
    );
  });

  it("без права: тех, кто может, называет по именам и никуда не ведёт", () => {
    show(<SigningBlockNote block={BLOCK} />, "7", {});

    const note = screen.getByTestId("signing-block");
    expect(note).toHaveTextContent("Выдать заместителю право подписи может: Демо Хранителев");
    expect(note).toHaveTextContent("Или снять замещение может: Демо Директоров");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("самому подписанту: «вы», и путь к своему замещению", () => {
    show(<SigningBlockNote block={BLOCK} />, "3", {});

    expect(screen.getByTestId("signing-block")).toHaveTextContent("вы подписать не можете");
    expect(screen.getByRole("link", { name: "Снять своё замещение" })).toHaveAttribute(
      "href",
      "/me?part=deputy",
    );
  });

  it("заместитель с правом: выдавать нечего, шаг назначен лично", () => {
    show(<SigningBlockNote block={{ ...BLOCK, deputy_authorized: true }} />, "7", {
      "eds.signing.manage": "full",
    });

    expect(screen.getByTestId("signing-block")).toHaveTextContent("Шаг назначен лично");
    expect(screen.getByTestId("signing-block")).toHaveTextContent("отправьте на подпись снова");
    expect(screen.queryByRole("link", { name: /Выдать право/ })).not.toBeInTheDocument();
  });

  it("при сохранении замещения предупреждает, но не запрещает", async () => {
    server.use(
      http.get("*/eds/signing/replacement-gap", () =>
        HttpResponse.json({ gap: true, grant_by: BLOCK.grant_by }),
      ),
    );
    show(
      <ReplacementGapNote
        holder={{ id: "3", name: "Демо Директоров" }}
        deputy={{ id: "4", name: "Демо Заместителев" }}
      />,
      "7",
      {},
    );

    expect(await screen.findByTestId("replacement-gap")).toHaveTextContent(
      "подписать не сможет ни Демо Директоров, ни Демо Заместителев",
    );
    expect(screen.getByTestId("replacement-gap")).toHaveTextContent("может: Демо Хранителев");
  });
});
