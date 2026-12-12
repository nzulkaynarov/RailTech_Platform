import { Button, Input, Segmented, Select } from "antd";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, useLocation, useNavigate, useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { PanelPortal } from "../../../app/shell/PanelSlot";
import { anyErpPending, EMPLOYEE_STATUSES } from "../../../entities/employee/status";
import { CapabilityMatrixView } from "../../../features/capabilities/CapabilityMatrixView";
import { InviteEmployeeForm } from "../../../features/invite-employee/InviteEmployeeForm";
import type { EmployeeStatus } from "../../../shared/api/generated/model";
import { useListEmployees } from "../../../shared/api/generated/platform-bff";
import { useCompactBlock } from "../../../shared/lib/useCompactBlock";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { useViewport } from "../../../app/shell/useViewport";
import { EmployeeList } from "./EmployeeList";

import "./org.css";
import { FilterBar, FilterField } from "../../../shared/ui/FilterBar";
import { PageFrame } from "../../../shared/ui/PageFrame";

const PATH = "/admin/org";
/** Уже этой ширины блока таблица из пяти колонок не помещается без горизонтальной прокрутки */
const TABLE_MIN_WIDTH = 700;

/**
 * Admin · Оргструктура (SPEC-v3 §7.6): сотрудники списком, имя — ссылка на страницу человека (`/admin/org/<id>`), приглашение — в боковом окне (`?invite=open`). Выдача ролей — ADMIN; DIRECTOR видит список и карточки только для чтения.
 */
