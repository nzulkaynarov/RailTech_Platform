import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Select } from "antd";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router";

import { actionReason } from "../../../../shared/api/actionError";
import type { ImportReview } from "../../../../shared/api/generated/model";
import {
  getGetImportReviewQueryKey,
  useSetImportHeader,
} from "../../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../../shared/lib/useFormat";
import { DateField } from "../../../../shared/ui/DateField";
import {
  CompanyPicker,
  useApplyCompanyRole,
  type PickedCompany,
} from "../../../../shared/ui/pickers";
import { headerItems } from "./headerItems";
import { PRICE_LIST, REQUEST } from "./reviewModel";

/** Поля шапки письма, которые у заявки показывают «Клиент», «Человек» и «Суть заявки» */
const REQUEST_SHOWN_ELSEWHERE = new Set([
  "party",
  "summary",
  "contact_name",
  "contact_position",
  "document_due",
]);

type Candidate = { company_id?: number; name?: string; reason?: string };

/** Срок «Нужно к»: предложение разбора принимает человек (ADR-0034 §3), принятое правится датой */
function NeededByField({ review }: { review: ImportReview }) {
  const { t } = useTranslation("imports");
  const { date } = useFormat();
  const queryClient = useQueryClient();
  const save = useSetImportHeader();
  const neededId = useId();
  const [problem, setProblem] = useState<string | null>(null);
  const target = review.request;
  const accepted = target?.needed_by ?? null;
  const proposed = target?.needed_by_proposed ?? null;
  if (!review.editable && !accepted) return null;
  const send = (value: string | null) => {
    setProblem(null);
    save.mutate(
      { id: review.import_id, data: { needed_by: value } },
      {
        onSuccess: () => {
          void queryClient.invalidateQueries({
            queryKey: getGetImportReviewQueryKey(review.import_id),
          });
        },
        onError: (error) => {
          setProblem(actionReason(t, error, "imports"));
        },
      },
    );
  };
  return (
    <div className="pf-rv-field">
      <label className="pf-rv-label" htmlFor={neededId}>
        {t("review.header.neededBy")}
      </label>
      {review.editable ? (
        <DateField
          id={neededId}
          value={accepted ?? ""}
          onChange={(value) => {
            send(value || null);
          }}
        />
      ) : (
        <span className="pf-rv-value">{accepted ? date(accepted) : "—"}</span>
      )}
      {review.editable && proposed && !accepted ? (
        <span className="pf-rv-note">
          <span className="pf-rv-ai">{date(proposed)}</span>
          {" · "}
          {t("review.header.neededByProposed")}
          {" · "}
          <Button
            type="link"
            className="pf-rv-link"
            aria-label={t("review.header.neededByLabel", { date: date(proposed) })}
            onClick={() => {
              send(proposed);
            }}
          >
            {t("review.header.neededByAccept")}
          </Button>
        </span>
      ) : null}
      {problem ? <span className="pf-rv-note pf-rv-problem">{problem}</span> : null}
    </div>
  );
}

