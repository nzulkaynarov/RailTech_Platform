import { useTranslation } from "react-i18next";
import { percentText } from "../../../shared/lib/numberInput";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { PanelPortal } from "../../../app/shell/PanelSlot";
import { ApiError } from "../../../shared/api/errors";
import type { CalcSheet, CalcVisaGroup } from "../../../shared/api/generated/model";
import { useGetCalcSheet } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { RequestFiles } from "./RequestFiles";
import { QueryState } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { calcPath, calcRef, takeFirstZone, useStateLabels } from "./api";
import { CloseRequestButton } from "./CloseRequest";
import { RequestCard } from "./RequestCard";
import { ZonesToName } from "./ZoneExecutors";

const GROUPS = ["stock", "supply", "engineer"] as const;
/** Зона резолюции, исполнители которой визируют группу строк: склад и снабжение — товары, гл. инженер — услуги. */
const ZONE_OF = { stock: "goods", supply: "goods", engineer: "services" } as const;

function VisaRow({
  group,
  data,
  assigned,
  noLines = false,
}: {
  group: (typeof GROUPS)[number];
  data: CalcVisaGroup;
  assigned: string[];
  /** В расчёте ещё нет ни одной строки: «Не нужна» о визе было бы неправдой */
  noLines?: boolean;
}) {
  const { t } = useTranslation("calc");
  return (
    <li className="pf-calc-task-visa">
      <div className="pf-calc-task-visa-head">
        <strong>{t(`groups.${group}`)}</strong>
        <StatusTag kind="visa" status={data.state}>
          {t(noLines && data.state === "none" ? "task.state.noLines" : `task.state.${data.state}`)}
          {data.total ? ` · ${t("task.counts", { signed: data.signed, total: data.total })}` : ""}
        </StatusTag>
      </div>
      {data.by.length ? (
        <p className="pf-hint">{t("task.signedBy", { names: data.by.join(", ") })}</p>
      ) : null}
      <p className="pf-hint">
        {/* Исполнителя называют резолюция, «Взять расчёт» и «Назначить исполнителя» — кем назначен, не говорим */}
        {assigned.length
          ? t("task.assigned", { names: assigned.join(", ") })
          : t("task.nobodyAssigned")}
      </p>
    </li>
  );
}

