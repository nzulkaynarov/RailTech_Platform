/** Ошибка BFF в формате `Error` контракта (platform-bff.yaml): код, текст, источник, детали. */
export type ErrorSource = "bff" | "crm" | "erp" | "eds";

/** Кто может (WAY-OUT): имя и должность, больше ничего. */
export interface RefusalPerson {
  name: string;
  position?: string;
  /** Не держит право, а может его назначить (права не держит никто) */
  assign?: boolean | null;
}

/** Что сделать после отказа (WAY-OUT): действие рядом с причиной. */
export interface RefusalNext {
  action: "remind" | "ask" | "take" | "open";
  label?: string;
  target?: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly source: ErrorSource;
  readonly details: Record<string, unknown>;
  /** Кто может это сделать (`who_can` ответа): пустой список — не может никто; `null` — сервер не назвал */
  whoCan: RefusalPerson[] | null = null;
  /** `whoCan` пуст, но такой человек есть и по правилу не назван (администратор Платформы) */
  unnamedHolders = false;
  next: RefusalNext | null = null;

  constructor(
    status: number,
    code: string,
    message: string,
    source: ErrorSource = "bff",
    details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.source = source;
    this.details = details;
  }
}

/** Из тела ответа BFF; не-JSON и чужие формы (прокси, 502) получают код `HTTP_ERROR`. */
export function toApiError(status: number, body: unknown, retryAfter?: string | null): ApiError {
  const error = fromBody(status, body);
  // 429 и 423: BFF отдаёт время повтора заголовком `Retry-After` (секунды); экран читает его из `details.retry_after`
  const seconds = Number(retryAfter);
  if (
    (status === 429 || status === 423) &&
    Number.isFinite(seconds) &&
    seconds > 0 &&
    !("retry_after" in error.details)
  ) {
    error.details["retry_after"] = Math.ceil(seconds);
  }
  return error;
}

function fromBody(status: number, body: unknown): ApiError {
  if (body && typeof body === "object" && "code" in body && "message" in body) {
    const b = body as {
      code: string;
      message: string;
      source?: ErrorSource;
      details?: Record<string, unknown>;
      reason?: string;
      who_can?: RefusalPerson[];
      unnamed_holders?: boolean;
      next?: RefusalNext;
    };
    const error = new ApiError(status, b.code, b.message, b.source ?? "bff", {
      ...(b.reason !== undefined && !("reason" in (b.details ?? {})) ? { reason: b.reason } : {}),
      ...b.details,
    });
    error.whoCan = Array.isArray(b.who_can) ? b.who_can : null;
    error.unnamedHolders = b.unnamed_holders === true;
    error.next = b.next ?? null;
    return error;
  }
  return new ApiError(status, "HTTP_ERROR", `HTTP ${String(status)}`);
}
