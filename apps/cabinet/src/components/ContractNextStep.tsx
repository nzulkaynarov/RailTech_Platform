import { useTranslation } from 'react-i18next';

import { contractNextStepKey } from '@/lib/status';

/** Строка под статусом договора: чья подпись осталась после согласия клиента (по факту нашей подписи). */
export function ContractNextStep({
  contract,
}: {
  contract: Parameters<typeof contractNextStepKey>[0] & { handover_contact?: { name: string } | null };
}) {
  const { t } = useTranslation();
  const key = contractNextStepKey(contract);
  if (!key) return null;
  const name = key === 'pages.contracts.next.theirs' ? contract.handover_contact?.name : undefined;
  return (
    <span className="max-w-56 text-xs whitespace-normal text-muted-foreground">
      {name ? t('pages.contracts.next.theirsContact', { name }) : t(key)}
    </span>
  );
}
