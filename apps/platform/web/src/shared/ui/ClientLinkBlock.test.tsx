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
      newLinkPossible={false}
      onRevoke={() => Promise.resolve()}
      {...props}
    />,
  );

const PROMISE = "даст новую ссылку";

describe("revoking a client link promises a new one where the server says one can be issued", () => {
  it("a signed contract: the window says there will be no new link", async () => {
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

  it("a new link still possible: the usual promise, even with no send button before the revoke", async () => {
    block({ newLinkPossible: true });
    fireEvent.click(screen.getByRole("button", { name: "Отозвать ссылку" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(PROMISE);
    expect(dialog).not.toHaveTextContent("отправить будет нельзя");
  });
});
