import { Button } from "antd";
import { useTranslation } from "react-i18next";
import { Navigate, useLocation, useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { SectionTabs } from "../../admin/company/SectionTabs";
import { BrigadesPanel } from "./BrigadesPanel";
import { ItemsPanel } from "./ItemsPanel";
import { ImportWindow } from "../../eds/imports/ImportWindow";
import { useImportDoor } from "../../eds/imports/useImportDoor";
import { RefsPanel } from "./RefsPanel";

import "../../admin/company/company.css";
import "./catalog.css";

const PARTS = ["items", "brigades", "refs"] as const;
type Part = (typeof PARTS)[number];

/**
 * Каталог · Товары (`/erp/catalog`, SPEC-v3 §7.4 «Справочники», D2-3): позиции, загрузка прайса — общее окно «Импорт» (`?import=price`; старый `?part=import` ведёт туда же), бригады и исполнители услуг, справочники (курсы, ТН ВЭД, производители) и запросы на новые категории. Раздел
 * `erp.stock`; цены поставщиков и ставки бригад ERP отдаёт только по праву (поля `supplier_prices`, `cost_margin`).
 */
export function CatalogScreen() {
  const { t } = useTranslation(["catalog", "modules"]);
  useDocumentTitle(t("modules:erp.sections.catalog"));
  const { me } = useAuth();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const state = location.state as { supplier?: { id: string; name: string } } | null;
  const given = state?.supplier;
  // Загрузка прайса — общее окно «Импорт» с типом «прайс каталога» (ADR-0034); адрес `?import=price` открывает его с экрана
  const importing = params.get("import") === "price";
  const door = useImportDoor();
  const mayUpload = door.may("price_list");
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
  // Прежняя вкладка «Загрузка прайса» удалена: старые закладки и ссылки открывают общее окно «Импорт» (ADR-0034)
  if (requested === "import") {
    return <Navigate to="/erp/catalog?import=price" replace state={state} />;
  }
  const panels: Record<Part, React.ReactNode> = {
    items: <ItemsPanel />,
    brigades: <BrigadesPanel />,
    refs: <RefsPanel initial={requested === "requests" ? "requests" : "hs"} />,
  };
  return (
    <div className="pf-cat">
      {importing && door.settled && !mayUpload ? (
        <EmptyState
          title={t("catalog:importNoAccess.title")}
          text={t("catalog:importNoAccess.text")}
        />
      ) : null}
      {importing && mayUpload ? (
        <ImportWindow
          type="price_list"
          {...(given ? { supplier: given } : {})}
          onClose={closeImport}
        />
      ) : null}
      <PageHeader
        title={t("modules:erp.sections.catalog")}
        extra={
          part === "items" ? (
            <div className="pf-fp-row">
              {mayUpload ? (
                <LinkButton to="/erp/catalog?import=price">
                  {t("catalog:items.uploadPrice")}
                </LinkButton>
              ) : null}
              {canEdit(me, "erp.stock") ? (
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
              ) : null}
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
