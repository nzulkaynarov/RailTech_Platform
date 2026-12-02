import { Alert, App, Button, Checkbox, Form, Input, Select, Spin, Upload } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type {
  CalcProposalLine,
  CalcSheet,
  LegacyImportRef,
} from "../../../shared/api/generated/model";
import {
  useAddCalcLines,
  useGetCalcParse,
  useParseCalcFile,
  useParseCalcText,
} from "../../../shared/api/generated/platform-bff";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { LegacyImportLink } from "../../../shared/ui/LegacyImportLink";
import { calcRef, useApplySheet, useErrorText } from "./api";
import { pastedRows } from "./pasteRows";
import { useFormat } from "../../../shared/lib/useFormat";

const REASONS = new Set([
  "ai_disabled",
  "request_text_empty",
  "ai_extract_failed",
  "ai_budget_exceeded",
  "word_unavailable",
  "file_type_unsupported",
  "file_too_large",
]);
/** План 1.1: какие файлы заявки принимает разбор (тип и подпись проверяет ERP). */
const ARCHIVE_TYPES = [".docx", ".xlsx", ".xls", ".pdf", ".png", ".jpg", ".jpeg", ".webp"];
/** Текстовые файлы ERP разбирает, но архив «Импорт» (EDS) их не принимает — ответ 415, номера импорта нет. */
const TEXT_TYPES = [".csv", ".txt", ".tsv"];
const FILE_TYPES = [...ARCHIVE_TYPES, ...TEXT_TYPES].join(",");
type Kind = "goods" | "service";

/**
 * Разбор заявки в строки (SPEC-v3 §7.4; план 1.1): файл заявки (Word, Excel, PDF, фото) или текст — ИИ только ПРЕДЛАГАЕТ
 * строки; таблица, вставленная из Excel, разбирается сразу без ИИ. Ничего не пишется, пока сотрудник не отметит нужные и
 * не нажмёт «Добавить выбранные» (инвариант «код решает, модель предлагает»).
 */
