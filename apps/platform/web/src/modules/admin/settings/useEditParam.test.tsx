import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, useLocation } from "react-router";
import { describe, expect, it } from "vitest";

import { useEditParam } from "./useEditParam";

const ROWS = [{ id: "a" }, { id: "b" }];

function setup(entry: string) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <MemoryRouter initialEntries={["/admin/charges", entry]} initialIndex={1}>
      {children}
    </MemoryRouter>
  );
  return renderHook(
    () => {
      const [editing, setEditing] = useEditParam(ROWS);
      return { editing, setEditing, search: useLocation().search };
    },
    { wrapper },
  );
}

describe("useEditParam: редактор шаблона живёт в адресе", () => {
  it("?edit=<id> открывает строку, ?edit=new — новую, чужой id — ничего", () => {
    expect(setup("/admin/charges?edit=b").result.current.editing).toEqual({ id: "b" });
    expect(setup("/admin/charges?edit=new").result.current.editing).toBe("new");
    expect(setup("/admin/charges?edit=zzz").result.current.editing).toBeNull();
  });

  it("открытие — новый шаг истории, закрытие убирает параметр", () => {
    const view = setup("/admin/charges");
    act(() => {
      view.result.current.setEditing({ id: "a" });
    });
    expect(view.result.current.search).toBe("?edit=a");
    act(() => {
      view.result.current.setEditing(null);
    });
    expect(view.result.current.search).toBe("");
  });

  it("?template=<id> из каталога превращается в ?edit=<id>", () => {
    const view = setup("/admin/charges?template=a");
    expect(view.result.current.search).toBe("?edit=a");
    expect(view.result.current.editing).toEqual({ id: "a" });
  });
});
