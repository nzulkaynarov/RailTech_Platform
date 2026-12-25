import type { ProjectCard } from "../../../shared/api/generated/model";
import type { RefusalPerson } from "../../../shared/api/errors";

const SHOWN = 3;

/** Имена в подсказке: первые три и «и ещё N» (как в строке «Ждём: …»). */
export function names(
  people: readonly { name: string; position?: string | null | undefined }[],
  more: (n: number) => string,
): string {
  const shown = people
    .slice(0, SHOWN)
    .map((p) => (p.position ? `${p.name} (${p.position})` : p.name));
  return people.length > SHOWN
    ? `${shown.join(", ")} ${more(people.length - SHOWN)}`
    : shown.join(", ");
}

/** Люди из карточки проекта — в вид общего «Это могут: …». */
export function people(list: ProjectCard["who_can"]["supply"]): RefusalPerson[] {
  return (list ?? []).map((p) => ({
    name: p.name,
    ...(p.position ? { position: p.position } : {}),
    assign: p.assign ?? null,
  }));
}
