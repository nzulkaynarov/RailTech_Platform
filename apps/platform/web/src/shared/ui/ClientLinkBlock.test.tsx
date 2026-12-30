import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderUi } from "../../test/renderUi";
import { ClientLinkBlock } from "./ClientLinkBlock";

const block = (props: Partial<Parameters<typeof ClientLinkBlock>[0]>) =>
  renderUi(
    <ClientLinkBlock
      kind="contract"
      state="active"
      expiresAt={null}
      rows={[]}
      canRevoke
      onRevoke={() => Promise.resolve()}
      {...props}
    />,
  );

const PROMISE = "даст новую ссылку";

describe("revoking a client link promises a new one only where it can be sent", () => {
  it("a signed contract: no sending on the screen — the window says there will be no new link", async () => {
    block({});
    fireEvent.click(screen.getByRole("button", { name: "Отозвать ссылку" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).not.toHaveTextContent(PROMISE);
    expect(dialog).toHaveTextContent("Новую ссылку отправить будет нельзя");
  });

  it("revoked: the line does not promise either", () => {
    block({ state: "revoked", canRevoke: false });
    expect(screen.getByText(/этом этапе документ повторно не отправляется/)).toBeVisible();
  });

  it.each([[{ onResend: () => undefined }], [{ resendInRow: true }], [{ reissueLater: true }]])(
    "with a way to send (%o) the usual promise stays",
    async (props) => {
      block(props);
      fireEvent.click(screen.getByRole("button", { name: "Отозвать ссылку" }));
      const dialog = await screen.findByRole("dialog");
      expect(dialog).toHaveTextContent(PROMISE);
      expect(dialog).not.toHaveTextContent("отправить будет нельзя");
    },
  );
});
