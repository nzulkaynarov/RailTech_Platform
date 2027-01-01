import { toApiError } from "./errors";

/**
 * Имя файла из `Content-Disposition: attachment; filename="leads-20261026-1430.csv"`; запись RFC 5987
 * (`filename*=UTF-8''%D1%81%D1%87%D1%91%D1%82.pdf`, так отдаёт EDS) важнее обычной и декодируется.
 */
export function filenameFrom(disposition: string | null, fallback: string): string {
  const encoded = disposition
    ? /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(disposition)?.[1]
    : undefined;
  if (encoded) {
    try {
      return decodeURIComponent(encoded.trim());
    } catch {
      // Битая запись — берём обычное имя.
    }
  }
  const match = disposition ? /filename="?([^";]+)"?/i.exec(disposition) : null;
  return match?.[1] ?? fallback;
}

/** Файл ещё готовится (BFF ответил 202 с `Retry-After`): повторить позже; сам ответ файлом не является. */
export class FileNotReadyError extends Error {
  readonly retryAfter: number;

  constructor(retryAfter: number) {
    super("file is not ready");
    this.name = "FileNotReadyError";
    this.retryAfter = retryAfter;
  }
}

/**
 * Скачивание файла из BFF (выгрузка CSV): запрос с cookie сессии, ошибка BFF — `ApiError` (как у остальных вызовов),
 * успех — файл сохраняется браузером под именем из `Content-Disposition` (имя содержит дату). BFF отдаёт файл потоком;
 * в браузере он собирается в `Blob` — выгрузка не больше 10 000 строк.
 */
export async function downloadFile(
  url: string,
  fallbackName: string,
  headers?: Record<string, string>,
): Promise<string> {
  const response = await fetch(url, { credentials: "same-origin", ...(headers && { headers }) });
  if (!response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = undefined;
    }
    throw toApiError(response.status, body, response.headers.get("retry-after"));
  }
  if (response.status === 202) {
    const wait = Number(response.headers.get("retry-after"));
    throw new FileNotReadyError(Number.isFinite(wait) && wait > 0 ? wait : 2);
  }
  const name = filenameFrom(response.headers.get("content-disposition"), fallbackName);
  const blob = await response.blob();
  const link = document.createElement("a");
  const href = URL.createObjectURL(blob);
  link.href = href;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(href);
  return name;
}

/** How many times a file that is still being built is asked for again before the caller is told to come back later. */
const READY_ATTEMPTS = 8;

const pause = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * A file the server builds on request (a document PDF): on 202 wait for `Retry-After` and ask again, so the person
 * presses once. After `READY_ATTEMPTS` answers «still building» the `FileNotReadyError` goes to the caller.
 */
export async function downloadFileWhenReady(
  url: string,
  fallbackName: string,
  wait: (ms: number) => Promise<void> = pause,
): Promise<string> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await downloadFile(url, fallbackName);
    } catch (error) {
      if (!(error instanceof FileNotReadyError) || attempt >= READY_ATTEMPTS) throw error;
      await wait(error.retryAfter * 1000);
    }
  }
}
