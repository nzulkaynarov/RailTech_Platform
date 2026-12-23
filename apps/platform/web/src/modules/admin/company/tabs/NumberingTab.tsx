import { useQueryClient } from "@tanstack/react-query";
import { App, Card, Form, Input, InputNumber, Radio, Select, Space } from "antd";
import { useEffect, useId, useMemo } from "react";
import { useTranslation } from "react-i18next";

import type {
  NumberingKind,
  NumberingResetPeriod,
  NumberingScheme,
  NumberingUpdate,
} from "../../../../shared/api/generated/model";
import {
  getGetNumberingSchemeQueryKey,
  useGetNumberingScheme,
  usePreviewNumbering,
  useUpdateNumberingScheme,
} from "../../../../shared/api/generated/platform-bff";
import { FormField, FormItemField } from "../../../../shared/ui/FormParts";
import { FieldGrid } from "../../../../shared/ui/PageFrame";
import { QueryGate, SaveBlock, TabHeader, ReadOnlyFence } from "../common";
import { changedFields, isEmptyObject } from "../diff";
import { errorFields, fieldReasons, numberingErrorKey } from "../errors";
import { LABEL_PATTERN } from "./numberingRules";

// Все виды номеров ERP (задача «Н»): обозначения — здесь, в коде их нет.
const KINDS: NumberingKind[] = [
  "request",
  "project",
  "quote",
  "contract",
  "invoice",
  "act",
  "receipt",
  "delivery_note",
  "purchase_order",
  "shipment",
  "partner_contract",
  "letter",
  // документооборот (EDS, задача «Н2»)
  "letter_in",
  "outgoing",
  "memo",
  "application",
  "report",
  // реестр импортов (EDS, ИМП-1)
  "import",
  // обращения сотрудников (CRM, СЦ-5)
  "ticket",
];
/** Причины ERP по полю (`details.field_reasons`), у которых есть свой текст (`numbering.refusal.*`). */
const REFUSALS = ["label_taken", "invalid_label", "invalid_template", "too_long"] as const;
const USED_BY = "label_used_by_";
/** Ширина шаблона номера: та же у BFF и ERP */
const MAX_TEMPLATE = 64;
const RESET: NumberingResetPeriod[] = ["never", "yearly", "monthly"];
// «Стандартный» — умолчание SPEC-v3 §2.2 (`QT-2026/042`); «Через дефис» — прежнее умолчание, его маски у компаний остаются.
const PRESETS = [
  { id: "standard", pattern: "{prefix}{type}-{YYYY}/{seq}" },
  { id: "brand", pattern: "{prefix}{type}-{YYYY}-{seq}" },
  { id: "slash", pattern: "{type}/{YYYY}/{seq}" },
  { id: "compact", pattern: "{type}-{seq}" },
] as const;

interface Values {
  prefix: string;
  pattern: string;
  padding: number;
  reset_period: NumberingResetPeriod;
  start_value: number;
  type_labels: Record<string, string>;
  /** Шаблон номера вида, который EDS даёт править (ИМП-1г: `import`) */
  type_templates: Record<string, string>;
}

const toValues = (s: NumberingScheme): Values => ({
  prefix: s.prefix,
  pattern: s.pattern,
  padding: s.padding,
  reset_period: s.reset_period,
  start_value: s.start_value,
  type_labels: Object.fromEntries(KINDS.map((k) => [k, s.type_labels[k] ?? ""])),
  type_templates: { ...s.type_templates },
});

const presetOf = (pattern: string) => PRESETS.find((p) => p.pattern === pattern)?.id ?? "custom";

/** Нумерация документов (ERP `crm/numbering-scheme`): маска, счётчик, сброс, обозначения и образец номера. */
export function NumberingTab() {
  const { t } = useTranslation("company");
  const query = useGetNumberingScheme();
  return (
    <div className="pf-co-body pf-co-body--bare">
      <TabHeader title={t("numbering.title")} hint={t("numbering.hint")} />
      <ReadOnlyFence>
        <QueryGate query={query}>
          {(scheme) => <NumberingForm key={JSON.stringify(scheme)} scheme={scheme} />}
        </QueryGate>
      </ReadOnlyFence>
    </div>
  );
}