export function ParseModal({ sheet, onClose }: { sheet: CalcSheet; onClose: () => void }) {
  const { qty } = useFormat();
  const { t } = useTranslation("calc");
  const { message } = App.useApp();
  const apply = useApplySheet();
  const errorText = useErrorText();
  const [text, setText] = useState(sheet.request.text);
  const [jobId, setJobId] = useState<string | null>(null);
  const [registered, setRegistered] = useState<LegacyImportRef | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [notArchived, setNotArchived] = useState(false);
  const [picked, setPicked] = useState<Record<number, boolean>>({});
  const [kinds, setKinds] = useState<Record<number, Kind>>({});
  const [local, setLocal] = useState<CalcProposalLine[] | null>(null);
  const defaultKind: Kind = sheet.rights.goods ? "goods" : "service";

  const queued = {
    onSuccess: (job: { job_id: string; registered_import?: LegacyImportRef }) => {
      setJobId(job.job_id);
      setRegistered(job.registered_import ?? null);
      setLocal(null);
      setPicked({});
      setKinds({});
    },
    onError: (error: unknown) => {
      const reason = error instanceof ApiError ? error.details["reason"] : undefined;
      setStartError(
        t("parse.failed", {
          reason: t(
            `parse.reasons.${typeof reason === "string" && REASONS.has(reason) ? reason : "other"}`,
          ),
        }),
      );
    },
  };
  const start = useParseCalcText({ mutation: queued });
  const startFile = useParseCalcFile({ mutation: queued });
  const result = useGetCalcParse(jobId ?? "", {
    query: {
      enabled: jobId !== null,
      refetchInterval: (query) => (query.state.data?.status === "pending" ? 2000 : false),
    },
  });
  const add = useAddCalcLines({
    mutation: {
      onSuccess: (next) => {
        apply(next);
        onClose();
      },
      onError: (error) => {
        void message.error(errorText(error));
      },
    },
  });

  const data = result.data;
  const lines: readonly CalcProposalLine[] = local ?? (data?.status === "done" ? data.lines : []);
  const isPicked = (index: number) => picked[index] ?? true;
  const kindOf = (index: number): Kind => kinds[index] ?? defaultKind;
  const chosen = lines
    .map((line, index) => ({ line, index }))
    .filter(({ index }) => isPicked(index));
  const failedReason = data?.status === "failed" ? (data.reason ?? "other") : null;

  return (
    <FormSheet
      layer="drawer"
      wide
      title={t("parse.title")}
      submitLabel={t("parse.addSelected", { count: chosen.length })}
      saving={add.isPending}
      // Пока строк нет, главная кнопка панели — загрузка файла; «Добавить выбранные» появляется со строками.
      readOnly={lines.length === 0}
      submitDisabled={chosen.length === 0}
      onSubmit={() => {
        add.mutate({
          number: calcRef(sheet.number),
          data: {
            ...(registered ? { import_id: registered.import_id } : {}),
            lines: chosen.map(({ line, index }) => ({
              name: line.name,
              quantity: line.quantity,
              kind: kindOf(index),
              ...(line.unit_code
                ? { unit_code: line.unit_code }
                : line.unit
                  ? { unit: line.unit }
                  : {}),
              ...(line.article ? { article: line.article } : {}),
              ...(line.note ? { note: line.note } : {}),
            })),
          },
        });
      }}
      onCancel={onClose}
    >
      <p>{t("parse.intro")}</p>
      {/* Форма начинается с загрузки (правило владельца): файл заявки сразу уходит в разбор. */}
      <div className="pf-calc-parse-file">
        <Upload
          accept={FILE_TYPES}
          maxCount={1}
          showUploadList={false}
          beforeUpload={(file) => {
            setStartError(null);
            setNotArchived(TEXT_TYPES.some((type) => file.name.toLowerCase().endsWith(type)));
            startFile.mutate({ number: calcRef(sheet.number), data: { file } });
            return false;
          }}
        >
          <Button type={lines.length === 0 ? "primary" : "default"} loading={startFile.isPending}>
            {t("parse.file")}
          </Button>
        </Upload>
        <span className="pf-hint">{t("parse.fileHint")}</span>
      </div>
      <Form
        layout="vertical"
        onFinish={() => {
          setStartError(null);
          setNotArchived(false);
          // Таблица из Excel — строки сразу, без ИИ (план 1.1); иначе текст уходит на ИИ-разбор.
          const pasted = pastedRows(text);
          if (pasted) {
            setJobId(null);
            setRegistered(null);
            setPicked({});
            setKinds({});
            setLocal(pasted);
            return;
          }
          setLocal(null);
          start.mutate({ number: calcRef(sheet.number), data: { text } });
        }}
      >
        <Form.Item label={t("parse.text")} extra={t("parse.textHint")} htmlFor="pf-calc-parse-text">
          <Input.TextArea
            id="pf-calc-parse-text"
            value={text}
            autoSize={{ minRows: 3, maxRows: 8 }}
            maxLength={20000}
            onChange={(event) => {
              setText(event.target.value);
            }}
          />
        </Form.Item>
        <Button htmlType="submit" loading={start.isPending} disabled={!text.trim()}>
          {t("parse.start")}
        </Button>
      </Form>
      {startError ? (
        <Alert type="error" showIcon message={startError} className="pf-calc-gap" />
      ) : null}
      <LegacyImportLink registered={registered} />
      {notArchived && jobId !== null && registered === null ? (
        <Alert
          type="info"
          showIcon={false}
          className="pf-calc-gap"
          message={t("parse.notArchived", { formats: ARCHIVE_TYPES.join(", ") })}
        />
      ) : null}
      {jobId !== null && (data === undefined || data.status === "pending") ? (
        <div className="pf-calc-gap" role="status">
          <Spin size="small" /> {t("parse.pending")}
        </div>
      ) : null}
      {failedReason ? (
        <Alert
          type="error"
          showIcon
          className="pf-calc-gap"
          message={t("parse.failed", {
            reason: t(`parse.reasons.${REASONS.has(failedReason) ? failedReason : "other"}`),
          })}
        />
      ) : null}
      {data?.status === "done" && lines.length === 0 ? (
        <p className="pf-hint pf-calc-gap">{t("parse.nothing")}</p>
      ) : null}
      {lines.length ? (
        <fieldset className="pf-calc-proposal pf-calc-gap">
          <legend>{local ? t("parse.pasted") : t("parse.proposal")}</legend>
          {!local && data?.truncated ? (
            <p className="pf-hint">{t("parse.truncated", { count: data.recognized ?? 0 })}</p>
          ) : null}
          <ul>
            {lines.map((line, index) => (
              <li key={`${line.name}-${String(index)}`}>
                <Checkbox
                  checked={isPicked(index)}
                  onChange={(event) => {
                    setPicked((prev) => ({ ...prev, [index]: event.target.checked }));
                  }}
                >
                  {line.name} · {qty(line.quantity)} {line.unit}
                  {line.article ? <span className="pf-hint"> · {line.article}</span> : null}
                </Checkbox>
                <Select<Kind>
                  size="small"
                  value={kindOf(index)}
                  aria-label={`${t("add.kind")}: ${line.name}`}
                  onChange={(value) => {
                    setKinds((prev) => ({ ...prev, [index]: value }));
                  }}
                  options={[
                    { value: "goods", label: t("add.kindGoods"), disabled: !sheet.rights.goods },
                    {
                      value: "service",
                      label: t("add.kindService"),
                      disabled: !sheet.rights.services,
                    },
                  ]}
                />
              </li>
            ))}
          </ul>
        </fieldset>
      ) : null}
    </FormSheet>
  );
}
