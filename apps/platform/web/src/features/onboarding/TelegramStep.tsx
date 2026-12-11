import { Alert, Button, QRCode, Skeleton } from "antd";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { AuthLayout } from "../../app/auth/AuthLayout";
import { useGetProfile, useSendTestNotification } from "../../shared/api/generated/platform-bff";
import { ApiError } from "../../shared/api/errors";
import { useFormat } from "../../shared/lib/useFormat";
import { profileErrorText } from "../profile/errors";
import { useTelegramBinding } from "../profile/useTelegramBinding";

import "./telegram-step.css";

const CHECK_LIMIT_MS = 10_000;

/**
 * Шаг «Привяжите Telegram» первого входа: билет выпускается сразу, поэтому «Открыть бота» — настоящая ссылка, а QR
 * (только на широком экране) даёт то же с телефона. После «Start» в боте шаг сам просит CRM прислать пробное сообщение:
 * «сообщение доставлено» говорим только по её успешному ответу, иначе — «Telegram привязан». Шаг не закрывается сам:
 * дальше — «Продолжить». Пропуск ничего не блокирует.
 */
export function TelegramStep({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation("help");
  const { t: tProfile } = useTranslation("profile");
  const format = useFormat();
  const profile = useGetProfile();
  const linked = profile.data?.telegram.linked ?? false;
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const test = useSendTestNotification({
    mutation: {
      onSuccess: () => {
        setCheckedAt(new Date());
      },
    },
  });
  const binding = useTelegramBinding({ linked });
  // Проверочное сообщение — один раз, как только привязка есть (в том числе сделанная в другом месте), и не дольше
  // CHECK_LIMIT_MS: дальше «Telegram привязан» без слов о доставке.
  const sent = useRef(false);
  const [timedOut, setTimedOut] = useState(false);
  useEffect(() => {
    if (!linked || sent.current) return;
    sent.current = true;
    test.mutate();
    const timer = window.setTimeout(() => {
      setTimedOut(true);
    }, CHECK_LIMIT_MS);
    return () => {
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- один раз на привязку
  }, [linked]);
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    binding.issue();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- один билет при открытии шага
  }, []);

  const { ticket, expired, create } = binding;
  const error = create.isError ? profileErrorText(tProfile, "telegram", create.error) : null;
  // Бот не подключён в CRM: человеку нечего делать — приложение открывается сразу.
  const notConfigured = create.error instanceof ApiError && create.error.code === "NOT_CONFIGURED";
  useEffect(() => {
    if (notConfigured) onDone();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- закрыть один раз
  }, [notConfigured]);
  const checking = !checkedAt && !test.isError && !timedOut;

  let body;
  if (linked) {
    body = (
      <>
        {checking ? (
          <div className="pf-tg-wait" role="status">
            <span className="pf-tg-spin" aria-hidden="true" />
            {t("telegramStep.checking")}
          </div>
        ) : (
          <Alert
            type="success"
            showIcon
            role="status"
            message={
              checkedAt
                ? t("telegramStep.verified", { time: format.date(checkedAt, "time") })
                : t("telegramStep.linked")
            }
          />
        )}
        <Button type="primary" block onClick={onDone}>
          {t("telegramStep.next")}
        </Button>
      </>
    );
  } else {
    body = (
      <>
        {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
        {expired ? (
          <>
            <Alert type="info" showIcon message={tProfile("telegram.expired")} />
            <Button block loading={create.isPending} onClick={binding.issue}>
              {tProfile("telegram.again")}
            </Button>
          </>
        ) : !ticket && create.isError ? (
          <Button block loading={create.isPending} onClick={binding.issue}>
            {tProfile("telegram.again")}
          </Button>
        ) : ticket ? (
          <>
            <Button
              type="primary"
              block
              href={ticket.url}
              target="_blank"
              rel="noopener noreferrer"
            >
              {t("telegramStep.open")}
            </Button>
            <div className="pf-tg-qr">
              <div role="img" aria-label={t("telegramStep.qrLabel")}>
                <div aria-hidden="true">
                  <QRCode type="svg" value={ticket.url} size={104} bordered={false} />
                </div>
              </div>
              <span>{t("telegramStep.qr")}</span>
            </div>
            <div className="pf-tg-wait" role="status">
              <span className="pf-tg-spin" aria-hidden="true" />
              {t("telegramStep.waiting")}
            </div>
          </>
        ) : create.isPending ? (
          <div role="status" aria-label={t("telegramStep.waiting")}>
            <Skeleton.Button active block />
          </div>
        ) : null}
        <div className="pf-tg-later">
          <Button type="link" onClick={onDone}>
            {t("telegramStep.skip")}
          </Button>
          <span className="pf-hint">{t("telegramStep.later")}</span>
        </div>
      </>
    );
  }

  return (
    <AuthLayout title={t("telegramStep.title")} lead={t("telegramStep.lead")}>
      <div className="pf-tg-step">{body}</div>
    </AuthLayout>
  );
}
