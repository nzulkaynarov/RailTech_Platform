import { describe, expect, it } from "vitest";

import i18n from "../../../shared/i18n";
import { ApiError, toApiError } from "../../../shared/api/errors";
import { catalogErrorText } from "./errors";

const tooMany = (seconds?: number) =>
  new ApiError(429, "TOO_MANY_REQUESTS", "x", "bff", seconds ? { retry_after: seconds } : {});

describe("catalogErrorText: 429", () => {
  it("время повтора из Retry-After на ru, en и uz (минуты и часы)", async () => {
    const cases: [string, number, string][] = [
      ["ru", 60, "Лимит исчерпан. Повторите через 1\u00a0минуту."],
      ["ru", 1500, "Лимит исчерпан. Повторите через 25\u00a0минут."],
      ["ru", 7200, "Лимит исчерпан. Повторите через 2\u00a0часа."],
      ["en", 1500, "Limit reached. Try again in 25\u00a0minutes."],
      ["en", 3600, "Limit reached. Try again in 60\u00a0minutes."],
      ["uz", 1500, "Limit tugadi. 25\u00a0daqiqadan keyin qayta urinib köring."],
    ];
    for (const [lng, seconds, text] of cases) {
      await i18n.changeLanguage(lng);
      expect(catalogErrorText(i18n.getFixedT(lng), tooMany(seconds))).toBe(text);
    }
    await i18n.changeLanguage("ru");
    expect(catalogErrorText(i18n.t, tooMany())).toBe("Лимит исчерпан. Повторите позже.");
  });

  it("toApiError кладёт заголовок Retry-After в details только для 429", () => {
    expect(toApiError(429, { code: "TOO_MANY_REQUESTS", message: "m" }, "90").details).toEqual({
      retry_after: 90,
    });
    expect(toApiError(500, undefined, "90").details).toEqual({});
  });
});

describe("catalogErrorText: 413", () => {
  it("отказ прокси без тела называет причину, а не «не получилось»", async () => {
    await i18n.changeLanguage("ru");
    const bare = new ApiError(413, "HTTP_413", "x", "bff", {});
    expect(catalogErrorText(i18n.t, bare)).toBe(
      "Файл или запрос слишком большой: выберите файл поменьше.",
    );
  });
});

describe("catalogErrorText: компания уже в Кабинете (SEC-ERP-1)", () => {
  const refusal = (people: { name: string }[]) =>
    toApiError(422, {
      code: "VALIDATION_FAILED",
      message: "m",
      source: "erp",
      details: { reason: "company_has_cabinet" },
      who_can: people,
    });

  it("называет, кто в компании даёт доступ; без имени — без двоеточия", async () => {
    await i18n.changeLanguage("ru");
    const head = "Компания уже работает в Кабинете — доступ заявителю дают в самой компании";
    expect(catalogErrorText(i18n.t, refusal([{ name: "Анна Админова" }]))).toBe(
      `${head}: Анна Админова`,
    );
    expect(catalogErrorText(i18n.t, refusal([]))).toBe(`${head}.`);
  });

  it("когда дать доступ в компании некому, называет карточку компании", async () => {
    await i18n.changeLanguage("ru");
    const error = toApiError(422, {
      code: "VALIDATION_FAILED",
      message: "m",
      source: "erp",
      details: { reason: "company_access_by_card" },
    });
    expect(catalogErrorText(i18n.t, error)).toBe(
      "В этой компании некому дать доступ из Кабинета — человека добавляет наш сотрудник в карточке компании.",
    );
  });
});
