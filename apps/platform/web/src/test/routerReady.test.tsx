import { render, screen } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

/** Ленивый раздел, который грузится дольше срока проверки, — как холодный импорт раздела на нагруженной машине. */
const slow = (heading: string) => () =>
  new Promise<{ Component: () => React.JSX.Element }>((resolve) => {
    setTimeout(() => {
      resolve({ Component: () => <h1>{heading}</h1> });
    }, 300);
  });

describe("Ожидание ленивого раздела не входит в срок проверки", () => {
  it("первый экран и переход в другой раздел", async () => {
    const router = createMemoryRouter(
      [
        { path: "/a", lazy: slow("Первый") },
        { path: "/b", lazy: slow("Второй") },
      ],
      { initialEntries: ["/a"] },
    );
    render(<RouterProvider router={router} />);
    expect(await screen.findByRole("heading", { name: "Первый" }, { timeout: 50 })).toBeVisible();

    void router.navigate("/b");
    expect(await screen.findByRole("heading", { name: "Второй" }, { timeout: 50 })).toBeVisible();
  });
});
