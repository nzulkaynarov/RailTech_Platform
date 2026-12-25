/** Шаги, где договор ждёт решения конкретного человека (CONTRACT-SIGN-1) */
const PERSONAL_STEPS: readonly string[] = ["visas", "sign", "sign_ours"];

/** Кого называть в строке «Ждём»: у визы и подписи — только имя, у остальных шагов — с должностью. */
export function awaitingNames(
  step: string,
  who: readonly { name: string; position?: string | null }[],
): string[] {
  const bare = PERSONAL_STEPS.includes(step);
  return who.map((p) => (p.position && !bare ? `${p.name} (${p.position})` : p.name));
}
