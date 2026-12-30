import { HttpResponse, http, passthrough } from "msw";

import {
  getGetHealthMockHandler,
  getRailTechPlatformBFFAPICRMERPMock,
} from "../shared/api/generated/platform-bff.msw";
import type {
  ChangePasswordIn,
  LoginIn,
  Me,
  MeUpdate,
  EnrollIn,
  SecondFactorLoginIn,
} from "../shared/api/generated/model";
import {
  acceptEnrollment,
  acceptSecondFactor,
  challengeOf,
  enrollChallengeOf,
  needsEnrollment,
  needsSecondFactor,
  secondFactorHandlers,
} from "./secondFactor";
import { readLimits } from "./fixtures/limits";
import { aboutHandlers } from "./aboutHandlers";
import { adminAuditHandlers } from "./adminAudit";
import { adminBusHandlers } from "./adminBus";
import { adminIntegrationsHandlers } from "./adminIntegrations";
import { adminCompanyHandlers } from "./adminCompany";
import { adminRolesHandlers } from "./adminRoles";
import { botKbHandlers } from "./botKb";
import { calendarLinkHandlers } from "./calendarLink";
import { companyArticlesHandlers } from "./companyArticlesHandlers";
import { legalHandlers } from "./legalHandlers";
import { callNoteHandlers, crmLeadsHandlers } from "./crmLeads";
import { crmCounterpartiesHandlers } from "./crmCounterparties";
import { crmLeadActionsHandlers } from "./crmLeadActions";
import { telegramGroupsHandlers } from "./telegramGroups";
import { crmMessagesHandlers } from "./crmMessages";
import { maintenanceHandlers } from "./maintenance";
import { edsApprovalsHandlers } from "./edsApprovals";
import { edsProjectsHandlers } from "./edsProjects";
import { erpCatalogHandlers } from "./erpCatalog";
import { edsBankChangesHandlers } from "./edsBankChanges";
import { erpPartnerApplicationsHandlers } from "./erpPartnerApplications";
import { erpSupplierAccessHandlers } from "./erpSupplierAccess";
import { counterpartyHandlers } from "./counterparties";
import { counterpartyPickHandlers } from "./counterpartyPick";
import { peopleContactsHandlers } from "./peopleContacts";
import { edsPaymentsHandlers } from "./edsPayments";
import { edsInstructionsHandlers } from "./edsInstructions";
import { banksHandlers } from "./banks";
import { catalogFilesHandlers } from "./catalogFiles";
import { staffPositionHandlers } from "./staffPositions";
import { documentKindHandlers } from "./documentKindsDictionary";
import { dictionariesHandlers } from "./dictionaries";
import { erpDictionaryHandlers } from "./erpDictionaries";
import { edsLettersHandlers } from "./edsLetters";
import { letterIntakeHandlers } from "./letterIntake";
import { edsTemplatesHandlers } from "./edsTemplates";
import { resolutionTemplatesHandlers } from "./resolutionTemplates";
import { sentMailHandlers } from "./sentMail";
import { contractTemplatesHandlers } from "./contractTemplates";
import { templateCatalogHandlers } from "./templateCatalog";
import { signingHandlers } from "./signing";
import { edsImportsHandlers } from "./edsImports";
import { erpImportReviewHandlers } from "./erpImportReview";
import { unownedHandlers } from "./unowned";
import { zonesHandlers } from "./zones";
import { capabilitiesHandlers } from "./capabilities";
import { edsSigningHandlers } from "./edsSigning";
import { erpCalcHandlers } from "./erpCalc";
import { erpStockHandlers } from "./erpStock";
import { adminUsersHandlers } from "./adminUsers";
import { edsDocumentsHandlers } from "./edsDocuments";
import { eventStreamHandlers } from "./eventStream";
import { isEmployeeDisabled } from "./fixtures/employees";
import { feedHandlers } from "./feedHandlers";
import { profileHandlers } from "./profileHandlers";
import { setupHandlers } from "./setupHandlers";
import { inboundMailHandlers } from "./inboundMail";
import { mailSignatureHandlers } from "./mailSignature";
import { mailTypesHandlers } from "./mailTypes";
import { ticketsHandlers } from "./ticketsHandlers";
import {
  DEMO_WRONG_CURRENT_PASSWORD,
  DEMO_WRONG_PASSWORD,
  findUser,
  findUserById,
  forgetTemporaryPassword,
  temporaryPasswordOf,
  updateExtraUser,
} from "./fixtures/users";
import {
  buildMe,
  buildSession,
  endSession,
  readSession,
  startSession,
  updateSession,
} from "./mockSession";
import { DEMO_LOCKED_CODE, DEMO_LOCKED_PASSWORD, lockedAnswer } from "./locked";

function failure(
  status: number,
  code: string,
  message: string,
  source: "bff" | "crm" | "erp" = "bff",
) {
  return HttpResponse.json({ code, message, source }, { status });
}

