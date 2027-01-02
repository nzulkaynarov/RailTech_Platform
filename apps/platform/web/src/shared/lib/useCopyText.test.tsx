import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { BackupCodes } from "../../features/profile/BackupCodes";
import { renderUi } from "../../test/renderUi";
import { copyText } from "./clipboard";
import { useCopyText } from "./useCopyText";

const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");

function stubClipboard(writeText: (text: string) => Promise<void>) {
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
}

const refused = () => {
  stubClipboard(vi.fn().mockRejectedValue(new Error("denied")));
};

afterEach(() => {
  if (original) Object.defineProperty(navigator, "clipboard", original);
  else Reflect.deleteProperty(navigator, "clipboard");
  window.getSelection()?.removeAllRanges();
});

function OffScreen() {
  const copy = useCopyText();
  return (
    <button type="button" onClick={() => void copy("https://example.org/bot-link")}>
      copy
    </button>
  );
}

describe("copyText", () => {
  it("отказ: false и выделенный источник — поле и элемент", async () => {
    refused();
    const select = vi.fn();
    expect(await copyText("abc", { select })).toBe(false);
    expect(select).toHaveBeenCalled();

    const node = document.body.appendChild(document.createElement("p"));
    node.textContent = "on screen";
    expect(await copyText("on screen", node)).toBe(false);
    expect(window.getSelection()?.toString()).toBe("on screen");
    node.remove();
  });

  it("успех: true и ничего не выделяет", async () => {
    stubClipboard(vi.fn().mockResolvedValue(undefined));
    const select = vi.fn();
    expect(await copyText("abc", { select })).toBe(true);
    expect(select).not.toHaveBeenCalled();
  });
});

describe("useCopyText", () => {
  it("отказ без текста на экране: окно с выделенным текстом", async () => {
    refused();
    renderUi(<OffScreen />);
    fireEvent.click(screen.getByRole("button", { name: "copy" }));
    const field = await screen.findByRole<HTMLTextAreaElement>("textbox", {
      name: "Текст для копирования",
    });
    expect(field).toHaveValue("https://example.org/bot-link");
    // Ctrl+C right after the window opened must copy the whole text
    await waitFor(() => {
      expect(field).toHaveFocus();
    });
    expect(field.selectionStart).toBe(0);
    expect(field.selectionEnd).toBe(field.value.length);
    expect(screen.getAllByText(/Не удалось скопировать/)[0]).toBeInTheDocument();
  });

  it("резервные коды: отказ не выдаётся за копию — коды выделены, «скопированы» нет", async () => {
    refused();
    renderUi(<BackupCodes codes={["aaaa-1111", "bbbb-2222"]} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Копировать" }));
    expect(
      await screen.findByText("Не удалось скопировать — выделите и скопируйте вручную"),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(window.getSelection()?.toString()).toContain("bbbb-2222");
    });
    expect(screen.queryByText("Коды скопированы")).toBeNull();
  });
});