/** Содержимое вкладки «Задание» (SPEC-v3 §7.4): резолюция директора, визы по заявке, чат проекта, «Сделать служебку». */
export function TaskBody({ sheet, brief = false }: { sheet: CalcSheet; brief?: boolean }) {
  const { t, i18n } = useTranslation("calc");
  const { me } = useAuth();
  const { date } = useFormat();
  const task = sheet.task;
  const assignedFor = (group: (typeof GROUPS)[number]) =>
    task.assignees
      .filter((a) => a.zone === ZONE_OF[group])
      .map((a) => a.name ?? t("task.notInErp"));
  return (
    <div className="pf-calc-task">
      {brief ? (
        <div className="pf-calc-task-brief">
          <h3 className="pf-calc-task-title">{sheet.request_number ?? sheet.number}</h3>
          <p className="pf-hint">{[sheet.client, sheet.title].filter(Boolean).join(" · ")}</p>
          <div className="pf-calc-row">
            {/* Главная кнопка окна одна: при свободной зоне, которую можно взять, это «Взять расчёт» */}
            <LinkButton
              type={takeFirstZone(sheet) ? "default" : "primary"}
              to={calcPath(sheet.number)}
            >
              {t("task.open")}
            </LinkButton>
            <CloseRequestButton target={sheet} />
          </div>
        </div>
      ) : null}
      {/* На экране расчёта свободные зоны называет «Сейчас ждём», здесь — только из «Заявок» */}
      {brief ? <ZonesToName sheet={sheet} /> : null}
      {task.letter_number ? (
        <section aria-labelledby="pf-calc-task-resolution">
          <h3 id="pf-calc-task-resolution" className="pf-calc-task-title">
            {t("task.resolution")}
          </h3>
          <blockquote className="pf-calc-quote">{task.resolution_text}</blockquote>
          <p className="pf-hint">
            {t("task.decided", {
              name: task.decided_by ?? "—",
              date: date(task.decided_at, "datetime"),
            })}
          </p>
          <DefinitionList
            items={[
              {
                label: t("task.letter", { number: task.letter_number }),
                value: task.letter_subject || "—",
              },
              { label: t("task.due"), value: date(task.due) },
              ...(task.min_margin_pct !== undefined && task.min_margin_pct !== null
                ? [
                    {
                      label: t("task.margin"),
                      value: `${percentText(task.min_margin_pct, i18n.language)} %`,
                    },
                  ]
                : []),
            ]}
          />
        </section>
      ) : (
        <section aria-labelledby="pf-calc-task-resolution">
          <h3 id="pf-calc-task-resolution" className="pf-calc-task-title">
            {t("task.calcHeading")}
          </h3>
          <p className="pf-hint">{t("task.noResolution")}</p>
          <DefinitionList items={[{ label: t("task.due"), value: date(task.due) }]} />
        </section>
      )}
      {sheet.request.files?.length || sheet.request.files_pending ? (
        <section aria-labelledby="pf-calc-task-files">
          <h3 id="pf-calc-task-files" className="pf-calc-task-title">
            {t("task.requestFiles")}
          </h3>
          <RequestFiles sheet={sheet} />
        </section>
      ) : null}
      <section aria-labelledby="pf-calc-task-visas">
        <h3 id="pf-calc-task-visas" className="pf-calc-task-title">
          {t("task.visas")}
        </h3>
        <ul className="pf-calc-task-visas">
          {GROUPS.map((group) => (
            <VisaRow
              key={group}
              group={group}
              data={sheet.visas[group]}
              assigned={assignedFor(group)}
              noLines={sheet.lines.length === 0}
            />
          ))}
        </ul>
      </section>
      {canEdit(me, "eds.memo.create") ? (
        <section className="pf-calc-task-memo">
          <p className="pf-hint">{t("task.memo")}</p>
          <LinkButton size="small" to="/eds/new">
            {t("task.memoAction")}
          </LinkButton>
        </section>
      ) : null}
    </div>
  );
}

function TaskPanel({
  number,
  brief,
  waiting,
}: {
  number: string;
  brief: boolean;
  waiting: boolean;
}) {
  // SRV-LIMITS-2: a request without a calculation has no sheet — it is not asked for
  const query = useGetCalcSheet(calcRef(number), { query: { enabled: !waiting } });
  const labels = useStateLabels();
  // Номер ЗВ ведёт сюда отовсюду (B-UIA-1): у заявки без резолюции задания ещё нет — говорим это, а не «не загрузился»
  if (waiting || (query.error instanceof ApiError && query.error.status === 404)) {
    // Задания расчёта нет (черновик из передачи лида): карточка заявки с «Закрыть заявку» или «заявки нет вовсе»
    return <RequestCard key={number} number={number} compact />;
  }
  return (
    <QueryState query={query} labels={labels} level={3} compact>
      {(sheet) => <TaskBody sheet={sheet} brief={brief} />}
    </QueryState>
  );
}

/**
 * Где живёт «Задание»: вкладка `task` бокового окна каркаса; на телефоне каркас показывает окно листом на весь экран
 * (раздел с `sheetOnMobile`, B-020).
 */
export function TaskSlot({
  number,
  brief = false,
  waiting = false,
}: {
  number: string;
  brief?: boolean;
  /** The list already says the request has no calculation yet */
  waiting?: boolean;
}) {
  return (
    <PanelPortal tab="task">
      <TaskPanel key={number} number={number} brief={brief} waiting={waiting} />
    </PanelPortal>
  );
}
