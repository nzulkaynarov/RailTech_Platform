import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Skeleton } from "antd";
import { Suspense, lazy } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import {
  getDownloadSigningDocumentQueryKey,
  getDownloadSigningDocumentUrl,
  useGetSigningDocument,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import { DefinitionList } from "../../../shared/ui/DefinitionList";

const PdfViewer = lazy(() => import("../../../shared/ui/PdfViewer"));

/** Пока ERP строит PDF (202), спрашиваем снова, мс */
const PDF_RETRY_MS = 3000;

/** Что ждёт визы или подписи: клиент, вид и номер, сумма, проект (CONTRACT-SIGN-1). */
export function SigningFacts({
  id,
  amount,
  currency,
  signing = false,
}: {
  id: string;
  amount: string | null;
  currency: string | null;
  /** Это шаг подписи, а не виза: по его кнопке клиенту может уйти отметка */
  signing?: boolean;
}) {
  const { t } = useTranslation("approvals");
  const { money } = useFormat();
  const card = useGetSigningDocument(id);
  if (card.isPending) return <Skeleton active paragraph={{ rows: 3 }} title={false} />;
  if (card.isError) {
    return <Alert type="error" showIcon role="alert" message={t("signing.factsFailed")} />;
  }
  const { kind, number, client_name: client, deal_number: deal } = card.data;
  return (
    <>
      <DefinitionList
        items={[
          { label: t("signing.facts.client"), value: client },
          {
            label: t("signing.facts.document"),
            value: t(`signing.kind.${kind}`, { number }),
          },
          ...(amount
            ? [{ label: t("signing.facts.amount"), value: money(amount, { currency }) }]
            : []),
          ...(deal ? [{ label: t("signing.facts.project"), value: deal }] : []),
        ]}
      />
      {signing ? <ClientReceives info={card.data.client_receives} /> : null}
    </>
  );
}

/** Сам документ, который визируют или подписывают, общим просмотрщиком. */
export function SigningFile({ id, name }: { id: string; name: string }) {
  const { t } = useTranslation("approvals");
  const url = getDownloadSigningDocumentUrl(id);
  const file = useQuery({
    queryKey: getDownloadSigningDocumentQueryKey(id),
    staleTime: Infinity,
    gcTime: 0,
    refetchInterval: (query) => (query.state.data === null ? PDF_RETRY_MS : false),
    queryFn: async (): Promise<ArrayBuffer | null> => {
      const response = await fetch(url, { credentials: "same-origin" });
      if (!response.ok) {
        throw new ApiError(response.status, "HTTP_ERROR", `HTTP ${String(response.status)}`);
      }
      return response.status === 202 ? null : response.arrayBuffer();
    },
  });
  if (file.isError) {
    return (
      <Alert
        type="error"
        showIcon
        role="alert"
        message={t("signing.fileFailed")}
        action={
          <Button
            size="small"
            onClick={() => {
              void file.refetch();
            }}
          >
            {t("state.retry")}
          </Button>
        }
      />
    );
  }
  if (!file.data) {
    return (
      <>
        {file.data === null ? <p role="status">{t("signing.filePending")}</p> : null}
        <Skeleton active paragraph={{ rows: 6 }} title={false} />
      </>
    );
  }
  return (
    <Suspense fallback={<Skeleton active paragraph={{ rows: 6 }} title={false} />}>
      <PdfViewer data={file.data} name={name} />
    </Suspense>
  );
}
