import { Button, Dropdown, Menu } from "antd";
import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ChevronDownIcon } from "../../../shared/ui/lucide";
import { useGetCrmCloseOptions } from "../../../shared/api/generated/platform-bff";
import { CloseDialog, type CloseKind } from "./CloseDialogs";

/** Причины закрытия лида для меню: «Закрыть» над лидом и «Ещё» в полосе действий на телефоне. */
export function useCloseItems(close: boolean, discard: boolean) {
  const { t } = useTranslation("messages");
  // Варианты закрытия нужны только тому, у кого есть «Закрыть»: без права запрос даёт тихий 403 (F4)
  // Итог из учёта: «Заключено» ставит сам учёт (сделка в ERP), пункта в меню нет — иначе окно открывалось с мёртвой кнопкой
  const wonByErp = useGetCrmCloseOptions({ query: { enabled: close } }).data?.won_by_erp === true;
  return [
    ...(close
      ? [
          ...(wonByErp ? [] : [{ key: "won", label: t("close.won") }]),
          { key: "lost", label: t("close.lost") },
          { key: "partner", label: t("close.partner") },
        ]
      : []),
    ...(close && discard ? [{ type: "divider" as const }] : []),
    ...(discard
      ? [
          { key: "spam", label: t("discard.spam.title") },
          { key: "test", label: t("discard.test.title") },
          { key: "duplicate", label: t("discard.duplicate.title") },
        ]
      : []),
  ];
}

/**
 * Одно меню «Закрыть» над лидом (LH-1): «Заключено» и «Отказ» — если лид взят этим сотрудником, «Спам», «Тест», «Дубль» —
 * пока лид ничей или у него. Каждый пункт открывает окно с одним подтверждением. Кнопка вторичная: главная на экране —
 * «Взять» или «Ответить».
 */
export function CloseMenu({
  lead,
  name,
  close,
  discard,
  ledBy = null,
  inline = false,
}: {
  lead: string;
  name: string;
  close: boolean;
  discard: boolean;
  /** Кто ведёт лида, если это другой человек: закрыв, сотрудник берёт лида на себя, в истории будет «закрыл … (вёл …)» */
  ledBy?: string | null;
  /** Пункты раскрываются в потоке под кнопкой, а не поверх содержимого (карточка лида: меню не закрывает сообщения). */
  inline?: boolean;
}) {
  const { t } = useTranslation("messages");
  const [open, setOpen] = useState<CloseKind | null>(null);
  const items = useCloseItems(close, discard);
  const [expanded, setExpanded] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuId = useId();
  if (!close && !discard) return null;
  const note = ledBy ? (
    <p className="pf-hint pf-crm-close-note" style={{ margin: 0 }}>
      {t("close.ledBy", { name: ledBy })}
    </p>
  ) : null;
  const dialog = open ? (
    <CloseDialog
      lead={lead}
      kind={open}
      onClose={() => {
        setOpen(null);
        // после окна фокус возвращается на «Закрыть», а не пропадает в начало страницы
        buttonRef.current?.focus();
      }}
    />
  ) : null;
  if (inline) {
    return (
      <>
        <Button
          ref={buttonRef}
          aria-label={`${t("close.menu")}: ${name}`}
          aria-expanded={expanded}
          aria-controls={expanded ? menuId : undefined}
          onKeyDown={(event) => {
            if (event.key === "Escape" && expanded) {
              event.stopPropagation();
              setExpanded(false);
            }
          }}
          onClick={() => {
            setExpanded((value) => !value);
          }}
        >
          {t("close.menu")} <ChevronDownIcon />
        </Button>
        {expanded ? (
          <Menu
            id={menuId}
            className="pf-crm-close-inline"
            onKeyDown={(event) => {
              if (event.key !== "Escape") return;
              event.stopPropagation();
              setExpanded(false);
              buttonRef.current?.focus();
            }}
            selectable={false}
            items={items}
            onClick={({ key }) => {
              setExpanded(false);
              setOpen(key as CloseKind);
            }}
          />
        ) : null}
        {note}
        {dialog}
      </>
    );
  }
  return (
    <>
      <Dropdown
        trigger={["click"]}
        menu={{
          items: ledBy
            ? [{ key: "note", label: t("close.ledBy", { name: ledBy }), disabled: true }, ...items]
            : items,
          onClick: ({ key }) => {
            setOpen(key as CloseKind);
          },
        }}
      >
        <Button aria-label={`${t("close.menu")}: ${name}`}>
          {t("close.menu")} <ChevronDownIcon />
        </Button>
      </Dropdown>
      {dialog}
    </>
  );
}
