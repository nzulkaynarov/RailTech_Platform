import { useReasonOf } from "../../../shared/api/actionError";
import { Alert, App, Button, Card, Skeleton } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";

import { canEdit, canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useViewport } from "../../../app/shell/useViewport";
import { ApiError } from "../../../shared/api/errors";
import type { CalcSheet } from "../../../shared/api/generated/model";
import {
  useGetCalcSheet,
  useMarkCalcReady,
  useStartCalc,
} from "../../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { useFormat } from "../../../shared/lib/useFormat";
import { percentText } from "../../../shared/lib/numberInput";
import { QueryState } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { Sheet } from "../../../shared/ui/Sheet";
import { RequestSteps } from "../../../shared/ui/RequestSteps";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { AddLineForm } from "./AddLineForm";
import { calcRef, copyPath, freeZones, readyHintKey, useApplySheet, useStateLabels } from "./api";
import { LinesTable } from "./LinesTable";
import { ParseModal } from "./ParseModal";
import { PreviousModal } from "./PreviousModal";
import { PriceRequestForm } from "./PriceRequestForm";
import { PriceRequests } from "./PriceRequests";
import { RequestCard } from "./RequestCard";
import { RequestFiles } from "./RequestFiles";
import { ClientRejection } from "./Rejection";
import { CloseRequestButton, ClosedNote } from "./CloseRequest";
import { Executor } from "./Executor";
import { holderNames, useHolders } from "../../../features/capabilities/holders";
import { WaitingNow } from "./WaitingNow";
import { AssignExecutorForm, PeopleSentence, type Zone } from "./ZoneExecutors";
import { TaskSlot } from "./TaskPanel";
import { TermsCard, TermsForm } from "./Terms";
import { PageFrame } from "../../../shared/ui/PageFrame";

import "./calc.css";

const GROUPS = ["stock", "supply", "engineer"] as const;

function stateOf(sheet: CalcSheet) {
  return sheet.quote ? sheet.quote.state : "not_started";
}

/** Слово после отправки КП клиенту: отправлено, принято, закрыто — то же, что в реестре и карточке КП (LIST 80). */
function sentWord(sheet: CalcSheet): string | null {
  const quote = sheet.quote;
  return quote?.state === "approved" && quote.quote_state ? quote.quote_state : null;
}

/** Подпись состояния: у отклонённого КП — кто отклонил (клиент или директор, D26G-3). */
function stateLabel(sheet: CalcSheet): string {
  const quote = sheet.quote;
  if (quote?.state === "rejected" && quote.rejected_by) return `rejected_${quote.rejected_by}`;
  return stateOf(sheet);
}

