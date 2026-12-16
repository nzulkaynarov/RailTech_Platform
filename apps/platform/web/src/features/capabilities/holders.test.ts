import { beforeEach, describe, expect, it } from "vitest";

import i18n from "../../shared/i18n";
import { holderNames, holdersSentence } from "./holders";

// ACCESS-HINT: фраза отказа называет тех, кто может это сделать: до трёх имён, потом «и ещё N»; никого — честно; нет списка — null.
const people = (n: number) =>
  Array.from({ length: n }, (_, i) => ({
    id: String(i + 1),
    name: `Человек ${String(i + 1)}`,
    initials: "Ч",
  }));
const t = i18n.t.bind(i18n);

beforeEach(async () => {
  await i18n.changeLanguage("ru");
});

describe("Кто может: фраза отказа", () => {
  it("до трёх имён — все, больше — три и «и ещё N»", () => {
    expect(holderNames(t, people(1))).toBe("Человек 1");
    expect(holderNames(t, people(3))).toBe("Человек 1, Человек 2, Человек 3");
    expect(holderNames(t, people(5))).toBe("Человек 1, Человек 2, Человек 3 и ещё 2");
  });

  it("список есть — «Это могут: …»; пустой — «никто», и куда идти администратору; нет списка — null", () => {
    expect(holdersSentence(t, { known: true, items: people(2) })).toBe(
      "Это могут: Человек 1, Человек 2.",
    );
    expect(holdersSentence(t, { known: true, items: [] })).toMatch(
      /^Сейчас этого не может никто\..*«Настройки · Сотрудники»/,
    );
    // не прочиталось — это «не известно», а не «никого нет»: экран говорит прежними словами
    expect(holdersSentence(t, { known: false, items: [] })).toBeNull();
    expect(holdersSentence(t, undefined)).toBeNull();
  });

  it("на английском и узбекском фраза не остаётся русской", async () => {
    await i18n.changeLanguage("en");
    expect(holdersSentence(t, { known: true, items: people(4) })).toBe(
      "Who can do this: Человек 1, Человек 2, Человек 3 and 1 more.",
    );
    await i18n.changeLanguage("uz");
    expect(holdersSentence(t, { known: true, items: people(4) })).toMatch(
      /^Buni qila oladiganlar: .* va yana 1 kişi\.$/,
    );
  });
});
