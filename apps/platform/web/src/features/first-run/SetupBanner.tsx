import { App, Button } from "antd";
import { useTranslation } from "react-i18next";

import { useAuth } from "../../app/auth/useAuth";
import { useViewport } from "../../app/shell/useViewport";
import { stepPath, visibleTitleKey } from "../../entities/setup/steps";
import { LinkButton } from "../../shared/ui/LinkButton";
import { CloseIcon } from "../../shared/ui/lucide";
import { hideBanner } from "./hidden";
import type { SetupSnapshot } from "./snapshot";

import "./first-run.css";

/**
 * Баннер «Настройка Платформы» над основным окном (SPEC-v3 §7.6): сколько шагов сделано, что дальше, одна ссылка на шаг и
 * «Скрыть до завтра» (W15-H4; запоминается в браузере, вернуть — в мастере; на телефоне — крестик с тем же названием). Только администратору (`admin` — полный) и
 * только пока есть несделанный шаг, который может сделать он сам (SETUP-BANNER-1). На телефоне — одна строка. Что и когда
 * показывать, решает каркас (`useSetupBanner`); место у баннера одно — над содержимым.
 */
export function SetupBanner({
  view,
  held = false,
}: {
  view: SetupSnapshot;
  /** Строки экрана над баннером ещё неизвестны: место занято, но не видно — видимое потом не сдвигается */
  held?: boolean;
}) {
  const { t } = useTranslation("modules");
  const { message } = App.useApp();
  const { me } = useAuth();
  const { mobile } = useViewport();
  const { count, next, company, bank } = view;
  if (next === null) return null;
  const short = mobile ? "Short" : "";

  return (
    <section
      className={[
        "pf-setup-banner",
        mobile ? "pf-setup-banner--compact" : "",
        held ? "pf-setup-banner--held" : "",
      ].join(" ")}
      aria-label={t("admin.setup.banner.label")}
    >
      <div className="pf-setup-banner-text">
        <p className="pf-setup-banner-title">
          {count
            ? t(`admin.setup.banner.title${short}`, { done: count.done, total: count.total })
            : t(`admin.setup.banner.titlePlain${short}`)}
        </p>
        {mobile ? null : (
          <span className="pf-hint">
            {company ? `${t("admin.setup.banner.company")} ` : ""}
            {bank ? `${t("admin.setup.banner.bank")} ` : ""}
            {t("admin.setup.banner.next", { step: t(visibleTitleKey(next)) })}
          </span>
        )}
      </div>
      <div className="pf-setup-banner-actions">
        <LinkButton type="primary" to={stepPath(next)}>
          {t(`admin.setup.banner.open${short}`)}
        </LinkButton>
        <Button
          aria-label={t("admin.setup.banner.hideLabel")}
          {...(mobile ? { icon: <CloseIcon />, title: t("admin.setup.banner.hide") } : {})}
          onClick={() => {
            hideBanner(me.id);
            void message.info(t("admin.setup.banner.hidden"));
          }}
        >
          {mobile ? null : t("admin.setup.banner.hide")}
        </Button>
      </div>
    </section>
  );
}
