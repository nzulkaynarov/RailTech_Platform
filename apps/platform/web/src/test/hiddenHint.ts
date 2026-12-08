import { act, screen } from "@testing-library/react";
import { expect } from "vitest";

import { patchProfile } from "../mocks/profileStore";
import { server } from "./server";

/** Подсказка под пустым списком, из которого уходят тестовые компании (`common:testHidden.hint`). */
export const HINT = /Тестовые компании скрыты, их включают в профиле\./;

/** Переключатель «Показывать тестовые» у демо-директора; вызывать до входа и отрисовки. */
export function setShowTest(showTest: boolean): void {
  patchProfile("u-demo-director", { showTest });
}

/** Ответ профиля пришёл: пока его нет, «подсказки нет» ничего не доказывает. Вызывать до отрисовки. */
export function profileLoaded(): Promise<void> {
  return new Promise((resolve) => {
    const on = ({ request }: { request: Request }) => {
      if (new URL(request.url).pathname.endsWith("/me/profile")) {
        server.events.removeListener("response:mocked", on);
        resolve();
      }
    };
    server.events.on("response:mocked", on);
  });
}

/**
 * Проверка подсказки на уже отрисованном пустом списке: она есть (`expected`) или её нет, причём профиль к этому
 * моменту загружен и переключатель выключен/включён так, как задано.
 */
export async function expectHint(expected: boolean, profile: Promise<void>): Promise<void> {
  if (expected) {
    expect(await screen.findByText(HINT)).toBeVisible();
    return;
  }
  await profile;
  // дать ответу профиля дойти до подписчиков: подсказка — вывод из его данных
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
  expect(screen.queryByText(HINT)).toBeNull();
}
