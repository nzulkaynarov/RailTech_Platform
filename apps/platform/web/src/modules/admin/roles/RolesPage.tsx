import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Card, Skeleton } from "antd";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { grantExceedsText } from "../../../entities/employee/errors";
import { useAuth } from "../../../app/auth/useAuth";
import { PanelPortal } from "../../../app/shell/PanelSlot";
import { useViewport } from "../../../app/shell/useViewport";
import type { AccessLevel, Role } from "../../../shared/api/generated/model";
import {
  getGetMeQueryKey,
  getGetSessionQueryKey,
  getListEmployeesQueryKey,
  getListRolesQueryKey,
  useCreateRole,
  useDeleteRole,
  useListEmployees,
  useListRoles,
  useUpdateRole,
} from "../../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { LockIcon, PlusIcon } from "../../../shared/ui/icons";
import { NEW_ROLE, type RoleDraft, changesOf, draftOf, newDraft } from "./draft";
import { LevelMark, type MatrixColumn, RoleMatrix } from "./RoleMatrix";
import { RoleEditor, SystemRoleCard } from "./RoleEditor";
import { RoleJournal } from "./RoleJournal";
import { PageFrame } from "../../../shared/ui/PageFrame";
import { isStepUpError, useStepUp } from "../../../features/step-up/useStepUp";

import "../../../features/assign-role/assign-role.css";
import "./roles.css";

const PATH = "/admin/roles";

/** Сколько держателей роли называется ссылками; остальные — «и ещё N». */
const HOLDERS_SHOWN = 8;

/** Кому выдана роль: ссылки на карточки (роли там меняются, в том числе у отключённых) — путь «сначала назначьте им другие». */
function RoleHolders({ roleId }: { roleId: string }) {
  const { t } = useTranslation("modules");
  const staff = useListEmployees();
  const holders = (staff.data?.items ?? []).filter((e) => e.roles.some((r) => r.id === roleId));
  if (holders.length === 0) return null;
  const shown = holders.slice(0, HOLDERS_SHOWN);
  return (
    <ul className="pf-role-employees" aria-label={t("admin.roles.holders")}>
      {shown.map((e) => (
        <li key={e.id}>
          <Link to={`/admin/org/${e.id}`}>{e.name}</Link>
          {e.status === "disabled" ? (
            <span className="pf-hint"> · {t("admin.org.status.disabled").toLocaleLowerCase()}</span>
          ) : null}
        </li>
      ))}
      {holders.length > shown.length ? (
        <li className="pf-hint">
          {t("admin.roles.holdersMore", { count: holders.length - shown.length })}
        </li>
      ) : null}
    </ul>
  );
}

/**
 * Сотрудники выбранной роли (вкладка «Сотрудники» бокового окна): ссылки на карточки в Оргструктуре. Администратор правит там
 * роли — ссылка «Изменить»; директор (`admin` — чтение) видит карточку только для чтения — ссылка «Открыть», не «Изменить».
 */
