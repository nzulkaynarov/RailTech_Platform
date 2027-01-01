import type { Company, CompanyUpdate, Schemas, TeamInvite } from '@/api/portal';
import { bankChanged, bankDraft, bankInput, defaultAccount, type BankDraft } from '@/lib/bankAccount';

export interface CompanyFormDraft {
  name: string;
  inn?: string;
  registration_number?: string;
  country_code?: string;
  legal_address?: string;
  bank?: BankDraft;
  language: Schemas['Language'];
}

/** Только изменённые поля профиля — `PUT /company` не перетирает то, что клиент не трогал. */
export function companyChanges(company: Company, draft: CompanyFormDraft): CompanyUpdate {
  const changes: CompanyUpdate = {};
  const name = draft.name.trim();
  if (name !== company.name) changes.name = name;
  if ((draft.inn ?? '').trim() !== (company.inn ?? '')) changes.inn = draft.inn?.trim();
  if ((draft.registration_number ?? '').trim() !== (company.registration_number ?? ''))
    changes.registration_number = draft.registration_number?.trim();
  if (draft.country_code && draft.country_code !== company.country?.code)
    changes.country_code = draft.country_code;
  if ((draft.legal_address ?? '').trim() !== (company.legal_address ?? ''))
    changes.legal_address = draft.legal_address?.trim();
  if (draft.bank && bankChanged(bankDraft(defaultAccount(company)), draft.bank))
    changes.bank_account = bankInput(draft.bank);
  if (draft.language !== company.language) changes.language = draft.language;
  return changes;
}

export interface InviteDraft {
  name: string;
  email: string;
  phone: string;
  language: Schemas['Language'];
  can_act: boolean;
  is_admin?: boolean;
}

/** Что не так с приглашением — ключи `pages.team.problems.*`. */
export type InviteProblem = 'name' | 'email' | 'phone';

/** Чем ERP доставляет приглашение коллеге (`DELIVERABLE_CHANNELS`, сверка — тест ERP): Telegram коллеги она не знает. */
export const INVITE_CHANNELS: TeamInvite['channels'] = ['email'];

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PHONE_RE = /^\+?[\d\s()-]{7,32}$/;

/**
 * Приглашение коллеги (`TeamInvite`): уходит письмом, поэтому адрес обязателен; телефон необязателен — он виден в команде
 * и не даёт завести того же человека второй раз. Пустой телефон в тело не попадает.
 */
export function validateInvite(
  draft: InviteDraft,
): { ok: true; body: TeamInvite } | { ok: false; problems: InviteProblem[] } {
  const problems: InviteProblem[] = [];
  const name = draft.name.trim();
  const email = draft.email.trim();
  const phone = draft.phone.trim();
  if (!name) problems.push('name');
  if (!EMAIL_RE.test(email)) problems.push('email');
  if (phone && !PHONE_RE.test(phone)) problems.push('phone');
  if (problems.length) return { ok: false, problems };
  const body: TeamInvite = {
    name,
    language: draft.language,
    can_act: draft.can_act,
    channels: INVITE_CHANNELS,
    email,
  };
  if (draft.is_admin !== undefined) body.is_admin = draft.is_admin;
  if (phone) body.phone = phone;
  return { ok: true, body };
}
