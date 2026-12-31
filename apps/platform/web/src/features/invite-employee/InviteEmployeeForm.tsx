import { useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Form, Input, Radio, Select, Space } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { employeeErrorText } from "../../entities/employee/errors";
import { ApiError } from "../../shared/api/errors";
import type { Employee, EmployeeCredentials } from "../../shared/api/generated/model";
import {
  getListResponsibilityZonesQueryKey,
  useListResponsibilityZones,
  useUpdateResponsibilityZone,
} from "../../shared/api/generated/platform-bff";
import { zoneText } from "../../modules/admin/zones/model";
import { ActionRow } from "../../shared/ui/FormParts";
import { TemporaryPasswordCard } from "../temporary-password/TemporaryPasswordCard";
import { useCreateEmployeeWithPassword } from "../temporary-password/useTemporaryPassword";
import { RoleCheckboxes } from "../assign-role/RoleCheckboxes";
import { useRoles } from "../assign-role/useRoles";
import { useEmployeeInvite } from "../assign-role/useEmployeeMutations";
import { PositionSelect } from "../position/PositionSelect";
import { isStepUpError, useStepUp } from "../step-up/useStepUp";

import "../assign-role/assign-role.css";

type Delivery = "mail" | "password";

interface Values {
  name: string;
  email: string;
  positionCode?: string;
}

export interface InviteEmployeeFormProps {
  /** Сотрудник создан и письмо ушло: страница открывает его карточку */
  onInvited: (employee: Employee) => void;
  /** Сотрудник создан, но письмо не ушло: карточка по id из ошибки */
  onOpenCard: (employeeId: string) => void;
  onCancel: () => void;
  /**
   * Временный пароль на экране (`true`) или передан — «Готово» (`false`). Мастер первого запуска прячет «Дальше», пока пароль
   * не передан: иначе он пропал бы вместе с формой (W15-H4).
   */
  onPasswordShown?: (shown: boolean) => void;
  /** Можно назначить зону ответственности (право на настройки компании): без него поля зоны в форме нет */
  canAssignZone?: boolean;
}

/**
 * Приглашение по почте (SPEC-v3 §7.6): имя, почта, должность, роли (из списка ролей компании, ADR-0012). BFF создаёт пользователя в CRM с ролями и просит
 * CRM отправить письмо с временным паролем; пароль в браузер не приходит. Главная кнопка — «Отправить приглашение»
 * с блоком «Что произойдёт». Форма не хранит прошлое приглашение: после результата она сбрасывается, а при повторном
 * открытии (`OrgPage` задаёт `key` по ключу навигации) создаётся заново.
 *
 * Без почты (W13-A4, BFF 0.10.0): способ «Временным паролем» создаёт сотрудника без письма и показывает пароль
 * администратору один раз (`TemporaryPasswordCard`); после «Готово» открывается карточка сотрудника.
 */
