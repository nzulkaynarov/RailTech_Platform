import { useTranslation } from 'react-i18next';

import { contractNextStepKey } from '@/lib/status';

/** Строка под статусом договора: чья подпись осталась после согласия клиента (по факту нашей подписи). */
export function ContractNextStep({ contract }: { contract: Parameters<typeof contractNextStepKey>[0] }) {
  const { t } = useTranslation();
  const key = contractNextStepKey(contract);
  return key ? <span className="max-w-48 text-xs whitespace-normal text-muted-foreground">{t(key)}</span> : null;
}