/** Тег состояния в шапке: после отправки — слово КП из общего словаря, иначе слово расчёта. */
function StateTag({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation(["calc", "dictionary"]);
  const sent = sentWord(sheet);
  return (
    <StatusTag kind="quote" status={sent ?? stateOf(sheet)}>
      {sent ? t(`dictionary:status.quote.${sent}`) : t(`calc:state.${stateLabel(sheet)}`)}
    </StatusTag>
  );
}

/** Ссылка на КП расчёта (`/eds/drafts/<номер>`); без права на «Документы» и до появления номера её нет. */
function QuoteLink({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation(["calc", "dictionary"]);
  const { me } = useAuth();
  const number = sheet.quote?.number;
  if (!number || !canSee(me, { resource: "eds.drafts" })) return null;
  return (
    <LinkButton size="small" to={`/eds/drafts/${encodeURIComponent(number)}`}>
      {t("sheet.openQuote", { number })}
    </LinkButton>
  );
}

function Banner({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation("calc");
  const quote = sheet.quote;
  if (!quote) return null;
  // Закрытая заявка: КП «у директора» и прочие состояния расчёта не показываем, итог — «Заявка закрыта: причина»
  if (sheet.step === "LOST") return null;
  if (quote.state === "at_director") {
    return (
      <Alert
        type="info"
        showIcon
        action={<QuoteLink sheet={sheet} />}
        message={
          quote.version > 1
            ? t("sheet.atDirectorVersion", { number: quote.number ?? "", version: quote.version })
            : t("sheet.atDirector", { number: quote.number ?? "" })
        }
      />
    );
  }
  if (quote.state === "returned") {
    return (
      <Alert
        type="warning"
        showIcon
        message={t("sheet.returned", { comment: quote.director_comment ?? "" })}
      />
    );
  }
  if (quote.state === "rejected") {
    if (quote.rejected_by === "client") return <ClientRejection sheet={sheet} />;
    return (
      <Alert
        type="error"
        showIcon
        action={<QuoteLink sheet={sheet} />}
        message={
          quote.reject_reason
            ? t("sheet.rejectedComment", { comment: quote.reject_reason })
            : t("sheet.rejected")
        }
      />
    );
  }
  if (quote.state === "approved") {
    const sent = sentWord(sheet);
    return (
      <Alert
        type="success"
        showIcon
        action={<QuoteLink sheet={sheet} />}
        message={
          sent
            ? t("sheet.approvedAfterSend", { word: t(`dictionary:status.quote.${sent}`) })
            : t("sheet.approved")
        }
      />
    );
  }
  if (!sheet.rights.goods && !sheet.rights.services) {
    // Кто ведёт заявку, тот действует в расчёте и без права зоны (условия, «Расчёт готов»): «Только просмотр» о нём
    // неправда, а кто заполняет строки, называет «Сейчас ждём»
    if (sheet.rights.build && (sheet.waiting || !namedZones(sheet).length)) return null;
    // «Сейчас ждём» уже называет людей — второй раз их имена не повторяем
    return (
      <Alert
        type="info"
        showIcon
        message={
          sheet.waiting ? (
            <>
              <ReadOnlyText />
              <GrantWho sheet={sheet} />
            </>
          ) : (
            <ZoneWho sheet={sheet} />
          )
        }
      />
    );
  }
  return null;
}

function ReadOnlyText() {
  const { t } = useTranslation("calc");
  return <>{t("sheet.readOnly")}</>;
}

/** Зоны, закрытые сотруднику, которые подсказка называет сама: свободные называет «Сейчас ждём» с их действием. */
function namedZones(sheet: CalcSheet) {
  return (sheet.task.zones ?? []).filter((zone) => !zone.can_act && zone.awaits_executor !== true);
}

/** RESP-CALC: вместо «Только просмотр.» — кто делает строки и визу по зоне, куда у сотрудника доступа нет. */
function ZoneWho({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation("calc");
  const zones = namedZones(sheet);
  if (!zones.length)
    return (
      <>
        {t("sheet.readOnly")}
        <GrantWho sheet={sheet} />
      </>
    );
  return (
    <>
      {zones.map((zone) => {
        const label = t(`sheet.zoneName.${zone.zone}`);
        const people = zone.assignee ? [{ name: zone.assignee }] : zone.who_can;
        return <ZoneLine key={zone.zone} label={label} people={people} />;
      })}
      <GrantWho sheet={sheet} />
    </>
  );
}

/** «Строки и визу по … делает: А, Б, В» с раскрытием «Показать ещё N», если людей больше трёх. */
function ZoneLine({
  label,
  people,
}: {
  label: string;
  people: readonly { name: string; position?: string | null; assign?: boolean | null }[];
}) {
  const { t } = useTranslation("calc");
  if (!people.length) return <div>{t("sheet.zoneNobody", { zone: label })}</div>;
  if (people.every((p) => p.assign === true))
    return (
      <div>{t("sheet.zoneAssign", { zone: label, names: holderNames(t, people, "shown") })}</div>
    );
  return (
    <div>
      <PeopleSentence
        people={people}
        sentence={(names) => t("sheet.zoneWho", { zone: label, names })}
      />
    </div>
  );
}

/** «Выдать право может: …» — кто по правилу выдачи CRM даёт разделы зон, которых у сотрудника нет (WAY-1a). */
function GrantWho({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation("calc");
  const sections = (sheet.task.zones ?? [])
    .filter((zone) => !zone.can_act)
    .map((zone) => `erp.calc.${zone.zone}`);
  const holders = useHolders(sections, "full", sections.length > 0, true);
  if (!holders.data?.known || holders.data.items.length === 0) return null;
  return <div>{t("sheet.grantWho", { names: holderNames(t, holders.data.items) })}</div>;
}

function NotStarted({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation("calc");
  const { message } = App.useApp();
  const apply = useApplySheet();
  const errorText = useReasonOf("calc");
  const start = useStartCalc({
    mutation: {
      onSuccess: apply,
      onError: (error) => {
        void message.error(errorText(error));
      },
    },
  });
  return (
    <Card size="small" title={<h2 className="pf-calc-title">{t("sheet.notStarted.title")}</h2>}>
      <div className="pf-calc-stack">
        <p>
          {sheet.request.lines
            ? t("sheet.notStarted.textLines", { count: sheet.request.lines })
            : t("sheet.notStarted.textEmpty")}
        </p>
        <div>
          <h3 className="pf-calc-subtitle">{t("sheet.request")}</h3>
          <p className="pf-calc-request">{sheet.request.text || t("sheet.requestEmpty")}</p>
          <div className="pf-calc-request-files">
            <RequestFiles sheet={sheet} />
          </div>
        </div>
        {sheet.rights.build ? (
          <>
            <div>
              <Button
                type="primary"
                loading={start.isPending}
                onClick={() => {
                  start.mutate({ number: calcRef(sheet.number) });
                }}
              >
                {t("sheet.notStarted.action")}
              </Button>
            </div>
          </>
        ) : (
          <p className="pf-hint">{t("sheet.notStarted.noRights")}</p>
        )}
      </div>
    </Card>
  );
}

type ClosedKind = "approved" | "rejected" | "not_in_calculation";

/** Расчёт закрыт: КП одобрено, отклонено директором или заявка вне расчёта — кнопка «Расчёт готов» не нужна. */
function closedKind(sheet: CalcSheet): ClosedKind | null {
  const quote = sheet.quote;
  if (quote?.state === "approved") return "approved";
  if (quote?.state === "rejected" && quote.rejected_by !== "client") return "rejected";
  if (sheet.ready.blocker === "not_in_calculation") return "not_in_calculation";
  return null;
}

function Closed({ sheet, kind }: { sheet: CalcSheet; kind: ClosedKind }) {
  const { t } = useTranslation(["calc", "dictionary"]);
  const { me } = useAuth();
  const number = sheet.quote?.number;
  return (
    <div className="pf-calc-ready">
      <p className="pf-calc-ready-hint">
        {kind === "approved" && sentWord(sheet)
          ? t(`dictionary:status.quote.${String(sentWord(sheet))}`)
          : t(`ready.closed.${kind}`)}
        {kind === "approved" && number && canSee(me, { resource: "eds.projects" }) ? (
          <>
            {" · "}
            <LinkButton
              type="link"
              size="small"
              to={`/eds/projects?q=${encodeURIComponent(number)}`}
            >
              {t("sheet.openProject")}
            </LinkButton>
          </>
        ) : null}
      </p>
    </div>
  );
}

function Ready({ sheet }: { sheet: CalcSheet }) {
  const { t, i18n } = useTranslation("calc");
  const { message } = App.useApp();
  const apply = useApplySheet();
  const errorText = useReasonOf("calc");
  const hintId = useId();
  const ready = useMarkCalcReady({
    mutation: {
      onSuccess: (next) => {
        apply(next);
        void message.success(t("ready.done"));
      },
      onError: (error) => {
        void message.error(errorText(error));
      },
    },
  });
  // закрытая заявка с причиной: итог — плашка «Заявка закрыта», «Расчёт готов» и «у директора» не показываем
  if (sheet.step === "LOST" && sheet.close?.reason) return null;
  if (stateOf(sheet) === "at_director") {
    return (
      <div className="pf-calc-ready">
        <div>
          <StatusTag kind="quote" status="at_director">
            {t("ready.done")}
          </StatusTag>
        </div>
      </div>
    );
  }
  const closed = closedKind(sheet);
  if (closed) return <Closed sheet={sheet} kind={closed} />;
  if (!sheet.rights.build) return null;
  const blocker = sheet.ready.blocker;
  const waiting = GROUPS.filter((g) => sheet.visas[g].state === "waiting").map((g) =>
    t(`groups.${g}`),
  );
  const lowLines = sheet.lines.filter((l) => l.margin_below).length;
  const warning =
    sheet.totals.margin_below || lowLines > 0 ? (
      <p className="pf-calc-ready-warn" role="status">
        {sheet.totals.margin_below
          ? t("ready.marginLow.warn", {
              margin: percentText(
                sheet.totals.deal_margin_pct ?? sheet.totals.margin_pct,
                i18n.language,
                2,
              ),
              threshold: percentText(sheet.totals.threshold_pct, i18n.language),
            })
          : null}
        {lowLines > 0 ? ` ${t("ready.marginLow.warnLines", { count: lowLines })}` : ""}
      </p>
    ) : null;
  return (
    <div className="pf-calc-ready">
      {warning}
      {blocker ? (
        <p id={hintId} className="pf-calc-ready-hint">
          {t(`ready.hint.${readyHintKey(sheet)}`, { count: sheet.ready.missing })}
          {blocker === "visas_missing" && waiting.length
            ? ` ${t("ready.missingGroups", { groups: waiting.join(", ") })}`
            : ""}
        </p>
      ) : null}
      <div>
        <Button
          type="primary"
          disabled={!sheet.ready.allowed}
          loading={ready.isPending}
          aria-describedby={blocker ? hintId : undefined}
          onClick={() => {
            ready.mutate({ number: calcRef(sheet.number) });
          }}
        >
          {t("ready.button")}
        </Button>
      </div>
    </div>
  );
}

function Content({ sheet }: { sheet: CalcSheet }) {
  const { t, i18n } = useTranslation(["calc"]);
  const { date } = useFormat();
  const { mobile } = useViewport();
  const { me } = useAuth();
  const [params, setParams] = useSearchParams();
  // План 1.1: «Создать → Расчёт» открывает расчёт сразу с разбором файла заявки (`?parse=1`)
  // Разбор открывается только там, где строки ещё правятся: у КП на одобрении и в закрытом расчёте он кончился бы ошибкой (Б-6)
  const parseOpen = ["not_started", "in_progress", "returned"].includes(stateOf(sheet));
  const [dialog, setDialog] = useState<
    "add" | "parse" | "previous" | "price" | "terms" | "assign" | null
  >(() => (params.get("parse") === "1" && sheet.rights.build && parseOpen ? "parse" : null));
  const [assignZone, setAssignZone] = useState<Zone | null>(null);
  // Зону уже кто-то взял — выбирать некого: форма закрывается вместе с действием
  const assigning =
    dialog === "assign" && freeZones(sheet).some((z) => z.zone === assignZone && z.can_assign)
      ? assignZone
      : null;
  // Строка вручную и запрос цены — короткие формы о расчёте: в боковом окне на вкладке «Задача» (§4.1a)
  const openForm = (kind: "add" | "price" | "terms" | "assign") => {
    setDialog(kind);
    if (mobile) return;
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set("panel", "open");
        next.set("tab", "task");
        return next;
      },
      { replace: true },
    );
  };
  const closeForm = () => {
    setDialog(null);
  };
  const state = stateOf(sheet);
  // Закрытая заявка и заявка вне расчёта — только просмотр: кнопок правки нет, остаётся «Создать по образцу» (ЗАЯВ-1)
  const frozen = sheet.step === "LOST" || sheet.ready.blocker === "not_in_calculation";
  const editable = (state === "in_progress" || state === "returned") && !frozen;
  const canCopy =
    canEdit(me, "crm.clients") && !["REQUEST", "RESOLUTION", "CALCULATION"].includes(sheet.step);
  // «Добавить строку», разбор и «Как в прошлой заявке» идут через `erp.calc: full` и раздел зоны
  const canLines = sheet.rights.build && (sheet.rights.goods || sheet.rights.services);
  const subtitle = [
    t(sheet.task.letter_number ? "sheet.subtitle" : "sheet.subtitleNoLetter", {
      client: sheet.client ?? sheet.title,
      letter: sheet.task.letter_number,
      due: date(sheet.task.due),
    }),
    sheet.task.min_margin_pct
      ? t("sheet.margin", { value: percentText(sheet.task.min_margin_pct, i18n.language) })
      : null,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <PageFrame layout="registry">
      <div className="pf-calc pf-overlay-aware">
        <PageHeader
          title={t("sheet.title", { number: sheet.request_number ?? sheet.number })}
          subtitle={subtitle}
          extra={
            <div className="pf-calc-row">
              {sheet.step === "LOST" ? null : <StateTag sheet={sheet} />}
              {editable && sheet.rights.stock === true ? (
                <Button
                  onClick={() => {
                    openForm("price");
                  }}
                >
                  {t("sheet.requestPrice")}
                </Button>
              ) : null}
              {canCopy ? (
                <LinkButton to={copyPath(sheet.number, sheet.request.crm_client_id, mobile)}>
                  {t("sheet.copy")}
                </LinkButton>
              ) : null}
              <Executor key={sheet.number} number={sheet.number} labelled />
              {sheet.quote?.can_revise ? null : <CloseRequestButton target={sheet} />}
              {mobile ? (
                <Button
                  onClick={() => {
                    setParams(
                      (prev) => {
                        const next = new URLSearchParams(prev);
                        next.set("panel", "open");
                        next.set("tab", "task");
                        return next;
                      },
                      { replace: true },
                    );
                  }}
                >
                  {t("sheet.openTask")}
                </Button>
              ) : null}
            </div>
          }
        />
        <section className="pf-card pf-calc-steps" aria-label={t("sheet.steps")}>
          <RequestSteps
            stage={sheet.step}
            number={sheet.request_number ?? sheet.number}
            resolutionNotRequired={sheet.task.letter_number === ""}
          />
        </section>
        <ClosedNote close={sheet.close} />
        <Banner sheet={sheet} />
        <WaitingNow
          number={sheet.number}
          waiting={sheet.waiting}
          calc={{
            sheet,
            onAssign: (zone) => {
              setAssignZone(zone);
              openForm("assign");
            },
          }}
        />
        {sheet.quote === null ? (
          <NotStarted sheet={sheet} />
        ) : (
          <Card
            size="small"
            title={<h2 className="pf-calc-title">{t("lines.title")}</h2>}
            extra={
              editable && canLines ? (
                <div className="pf-calc-row">
                  <Button
                    onClick={() => {
                      openForm("add");
                    }}
                  >
                    {t("add.button")}
                  </Button>
                  {sheet.rights.build ? (
                    <Button
                      onClick={() => {
                        setDialog("parse");
                      }}
                    >
                      {t("parse.button")}
                    </Button>
                  ) : null}
                  {sheet.rights.build ? (
                    <Button
                      onClick={() => {
                        setDialog("previous");
                      }}
                    >
                      {t("previous.button")}
                    </Button>
                  ) : null}
                </div>
              ) : null
            }
            styles={{ body: { padding: 0 } }}
          >
            <LinesTable
              sheet={sheet}
              onRequestPrice={
                editable && sheet.rights.stock === true
                  ? () => {
                      openForm("price");
                    }
                  : undefined
              }
            />
            <Ready sheet={sheet} />
          </Card>
        )}
        {sheet.quote !== null ? (
          <TermsCard
            sheet={sheet}
            editable={editable}
            onEdit={() => {
              openForm("terms");
            }}
          />
        ) : null}
        {sheet.quote !== null ? <PriceRequests sheet={sheet} /> : null}
        {dialog === "price" ? (
          <Sheet
            tab="task"
            label={t("stock:priceRequest.title", { number: sheet.request_number ?? sheet.number })}
            onClose={closeForm}
          >
            <PriceRequestForm sheet={sheet} onClose={closeForm} />
          </Sheet>
        ) : null}
        {dialog === "add" ? (
          <Sheet tab="task" label={t("add.title")} onClose={closeForm}>
            <AddLineForm sheet={sheet} onClose={closeForm} />
          </Sheet>
        ) : null}
        {dialog === "terms" ? (
          <Sheet tab="task" label={t("terms.title")} onClose={closeForm}>
            <TermsForm sheet={sheet} onClose={closeForm} />
          </Sheet>
        ) : null}
        {assigning ? (
          <Sheet
            tab="task"
            label={t("zoneExecutor.formTitle", { zone: t(`zoneExecutor.zone.${assigning}`) })}
            onClose={closeForm}
          >
            <AssignExecutorForm
              key={assigning}
              sheet={sheet}
              zone={assigning}
              onClose={closeForm}
            />
          </Sheet>
        ) : null}
        {dialog === "parse" ? (
          <ParseModal
            sheet={sheet}
            onClose={() => {
              setDialog(null);
              if (params.has("parse")) {
                setParams(
                  (prev) => {
                    const next = new URLSearchParams(prev);
                    next.delete("parse");
                    return next;
                  },
                  { replace: true },
                );
              }
            }}
          />
        ) : null}
        {dialog === "previous" ? (
          <PreviousModal
            sheet={sheet}
            onClose={() => {
              setDialog(null);
            }}
          />
        ) : null}
        {dialog === "add" || dialog === "price" || dialog === "terms" || assigning ? null : (
          <TaskSlot number={sheet.number} />
        )}
      </div>
    </PageFrame>
  );
}

/**
 * Расчёт · «Расчёт по заявке ЗВ-…» (SPEC-v3 §7.4, путь заявки шаг 3): шкала, задание из резолюции, строки на всю ширину
 * (склад, поставщик и срок, закупка и цена клиенту, наценка, виза по зоне), итоги без НДС, «Расчёт готов → черновик КП
 * директору» (неактивна, пока есть строки без визы, — с подписью почему). Боковое окно — «Задание».
 */
export function CalcScreen({ number }: { number: string }) {
  const { t } = useTranslation("calc");
  const query = useGetCalcSheet(calcRef(number));
  const labels = useStateLabels();
  useDocumentTitle(t("sheet.title", { number: query.data?.request_number ?? number }));

  const error = query.error;
  if (error instanceof ApiError && error.status === 404) {
    // Задания расчёта нет: карточка заявки (с «Закрыть заявку») или «заявки нет среди заданий»
    return (
      <div className="pf-calc">
        <PageHeader title={t("close.draftTitle", { number })} />
        <RequestCard key={number} number={number} />
      </div>
    );
  }
  if (query.isPending) {
    return (
      <div className="pf-calc">
        <Skeleton active paragraph={{ rows: 8 }} />
      </div>
    );
  }
  return (
    <QueryState query={query} labels={labels}>
      {(sheet) => <Content sheet={sheet} />}
    </QueryState>
  );
}
