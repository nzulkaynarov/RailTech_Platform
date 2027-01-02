import { AlertIcon, CheckMarkIcon } from "../lucide";
import { Button } from "antd";
import { type ReactNode, useEffect, useId, useRef } from "react";
import { useTranslation } from "react-i18next";

import "./step-sections.css";

export interface StepSection {
  key: string;
  title: string;
  /** Строка итога свёрнутой секции: что уже заполнено */
  summary?: ReactNode;
  /** Секция заполнена — у номера галочка */
  complete?: boolean;
  /** В секции ошибка — отметка «нужно исправить» */
  invalid?: boolean;
  /**
   * Невыполненные требования шага человеческим текстом — из того же валидатора, что проверяет отправку. Пока список не пуст,
   * галочки нет. «Далее» и переход по заголовку не блокируются (§4.1a): секции не блокируют друг друга.
   */
  requirements?: readonly string[];
  /**
   * Шаг ждёт ответа системы (загрузка файла, сборка записки), а не исправления человеком: отметки «Нужно исправить» нет,
   * галочки тоже — пока ждём. Требование остаётся в списке «Осталось» и на самом шаге.
   */
  waiting?: boolean;
  /**
   * Показывать требования на самом шаге (и отметку «нужно исправить» у свёрнутого): форма включает это, когда человек шаг
   * уже покидал, — на первом открытии пустая форма не пестрит требованиями. По умолчанию — да.
   */
  showRequirements?: boolean;
  content: ReactNode;
  /** Кнопки внизу секции рядом с «Далее» (например, «Сохранить черновик») */
  footer?: ReactNode;
}

export interface StepSectionsProps {
  sections: readonly StepSection[];
  active: string;
  onActiveChange: (key: string) => void;
  /**
   * Уровень заголовков секций: 2 — на странице документа, 3 — внутри вкладки с заголовком `h2` (настройки), 4 — в боковом
   * окне под заголовком формы `h3`
   */
  headingLevel?: 2 | 3 | 4;
}

/**
 * Секции по шагам для длинных форм (platform-frontend.md §4.1a): пронумерованы, открыта одна; свёрнутая показывает строку
 * итога; вернуться можно к любой. Содержимое скрытых секций остаётся в разметке (`hidden`), поэтому набранное не теряется.
 */
export function StepSections({
  sections,
  active,
  onActiveChange,
  headingLevel = 2,
}: StepSectionsProps) {
  const { t } = useTranslation("ui");
  const Heading = headingLevel === 4 ? "h4" : headingLevel === 3 ? "h3" : "h2";
  const base = useId();
  // The head a person pressed stops being a button once its step is open: the focus stays on it.
  const pressed = useRef<string | null>(null);
  useEffect(() => {
    if (pressed.current !== active) return;
    pressed.current = null;
    document.getElementById(`${base}-${active}-head`)?.focus();
  }, [active, base]);
  return (
    <ol className="pf-fsteps">
      {sections.map((section, index) => {
        const open = section.key === active;
        const needs = section.showRequirements === false ? [] : (section.requirements ?? []);
        const invalid = !section.waiting && (section.invalid || (needs.length > 0 && !open));
        const ticked =
          section.complete && !open && !(section.requirements && section.requirements.length > 0);
        const next = sections[index + 1];
        const headId = `${base}-${section.key}-head`;
        const bodyId = `${base}-${section.key}-body`;
        const head = (
          <>
            <span className="pf-fstep-badge" aria-hidden="true">
              {invalid ? <AlertIcon /> : ticked ? <CheckMarkIcon /> : index + 1}
            </span>
            <span className="pf-fstep-text">
              <span className="pf-fstep-title">{section.title}</span>
              {!open && section.summary ? (
                <span className="pf-fstep-summary">{section.summary}</span>
              ) : null}
              {invalid ? <span className="pf-fstep-error">{t("formSteps.invalid")}</span> : null}
            </span>
            {!open ? <span className="pf-fstep-edit">{t("formSteps.edit")}</span> : null}
          </>
        );
        return (
          <li
            key={section.key}
            className="pf-fstep"
            data-open={open || undefined}
            data-invalid={invalid || undefined}
          >
            <Heading className="pf-fstep-heading">
              {open ? (
                // the open step leads nowhere, so its head is not a button
                <div id={headId} tabIndex={-1} className="pf-fstep-head pf-fstep-head--open">
                  {head}
                </div>
              ) : (
                <button
                  type="button"
                  id={headId}
                  className="pf-fstep-head pf-focusable"
                  aria-expanded={false}
                  aria-controls={bodyId}
                  onClick={() => {
                    pressed.current = section.key;
                    onActiveChange(section.key);
                  }}
                >
                  {head}
                </button>
              )}
            </Heading>
            <div
              id={bodyId}
              role="region"
              aria-labelledby={headId}
              className="pf-fstep-body"
              hidden={!open}
            >
              {needs.length > 0 ? (
                <div className="pf-fstep-needs" role="status">
                  <p className="pf-fstep-needs-title">{t("formSteps.needed")}</p>
                  <ul>
                    {needs.map((text) => (
                      <li key={text}>{text}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {section.content}
              {next || section.footer ? (
                <div className="pf-fstep-footer">
                  {next ? (
                    <Button
                      type="primary"
                      onClick={() => {
                        onActiveChange(next.key);
                      }}
                    >
                      {t("formSteps.next", { title: next.title })}
                    </Button>
                  ) : null}
                  {section.footer}
                </div>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export interface RemainingItem {
  /** Ключ шага, к которому ведёт пункт */
  step: string;
  /** Название шага */
  title: string;
  /** Что осталось сделать */
  text: string;
}

/**
 * «Осталось» на шаге проверки: что мешает отправить и где это исправить. Список — причина, по которой главная кнопка
 * недоступна (`aria-describedby` кнопки ведёт на `id`).
 */
export function StepRemaining({
  id,
  items,
  onGo,
}: {
  id: string;
  items: readonly RemainingItem[];
  onGo: (step: string) => void;
}) {
  const { t } = useTranslation("ui");
  if (items.length === 0) return null;
  return (
    <div id={id} className="pf-fstep-remaining" role="status">
      <p className="pf-fstep-needs-title">{t("formSteps.remaining")}</p>
      <ul>
        {items.map((item) => (
          <li key={`${item.step}-${item.text}`}>
            <Button
              type="link"
              size="small"
              className="pf-fstep-remaining-link"
              onClick={() => {
                onGo(item.step);
              }}
            >
              {item.title}
            </Button>
            {`: ${item.text}`}
          </li>
        ))}
      </ul>
    </div>
  );
}
