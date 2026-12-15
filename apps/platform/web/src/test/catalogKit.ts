import { screen, waitFor } from "@testing-library/react";
import { beforeEach } from "vitest";

import { resetDocumentKinds } from "../mocks/documentKinds";
import { resetCompanyMock } from "../mocks/fixtures/company";
import { resetErpCatalog } from "../mocks/fixtures/erpCatalog";
import { resetPartnerApplications } from "../mocks/erpPartnerApplications";
import { resetSupplierAccess } from "../mocks/erpSupplierAccess";
import { resetRoles } from "../mocks/fixtures/roles";
import { setupBotTests } from "./botKit";

export { renderAt, signIn } from "./botKit";

/** Оснастка тестов «Расчёт · Номенклатура и партнёры» и «Техдокументация»: чистые моки каталога, компании и ролей. */
export function setupCatalogTests(width = 1440): void {
  setupBotTests(width);
  beforeEach(() => {
    resetErpCatalog();
    resetDocumentKinds();
    resetPartnerApplications();
    resetSupplierAccess();
    resetCompanyMock();
    resetRoles();
  });
}

/**
 * Окно (`Modal`) по заголовку. В тестах antd даёт всем окнам один `aria-labelledby="test-id"`, поэтому, пока открыта
 * панель (`Drawer`), имя диалога по роли у окна над ней определяется неверно — ищем по заголовку окна.
 */
export async function findModal(title: string | RegExp): Promise<HTMLElement> {
  return waitFor(() => {
    const matches = (text: string) =>
      typeof title === "string" ? text === title : title.test(text);
    // Окно по центру (до 3 полей) или форма `FormSheet`: выезжающая поверх карточки либо в боковом окне каркаса
    const hit =
      Array.from(document.querySelectorAll<HTMLElement>(".ant-modal")).find((modal) =>
        matches(modal.querySelector(".ant-modal-title")?.textContent ?? ""),
      ) ??
      Array.from(document.querySelectorAll<HTMLElement>(".pf-fdrawer")).find((drawer) =>
        matches(drawer.querySelector(".ant-drawer-title")?.textContent ?? ""),
      ) ??
      Array.from(document.querySelectorAll<HTMLElement>(".pf-fsheet")).find((sheet) =>
        matches(sheet.querySelector(".pf-fp-title")?.textContent ?? ""),
      );
    if (!hit) throw new Error(`нет окна «${String(title)}»`);
    return hit;
  });
}

export async function modalClosed(title: string | RegExp): Promise<void> {
  await waitFor(() => {
    const open = Array.from(document.querySelectorAll<HTMLElement>(".ant-modal")).some((modal) => {
      const text = modal.querySelector(".ant-modal-title")?.textContent ?? "";
      return typeof title === "string" ? text === title : title.test(text);
    });
    if (open) throw new Error(`окно «${String(title)}» ещё открыто`);
  });
}

/** Карточка партнёра в боковом окне «Контакты · Контрагенты». */
export async function findPartnerCard(name: string): Promise<HTMLElement> {
  const heading = await screen.findByRole("heading", { level: 3, name });
  return heading.closest("#pf-context-panel") as HTMLElement;
}

export function partnerPath(id: string): string {
  return `/crm/clients?partner=${id}&panel=open&tab=card`;
}
