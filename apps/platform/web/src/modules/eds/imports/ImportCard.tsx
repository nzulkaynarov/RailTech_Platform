import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Skeleton } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";
import { useUnreadReason } from "./useUnreadReason";

import { useViewport } from "../../../app/shell/useViewport";

import { doersSentence } from "../../../features/capabilities/holders";
import { RefButton } from "../../../features/capabilities/RefLink";
import { useFormat } from "../../../shared/lib/useFormat";
import { actionReason } from "../../../shared/api/actionError";
import { downloadFile } from "../../../shared/api/download";
import {
  getDownloadEdsImportSourceUrl,
  useCancelEdsImport,
  useGetEdsImport,
  useGetImportReview,
  useRereadEdsImport,
  useStartManualImport,
} from "../../../shared/api/generated/platform-bff";
import { Dialog } from "../../../shared/ui/Dialog";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { ArrowLeftIcon } from "../../../shared/ui/lucide";
import { sourceRefText } from "../../../shared/ui/LegacyImportLink";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { PersonRefCell } from "../../PersonRefCell";
import { CreatedList } from "./CreatedList";
import { ImportStateTag } from "./ImportStateTag";
import { canOpenReview, reviewPath } from "./importPath";
import { useAuth } from "../../../app/auth/useAuth";
import { typeLabel } from "./params";

/** Тип одним нажатием (ADR-0034 §1): коды типов ERP, которые читает служба распознавания. */
const CHOICES = [
  { code: "price_list", label: "panel.reread.price" },
  { code: "request", label: "panel.reread.request" },
] as const;

/** Где работу по прочитанному файлу можно закончить: экран, куда идти, по коду типа (ADR-0034 §1). */
const NEXT_STEP: Record<string, string> = {
  letter_in: "/eds/inbox",
};

/**
 * Импорт в боковом окне (ИМП-1г, доска 150): номер, файл со ссылкой «Скачать исходный файл», тип («—», пока не известен),
 * откуда, кто и когда, состояние с причиной, что создано, «Отменить импорт» для автора, пока EDS разрешает. «Продолжить»
 * ведёт в окно проверки (ИМП-2Б), у завершённого — «Открыть проверку» (только просмотр).
 */
