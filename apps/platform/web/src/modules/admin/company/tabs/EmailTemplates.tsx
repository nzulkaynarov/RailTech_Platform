import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Checkbox, Form, Input, Select } from "antd";
import { Code } from "../../../../shared/ui/Code";
import { RowActions, ROW_ACTIONS_WIDTH } from "../../../../shared/ui/RowActions";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { EmailTemplate } from "../../../../shared/api/generated/model";
import {
  getListEmailTemplatesQueryKey,
  useCreateEmailTemplate,
  useDeleteEmailTemplate,
  useListEmailTemplates,
  usePreviewEmailTemplate,
  useUpdateEmailTemplate,
} from "../../../../shared/api/generated/platform-bff";
import { StatusTag } from "../../../../shared/ui/StatusTag";
import { ConfirmModal, EditorPage, ListTable, PreviewFrame, QueryGate } from "../common";
import { useReadOnly } from "../useReadOnly";
import { changedFields, isEmptyObject } from "../diff";
import { companyErrorText, errorFields, errorReason, unplacedError } from "../errors";
import { useEditParam } from "../../settings/useEditParam";

interface Values {
  key: string;
  language: string;
  subject: string;
  text_body: string;
  html_body: string;
  available_variables: string;
  is_active: boolean;
}

const LANGUAGES = ["ru", "uz", "en"] as const;

/** Шаблоны писем платформы: активный шаблон заменяет файловый для всех получателей, поэтому правка — с образцом и «Что произойдёт». */
export function EmailTemplates() {
  const { t } = useTranslation("company");
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const query = useListEmailTemplates();
  const [removing, setRemoving] = useState<EmailTemplate | null>(null);
  const [editing, setEditing] = useEditParam(query.data?.items);
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: getListEmailTemplatesQueryKey() });
  const remove = useDeleteEmailTemplate({
    mutation: {
      onSuccess: () => {
        void refresh();
        setRemoving(null);
        void message.success(t("templates.emails.deleted"));
      },
    },
  });
  const readOnly = useReadOnly();
  const add = (
    <Button
      type="primary"
      disabled={readOnly}
      onClick={() => {
        setEditing("new");
      }}
    >
      {t("templates.emails.add")}
    </Button>
  );

  return (
    <QueryGate query={query}>
      {({ items }) => (
        <>
          {editing === null ? (
            <>
              {items.length > 0 ? <div>{add}</div> : null}
              <ListTable<EmailTemplate>
                tableId="admin.company.emailTemplates"
                label={t("templates.parts.emails")}
                data={items}
                rowKey={(row) => row.id}
                empty={{
                  title: t("templates.emails.empty.title"),
                  text: t("templates.emails.empty.text"),
                  action: add,
                }}
                columns={[
                  {
                    id: "key",
                    header: t("templates.emails.key"),
                    width: null,
                    cell: (row) => (
                      <Button
                        type="link"
                        className="pf-co-link"
                        aria-label={t("templates.emails.openNamed", { name: row.key })}
                        onClick={() => {
                          setEditing(row);
                        }}
                      >
                        <Code>{row.key}</Code>
                      </Button>
                    ),
                  },
                  {
                    id: "language",
                    header: t("templates.emails.language"),
                    width: null,
                    cell: (row) => row.language,
                  },
                  {
                    id: "subject",
                    header: t("templates.emails.subject"),
                    width: null,
                    cell: (row) => row.subject,
                  },
                  {
                    id: "is_active",
                    header: t("status"),
                    width: null,
                    cell: (row) => {
                      // своя строка системного письма не применяется: действует файловый текст
                      const applied = row.is_active && row.protected !== true;
                      return (
                        <StatusTag kind="activity" status={applied ? "active" : "inactive"}>
                          {t(
                            row.protected === true
                              ? "templates.emails.system"
                              : applied
                                ? "templates.emails.replaces"
                                : "templates.emails.fileUsed",
                          )}
                        </StatusTag>
                      );
                    },
                  },
                  {
                    id: "actions",
                    header: t("actions"),
                    headerHidden: true,
                    width: ROW_ACTIONS_WIDTH,
                    cell: (row) =>
                      readOnly ? null : (
                        <RowActions
                          name={row.key}
                          items={[
                            ...(row.protected === true
                              ? []
                              : [
                                  {
                                    key: "edit",
                                    label: t("edit"),
                                    onClick: () => {
                                      setEditing(row);
                                    },
                                  },
                                ]),
                            {
                              key: "delete",
                              label: t("delete"),
                              danger: true,
                              onClick: () => {
                                remove.reset();
                                setRemoving(row);
                              },
                            },
                          ]}
                        />
                      ),
                  },
                ]}
              />
            </>
          ) : null}
          {editing !== null ? (
            <EmailEditor
              key={editing === "new" ? "new" : editing.id}
              row={editing === "new" ? null : editing}
              readOnly={readOnly || (editing !== "new" && editing.protected === true)}
              onClose={() => {
                setEditing(null);
              }}
              onSaved={() => {
                void refresh();
                setEditing(null);
                void message.success(t("saved"));
              }}
            />
          ) : null}
          <ConfirmModal
            open={removing !== null}
            title={t("templates.emails.deleteTitle", { name: removing?.key ?? "" })}
            okLabel={t("delete")}
            danger
            loading={remove.isPending}
            error={remove.error}
            onOk={() => {
              if (removing) remove.mutate({ id: removing.id });
            }}
            onCancel={() => {
              setRemoving(null);
            }}
          />
        </>
      )}
    </QueryGate>
  );
}

