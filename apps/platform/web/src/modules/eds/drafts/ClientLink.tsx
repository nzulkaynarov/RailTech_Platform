import { useTranslation } from "react-i18next";

import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { useRevokeQuoteClientLink } from "../../../shared/api/generated/platform-bff";
import { ClientLinkBlock } from "../../../shared/ui/ClientLinkBlock";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { useRefreshApprovals } from "../decision/errors";
import { AddEmailLink } from "./AddEmailLink";
import { useQuoteSend } from "./useQuoteSend";

/**
 * Ссылка клиента на отправленное КП в Кабинете (ДК-1): общий блок `ClientLinkBlock`; у КП в карточке одна сводка
 * по всем ссылкам получателей, а не список.
 */
export function ClientLinkCard({ quote }: { quote: QuoteApprovalCard }) {
  const refresh = useRefreshApprovals();
  const revoke = useRevokeQuoteClientLink();
  const send = useQuoteSend(quote);
  const { t } = useTranslation("quotes");
  const link = quote.client_link;
  if (!link) return null;
  // WAY-OUT-3: only a letter takes a new link; the server says whether it may go
  const byMail = quote.delivery?.lines.some((line) => line.channel === "email" && line.can_send);
  // …and why it may not: said while the quote itself can still be sent
  const noMail =
    quote.delivery && quote.delivery.state !== "closed" && quote.channels && !quote.channels.email
      ? quote.channels.reasons.email
      : null;
  return (
    <>
      <ClientLinkBlock
        {...(byMail
          ? {
              onResend: () => {
                send.open("email");
              },
            }
          : {})}
        resendPrimary
        newLinkPossible={link.new_link_possible}
        {...(noMail
          ? {
              resendHint:
                noMail === "no_email" ? (
                  <>
                    {t("card.delivery.newLinkNeedsEmail")}{" "}
                    <AddEmailLink channels={quote.channels} />
                  </>
                ) : (
                  t("card.delivery.newLinkByMail", { reason: t(`card.delivery.reason.${noMail}`) })
                ),
            }
          : {})}
        number={quote.number}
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
