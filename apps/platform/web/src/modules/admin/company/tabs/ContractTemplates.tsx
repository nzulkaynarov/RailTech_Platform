import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Form, Input, Select, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useAuth } from "../../../../app/auth/useAuth";
import { canEdit } from "../../../../app/access";
import { WhoCan } from "../../../../features/capabilities/WhoCan";
import type { ContractTemplate, ContractTemplateIn } from "../../../../shared/api/generated/model";
import {
  getListContractTemplatesQueryKey,
  useApproveContractTemplate,
  useCreateContractTemplate,
  useListContractTemplates,
  useNewContractTemplateEdition,
  useReturnContractTemplateToDraft,
  useSetContractTemplateBaseRole,
  useSubmitContractTemplate,
} from "../../../../shared/api/generated/platform-bff";
import { ApiError } from "../../../../shared/api/errors";
import { useFormat } from "../../../../shared/lib/useFormat";
import { FormSheet } from "../../../../shared/ui/FormSheet";
import { RowActions, ROW_ACTIONS_WIDTH } from "../../../../shared/ui/RowActions";
import { StatusTag } from "../../../../shared/ui/StatusTag";
import { FormModal, ListTable, QueryGate, TabHeader } from "../common";
import { SamplePdf } from "../SamplePdf";
import { LanguageTabs, useTemplateWord } from "../TemplateWord";
import { type DocumentTemplateLanguage, templateFileName } from "../templateWord";

/** Роли базовых документов компании (ОСН-1): три фиксированных кода, текст документа — всегда шаблон. */
const BASE_ROLES = ["partnership", "nda", "offer"] as const;

/** Текст отказа словами: подкод ERP (`details.reason`), иначе общий. */
function refusal(t: (key: string, options?: { defaultValue?: string }) => string, error: unknown) {
  if (error instanceof ApiError) {
    const reason = error.details["reason"];
    if (typeof reason === "string") {
      const text = t(`contractTemplates.errors.${reason}`, { defaultValue: "" });
      if (text) return text;
    }
  }
  return t("contractTemplates.errors.generic");
}

/**
 * Документы · Шаблоны · Договоры (ДОК-10, макет — доска 39): шаблоны договоров со статусом, редакцией и тем, кто утвердил.
 * «Новая редакция» (от утверждённого), «На утверждение» (черновик), «Утвердить» (держателю зоны «Право»). Закреплённый текст
 * в сделке не правится; в сделке предлагаются только утверждённые шаблоны вида контрагента.
 */
