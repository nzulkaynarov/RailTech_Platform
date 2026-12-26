import { describe, expect, it } from "vitest";

import i18n from "../../shared/i18n";
import { grantorsSentence } from "./holders";

const PEOPLE = [{ id: "1", name: "Вера Владелец" }];

describe("кто выдаёт возможность", () => {
  const t = i18n.getFixedT("ru", "capabilities");
  const two = [...PEOPLE, { id: "2", name: "Олег Админов" }];
  it("другому называет людей", () => {
    expect(grantorsSentence(t, PEOPLE, { id: "2" }, "capabilities:denied.cantGrantors")).toBe(
      "Её выдают: Вера Владелец.",
    );
  });
  it("владельцу платформы говорит, где выдать себе", () => {
    expect(
      grantorsSentence(t, PEOPLE, { id: "1", is_owner: true }, "capabilities:denied.cantGrantors"),
    ).toBe("Вы можете выдать её себе: «Настройки · Сотрудники».");
  });
  it("выдающему не владельцу не обещает выдать себе: называет других", () => {
    expect(grantorsSentence(t, two, { id: "2" }, "capabilities:denied.cantGrantors")).toBe(
      "Её выдают: Вера Владелец.",
    );
    expect(grantorsSentence(t, PEOPLE, { id: "1" }, "capabilities:denied.cantGrantors")).toBeNull();
  });
});
