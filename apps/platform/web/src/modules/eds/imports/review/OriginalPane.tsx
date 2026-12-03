import { useQuery } from "@tanstack/react-query";
import { Button, Skeleton } from "antd";
import { Suspense, lazy, useState } from "react";
import { useTranslation } from "react-i18next";

import { actionReason } from "../../../../shared/api/actionError";
import { downloadFile } from "../../../../shared/api/download";
import { ApiError } from "../../../../shared/api/errors";
import {
  getDownloadEdsImportSourceQueryKey,
  getDownloadEdsImportSourceUrl,
} from "../../../../shared/api/generated/platform-bff";
import { previewType } from "./previewType";

const PdfViewer = lazy(() => import("../../../../shared/ui/PdfViewer"));

/**
 * Оригинал рядом с проверкой (ADR-0034 §3): тот же файл, что хранит реестр импортов. Подсветка выбранной строки в
 * оригинале появится вместе с положением строки на странице (разбор его пока не отдаёт).
 */
export function OriginalPane({ importId, fileName }: { importId: string; fileName: string }) {
  const { t } = useTranslation("imports");
  const type = previewType(fileName);
  const [problem, setProblem] = useState<string | null>(null);
  const bytes = useQuery({
    enabled: type !== null,
    queryKey: getDownloadEdsImportSourceQueryKey(importId),
    staleTime: 60_000,
    retry: false,
    queryFn: async (): Promise<ArrayBuffer> => {
      const response = await fetch(getDownloadEdsImportSourceUrl(importId), {
        credentials: "same-origin",
      });
      if (!response.ok)
        throw new ApiError(response.status, "HTTP_ERROR", `HTTP ${String(response.status)}`);
      return response.arrayBuffer();
    },
  });
  const download = () => {
    void downloadFile(getDownloadEdsImportSourceUrl(importId), fileName).catch((error: unknown) => {
      setProblem(actionReason(t, error, "imports"));
    });
  };
  return (
    <aside className="pf-rv-orig" aria-label={t("review.original.label")}>
      <div className="pf-rv-orig-head">
        <span>{t("review.original.title")}</span>
        <Button type="link" className="pf-rv-link" onClick={download}>
          {t("panel.download")}
        </Button>
      </div>
      {type === null ? (
        <p className="pf-hint">{t("review.original.noPreview")}</p>
      ) : bytes.isPending ? (
        <Skeleton active paragraph={{ rows: 8 }} title={false} />
      ) : bytes.isError ? (
        <p className="pf-hint">{t("review.original.failed")}</p>
      ) : (
        <Suspense fallback={<Skeleton active paragraph={{ rows: 8 }} title={false} />}>
          <PdfViewer
            data={bytes.data}
            name={fileName}
            type={type}
            onDownload={download}
            panelDownload={false}
          />
        </Suspense>
      )}
      {problem ? (
        <p className="pf-hint" role="alert">
          {problem}
        </p>
      ) : null}
    </aside>
  );
}