export function InviteEmployeeForm({
  onInvited,
  onOpenCard,
  onCancel,
  onPasswordShown,
  canAssignZone = false,
}: InviteEmployeeFormProps) {
  const { t, i18n } = useTranslation("modules");
  const { message } = App.useApp();
  // Зону назначает тот же запрос и то же право, что на странице «Зоны ответственности»
  const canZone = canAssignZone;
  const zones = useListResponsibilityZones({ query: { enabled: canZone } });
  const updateZone = useUpdateResponsibilityZone();
  const queryClient = useQueryClient();
  const [zoneId, setZoneId] = useState<string | undefined>();
  const zoneOptions = (zones.data?.items ?? [])
    .filter((zone) => zone.active)
    .map((zone) => ({
      value: zone.id,
      label: zone.responsible
        ? `${zoneText(zone.name, i18n.language)} · ${zone.responsible.name}`
        : zoneText(zone.name, i18n.language),
    }));
  const zoneFieldId = useId();
  const [form] = Form.useForm<Values>();
  const noteId = useId();
  const { query: rolesQuery, roles: companyRoles } = useRoles();
  const [roles, setRoles] = useState<string[]>([]);
  const [rolesTouched, setRolesTouched] = useState(false);
  const [notSent, setNotSent] = useState<{ id: string; crmDown: boolean } | null>(null);
  const [delivery, setDelivery] = useState<Delivery>("mail");
  const deliveryId = useId();
  const mailHintId = useId();
  const passwordHintId = useId();
  const zoneHintId = useId();
  const [credentials, setCredentials] = useState<EmployeeCredentials | null>(null);
  const stepUp = useStepUp();
  const create = useCreateEmployeeWithPassword();
  /** Зона — отдельный запрос после создания: сбой не отменяет приглашение, сотрудник уже в списке. */
  const assignZone = async (employeeId: string) => {
    if (!zoneId) return;
    try {
      await updateZone.mutateAsync({ id: zoneId, data: { responsible_id: employeeId } });
      void queryClient.invalidateQueries({ queryKey: getListResponsibilityZonesQueryKey() });
    } catch {
      void message.warning(t("admin.org.invite.zoneFailed"));
    }
  };
  const invite = useEmployeeInvite((employee) => {
    void message.success(t("admin.org.invite.sent", { email: employee.email }));
    void assignZone(employee.id);
    reset();
    onInvited(employee);
  });

  /** После результата форма пустая: поля, роли и ошибки не переходят в следующее приглашение (QA-P1-D-3). */
  function reset() {
    form.resetFields();
    setRoles([]);
    setRolesTouched(false);
    setZoneId(undefined);
    setNotSent(null);
    setDelivery("mail");
    setCredentials(null);
    create.reset();
  }

  const submit = (values: Values) => {
    setRolesTouched(true);
    if (roles.length === 0) return;
    setNotSent(null);
    const data = {
      email: values.email.trim(),
      name: values.name.trim(),
      ...(values.positionCode ? { position_code: values.positionCode } : {}),
      role_ids: roles,
    };
    if (delivery === "password") {
      create.mutate(
        { data },
        {
          onSuccess: (created) => {
            // Пароль есть только здесь: в состоянии формы, пока администратор его не передал.
            setCredentials(created);
            void assignZone(created.employee.id);
            onPasswordShown?.(true);
            create.reset();
          },
          onError: (error) => {
            // Роль при создании — выдача роли: нужен свежий код второго фактора (ДВ-4б)
            if (
              stepUp.ask(error, () => {
                submit(values);
              })
            )
              return;
            if (error instanceof ApiError && error.code === "EMAIL_EXISTS") {
              form.setFields([{ name: "email", errors: [t("admin.org.errors.EMAIL_EXISTS")] }]);
            }
          },
        },
      );
      return;
    }
    invite.mutate(
      { data },
      {
        onError: (error) => {
          if (
            stepUp.ask(error, () => {
              submit(values);
            })
          ) {
            return;
          }
          if (error instanceof ApiError && error.code === "EMAIL_EXISTS") {
            form.setFields([{ name: "email", errors: [t("admin.org.errors.EMAIL_EXISTS")] }]);
          } else if (error instanceof ApiError && error.details["invite"] === "not_sent") {
            const id = error.details["employee_id"];
            // Сотрудник уже создан: повторная отправка с теми же данными даст «такая почта уже есть».
            // Зона записывается до сброса формы: письмо не ушло, а выбранная зона не должна потеряться молча.
            if (typeof id === "string" && id !== "") void assignZone(id);
            reset();
            setNotSent({
              id: typeof id === "string" ? id : "",
              crmDown: error.code === "BACKEND_UNAVAILABLE",
            });
          }
        },
      },
    );
  };

  const showRoleNote = rolesTouched && roles.length === 0;
  const failed = delivery === "password" ? create : invite;
  const failure: unknown = failed.error;
  const fieldError =
    failed.isError &&
    !isStepUpError(failure) &&
    !(failure instanceof ApiError && failure.code === "EMAIL_EXISTS") &&
    notSent === null;

  if (credentials !== null) {
    return (
      <TemporaryPasswordCard
        employee={credentials.employee}
        password={credentials.temporary_password}
        onDone={() => {
          const { employee } = credentials;
          onPasswordShown?.(false);
          void message.success(t("admin.org.invite.created", { email: employee.email }));
          // Форма размонтируется вместе с боковым окном: сбрасывать её поля уже не нужно.
          onInvited(employee);
        }}
      />
    );
  }

  return (
    <>
      <Form<Values>
        // Своё имя формы — свои id полей: в мастере первого запуска рядом бывает форма компании с теми же полями
        name="invite-employee"
        form={form}
        layout="vertical"
        onFinish={submit}
        onFinishFailed={() => {
          setRolesTouched(true);
        }}
        className="pf-panel-stack"
        style={{ gap: 16 }}
      >
        <Form.Item
          name="name"
          label={t("admin.org.invite.name")}
          rules={[
            { required: true, whitespace: true, message: t("admin.org.invite.nameRequired") },
          ]}
          style={{ margin: 0 }}
        >
          <Input maxLength={120} autoComplete="off" />
        </Form.Item>
        <Form.Item
          name="email"
          label={t("admin.org.invite.email")}
          rules={[
            { required: true, whitespace: true, message: t("admin.org.invite.emailRequired") },
            { type: "email", message: t("admin.org.invite.emailInvalid") },
          ]}
          style={{ margin: 0 }}
        >
          <Input type="email" maxLength={254} autoComplete="off" inputMode="email" />
        </Form.Item>
        <Form.Item
          name="positionCode"
          label={t("admin.org.invite.position")}
          required={false}
          style={{ margin: 0 }}
        >
          <PositionSelect />
        </Form.Item>
        <div role="radiogroup" aria-labelledby={deliveryId}>
          <span id={deliveryId} style={{ display: "block", fontWeight: 600, marginBottom: 4 }}>
            {t("admin.org.invite.delivery")}
          </span>
          <Radio.Group
            value={delivery}
            onChange={(event) => {
              setDelivery(event.target.value as Delivery);
            }}
          >
            <Space direction="vertical" size={8}>
              <div>
                <Radio value="mail" aria-describedby={mailHintId}>
                  {t("admin.org.invite.deliveryMail")}
                </Radio>
                <div id={mailHintId} className="pf-hint pf-radio-hint">
                  {t("admin.org.invite.deliveryMailHint")}
                </div>
              </div>
              <div>
                <Radio value="password" aria-describedby={passwordHintId}>
                  {t("admin.org.invite.deliveryPassword")}
                </Radio>
                <div id={passwordHintId} className="pf-hint pf-radio-hint">
                  {t("admin.org.invite.deliveryPasswordHint")}
                </div>
              </div>
            </Space>
          </Radio.Group>
        </div>
        <RoleCheckboxes
          roles={companyRoles}
          loading={rolesQuery.isPending}
          error={rolesQuery.isError}
          onRetry={() => {
            void rolesQuery.refetch();
          }}
          value={roles}
          onChange={(next) => {
            setRoles(next);
            setRolesTouched(true);
          }}
          note={showRoleNote ? { id: noteId, text: t("admin.org.invite.needRole") } : null}
        />
        {canZone && zoneOptions.length > 0 ? (
          <div className="pf-fp-field">
            <label htmlFor={zoneFieldId}>{t("admin.org.invite.zone")}</label>
            <Select
              id={zoneFieldId}
              allowClear
              value={zoneId}
              options={zoneOptions}
              placeholder={t("admin.org.invite.zonePlaceholder")}
              aria-describedby={zoneHintId}
              onChange={(value: string | undefined) => {
                setZoneId(value);
              }}
            />
            <div id={zoneHintId} className="pf-hint">
              {t("admin.org.invite.zoneHint")}
            </div>
          </div>
        ) : null}
        {notSent !== null ? (
          <Alert
            type="error"
            showIcon
            role="alert"
            message={t(
              notSent.crmDown ? "admin.org.invite.notSentUnavailable" : "admin.org.invite.notSent",
            )}
            action={
              notSent.id ? (
                <Button
                  size="small"
                  onClick={() => {
                    onOpenCard(notSent.id);
                  }}
                >
                  {t("admin.org.invite.openCard")}
                </Button>
              ) : null
            }
          />
        ) : null}
        {fieldError ? (
          <Alert type="error" showIcon role="alert" message={employeeErrorText(t, failed.error)} />
        ) : null}
        <ActionRow>
          <Button type="primary" htmlType="submit" loading={failed.isPending}>
            {delivery === "password"
              ? t("admin.org.invite.submitPassword")
              : t("admin.org.invite.submit")}
          </Button>
          <Button onClick={onCancel}>{t("admin.org.invite.cancel")}</Button>
        </ActionRow>
      </Form>
      {stepUp.dialog}
    </>
  );
}
