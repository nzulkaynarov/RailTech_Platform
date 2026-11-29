import { percentText } from "../../../shared/lib/numberInput";
import type { ChecklistItem } from "../../../shared/ui/Checklist";
import type {
  QuoteApprovalCard,
  QuoteChannels,
  QuoteChecklistLine,
  QuoteDeliveryReason,
  QuoteSendChannel,
} from "../../../shared/api/generated/model";

export type ChecklistCode = QuoteChecklistLine["code"];

export const CHANNELS: readonly QuoteSendChannel[] = ["telegram", "cabinet", "email"];

/** Красные блокирующие строки чек-листа: пока они есть, EDS не даёт одобрить КП (визы и маржа). */
export function redBlockers(checklist: readonly QuoteChecklistLine[]): ChecklistCode[] {
  return checklist.filter((line) => line.blocking && !line.ok).map((line) => line.code);
}

/** Строка «срок клиента выдержан», если она красная: предупреждение, не блок (C1-G-1). */
export function lateWarning(checklist: readonly QuoteChecklistLine[]): QuoteChecklistLine | null {
  return checklist.find((line) => line.code === "due" && !line.ok) ?? null;
}

export interface ChannelState {
  channel: QuoteSendChannel;
  available: boolean;
  /** Почему канал недоступен — причина ERP или CRM: ключ подписи `form.channels.reason.<код>` */
  reason: QuoteDeliveryReason | null;
}

/**
 * Каналы отправки по фактическим контактам клиента: доступность и причину считает ERP (те же проверки, что у автоотправки),
 * «почта не настроена» — CRM (D17G-2). ERP не ответила (`channels = null`) — все три выбираемы: доступность ERP проверит при
 * отправке, экран это оговаривает отдельной строкой.
 */
export function channelStates(channels: QuoteChannels | null): ChannelState[] {
  return CHANNELS.map((channel) => {
    if (channels === null) return { channel, available: true, reason: null };
    const available = channels[channel];
    return { channel, available, reason: available ? null : channels.reasons[channel] };
  });
}

/** По умолчанию отмечены все доступные каналы; бот и кабинет — основные пути КП (SPEC-v3 §3.1 шаг 5). */
export function defaultChannels(states: readonly ChannelState[]): QuoteSendChannel[] {
  return states.filter((s) => s.available).map((s) => s.channel);
}

export function isOpen(quote: Pick<QuoteApprovalCard, "status">): boolean {
  return quote.status === "open";
}

/** Числа в тексте сервера («14.96 % < 15 %») — в формате языка интерфейса, как остальные проценты. */
function localizeNumbers(text: string, language: string): string {
  return text.replace(/\d+\.\d+/g, (n) => percentText(n, language, 2));
}

/** Строки чек-листа для показа: готово, не готово (блокирует) или предупреждение (срок). */
export function checklistItems(
  checklist: readonly QuoteChecklistLine[],
  t: (key: string, options?: Record<string, unknown>) => string,
  date: (value: string, style?: "date" | "datetime") => string,
  language = "ru",
): ChecklistItem[] {
  return checklist.map((line) => {
    const base = t(`form.checklist.${line.code}`);
    const value =
      line.value && line.code === "due"
        ? date(line.value)
        : line.value && line.code === "margin"
          ? localizeNumbers(line.value, language)
          : line.value
            ? line.value
            : null;
    const state: ChecklistItem["state"] = line.ok ? "ok" : line.blocking ? "fail" : "pending";
    const label = [
      base,
      value ? ` · ${value}` : "",
      !line.ok && !line.blocking ? ` — ${t("form.checklist.warning")}` : "",
    ].join("");
    const meta = [line.by_name, line.at ? date(line.at, "datetime") : null]
      .filter(Boolean)
      .join(" · ");
    return { state, label, ...(meta ? { meta } : {}) };
  });
}