const sessionExpired = () => failure(401, "SESSION_EXPIRED", "Сессия истекла");

/**
 * Моки API Платформы для `pnpm dev:mock`, e2e и тестов. Общий набор генерирует orval из контракта (случайные
 * данные faker); здесь поверх — сессия, роли-данные (ADR-0012: системные и шаблоны `platform-rbac.yaml`) и
 * детерминированные счётчики, чтобы скриншоты и e2e не плавали. Вход принимает любой непустой пароль, кроме
 * `wrong-password`; адреса `disabled@`, `norole@`, `busy@`, `down@` дают ошибки входа.
 */
export const handlers = [
  // Раньше всех, включая «калитку» ниже: `/maintenance.json` лежит вне `/api/v1/`.
  ...maintenanceHandlers,
  // Раньше `/eds/payments/:id`: иначе путь очереди поймал бы карточку счёта.
  ...edsBankChangesHandlers,
  // Сгенерированные orval обработчики слушают `*/queue`, `*/me`, `*/health`…: без этой «калитки» они перехватили бы и
  // переходы по страницам SPA (`/dashboard/queue`). API живёт только под `/api/v1/`, всё остальное — как есть.
  http.all("*", ({ request }) =>
    new URL(request.url).pathname.startsWith("/api/v1/") ? undefined : passthrough(),
  ),

  http.post("*/auth/login", async ({ request }) => {
    const body = (await request.json()) as LoginIn;
    if (body.password === DEMO_LOCKED_PASSWORD) return lockedAnswer();
    const user = findUser(body.email);
    // Сотруднику выдан временный пароль: войти можно только с ним (до смены пароля).
    const temporary = user ? temporaryPasswordOf(user.email) : undefined;
    if (
      !user ||
      body.password === DEMO_WRONG_PASSWORD ||
      (temporary && body.password !== temporary)
    ) {
      return failure(401, "INVALID_CREDENTIALS", "Неверная почта или пароль", "crm");
    }
    if (user.loginError) {
      return failure(
        user.loginError.status,
        user.loginError.code,
        user.loginError.code,
        user.loginError.source,
      );
    }
    // Отключённого в Оргструктуре CRM не отличает от неверного пароля (Q-PLT-10-1).
    if (isEmployeeDisabled(user.id)) {
      return failure(401, "INVALID_CREDENTIALS", "Неверная почта или пароль", "crm");
    }
    // ДВ-4б: фактор обязателен по разделам доступа, но не настроен — 202 с настройкой, сессии нет
    if (needsEnrollment(user)) {
      return HttpResponse.json(
        {
          second_factor_required: true,
          challenge: enrollChallengeOf(user.id),
          enrollment_required: true,
        },
        { status: 202 },
      );
    }
    // ДВ-4: второй фактор включён и устройство не запомнено — 202 без сессии
    if (needsSecondFactor(user.id)) {
      return HttpResponse.json(
        { second_factor_required: true, challenge: challengeOf(user.id) },
        { status: 202 },
      );
    }
    const session = buildSession(startSession(user));
    return session ? HttpResponse.json(session) : failure(500, "INTERNAL_ERROR", "Нет сессии");
  }),

  http.post("*/auth/login/second-factor", async ({ request }) => {
    const body = (await request.json()) as SecondFactorLoginIn;
    if (body.code === DEMO_LOCKED_CODE) return lockedAnswer();
    const result = acceptSecondFactor(body);
    if ("error" in result) {
      return failure(
        401,
        result.error,
        result.error === "SECOND_FACTOR_INVALID" ? "Неверный код." : "Время вышло.",
        "crm",
      );
    }
    const user = findUserById(result.userId);
    const session = user ? buildSession(startSession(user)) : null;
    return session ? HttpResponse.json(session) : failure(500, "INTERNAL_ERROR", "Нет сессии");
  }),
  http.post("*/auth/login/enroll", async ({ request }) => {
    const body = (await request.json()) as EnrollIn;
    if (body.code === DEMO_LOCKED_CODE) return lockedAnswer();
    const result = acceptEnrollment(body);
    if ("error" in result) {
      return failure(
        401,
        result.error,
        result.error === "SECOND_FACTOR_INVALID" ? "Неверный код." : "Время вышло.",
        "crm",
      );
    }
    const session = buildSession(startSession(result.user));
    return session
      ? HttpResponse.json({ ...session, backup_codes: result.backup })
      : failure(500, "INTERNAL_ERROR", "Нет сессии");
  }),
  ...secondFactorHandlers,
  ...calendarLinkHandlers,

  http.post("*/auth/logout", () => {
    endSession();
    return new HttpResponse(null, { status: 204 });
  }),

  http.post("*/auth/change-password", async ({ request }) => {
    const session = readSession();
    if (!session) return sessionExpired();
    const body = (await request.json()) as ChangePasswordIn;
    if (body.current_password === DEMO_LOCKED_PASSWORD) return lockedAnswer();
    if (body.current_password === DEMO_WRONG_CURRENT_PASSWORD) {
      return failure(422, "WRONG_PASSWORD", "Текущий пароль неверен", "crm");
    }
    updateSession({ mustChangePassword: false });
    const changed = findUserById(session.userId);
    if (changed) {
      forgetTemporaryPassword(changed.email);
      updateExtraUser(changed.id, { mustChangePassword: false });
    }
    return new HttpResponse(null, { status: 204 });
  }),

  http.get("*/auth/session", () => {
    const session = readSession();
    const body = session ? buildSession(session) : undefined;
    return body ? HttpResponse.json(body) : sessionExpired();
  }),

  http.get("*/me", () => {
    const session = readSession();
    const me = session ? buildMe(session) : undefined;
    const reader = readLimits().readerResources;
    if (me && reader) {
      // Сценарий невладельца (`rt-pf-mock-limits`): без роли «Администратор», уровни — из списка
      return HttpResponse.json({
        ...me,
        roles: me.roles.filter((role) => role.code !== "ADMIN"),
        resources: reader as Me["resources"],
        is_owner: false,
      });
    }
    return me ? HttpResponse.json(me) : sessionExpired();
  }),

  http.patch("*/me", async ({ request }) => {
    const current = readSession();
    if (!current) return sessionExpired();
    const body = (await request.json()) as MeUpdate;
    const next = updateSession({
      ...(body.language ? { language: body.language } : {}),
    });
    const me = next ? buildMe(next) : undefined;
    return me ? HttpResponse.json(me) : sessionExpired();
  }),

  ...counterpartyHandlers,
  ...counterpartyPickHandlers,
  ...peopleContactsHandlers,
  ...profileHandlers,
  ...aboutHandlers,
  ...adminUsersHandlers,
  ...adminAuditHandlers,
  ...adminRolesHandlers,
  ...adminIntegrationsHandlers,
  ...adminCompanyHandlers,
  ...adminBusHandlers,
  ...setupHandlers,
  ...botKbHandlers,
  ...telegramGroupsHandlers, // ТГ-1б: лента группы раньше общей переписки
  ...crmMessagesHandlers,
  ...crmLeadsHandlers,
  ...crmCounterpartiesHandlers,
  ...crmLeadActionsHandlers,
  ...callNoteHandlers,
  ...ticketsHandlers,
  ...mailTypesHandlers, // MAIL-TYPES: правила отправителя
  ...mailSignatureHandlers, // SIG-3: строка «Подпись»
  ...inboundMailHandlers, // W18A-P2: входящая почта общего ящика и приём в «Подключениях»
  ...companyArticlesHandlers,
  ...legalHandlers,
  // Раньше «Создать документ»: вложения служебок к оплате (счёт партнёра, платёжка) отдаются здесь, остальное — дальше.
  ...edsPaymentsHandlers,
  ...edsDocumentsHandlers,
  ...edsInstructionsHandlers, // P8b: до писем — `*/eds/letters/*` иначе перехватил бы POST-пути
  ...edsLettersHandlers,
  ...banksHandlers, // раньше общих справочников: `/dictionaries/banks` — свой мок
  ...staffPositionHandlers, // должности сотрудников (DM-POSITIONS-1): справочник и очередь «не из справочника»
  ...documentKindHandlers, // виды документов товара (CATALOG-CARD-STD): справочник «Справочники» и формы загрузки
  ...catalogFilesHandlers, // категории и производители каталога (план 3.8) — тоже свой мок
  ...erpDictionaryHandlers,
  ...dictionariesHandlers,
  ...resolutionTemplatesHandlers,
  ...contractTemplatesHandlers,
  ...templateCatalogHandlers,
  ...sentMailHandlers,
  ...edsTemplatesHandlers,
  ...signingHandlers,
  ...edsImportsHandlers,
  ...erpImportReviewHandlers,
  ...unownedHandlers, // RESP-3b: «без ответственного»
  ...zonesHandlers, // ЕВ-З: реестр зон ответственности
  ...capabilitiesHandlers, // ДОСТ-1: «Что может человек», только чтение
  ...edsSigningHandlers,
  ...letterIntakeHandlers,
  ...edsApprovalsHandlers,
  ...erpCatalogHandlers,
  ...erpPartnerApplicationsHandlers,
  ...erpSupplierAccessHandlers,
  ...erpCalcHandlers,
  ...erpStockHandlers,
  ...edsProjectsHandlers,

  getGetHealthMockHandler({
    status: "ok",
    checks: { redis: "ok", crm: "ok", erp: "ok" },
    version: "0.2.0",
  }),

  // Dashboard, уведомления, поиск: данные по роли сессии (PLT-14)
  ...feedHandlers,
  ...eventStreamHandlers,

  ...getRailTechPlatformBFFAPICRMERPMock(),
];
