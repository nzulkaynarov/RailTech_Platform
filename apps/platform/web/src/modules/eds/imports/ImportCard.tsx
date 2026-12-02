import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Skeleton } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useUnreadReason } from "./useUnreadReason";

import { useViewport } from "../../../app/shell/useViewport";

import { useFormat } from "../../../shared/lib/useFormat";
import { actionReason } from "../../../shared/api/actionError";
import { downloadFile } from "../../../shared/api/download";
import {
  getDownloadEdsImportSourceUrl,
  useCancelEdsImport,
  useGetEdsImport,
} from "../../../shared/api/generated/platform-bff";
import { Dialog } from "../../../shared/ui/Dialog";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { ArrowLeftIcon } from "../../../shared/ui/lucide";
import { sourceRefText } from "../../../shared/ui/LegacyImportLink";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { PersonRefCell } from "../../PersonRefCell";
import { CreatedList } from "./CreatedList";
import { ImportStateTag } from "./ImportStateTag";
import { reviewPath } from "./importPath";
import { typeLabel } from "./params";

/**
 * Импорт в боковом окне (ИМП-1г, доска 150): номер, файл со ссылкой «Скачать исходный файл», тип («—», пока не известен),
 * откуда, кто и когда, состояние с причиной, что создано, «Отменить импорт» для автора, пока EDS разрешает. «Продолжить»
 * ведёт в окно проверки (ИМП-2Б), у завершённого — «Открыть проверку» (только просмотр).
 */
export function ImportCard({ id, onClose }: { id: string; onClose: () => void }) {
  const { t } = useTranslation("imports");
  const reasonText = useUnreadReason();
  const { rowTime } = useFormat();
  const { mobile } = useViewport();
  const queryClient = useQueryClient();
  const query = useGetEdsImport(id);
  const cancel = useCancelEdsImport();
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  if (query.isPending) return <Skeleton active paragraph={{ rows: 6 }} />;
  if (query.isError)
    return (
      <div className="pf-import-card">
        <Alert type="error" showIcon={false} message={t("panel.loadError")} />
        <Button onClick={onClose}>{t("panel.close")}</Button>
      </div>
    );
  const item = query.data;
  const file = item.file ?? item.parts[0]?.file ?? null;

  const refresh = () =>
    queryClient.invalidateQueries({
      predicate: (q) => String(q.queryKey[0]).startsWith("/api/v1/eds/imports"),
    });
  const doCancel = () => {
    cancel.mutate(
      { id },
      {
        onSuccess: () => {
          setAsking(false);
          setProblem(null);
          void refresh();
        },
        onError: (error) => {
          setAsking(false);
          setProblem(actionReason(t, error, "imports"));
        },
      },
    );
  };
  const download = () => {
    void downloadFile(getDownloadEdsImportSourceUrl(id), file?.name ?? item.number).catch(
      (error: unknown) => {
        setProblem(actionReason(t, error, "imports"));
      },
    );
  };

  return (
    <div className="pf-import-card">
      {mobile ? (
        <Button type="link" className="pf-import-back" icon={<ArrowLeftIcon />} onClick={onClose}>
          {t("panel.back")}
        </Button>
      ) : null}
      <DefinitionList
        items={[
          {
            label: t("panel.number"),
            value: <span className="pf-import-number">{item.number}</span>,
          },
          {
            label: t("panel.file"),
            value: file ? (
              <>
                <span className="pf-import-file">{file.name}</span>
                <Button type="link" className="pf-import-link" onClick={download}>
                  {t("panel.download")}
                </Button>
              </>
            ) : (
              t("textName")
            ),
          },
          { label: t("panel.type"), value: typeLabel(t, item.type_code) },
          {
            label: t("panel.source"),
            value: item.source_ref
              ? `${t(`source.${item.source}`)} · ${sourceRefText(item.source_ref, t) ?? item.source_ref}`
              : t(`source.${item.source}`),
          },
          {
            label: t("panel.author"),
            value: (
              <>
                {item.mine ? (
                  t("you")
                ) : item.author ? (
                  <PersonRefCell person={item.author} caption={null} />
                ) : (
                  t("partner")
                )}
                <span className="pf-import-reason">{rowTime(item.created_at)}</span>
              </>
            ),
          },
          {
            label: t("panel.state"),
            value: (
              <>
                <ImportStateTag state={item.state} />
                {item.unread_reason ? (
                  <span className="pf-import-reason">{reasonText(item.unread_reason)}</span>
                ) : null}
              </>
            ),
          },
          { label: t("panel.created"), value: <CreatedList links={item.links} /> },
          ...(item.parts.length > 0
            ? [
                {
                  label: t("panel.parts"),
                  value: (
                    <ul className="pf-import-list">
                      {item.parts.map((part) => (
                        <li key={part.number}>
                          {part.number} · {part.file.name}
                        </li>
                      ))}
                    </ul>
                  ),
                },
              ]
            : []),
        ]}
      />
      {problem ? <Alert type="error" showIcon={false} message={problem} role="alert" /> : null}
      {item.state === "awaiting_review" || item.state === "done" ? (
        <div className="pf-import-actions">
          <LinkButton
            to={reviewPath(id)}
            {...(item.state === "awaiting_review" ? { type: "primary" as const } : {})}
          >
            {t(item.state === "awaiting_review" ? "panel.continue" : "panel.openReview")}
          </LinkButton>
        </div>
      ) : null}
      {item.can_cancel ? (
        <div className="pf-import-actions">
          <Button
            danger
            onClick={() => {
              setAsking(true);
            }}
          >
            {t("panel.cancel")}
          </Button>
        </div>
      ) : null}
      {asking ? (
        <Dialog
          title={`${t("panel.cancel")} ${item.number}?`}
          okLabel={t("panel.cancel")}
          danger
          loading={cancel.isPending}
          onOk={doCancel}
          onCancel={() => {
            setAsking(false);
          }}
        >
          {file?.name ?? item.number}
        </Dialog>
      ) : null}
    </div>
  );
}
