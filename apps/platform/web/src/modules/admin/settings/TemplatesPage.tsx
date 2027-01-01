import { Card } from "antd";
import { useTranslation } from "react-i18next";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { canRead } from "../../../app/gates";
import type { ReadOperation } from "../../../app/routeGates.generated";
import TAB_READS from "../../../app/templateTabReads.json";
import { TemplatesTab as ResolutionTemplates } from "../docflow/TemplatesTab";
import { SectionTabs } from "../company/SectionTabs";
import { ContractTemplates } from "../company/tabs/ContractTemplates";
import { DocumentTemplates } from "../company/tabs/DocumentTemplates";
import { EmailTemplates } from "../company/tabs/EmailTemplates";
import { LetterTemplates } from "../company/tabs/LetterTemplates";
import { SignatureTab } from "../signature/SignatureTab";
import { SettingsPage } from "./SettingsPage";
import { TemplateCatalog } from "./TemplateCatalog";
import { useTabParam } from "./useTabParam";

import "../company/company.css";

const TABS = [
  "all",
  "documents",
  "contracts",
  "letters",
  "emails",
  "signature",
  "resolutions",
] as const;

/** Вкладки по правилам сервера; «Все» — список того, что открыто на соседних. */
const reads = TAB_READS as Record<string, ReadOperation>;

/**
 * Правила работы · Шаблоны (SET-IA, ЕВ-2а: «Шаблоны резолюций» — вкладка «Резолюции», её видит администратор): шаблоны КП, договоров, счетов и актов, шаблоны писем клиентам. «Условия КП» — не шаблон,
 * они на страницах «Продажи», «Налоги и валюты» и «Уведомления» (ДОК-13). Один уровень вкладок, `?tab=`.
 */
export function TemplatesPage() {
  const { t } = useTranslation("company");
  const { me } = useAuth();
  // Вкладки, чьи данные сервер не отдаст, на странице нет (TEMPLATE-DOOR-1)
  const visible = TABS.filter((key) => key === "all" || canRead(me, reads[key] as ReadOperation));
  // Кто не ведёт шаблоны документов компании, приходит за договорами: «Все» — не первая вкладка
  const first =
    !visible.includes("documents") && visible.includes("contracts") ? "contracts" : "all";
  const [active, select] = useTabParam([first, ...visible.filter((key) => key !== first)]);
  return (
    <SettingsPage sectionKey="templates">
      <Card styles={{ body: { padding: 0 } }}>
        <SectionTabs
          label={t("templates.part")}
          active={active}
          onChange={select}
          tabs={visible.map((key) => ({
            key,
            label:
              key === "all"
                ? t("catalog.tab")
                : key === "letters"
                  ? t("letterTemplates.tab")
                  : key === "resolutions"
                    ? t("templates.parts.resolutions")
                    : key === "signature"
                      ? t("signature.tab")
                      : t(`templates.parts.${key}`),
          }))}
        >
          {active === "all" ? (
            <div className="pf-co-body">
              <TemplateCatalog />
            </div>
          ) : active === "documents" ? (
            <div className="pf-co-body">
              <DocumentTemplates />
            </div>
          ) : active === "contracts" ? (
            <div className="pf-co-body">
              <ContractTemplates />
            </div>
          ) : active === "letters" ? (
            <div className="pf-co-body">
              <LetterTemplates />
            </div>
          ) : active === "signature" ? (
            <SignatureTab />
          ) : active === "resolutions" ? (
            <ResolutionTemplates readOnly={!canEdit(me, "admin")} />
          ) : (
            <div className="pf-co-body">
              <EmailTemplates />
            </div>
          )}
        </SectionTabs>
      </Card>
    </SettingsPage>
  );
}
