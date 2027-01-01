import { Button, Card } from "antd";
import { useContext, useState } from "react";
import { useTranslation } from "react-i18next";

import type { AccessRule } from "../../modules/types";
import { AuthContext } from "../../app/auth/useAuth";
import { grantorsSentence, holdersSentence, useHolders } from "../../features/capabilities/holders";
import { findMissing } from "../../features/capabilities/model";
import { WriteToAdminModal } from "../../features/tickets/WriteToAdminModal";
import { useGetMyCapabilities } from "../api/generated/platform-bff";
import { pickText } from "../../features/capabilities/model";
import { useDocumentTitle } from "../lib/useDocumentTitle";
import { EmptyState } from "./EmptyState";
import { LinkButton } from "./LinkButton";
import { PageHeader } from "./PageHeader";

export interface ForbiddenProps {
  /** Названия ролей, которым раздел доступен («Раздел доступен ролям …»); без списка — общий текст */
  roles?: readonly string[];
  /** Блок внутри другой страницы (витрина, боковое окно): без заголовка страницы `h1` и без смены заголовка вкладки */
  embedded?: boolean;
  /** Правило закрытого раздела: по нему экран называет недостающую возможность (ДОСТ-1); без правила — общий текст */
  rule?: AccessRule;
}

/**
 * 403 по прямому URL (SPEC-v3 §11.2 п. 7): раздел не положен ролям сотрудника. «Написать администратору» (W15-H7)
 * открывает обращение с темой «Нужен доступ к разделу»; страница и роль прикладываются сами, обращение видно в
 * «Настройки · Обращения сотрудников». Окно монтируется при первом нажатии: блок бывает и во витрине без сессии.
 */
export function Forbidden({ roles, embedded = false, rule }: ForbiddenProps) {
  const { t, i18n } = useTranslation(["shell", "capabilities"]);
  const [writing, setWriting] = useState(false);
  const me = useContext(AuthContext)?.me;
  // «Мои возможности» читаются только когда известно, какой раздел закрыт; не пришли — общий текст, а не ошибка.
  const mine = useGetMyCapabilities({ query: { enabled: rule !== undefined, retry: false } });
  const missing =
    rule && mine.data
      ? findMissing(
          mine.data,
          "resource" in rule ? [rule.resource] : rule.anyOf,
          rule.level ?? "read",
        )
      : null;
  const name = missing ? pickText(missing.name, i18n.language) : "";
  const level = missing ? t(`capabilities:levelVerb.${missing.needed}`) : "";
  const current = missing ? t(`capabilities:levelVerb.${missing.current}`) : "";
  // Возможность есть, но уровня не хватает: «только смотреть», а не «возможности нет».
  const partial =
    missing !== null && missing.current !== "none" && missing.current !== missing.needed;
  useDocumentTitle(embedded ? undefined : t("forbidden.heading"));
  const grantors = mine.data?.grantors;
  // ACCESS-HINT: называем тех, кто может это сделать; нет списка — прежние слова про тех, кто выдаёт
  const holders = useHolders(
    rule === undefined ? undefined : "resource" in rule ? rule.resource : rule.anyOf,
    rule?.level ?? "read",
    rule !== undefined,
  );
  // Кто может: владелец платформы выдаёт себе сам; держатели; иначе выдающие без самого читающего; никого, кроме него —
  // тот, у кого возможность уже есть (ADR-0033 п. 6)
  const owner = me?.is_owner === true;
  const holdersLine = owner ? null : holdersSentence(t, holders.data);
  const others = grantors?.filter((person) => person.id !== me?.id);
  // Читающий сам среди выдающих и других нет: просьба ушла бы ему же
  const onlyMe = !owner && holdersLine === null && others?.length === 0 && grantors?.length !== 0;
  const who =
    holdersLine ??
    (me === undefined
      ? null
      : grantorsSentence(t, grantors ?? [], me, "capabilities:denied.cantGrantors")) ??
    (grantors === undefined
      ? t("capabilities:denied.who")
      : grantors.length === 0
        ? t("capabilities:denied.nobody")
        : t("capabilities:denied.grantByHolder"));
  const text = missing
    ? `${t(partial ? "capabilities:denied.needPartial" : "capabilities:denied.need", { name, needed: level, current })} ${who}`
    : roles && roles.length > 0
      ? t("forbidden.textRoles", { roles: roles.join(", ") })
      : t("forbidden.text");
  return (
    <>
      {embedded ? null : <PageHeader title={t("forbidden.heading")} />}
      <Card style={{ marginTop: embedded ? 0 : 16 }}>
        <EmptyState
          title={
            missing
              ? t(partial ? "capabilities:denied.titlePartial" : "capabilities:denied.title", {
                  name,
                })
              : t("forbidden.title")
          }
          text={text}
          level={embedded ? 3 : 2}
          action={
            missing && owner ? (
              <LinkButton type="primary" to={`/admin/org/${encodeURIComponent(me.id)}`}>
                {t("capabilities:denied.grantSelfAction")}
              </LinkButton>
            ) : missing && onlyMe ? undefined : (
              <Button
                type="primary"
                onClick={() => {
                  setWriting(true);
                }}
              >
                {missing ? t("capabilities:denied.ask") : t("forbidden.write")}
              </Button>
            )
          }
        />
      </Card>
      {writing ? (
        <WriteToAdminModal
          open
          defaultSubject="access"
          {...(missing ? { defaultBody: t("capabilities:denied.askBody", { name, level }) } : {})}
          onClose={() => {
            setWriting(false);
          }}
        />
      ) : null}
    </>
  );
}
