import { type ReactNode, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { WhoCan } from "../../../features/capabilities/WhoCan";
import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { useGetQuoteApproval } from "../../../shared/api/generated/platform-bff";
import { DocumentChanged } from "../../../shared/ui/DocumentChanged";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { QueryState } from "../../../shared/ui/FormParts";
import { quoteRef } from "./api";
import { ApprovalForm } from "./ApprovalForm";
import { clearDraft } from "./draft";
import { useStateLabels } from "./labels";

/** Что стало с КП, пока директор держал окно «Отправка»: кто и как решил или какой версией заменено. */
function useDecidedText(quote: QuoteApprovalCard): string {
  const { t } = useTranslation("quotes");
  if (quote.superseded_by) return t("decided.superseded", { version: quote.superseded_by });
  if (quote.status === "open") return t("decided.unknown");
  const name = [...quote.steps].reverse().find((step) => step.decided_by !== null)
    ?.decided_by?.full_name;
  const decided = t(`decided.${quote.status}`, { by: name ? `: ${name}` : "" });
  // другой директор мог одобрить с отправкой: клиент уже получил
  return quote.delivery?.state === "sent" ? `${decided} ${t("decided.sentToClient")}` : decided;
}

function PanelBody({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const { me } = useAuth();
  // Заместитель решает шаг замещаемого и с разделом «только чтение» (СЦ-9): право и замещение проверяет EDS
  const mayDecide = canEdit(me, "eds.drafts") || Boolean(quote.acting_for);
  // КП уже решено (в том числе другим) или заменено новой версией: черновик ему не нужен.
  useEffect(() => {
    if (quote.status !== "open") clearDraft(me.id, quote.id);
  }, [quote.status, quote.id, me.id]);
  // OUT-B-2: окно «Отправка» одобрения не прошло — сообщение живёт здесь, форма может исчезнуть
  const [changed, setChanged] = useState(false);
  const [reopened, setReopened] = useState(0);
  const decidedText = useDecidedText(quote);
  const decidable = quote.status === "open" && quote.can_decide && mayDecide;
  let body: ReactNode;
  if (decidable) {
    body = (
      <ApprovalForm
        key={reopened}
        quote={quote}
        initialSendOpen={reopened > 0}
        onChanged={() => {
          setChanged(true);
        }}
      />
    );
  } else if (quote.status === "open") {
    body = (
      <EmptyState
        level={3}
        compact
        title={t("panel.openReadOnly.title")}
        text={t("panel.openReadOnly.text")}
        note={<WhoCan resource="eds.drafts" />}
      />
    );
  } else {
    // Решённое КП говорит о себе статусом в шапке и лентой «Маршрут» (ЕД-7)
    body = null;
  }
  return (
    <div className="pf-dec-panel pf-dec-page">
      {body}
      {changed ? (
        <DocumentChanged
          title={t("decided.title")}
          fact={decidedText}
          {...(decidable
            ? {
                onReopen: () => {
                  setChanged(false);
                  setReopened((n) => n + 1);
                },
              }
            : {})}
          onClose={() => {
            setChanged(false);
          }}
        />
      ) : null}
    </div>
  );
}

/** Блок решения в центре карточки КП: форма для директора или пояснение, почему решает не он (ЕД-7). */
export function ApprovalPanel({ quoteRef: ref }: { quoteRef: string }) {
  const query = useGetQuoteApproval(quoteRef(ref));
  const labels = useStateLabels();
  return (
    <QueryState query={query} labels={labels} level={3} compact>
      {(quote) => <PanelBody key={quote.id} quote={quote} />}
    </QueryState>
  );
}
