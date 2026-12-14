import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";

setupCalcTests();

const IN_WORK = "ЗВ-2026-097";
const AT_DIRECTOR = "ЗВ-2026-101";
const path = (number: string) => `/erp/calc/${encodeURIComponent(number)}?parse=1`;

async function heading(number: string) {
  expect(
    await screen.findByRole("heading", { level: 1, name: `Расчёт по заявке ${number}` }),
  ).toBeVisible();
}

describe("«Создать · Расчёт»: разбор заявки (Б-6)", () => {
  it("расчёт в работе: `?parse=1` открывает «Разбор заявки»", async () => {
    signIn("universal@demo.example");
    renderAt(path(IN_WORK));
    await heading(IN_WORK);
    expect(await screen.findByRole("dialog", { name: "Разбор заявки" })).toBeVisible();
  });

  it("КП у директора: разбор не открывается — строки не правятся", async () => {
    signIn("universal@demo.example");
    renderAt(path(AT_DIRECTOR));
    await heading(AT_DIRECTOR);
    expect(screen.queryByRole("dialog", { name: "Разбор заявки" })).toBeNull();
  });
});

describe("«Создать · Расчёт»: список заявок (Б-6)", () => {
  it("стрелка строки ведёт в расчёт с разбором, как и номер", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/requests?new=calc");
    const arrow = await screen.findByRole("link", { name: `Открыть расчёт по заявке ${IN_WORK}` });
    expect(arrow).toHaveAttribute("href", `/erp/calc/${encodeURIComponent(IN_WORK)}?parse=1`);
  });

  it("«Все заявки в расчёте» при пустом «Мои» не теряет путь «Создать · Расчёт»", async () => {
    signIn("accountant@demo.example");
    renderAt("/erp/requests?mine=1&new=calc");
    const all = await screen.findByRole("link", { name: "Все заявки в расчёте" });
    expect(all).toHaveAttribute("href", "/erp/requests?new=calc");
    await waitFor(() => {
      expect(within(document.body).getByText(/Выберите заявку/)).toBeVisible();
    });
  });
});

describe("«Разобрать заявку»: файл, который архив «Импорт» не принимает", () => {
  async function upload(name: string) {
    signIn("all@demo.example");
    renderAt(path(IN_WORK));
    const dialog = await screen.findByRole("dialog", { name: "Разбор заявки" });
    const input = dialog.querySelector<HTMLInputElement>('input[type="file"]');
    expect(input).not.toBeNull();
    fireEvent.change(input as HTMLInputElement, {
      target: { files: [new File(["a;1"], name, { type: "text/plain" })] },
    });
    return dialog;
  }

  it(".txt — строки разбираются, а словами сказано, какие файлы идут в архив", async () => {
    const dialog = await upload("заявка.txt");
    expect(
      await within(dialog).findByText(/не записан: туда принимаются файлы \.docx/),
    ).toBeVisible();
  });

  it(".xlsx — сообщения нет, номер импорта виден текстом", async () => {
    const dialog = await upload("заявка.xlsx");
    expect(await within(dialog).findByTestId("legacy-import")).toBeVisible();
    expect(within(dialog).queryByText(/не записан/)).toBeNull();
  });
});