function EmailEditor({
  row,
  onClose,
  onSaved,
  readOnly,
}: {
  row: EmailTemplate | null;
  onClose: () => void;
  onSaved: () => void;
  readOnly: boolean;
}) {
  const { t } = useTranslation("company");
  const formId = useId();
  const [form] = Form.useForm<Values>();
  const initial: Values = row
    ? {
        key: row.key,
        language: row.language,
        subject: row.subject,
        text_body: row.text_body,
        html_body: row.html_body,
        available_variables: row.available_variables,
        is_active: row.is_active,
      }
    : {
        key: "",
        language: "ru",
        subject: "",
        text_body: "",
        html_body: "",
        available_variables: "",
        is_active: true,
      };
  const create = useCreateEmailTemplate({ mutation: { onSuccess: onSaved } });
  const update = useUpdateEmailTemplate({ mutation: { onSuccess: onSaved } });
  const mutation = row ? update : create;
  const preview = usePreviewEmailTemplate();
  const active = Form.useWatch("is_active", form) as boolean | undefined;
  const locked = row?.protected === true;

  const submit = (values: Values) => {
    const onError = (error: unknown) => {
      // WAY-OUT: the server's own reason stands at the field; «check the value» only when it gave none
      const text = errorReason(error)
        ? companyErrorText(t, error)
        : t("templates.emails.invalidField");
      form.setFields(
        errorFields(error)
          .filter((name) => name in initial)
          .map((name) => ({
            name: name as keyof Values,
            errors: [text],
          })),
      );
    };
    if (row) {
      const changed = changedFields(initial, values);
      if (isEmptyObject(changed)) {
        onClose();
        return;
      }
      update.mutate({ id: row.id, data: changed }, { onError });
    } else {
      create.mutate({ data: values }, { onError });
    }
  };

  return (
    <EditorPage
      title={
        readOnly
          ? t("templates.emails.viewTitle")
          : row
            ? t("templates.emails.editTitle")
            : t("templates.emails.addTitle")
      }
      formId={formId}
      submitLabel={t("save")}
      saving={mutation.isPending}
      error={unplacedError(mutation.error, initial)}
      onCancel={onClose}
      readOnly={readOnly}
    >
      <div className="pf-co-split pf-field-refusals">
        {locked ? (
          // своя строка не применяется: показывать в форме нечего, образец справа — системный текст
          <p className="pf-co-hint">{t("templates.emails.systemHint")}</p>
        ) : null}
        <Form<Values>
          hidden={locked}
          disabled={readOnly}
          id={formId}
          form={form}
          layout="vertical"
          initialValues={initial}
          onFinish={submit}
        >
          <div className="pf-co-grid">
            <Form.Item
              name="key"
              label={t("templates.emails.key")}
              rules={[{ required: true, whitespace: true, message: t("required") }]}
            >
              <Input
                maxLength={100}
                className="pf-co-mono"
                disabled={row !== null}
                autoComplete="off"
              />
            </Form.Item>
            <Form.Item name="language" label={t("templates.emails.language")}>
              <Select options={LANGUAGES.map((value) => ({ value, label: value }))} />
            </Form.Item>
          </div>
          <Form.Item
            name="subject"
            label={t("templates.emails.subject")}
            rules={[{ required: true, whitespace: true, message: t("required") }]}
          >
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item
            name="text_body"
            label={t("templates.emails.textBody")}
            rules={[{ required: true, whitespace: true, message: t("required") }]}
          >
            <Input.TextArea rows={5} />
          </Form.Item>
          <Form.Item name="html_body" label={t("templates.emails.htmlBody")}>
            <Input.TextArea rows={5} className="pf-co-mono" spellCheck={false} />
          </Form.Item>
          <Form.Item
            name="available_variables"
            label={t("templates.emails.variables")}
            extra={t("templates.emails.variablesHint", { example: "{{number}}" })}
          >
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item name="is_active" valuePropName="checked" style={{ marginBottom: 8 }}>
            <Checkbox>{t("templates.emails.activeLabel")}</Checkbox>
          </Form.Item>
          {active === true ? (
            <p className="pf-co-hint" role="status">
              {t("templates.emails.activeWarning")}
            </p>
          ) : null}
        </Form>
        <div className="pf-co-panel">
          <h3 className="pf-co-title">{t("templates.emails.previewTitle")}</h3>
          {row ? (
            <>
              <div>
                <Button
                  loading={preview.isPending}
                  onClick={() => {
                    preview.mutate({ id: row.id });
                  }}
                >
                  {t("templates.emails.showPreview")}
                </Button>
              </div>
              {preview.isError ? (
                <p className="pf-co-hint" role="alert">
                  {t("errors.DEFAULT")}
                </p>
              ) : null}
              {preview.data ? (
                <>
                  <p style={{ margin: 0 }}>
                    <b>{t("templates.emails.subject")}:</b> {preview.data.subject}
                  </p>
                  <PreviewFrame
                    html={
                      preview.data.html_body ||
                      `<pre style="font-family:inherit">${escapeHtml(preview.data.text_body)}</pre>`
                    }
                    title={t("templates.emails.previewFrame")}
                  />
                </>
              ) : null}
              {locked ? null : <p className="pf-co-hint">{t("templates.emails.previewHint")}</p>}
            </>
          ) : (
            <p className="pf-co-hint">{t("templates.emails.previewAfterSave")}</p>
          )}
        </div>
      </div>
    </EditorPage>
  );
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"]/g, (c) => `&#${String(c.charCodeAt(0))};`);
}
