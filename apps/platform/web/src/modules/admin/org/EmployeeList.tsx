import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router";

import { erpAttention } from "../../../entities/employee/status";
import type { Employee } from "../../../shared/api/generated/model";
import { PersonAvatar, PersonCell } from "../../../shared/ui/EntityCell";
import { AboveYourAccess } from "../../../features/assign-role/AboveYourAccess";
import { isAboveYou } from "../../../features/assign-role/aboveYou";
import { TelegramState } from "../../../features/employee-telegram/TelegramState";
import { AccessTags, EmployeeStatusTag, RoleTags } from "./EmployeeCells";
import { RegistryTable } from "../../../shared/ui/RegistryTable";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { useFormat } from "../../../shared/lib/useFormat";

export interface EmployeeListProps {
  items: readonly Employee[];
  selectedId: string | null;
  /** Адрес страницы сотрудника: `/admin/org/<id>` */
  hrefOf: (id: string) => string;
  /** Блок уже таблицы: строки списком, без колонок */
  compact: boolean;
  /** Рамка списка (RegistryTable): состояния и строка фильтров */
  loading: boolean;
  error: ReactNode;
  empty: ReactNode;
  toolbar: ReactNode;
  /** Проверять доставку в Telegram может администратор (раздел `admin` на запись) */
  canCheckTelegram: boolean;
  /** Сотрудник проверен: остаётся в отборе «Telegram не доходит» вместе с итогом */
  onTelegramChecked?: (id: string) => void;
}

function NameLink({
  employee,
  selected,
  href,
}: {
  employee: Employee;
  selected: boolean;
  href: string;
}) {
  const { t } = useTranslation("modules");
  const location = useLocation();
  return (
    <>
      <Link
        to={href}
        state={{ listSearch: location.search }}
        className="pf-org-name pf-focusable"
        aria-current={selected ? "true" : undefined}
        aria-label={t("admin.org.open", { name: employee.name })}
      >
        {employee.name}
      </Link>
      {employee.show_test ? (
        <>
          {" "}
          <StatusTag tone="default" title={t("admin.org.showTest.hint")}>
            {t("admin.org.showTest.label")}
          </StatusTag>
        </>
      ) : null}
    </>
  );
}

/** Сотрудники: таблица на широком экране, список строк на узком. Имя — ссылка, ведёт на страницу человека. */
export function EmployeeList({
  items,
  selectedId,
  hrefOf,
  compact,
  loading,
  error,
  empty,
  toolbar,
  canCheckTelegram,
  onTelegramChecked,
}: EmployeeListProps) {
  const { t } = useTranslation("modules");
  const { orDash, dash } = useFormat();
  const label = t("admin.org.listLabel");

  // A column that would be empty in every row is not drawn
  const hasAccessFacts = items.some((e) => e.is_service || erpAttention(e) !== null);
  const list = compact ? (
    <ul className="pf-list" aria-label={label}>
      {items.map((employee) => (
        <li
          key={employee.id}
          className={`pf-org-row${employee.id === selectedId ? " pf-org-row-selected" : ""}`}
        >
          <PersonAvatar name={employee.name} photoUrl={employee.avatar_url} size={32} />
          <div className="pf-org-row-body">
            <div className="pf-org-row-head">
              <NameLink
                employee={employee}
                selected={employee.id === selectedId}
                href={hrefOf(employee.id)}
              />
              <EmployeeStatusTag status={employee.status} />
            </div>
            <div className="pf-hint">
              {orDash(employee.position)} · {employee.email}
            </div>
            {isAboveYou(employee) ? <AboveYourAccess block /> : null}
            <RoleTags roles={employee.roles} />
            <AccessTags employee={employee} />
            <TelegramState
              employee={employee}
              canCheck={canCheckTelegram}
              onChecked={onTelegramChecked}
            />
          </div>
        </li>
      ))}
    </ul>
  ) : undefined;

  return (
    <RegistryTable<Employee>
      tableId="admin.org.employees"
      caption={label}
      scrollLabel={label}
      rows={items}
      rowKey={(row) => row.id}
      selectedKey={selectedId}
      loading={loading}
      error={error}
      empty={empty}
      toolbar={toolbar}
      list={list}
      columns={[
        {
          id: "employee",
          header: t("admin.org.columns.employee"),
          width: 240,
          cell: (employee) => (
            <PersonCell
              name={employee.name}
              caption={employee.email}
              photoUrl={employee.avatar_url}
              size={32}
              title={
                <>
                  <NameLink
                    employee={employee}
                    selected={employee.id === selectedId}
                    href={hrefOf(employee.id)}
                  />
                  {isAboveYou(employee) ? <AboveYourAccess block /> : null}
                </>
              }
            />
          ),
        },
        {
          id: "position",
          header: t("admin.org.columns.position"),
          width: 150,
          priority: 1,
          truncate: true,
          cell: (employee) =>
            employee.position ? employee.position : <span className="pf-hint">{dash}</span>,
        },
        {
          id: "roles",
          header: t("admin.org.columns.roles"),
          width: 150,
          cell: (employee) => <RoleTags roles={employee.roles} />,
        },
        ...(hasAccessFacts
          ? [
              {
                id: "access",
                header: t("admin.org.columns.access"),
                width: 120,
                priority: 2,
                cell: (employee: Employee) => <AccessTags employee={employee} />,
              },
            ]
          : []),
        {
          id: "telegram",
          header: t("admin.org.columns.telegram"),
          width: 200,
          cell: (employee) => (
            <TelegramState
              employee={employee}
              canCheck={canCheckTelegram}
              onChecked={onTelegramChecked}
            />
          ),
        },
        {
          id: "status",
          header: t("admin.org.columns.status"),
          width: 120,
          cell: (employee) => <EmployeeStatusTag status={employee.status} />,
        },
      ]}
    />
  );
}
