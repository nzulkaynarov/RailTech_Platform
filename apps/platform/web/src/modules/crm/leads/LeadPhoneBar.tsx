import { Button, Dropdown, type MenuProps } from "antd";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import { ChevronDownIcon } from "../../../shared/ui/lucide";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { CloseDialog, type CloseKind } from "../messages/CloseDialogs";
import { useCloseItems } from "../messages/closeItems";
import { HandOverDialog, ReassignDialog } from "../messages/HandOver";

/** Действие над лидом на телефоне: выполняется сразу, ведёт по адресу или открывает окно. */
export interface PhoneAction {
  key: string;
  label: string;
  /** Имя кнопки для скринридера, если подписи мало */
  ariaLabel?: string;
  /** Годится на главную кнопку полосы; первое такое и встаёт на неё */
  primary?: boolean;
  loading?: boolean;
  run?: () => void;
  to?: string;
  href?: string;
  opens?: "handover" | "reassign";
}

/**
 * Полоса действий лида на телефоне (UI-LAYOUT-4): одна строка — главное действие и «Ещё» с остальными, чтобы переписку
 * было видно. «Закрыть» с причинами — группой в том же меню; сам лист закрывает крест в шапке.
 */
export function LeadPhoneBar({
  lead,
  name,
  actions,
  close,
  discard,
}: {
  lead: string;
  name: string;
  actions: readonly PhoneAction[];
  close: boolean;
  discard: boolean;
}) {
  const { t } = useTranslation(["leads", "messages"]);
  const navigate = useNavigate();
  const reasons = useCloseItems(close, discard);
  const [open, setOpen] = useState<"handover" | "reassign" | CloseKind | null>(null);
  const moreRef = useRef<HTMLButtonElement>(null);
  const main = actions.find((action) => action.primary) ?? actions[0];
  const rest = actions.filter((action) => action !== main);
  const start = (action: PhoneAction) => {
    if (action.opens) setOpen(action.opens);
    else if (action.to) void navigate(action.to);
    else action.run?.();
  };
  const dismiss = () => {
    setOpen(null);
    // после окна фокус возвращается на «Ещё», а не пропадает в начало страницы
    moreRef.current?.focus();
  };
  const items: NonNullable<MenuProps["items"]> = [
    ...rest.map((action) => ({
      key: action.key,
      label: action.href ? <a href={action.href}>{action.label}</a> : action.label,
      disabled: action.loading === true,
    })),
    ...(reasons.length > 0
      ? [
          ...(rest.length > 0 ? [{ type: "divider" as const }] : []),
          {
            type: "group" as const,
            label: t("messages:close.menu"),
            children: reasons.map((reason) =>
              "key" in reason
                ? { key: `close:${String(reason.key)}`, label: reason.label }
                : reason,
            ),
          },
        ]
      : []),
  ];
  if (!main && items.length === 0) return null;
  const mainProps = {
    ...(main?.primary ? { type: "primary" as const } : {}),
    ...(main?.ariaLabel ? { "aria-label": main.ariaLabel } : {}),
  };
  return (
    <div className="pf-crm-actions" data-sheet="true" data-testid="lead-actions">
      {main?.to ? (
        <LinkButton {...mainProps} to={main.to}>
          {main.label}
        </LinkButton>
      ) : main?.href ? (
        <Button {...mainProps} href={main.href}>
          {main.label}
        </Button>
      ) : main ? (
        <Button
          {...mainProps}
          loading={main.loading === true}
          onClick={() => {
            start(main);
          }}
        >
          {main.label}
        </Button>
      ) : null}
      {items.length > 0 ? (
        <Dropdown
          trigger={["click"]}
          placement="topRight"
          autoFocus
          menu={{
            items,
            onClick: ({ key }) => {
              if (key.startsWith("close:")) {
                setOpen(key.slice("close:".length) as CloseKind);
                return;
              }
              const action = rest.find((item) => item.key === key);
              if (action && !action.href) start(action);
            },
          }}
        >
          <Button ref={moreRef} aria-label={`${t("leads:actions.more")}: ${name}`}>
            {t("leads:actions.more")} <ChevronDownIcon />
          </Button>
        </Dropdown>
      ) : null}
      {open === "handover" ? <HandOverDialog lead={lead} onClose={dismiss} /> : null}
      {open === "reassign" ? <ReassignDialog lead={lead} onClose={dismiss} /> : null}
      {open && open !== "handover" && open !== "reassign" ? (
        <CloseDialog lead={lead} kind={open} onClose={dismiss} />
      ) : null}
    </div>
  );
}
