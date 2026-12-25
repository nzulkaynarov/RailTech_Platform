import { describe, expect, it } from "vitest";

import { awaitingNames } from "./awaitingNames";

const who = [{ name: "Демо Подписантов", position: "Директор" }, { name: "Демо Юристов" }];

describe("CONTRACT-SIGN-1: кого называет строка «Ждём»", () => {
  it.each(["visas", "sign", "sign_ours"])("%s: только имя", (step) => {
    expect(awaitingNames(step, who)).toEqual(["Демо Подписантов", "Демо Юристов"]);
  });

  it("другой шаг: имя с должностью", () => {
    expect(awaitingNames("request_signing", who)).toEqual([
      "Демо Подписантов (Директор)",
      "Демо Юристов",
    ]);
  });
});
