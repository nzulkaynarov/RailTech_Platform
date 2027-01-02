import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderUi } from "../../test/renderUi";
import { useFileDownload } from "./useFileDownload";

afterEach(() => {
  vi.unstubAllGlobals();
});

function Press() {
  const download = useFileDownload();
  return (
    <button
      type="button"
      onClick={() => {
        download("/api/file", "file.pdf");
      }}
    >
      get
    </button>
  );
}

const press = () => {
  renderUi(<Press />);
  fireEvent.click(screen.getByRole("button", { name: "get" }));
};

describe("useFileDownload: отказ не молчит", () => {
  it("отказ сервера — с причиной", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 403 })));
    press();
    expect(
      await screen.findByText("Файл не скачался. У вас нет такой возможности."),
    ).toBeInTheDocument();
  });

  it("причина неизвестна — что сделать", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 404 })));
    press();
    expect(await screen.findByText("Файл не скачался. Повторите ещё раз.")).toBeInTheDocument();
  });
});
