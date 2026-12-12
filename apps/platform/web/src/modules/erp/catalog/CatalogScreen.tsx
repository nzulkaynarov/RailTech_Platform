import { Button } from "antd";
import { useTranslation } from "react-i18next";
import { useLocation, useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { SectionTabs } from "../../admin/company/SectionTabs";
import { BrigadesPanel } from "./BrigadesPanel";
import { ItemsPanel } from "./ItemsPanel";
import { ImportWindow } from "../../eds/imports/ImportWindow";
import { PriceImportPanel } from "./PriceImportPanel";
import { RefsPanel } from "./RefsPanel";
import { PageFrame } from "../../../shared/ui/PageFrame";

import "../../admin/company/company.css";
import "./catalog.css";

const PARTS = ["items", "brigades", "refs"] as const;
type Part = (typeof PARTS)[number];

/**
 * Каталог · Товары (`/erp/catalog`, SPEC-v3 §7.4 «Справочники», D2-3): позиции, загрузка прайса партнёра (`?part=import`,
 * CAT-1), бригады и исполнители услуг, справочники (курсы, ТН ВЭД, производители) и запросы на новые категории. Раздел
 * `erp.stock`; цены поставщиков и ставки бригад ERP отдаёт только по праву (поля `supplier_prices`, `cost_margin`).
 */
export function CatalogScreen() {
  const { t } = useTranslation(["catalog", "modules"]);
  useDocumentTitle(t("modules:erp.sections.catalog"));
  const { me } = useAuth();
  const [params, setParams] = useSearchParams();
  const given = (useLocation().state as { supplier?: { id: string; name: string } } | null)
    ?.supplier;
  // Загрузка прайса — общее окно «Импорт» с типом «прайс каталога» (ADR-0034); адрес `?import=price` открывает его с экрана
  const importing = params.get("import") === "price";
  const closeImport = () => {
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      next.delete("import");
      return next;
    });
  };
  const requested = params.get("part");
  // Старый адрес вкладки «Запросы на категории» открывает её в справочниках
  const part: Part =
    requested === "requests" ? "refs" : (PARTS.find((p) => p === requested) ?? "items");
  if (requested === "import") {
    return (
      <PageFrame layout="registry">
        <div className="pf-cat">
          <PageHeader
            title={t("catalog:tabs.import")}
            extra={<LinkButton to="/erp/catalog">{t("catalog:backToItems")}</LinkButton>}
          />
          <PriceImportPanel />
        </div>
      </PageFrame>
    );
  }
  const panels: Record<Part, React.ReactNode> = {
    items: <ItemsPanel />,
    brigades: <BrigadesPanel />,
    refs: <RefsPanel initial={requested === "requests" ? "requests" : "hs"} />,
  };
  return (
    <div className="pf-cat">
      {importing && canEdit(me, "erp.stock") ? (
        <ImportWindow
          type="price_list"
          {...(given ? { supplier: given } : {})}
          onClose={closeImport}
        />
      ) : null}
      <PageHeader
        title={t("modules:erp.sections.catalog")}
        extra={
          part === "items" && canEdit(me, "erp.stock") ? (
            <div className="pf-fp-row">
              <LinkButton to="/erp/catalog?import=price">
                {t("catalog:items.uploadPrice")}
              </LinkButton>
              <Button
                type="primary"
                onClick={() => {
                  setParams((prev) => {
                    const next = new URLSearchParams(prev);
                    next.set("new", "item");
                    return next;
                  });
                }}
              >
                {t("catalog:items.add")}
              </Button>
            </div>
          ) : null
        }
      />
      <SectionTabs
        label={t("catalog:tabs.label")}
        active={part}
        tabs={PARTS.map((key) => ({ key, label: t(`catalog:tabs.${key}`) }))}
        onChange={(key) => {
          setParams({ part: key });
        }}
      >
        {panels[part]}
      </SectionTabs>
    </div>
  );
}
