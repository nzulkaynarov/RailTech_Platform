import { useId } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { CalcRequestCard } from "../../../shared/api/generated/model";
import { useGetCalcRequestCard } from "../../../shared/api/generated/platform-bff";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { QueryState } from "../../../shared/ui/FormParts";
import { calcRef, useStateLabels } from "./api";
import { ClosedNote, CloseRequestButton } from "./CloseRequest";
import { WaitingNow } from "./WaitingNow";
import { RequestContactPicker } from "./RequestContact";
import { Executor } from "./Executor";
import { RequestFiles } from "./RequestFiles";

import "./calc.css";

/** Строки заявки как написаны: текст, количество и единица; нет количества — только текст. */
function RequestLines({ items }: { items: NonNullable<CalcRequestCard["request"]["items"]> }) {
  return (
    <ol className="pf-calc-request-lines" data-testid="request-card-lines">
      {items.map((item, index) => (
        <li key={`${String(index)}:${item.text}`}>
          {item.text}
          {item.quantity ? (
            <span className="pf-hint">
              {" · "}
              <span className="pf-num">{Number(item.quantity)}</span>
              {item.unit ? ` ${item.unit}` : ""}
            </span>
          ) : null}
        </li>
      ))}
    </ol>
  );
}

function Body({ card, titled }: { card: CalcRequestCard; titled: boolean }) {
  const { t } = useTranslation(["calc", "dictionary"]);
  const contactId = useId();
  const contact = card.contact;
  return (
    <div className="pf-calc-task">
      <div className="pf-calc-task-brief">
        {titled ? (
          <h3 className="pf-calc-task-title">
            {t("calc:close.draftTitle", { number: card.number })}
          </h3>
        ) : null}
        <p className="pf-hint">{card.title}</p>
      </div>
      <ClosedNote close={card.close} />
      <DefinitionList
        items={[
          { label: t("calc:close.client"), value: card.client ?? "—" },
          ...(contact
            ? [
                {
                  label: t("calc:contact.label"),
                  value:
                    contact.can_change && contact.company_id ? (
                      <div className="pf-calc-stack">
                        {contact.is_archived ? (
                          <span data-testid="request-contact-archived">
                            {contact.name} · {t("calc:contact.archived")}
                          </span>
                        ) : null}
                        <RequestContactPicker
                          id={contactId}
                          number={card.number}
                          companyId={contact.company_id}
                          contactId={contact.is_archived ? "" : (contact.id ?? "")}
                        />
                      </div>
                    ) : contact.name ? (
                      contact.is_archived ? (
                        `${contact.name} · ${t("calc:contact.archived")}`
                      ) : (
                        contact.name
                      )
                    ) : (
                      t("calc:contact.none")
                    ),
                },
              ]
            : []),
          { label: t("calc:close.stage"), value: t(`dictionary:stage.${card.step}`) },
          {
            label: t("calc:executor.label"),
            value: <Executor key={card.number} number={card.number} />,
          },
          {
            label: t("calc:close.textRequest"),
            // Текст запроса хранит переводы строк письма и столбцы таблицы: без `pre-wrap` он слипается в строку
            value: card.request.text ? (
              <span className="pf-calc-request">{card.request.text}</span>
            ) : (
              "—"
            ),
          },
          ...(card.request.items?.length
            ? [
                {
                  label: t("calc:close.requestLines"),
                  value: <RequestLines items={card.request.items} />,
                },
              ]
            : []),
        ]}
      />
      {card.request.files?.length ? <RequestFiles sheet={card} /> : null}
      {card.has_task || card.step === "LOST" || (card.waiting && !card.crm_wait) ? null : (
        // Когда ниже стоит блок «Сейчас ждём», строка «Ждёт резолюции» его повторила бы
        <p className="pf-hint" data-testid="request-card-wait">
          {card.crm_wait
            ? t(`calc:close.crmWait.${card.crm_wait}`)
            : t("calc:close.awaitingResolution")}
        </p>
      )}
      {card.has_task || card.step === "LOST" || card.crm_wait ? null : (
        <WaitingNow number={card.number} waiting={card.waiting} />
      )}
      <div>
        <CloseRequestButton target={card} />
      </div>
    </div>
  );
}

/**
 * Карточка заявки без расчёта (черновик из передачи лида, задания расчёта ещё нет): текст, клиент, шаг и «Закрыть заявку».
 * Нет такой заявки вовсе — «заявки нет среди заданий».
 */
export function RequestCard({ number, compact = false }: { number: string; compact?: boolean }) {
  const { t } = useTranslation("calc");
  const query = useGetCalcRequestCard(calcRef(number));
  const labels = useStateLabels();
  if (query.error instanceof ApiError && query.error.status === 404) {
    return (
      <EmptyState
        level={3}
        compact={compact}
        title={t("load.notFound.title")}
        text={t("load.notFound.text")}
      />
    );
  }
  return (
    <QueryState query={query} labels={labels} level={3} compact={compact}>
      {(card) => <Body card={card} titled={compact} />}
    </QueryState>
  );
}
