import { useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Card, Skeleton } from "antd";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, useNavigate, useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { resetBannerHidden, useBannerHidden } from "../../../features/first-run/hidden";
import { useSetupProgress } from "../../../features/first-run/useSetupProgress";
import { PanelPortal } from "../../../app/shell/PanelSlot";
import { ERP_RECHECK } from "../../../entities/setup/recheck";
import {
  BANK_DETAILS_PATH,
  STEP_TARGET,
  WIZARD_PATH,
  type VisibleStep,
  canDoStep,
  isStepKey,
  staysOnCompany,
  stepAfter,
} from "../../../entities/setup/steps";
import type { SetupChecklist, SetupStepKey } from "../../../shared/api/generated/model";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { StatusStrip } from "../../../shared/ui/StatusStrip";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { useGetSetupCabinet, useListEmployees } from "../../../shared/api/generated/platform-bff";
import { CabinetAddress } from "../integrations/CabinetAddress";
import { CompanyStep } from "./CompanyStep";
import { ConnectionsStep } from "./ConnectionsStep";
import { ErpStep } from "./ErpStep";
import { StepPanel } from "./StepPanel";
import { StepRefusal } from "./StepRefusal";
import { PageFrame } from "../../../shared/ui/PageFrame";

import "../../../features/first-run/first-run.css";

function StepCard({
  title,
  status,
  children,
}: {
  title: string;
  status?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card>
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
        <h2 style={{ margin: 0, fontSize: 16, lineHeight: "24px", fontWeight: 600 }}>{title}</h2>
        {status}
      </div>
      {children}
    </Card>
  );
}

/** Состояние шага «Адрес кабинета клиента» (D17G-3): задан здесь или на сервере — «Готово», нет — «Не сделано». */
function CabinetStatus() {
  const { t } = useTranslation("modules");
  const cabinet = useGetSetupCabinet();
  const state = cabinet.data ? (cabinet.data.url ? "done" : "todo") : "unknown";
  return (
    <StatusTag kind="setupStep" status={state}>
      {t(`admin.setup.state.${state}`)}
    </StatusTag>
  );
}

/**
 * Шаг «Банковские реквизиты для счетов» (D26G-6): признак ERP (та же проверка, что «Выставить счёт») — без р/с и МФО первый
 * счёт клиенту не выставить, а менеджер-универсал раздела «Настройки» не видит. Реквизиты вводятся в «Реквизиты и бланк».
 */
function BankStep({ data, step }: { data: SetupChecklist; step: VisibleStep | undefined }) {
  const { t } = useTranslation("modules");
  const company = data.company;
  if (company === null || company.required) {
    const key =
      company === null && data.company_blocker === "erp_unavailable"
        ? "admin.setup.bankUnknown"
        : "admin.setup.bankWaitCompany";
    return <p style={{ margin: 0 }}>{t(key)}</p>;
  }
  if (company.bank_details_ready) return <p style={{ margin: 0 }}>{t("admin.setup.bankDone")}</p>;
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-start", gap: 12 }}>
      <p style={{ margin: 0 }}>{t("admin.setup.bankTodo")}</p>
      {step?.can === false ? (
        <StepRefusal whoCan={step.whoCan} />
      ) : (
        <LinkButton type="primary" to={BANK_DETAILS_PATH}>
          {t("admin.setup.bankOpen")}
        </LinkButton>
      )}
    </div>
  );
}

/** Состояние шага реквизитов: компании ещё нет — «Не сделано», ERP не сопряжена — «Ждёт ERP», не ответила — «Нет данных». */
function BankStatus({ data }: { data: SetupChecklist }) {
  const { t } = useTranslation("modules");
  const company = data.company;
  if (company === null) {
    return (
      <StatusTag kind="setupStep" status="unknown">
        {t(
          data.company_blocker === "erp_not_connected"
            ? "admin.setup.state.waitingErp"
            : "admin.setup.state.unknown",
        )}
      </StatusTag>
    );
  }
  const state = company.required || !company.bank_details_ready ? "todo" : "done";
  return (
    <StatusTag kind="setupStep" status={state}>
      {t(`admin.setup.state.${state}`)}
    </StatusTag>
  );
}

/**
 * Admin · «Первый запуск» (`/admin/setup`, SPEC-v3 §7.6, W13-A4, порядок — W13C-F1): администратор (уже создан на
 * экране до входа) -> подключение ERP -> своя компания (создаётся в ERP) -> банковские реквизиты для счетов (D26G-6) ->
 * остальные подключения (бот, почта, модели, первый сотрудник). Состояние приносит BFF; сделать шаг можно позже. W15-H4: форма шага открывается в боковом окне
 * мастера (`?step=`), после сохранения — следующий шаг; баннер, скрытый до завтра, возвращается кнопкой здесь.
 * Только администратор: директору чек-лист не отдаётся (BFF — 403).
 */
/** Мастер ведёт только администратор; остальным пустая страница не нужна — их место «Состояние» (там готовность видна). */
export function SetupWizardPage() {
  const { me } = useAuth();
  if (!canEdit(me, "admin")) return <Navigate to="/admin" replace />;
  return <SetupWizard />;
}

