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

/** Выбранный поставщик помним в браузере по номеру импорта: ответ окна отдаёт только его идентификатор */
type Candidate = { company_id?: number; name?: string; reason?: string };

const NAME_KEY = (importId: string) => `rt-pf-import-supplier-${importId}`;
function rememberedName(importId: string, id: number): string | null {
  try {
    const raw = window.localStorage.getItem(NAME_KEY(importId));
    const saved = raw ? (JSON.parse(raw) as { id: number; name: string }) : null;
    return saved?.id === id ? saved.name : null;
  } catch {
    return null;
  }
}
function remember(importId: string, id: number, name: string): void {
  try {
    window.localStorage.setItem(NAME_KEY(importId), JSON.stringify({ id, name }));
  } catch {
    // хранилища нет — название покажется после выбора, а не после перезагрузки
  }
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
    const name =
      rememberedName(review.import_id, id) ??
      candidates.find((c) => c.company_id === id)?.name ??
      t("review.header.supplierChosen");
    return { id: String(id), name, inn: null };
  });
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
              if (company) remember(review.import_id, Number(company.id), company.name);
              send({ supplier_company_id: company ? Number(company.id) : null });
            }}
          />
        ) : (
          <span className="pf-rv-value">{picked?.name ?? "—"}</span>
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
          <span className={item.proposed ? "pf-rv-value pf-rv-ai" : "pf-rv-value"}>
            {item.value}
          </span>
          {item.note ? <span className="pf-rv-note">{item.note}</span> : null}
        </div>
      ))}
    </section>
  );
}
