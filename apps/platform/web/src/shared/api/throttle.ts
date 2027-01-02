/**
 * SRV-LIMITS-2: a backend put the person off («too many requests», BFF `details.reason = user_throttled`). The wait is
 * one for the whole screen: requests wait for it, the shell says it in words.
 */
import { useEffect, useSyncExternalStore } from "react";

import { ApiError } from "./errors";

/** A backend that answers without `Retry-After` means a minute-long window. */
const DEFAULT_SECONDS = 60;
export const THROTTLE_RETRIES = 3;

export function isThrottled(error: unknown): error is ApiError & { status: 429 } {
  return (
    error instanceof ApiError &&
    error.status === 429 &&
    error.details["reason"] === "user_throttled"
  );
}

/**
 * The query has something to show: a failed re-read replaces it, a re-read that was only put off does
 * not.
 */
export function lostWhatItShowed(query: {
  isError: boolean;
  error: unknown;
  data?: unknown;
}): boolean {
  return query.isError && !(query.data !== undefined && isThrottled(query.error));
}

/** For a query that does not repeat other failures. */
export function retryThrottled(failureCount: number, error: unknown): boolean {
  return isThrottled(error) && failureCount < THROTTLE_RETRIES;
}

export function throttleSeconds(error: ApiError): number {
  const seconds = error.details["retry_after"];
  return typeof seconds === "number" && seconds > 0 ? Math.ceil(seconds) : DEFAULT_SECONDS;
}

let until = 0;
let timer: ReturnType<typeof setInterval> | undefined;
const listeners = new Set<() => void>();

const left = (): number => Math.max(0, Math.ceil((until - Date.now()) / 1000));

function tick(): void {
  if (left() === 0 && timer !== undefined) {
    clearInterval(timer);
    timer = undefined;
  }
  for (const listener of listeners) listener();
}

export function noteThrottled(seconds: number): void {
  until = Math.max(until, Date.now() + seconds * 1000);
  timer ??= setInterval(tick, 1000);
  tick();
}

export function resetThrottle(): void {
  until = 0;
  tick();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Seconds until requests are answered again; 0 — no wait. */
export function useThrottleWait(): number {
  return useSyncExternalStore(subscribe, left);
}

/**
 * The wait of a page whose request was put off and is not repeated any more: the automatic repeats
 * are the query's own (`THROTTLE_RETRIES`), after them the person repeats by a button.
 */
export function useRestAfterWait(error: ApiError): number {
  const wait = useThrottleWait();
  useEffect(() => {
    // the wait of this error is usually noted already by the HTTP layer
    if (left() === 0) noteThrottled(throttleSeconds(error));
    // noted once per error
  }, [error]);
  return wait;
}