export function ContractTemplates({ titled = true }: { titled?: boolean }) {
  const { t } = useTranslation(["company", "capabilities"]);
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const { me } = useAuth();
  const format = useFormat();
  const query = useListContractTemplates();
  const [creating, setCreating] = useState(false);
  // ШАБЛ-1: язык файла Word и образца PDF для всех строк (RU / UZ / EN)
  const [language, setLanguage] = useState<DocumentTemplateLanguage>("ru");
  const word = useTemplateWord(language);
  const mayPdf = canEdit(me, "company.settings");
  // Образец шаблона (настоящий PDF в общем просмотрщике): строка или пункт «Открыть».
  // Образец строит ERP по праву «Настройки» (как и PDF) — без него строка не обещает действие, которое упадёт.
  const [opened, setOpened] = useState<ContractTemplate | null>(null);
  const [marking, setMarking] = useState<ContractTemplate | null>(null);
  const [markRole, setMarkRole] = useState<(typeof BASE_ROLES)[number] | null>(null);
  const [form] = Form.useForm<ContractTemplateIn>();
  // Утвердить и вернуть в черновик — только когда это разрешил сервер (ответ списка)
  const mayApprove = query.data?.can_approve === true;
  // Готовят шаблоны те, кто ведёт договоры или настройки; юрист без этих разделов только утверждает.
  const mayPrepare = canEdit(me, "eds.projects") || canEdit(me, "company.settings");

  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: getListContractTemplatesQueryKey() });
  const done = (key: string) => () => {
    void refresh();
    void message.success(t(key));
  };
  const failed = (error: unknown) => {
    void message.error(refusal(t, error));
    void refresh();
  };
  const edition = useNewContractTemplateEdition({
    mutation: { onSuccess: done("contractTemplates.done.edition"), onError: failed },
  });
  const submit = useSubmitContractTemplate({
    mutation: {
      onSuccess: (next) => {
        done("contractTemplates.done.submit")();
        // Неизвестные поля не держат отправку: заметка рядом с результатом
        if (next.unknown_placeholders.length > 0) {
          void message.warning(
            t("contractTemplates.warn.unknown", {
              list: next.unknown_placeholders
                .map((code) => (code.includes("{") ? code : `{{${code}}}`))
                .join(", "),
            }),
          );
        }
      },
      onError: failed,
    },
  });
  const approve = useApproveContractTemplate({
    mutation: { onSuccess: done("contractTemplates.done.approve"), onError: failed },
  });
  const back = useReturnContractTemplateToDraft({
    mutation: { onSuccess: done("contractTemplates.done.back"), onError: failed },
  });
  const mark = useSetContractTemplateBaseRole({
    mutation: {
      onSuccess: () => {
        setMarking(null);
        done("contractTemplates.doneBase")();
      },
    },
  });
  const create = useCreateContractTemplate({
    mutation: {
      onSuccess: () => {
        setCreating(false);
        form.resetFields();
        done("contractTemplates.done.create")();
      },
    },
  });

  const when = (value: string | null | undefined) => (value ? format.date(value) : "");
  const detail = (row: ContractTemplate) => {
    if (row.status === "approved") {
      return t("contractTemplates.approvedLine", {
        edition: row.edition,
        date: when(row.approved_at),
        who: row.approved_by ?? "—",
      });
    }
    if (row.status === "on_approval") {
      return t("contractTemplates.waitingLine", {
        edition: row.edition,
        date: when(row.submitted_at),
      });
    }
    return t("contractTemplates.draftLine", { edition: row.edition });
  };

  const languageBar = (
    <div className="pf-co-word-bar">
      <span className="pf-co-hint">{t("contractTemplates.fileLanguage")}</span>
      <LanguageTabs value={language} onChange={setLanguage} />
    </div>
  );
  const add = mayPrepare ? (
    <Button
      type="primary"
      onClick={() => {
        setCreating(true);
      }}
    >
      {t("contractTemplates.add")}
    </Button>
  ) : null;

  return (
    <div className="pf-fp-stack">
      {titled ? (
        <TabHeader title={t("contractTemplates.title")} hint={t("contractTemplates.hint")} />
      ) : (
        <Typography.Paragraph type="secondary">{t("contractTemplates.hint")}</Typography.Paragraph>
      )}
      <QueryGate query={query}>
        {({ items }) => (
          <>
            {items.length > 0 ? <div>{add}</div> : null}
            {items.length > 0 ? languageBar : null}
            {!mayApprove && items.some((row) => row.status === "on_approval") ? (
              <div data-testid="approve-who">
                <Typography.Text type="secondary">
                  {t("contractTemplates.approveBy")}{" "}
                  {me.is_owner === true ? null : <WhoCan resource="eds.visa.legal" />}
                </Typography.Text>
                {me.is_owner === true ? (
                  <div>
                    <Link to={`/admin/org/${encodeURIComponent(me.id)}`}>
                      {t("capabilities:denied.grantSelf")}
                    </Link>
                  </div>
                ) : null}
              </div>
            ) : null}
            <ListTable<ContractTemplate>
              tableId="admin.company.contractTemplates"
              label={t("contractTemplates.title")}
              data={items}
              rowKey={(row) => row.id}
              onRowClick={mayPdf ? setOpened : undefined}
              empty={{
                title: t("contractTemplates.empty.title"),
                text: t("contractTemplates.empty.text"),
                action: add,
              }}
              columns={[
                {
                  id: "name",
                  header: t("contractTemplates.columns.name"),
                  width: null,
                  cell: (row) => (
                    <span>
                      {mayPdf ? (
                        <Button
                          type="link"
                          className="pf-co-name-open"
                          onClick={(event) => {
                            event.stopPropagation();
                            setOpened(row);
                          }}
                        >
                          {row.name}
                        </Button>
                      ) : (
                        row.name
                      )}
                      {row.base_role ? (
                        <Typography.Text type="secondary">
                          {" "}
                          ·{" "}
                          {t("contractTemplates.baseRoleMark", {
                            role: t(`contractTemplates.baseRole.${row.base_role}`),
                          })}
                        </Typography.Text>
                      ) : null}
                    </span>
                  ),
                },
                {
                  id: "counterparty",
                  header: t("contractTemplates.columns.counterparty"),
                  width: 140,
                  cell: (row) =>
                    row.counterparty
                      ? t(`contractTemplates.counterparty.${row.counterparty}`)
                      : "—",
                },
                {
                  id: "status",
                  header: t("status"),
                  width: 170,
                  cell: (row) => (
                    <StatusTag kind="contractTemplate" status={row.status}>
                      {t(`contractTemplates.status.${row.status}`)}
                    </StatusTag>
                  ),
                },
                {
                  id: "edition",
                  header: t("contractTemplates.columns.edition"),
                  width: null,
                  cell: (row) => (
                    <span>
                      {detail(row)}
                      {row.status === "approved" && !row.is_active ? (
                        <Typography.Text type="secondary">
                          {" "}
                          · {t("contractTemplates.replaced")}
                        </Typography.Text>
                      ) : null}
                      {row.status === "draft" ? (
                        <Typography.Text type="secondary">
                          {" "}
                          · {t("contractTemplates.notOffered")}
                        </Typography.Text>
                      ) : null}
                      {row.unknown_placeholders.length > 0 ? (
                        <Typography.Text type="secondary">
                          {" "}
                          ·{" "}
                          {t("contractTemplates.unknownRow", {
                            count: row.unknown_placeholders.length,
                          })}
                        </Typography.Text>
                      ) : null}
                      {row.languages.length < 3 ? (
                        <Typography.Text type="secondary">
                          {" "}
                          · {t("contractTemplates.fallback")}
                        </Typography.Text>
                      ) : null}
                    </span>
                  ),
                },
                {
                  id: "actions",
                  header: t("actions"),
                  headerHidden: true,
                  width: ROW_ACTIONS_WIDTH,
                  cell: (row) => {
                    const actions = [
                      mayPdf
                        ? {
                            key: "open",
                            label: t("contractTemplates.open"),
                            onClick: () => {
                              setOpened(row);
                            },
                          }
                        : null,
                      {
                        key: "word",
                        label: t("templates.word.download"),
                        onClick: () => {
                          void word.download(row);
                        },
                      },
                      mayPdf
                        ? {
                            key: "pdf",
                            label: t("templates.word.downloadPdf"),
                            onClick: () => {
                              void word.downloadPdf(row);
                            },
                          }
                        : null,
                      mayPrepare && !row.locked
                        ? {
                            key: "upload",
                            label: t("templates.word.upload"),
                            onClick: () => {
                              word.upload(row);
                            },
                          }
                        : null,
                      row.status === "approved" && row.is_active && mayPrepare
                        ? {
                            key: "edition",
                            label: t("contractTemplates.actions.edition"),
                            onClick: () => {
                              edition.mutate({ id: row.id });
                            },
                          }
                        : null,
                      row.status === "draft" && mayPrepare
                        ? {
                            key: "base",
                            label: t("contractTemplates.actionBase"),
                            onClick: () => {
                              setMarkRole(row.base_role ?? null);
                              setMarking(row);
                            },
                          }
                        : null,
                      row.status === "draft" && mayPrepare
                        ? {
                            key: "submit",
                            label: t("contractTemplates.actions.submit"),
                            onClick: () => {
                              submit.mutate({ id: row.id });
                            },
                          }
                        : null,
                      row.status === "on_approval" && mayApprove
                        ? {
                            key: "approve",
                            label: t("contractTemplates.actions.approve"),
                            onClick: () => {
                              approve.mutate({ id: row.id });
                            },
                          }
                        : null,
                      row.status === "on_approval" && mayApprove
                        ? {
                            key: "back",
                            label: t("contractTemplates.actions.back"),
                            onClick: () => {
                              back.mutate({ id: row.id });
                            },
                          }
                        : null,
                    ].filter((item) => item !== null);
                    return actions.length === 0 ? null : (
                      <RowActions name={row.name} items={actions} />
                    );
                  },
                },
              ]}
            />
          </>
        )}
      </QueryGate>
      <Typography.Paragraph type="secondary">{t("contractTemplates.note")}</Typography.Paragraph>
      {word.node}
      {opened ? (
        <FormSheet
          layer="drawer"
          wide
          readOnly
          title={t("contractTemplates.sampleTitle", { name: opened.name, edition: opened.edition })}
          onCancel={() => {
            setOpened(null);
          }}
        >
          <div className="pf-co-sample-modal">
            <LanguageTabs value={language} onChange={setLanguage} filled={opened.languages} />
            <SamplePdf
              request={{ template_id: Number(opened.id) }}
              title={templateFileName(opened.name, opened.edition, language, "pdf")}
              language={language}
              onLanguageChange={setLanguage}
            />
          </div>
        </FormSheet>
      ) : null}
      <FormModal
        open={marking !== null}
        title={t("contractTemplates.baseRoleTitle", { name: marking?.name ?? "" })}
        formId="pf-contract-template-base-form"
        submitLabel={t("contractTemplates.baseRoleSave")}
        saving={mark.isPending}
        error={mark.error}
        onCancel={() => {
          setMarking(null);
        }}
      >
        <Form
          id="pf-contract-template-base-form"
          layout="vertical"
          onFinish={() => {
            if (marking) mark.mutate({ id: marking.id, data: { base_role: markRole } });
          }}
        >
          <Form.Item
            label={t("contractTemplates.baseRoleLabel")}
            extra={t("contractTemplates.baseRoleHint")}
            htmlFor="pf-base-role"
          >
            <Select
              id="pf-base-role"
              allowClear
              value={markRole}
              placeholder={t("contractTemplates.baseRoleNone")}
              options={BASE_ROLES.map((value) => ({
                value,
                label: t(`contractTemplates.baseRole.${value}`),
              }))}
              onChange={(value: (typeof BASE_ROLES)[number] | undefined) => {
                setMarkRole(value ?? null);
              }}
            />
          </Form.Item>
        </Form>
      </FormModal>
      <FormModal
        open={creating}
        title={t("contractTemplates.createTitle")}
        formId="pf-contract-template-form"
        submitLabel={t("contractTemplates.createSubmit")}
        saving={create.isPending}
        error={create.error}
        onCancel={() => {
          setCreating(false);
        }}
      >
        <Form<ContractTemplateIn>
          id="pf-contract-template-form"
          form={form}
          layout="vertical"
          initialValues={{ counterparty: "client", subject: "supply" }}
          onFinish={(values) => {
            create.mutate({ data: values });
          }}
        >
          <Form.Item
            name="name"
            label={t("contractTemplates.columns.name")}
            rules={[{ required: true, message: t("required") }]}
          >
            <Input maxLength={255} />
          </Form.Item>
          <Form.Item name="counterparty" label={t("contractTemplates.columns.counterparty")}>
            <Select
              options={(["client", "partner"] as const).map((value) => ({
                value,
                label: t(`contractTemplates.counterparty.${value}`),
              }))}
            />
          </Form.Item>
          <Form.Item name="subject" label={t("contractTemplates.columns.subject")}>
            <Select
              options={(["supply", "services"] as const).map((value) => ({
                value,
                label: t(`contractTemplates.subject.${value}`),
              }))}
            />
          </Form.Item>
          <Form.Item name="base_role" label={t("contractTemplates.baseRoleLabel")}>
            <Select
              allowClear
              placeholder={t("contractTemplates.baseRoleNone")}
              options={BASE_ROLES.map((value) => ({
                value,
                label: t(`contractTemplates.baseRole.${value}`),
              }))}
            />
          </Form.Item>
        </Form>
      </FormModal>
    </div>
  );
}