export function OrgPage() {
  const { t } = useTranslation(["modules", "shell", "capabilities"]);
  const { me } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [params] = useSearchParams();
  const { wide } = useViewport();
  const editable = canEdit(me, "admin");
  const title = t("modules:admin.sections.org");
  useDocumentTitle(title);

  // Таблица или список — по ширине самого блока, с запасом 40 px у порога (useCompactBlock).
  const { ref: blockRef, compact } = useCompactBlock(TABLE_MIN_WIDTH, !wide);

  // Фильтры списка живут в адресе (`q`, `status`): «Назад» со страницы человека возвращает тот же список (ui-standard §15.7)
  const query = params.get("q") ?? "";
  const rawStatus = params.get("status");
  const status: EmployeeStatus | "all" = EMPLOYEE_STATUSES.includes(rawStatus as EmployeeStatus)
    ? (rawStatus as EmployeeStatus)
    : "all";
  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    void navigate(`${PATH}?${next.toString()}`, { replace: true });
  };
  const failingParam = params.get("telegram") === "failing";
  const setQuery = (value: string) => {
    setParam("q", value);
  };
  const setStatus = (value: EmployeeStatus | "all") => {
    setParam("status", value === "all" ? "" : value);
  };
  const list = useListEmployees(undefined, {
    query: {
      // Доступ в ERP выдаёт очередь: пока кто-то «выдаётся», перечитываем, итог приходит без перезагрузки.
      refetchInterval: (query) => (anyErpPending(query.state.data?.items) ? 3000 : false),
    },
  });
  const items = useMemo(() => list.data?.items ?? [], [list.data]);

  // Старые адреса `?employee=<id>` ведут на страницу человека (СОТР-3: одна карточка, один клик).
  const legacyId = params.get("employee");
  const inviting = editable && params.get("invite") === "open";

  // Проверенные в этом посещении остаются в отборе «Telegram не доходит» вместе с итогом, пока отбор не снят
  const [checkedIds, setCheckedIds] = useState<ReadonlySet<string>>(new Set());
  const rememberChecked = (id: string) => {
    setCheckedIds((prev) => (prev.has(id) ? prev : new Set(prev).add(id)));
  };
  // Строки по поиску и статусу; «Telegram не доходит · N» считает в них то же, что покажет отбор
  const base = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return items.filter(
      (employee) =>
        (status === "all" || employee.status === status) &&
        (needle === "" ||
          `${employee.name} ${employee.email} ${employee.position ?? ""}`
            .toLocaleLowerCase()
            .includes(needle)),
    );
  }, [items, query, status]);
  const failingCount = useMemo(
    () => base.filter((employee) => employee.telegram === "blocked").length,
    [base],
  );
  const failingOnly = failingParam && failingCount > 0;
  const filtered = useMemo(
    () =>
      failingOnly
        ? base.filter((employee) => employee.telegram === "blocked" || checkedIds.has(employee.id))
        : base,
    [base, failingOnly, checkedIds],
  );
  // Таких сотрудников нет: отбор из адреса убирается, а не «включается сам» позже
  const dropFailing = failingParam && list.isSuccess && failingCount === 0;
  useEffect(() => {
    if (!dropFailing) return;
    const next = new URLSearchParams(params);
    next.delete("telegram");
    void navigate(`${PATH}?${next.toString()}`, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- один раз на переход к «нет таких»
  }, [dropFailing]);

  // Список — вид по умолчанию; «Кто что может» (ДОСТ-1) — второй вкладкой, `?view=matrix`.
  const view: "matrix" | "list" = params.get("view") === "matrix" ? "matrix" : "list";
  const setView = (next: "matrix" | "list") => {
    const query = new URLSearchParams(params);
    if (next === "matrix") query.set("view", "matrix");
    else query.delete("view");
    void navigate(`${PATH}?${query.toString()}`, { replace: true });
  };

  const keep = (next: URLSearchParams) => {
    const tab = params.get("tab");
    if (tab) next.set("tab", tab);
    if (view === "matrix") next.set("view", "matrix");
    return `${PATH}?${next.toString()}`;
  };
  const employeeHref = (id: string) => `${PATH}/${encodeURIComponent(id)}`;
  const inviteHref = keep(new URLSearchParams({ invite: "open", panel: "open" }));
  const openCard = (id: string) => {
    void navigate(employeeHref(id), { state: { listSearch: location.search } });
  };
  if (legacyId) return <Navigate to={employeeHref(legacyId)} replace />;
  const closeCard = () => {
    void navigate(`${PATH}?panel=${wide ? "open" : "closed"}`, { replace: true });
  };

  const error = list.isError ? (
    <EmptyState
      title={t("modules:admin.org.loadError.title")}
      text={t("modules:admin.org.loadError.text")}
      action={
        <Button
          onClick={() => {
            void list.refetch();
          }}
        >
          {t("modules:admin.org.loadError.retry")}
        </Button>
      }
    />
  ) : undefined;
  const empty =
    items.length === 0 ? (
      <EmptyState
        title={t("modules:admin.org.empty.title")}
        text={t("modules:admin.org.empty.text")}
        action={
          editable ? (
            <Button onClick={() => void navigate(inviteHref)}>
              {t("modules:admin.org.empty.action")}
            </Button>
          ) : undefined
        }
      />
    ) : (
      <EmptyState
        title={t("modules:admin.org.noMatch.title")}
        text={t("modules:admin.org.noMatch.text")}
        action={
          <Button
            onClick={() => {
              const next = new URLSearchParams(params);
              next.delete("q");
              next.delete("status");
              next.delete("telegram");
              void navigate(`${PATH}?${next.toString()}`, { replace: true });
            }}
          >
            {t("modules:admin.org.noMatch.action")}
          </Button>
        }
      />
    );

  let panel = null;
  if (inviting) {
    panel = (
      <div className="pf-panel-stack">
        <h3 style={{ margin: 0, fontSize: 16, lineHeight: "24px", fontWeight: 600 }}>
          {t("modules:admin.org.invite.title")}
        </h3>
        <InviteEmployeeForm
          // Повторное нажатие «Пригласить сотрудника» ведёт на тот же адрес, но с новым ключом навигации: форма чистая.
          key={location.key}
          onInvited={(employee) => {
            openCard(employee.id);
          }}
          onOpenCard={openCard}
          onCancel={closeCard}
          canAssignZone={canEdit(me, "company.settings")}
        />
      </div>
    );
  }

  return (
    <PageFrame layout="registry">
      <PageHeader
        title={title}
        readOnly={!editable}
        extra={
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
            <Segmented<"matrix" | "list">
              aria-label={t("capabilities:view.label")}
              value={view}
              onChange={setView}
              options={[
                { value: "list", label: t("capabilities:view.list") },
                { value: "matrix", label: t("capabilities:view.matrix") },
              ]}
            />
            {editable ? (
              <Button type="primary" onClick={() => void navigate(inviteHref)}>
                {t("modules:admin.action")}
              </Button>
            ) : null}
          </div>
        }
      />
      {view === "matrix" ? <CapabilityMatrixView hrefOf={employeeHref} selectedId={null} /> : null}
      {view === "list" ? (
        <div ref={blockRef}>
          <EmployeeList
            items={filtered}
            selectedId={null}
            hrefOf={employeeHref}
            compact={compact}
            loading={list.isPending}
            error={error}
            empty={empty}
            canCheckTelegram={editable}
            onTelegramChecked={rememberChecked}
            toolbar={
              <FilterBar
                inset
                actions={
                  list.data ? (
                    <span className="pf-hint" aria-live="polite">
                      {t("modules:admin.org.count", {
                        count: filtered.filter((employee) => !employee.is_service).length,
                      })}
                    </span>
                  ) : undefined
                }
              >
                <FilterField id="pf-org-q" label={t("modules:admin.org.search.label")} grow>
                  <Input.Search
                    id="pf-org-q"
                    allowClear
                    value={query}
                    onChange={(event) => {
                      setQuery(event.target.value);
                    }}
                    placeholder={t("modules:admin.org.search.placeholder")}
                  />
                </FilterField>
                <FilterField id="pf-org-status" label={t("modules:admin.org.statusFilter.label")}>
                  <Select<EmployeeStatus | "all">
                    id="pf-org-status"
                    value={status}
                    onChange={setStatus}
                    options={[
                      { value: "all", label: t("modules:admin.org.statusFilter.all") },
                      ...EMPLOYEE_STATUSES.map((value) => ({
                        value,
                        label: t(`modules:admin.org.status.${value}`),
                      })),
                    ]}
                  />
                </FilterField>
                {failingCount > 0 ? (
                  <Button
                    className="pf-org-chip pf-org-chip--warn"
                    aria-pressed={failingOnly}
                    onClick={() => {
                      setCheckedIds(new Set());
                      setParam("telegram", failingOnly ? "" : "failing");
                    }}
                  >
                    {t("modules:admin.org.telegram.filter", { count: failingCount })}
                  </Button>
                ) : null}
              </FilterBar>
            }
          />
        </div>
      ) : null}
      {panel ? <PanelPortal tab="card">{panel}</PanelPortal> : null}
    </PageFrame>
  );
}
