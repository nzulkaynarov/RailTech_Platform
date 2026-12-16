import { Alert, Button, Checkbox } from "antd";
import { useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { employeeErrorText, grantDeniedText } from "../../entities/employee/errors";
import type {
  CapabilityLevel,
  CapabilityRow,
  EmployeeCapabilities,
} from "../../shared/api/generated/model";
import {
  getGetEmployeeCapabilitiesQueryKey,
  getListEmployeesQueryKey,
  usePreviewEmployeeCapabilities,
  useSetEmployeeCapabilities,
} from "../../shared/api/generated/platform-bff";
import { useNotify } from "../../shared/notify/NotifyProvider";
import { isStepUpError, useStepUp } from "../step-up/useStepUp";
import { LevelTag } from "./LevelTag";
import { RowDetails } from "./CapabilityRows";
import { type Draft, changesOf, levelAllowed, reasonOf, scaleOf } from "./capabilityDraft";
import { areaLevel } from "./areas";
import { pickText } from "./model";

import "../../shared/ui/capability-edit.css";
import "./capabilities.css";

export interface CapabilityEditorProps {
  id: string;
  data: EmployeeCapabilities;
  /** Сотрудник выше уровня читающего (`Employee.can_manage = false`): правки затенены целиком */
  above: boolean;
  /** Читающий — владелец платформы: «следует из других строк» вместо «выше вашего» у неправимых строк */
}

/**
 * Возможности человека, правка на месте (ACCESS-PERSON-PAGE, ADR-0033 п. 3, 6): группы по ходу сделки, в строке шкала
 * «Нет · Смотреть · Работать · Решать» (только уровни, которые у строки есть). Строка, которую читающий править не может, и
 * уровни выше его потолка затенены с причиной. Правки копятся в черновике; полоса внизу показывает «Изменено: N», до сохранения —
 * «Вместе с этим изменится» из `preview`; повышение просит свежий код, понижение — нет. Устаревшая версия не стирает правки.
 */
export function CapabilityEditor({ id, data, above }: CapabilityEditorProps) {
  const { t, i18n } = useTranslation(["capabilities", "modules"]);
  const notify = useNotify();
  const queryClient = useQueryClient();
  const stepUp = useStepUp();
  const [draft, setDraft] = useState<Draft>({});
  // Отметки-ограничения строк («Каталог: свои карточки…»): поле → желаемое значение
  const [flagDraft, setFlagDraft] = useState<Readonly<Record<string, boolean>>>({});
  const lang = i18n.language;
  const editable = !above && data.version !== undefined;
  const changes = useMemo(() => changesOf(data, draft), [data, draft]);
  const changedKeys = Object.keys(changes);
  const flagNames = useMemo(() => {
    const map = new Map<string, { on: boolean; name: string }>();
    for (const group of data.groups)
      for (const row of group.rows)
        for (const flag of row.flags ?? [])
          map.set(flag.field, { on: flag.on, name: pickText(flag.name, lang) });
    return map;
  }, [data, lang]);
  const flagChanges = useMemo(() => {
    const out: Record<string, boolean> = {};
    for (const [field, wanted] of Object.entries(flagDraft)) {
      if (flagNames.get(field)?.on !== wanted) out[field] = wanted;
    }
    return out;
  }, [flagDraft, flagNames]);
  const flagKeys = Object.keys(flagChanges);
  const count = changedKeys.length + flagKeys.length;
  const nameOf = useMemo(() => {
    const map = new Map<string, string>();
    for (const group of data.groups)
      for (const row of group.rows) map.set(row.key, pickText(row.name, lang));
    return map;
  }, [data, lang]);

  const preview = usePreviewEmployeeCapabilities();
  const changesKey = JSON.stringify([changes, flagChanges]);
  const { mutate: runPreview, reset: resetPreview } = preview;
  useEffect(() => {
    if (count === 0) resetPreview();
    else runPreview({ id, data: { levels: changes, flags: flagChanges } });
    // Предпросмотр зависит только от самих правок
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [changesKey, id]);

  const put = useSetEmployeeCapabilities();
  const saving = useRef(false);
  const reread = () => {
    put.reset();
    void queryClient.invalidateQueries({ queryKey: getGetEmployeeCapabilitiesQueryKey(id) });
  };

  const save = () => {
    // Ref, а не put.isPending: состояние мутации доходит до экрана позже второго щелчка
    if (saving.current || data.version === undefined || count === 0) return;
    saving.current = true;
    put.mutate(
      { id, data: { version: data.version, levels: changes, flags: flagChanges } },
      {
        onSettled: () => {
          saving.current = false;
        },
        onSuccess: (card) => {
          queryClient.setQueryData(getGetEmployeeCapabilitiesQueryKey(id), card);
          void queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() });
          setDraft({});
          setFlagDraft({});
          notify.success(t("capabilities:edit.saved"));
        },
        onError: (error) => {
          // Повышение: окно просит свежий код и повторяет сохранение
          if (stepUp.ask(error, save)) return;
          // Подсказка о потолке устарела: перечитываем, запрещённый уровень сам снимется с правок
          if (grantDeniedText(t, error) !== null) {
            void queryClient.invalidateQueries({
              queryKey: getGetEmployeeCapabilitiesQueryKey(id),
            });
          }
        },
      },
    );
  };

  const setLevel = (row: CapabilityRow, level: CapabilityLevel) => {
    put.reset();
    setDraft((prev) => {
      const rest = Object.fromEntries(Object.entries(prev).filter(([key]) => key !== row.key));
      return level === row.level ? rest : { ...rest, [row.key]: level };
    });
  };

  const error = put.error;
  const reason = reasonOf(error);
  let errorBlock = null;
  if (error && !isStepUpError(error)) {
    const stale = reason === "access_version_conflict";
    errorBlock = (
      <Alert
        type={stale ? "info" : "error"}
        showIcon
        role="alert"
        message={
          stale
            ? t("capabilities:edit.conflict")
            : reason === "access_not_materialized"
              ? t("capabilities:edit.notReady")
              : (grantDeniedText(t, error) ?? employeeErrorText(t, error))
        }
        action={
          stale ? (
            <Button size="small" onClick={reread}>
              {t("capabilities:edit.reread")}
            </Button>
          ) : undefined
        }
      />
    );
  }

  const result = preview.data;
  const together = result?.together ?? [];
  const warningLines = (result?.warnings ?? []).map((w) => {
    const capability = w.capability ? (nameOf.get(w.capability) ?? w.capability) : "";
    return t(`capabilities:warnings.${w.code}`, { capability, person: w.person?.name ?? "" });
  });

  // Строки нет, и права задаёт набор ролей: ни строк, ни сводки — только объяснение и переход к ролям
  if (data.access_refusal && !above) return <RefusalNote />;

  const adds = data.version === 0 ? (data.access_adds ?? []) : [];

  return (
    <div data-testid="cap-rows" className={count > 0 ? "pf-cap-has-bar" : undefined}>
      {above ? <p className="pf-hint pf-above-note">{t("modules:admin.org.card.above")}</p> : null}
      {!above && data.version === undefined ? (
        <p className="pf-hint" role="note" data-testid="cap-not-editable">
          {t("capabilities:edit.notReady")}
        </p>
      ) : null}
      {data.groups.map((group) => (
        <section key={group.key} className="pf-cap-group" aria-label={pickText(group.name, lang)}>
          <h3 className="pf-cap-group-title">
            <span>{pickText(group.name, lang)}</span>
            <LevelTag level={areaLevel(group.rows)} />
          </h3>
          <ul className="pf-cap-rows">
            {group.rows.map((row) => (
              <Fragment key={row.key}>
                <EditableRow
                  row={row}
                  value={changes[row.key] ?? row.level}
                  changed={row.key in changes}
                  disabledAll={!editable}
                  onChange={(level) => {
                    setLevel(row, level);
                  }}
                />
                {(row.flags ?? []).map((flag) => (
                  <li key={flag.field} className="pf-cap-flag">
                    <Checkbox
                      checked={flagDraft[flag.field] ?? flag.on}
                      disabled={!editable || row.editable === false}
                      onChange={(event) => {
                        put.reset();
                        const wanted = event.target.checked;
                        setFlagDraft((prev) => {
                          const rest = Object.fromEntries(
                            Object.entries(prev).filter(([key]) => key !== flag.field),
                          );
                          return wanted === flag.on ? rest : { ...rest, [flag.field]: wanted };
                        });
                      }}
                    >
                      {pickText(flag.name, lang)}
                    </Checkbox>
                  </li>
                ))}
              </Fragment>
            ))}
          </ul>
        </section>
      ))}
      {count > 0 || put.isError ? (
        <div className="pf-cap-savebar" role="region" aria-label={t("capabilities:edit.barLabel")}>
          {errorBlock}
          {adds.length > 0 ? (
            <p className="pf-hint" data-testid="cap-adds">
              {t("capabilities:edit.adds", {
                list: adds.map((key) => t(`capabilities:edit.addsWord.${key}`)).join(", "),
              })}
            </p>
          ) : null}
          <div className="pf-cap-savebar-main">
            <div className="pf-cap-savebar-what" aria-live="polite">
              <p className="pf-cap-savebar-count">
                {t("capabilities:edit.changed", { count })}
                {changedKeys.length + flagKeys.length > 0
                  ? ` · ${[
                      ...changedKeys.map(
                        (key) =>
                          `«${nameOf.get(key) ?? key}» — ${t(`capabilities:levelVerb.${changes[key] ?? "none"}`)}`,
                      ),
                      ...flagKeys.map(
                        (field) =>
                          `«${flagNames.get(field)?.name ?? field}» — ${t(flagChanges[field] ? "capabilities:edit.flagOn" : "capabilities:edit.flagOff")}`,
                      ),
                    ].join(", ")}`
                  : ""}
              </p>
              {together.length > 0 ? (
                <p className="pf-hint" data-testid="cap-together">
                  {t("capabilities:edit.together")}{" "}
                  {together
                    .map(
                      (e) =>
                        `«${nameOf.get(e.key) ?? e.key}»: ${t(`capabilities:level.${e.before}`)} → ${t(`capabilities:level.${e.after}`)}`,
                    )
                    .join("; ")}
                </p>
              ) : null}
              {warningLines.map((line) => (
                <p key={line} className="pf-cap-warn" data-testid="cap-change-warning">
                  {line}
                </p>
              ))}
              {preview.isError ? (
                <p className="pf-hint">{t("capabilities:edit.previewFailed")}</p>
              ) : null}
            </div>
            <div className="pf-cap-savebar-actions">
              <Button
                onClick={() => {
                  put.reset();
                  setDraft({});
                  setFlagDraft({});
                }}
              >
                {t("capabilities:edit.cancel")}
              </Button>
              <Button
                type="primary"
                loading={put.isPending}
                disabled={count === 0 || preview.isPending}
                onClick={save}
              >
                {t("capabilities:edit.save")}
              </Button>
            </div>
          </div>
        </div>
      ) : null}
      {stepUp.dialog}
    </div>
  );
}