function SupplierField({ review }: { review: ImportReview }) {
  const { t } = useTranslation("imports");
  const { date } = useFormat();
  const queryClient = useQueryClient();
  const save = useSetImportHeader();
  const supplierId = useId();
  const fromId = useId();
  const untilId = useId();
  const [problem, setProblem] = useState<string | null>(null);
  const header = review.header;
  const party = review.recognized_header["party"] as { candidates?: Candidate[] } | undefined;
  const candidates = party?.candidates ?? [];
  const [picked, setPicked] = useState<PickedCompany | null>(() => {
    const id = header.supplier_company_id;
    if (id == null) return null;
    // название приходит с шапкой окна; запасной путь — кандидаты разбора, затем нейтральное слово
    const name =
      header.supplier_name ??
      candidates.find((c) => c.company_id === id)?.name ??
      t("review.header.supplierChosen");
    return { id: String(id), name, inn: null };
  });
  // выбранный в этом окне контрагент: после применения окно остаётся открытым и показывает его по названию
  const [chosen, setChosen] = useState<PickedCompany | null>(null);
  const editable = review.editable;

  const applyRole = useApplyCompanyRole();
  // Поставщик, известный экрану-источнику (карточка партнёра): подставляется в пустую шапку один раз
  const given = (useLocation().state as { supplier?: { id: string; name: string } } | null)
    ?.supplier;

  const send = (next: {
    supplier_company_id?: number | null;
    valid_from?: string | null;
    valid_until?: string | null;
  }) => {
    setProblem(null);
    save.mutate(
      {
        id: review.import_id,
        data: {
          supplier_company_id: header.supplier_company_id ?? null,
          valid_from: header.valid_from ?? null,
          valid_until: header.valid_until ?? null,
          ...next,
        },
      },
      {
        onSuccess: () => {
          void queryClient.invalidateQueries({
            queryKey: getGetImportReviewQueryKey(review.import_id),
          });
        },
        onError: (error) => {
          setProblem(actionReason(t, error, "imports"));
        },
      },
    );
  };

  const needsGiven = editable && given !== undefined && header.supplier_company_id == null;
  const givenId = given?.id;
  const givenName = given?.name;
  useEffect(() => {
    if (!needsGiven || givenId === undefined) return;
    const company: PickedCompany = {
      id: givenId,
      name: givenName ?? "",
      inn: null,
      pendingRole: "supplier",
    };
    // Как при выборе вручную: сначала роль «поставщик», потом шапка; поле показывает поставщика, только когда шапка
    // записана, а при отказе остаётся пустым и называет причину рядом.
    void applyRole(company).then((refused) => {
      if (refused) {
        setProblem(refused);
        return;
      }
      save.mutate(
        {
          id: review.import_id,
          data: {
            supplier_company_id: Number(givenId),
            valid_from: header.valid_from ?? null,
            valid_until: header.valid_until ?? null,
          },
        },
        {
          onSuccess: () => {
            setPicked({ id: company.id, name: company.name, inn: null });
            void queryClient.invalidateQueries({
              queryKey: getGetImportReviewQueryKey(review.import_id),
            });
          },
          onError: (error) => {
            setProblem(actionReason(t, error, "imports"));
          },
        },
      );
    });
    // подстановка один раз на открытие окна: дальше шапка принадлежит человеку
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needsGiven, givenId]);
  const shown = picked;

  return (
    <>
      <div className="pf-rv-field">
        <label className="pf-rv-label" htmlFor={supplierId}>
          {t("review.header.supplier")}
        </label>
        {editable ? (
          <CompanyPicker
            id={supplierId}
            role="supplier"
            assignRole
            value={shown}
            onChange={(company) => {
              setPicked(company);
              setChosen(company);
              // ERP принимает прайс только от компании с ролью «поставщик»: роль ставится при выборе, до записи шапки
              void applyRole(company).then((refused) => {
                if (refused) {
                  setProblem(refused);
                  return;
                }
                send({ supplier_company_id: company ? Number(company.id) : null });
              });
            }}
          />
        ) : (
          <span className="pf-rv-value">
            {header.supplier_company_id == null
              ? "—"
              : (chosen?.name ??
                header.supplier_name ??
                candidates.find((c) => c.company_id === header.supplier_company_id)?.name ??
                "—")}
          </span>
        )}
        {candidates.length === 0 || picked ? null : (
          <span className="pf-rv-note">{t("review.header.partyHint")}</span>
        )}
      </div>
      <div className="pf-rv-field">
        <label className="pf-rv-label" htmlFor={fromId}>
          {t("review.header.validFrom")}
        </label>
        {editable ? (
          <DateField
            id={fromId}
            value={header.valid_from ?? ""}
            max={header.valid_until ?? undefined}
            onChange={(value) => {
              send({ valid_from: value || null });
            }}
          />
        ) : (
          <span className="pf-rv-value">{header.valid_from ? date(header.valid_from) : "—"}</span>
        )}
      </div>
      <div className="pf-rv-field">
        <label className="pf-rv-label" htmlFor={untilId}>
          {t("review.header.validUntil")}
        </label>
        {editable ? (
          <DateField
            id={untilId}
            value={header.valid_until ?? ""}
            min={header.valid_from ?? undefined}
            onChange={(value) => {
              send({ valid_until: value || null });
            }}
          />
        ) : (
          <span className="pf-rv-value">{header.valid_until ? date(header.valid_until) : "—"}</span>
        )}
      </div>
      {problem ? (
        <div className="pf-rv-wide">
          <Alert type="error" showIcon={false} message={problem} role="alert" />
        </div>
      ) : null}
    </>
  );
}

/**
 * Заявка: «Клиент» и «Человек» выбираются из записей, не вписываются (ADR-0028). Компания — единственное надёжное совпадение
 * или выбор из найденных кандидатов и из всех контрагентов; человек — из людей компании, иначе он заведётся из подписи письма.
 */
