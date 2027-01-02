import { useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Dropdown, Input, Skeleton, Tabs, Tag } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";

import { canEdit, canSee, levelOf } from "../../../app/access";
import { invalidateClientPeople, invalidateCounterpartyTables } from "./invalidate";
import { useAuth } from "../../../app/auth/useAuth";
import { useViewport } from "../../../app/shell/useViewport";
import { ApiError } from "../../../shared/api/errors";
import type {
  CounterpartyCard as Card,
  CounterpartyRoleInRole,
  NotClientPlan,
} from "../../../shared/api/generated/model";
import {
  getGetCounterpartyByClientQueryKey,
  getListBankChangeRequestsQueryKey,
  useListBankChangeRequests,
  getGetCounterpartyQueryKey,
  getGetSupplierCabinetAccessQueryKey,
  getListCatalogSuppliersQueryKey,
  getGetCounterpartyNotClientPlanQueryKey,
  getListCounterpartyPeopleQueryKey,
  getListCrmClientsQueryKey,
  useGetCounterparty,
  useGetCounterpartyByClient,
  useGetCounterpartyNotClientPlan,
  useListCounterpartyHandedLeads,
  useSetCounterpartyNotClient,
  useClearCounterpartyDoNotWork,
  useClearCounterpartyTest,
  useSetCounterpartyTest,
  useDeleteContactPhoto,
  useEditCounterpartyContact,
  useDeleteCounterpartyLogo,
  useSetCounterpartyDoNotWork,
  useSetCounterpartyRole,
  useUpdateCounterpartyRequisites,
  useSetContactCabinetRight,
  useUploadContactPhoto,
  useUploadCounterpartyLogo,
} from "../../../shared/api/generated/platform-bff";
import { RecordHistory, type RecordHistoryEntry } from "../../../shared/ui/RecordHistory";
import { PictureEdit } from "../../../features/picture-edit/PictureEdit";
import { companyToday } from "../../../shared/lib/dates";
import { useFormat } from "../../../shared/lib/useFormat";
import { ContactRightSwitch } from "../../../shared/ui/ContactRightSwitch";
import { DateField } from "../../../shared/ui/DateField";
import { Dialog } from "../../../shared/ui/Dialog";
import { DoNotWorkStrip } from "../../../shared/ui/DoNotWorkStrip";
import { PersonCell } from "../../../shared/ui/EntityCell";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { ChevronDownIcon } from "../../../shared/ui/lucide";
import { ActionRow, ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { isThrottled, retryThrottled } from "../../../shared/api/throttle";
import { ThrottledState } from "../../../shared/ui/ThrottleState";
import { PartnerCard } from "../../erp/catalog/PartnerCard";
import { ClientPanel } from "./ClientPanel";
import { ContactEditor, type EditedContact } from "./ContactEditor";
import { PartnerAccountSheet } from "./PartnerAccountSheet";

import "./counterparty.css";

type Part = "overview" | "client" | "supplier" | "history";
const EDITABLE: readonly CounterpartyRoleInRole[] = ["supplier", "manufacturer"];
// «+ Клиент»: роль клиента можно только дать; снять ошибочную — «Не клиент»
const GRANTABLE: readonly CounterpartyRoleInRole[] = ["client"];
const ROLE_ORDER = ["client", "supplier", "manufacturer", "partner", "organization"] as const;

/**
 * Карточка контрагента — одна компания во всех ролях (ADR-0028, СУЩ-2.5; макет «Контрагент», лист 2). Открывается и по
 * клиенту CRM (`?client=`), и по компании ERP (`?partner=`): шапка, роли-отметки и «Обзор» (люди, счета, бренды) общие,
 * «Заявки и проекты» и «Товары поставщика» — вкладки той же карточки. Клиент CRM, которого ещё нет в ERP, показывается
 * прежней карточкой клиента: компании, к которой относятся роли, пока нет.
 */
export function CounterpartyCard({
  clientId,
  companyId,
  onClose,
}: {
  clientId?: number | null;
  companyId?: string | null;
  onClose: () => void;
}) {
  const byCompany = useGetCounterparty(companyId ?? "", {
    query: { enabled: Boolean(companyId), retry: retryThrottled },
  });
  const byClient = useGetCounterpartyByClient(String(clientId ?? ""), {
    query: { enabled: !companyId && clientId != null, retry: retryThrottled },
  });
  const query = companyId ? byCompany : byClient;
  // `?part=client` (подсказка «Пригласить в Кабинет» в КП) — открыть вкладку «Клиент», где приглашение
  const [params] = useSearchParams();
  const wantsClient = params.get("part") === "client";

  if (query.isPending) return <Skeleton active paragraph={{ rows: 6 }} title={false} />;
  if (isThrottled(query.error) && !query.data) {
    return <ThrottledState error={query.error} retry={query.refetch} />;
  }
  if (!query.data || (query.isError && !isThrottled(query.error))) {
    // Клиент CRM ещё не передан в ERP (или сотруднику компании ERP не видны): карточка клиента как есть
    if (clientId != null) return <ClientPanel key={clientId} id={clientId} onClose={onClose} />;
    if (companyId) return <PartnerCard key={companyId} id={companyId} />;
    return null;
  }
  return (
    <Loaded
      key={query.data.id}
      card={query.data}
      clientId={clientId ?? query.data.crm_client_id}
      entry={companyId && !wantsClient ? "supplier" : "client"}
      onClose={onClose}
    />
  );
}

interface CardAction {
  key: string;
  label: string;
  title?: string;
  loading?: boolean;
  run: () => void;
}

/** Действия шапки карточки: больше двух на телефоне в одну строку не помещаются — главное и «Ещё». */
function CardActions({ actions }: { actions: readonly CardAction[] }) {
  const { t } = useTranslation("leads");
  const { mobile } = useViewport();
  const [first, ...others] = actions;
  const folded = mobile && actions.length > 2;
  const button = (action: CardAction) => (
    <Button
      key={action.key}
      title={action.title}
      loading={action.loading === true}
      onClick={action.run}
    >
      {action.label}
    </Button>
  );
  if (!folded || !first) return <ActionRow>{actions.map(button)}</ActionRow>;
  return (
    <ActionRow pairs>
      {button(first)}
      <Dropdown
        trigger={["click"]}
        placement="bottomRight"
        autoFocus
        menu={{
          items: others.map((action) => ({
            key: action.key,
            label: action.label,
            title: action.title,
            disabled: action.loading === true,
          })),
          onClick: ({ key }) => {
            others.find((action) => action.key === key)?.run();
          },
        }}
      >
        <Button loading={others.some((action) => action.loading === true)}>
          {t("actions.more")} <ChevronDownIcon />
        </Button>
      </Dropdown>
    </ActionRow>
  );
}

function Loaded({
  card,
  clientId,
  entry,
  onClose,
}: {
  card: Card;
  clientId: number | null;
  entry: Part;
  onClose: () => void;
}) {
  const { t } = useTranslation("clients");
  const { dash } = useFormat();
  const { me } = useAuth();
  const queryClient = useQueryClient();
  const seesClients = canSee(me, { resource: "crm.clients" });
  const seesStock = canSee(me, { resource: "erp.stock" });
  const editable = canEdit(me, "erp.stock");
  // СУЩ-2.7: реквизиты ведёт ERP — правит менеджер клиентов или снабжение (в ERP — право роли)
  const requisitesEditable = canEdit(me, "crm.clients") || editable;
  const [editing, setEditing] = useState(false);
  const [marking, setMarking] = useState(false);
  // КОНТР-1б: раздел клиента — только пока компания клиент (роль ERP), а не пока в CRM есть строка
  const hasClient = seesClients && clientId !== null && card.roles.client;
  const hasSupplier = seesStock && (card.roles.supplier || card.roles.manufacturer);
  const first: Part =
    entry === "client" && hasClient
      ? "client"
      : entry === "supplier" && hasSupplier
        ? "supplier"
        : "overview";
  const [part, setPart] = useState<Part>(first);

  const store = (next: Card) => {
    queryClient.setQueryData(getGetCounterpartyQueryKey(card.id), next);
    if (clientId !== null) {
      queryClient.setQueryData(getGetCounterpartyByClientQueryKey(String(clientId)), next);
    }
  };
  // Х-8: отметка видна в списке («Не работаем») — списки клиентов и партнёров перечитываются
  const refreshLists = () => {
    void queryClient.invalidateQueries({ queryKey: getListCrmClientsQueryKey() });
    void queryClient.invalidateQueries({ queryKey: getListCatalogSuppliersQueryKey() });
    invalidateCounterpartyTables(queryClient);
  };
  const setRole = useSetCounterpartyRole({ mutation: { onSuccess: store } });
  // ЕД-5: логотип в шапке; список клиентов перечитывается, чтобы строка получила новый адрес с версией
  const uploadLogo = useUploadCounterpartyLogo({
    mutation: {
      onSuccess: (next) => {
        store(next);
        refreshLists();
      },
    },
  });
  const deleteLogo = useDeleteCounterpartyLogo({
    mutation: {
      onSuccess: (next) => {
        store(next);
        refreshLists();
      },
    },
  });
  const { message } = App.useApp();
  // Х-8: «Снова работать» — обратимое действие, без вопроса; «Не работать» просит причину
  const clearMark = useClearCounterpartyDoNotWork({
    mutation: {
      onSuccess: (next) => {
        store(next);
        refreshLists();
        void message.success(t("counterparty.doNotWork.cleared"));
      },
    },
  });
  // ТЕСТ-1: «Тестовая» — обратимая отметка, без вопроса; вопрос только когда у компании есть открытые заявки
  const [testAsk, setTestAsk] = useState<number | null>(null);
  const markTest = useSetCounterpartyTest({
    mutation: {
      onSuccess: (next) => {
        store(next);
        setTestAsk(null);
        refreshLists();
        void message.success(t("counterparty.test.marked"));
      },
    },
  });
  const clearTest = useClearCounterpartyTest({
    mutation: {
      onSuccess: (next) => {
        store(next);
        refreshLists();
        void message.success(t("counterparty.test.cleared"));
      },
    },
  });
  const conflict = setRole.error instanceof ApiError && setRole.error.status === 409;
  // КОНТР-1б: «Не клиент» — одно действие на месте; предупреждение показывается только когда в компании есть настоящая
  // история (КП, договоры, счета): тогда решает сотрудник, действие не блокируется
  const [warn, setWarn] = useState<NotClientPlan | null>(null);
  // план читается сразу: «Не клиент» нужен и при выключенной роли, пока осталась клиентская запись или заявка
  const notClientPlan = useGetCounterpartyNotClientPlan(card.id, {
    query: { enabled: requisitesEditable, retry: false },
  });
  const showNotClient =
    requisitesEditable &&
    (card.roles.client ||
      notClientPlan.data?.has_client_record === true ||
      (notClientPlan.data?.requests_to_close.length ?? 0) > 0);
  const notClient = useSetCounterpartyNotClient({
    mutation: {
      onSuccess: (done) => {
        store(done.card);
        setWarn(null);
        setPart("overview");
        refreshLists();
        void queryClient.invalidateQueries({ queryKey: getListCounterpartyPeopleQueryKey() });
        void queryClient.invalidateQueries({
          queryKey: getGetCounterpartyNotClientPlanQueryKey(card.id),
        });
        void queryClient.invalidateQueries({
          queryKey: getGetSupplierCabinetAccessQueryKey(card.id),
        });
        void message.success(
          t("counterparty.notClient.done", { count: done.result.requests_closed.length }),
        );
      },
    },
  });
  const startNotClient = () => {
    void notClientPlan.refetch().then((plan) => {
      if (plan.data?.has_history || (plan.data?.requests_to_close.length ?? 0) > 0)
        setWarn(plan.data ?? null);
      else notClient.mutate({ id: card.id });
    });
  };
  const startTest = () => {
    void notClientPlan.refetch().then((plan) => {
      const open =
        (plan.data?.requests_to_close.length ?? 0) + (plan.data?.requests_kept.length ?? 0);
      if (open > 0) setTestAsk(open);
      else markTest.mutate({ id: card.id });
    });
  };
  const roleText = (role: (typeof ROLE_ORDER)[number]): string => {
    const state = card.role_states.find((r) => r.role === role);
    if (role === "client") return t("counterparty.roleState.client.active");
    if (role === "partner" && state) {
      const kind = state.kind ? `, ${t(`counterparty.partnerKind.${state.kind}`)}` : "";
      return `${t("counterparty.roleState.partner.label")}${kind} — ${t(`counterparty.roleState.partner.${state.state}`)}`;
    }
    return t(`counterparty.roles.${role}`);
  };

  // LEAD-CLOSE-2: лиды, которые партнёру передали («Закрыть» → «Передан партнёру»); вкладка есть, пока есть записи
  const handed = useListCounterpartyHandedLeads(card.id, {
    query: { enabled: card.roles.partner && canSee(me, { resource: "crm.leads" }), retry: false },
  });
  const history: RecordHistoryEntry[] = (handed.data?.items ?? []).map((row) => ({
    at: row.handed_at,
    by: "",
    action: (
      <Link to={`/crm/leads?lead=${row.lead}&panel=open&tab=dialog`}>
        {t("counterparty.history.handed", { lead: row.lead, name: row.name })}
      </Link>
    ),
    comment: row.comment ?? null,
  }));
  const items = [
    {
      key: "overview",
      label: t("counterparty.tabs.overview"),
      children: <Overview card={card} editable={requisitesEditable} onChanged={store} />,
    },
    ...(hasClient
      ? [
          {
            key: "client",
            label: t("counterparty.tabs.client"),
            children: <ClientPanel key={clientId} id={clientId} onClose={onClose} embedded />,
          },
        ]
      : []),
    ...(hasSupplier
      ? [
          {
            key: "supplier",
            label: t("counterparty.tabs.supplier"),
            children: <PartnerCard key={card.id} id={card.id} embedded />,
          },
        ]
      : []),
    ...(history.length > 0
      ? [
          {
            key: "history",
            label: t("counterparty.tabs.history"),
            children: <RecordHistory entries={history} label={t("counterparty.history.label")} />,
          },
        ]
      : []),
  ];

  // Действия шапки одним набором: в ряд на компьютере, на телефоне — главное и «Ещё»
  const actions: CardAction[] = [
    {
      key: "requisites",
      label: t("counterparty.requisites.edit"),
      run: () => {
        setEditing(true);
      },
    },
    ...(showNotClient
      ? [
          {
            key: "not-client",
            label: t("counterparty.notClient.action"),
            title: t("counterparty.notClient.hint"),
            loading: notClientPlan.isRefetching || notClient.isPending,
            run: startNotClient,
          },
        ]
      : []),
    card.do_not_work
      ? {
          key: "do-not-work-clear",
          label: t("counterparty.doNotWork.clear"),
          loading: clearMark.isPending,
          run: () => {
            clearMark.mutate({ id: card.id });
          },
        }
      : {
          key: "do-not-work-set",
          label: t("counterparty.doNotWork.set"),
          run: () => {
            setMarking(true);
          },
        },
    card.is_test
      ? {
          key: "test-clear",
          label: t("counterparty.test.clear"),
          loading: clearTest.isPending,
          run: () => {
            clearTest.mutate({ id: card.id });
          },
        }
      : {
          key: "test-set",
          label: t("counterparty.test.set"),
          loading: notClientPlan.isRefetching || markTest.isPending,
          run: startTest,
        },
  ];

  // Метка роли стоит рядом с ИНН; переключатели ролей — отдельным рядом под шапкой
  const canToggleRoles =
    editable &&
    ROLE_ORDER.some(
      (role) => EDITABLE.some((code) => code === role) || GRANTABLE.some((code) => code === role),
    );
  const roles = (
    <ul className="pf-cp-roles" aria-label={t("counterparty.roles.label")}>
      {ROLE_ORDER.map((role) => {
        const on =
          role === "partner"
            ? card.role_states.some((r) => r.role === "partner")
            : card.roles[role];
        const grantable = editable && !on && GRANTABLE.some((code) => code === role);
        const togglable = (editable && EDITABLE.some((code) => code === role)) || grantable;
        if (!on && !togglable) return null;
        const name = roleText(role);
        return (
          <li key={role}>
            {togglable ? (
              <Button
                size="small"
                shape="round"
                type={on ? "primary" : "default"}
                ghost={on}
                aria-pressed={on}
                loading={setRole.isPending && setRole.variables.data.role === role}
                onClick={() => {
                  setRole.mutate({
                    id: card.id,
                    data: { role: role as CounterpartyRoleInRole, on: !on },
                  });
                }}
              >
                {on ? `✓ ${name}` : `+ ${name}`}
              </Button>
            ) : (
              <Tag>{name}</Tag>
            )}
          </li>
        );
      })}
    </ul>
  );

  return (
    <div className="pf-cp">
      <div className="pf-cp-head">
        <div className="pf-cp-logo">
          <PictureEdit
            kind="company"
            name={card.name}
            src={card.logo_url}
            size={56}
            editable={requisitesEditable}
            onSave={(file) => uploadLogo.mutateAsync({ id: card.id, data: { file } })}
            onRemove={() => deleteLogo.mutateAsync({ id: card.id })}
          />
        </div>
        <div className="pf-cp-title">
          <h3 className="pf-fp-title">{card.name}</h3>
          {card.is_test ? (
            <Tag title={t("counterparty.test.hint")}>{t("counterparty.test.mark")}</Tag>
          ) : null}
        </div>
        <div className="pf-cp-title">
          <span className="pf-hint">
            {[card.inn ? `${t("card.inn")} ${card.inn}` : null, card.legal_address]
              .filter(Boolean)
              .join(" · ") || dash}
          </span>
          {canToggleRoles ? null : roles}
        </div>
      </div>
      {canToggleRoles ? roles : null}
      {requisitesEditable ? <CardActions actions={actions} /> : null}
      <DoNotWorkStrip mark={card.do_not_work} />
      {clearTest.isError || markTest.isError ? (
        <Alert type="error" showIcon role="alert" message={t("counterparty.test.failed")} />
      ) : null}
      {testAsk !== null ? (
        <Dialog
          title={t("counterparty.test.title")}
          okLabel={t("counterparty.test.ok")}
          cancelLabel={t("counterparty.test.cancel")}
          loading={markTest.isPending}
          onOk={() => {
            markTest.mutate({ id: card.id });
          }}
          onCancel={() => {
            setTestAsk(null);
          }}
        >
          <p>{t("counterparty.test.ask", { open: testAsk })}</p>
        </Dialog>
      ) : null}
      {clearMark.isError ? (
        <Alert type="error" showIcon role="alert" message={t("counterparty.doNotWork.failed")} />
      ) : null}
      {marking ? (
        <DoNotWorkDialog
          card={card}
          onSaved={(next) => {
            store(next);
            refreshLists();
            setMarking(false);
          }}
          onCancel={() => {
            setMarking(false);
          }}
        />
      ) : null}
      {editing ? (
        <RequisitesSheet
          card={card}
          onSaved={(next) => {
            store(next);
            setEditing(false);
          }}
          onCancel={() => {
            setEditing(false);
          }}
        />
      ) : null}
      {notClientPlan.isError || notClient.isError ? (
        <Alert type="error" showIcon role="alert" message={t("counterparty.notClient.failed")} />
      ) : null}
      {warn ? (
        <Dialog
          title={t("counterparty.notClient.title")}
          okLabel={t(
            warn.has_history ? "counterparty.notClient.confirm" : "counterparty.notClient.apply",
          )}
          cancelLabel={t("counterparty.notClient.cancel")}
          danger
          loading={notClient.isPending}
          onOk={() => {
            notClient.mutate({ id: card.id });
          }}
          onCancel={() => {
            setWarn(null);
          }}
        >
          <p>
            {t(warn.has_history ? "counterparty.notClient.ask" : "counterparty.notClient.text")}
          </p>
          {warn.has_history ? (
            <p>
              {t("counterparty.notClient.history", {
                quotes: warn.history.quotes_sent,
                contracts: warn.history.contracts,
                invoices: warn.history.invoices,
                projects: warn.history.projects,
              })}
            </p>
          ) : null}
          {warn.requests_kept.length > 0 ? (
            <p>{t("counterparty.notClient.kept", { list: warn.requests_kept.join(", ") })}</p>
          ) : null}
          {warn.requests_to_close.length > 0 ? (
            <p>{t("counterparty.notClient.close", { list: warn.requests_to_close.join(", ") })}</p>
          ) : null}
        </Dialog>
      ) : null}
      {setRole.isError ? (
        <Alert
          type="error"
          showIcon
          role="alert"
          message={t(conflict ? "counterparty.roles.inUse" : "counterparty.roles.failed")}
        />
      ) : null}
      <Tabs
        className="pf-cp-tabs"
        size="small"
        activeKey={part}
        onChange={(key) => {
          setPart(key as Part);
        }}
        items={items}
      />
    </div>
  );
}

function TermTag({ state }: { state: "open" | "renews" | "ends" | "expired" }) {
  const { t } = useTranslation("clients");
  const label = t(`counterparty.term.state.${state}`);
  if (state === "renews") return <StatusTag tone="green">{label}</StatusTag>;
  if (state === "ends") return <StatusTag tone="default">{label}</StatusTag>;
  if (state === "expired")
    return (
      <StatusTag kind="due" status="overdue">
        {label}
      </StatusTag>
    );
  return <StatusTag tone="default">{label}</StatusTag>;
}

function Overview({
  card,
  editable,
  onChanged,
}: {
  card: Card;
  editable: boolean;
  onChanged: (next: Card) => void;
}) {
  const { t } = useTranslation("clients");
  const { date: formatDate, dash } = useFormat();
  const { me } = useAuth();
  const queryClient = useQueryClient();
  // ПАРТНЁР-ЗАМЕЧАНИЯ: счёт партнёра со слов вносит снабжение (в ERP — `supply.manage`)
  const canRecordAccount = canEdit(me, "erp.stock");
  // КЛИЕНТ-ЗАМЕЧАНИЯ: счёт клиента со слов вносит менеджер (в ERP — `deal.manage`)
  const canRecordClientAccount = canEdit(me, "crm.clients");
  // Счёт со слов не действует, пока его не подтвердил бухгалтер: тот, кто его записал, видит «На проверке» (очередь читает и менеджер)
  const pendingChanges = useListBankChangeRequests(
    { status: "pending" },
    { query: { enabled: levelOf(me, "eds.payments") !== undefined } },
  );
  const pendingAccounts = (pendingChanges.data?.items ?? []).filter(
    (item) => item.company_id === card.id && item.status === "pending",
  );
  const [addingAccount, setAddingAccount] = useState<"partner" | "client" | null>(null);
  // СУЩ-3: фото контакта — тот же запрос и то же право, что у реквизитов; карточка получает новый адрес с версией
  const upload = useUploadContactPhoto();
  const remove = useDeleteContactPhoto();
  const right = useSetContactCabinetRight();
  const isClient = card.roles.client;
  // КОНТ-1: правка e-mail, телефона и должности контакта клиента; `?contact=` (из подсказки КП) открывает форму сразу
  const [params] = useSearchParams();
  const [editingId, setEditingId] = useState<string | null>(() => {
    const wanted = params.get("contact");
    return wanted && card.people.some((p) => p.id === wanted) ? wanted : null;
  });
  const contactsEditable = isClient && editable;
  const setEdited = (personId: string, done: EditedContact) => {
    onChanged({
      ...card,
      people: card.people.map((p) =>
        p.id === personId
          ? { ...p, position: done.position, has_email: done.has_email, has_phone: done.has_phone }
          : p,
      ),
    });
    setEditingId(null);
    invalidateClientPeople(queryClient);
  };
  // «Главный» контакт — получатель КП, если у сделки контакта нет; у компании он один (прежний снимается)
  const primary = useEditCounterpartyContact();
  const quotes = useQueryClient();
  const makePrimary = (personId: string) => {
    primary.mutate(
      { id: personId, data: { is_primary: true } },
      {
        onSuccess: () => {
          onChanged({
            ...card,
            people: card.people.map((p) => ({ ...p, is_primary: p.id === personId })),
          });
          // Получатель КП берётся из контактов: карточки КП перечитываются, окно отправки видит нового главного
          invalidateClientPeople(queryClient);
          void quotes.invalidateQueries({
            predicate: (q) =>
              typeof q.queryKey[0] === "string" && q.queryKey[0].startsWith("/api/v1/eds/quotes/"),
          });
        },
      },
    );
  };
  const setRight = (personId: string, canAct: boolean) => {
    right.mutate(
      { id: personId, data: { can_act: canAct } },
      {
        onSuccess: (done) => {
          onChanged({
            ...card,
            people: card.people.map((p) =>
              p.id === personId ? { ...p, can_act: done.can_act } : p,
            ),
          });
        },
      },
    );
  };
  const setPhoto = (personId: string, photoUrl: string | null) => {
    onChanged({
      ...card,
      people: card.people.map((p) => (p.id === personId ? { ...p, photo_url: photoUrl } : p)),
    });
  };
  return (
    <div className="pf-fp-stack">
      <section className="pf-fp-block" aria-labelledby={`pf-cp-${card.id}-people`}>
        <h4 id={`pf-cp-${card.id}-people`}>{t("counterparty.people.title")}</h4>
        {card.people.length ? (
          <ul className="pf-cp-list pf-cp-people">
            {card.people.map((person) => (
              <li key={person.id}>
                <PersonCell
                  name={person.name}
                  photoUrl={person.photo_url}
                  size={32}
                  picture={
                    editable ? (
                      <PictureEdit
                        kind="person"
                        name={person.name}
                        src={person.photo_url}
                        size={32}
                        editable
                        onSave={(file) =>
                          upload.mutateAsync({ id: person.id, data: { file } }).then((next) => {
                            setPhoto(person.id, next.photo_url);
                          })
                        }
                        onRemove={() =>
                          remove.mutateAsync({ id: person.id }).then(() => {
                            setPhoto(person.id, null);
                          })
                        }
                      />
                    ) : undefined
                  }
                  caption={[
                    person.position,
                    person.is_primary ? t("counterparty.people.primary") : null,
                    person.has_cabinet ? t("counterparty.people.cabinet") : null,
                    isClient && !person.has_email ? t("counterparty.people.noEmail") : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                />
                {contactsEditable && editingId !== person.id ? (
                  <div className="pf-cp-person-actions">
                    <Button
                      type="link"
                      size="small"
                      aria-label={t(
                        person.has_email
                          ? "counterparty.people.editNamed"
                          : "counterparty.people.addEmailNamed",
                        { name: person.name },
                      )}
                      onClick={() => {
                        setEditingId(person.id);
                      }}
                    >
                      {person.has_email
                        ? t("counterparty.people.edit")
                        : t("counterparty.people.addEmail")}
                    </Button>
                    {!person.is_primary ? (
                      <Button
                        type="link"
                        size="small"
                        loading={primary.isPending && primary.variables.id === person.id}
                        aria-label={t("counterparty.people.makePrimaryNamed", {
                          name: person.name,
                        })}
                        onClick={() => {
                          makePrimary(person.id);
                        }}
                      >
                        {t("counterparty.people.makePrimary")}
                      </Button>
                    ) : null}
                  </div>
                ) : null}
                {contactsEditable && editingId === person.id ? (
                  <ContactEditor
                    personId={person.id}
                    name={person.name}
                    position={person.position}
                    onSaved={(done) => {
                      setEdited(person.id, done);
                    }}
                    onCancel={() => {
                      setEditingId(null);
                    }}
                  />
                ) : null}
                {isClient ? (
                  <ContactRightSwitch
                    checked={person.can_act}
                    editable={editable}
                    pending={right.isPending && right.variables.id === person.id}
                    label={t("counterparty.people.canAct")}
                    ariaLabel={t("counterparty.people.canActNamed", { name: person.name })}
                    error={
                      right.isError && right.variables.id === person.id ? (
                        <ErrorNote message={t("counterparty.people.canActFailed")} />
                      ) : null
                    }
                    onChange={(on) => {
                      setRight(person.id, on);
                    }}
                  />
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="pf-fp-sub">{t("counterparty.people.empty")}</p>
        )}
        {card.people.length && !contactsEditable ? (
          <Link className="pf-crm-link pf-focusable" to="/chats/contacts">
            {t("counterparty.people.contacts")}
          </Link>
        ) : null}
      </section>

      {card.contract_term ? (
        <section className="pf-fp-block" aria-labelledby={`pf-cp-${card.id}-term`}>
          <h4 id={`pf-cp-${card.id}-term`}>{t("counterparty.term.title")}</h4>
          <p className="pf-fp-sub" data-testid="counterparty-term">
            <TermTag state={card.contract_term.state} />{" "}
            {card.contract_term.valid_until
              ? t("counterparty.term.until", {
                  number: card.contract_term.number,
                  until: formatDate(card.contract_term.valid_until),
                })
              : t("counterparty.term.open", { number: card.contract_term.number })}
          </p>
          {card.contract_term.blocks_new_work ? (
            <p className="pf-hint" role="status">
              {t("counterparty.term.blocks")}
            </p>
          ) : null}
        </section>
      ) : null}

      <section className="pf-fp-block" aria-labelledby={`pf-cp-${card.id}-bank`}>
        <h4 id={`pf-cp-${card.id}-bank`}>{t("counterparty.accounts.title")}</h4>
        {card.bank_accounts.length ? (
          <ul className="pf-cp-list">
            {card.bank_accounts.map((account) => (
              <li key={account.id}>
                <div>
                  {account.bank_name || dash}{" "}
                  {account.is_default ? (
                    <Tag>
                      {t("counterparty.accounts.default", { currency: account.currency ?? "" })}
                    </Tag>
                  ) : (
                    <span className="pf-hint">{account.currency}</span>
                  )}
                </div>
                <div className="pf-num pf-hint">
                  {[
                    account.account,
                    account.mfo ? `${t("counterparty.accounts.mfo")} ${account.mfo}` : null,
                    account.swift ? `SWIFT ${account.swift}` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </div>
              </li>
            ))}
          </ul>
        ) : pendingAccounts.length ? null : (
          <p className="pf-fp-sub">{t("counterparty.accounts.empty")}</p>
        )}
        {pendingAccounts.length ? (
          <ul className="pf-cp-list" aria-label={t("counterparty.accounts.pendingTitle")}>
            {pendingAccounts.map((item) => (
              <li key={item.id} data-testid="counterparty-account-pending">
                <div>
                  <StatusTag kind="categoryRequest" status="pending">
                    {t("counterparty.accounts.pending")}
                  </StatusTag>
                </div>
                <div className="pf-num pf-hint">{item.new_bank_details}</div>
              </li>
            ))}
          </ul>
        ) : null}
        {card.accounts_masked && card.bank_accounts.length ? (
          <p className="pf-hint">{t("counterparty.accounts.masked")}</p>
        ) : null}
        {(card.roles.partner && canRecordAccount) ||
        (card.roles.client && canRecordClientAccount) ? (
          <ActionRow>
            {card.roles.partner && canRecordAccount ? (
              <Button
                size="small"
                onClick={() => {
                  setAddingAccount("partner");
                }}
              >
                {t("counterparty.partnerAccount.open")}
              </Button>
            ) : null}
            {card.roles.client && canRecordClientAccount ? (
              <Button
                size="small"
                onClick={() => {
                  setAddingAccount("client");
                }}
              >
                {t("counterparty.partnerAccount.open", { context: "client" })}
              </Button>
            ) : null}
          </ActionRow>
        ) : null}
        {addingAccount ? (
          <PartnerAccountSheet
            companyId={card.id}
            party={addingAccount}
            onSaved={() => {
              setAddingAccount(null);
              void queryClient.invalidateQueries({ queryKey: getListBankChangeRequestsQueryKey() });
            }}
            onCancel={() => {
              setAddingAccount(null);
            }}
          />
        ) : null}
      </section>

      {card.roles.manufacturer || card.brands.length ? (
        <section className="pf-fp-block" aria-labelledby={`pf-cp-${card.id}-brands`}>
          <h4 id={`pf-cp-${card.id}-brands`}>{t("counterparty.brands.title")}</h4>
          {card.brands.length ? (
            <ul className="pf-cp-tags" aria-label={t("counterparty.brands.title")}>
              {card.brands.map((brand) => (
                <li key={brand.id}>
                  <Tag>{brand.name}</Tag>
                </li>
              ))}
            </ul>
          ) : (
            <p className="pf-fp-sub">{t("counterparty.brands.empty")}</p>
          )}
        </section>
      ) : null}
    </div>
  );
}

/** Реквизиты контрагента (СУЩ-2.7): их ведёт ERP, клиент CRM получает снимок; форма — в выезжающей панели. */
function RequisitesSheet({
  card,
  onSaved,
  onCancel,
}: {
  card: Card;
  onSaved: (next: Card) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("clients");
  const { message } = App.useApp();
  const [name, setName] = useState(card.name);
  const [inn, setInn] = useState(card.inn ?? "");
  const [registration, setRegistration] = useState(card.registration_number ?? "");
  const [address, setAddress] = useState(card.legal_address ?? "");
  const save = useUpdateCounterpartyRequisites({
    mutation: {
      onSuccess: (next) => {
        void message.success(t("counterparty.requisites.saved"));
        onSaved(next);
      },
    },
  });
  const innValid = inn.trim() === "" || /^\d{9}$/.test(inn.trim());
  const dirty =
    name !== card.name ||
    inn !== (card.inn ?? "") ||
    registration !== (card.registration_number ?? "") ||
    address !== (card.legal_address ?? "");
  const status = save.error instanceof ApiError ? save.error.status : null;
  const error = save.error
    ? t(
        status === 409
          ? "counterparty.requisites.exists"
          : status === 403
            ? "counterparty.requisites.forbidden"
            : "counterparty.requisites.failed",
      )
    : null;
  return (
    <FormSheet
      title={t("counterparty.requisites.title")}
      submitLabel={t("counterparty.requisites.submit")}
      saving={save.isPending}
      submitDisabled={!dirty || name.trim() === "" || !innValid}
      dirty={dirty}
      layer="drawer"
      error={<ErrorNote message={error} />}
      onSubmit={() => {
        save.mutate({
          id: card.id,
          data: {
            name: name.trim(),
            inn: inn.trim() || null,
            registration_number: registration.trim() || null,
            legal_address: address.trim() || null,
          },
        });
      }}
      onCancel={onCancel}
    >
      <FormField id="cp-req-name" label={t("counterparty.requisites.name")}>
        <Input
          id="cp-req-name"
          value={name}
          maxLength={255}
          onChange={(event) => {
            setName(event.target.value);
          }}
        />
      </FormField>
      <FormField
        id="cp-req-inn"
        label={t("counterparty.requisites.inn")}
        hint={t("counterparty.requisites.innHint")}
      >
        <Input
          id="cp-req-inn"
          value={inn}
          maxLength={9}
          inputMode="numeric"
          status={innValid ? undefined : "error"}
          aria-invalid={!innValid || undefined}
          aria-describedby="cp-req-inn-hint"
          onChange={(event) => {
            setInn(event.target.value);
          }}
        />
      </FormField>
      <FormField id="cp-req-registration" label={t("counterparty.requisites.registration")}>
        <Input
          id="cp-req-registration"
          value={registration}
          maxLength={64}
          onChange={(event) => {
            setRegistration(event.target.value);
          }}
        />
      </FormField>
      <FormField id="cp-req-address" label={t("counterparty.requisites.address")}>
        <Input.TextArea
          id="cp-req-address"
          value={address}
          maxLength={1000}
          autoSize={{ minRows: 2, maxRows: 5 }}
          onChange={(event) => {
            setAddress(event.target.value);
          }}
        />
      </FormField>
    </FormSheet>
  );
}

/** «Не работать» (Х-8): причина обязательна, дата окончания — по желанию; окно по центру — две строки формы. */
function DoNotWorkDialog({
  card,
  onSaved,
  onCancel,
}: {
  card: Card;
  onSaved: (next: Card) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("clients");
  const { message } = App.useApp();
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const save = useSetCounterpartyDoNotWork({
    mutation: {
      onSuccess: (next) => {
        void message.success(t("counterparty.doNotWork.marked"));
        onSaved(next);
      },
    },
  });
  const status = save.error instanceof ApiError ? save.error.status : null;
  const error = save.error
    ? t(
        status === 403
          ? "counterparty.doNotWork.forbidden"
          : status === 422
            ? "counterparty.doNotWork.untilPast"
            : "counterparty.doNotWork.failed",
      )
    : null;
  return (
    <Dialog
      title={t("counterparty.doNotWork.title")}
      okLabel={t("counterparty.doNotWork.submit")}
      okDisabled={reason.trim() === ""}
      loading={save.isPending}
      danger
      onOk={() => {
        save.mutate({
          id: card.id,
          data: { reason: reason.trim(), until: until || null },
        });
      }}
      onCancel={onCancel}
    >
      <div className="pf-fp-stack">
        <FormField
          id="cp-dnw-reason"
          label={t("counterparty.doNotWork.reason")}
          hint={t("counterparty.doNotWork.reasonHint")}
        >
          <Input.TextArea
            id="cp-dnw-reason"
            value={reason}
            maxLength={1000}
            autoSize={{ minRows: 3, maxRows: 6 }}
            aria-describedby="cp-dnw-reason-hint"
            onChange={(event) => {
              setReason(event.target.value);
            }}
          />
        </FormField>
        <FormField id="cp-dnw-until" label={t("counterparty.doNotWork.until")}>
          <DateField
            id="cp-dnw-until"
            value={until}
            min={companyToday()}
            onChange={setUntil}
            allowClear
          />
        </FormField>
        <ErrorNote message={error} />
      </div>
    </Dialog>
  );
}
