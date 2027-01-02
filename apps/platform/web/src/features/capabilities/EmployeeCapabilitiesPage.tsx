import { Alert, Button, Skeleton } from "antd";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router";

import type { EmployeeCapabilities } from "../../shared/api/generated/model";
import {
  useGetEmployeeCapabilities,
  useListEmployees,
} from "../../shared/api/generated/platform-bff";
import { useCrumbTitle } from "../../shared/lib/crumbTitle";
import { useDocumentTitle } from "../../shared/lib/useDocumentTitle";
import { canEdit as canEditSection } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { anyErpPending } from "../../entities/employee/status";
import { EmployeeStatusTag } from "../../modules/admin/org/EmployeeCells";
import {
  EmployeeAccount,
  EmployeeContacts,
  EmployeeDeputyEdit,
  EmployeePositionBlock,
} from "../../modules/admin/org/EmployeeCard";
import { EmptyState } from "../../shared/ui/EmptyState";
import { StatusTag } from "../../shared/ui/StatusTag";
import { PersonAvatar } from "../../shared/ui/EntityCell";
import { PageFrame } from "../../shared/ui/PageFrame";
import { CapabilityEditor, RefusalNote } from "./CapabilityEditor";
import { CapabilityRows } from "./CapabilityRows";
import { DeputyBlock, SigningBlock, ZonesBlock } from "./PersonBlocks";
import { SummaryBox } from "./SummaryBox";
import { pickText } from "./model";

import "./capabilities.css";

const TABLE_ID = "pf-cap-table";
const openTable = () => {
  document.getElementById(TABLE_ID)?.scrollIntoView({ block: "start" });
};

/**
 * Страница человека (ДОСТ-1п): слева таблица возможностей по областям с раскрытием в действия, справа «Отвечает за»,
 * «Подписывает», «Замещение»; сверху короткий итог словами. Единая карточка человека (СОТР-3): контакты, роли, замещение и действия над учётной записью — здесь же, у администратора.
 */
export function EmployeeCapabilitiesPage({ id }: { id: string }) {
  const { t, i18n } = useTranslation(["capabilities", "modules"]);
  const { me } = useAuth();
  // «Назад» возвращает в список с теми же фильтрами (ui-standard §15.7): адрес списка приходит в состоянии перехода
  const listState = useLocation().state as { listSearch?: string } | null;
  const listSearch = listState?.listSearch ?? "";
  const canEdit = canEditSection(me, "admin");
  const query = useGetEmployeeCapabilities(id);
  const staff = useListEmployees(undefined, {
    query: {
      // Доступ в ERP выдаёт очередь, письмо уходит очередью: пока итога нет, перечитываем без перезагрузки.
      refetchInterval: (q) => {
        const items = q.state.data?.items;
        const mailing = items?.find((e) => e.id === id)?.access_mail?.state === "queued";
        return anyErpPending(items) || mailing ? 3000 : false;
      },
    },
  });
  const employee = staff.data?.items.find((item) => item.id === id);
  const otherActiveAdmins = (staff.data?.items ?? []).filter(
    (e) => e.id !== id && e.status !== "disabled" && e.is_owner === true,
  ).length;
  const editing = Boolean(employee) && canEdit && employee?.status !== "disabled";
  const name = query.data?.employee.name ?? employee?.name ?? "";
  useDocumentTitle(name || t("card.heading"));
  useCrumbTitle(name || null);

  let body;
  if (staff.isSuccess && !employee)
    body = (
      <EmptyState
        level={3}
        compact
        title={t("modules:admin.org.cardError.title")}
        text={t("modules:admin.org.cardError.text")}
      />
    );
  else if (query.isPending) body = <Skeleton active paragraph={{ rows: 8 }} />;
  else if (query.isError) {
    body = (
      <Alert
        type="error"
        showIcon
        message={t("card.unavailable")}
        action={
          <Button
            size="small"
            onClick={() => {
              void query.refetch();
            }}
          >
            {t("card.retry")}
          </Button>
        }
      />
    );
  } else {
    const data: EmployeeCapabilities = query.data;
    body = (
      <>
        {data.access_refusal ? null : (
          <section className="pf-cap-box" aria-label={t("card.heading")}>
            <SummaryBox data={data} person="third" onMore={openTable} />
          </section>
        )}
        <div className="pf-cap-cols">
          <section className="pf-cap-box" id={TABLE_ID} aria-label={t("card.rows")}>
            {employee && canEdit ? (
              <CapabilityEditor id={id} data={data} above={employee.can_manage === false} />
            ) : data.access_refusal ? (
              <RefusalNote />
            ) : (
              <CapabilityRows data={data} showOthers />
            )}
            {data.access_refusal ? null : (
              <p className="pf-hint" style={{ margin: "12px 0 0" }}>
                {t("card.free", { text: pickText(data.free_for_all, i18n.language) })}
              </p>
            )}
          </section>
          <div className="pf-cap-side">
            {employee ? (
              <div className="pf-cap-box pf-panel-stack">
                <EmployeeContacts employee={employee} canEdit={canEdit} />
              </div>
            ) : null}
            {data.zones_known ? (
              <div className="pf-cap-box">
                <ZonesBlock
                  title={t("card.responsibleTitle")}
                  known={data.zones_known}
                  items={data.zones}
                />
              </div>
            ) : null}
            {/* Реестр подписей не прочитался — блока нет, и рамки вокруг пустоты тоже */}
            {data.signing_known ? (
              <div className="pf-cap-box">
                <SigningBlock
                  title={t("card.signingTitle")}
                  known={data.signing_known}
                  items={data.signing}
                />
              </div>
            ) : null}
            <div className="pf-cap-box">
              {employee && editing ? (
                <EmployeeDeputyEdit employee={employee} selfId={me.id} />
              ) : (
                <DeputyBlock
                  title={t("card.deputyTitle")}
                  deputy={data.deputy}
                  noneText={t("card.deputyNone")}
                />
              )}
            </div>
            {/* Должность — подпись; возможности отключённого правятся без включения */}
            {employee && canEdit ? (
              <div className="pf-cap-box">
                <EmployeePositionBlock employee={employee} selfId={me.id} />
              </div>
            ) : null}
            {employee && canEdit ? (
              <div className="pf-cap-box pf-panel-stack">
                <EmployeeAccount
                  employee={employee}
                  selfId={me.id}
                  canEdit={canEdit}
                  otherActiveAdmins={otherActiveAdmins}
                />
              </div>
            ) : null}
          </div>
        </div>
      </>
    );
  }

  return (
    <PageFrame layout="object">
      <div className="pf-cap-page" data-testid="cap-page">
        <Link to={`/admin/org${listSearch}`} className="pf-hint">
          ← {t("card.back")}
        </Link>
        <header className="pf-cap-head">
          <PersonAvatar name={name} photoUrl={employee?.avatar_url} size={40} />
          <div className="pf-cap-head-main">
            <h1>{name}</h1>
            {employee?.position ? (
              <p className="pf-hint" style={{ margin: 0 }}>
                {employee.position}
              </p>
            ) : null}
          </div>
          {employee ? <EmployeeStatusTag status={employee.status} /> : null}
          {employee?.is_owner === true ? (
            <StatusTag tone="default">{t("card.owner")}</StatusTag>
          ) : null}
          {employee?.is_service ? (
            <StatusTag tone="default">{t("modules:admin.org.service.tag")}</StatusTag>
          ) : null}
        </header>
        {body}
      </div>
    </PageFrame>
  );
}