function RequestFields({ review }: { review: ImportReview }) {
  const { t } = useTranslation("imports");
  const queryClient = useQueryClient();
  const save = useSetImportHeader();
  const clientId = useId();
  const personId = useId();
  const [problem, setProblem] = useState<string | null>(null);
  const target = review.request;
  const candidates = target?.candidates ?? [];
  const company = target?.company ?? null;
  const contact = target?.contact ?? null;
  const picked: PickedCompany | null = company
    ? { id: String(company.id), name: company.name, inn: company.inn || null }
    : null;

  const send = (next: { company_id: number | null; contact_id: number | null }) => {
    setProblem(null);
    save.mutate(
      { id: review.import_id, data: next },
      {
        onSuccess: () => {
          void queryClient.invalidateQueries({
            queryKey: getGetImportReviewQueryKey(review.import_id),
          });
        },
        onError: (error) => {
          setProblem(actionReason(t, error, "imports"));
        },
      },
    );
  };
  const letterPerson = target?.from_letter ?? null;
  const personText = contact
    ? [contact.name, contact.position].filter(Boolean).join(", ")
    : t("review.header.clientNone");

  return (
    <>
      <div className="pf-rv-field">
        <label className="pf-rv-label" htmlFor={clientId}>
          {t("review.header.client")}
        </label>
        {review.editable ? (
          <CompanyPicker
            id={clientId}
            role="client"
            value={picked}
            onChange={(next) => {
              send({ company_id: next ? Number(next.id) : null, contact_id: null });
            }}
          />
        ) : (
          <span className="pf-rv-value">{company?.name ?? "—"}</span>
        )}
        {review.editable && !company && candidates.length > 0 ? (
          <ul className="pf-rv-candidates" data-testid="review-candidates">
            {candidates.map((candidate) => (
              <li key={candidate.company_id}>
                <span className="pf-rv-value">{candidate.name}</span>
                <span className="pf-rv-note">
                  {t(`review.header.candidateReason.${candidate.reason}`, {
                    defaultValue: "",
                  })}
                </span>
                <Button
                  size="small"
                  aria-label={`${t("review.header.candidateUse")}: ${candidate.name}`}
                  onClick={() => {
                    send({ company_id: candidate.company_id, contact_id: null });
                  }}
                >
                  {t("review.header.candidateUse")}
                </Button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
      {company ? (
        <div className="pf-rv-field">
          <label className="pf-rv-label" htmlFor={personId}>
            {t("review.header.person")}
          </label>
          {review.editable ? (
            <Select
              id={personId}
              allowClear
              value={contact?.id ?? undefined}
              placeholder={personText}
              placement="bottomLeft"
              options={(target?.contacts ?? []).map((c) => ({
                value: c.id,
                label: [c.name, c.position].filter(Boolean).join(", "),
              }))}
              notFoundContent={t("review.header.personNew")}
              onChange={(value: number | undefined) => {
                send({ company_id: company.id, contact_id: value ?? null });
              }}
            />
          ) : (
            <span className="pf-rv-value">{personText}</span>
          )}
          {review.editable && contact?.source === "from_letter" ? (
            <span className="pf-rv-note">{t("review.header.personNew")}</span>
          ) : null}
          {review.editable && target?.contact_hint ? (
            <span className="pf-rv-note">
              {t("review.header.personNameHint", { name: target.contact_hint.name })}
            </span>
          ) : null}
          {review.editable &&
          letterPerson &&
          contact?.source !== "from_letter" &&
          contact?.source !== "letter_match" &&
          contact?.source !== "chosen" &&
          !letterPerson.phone &&
          !letterPerson.email ? (
            <span className="pf-rv-note">{t("review.header.personNoChannel")}</span>
          ) : null}
        </div>
      ) : null}
      <NeededByField review={review} />
      {target?.historical ? (
        <div className="pf-rv-field pf-rv-wide">
          <span className="pf-rv-note">{t("review.header.historical")}</span>
        </div>
      ) : null}
      {target?.summary ? (
        <div className="pf-rv-field pf-rv-wide">
          <span className="pf-rv-label">{t("review.header.summary")}</span>
          <span className="pf-rv-value">{target.summary}</span>
        </div>
      ) : null}
      {problem ? (
        <div className="pf-rv-wide">
          <Alert type="error" showIcon={false} message={problem} role="alert" />
        </div>
      ) : null}
    </>
  );
}

/**
 * Шапка окна проверки (доска 151): сверху поля, которые правит человек (у прайса — поставщик и срок цен; поставщик
 * выбирается из контрагентов, а не вписывается), ниже то, что прочитал разбор, — для любого типа одним способом.
 */
export function ReviewHeader({ review }: { review: ImportReview }) {
  const { t } = useTranslation("imports");
  const { date } = useFormat();
  const { i18n } = useTranslation();
  const isRequest = review.type.code === REQUEST;
  // у заявки контрагента показывает выбор «Клиент» (с теми же кандидатами), сводка письма — суть в нём же
  const items = headerItems(review.recognized_header, t, (iso) => date(iso), {
    view: !review.editable,
    language: i18n.language,
  }).filter((item) => !isRequest || !REQUEST_SHOWN_ELSEWHERE.has(item.key));
  if (review.type.code !== PRICE_LIST && !isRequest && items.length === 0) return null;
  return (
    <section className="pf-rv-head" aria-label={t("review.header.label")}>
      {review.type.code === PRICE_LIST ? <SupplierField review={review} /> : null}
      {isRequest ? <RequestFields review={review} /> : null}
      {items.map((item) => (
        <div className="pf-rv-field" key={item.key}>
          <span className="pf-rv-label">{item.label}</span>
          {item.candidates ? (
            <ul className="pf-rv-candidates" data-testid="review-candidates">
              {item.candidates.map((candidate, index) => (
                <li key={`${candidate.name}:${String(index)}`}>
                  <span className="pf-rv-value">{candidate.name}</span>
                  {candidate.reason ? <span className="pf-rv-note">{candidate.reason}</span> : null}
                </li>
              ))}
            </ul>
          ) : (
            <span className={item.proposed ? "pf-rv-value pf-rv-ai" : "pf-rv-value"}>
              {item.value}
            </span>
          )}
          {item.note ? <span className="pf-rv-note">{item.note}</span> : null}
        </div>
      ))}
    </section>
  );
}
