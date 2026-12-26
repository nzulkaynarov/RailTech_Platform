import { describe, expect, it } from "vitest";

import i18n from "../../shared/i18n";
import { grantorsSentence } from "./holders";

const PEOPLE = [{ id: "1", name: "Вера Владелец" }];

describe("кто выдаёт возможность", () => {
  const t = i18n.getFixedT("ru", "capabilities");
  it("другому называет людей", () => {
    expect(grantorsSentence(t, PEOPLE, "2", "capabilities:denied.cantGrantors")).toBe(
      "Её выдают: Вера Владелец.",
    );
  });
  it("тому, кто выдаёт сам, не называет его самого, а говорит, где выдать", () => {
    expect(grantorsSentence(t, PEOPLE, "1", "capabilities:denied.cantGrantors")).toBe(
      "Вы можете выдать её себе: «Настройки · Сотрудники».",
    );
  });
});
