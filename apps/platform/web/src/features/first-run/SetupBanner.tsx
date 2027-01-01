import { App, Button } from "antd";
import { useTranslation } from "react-i18next";

import { useAuth } from "../../app/auth/useAuth";
import { useViewport } from "../../app/shell/useViewport";
import { stepPath, visibleTitleKey } from "../../entities/setup/steps";
import { LinkButton } from "../../shared/ui/LinkButton";
import { hideBanner } from "./hidden";
import type { SetupSnapshot } from "./snapshot";

import "./first-run.css";

/**
 * Баннер «Настройка Платформы» над основным окном (SPEC-v3 §7.6): сколько шагов сделано, что дальше, одна ссылка на шаг и
 * «Скрыть до завтра» (W15-H4; запоминается в браузере, вернуть — в мастере). Только администратору (`admin` — полный) и
 * только пока есть несделанный шаг, который может сделать он сам (SETUP-BANNER-1). На телефоне — одна строка. Что и когда
 * показывать, решает каркас (`useSetupBanner`); место у баннера одно — над содержимым.
 */
export function SetupBanner({ view }: { view: SetupSnapshot }) {
  const { t } = useTranslation("modules");
  const { message } = App.useApp();
  const { me } = useAuth();
  const { mobile } = useViewport();
  const { count, next, company, bank } = view;
  if (next === null) return null;
  const short = mobile ? "Short" : "";

  return (
    <section
      className={mobile ? "pf-setup-banner pf-setup-banner--compact" : "pf-setup-banner"}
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
          onClick={() => {
            hideBanner(me.id);
            void message.info(t("admin.setup.banner.hidden"));
          }}
        >
          {t(`admin.setup.banner.hide${short}`)}
        </Button>
      </div>
    </section>
  );
}
