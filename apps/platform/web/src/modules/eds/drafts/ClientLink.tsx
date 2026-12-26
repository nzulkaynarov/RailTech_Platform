import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { useRevokeQuoteClientLink } from "../../../shared/api/generated/platform-bff";
import { ClientLinkBlock } from "../../../shared/ui/ClientLinkBlock";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { useRefreshApprovals } from "../decision/errors";
import { useQuoteSend } from "./useQuoteSend";

/**
 * Ссылка клиента на отправленное КП в Кабинете (ДК-1): общий блок `ClientLinkBlock`; у КП в карточке одна сводка
 * по всем ссылкам получателей, а не список.
 */
export function ClientLinkCard({ quote }: { quote: QuoteApprovalCard }) {
  const refresh = useRefreshApprovals();
  const revoke = useRevokeQuoteClientLink();
  const send = useQuoteSend(quote);
  const link = quote.client_link;
  // WAY-OUT-3: the letter carries the link, so e-mail first; the server says which channel may go
  const channel = (["email", "telegram"] as const).find((name) =>
    quote.delivery?.lines.some((line) => line.channel === name && line.can_send),
  );
  if (!link) return null;
  return (
    <>
      <ClientLinkBlock
        {...(channel
          ? {
              onResend: () => {
                send.open(channel);
              },
            }
          : {})}
        kind="quote"
        state={link.state}
        expiresAt={link.expires_at}
        rows={[
          {
            key: "quote",
            hint: link.recipient_hint,
            openedAt: link.last_opened_at,
          },
        ]}
        canRevoke={link.can_revoke}
        onRevoke={() => revoke.mutateAsync({ id: quote.id }).then(() => refresh())}
        onRefused={() => void refresh()}
      />
      <ErrorNote message={send.failure} />
      {send.windows}
    </>
  );
}
