import { useQueryClient } from "@tanstack/react-query";
import { App, Card, Form, Input, InputNumber, Radio, Select } from "antd";
import { useEffect, useMemo } from "react";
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
import { FieldGrid } from "../../../../shared/ui/PageFrame";
import { QueryGate, SaveBlock, TabHeader, ReadOnlyFence } from "../common";
import { changedFields, isEmptyObject } from "../diff";
import { errorFields, numberingErrorKey } from "../errors";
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
          form.setFields([
            ...names
              .filter((name) => name in initial)
              .map((name) => ({
                name: name as keyof Values,
                errors: [t(numberingErrorKey(name, error))],
              })),
            // Отказ по обозначению документооборота — у своего поля, с причиной ERP
            ...names
              .filter((name) => name.startsWith("labels."))
              .map((name) => ({
                name: ["type_labels", name.slice("labels.".length)] satisfies [
                  "type_labels",
                  string,
                ],
                errors: [error instanceof Error ? error.message : ""],
              })),
            // Негодный шаблон номера: текст отказа ERP — у самого поля
            ...(names.includes("templates.import") && error instanceof Error
              ? [
                  {
                    name: ["type_templates", "import"] satisfies ["type_templates", string],
                    errors: [error.message],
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
          <h3 className="pf-co-title">{t("numbering.formatTitle")}</h3>
          <Form.Item
            name="prefix"
            label={t("numbering.prefix")}
            extra={t("numbering.prefixHint")}
            rules={[{ pattern: /^[A-Za-z0-9_-]*$/, message: t("numbering.prefixInvalid") }]}
          >
            <Input maxLength={16} className="pf-co-mono" autoComplete="off" />
          </Form.Item>
          <Form.Item label={t("numbering.format")} style={{ marginBottom: 8 }}>
            <Radio.Group
              aria-label={t("numbering.format")}
              value={presetOf(values.pattern)}
              onChange={(event) => {
                const preset = PRESETS.find((p) => p.id === event.target.value);
                if (preset) form.setFieldValue("pattern", preset.pattern);
              }}
              style={{ display: "flex", flexDirection: "column", gap: 4 }}
            >
              {PRESETS.map((preset) => (
                <Radio key={preset.id} value={preset.id}>
                  {t(`numbering.presets.${preset.id}`)}{" "}
                  <span className="pf-co-hint pf-co-mono">{preset.pattern}</span>
                </Radio>
              ))}
              <Radio value="custom">{t("numbering.presets.custom")}</Radio>
            </Radio.Group>
          </Form.Item>
          <Form.Item
            name="pattern"
            label={t("numbering.mask")}
            extra={t("numbering.maskHint")}
            validateStatus={maskOk ? undefined : "error"}
            help={maskOk ? undefined : t("numbering.maskInvalid")}
          >
            <Input className="pf-co-mono" autoComplete="off" maxLength={100} />
          </Form.Item>
        </Card>
        <Card className="pf-frame-card">
          <h3 className="pf-co-title">{t("numbering.counterTitle")}</h3>
          <FieldGrid>
            <Form.Item
              name="padding"
              label={t("numbering.padding")}
              extra={t("numbering.paddingHint")}
            >
              <InputNumber min={1} max={10} precision={0} style={{ width: "100%" }} />
            </Form.Item>
            <Form.Item name="reset_period" label={t("numbering.reset")}>
              <Select
                options={RESET.map((value) => ({ value, label: t(`numbering.resets.${value}`) }))}
              />
            </Form.Item>
            <Form.Item
              name="start_value"
              label={t("numbering.start")}
              extra={t("numbering.startHint")}
            >
              <InputNumber min={0} precision={0} style={{ width: "100%" }} />
            </Form.Item>
          </FieldGrid>
        </Card>
        <div className="pf-frame-wide">
          <Card>
            <fieldset className="pf-co-fieldset">
              <legend className="pf-co-legend">{t("numbering.labelsTitle")}</legend>
              <p className="pf-co-hint">{t("numbering.labelsHint")}</p>
              <FieldGrid>
                {KINDS.map((kind) => (
                  <Form.Item
                    key={kind}
                    name={["type_labels", kind]}
                    label={t(`kinds.${kind}`)}
                    style={{ marginBottom: 12 }}
                    rules={[{ pattern: LABEL_PATTERN, message: t("numbering.labelInvalid") }]}
                  >
                    <Input maxLength={16} autoComplete="off" />
                  </Form.Item>
                ))}
              </FieldGrid>
              {hasImportTemplate ? (
                <FieldGrid>
                  <Form.Item
                    name={["type_templates", "import"]}
                    label={t("numbering.importTemplate")}
                    extra={t("numbering.importTemplateHint")}
                  >
                    <Input className="pf-co-mono" autoComplete="off" maxLength={100} />
                  </Form.Item>
                </FieldGrid>
              ) : null}
            </fieldset>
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
