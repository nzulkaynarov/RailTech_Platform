import type { ReactNode } from 'react';

/**
 * Two form fields side by side (from `sm`). A field is three rows — label, control, hint — shared with its neighbour
 * through subgrid, so a label that wraps never pushes its control below the other one. Below `sm` they stack.
 */
export function FieldPair({ children }: { children: ReactNode }) {
  return <div className="grid gap-4 sm:grid-cols-2 sm:gap-y-2">{children}</div>;
}

/** One field of a pair: exactly three children — label, control, hint. */
export function Field({ children }: { children: ReactNode }) {
  return <div className="flex min-w-0 flex-col gap-2 sm:row-span-3 sm:grid sm:grid-rows-subgrid sm:items-start sm:[&>:first-child]:self-end">{children}</div>;
}