function SetupWizard() {
  const { t } = useTranslation("modules");
  const { t: tInt } = useTranslation("integrations");
  const { message } = App.useApp();
  const { me } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const editable = canEdit(me, "admin");
  const title = t("admin.setup.title");
  useDocumentTitle(title);
  // «Администратор создан: …» называет настоящего администратора: служебная учётная запись (ДОСТ-1п) им не считается.
  const staff = useListEmployees(undefined, { query: { staleTime: 60_000 } });
  const adminName = (() => {
    const items = staff.data?.items ?? [];
    const self = items.find((employee) => employee.id === me.id);
    if (!self || !self.is_service) return me.name;
    const real = items.find(
      (employee) =>
        !employee.is_service && employee.status !== "disabled" && employee.is_owner === true,
    );
    return real?.name ?? me.name;
  })();
  const setup = useSetupProgress({ fresh: true });
  const checklist = setup.checklist;
  const bannerHidden = useBannerHidden(me.id);
  const stepParam = params.get("step");
  // Окно шага — только тому, кто может его сделать (SETUP-BANNER-1): иначе оно открылось бы на «Недоступно»
  const step =
    editable && isStepKey(stepParam) && checklist.data && canDoStep(checklist.data, stepParam)
      ? stepParam
      : null;

  // Форма шага сохранила (мутация в окне завершилась успешно) — перечитать чек-лист: шаг мог стать «Готово». Событие кэша
  // мутаций, а не счётчик `useIsMutating`: быстрый ответ проходит 1 → 0 между двумя отрисовками, и переход терялся.
  const queryClient = useQueryClient();
  const { refetch } = checklist;
  useEffect(() => {
    if (!step) return;
    return queryClient.getMutationCache().subscribe((event) => {
      if (event.type === "updated" && event.action.type === "success") void refetch();
    });
  }, [queryClient, step, refetch]);

  const goNext = (data: SetupChecklist, current: SetupStepKey) => {
    // ERP готова, а своей компании ещё нет (или ERP ещё не выдала доступ и данных о компании нет — W15-G-10):
    // следующий шаг — компания прямо в мастере, а не «Telegram-бот».
    if (current === "erp" && staysOnCompany(data)) {
      void navigate(`${WIZARD_PATH}?panel=closed`, { replace: true });
      return;
    }
    const after = stepAfter(data, current);
    if (after) void navigate(STEP_TARGET[after.key], { replace: true });
    else void navigate(`${WIZARD_PATH}?panel=closed`, { replace: true });
  };

  // После «Сохранить» — сразу следующий шаг (UX-оценка §5 P1-6): шаг стал «Готово», пока его окно открыто. Первого
  // сотрудника не переключаем сами: временный пароль показывается один раз, его надо успеть переписать.
  const openedAs = useRef<{ step: SetupStepKey; done: boolean } | null>(null);
  const data = checklist.data;
  useEffect(() => {
    if (!step || !data) {
      openedAs.current = null;
      return;
    }
    const done = data.steps.find((s) => s.key === step)?.state === "done";
    if (openedAs.current?.step !== step) {
      openedAs.current = { step, done };
      return;
    }
    if (!openedAs.current.done && done && step !== "first_employee") {
      openedAs.current = { step, done };
      void message.success(
        t("admin.setup.stepSaved", { step: t(`admin.setup.steps.${step}.title`) }),
      );
      goNext(data, step);
    }
    // goNext и message стабильны по смыслу; перезапуск — только при смене шага или состояния
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, data]);

  // ERP сопряжена, но доступа к данным компании ещё нет: мастер сам перепроверяет несколько раз (W15-G-10).
  const waitingErp =
    editable && data?.company === null && data.company_blocker === "erp_unavailable";
  // СЦ-3: после быстрых попыток мастер не замолкает, а проверяет реже — доступ ERP может прийти и через минуты.
  const [rechecks, setRechecks] = useState(0);
  // Ожидание закончилось — следующее начнётся снова с быстрых попыток (сброс при отрисовке, а не в эффекте).
  if (!waitingErp && rechecks !== 0) setRechecks(0);
  useEffect(() => {
    if (!waitingErp) return;
    const pause = rechecks < ERP_RECHECK.attempts ? ERP_RECHECK.everyMs : ERP_RECHECK.slowMs;
    const timer = window.setTimeout(() => {
      setRechecks((n) => n + 1);
      void refetch();
    }, pause);
    return () => {
      window.clearTimeout(timer);
    };
  }, [waitingErp, rechecks, refetch]);
  const rechecking = waitingErp && rechecks < ERP_RECHECK.attempts;

  let body: ReactNode;
  if (checklist.isPending || (checklist.data && setup.overview.isPending)) {
    body = <Skeleton active paragraph={{ rows: 8 }} title={false} />;
  } else if (checklist.isError) {
    body = (
      <Card>
        <EmptyState
          title={t("admin.setup.loadError")}
          text={t("admin.setup.loadErrorText")}
          action={
            <Button
              onClick={() => {
                void checklist.refetch();
              }}
            >
              {t("admin.setup.retry")}
            </Button>
          }
        />
      </Card>
    );
  } else {
    const data = checklist.data;
    const erpStep = data.steps.find((s) => s.key === "erp");
    const erpVisible = setup.steps.find((s) => s.key === "erp");
    // Шестая карточка — свои строки и свой счётчик (СЦ-3): бот, почта, модели, первый сотрудник, права подписи.
    const otherSteps = setup.steps.filter((s) =>
      ["bot", "mail", "models", "first_employee", "signing"].includes(s.key),
    );
    const ready = new Set(data.wizard.steps.filter((s) => s.ready).map((s) => s.key));
    const otherDone = otherSteps.filter((s) => ready.has(s.key)).length;
    body = (
      <div className="pf-setup-stack">
        <StepCard
          title={t("admin.setup.adminTitle")}
          status={
            <StatusTag kind="setupStep" status="done">
              {t("admin.setup.state.done")}
            </StatusTag>
          }
        >
          <p style={{ margin: 0 }}>{t("admin.setup.adminDone", { name: adminName })}</p>
        </StepCard>
        <StepCard
          title={t("admin.setup.erpTitle")}
          status={
            erpVisible?.fact && erpVisible.state === "done" ? (
              <StatusStrip fact={erpVisible.fact} scope={tInt("cards.erp.scope")} />
            ) : (
              <StatusTag kind="setupStep" status={erpStep?.state ?? "unknown"}>
                {t(`admin.setup.state.${erpStep?.state ?? "unknown"}`)}
              </StatusTag>
            )
          }
        >
          <ErpStep step={erpStep} visible={erpVisible} />
        </StepCard>
        <StepCard
          title={t("admin.setup.companyTitle")}
          status={
            data.company === null ? (
              <StatusTag kind="setupStep" status="unknown">
                {t(
                  data.company_blocker === "erp_not_connected"
                    ? "admin.setup.state.waitingErp"
                    : "admin.setup.state.unknown",
                )}
              </StatusTag>
            ) : (
              <StatusTag kind="setupStep" status={data.company.required ? "todo" : "done"}>
                {t(data.company.required ? "admin.setup.state.todo" : "admin.setup.state.done")}
              </StatusTag>
            )
          }
        >
          <CompanyStep
            erp={erpVisible}
            company={data.company}
            blocker={data.company_blocker}
            retrying={checklist.isFetching}
            waiting={rechecking}
            onRetry={() => {
              void checklist.refetch();
            }}
          />
        </StepCard>
        <StepCard title={t("admin.setup.bankTitle")} status={<BankStatus data={data} />}>
          <BankStep data={data} step={setup.steps.find((s) => s.key === "bank")} />
        </StepCard>
        <StepCard title={t("admin.setup.cabinetTitle")} status={<CabinetStatus />}>
          <CabinetAddress titled={false} />
        </StepCard>
        <StepCard
          title={t("admin.setup.connectionsTitle")}
          status={
            // Источник молчит — число было бы занижено: его тогда нет (SETUP-BANNER-1)
            data.wizard.complete ? (
              <span className="pf-hint">
                {t("admin.setup.progress", { done: otherDone, total: otherSteps.length })}
              </span>
            ) : null
          }
        >
          <p className="pf-hint" style={{ margin: "0 0 4px" }}>
            {otherSteps.every((s) => ready.has(s.key))
              ? t("admin.setup.allDone")
              : t("admin.setup.connectionsLead")}
          </p>
          <ConnectionsStep steps={otherSteps} />
        </StepCard>
      </div>
    );
  }

  const stepState = step ? data?.steps.find((s) => s.key === step)?.state : undefined;
  const after = step && data ? stepAfter(data, step) : undefined;
  const closePanel = () => {
    void navigate(`${WIZARD_PATH}?panel=closed`, { replace: true });
  };

  return (
    <PageFrame layout="registry">
      <PageHeader
        title={title}
        subtitle={
          setup.count
            ? t("admin.setup.subtitleCount", { ...setup.count })
            : t("admin.setup.subtitle")
        }
      />
      {editable && bannerHidden ? (
        <Alert
          type="info"
          showIcon
          message={t("admin.setup.bannerHidden")}
          action={
            <Button
              size="small"
              onClick={() => {
                resetBannerHidden(me.id);
              }}
            >
              {t("admin.setup.bannerReturn")}
            </Button>
          }
        />
      ) : null}
      {body}
      {step && data && stepState ? (
        <PanelPortal tab="step">
          <StepPanel
            key={step}
            step={step}
            index={data.wizard.steps.findIndex((s) => s.key === step) + 1}
            total={data.wizard.steps.length}
            state={stepState}
            next={after ? t(`admin.setup.steps.${after.key}.title`) : null}
            onNext={() => {
              goNext(data, step);
            }}
            onClose={closePanel}
            onInvited={() => {
              void refetch().then((result) => {
                if (result.data) goNext(result.data, step);
              });
            }}
          />
        </PanelPortal>
      ) : null}
    </PageFrame>
  );
}