export function ImportCard({ id, onClose }: { id: string; onClose: () => void }) {
  const { t } = useTranslation("imports");
  const { t: tc } = useTranslation("capabilities");
  const reasonText = useUnreadReason();
  const { rowTime } = useFormat();
  const { mobile } = useViewport();
  const queryClient = useQueryClient();
  const { me } = useAuth();
  // Пока ERP читает файл, карточка сама подхватывает итог.
  const query = useGetEdsImport(id, {
    query: { refetchInterval: (q) => (q.state.data?.state === "parsing" ? 3000 : false) },
  });
  // Клиент созданной заявки — из просмотра проверки (только для завершённого импорта заявки)
  const forRequest = query.data?.state === "done" && query.data.type_code === "request";
  const review = useGetImportReview(
    id,
    { limit: 1 },
    { query: { enabled: forRequest, retry: false } },
  );
  const cancel = useCancelEdsImport();
  const reread = useRereadEdsImport();
  const manual = useStartManualImport();
  const navigate = useNavigate();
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
  // Окно проверки открывает ERP: его ответ (`can_review`) главный, права раздела — только если ответа нет
  const canReview = item.can_review ?? canOpenReview(me, item.mine);
  const file = item.file ?? item.parts[0]?.file ?? null;
  // «Не прочитан» с известным типом: то же действие «Открыть проверку» даёт пустую таблицу, строки вводятся вручную
  const manualType =
    item.state === "unreadable" &&
    item.can_reread &&
    !item.source_ref?.startsWith("legacy:") &&
    CHOICES.some(({ code }) => code === item.type_code)
      ? item.type_code
      : null;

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
  // Выход из тупика: тип не определён — выбрать его одним нажатием; иначе — прочитать заново с прежней подсказкой.
  const doReread = (typeCode?: string) => {
    setProblem(null);
    reread.mutate(
      { id, data: typeCode ? { type_code: typeCode } : {} },
      {
        onSuccess: () => {
          void refresh();
        },
        onError: (error) => {
          setProblem(actionReason(t, error, "imports"));
        },
      },
    );
  };
  // Второй выход из тупика: пустая таблица выбранного типа, строки — вручную (оригинал остаётся рядом).
  const doManual = (typeCode: string) => {
    setProblem(null);
    manual.mutate(
      { id, data: { type_code: typeCode } },
      {
        onSuccess: () => {
          void refresh();
          void navigate(reviewPath(id));
        },
        onError: (error) => {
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
          {
            label: t("panel.created"),
            value: (
              <CreatedList
                links={item.links}
                client={review.data?.request?.company?.name ?? null}
              />
            ),
          },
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
      {item.state === "awaiting_review" && !item.source_ref?.startsWith("legacy:") ? (
        <NextStep typeCode={item.type_code} />
      ) : null}
      {item.can_reread ? (
        <div className="pf-import-reread" data-testid="import-reread">
          <p className="pf-import-label">
            {t(item.type_code === null ? "panel.reread.question" : "panel.reread.change")}
          </p>
          <div className="pf-import-actions">
            {CHOICES.map(({ code, label }) => (
              <Button
                key={code}
                type="primary"
                ghost
                loading={reread.isPending && reread.variables.data.type_code === code}
                // Файл уже прочитан этим типом: повторное чтение — тот же итог и лишний платный вызов
                disabled={
                  reread.isPending || (item.state === "awaiting_review" && item.type_code === code)
                }
                onClick={() => {
                  doReread(code);
                }}
              >
                {t(label)}
              </Button>
            ))}
          </div>
          {item.state !== "awaiting_review" && item.unread_reason !== "type_unknown" ? (
            <div className="pf-import-actions">
              <Button
                loading={reread.isPending && reread.variables.data.type_code === undefined}
                disabled={reread.isPending}
                onClick={() => {
                  doReread();
                }}
              >
                {t("panel.reread.again")}
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
      {problem ? <Alert type="error" showIcon={false} message={problem} role="alert" /> : null}
      {item.request_number ? (
        // «Разбор заявки»: строки проверяются и добавляются в самом расчёте — окна проверки у такого импорта нет
        <div className="pf-import-actions">
          <RefButton
            size="middle"
            path={`/erp/calc/${encodeURIComponent(item.request_number)}`}
            {...(item.state === "awaiting_review" ? { type: "primary" as const } : {})}
          >
            {t("panel.openCalc")}
          </RefButton>
        </div>
      ) : (item.state === "awaiting_review" || item.state === "done") && canReview ? (
        <div className="pf-import-actions">
          <LinkButton
            to={reviewPath(id)}
            {...(item.state === "awaiting_review" ? { type: "primary" as const } : {})}
          >
            {t("panel.openReview")}
          </LinkButton>
        </div>
      ) : manualType && canReview ? (
        <div className="pf-import-actions" data-testid="import-manual">
          <Button
            type="primary"
            loading={manual.isPending}
            disabled={manual.isPending}
            onClick={() => {
              doManual(manualType);
            }}
          >
            {t("panel.openReview")}
          </Button>
        </div>
      ) : item.review_who_can?.length ? (
        // WAY-OUT-3: the author too — whoever may not review is told who does
        <p className="pf-import-hint" data-testid="import-review-by">
          {doersSentence(tc, item.review_who_can, "imports:panel.reviewers")}
        </p>
      ) : item.state === "awaiting_review" && !item.mine && item.author ? (
        // Автор открывает проверку своего импорта всегда (ERP пускает автора) и видит его сам; роль не называем: чужой импорт видят не все
        <p className="pf-import-hint" data-testid="import-review-by">
          {t("panel.reviewBy", { name: item.author.name })}
        </p>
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

/** Подсказка у письма: работа с ним — во «Входящих»; у прайса и заявки вход в окно проверки — кнопка «Открыть проверку». */
function NextStep({ typeCode }: { typeCode: string | null }) {
  const { t } = useTranslation("imports");
  const to = typeCode ? NEXT_STEP[typeCode] : undefined;
  if (!typeCode || !to) return null;
  return (
    <div className="pf-import-next" data-testid="import-next">
      <p className="pf-hint">{t(`panel.next.${typeCode}`)}</p>
      <p>
        <Link className="pf-focusable" to={to}>
          {t(`panel.next.${typeCode}Link`)}
        </Link>
      </p>
    </div>
  );
}
