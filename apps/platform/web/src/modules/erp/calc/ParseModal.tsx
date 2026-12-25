import { useReasonOf } from "../../../shared/api/actionError";
import { Alert, App, Button, Checkbox, Form, Input, Select, Spin, Upload } from "antd";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type {
  CalcProposalLine,
  CalcSheet,
  LegacyImportRef,
} from "../../../shared/api/generated/model";
import {
  cancelEdsImport,
  useAddCalcLines,
  useGetCalcParse,
  useParseCalcFile,
  useParseCalcRequestFile,
  useParseCalcText,
} from "../../../shared/api/generated/platform-bff";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { LegacyImportLink } from "../../../shared/ui/LegacyImportLink";
import { calcRef, useApplySheet } from "./api";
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
  "file_missing",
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
  const { qty, date } = useFormat();
  const { t } = useTranslation("calc");
  const { message } = App.useApp();
  const apply = useApplySheet();
  const errorText = useReasonOf("calc");
  const [text, setText] = useState(sheet.request.text);
  const [jobId, setJobId] = useState<string | null>(null);
  const [registered, setRegistered] = useState<LegacyImportRef | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [notArchived, setNotArchived] = useState(false);
  // Источник окна — приложенный файл (его номер): без живого импорта строки остались бы без происхождения
  const [attachedFile, setAttachedFile] = useState<number | null>(null);
  const [picked, setPicked] = useState<Record<number, boolean>>({});
  const [kinds, setKinds] = useState<Record<number, Kind>>({});
  const [local, setLocal] = useState<CalcProposalLine[] | null>(null);
  const defaultKind: Kind = sheet.rights.goods ? "goods" : "service";
  // Одно окно разбора — один импорт в архиве: прежний, не доведённый до «Добавить выбранные», закрывается
  // существующей отменой (по нему ничего не создано). Отказ отмены (уже применён, закрыт) не мешает работе.
  const open = useRef<string | null>(null);
  // Задание ещё идёт: закрытие окна его импорт не отменяет — повторное окно по тому же файлу получит этот же
  // импорт (ERP хранит его при задании), а результат дойдёт до импорта и без окна.
  const running = useRef(false);
  const release = (keepalive = false) => {
    const previous = open.current;
    open.current = null;
    if (previous)
      void cancelEdsImport(previous, keepalive ? { keepalive } : {}).catch(() => undefined);
  };
  useEffect(() => {
    // Уход со страницы (закрытие вкладки, «назад», внешняя ссылка) — тоже закрытие окна без добавления
    const leave = () => {
      if (!running.current) release(true);
    };
    // Страница вернулась из кеша переходов: отменённый при уходе импорт больше не наш
    const back = (event: PageTransitionEvent) => {
      if (event.persisted && !open.current) setRegistered(null);
    };
    window.addEventListener("pagehide", leave);
    window.addEventListener("pageshow", back);
    return () => {
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("pageshow", back);
      if (!running.current) release(); // окно закрыто без «Добавить выбранные»
    };
  }, []);

  const queued = {
    onSuccess: (job: { job_id: string; registered_import?: LegacyImportRef }) => {
      // Повтор по уже идущему разбору: тот же номер, нового импорта нет — прежний остаётся за окном
      if (job.job_id === jobId && !job.registered_import) return;
      const next = job.registered_import?.import_id ?? null;
      // Тот же живой импорт (повтор после сбоя опроса, возврат к готовому разбору) окно не отменяет:
      // строки уйдут именно под ним. Другой — новый разбор в этом окне, прежний импорт закрывается.
      if (!next || next !== open.current) release();
      open.current = next;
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
  const startAttached = useParseCalcRequestFile({ mutation: queued });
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
      onError: (error, variables) => {
        // не записалось: импорт снова за окном (его отменит закрытие без добавления)
        open.current = variables.data.import_id ?? open.current;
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
  // Файлы, уже приложенные к заявке: разбор идёт по номеру файла, без повторной загрузки.
  const attached = sheet.request.files ?? [];
  const fits = (name: string) =>
    FILE_TYPES.split(",").some((type) => name.toLowerCase().endsWith(type));
  // Разбор приложенного файла остался без живого импорта (окно вернулось из кеша, импорт закрыт):
  // «Добавить выбранные» недоступна, пока файл не разобран ещё раз
  const lostImport = attachedFile !== null && lines.length > 0 && registered === null;
  const fitting = attached.filter((file) => fits(file.name));
  const busy =
    startAttached.isPending ||
    startFile.isPending ||
    // упавший опрос результата не держит кнопки заблокированными
    (jobId !== null && !result.isError && (data === undefined || data.status === "pending"));
  useEffect(() => {
    running.current = busy;
  }, [busy]);

  return (
    <FormSheet
      layer="drawer"
      wide
      title={t("parse.title")}
      submitLabel={t("parse.addSelected", { count: chosen.length })}
      saving={add.isPending}
      // Пока строк нет, главная кнопка панели — загрузка файла; «Добавить выбранные» появляется со строками.
      readOnly={lines.length === 0}
      submitDisabled={chosen.length === 0 || lostImport}
      onSubmit={() => {
        // Импорт уходит со строками: с этого момента окно его не отменяет, даже если закрыть до ответа
        open.current = null;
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
      // пока строки записываются, окно не закрывается: ответ ещё придёт
      onCancel={() => {
        if (!add.isPending) onClose();
      }}
    >
      <p>{t(attached.length ? "parse.introAttached" : "parse.intro")}</p>
      {attached.length ? (
        <p className="pf-calc-parse-attached-title" id="pf-calc-parse-attached">
          <strong>{t("parse.attached")}</strong>
        </p>
      ) : null}
      {attached.length ? (
        <ul className="pf-calc-parse-attached" aria-labelledby="pf-calc-parse-attached">
          {attached.map((file) => (
            <li key={file.id}>
              <span>
                {file.name} <span className="pf-hint">· {date(file.uploaded_at)}</span>
              </span>
              <Button
                type={
                  lines.length === 0 && fitting.length === 1 && fits(file.name)
                    ? "primary"
                    : "default"
                }
                aria-label={t("parse.parseFileLabel", { name: file.name })}
                disabled={!fits(file.name) || busy}
                loading={startAttached.isPending && startAttached.variables.fileId === file.id}
                title={fits(file.name) ? undefined : t("parse.unsupportedFile")}
                onClick={() => {
                  setStartError(null);
                  const textual = TEXT_TYPES.some((type) => file.name.toLowerCase().endsWith(type));
                  setAttachedFile(textual ? null : file.id); // текстовые файлы архив не принимает
                  setNotArchived(textual);
                  startAttached.mutate({ number: calcRef(sheet.number), fileId: file.id });
                }}
              >
                {t("parse.start")}
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
      {/* Файла в заявке нет — загрузка сразу уходит в разбор (правило владельца). */}
      <div className="pf-calc-parse-file">
        <Upload
          accept={FILE_TYPES}
          maxCount={1}
          showUploadList={false}
          beforeUpload={(file) => {
            setStartError(null);
            setAttachedFile(null);
            setNotArchived(TEXT_TYPES.some((type) => file.name.toLowerCase().endsWith(type)));
            startFile.mutate({ number: calcRef(sheet.number), data: { file } });
            return false;
          }}
        >
          <Button
            type={lines.length === 0 && attached.length === 0 ? "primary" : "default"}
            loading={startFile.isPending}
            disabled={busy && !startFile.isPending}
          >
            {t("parse.file")}
          </Button>
        </Upload>
        <span className="pf-hint">{t("parse.fileHint")}</span>
      </div>
      <Form
        layout="vertical"
        onFinish={() => {
          setStartError(null);
          setAttachedFile(null);
          setNotArchived(false);
          // Таблица из Excel — строки сразу, без ИИ (план 1.1); иначе текст уходит на ИИ-разбор.
          const pasted = pastedRows(text);
          if (pasted) {
            release();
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
      <LegacyImportLink registered={registered} plain />
      {lostImport ? (
        <Alert
          type="info"
          showIcon={false}
          className="pf-calc-gap"
          message={t("parse.lostImport")}
          action={
            <Button
              size="small"
              disabled={busy}
              onClick={() => {
                setStartError(null);
                startAttached.mutate({ number: calcRef(sheet.number), fileId: attachedFile });
              }}
            >
              {t("parse.again")}
            </Button>
          }
        />
      ) : null}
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
        <fieldset className="pf-calc-proposal pf-calc-gap pf-fp-pairs">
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