function NumberingForm({ scheme }: { scheme: NumberingScheme }) {
  const { t } = useTranslation("company");
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const [form] = Form.useForm<Values>();
  const initial = useMemo(() => toValues(scheme), [scheme]);
  const watched = Form.useWatch([], form);
  const values: Values = { ...initial, ...watched };
  const changed = changedFields(initial, watched);
  const hasImportTemplate = "import" in initial.type_templates;
  const formatId = useId();
  const labelsId = useId();
  const maskOk = values.pattern.trim() !== "" && values.pattern.includes("{seq}");

  const update = useUpdateNumberingScheme({
    mutation: {
      onSuccess: (next) => {
        queryClient.setQueryData(getGetNumberingSchemeQueryKey(), next);
        void message.success(t("numbering.saved"));
      },
    },
  });

  // Образец номера — «сухой прогон» ERP по черновику: счётчики не меняются.
  const preview = usePreviewNumbering();
  const { mutate: requestPreview } = preview;
  const draftKey = JSON.stringify(values);
  useEffect(() => {
    const draft = JSON.parse(draftKey) as Values;
    if (!draft.pattern.includes("{seq}")) return;
    const timer = window.setTimeout(() => {
      requestPreview({
        data: {
          pattern: draft.pattern,
          padding: draft.padding,
          reset_period: draft.reset_period,
          start_value: draft.start_value,
          prefix: draft.prefix.trim(),
          type_labels: draft.type_labels,
        },
      });
    }, 350);
    return () => {
      window.clearTimeout(timer);
    };
  }, [draftKey, requestPreview]);

  const submit = () => {
    const data: NumberingUpdate = {
      ...changed,
      ...(changed.prefix !== undefined ? { prefix: changed.prefix.trim() } : {}),
    };
    // Обозначения уходят целиком: ERP заменяет их набором, а не по одному.
    if (changed.type_labels) data.type_labels = values.type_labels;
    if (changed.type_templates) data.type_templates = values.type_templates;
    update.mutate(
      { data },
      {
        onError: (error) => {
          const names = errorFields(error);
          const reasons = fieldReasons(error);
          // Отказ ERP по обозначению или шаблону: причина на языке интерфейса у самого поля
          const refusal = (name: string) => {
            // Обозначение побывало в этом году у другого вида: вид назван в самом коде причины
            const held = reasons[name]?.startsWith(USED_BY)
              ? KINDS.find((k) => k === reasons[name]?.slice(USED_BY.length))
              : undefined;
            if (held) return t("numbering.refusal.label_used", { holder: t(`kinds.${held}`) });
            const code = REFUSALS.find((r) => r === reasons[name]);
            return t(
              code ? `numbering.refusal.${code}` : "errors.reason.invalid_registry_numbering",
            );
          };
          form.setFields([
            ...names
              .filter((name) => name in initial)
              .map((name) => ({
                name: name as keyof Values,
                errors: [t(numberingErrorKey(name, error))],
              })),
            ...names
              .filter((name) => name.startsWith("labels."))
              .map((name) => ({
                name: ["type_labels", name.slice("labels.".length)] satisfies [
                  "type_labels",
                  string,
                ],
                errors: [refusal(name)],
              })),
            ...(names.includes("templates.import")
              ? [
                  {
                    name: ["type_templates", "import"] satisfies ["type_templates", string],
                    errors: [refusal("templates.import")],
                  },
                ]
              : []),
          ]);
        },
      },
    );
  };

  return (
    <div className="pf-frame pf-frame--settings">
      <Form<Values>
        form={form}
        layout="vertical"
        initialValues={initial}
        onFinish={submit}
        className="pf-frame-in"
      >
        <Card className="pf-frame-card">
          <div className="pf-fp-stack">
            <h3 className="pf-co-title">{t("numbering.formatTitle")}</h3>
            <FormItemField
              name="prefix"
              label={t("numbering.prefix")}
              hint={t("numbering.prefixHint")}
              rules={[{ pattern: /^[A-Za-z0-9_-]*$/, message: t("numbering.prefixInvalid") }]}
            >
              <Input maxLength={16} className="pf-co-mono" autoComplete="off" />
            </FormItemField>
            <FormField id={formatId} label={t("numbering.format")} group>
              <Radio.Group
                aria-labelledby={`${formatId}-label`}
                value={presetOf(values.pattern)}
                onChange={(event) => {
                  const preset = PRESETS.find((p) => p.id === event.target.value);
                  if (preset) form.setFieldValue("pattern", preset.pattern);
                }}
              >
                <Space direction="vertical">
                  {PRESETS.map((preset) => (
                    <Radio key={preset.id} value={preset.id}>
                      {t(`numbering.presets.${preset.id}`)}{" "}
                      <span className="pf-co-hint pf-co-mono">{preset.pattern}</span>
                    </Radio>
                  ))}
                  <Radio value="custom">{t("numbering.presets.custom")}</Radio>
                </Space>
              </Radio.Group>
            </FormField>
            <FormItemField
              name="pattern"
              label={t("numbering.mask")}
              hint={t("numbering.maskHint")}
              error={maskOk ? undefined : t("numbering.maskInvalid")}
            >
              <Input className="pf-co-mono" autoComplete="off" maxLength={100} />
            </FormItemField>
          </div>
        </Card>
        <Card className="pf-frame-card">
          <div className="pf-fp-stack">
            <h3 className="pf-co-title">{t("numbering.counterTitle")}</h3>
            <FieldGrid>
              <FormItemField
                name="padding"
                label={t("numbering.padding")}
                hint={t("numbering.paddingHint")}
              >
                <InputNumber min={1} max={10} precision={0} style={{ width: "100%" }} />
              </FormItemField>
              <FormItemField name="reset_period" label={t("numbering.reset")}>
                <Select
                  options={RESET.map((value) => ({ value, label: t(`numbering.resets.${value}`) }))}
                />
              </FormItemField>
              <FormItemField
                name="start_value"
                label={t("numbering.start")}
                hint={t("numbering.startHint")}
              >
                <InputNumber min={0} precision={0} style={{ width: "100%" }} />
              </FormItemField>
            </FieldGrid>
          </div>
        </Card>
        <div className="pf-frame-wide">
          <Card>
            <div className="pf-fp-stack" role="group" aria-labelledby={labelsId}>
              <h3 className="pf-co-title" id={labelsId}>
                {t("numbering.labelsTitle")}
              </h3>
              <p className="pf-co-hint">{t("numbering.labelsHint")}</p>
              <FieldGrid>
                {KINDS.map((kind) => (
                  <FormItemField
                    key={kind}
                    name={["type_labels", kind]}
                    label={t(`kinds.${kind}`)}
                    rules={[{ pattern: LABEL_PATTERN, message: t("numbering.labelInvalid") }]}
                  >
                    <Input maxLength={16} autoComplete="off" />
                  </FormItemField>
                ))}
              </FieldGrid>
              {hasImportTemplate ? (
                <FormItemField
                  name={["type_templates", "import"]}
                  label={t("numbering.importTemplate")}
                  hint={t("numbering.importTemplateHint")}
                  rules={[{ max: MAX_TEMPLATE, message: t("numbering.refusal.too_long") }]}
                >
                  <Input className="pf-co-mono" autoComplete="off" />
                </FormItemField>
              ) : null}
            </div>
          </Card>
        </div>
        <div className="pf-frame-wide">
          <SaveBlock
            label={t("numbering.save")}
            loading={update.isPending}
            disabled={isEmptyObject(changed) || !maskOk}
            dirty={!isEmptyObject(changed)}
            error={update.error}
            note={t("numbering.note")}
            onDiscard={() => {
              form.resetFields();
              update.reset();
            }}
          />
        </div>
        <Card className="pf-frame-card">
          <div className="pf-co-panel">
            <h3 className="pf-co-title">{t("numbering.previewTitle")}</h3>
            {maskOk ? (
              <ul
                className="pf-co-numbers"
                aria-label={t("numbering.previewTitle")}
                aria-live="polite"
                aria-busy={preview.isPending}
              >
                {(preview.data?.items ?? []).map((row) => (
                  <li key={row.kind}>
                    <span>{t(`kinds.${row.kind}`)}</span>
                    <b>{row.number}</b>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="pf-co-hint">{t("numbering.previewUnavailable")}</p>
            )}
            <p className="pf-co-hint">{t("numbering.previewHint")}</p>
          </div>
        </Card>
      </Form>
    </div>
  );
}