/** Права задаёт набор ролей: ни строк, ни сводки — объяснение и переход к ролям (редактор и чтение без права правки) */
export function RefusalNote() {
  const { t } = useTranslation("capabilities");
  return (
    <p className="pf-hint" role="note" data-testid="cap-not-editable">
      {t("edit.refusal.text")}{" "}
      <Link to="/admin/roles" className="pf-cap-note-link">
        {t("edit.refusal.link")}
      </Link>
    </p>
  );
}

function EditableRow({
  row,
  value,
  changed,
  disabledAll,
  onChange,
}: {
  row: CapabilityRow;
  value: CapabilityLevel;
  changed: boolean;
  disabledAll: boolean;
  onChange: (level: CapabilityLevel) => void;
}) {
  const { t, i18n } = useTranslation(["capabilities", "modules"]);
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const noteId = useId();
  const name = pickText(row.name, i18n.language);
  const scale = scaleOf(row);
  const fixed = row.editable === false;
  // Затенена, если строку править нельзя или хоть один её уровень выше потолка: причина одной строкой
  const capped = !fixed && scale.some((level) => !levelAllowed(row, level));
  const shaded = disabledAll || fixed || capped;
  // Причина «не правится» до веба не доходит (производная строка и «только владельцу» выглядят одинаково): слова нейтральные
  const reason = fixed
    ? t("capabilities:edit.notIssued")
    : capped
      ? t("modules:admin.org.card.above")
      : null;
  return (
    <li
      className={`pf-cap-row pf-cap-edit-row${shaded ? " pf-cap-shaded" : ""}${changed ? " pf-cap-changed" : ""}`}
      data-capability={row.key}
    >
      <div className="pf-cap-edit-line">
        <button
          type="button"
          className="pf-cap-expand"
          aria-expanded={open}
          aria-controls={bodyId}
          aria-label={t("capabilities:edit.expand", { name })}
          onClick={() => {
            setOpen((v) => !v);
          }}
        >
          <span aria-hidden="true">{open ? "▾" : "▸"}</span>
        </button>
        <span className="pf-cap-row-name">
          {name}
          {row.partial && !changed ? (
            <span className="pf-cap-partial" title={t("capabilities:partialHint")}>
              {t("capabilities:partial")}
            </span>
          ) : null}
        </span>
        <fieldset className="pf-cap-scale" aria-describedby={reason ? noteId : undefined}>
          <legend className="pf-sr-only">{name}</legend>
          {scale.map((level) => {
            const allowed = !disabledAll && levelAllowed(row, level);
            return (
              <label
                key={level}
                className={`pf-cap-scale-opt${allowed ? "" : " pf-cap-scale-off"}`}
                data-level={level}
              >
                <input
                  type="radio"
                  name={`cap-${row.key}`}
                  value={level}
                  checked={value === level}
                  disabled={!allowed}
                  onChange={() => {
                    onChange(level);
                  }}
                />
                <span>{t(`capabilities:level.${level}`)}</span>
              </label>
            );
          })}
        </fieldset>
      </div>
      {reason ? (
        <p className="pf-hint pf-above-note pf-cap-edit-note" id={noteId}>
          {reason}
        </p>
      ) : null}
      {open ? <RowDetails id={bodyId} row={row} showOthers /> : null}
    </li>
  );
}