function RoleEmployees({ role, readOnly }: { role: Role; readOnly: boolean }) {
  const { t } = useTranslation("modules");
  const list = useListEmployees();
  const holders = (list.data?.items ?? []).filter((e) => e.roles.some((r) => r.id === role.id));
  if (list.isPending) return <Skeleton active paragraph={{ rows: 3 }} title={false} />;
  return (
    <div className="pf-panel-stack">
      <h3 style={{ margin: 0, fontSize: 16, lineHeight: "24px", fontWeight: 600 }}>
        {t("admin.roles.employeesTitle", { name: role.name })}
      </h3>
      {holders.length === 0 ? (
        <p className="pf-hint" style={{ margin: 0 }}>
          {t("admin.roles.employeesEmpty")}
        </p>
      ) : (
        <ul className="pf-role-employees">
          {holders.map((employee) => (
            <li key={employee.id}>
              <span>
                {employee.name}
                {employee.position ? (
                  <span className="pf-hint" style={{ display: "block" }}>
                    {employee.position}
                  </span>
                ) : null}
              </span>
              <Link
                className="pf-focusable"
                to={`/admin/org/${encodeURIComponent(employee.id)}`}
                aria-label={t(readOnly ? "admin.roles.viewEmployee" : "admin.roles.openEmployee", {
                  name: employee.name,
                })}
              >
                {t(readOnly ? "admin.roles.view" : "admin.roles.change")}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * Admin · Ролевая матрица (SPEC-v3 §7.6, ADR-0012, R-2): роли — данные. Строки — разделы каталога по модулям, столбцы —
 * роли компании; системные роли («Администратор», «Директор») только для чтения. Выбранная роль (`?role=<id>`) редактируется
 * в своём столбце и в боковом окне; «Создать роль» (`?role=new`) — с нуля или из шаблона. Перед сохранением — «Что
 * произойдёт» из предпросмотра CRM. Меняет роли администратор (раздел `admin` — полный); директор (`admin` — чтение,
 * BFF 0.4.0) видит ту же матрицу только для чтения: без кнопок создания, изменения и удаления, ячейки без выбора.
 */
export function RolesPage() {
  const { t } = useTranslation(["modules", "shell"]);
  const { me } = useAuth();
  const readOnly = !canEdit(me, "admin");
  const title = t("modules:admin.roles.title");
  useDocumentTitle(title);
  return (
    <RolesEditorPage
      title={title}
      selfRoleIds={me.roles.map((r) => r.id)}
      readOnly={readOnly}
      limit={me.is_owner === true ? null : me.resources}
    />
  );
}

const LEVEL_RANK: Record<string, number> = { hidden: 0, read: 1, full: 2 };

/** Разделы набора, где уровень выше собственного уровня читающего (`Me.resources`). */
function sectionsAbove(
  access: Readonly<Record<string, string | undefined>>,
  limit: Readonly<Record<string, string | undefined>>,
): string[] {
  return Object.entries(access)
    .filter(
      ([key, level]) =>
        (LEVEL_RANK[level ?? "hidden"] ?? 0) > (LEVEL_RANK[limit[key] ?? "hidden"] ?? 0),
    )
    .map(([key]) => key);
}

function RolesEditorPage({
  title,
  selfRoleIds,
  readOnly,
  limit,
}: {
  title: string;
  selfRoleIds: string[];
  readOnly: boolean;
  /**
   * Уровни читающего по разделам (`Me.resources`) — выше них в выборе уровня затенено. `null` — ограничения нет: роль
   * «Администратор» (владелец платформы) выдаёт любое, а его собственные разделы каталога лидов и т. п. не перечисляют.
   */
  limit: Readonly<Record<string, AccessLevel | undefined>> | null;
}) {
  const { t } = useTranslation(["modules", "shell"]);
  const { message } = App.useApp();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { wide } = useViewport();
  const [params] = useSearchParams();
  const list = useListRoles();
  const roles = useMemo(() => list.data?.items ?? [], [list.data]);
  const selectedId = params.get("role");
  const selected = roles.find((role) => role.id === selectedId) ?? null;
  // Подсказка сервера: набор держит сотрудник выше вашего уровня (`can_edit = false`) — менять его нельзя до нажатия
  const locked = selected !== null && !selected.system && selected.can_edit === false;
  const lockedNoteId = "role-locked-note";
  // Причина — текст того же отказа сервера: набор сам выше вашего уровня (`grant`) либо его держит сотрудник выше (`holder`)
  const above =
    selected !== null && locked && limit !== null ? sectionsAbove(selected.access, limit) : [];
  const lockedReason = locked
    ? above.length > 0
      ? grantExceedsText(
          t,
          above,
          [],
          Object.fromEntries(above.map((key) => [key, selected.access[key] ?? ""])),
        )
      : t("admin.org.errors.GRANT_HOLDER")
    : undefined;
  const creating = !readOnly && selectedId === NEW_ROLE;

  // Черновик выбранной изменяемой роли (или новой): сбрасывается при выборе другой роли. Только просмотр — без черновика.
  const base: RoleDraft | null = readOnly
    ? null
    : creating
      ? newDraft(null)
      : selected && !selected.system
        ? draftOf(selected)
        : null;
  const baseKey = creating
    ? NEW_ROLE
    : selected
      ? `${selected.id}:${selected.updated_at}:${String(selected.version)}`
      : "";
  // Черновик привязан к ключу роли: выбрали другую роль (или роль сохранили) — черновик берётся заново (React:
  // «изменение состояния при смене входных данных» прямо при отрисовке, без эффекта).
  const [state, setState] = useState<{ key: string; draft: RoleDraft | null }>({
    key: baseKey,
    draft: base,
  });
  let current = state.draft;
  if (state.key !== baseKey) {
    setState({ key: baseKey, draft: base });
    current = base;
  }
  const setDraft = (next: RoleDraft) => {
    setState({ key: baseKey, draft: next });
  };

  const href = (id: string | null) => {
    const next = new URLSearchParams({ panel: "open", tab: "role" });
    if (id) next.set("role", id);
    return `${PATH}?${next.toString()}`;
  };
  const select = (id: string) => {
    void navigate(href(id));
  };
  const closeEditor = () => {
    void navigate(`${PATH}?panel=${wide ? "open" : "closed"}`, { replace: true });
  };

  const refresh = (roleId?: string) => {
    void queryClient.invalidateQueries({ queryKey: getListRolesQueryKey() });
    void queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() });
    if (roleId && selfRoleIds.includes(roleId)) {
      void queryClient.invalidateQueries({ queryKey: getGetMeQueryKey() });
      void queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
    }
  };
  const create = useCreateRole({
    mutation: {
      onSuccess: (role) => {
        refresh();
        void message.success(t("modules:admin.roles.createdToast", { name: role.name }));
        void navigate(href(role.id), { replace: true });
      },
    },
  });
  const stepUp = useStepUp();
  const update = useUpdateRole({
    mutation: {
      onSuccess: (role) => {
        refresh(role.id);
        void message.success(t("modules:admin.roles.savedToast"));
      },
    },
  });
  const remove = useDeleteRole({
    mutation: {
      onSuccess: () => {
        refresh();
        void message.success(t("modules:admin.roles.deletedToast"));
        closeEditor();
      },
    },
  });
  // Ошибки прошлой роли не переходят к следующей.
  const { reset: resetCreate } = create;
  const { reset: resetUpdate } = update;
  const { reset: resetRemove } = remove;
  useEffect(() => {
    resetCreate();
    resetUpdate();
    resetRemove();
  }, [selectedId, resetCreate, resetUpdate, resetRemove]);

  const save = () => {
    if (!current) return;
    if (creating) {
      create.mutate({
        data: {
          name: current.name.trim(),
          description: current.description.trim(),
          access: current.access,
          restricted_fields: current.restricted_fields,
        },
      });
      return;
    }
    if (!selected || !base) return;
    const changes = changesOf(base, current);
    update.mutate(
      {
        id: selected.id,
        data: {
          version: selected.version,
          ...(changes.name ? { name: current.name.trim() } : {}),
          ...(changes.description ? { description: current.description.trim() } : {}),
          ...(changes.access ? { access: current.access } : {}),
          ...(changes.fields ? { restricted_fields: current.restricted_fields } : {}),
        },
      },
      // Правка, поднимающая строку держателя, требует свежий код (ДВ-4б): окно просит код и повторяет
      {
        onError: (error) => {
          stepUp.ask(error, save);
        },
      },
    );
  };

  const columns: MatrixColumn[] = [
    ...roles.map((role) =>
      current && role.id === selectedId
        ? {
            id: role.id,
            name: role.name,
            system: role.system,
            access: current.access,
            restricted_fields: current.restricted_fields,
          }
        : {
            id: role.id,
            name: role.name,
            system: role.system,
            access: role.access,
            restricted_fields: role.restricted_fields,
          },
    ),
    // Роль уже создана (ответ получен), а адрес ещё `?role=new`: столбец черновика убираем сразу, иначе пока переход
    // не применился, в матрице на миг два столбца с одним названием (созданная роль из списка и черновик).
    ...(creating && current && !create.isSuccess
      ? [
          {
            id: NEW_ROLE,
            name: current.name.trim() || t("modules:admin.roles.new.title"),
            system: false,
            access: current.access,
            restricted_fields: current.restricted_fields,
          },
        ]
      : []),
  ];

  let body;
  if (list.isPending) {
    body = <Skeleton active paragraph={{ rows: 10 }} title={false} />;
  } else if (list.isError) {
    body = (
      <EmptyState
        title={t("modules:admin.roles.loadError.title")}
        text={t("modules:admin.roles.loadError.text")}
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
    );
  } else {
    body = (
      <RoleMatrix
        columns={columns}
        selectedId={selectedId}
        onSelect={select}
        draft={current}
        onDraft={setDraft}
        locked={locked}
        lockedNoteId={lockedNoteId}
        limit={limit}
      />
    );
  }

  let panel = null;
  if (creating && current) {
    panel = (
      <RoleEditor
        key={NEW_ROLE}
        role={null}
        base={newDraft(null)}
        draft={current}
        onDraft={setDraft}
        onReset={closeEditor}
        onSave={save}
        saving={create.isPending}
        saveError={create.error}
        onReload={() => undefined}
        onDelete={() => undefined}
        deleting={false}
        deleteError={null}
      />
    );
  } else if (selected && (readOnly || selected.system)) {
    panel = <SystemRoleCard role={selected} readOnly={readOnly} />;
  } else if (selected && base && current) {
    panel = (
      <RoleEditor
        key={selected.id}
        role={selected}
        base={base}
        draft={current}
        onDraft={setDraft}
        onReset={() => {
          setDraft(base);
        }}
        onSave={save}
        saving={update.isPending}
        saveError={isStepUpError(update.error) ? null : update.error}
        onReload={() => {
          update.reset();
          refresh();
          void list.refetch();
        }}
        onDelete={() => {
          remove.mutate({ id: selected.id });
        }}
        deleting={remove.isPending}
        deleteError={remove.error}
        holders={<RoleHolders roleId={selected.id} />}
        locked={locked}
        lockedNoteId={lockedNoteId}
        lockedReason={lockedReason}
      />
    );
  } else if (selectedId && !list.isPending) {
    panel = (
      <EmptyState
        level={3}
        compact
        title={t("modules:admin.roles.notFound.title")}
        text={t("modules:admin.roles.notFound.text")}
      />
    );
  }

  return (
    <PageFrame layout="registry">
      {stepUp.dialog}
      <PageHeader
        title={title}
        extra={
          <div className="pf-roles-legend" style={{ justifyContent: "flex-end" }}>
            {readOnly ? (
              <StatusTag tone="default">
                <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                  <LockIcon size={12} />
                  {t("modules:admin.roles.viewOnly")}
                </span>
              </StatusTag>
            ) : null}
            <span>
              <LevelMark level="full" />
              <span aria-hidden="true">{t("modules:admin.roles.level.full")}</span>
            </span>
            <span>
              <LevelMark level="read" />
              <span aria-hidden="true">{t("modules:admin.roles.level.read")}</span>
            </span>
            <span>
              <LevelMark level={undefined} />
              <span aria-hidden="true">{t("modules:admin.roles.level.hidden")}</span>
            </span>
            {readOnly ? null : (
              <Button
                icon={<PlusIcon />}
                onClick={() => {
                  select(NEW_ROLE);
                }}
                disabled={creating}
              >
                {t("modules:admin.roles.create")}
              </Button>
            )}
          </div>
        }
      />
      <Card styles={{ body: { padding: 0 } }}>{body}</Card>
      {panel ? <PanelPortal tab="role">{panel}</PanelPortal> : null}
      {selected ? (
        <PanelPortal tab="employees">
          <RoleEmployees role={selected} readOnly={readOnly} />
        </PanelPortal>
      ) : null}
      {selected ? (
        <PanelPortal tab="journal">
          <RoleJournal key={selected.id} role={selected} />
        </PanelPortal>
      ) : null}
    </PageFrame>
  );
}
