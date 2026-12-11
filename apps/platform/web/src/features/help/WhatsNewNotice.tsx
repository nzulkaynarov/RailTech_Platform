import { Button } from "antd";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate } from "react-router";

import { useViewport } from "../../app/shell/useViewport";
import { CHANGELOG, entryDate } from "./changelog";
import { useWhatsNew } from "./whatsNew";

import "./help.css";

/** Через сколько окно уходит само (8 с: окно не должно висеть над рабочей областью). */
export const WHATS_NEW_AUTO_CLOSE_MS = 8_000;

/**
 * «Платформа обновлена — что нового» (W-REL): ненавязчивое окно в углу при первом входе после выкладки с новой записью.
 * На телефоне — под шапкой, а не внизу: снизу остаются основные кнопки экрана. Не модальное — работать можно сразу; Окно уходит само через 8 секунд (пока на нём мышь или фокус клавиатуры — не гаснет); «Закрыть», «Что нового» и самоуход снимают окно навсегда (отметка `shown` в CRM), отметка
 * «Новое» у «?» остаётся, пока сотрудник не откроет «Что нового». На первом входе окно ждёт, пока закроют приветствие.
 * Открытая правая панель (сведения, маршрут) окно не закрывает: оно встаёт левее панели на её ширину — кнопки панели («Перейти к решению») остаются доступны.
 * Фокус окно не забирает; текст — `role="status"`, скринридер его объявит.
 */
export function WhatsNewNotice({ panelInset = 0 }: { panelInset?: number }) {
  const { t, i18n } = useTranslation("help");
  const navigate = useNavigate();
  const location = useLocation();
  const { mobile } = useViewport();
  const { latest, noticeDue, mark } = useWhatsNew();
  const titleId = useId();
  const textId = useId();
  const entry = CHANGELOG[0];
  const onNews = location.pathname.startsWith("/help/news");
  const visible = noticeDue && !onNews && entry !== undefined && latest !== undefined;
  const [held, setHeld] = useState(false);

  // Окно не должно висеть над рабочей областью: через несколько секунд оно уходит и считается показанным.
  useEffect(() => {
    if (!visible || held) return undefined;
    const timer = window.setTimeout(() => {
      mark({ shown: latest });
    }, WHATS_NEW_AUTO_CLOSE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [visible, held, latest, mark]);

  if (!visible) return null;

  const close = () => {
    mark({ shown: latest });
  };
  const open = () => {
    mark({ read: latest });
    void navigate("/help/news");
  };

  return (
    <div
      role="region"
      aria-labelledby={titleId}
      aria-describedby={textId}
      className="pf-whats-new"
      onMouseEnter={() => {
        setHeld(true);
      }}
      onMouseLeave={() => {
        setHeld(false);
      }}
      onFocus={() => {
        setHeld(true);
      }}
      onBlur={() => {
        setHeld(false);
      }}
      style={
        mobile
          ? { left: 8, right: 8, top: "calc(56px + env(safe-area-inset-top, 0px) + 8px)" }
          : { right: 24 + panelInset, top: "calc(56px + 16px)", width: 360 }
      }
    >
      <h2 id={titleId} style={{ margin: 0, fontSize: 16, lineHeight: "24px", fontWeight: 600 }}>
        {t("whatsNew.title")}
      </h2>
      <p id={textId} role="status" style={{ margin: "4px 0 12px" }}>
        {t("whatsNew.text", { date: entryDate(entry.date, i18n.language), title: entry.title })}
      </p>
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
        <Button onClick={close}>{t("whatsNew.close")}</Button>
        <Button type="primary" onClick={open}>
          {t("whatsNew.open")}
        </Button>
      </div>
    </div>
  );
}
