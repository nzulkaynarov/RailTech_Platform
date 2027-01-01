/**
 * The words of the «may act» right by session role (ADR-0022): a buyer accepts quotes, contracts and acts; a supplier works
 * with supply orders, price requests and product cards. One dictionary for the profile and the menu header.
 */
const RIGHT_TEXTS = {
  client: { profile: 'profile.canAct', badge: 'access.canAct' },
  partner: { profile: 'profile.canActPartner', badge: 'access.canActPartner' },
  dual: { profile: 'profile.canActDual', badge: 'access.canAct' },
} as const;

export function rightTexts(roles: readonly string[] | undefined) {
  if (!roles?.includes('partner')) return RIGHT_TEXTS.client;
  return roles.includes('client') ? RIGHT_TEXTS.dual : RIGHT_TEXTS.partner;
}
