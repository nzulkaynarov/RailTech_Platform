import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { AuthContext } from "../../app/auth/useAuth";
import type { Me } from "../../shared/api/generated/model";
import { useHolders } from "./holders";

const me = (over: Partial<Me>) =>
  ({ resources: { "eds.projects": "full" }, ...over }) as unknown as Me;

/** CLAIM-LATE-2: запросы, которые хук всё-таки отправляет (сервер отвечает 403 владельцу и держателю раздела). */
function asked(user: Me, resource: string): number {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <AuthContext.Provider value={{ me: user, mustChangePassword: false }}>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </AuthContext.Provider>
  );
  renderHook(() => useHolders(resource, "full", true), { wrapper });
  const count = client.getQueryCache().getAll().length;
  client.clear();
  return count;
}

describe("useHolders", () => {
  it("владелец платформы и держатель раздела список держателей не спрашивают", () => {
    expect(asked(me({ is_owner: true }), "eds.payments")).toBe(0);
    expect(asked(me({}), "eds.projects")).toBe(0);
  });

  it("тот, кому раздела не хватает, спрашивает", () => {
    expect(asked(me({}), "eds.payments")).toBe(1);
  });
});
