import { beforeEach } from "vitest";

import { resetEds } from "../mocks/fixtures/edsDocuments";
import { readRoles, resetRoles, writeRoles } from "../mocks/fixtures/roles";
import { setupBotTests } from "./botKit";

export { panelEl, renderAt, signIn } from "./botKit";

/** Оснастка тестов «EDS · Документы»: чистые моки документов и ролей, ширина 1440, русский язык, ни одного пропущенного ключа. */
export function setupEdsTests(width = 1440): void {
  setupBotTests(width);
  beforeEach(() => {
    resetEds();
    resetRoles();
  });
}

/**
 * Делопроизводителю — чтение снабжения (`erp.stock`): окно проверки импорта открывает снабжение, и «Открыть проверку» видна
 * только с этим правом. Роли сбрасывает `setupEdsTests` перед каждым тестом.
 */
export function grantRegistrarReview(): void {
  writeRoles(
    readRoles().map((role) =>
      role.code === "tpl:REGISTRAR"
        ? { ...role, access: { ...role.access, "erp.stock": "read" } }
        : role,
    ),
  );
}
