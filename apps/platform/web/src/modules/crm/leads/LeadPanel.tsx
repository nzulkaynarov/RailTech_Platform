import { Button, Skeleton } from "antd";
import { type ReactNode, useContext, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { PanelSlotContext } from "../../../app/shell/panelSlotContext";
import { useViewport } from "../../../app/shell/useViewport";
import { ApiError } from "../../../shared/api/errors";
import {
  useGetCrmConversation,
  useGetCrmLead,
  useListCrmMessages,
} from "../../../shared/api/generated/platform-bff";
import { usePollQuery } from "../../../shared/api/polling";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { Sheet } from "../../../shared/ui/Sheet";
import { TabsBar } from "../../../shared/ui/TabsBar";
import { canWorkLeads, isClosedLead, leadActionRules } from "../common/leadActions";
import { useParamChanger } from "../common/params";
import { LeadAbout, LeadHead } from "./LeadAbout";
import { LeadActionBar, LeadNotes } from "./LeadActionBar";
import { LeadDialog } from "./LeadDialog";
import { type ComposerDraft, type DraftState, emptyDraft } from "../messages/draft";
import { LeadSimilar } from "./LeadSimilar";
import { hasSimilar, LEAD_TABS, type LeadTabKey, parseLeadTab } from "./leadTabs";

import "../crm.css";

/**
 * Карточка лида — одна на всю Платформу (ЛИД-3, решение владельца 2026-11-30): боковое окно справа с вкладками
 * «Переписка» (лента и поле ответа), «О лиде» (контакты, компания, канал, источник, кто ведёт, основание, заявка) и «Похожие»
 * (блок «Похоже на», есть только когда есть что показать). Над вкладками — шапка и один набор действий. Адрес —
 * `/crm/leads?lead=L-2041&tab=dialog|lead|similar`; на телефоне те же вкладки внутри листа на весь экран.
 */
export function LeadPanel({ lead, onClose }: { lead: string; onClose: () => void }) {
  const { t } = useTranslation(["leads", "modules", "messages"]);
  const { me } = useAuth();
  const { mobile } = useViewport();
  const change = useParamChanger();
  const poll = usePollQuery();
  const query = useGetCrmLead(lead);
  const conversation = useGetCrmConversation(lead);
  const inbox = useListCrmMessages({ query: poll });
  const [params] = useSearchParams();
  const slotTab = useContext(PanelSlotContext)?.tab;
  const wanted = parseLeadTab(params.get("tab"));
  // Набранный ответ переживает вкладки; по номеру лида — чтобы не оказаться у другого
  const [drafts, setDrafts] = useState<Readonly<Record<string, ComposerDraft>>>({});
  const draft: DraftState = [
    drafts[lead],
    (change) => {
      setDrafts((prev) => ({ ...prev, [lead]: change(prev[lead] ?? emptyDraft()) }));
    },
  ];

  if (query.isPending) {
    return (
      <Sheet label={t("leads:card.label")} onClose={onClose}>
        <Skeleton active paragraph={{ rows: 6 }} title={false} />
      </Sheet>
    );
  }
  if (query.isError) {
    const status = query.error instanceof ApiError ? query.error.status : 0;
    return (
      <Sheet label={t("leads:card.label")} onClose={onClose}>
        <EmptyState
          level={3}
          compact
          title={t(status === 404 ? "leads:empty.filteredTitle" : "leads:loadError.title")}
          text={t(status === 404 ? "leads:empty.filteredText" : "leads:loadError.text")}
          action={
            status === 404 ? undefined : (
              <Button
                onClick={() => {
                  void query.refetch();
                }}
              >
                {t("leads:retry")}
              </Button>
            )
          }
        />
      </Sheet>
    );
  }

  const card = query.data;
  const closed = isClosedLead(card.status);
  const canReply = canWorkLeads(me);
  const canTriage = !canReply && canEdit(me, "crm.leads.triage");
  const item = inbox.data?.items.find((i) => i.lead === lead);
  const similar = hasSimilar(card);
  // Вкладка «Похожие» есть, только когда есть что показать; адрес со старой вкладкой ведёт на «Переписку». В окне каркаса
  // активную вкладку знает каркас (адрес, затем последний выбор сотрудника), на телефоне — адрес.
  const shellTab = LEAD_TABS.find((key) => key === slotTab);
  const tab: LeadTabKey =
    !mobile && shellTab ? shellTab : wanted === "similar" && !similar ? "dialog" : wanted;
  const goTab = (next: LeadTabKey) => {
    change({ tab: next });
  };

  const head = <LeadHead card={card} />;
  const bar = (sheet: boolean) => (
    <LeadActionBar
      card={card}
      conversation={conversation.data}
      tab={tab}
      sheet={sheet}
      onTab={goTab}
    />
  );
  const dialog = conversation.data ? (
    <LeadDialog
      card={conversation.data}
      item={item}
      canReply={canReply}
      canTriage={canTriage}
      closed={closed}
      draft={draft}
    />
  ) : conversation.isPending ? (
    <Skeleton active paragraph={{ rows: 4 }} title={false} />
  ) : (
    <p className="pf-fp-sub" role="alert">
      {t("messages:errors.NOT_FOUND")}
    </p>
  );
  const about = <LeadAbout card={card} />;
  const sim = <LeadSimilar card={card} />;
  const label = t("leads:card.label");

  if (mobile) {
    const bodies: Record<LeadTabKey, ReactNode> = { dialog, lead: about, similar: sim };
    const my = conversation.data?.my ?? card.my;
    const ledBy = leadActionRules(me, card.status, my ?? null).ledBy;
    const tabs = LEAD_TABS.filter((key) => key !== "similar" || similar);
    return (
      <Sheet label={label} onClose={onClose}>
        <div className="pf-fp-stack pf-lead-card" data-mobile="true" data-tab={tab}>
          {head}
          <TabsBar
            id="pf-lead-tabs"
            label={label}
            activeKey={tab}
            items={tabs.map((key) => ({ key, label: t(`modules:tabs.${key}`) }))}
            onChange={(key) => {
              goTab(parseLeadTab(key));
            }}
          >
            {/* что получит клиент и кто ведёт лида — первым в содержимом, а не над полосой действий */}
            <div className="pf-fp-stack">
              <LeadNotes card={card} conversation={conversation.data} />
              {ledBy ? (
                <p className="pf-hint">{t("messages:close.ledBy", { name: ledBy })}</p>
              ) : null}
              {bodies[tab]}
            </div>
          </TabsBar>
          {bar(true)}
        </div>
      </Sheet>
    );
  }
  // Окно каркаса рисует полосу вкладок само; каждая вкладка — своё содержимое с общей шапкой и действиями
  const wrap = (body: ReactNode) => (
    <div className="pf-fp-stack pf-lead-card">
      {head}
      {bar(false)}
      {body}
    </div>
  );
  return (
    <>
      <Sheet label={label} onClose={onClose} tab="dialog">
        {wrap(dialog)}
      </Sheet>
      <Sheet label={label} onClose={onClose} tab="lead">
        {wrap(about)}
      </Sheet>
      {similar ? (
        <Sheet label={label} onClose={onClose} tab="similar">
          {wrap(sim)}
        </Sheet>
      ) : null}
    </>
  );
}
