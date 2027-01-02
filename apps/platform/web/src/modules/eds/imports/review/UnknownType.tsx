import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { canEdit } from "../../../../app/access";
import { useAuth } from "../../../../app/auth/useAuth";
import { AskAdminLink } from "../../../../features/capabilities/AskAdminLink";
import { doersSentence } from "../../../../features/capabilities/holders";
import { actionReason } from "../../../../shared/api/actionError";
import type { ImportReview } from "../../../../shared/api/generated/model";
import {
  getGetImportReviewQueryKey,
  useCancelEdsImport,
  useConfirmImportType,
  useGetEdsImport,
} from "../../../../shared/api/generated/platform-bff";
import { Dialog } from "../../../../shared/ui/Dialog";
import { importPath } from "../importPath";
import { typeLabel } from "../params";
import { DICTIONARY } from "./reviewModel";
import { OriginalPane } from "./OriginalPane";

/**
 * Тип не определён (IMPORT-TRUE-1): строк и «Создать…» нет, пока человек не назвал тип. Документ не из этих типов
 * регистрируется входящим (кто это делает) или импорт отменяется.
 */
export function UnknownType({ review }: { review: ImportReview }) {
  const { t } = useTranslation("imports");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const confirmType = useConfirmImportType();
  const cancel = useCancelEdsImport();
  const card = useGetEdsImport(review.import_id);
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const fail = (error: unknown) => {
    setProblem(actionReason(t, error, "imports"));
  };
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: getGetImportReviewQueryKey(review.import_id) }),
      queryClient.invalidateQueries({
        predicate: (q) => String(q.queryKey[0]).startsWith("/api/v1/eds/imports"),
      }),
    ]);
  // Список даёт сервер по правам спросившего; справочник по файлу не узнаётся — его грузят со страницы справочников
  const options = review.type.options.filter((code) => code !== DICTIONARY);
  const choosers = review.type.who_can ?? [];

  return (
    <div className="pf-rv-split">
      <div className="pf-rv-main" data-testid="review-unknown-type">
        <Alert
          type="info"
          showIcon={false}
          message={t("review.unknownType.title")}
          description={options.length > 0 ? t("review.unknownType.text") : undefined}
        />
        {options.length === 0 ? (
          <p data-testid="unknown-type-who">
            {doersSentence(tc, choosers, "imports:review.unknownType.choosers")}
            {choosers.length === 0 ? <AskAdminLink /> : null}
          </p>
        ) : null}
        <div className="pf-import-actions">
          {options.map((code) => (
            <Button
              key={code}
              type="primary"
              ghost
              loading={confirmType.isPending && confirmType.variables.data.type_code === code}
              disabled={confirmType.isPending}
              onClick={() => {
                setProblem(null);
                confirmType.mutate(
                  { id: review.import_id, data: { type_code: code } },
                  { onSuccess: () => void refresh(), onError: fail },
                );
              }}
            >
              {typeLabel(t, code)}
            </Button>
          ))}
        </div>
        {canEdit(me, "eds.inbox.register") ? (
          <p className="pf-hint">
            {t("review.unknownType.register")}{" "}
            <Link className="pf-focusable" to="/eds/register">
              {t("review.unknownType.registerAction")}
            </Link>
          </p>
        ) : (
          <p className="pf-hint">{t("review.unknownType.notProcessed")}</p>
        )}
        <div className="pf-import-actions">
          {card.data?.can_cancel ? (
            <Button
              danger
              onClick={() => {
                setAsking(true);
              }}
            >
              {t("panel.cancel")}
            </Button>
          ) : null}
          {card.data ? (
            <Link className="pf-focusable" to={importPath(review.import_id)}>
              {t("review.openCard")}
            </Link>
          ) : null}
        </div>
        {problem ? <Alert type="error" showIcon={false} message={problem} role="alert" /> : null}
      </div>
      <OriginalPane importId={review.import_id} fileName={review.file_name} />
      {asking ? (
        <Dialog
          title={`${t("panel.cancel")} ${review.number}?`}
          okLabel={t("panel.cancel")}
          danger
          loading={cancel.isPending}
          onOk={() => {
            cancel.mutate(
              { id: review.import_id },
              {
                onSuccess: () => {
                  void refresh();
                  void navigate(importPath(review.import_id));
                },
                onError: (error) => {
                  setAsking(false);
                  fail(error);
                },
              },
            );
          }}
          onCancel={() => {
            setAsking(false);
          }}
        >
          {review.file_name}
        </Dialog>
      ) : null}
    </div>
  );
}
