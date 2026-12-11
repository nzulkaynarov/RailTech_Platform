import { Alert, App, Button, Card, Form } from "antd";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useDryRunEscalation, useSaveBotSetting } from "../../../shared/api/generated/platform-bff";
import type { EscalationDryRun } from "../../../shared/api/generated/model";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { ContextualSaveBar } from "../../../shared/ui/ContextualSaveBar";
import { AlertsUnreachable } from "../../../shared/ui/AlertsUnreachable";
import { hasNoAlertPath } from "./alertsReach";
import { DryRunPanel } from "./DryRunPanel";
import { botErrorText, invalidPaths } from "./errors";
import { useRefreshBot } from "./refresh";
import { SchemaField } from "./SchemaField";
import { HIDDEN_FIELDS } from "./sections";
import { type JsonSchema, normalize, onlyFields, withoutFields } from "./schemaForm";
import { TextsSection } from "./TextsSection";

type Values = Record<string, unknown>;

interface Props {
  settingKey: string;
  title: string;
  schema: JsonSchema;
  values: Values;
  samples: Record<string, string>;
  editable: boolean;
  /** Раздел сохранён и перечитан: экран пересоздаёт форму с новыми значениями. */
  onSaved: () => void;
  /** Показать только эти поля раздела: остальные правятся на другой странице (`FIELD_MOVES`, ЕВ-2а) */
  only?: readonly string[] | undefined;
  /** Не показывать эти поля раздела: их правят на другой странице */
  hide?: readonly string[] | undefined;
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

function DryRun({ body, disabled }: { body: () => Values; disabled: boolean }) {
  const { t } = useTranslation("bot");
  const [report, setReport] = useState<EscalationDryRun | null>(null);
  const run = useDryRunEscalation({ mutation: { onSuccess: setReport } });
  return (
    <section className="pf-bot-dryrun-box" aria-labelledby="pf-bot-dryrun-title">
      <h3 className="pf-bot-subtitle" id="pf-bot-dryrun-title">
        {t("dryRun.title")}
      </h3>
      <p className="pf-fp-sub">{t("dryRun.hint")}</p>
      <div className="pf-fp-row">
        <Button
          loading={run.isPending}
          disabled={disabled}
          onClick={() => {
            run.mutate({ data: body() });
          }}
        >
          {t("dryRun.button")}
        </Button>
      </div>
      <ErrorNote message={run.isError ? botErrorText(t, run.error) : null} />
      {report ? <DryRunPanel report={report} /> : null}
    </section>
  );
}

/** Форма одного раздела настроек бота по схеме CRM: сохранение, отмена, пробный прогон правил передачи. */
export function SettingsForm({
  settingKey,
  title,
  schema,
  values,
  samples,
  editable,
  onSaved,
  only,
  hide,
}: Props) {
  const { t } = useTranslation(["bot", "kb"]);
  const [form] = Form.useForm<Values>();
  const refresh = useRefreshBot();
  const { message } = App.useApp();
  const baseline = useMemo(() => normalize(values, schema, schema), [values, schema]);
  const [dirty, setDirty] = useState(false);
  const [invalid, setInvalid] = useState<string[][]>([]);
  // Значения формы вживую (в том числе не сохранённые): предупреждение «оповещения никому не приходят» не блокирует сохранение
  const live = Form.useWatch([], form) as Values | undefined;

  const body = () => normalize(form.getFieldsValue(true), schema, schema) as Values;
  const save = useSaveBotSetting({
    mutation: {
      onSuccess: async () => {
        setInvalid([]);
        await refresh();
        setDirty(false);
        void message.success(t("bot:form.saved", { section: title }));
        onSaved();
      },
      onError: (error) => {
        const paths = invalidPaths(error);
        setInvalid(paths);
        form.setFields(paths.map((name) => ({ name, errors: [t("bot:form.invalidField")] })));
      },
    },
  });

  const hidden = [...(HIDDEN_FIELDS[settingKey] ?? []), ...(hide ?? [])];
  const withoutHidden = hidden.length > 0 ? withoutFields(schema, hidden) : schema;
  const visible = only ? onlyFields(schema, only) : withoutHidden;

  return (
    <Form
      form={form}
      // Имя формы — приставка к id полей: на странице Настроек несколько разделов бота, у полей не должно быть общих id.
      name={`bot-${settingKey}`}
      layout="vertical"
      className="pf-bot-form"
      disabled={!editable}
      initialValues={values}
      onValuesChange={() => {
        setDirty(!same(body(), baseline));
      }}
      onFinish={() => {
        save.mutate({ key: settingKey, data: body() });
      }}
    >
      <div className="pf-bot-form-head">
        <h2 className="pf-bot-section-title" id={`pf-bot-section-${settingKey}`}>
          {title}
        </h2>
      </div>
      {!only && t(`bot:sectionHints.${settingKey}`, { defaultValue: "" }) ? (
        <p className="pf-fp-sub">{t(`bot:sectionHints.${settingKey}`)}</p>
      ) : null}
      <ErrorNote message={save.isError ? botErrorText(t, save.error) : null} />
      <Card size="small">
        {settingKey === "qualification" ? (
          <Alert
            type="info"
            showIcon
            className="pf-bot-alert"
            message={t("bot:qualificationHint")}
          />
        ) : null}
        {settingKey === "notifications" ? (
          <Alert
            type="info"
            showIcon
            className="pf-bot-alert"
            message={t("bot:channelMoved")}
            action={
              <Link className="pf-focusable" to="/admin/telegram">
                {t("bot:openIntegrations")}
              </Link>
            }
          />
        ) : null}
        {settingKey === "texts" ? (
          <TextsSection
            schema={schema}
            samples={samples}
            saving={save.isPending}
            invalid={invalid}
            editable={editable}
          />
        ) : (
          <SchemaField name={[]} schema={visible} root={schema} label="" samples={samples} />
        )}
      </Card>
      {settingKey === "escalation" && editable && !only ? (
        <DryRun body={body} disabled={save.isPending} />
      ) : null}
      {/* Одна полоса «Сохранить» на всех страницах Настроек (отчёт 2026-11-22 §7 п. 20): вместо кнопок в шапке раздела */}
      {settingKey === "service_alerts" && hasNoAlertPath(live ?? values) ? (
        <AlertsUnreachable />
      ) : null}
      {editable ? (
        <ContextualSaveBar
          className="pf-set-save-dock"
          visible={dirty}
          saveLabel={t("bot:form.save")}
          discardLabel={t("bot:form.discard")}
          loading={save.isPending}
          onSave={() => {
            form.submit();
          }}
          onDiscard={() => {
            form.resetFields();
            setDirty(false);
            setInvalid([]);
          }}
        />
      ) : null}
    </Form>
  );
}