describe("«Разобрать заявку»: файл, уже приложенный к заявке", () => {
  const spy = () => {
    const calls: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST") calls.push(new URL(request.url).pathname);
    });
    return calls;
  };

  async function open(number = IN_WORK) {
    signIn("all@demo.example");
    renderAt(path(number));
    return await screen.findByRole("dialog", { name: "Разбор заявки" });
  }

  it("файл заявки показан сверху, единственный подходящий выбран сразу и уходит в разбор по номеру", async () => {
    const calls = spy();
    const dialog = await open();
    const list = within(dialog).getByRole("list", { name: "Файлы заявки" });
    expect(within(list).getByText(/spec\.pdf/)).toBeVisible();
    const button = within(list).getByRole("button", { name: "Разобрать файл spec.pdf" });
    expect(button).toHaveClass("ant-btn-primary");
    fireEvent.click(button);
    await waitFor(() => {
      expect(calls.some((url) => url.endsWith("/parse-request-file/7"))).toBe(true);
    });
    expect(calls.some((url) => url.endsWith("/parse-file"))).toBe(false);
    expect(await within(dialog).findByText(/в архив «Импорт» не записывается/)).toBeVisible();
  });

  it("пока разбор идёт, повторное нажатие не шлёт второй запрос", async () => {
    let queued = 0;
    server.use(
      http.post("*/api/v1/erp/calc/:number/parse-request-file/:fileId", () => {
        queued += 1;
        return HttpResponse.json({ job_id: "job-hold" }, { status: 202 });
      }),
    );
    const dialog = await open();
    const button = within(dialog).getByRole("button", { name: "Разобрать файл spec.pdf" });
    fireEvent.click(button);
    await waitFor(() => {
      expect(button).toBeDisabled();
    });
    fireEvent.click(button);
    expect(queued).toBe(1);
  });

  it("загрузка нового файла по-прежнему работает и идёт на parse-file", async () => {
    const calls = spy();
    const dialog = await open();
    const input = dialog.querySelector<HTMLInputElement>('input[type="file"]');
    expect(input).not.toBeNull();
    fireEvent.change(input as HTMLInputElement, {
      target: { files: [new File(["PK"], "новая.xlsx")] },
    });
    await waitFor(() => {
      expect(calls.some((url) => url.endsWith("/parse-file"))).toBe(true);
    });
  });

  it("в заявке файла нет — списка нет, остаются загрузка и текст", async () => {
    window.localStorage.setItem("rt-pf-mock-no-resolution", "1"); // файл заявки ещё не подгружен
    const dialog = await open();
    window.localStorage.removeItem("rt-pf-mock-no-resolution");
    expect(within(dialog).queryByRole("list", { name: "Файлы заявки" })).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Загрузить файл заявки" })).toBeVisible();
  });
});

describe("«Разобрать заявку»: одно окно — один импорт в архиве", () => {
  const cancelled: string[] = [];
  const watch = () => {
    cancelled.length = 0;
    server.events.removeAllListeners();
    server.events.on("request:start", ({ request }) => {
      const hit = /\/eds\/imports\/([0-9a-f-]{36})\/cancel$/.exec(new URL(request.url).pathname);
      if (request.method === "POST" && hit?.[1]) cancelled.push(hit[1]);
    });
  };
  const text = (dialog: HTMLElement, value: string) => {
    fireEvent.change(within(dialog).getByLabelText("Текст для разбора"), { target: { value } });
    fireEvent.click(within(dialog).getByRole("button", { name: /^Разобрать$/ }));
  };

  async function open() {
    signIn("all@demo.example");
    renderAt(path(IN_WORK));
    return { dialog: await screen.findByRole("dialog", { name: "Разбор заявки" }) };
  }

  it("повторный разбор закрывает прежний импорт окна, новый номер не копится", async () => {
    watch();
    const { dialog } = await open();
    text(dialog, "Насос 2 шт");
    const first = await within(dialog).findByTestId("legacy-import");
    expect(within(first).queryByRole("link")).toBeNull(); // номер — текст: ссылка увела бы из окна
    text(dialog, "Задвижка 3 шт");
    await waitFor(() => {
      expect(cancelled).toHaveLength(1);
    });
    expect(cancelled[0]).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("окно закрыто без «Добавить выбранные» — импорт не остаётся «Ждёт проверки»", async () => {
    watch();
    const { dialog } = await open();
    text(dialog, "Насос 2 шт");
    await within(dialog).findByTestId("legacy-import");
    cleanup();
    await waitFor(() => {
      expect(cancelled).toHaveLength(1);
    });
  });

  it("после «Добавить выбранные» импорт не отменяется: по нему создано", async () => {
    watch();
    const { dialog } = await open();
    text(dialog, "Насос 2 шт");
    await within(dialog).findByTestId("legacy-import");
    fireEvent.click(await within(dialog).findByRole("button", { name: /Добавить выбранные/ }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Разбор заявки" })).toBeNull();
    });
    cleanup();
    expect(cancelled).toHaveLength(0);
  });
});
