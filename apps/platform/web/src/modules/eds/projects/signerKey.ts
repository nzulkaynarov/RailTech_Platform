import type { ProjectSigner } from "../../../shared/api/generated/model";

/** Ключ подписанта в списках: человек с учётной записью или без неё (ключ PTY-16). */
export function signerKey(s: ProjectSigner): string {
  return s.crm_user_id !== null ? `u:${String(s.crm_user_id)}` : `p:${String(s.erp_person_id)}`;
}
