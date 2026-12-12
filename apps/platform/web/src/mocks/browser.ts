import { setupWorker } from "msw/browser";

import type { InvalidationHint } from "../shared/api/generated/model";
import { dropMockStreams, emitMockHint, mockStreamCount } from "./eventStream";
import { closeMockNotifications } from "./bellClosed";
import { pushMockNotification } from "./feedHandlers";
import { readProjects, writeProject } from "./fixtures/projects";
import { handlers } from "./handlers";
import { markLeftover } from "./notClient";
import { delayImportJobs, restartImportJobs } from "./erpImportReview";
import { settleParsingImports } from "./edsImports";

export const worker = setupWorker(...handlers);

declare global {
  interface Window {
    /** Только моки: послать открытым потокам подсказку BFF (e2e и ручная проверка в `pnpm dev:mock`). */
    __rtMockEmitHint?: (hint: InvalidationHint) => void;
    /** Только моки: оборвать потоки подсказок. */
    __rtMockDropStreams?: () => void;
    /** Только моки: «пришло» уведомление (e2e УВЕД-1) — добавляет в ленту и шлёт подсказку `notifications`, `counters`. */
    __rtMockPushNotification?: (note: Parameters<typeof pushMockNotification>[0]) => void;
    /** Только моки: решение по объекту принято — его уведомления «Требуют действия» закрываются (КОЛОКОЛ-1). */
    __rtMockCloseNotifications?: (number: string) => void;
    /** Только моки: у клиента проекта нет адреса — отправленный договор до него не дойдёт (e2e БЕЗ-КАНАЛА-1). */
    __rtMockContractUnreachable?: (projectId: number) => void;
    /** Только моки: у компании роль «Клиент» уже выключена, а открытая клиентская заявка осталась (e2e NOT-CLIENT-TAIL). */
    __rtMockClientLeftover?: (companyId: string) => void;
    /** Только моки: сколько опросов проверка и создание прайса остаются «идёт» (e2e IMPORT-PRICE-PARITY). */
    __rtMockDelayImportJobs?: (polls: number) => void;
    __rtMockRestartImportJobs?: (on: boolean) => void;
    /** Только моки: «Разбирающиеся» файлы прочитаны — импорт ждёт проверки (e2e IMPORT-PRICE-PARITY). */
    __rtMockSettleImports?: () => void;
    /** Только моки: сколько потоков подсказок сейчас открыто. */
    __rtMockStreamCount?: () => number;
  }
}
window.__rtMockEmitHint = emitMockHint;
window.__rtMockPushNotification = (note) => {
  pushMockNotification(note);
  emitMockHint({ topics: ["notifications", "counters"], reason: "e2e.notification" });
};
window.__rtMockCloseNotifications = (number) => {
  closeMockNotifications(number);
  emitMockHint({ topics: ["notifications", "counters"], reason: "e2e.notification" });
};
window.__rtMockDropStreams = dropMockStreams;
window.__rtMockDelayImportJobs = delayImportJobs;
window.__rtMockRestartImportJobs = restartImportJobs;
window.__rtMockSettleImports = settleParsingImports;
window.__rtMockStreamCount = mockStreamCount;
window.__rtMockClientLeftover = markLeftover;
window.__rtMockContractUnreachable = (projectId) => {
  const project = readProjects().find((p) => p.id === projectId);
  if (project?.contract)
    writeProject({ ...project, contract: { ...project.contract, unreachable: true } });
};
