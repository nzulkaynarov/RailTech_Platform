import { useQueryClient } from "@tanstack/react-query";
import { Alert } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { actionReason } from "../../../../shared/api/actionError";
import type { ImportReview } from "../../../../shared/api/generated/model";
import {
  getGetImportReviewQueryKey,
  useSetImportHeader,
} from "../../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../../shared/lib/useFormat";
import { DateField } from "../../../../shared/ui/DateField";
import { CompanyPicker, type PickedCompany } from "../../../../shared/ui/pickers";
import { headerItems } from "./headerItems";
import { PRICE_LIST } from "./reviewModel";

type Candidate = { company_id?: number; name?: string; reason?: string };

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
            value={picked}
            onChange={(company) => {
              setPicked(company);
              setChosen(company);
              send({ supplier_company_id: company ? Number(company.id) : null });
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
 * Шапка окна проверки (доска 151): сверху поля, которые правит человек (у прайса — поставщик и срок цен; поставщик
 * выбирается из контрагентов, а не вписывается), ниже то, что прочитал разбор, — для любого типа одним способом.
 */
export function ReviewHeader({ review }: { review: ImportReview }) {
  const { t } = useTranslation("imports");
  const { date } = useFormat();
  const items = headerItems(review.recognized_header, t, (iso) => date(iso));
  if (review.type.code !== PRICE_LIST && items.length === 0) return null;
  return (
    <section className="pf-rv-head" aria-label={t("review.header.label")}>
      {review.type.code === PRICE_LIST ? <SupplierField review={review} /> : null}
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
