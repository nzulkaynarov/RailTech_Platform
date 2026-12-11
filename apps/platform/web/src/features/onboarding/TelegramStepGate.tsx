import { Skeleton } from "antd";
import { type ReactNode, useState } from "react";

import { useAuth } from "../../app/auth/useAuth";
import { useGetProfile } from "../../shared/api/generated/platform-bff";
import { TelegramStep } from "./TelegramStep";
import { closeTelegramStep, telegramStepClosed } from "./telegramStepFlag";

/**
 * Последний шаг первого входа (после пароля и второго фактора): «Привяжите Telegram». Только тому, кто ещё не видел
 * приветствие (`onboarding_done = false`) и у кого Telegram не привязан; «Пропустить» и «Продолжить» запоминаются на
 * сеанс так же, как «Пропустить» в приветствии. Не получили профиль — шаг не показываем: Telegram не условие входа.
 */
export function TelegramStepGate({ children }: { children: ReactNode }) {
  const { me } = useAuth();
  const [closed, setClosed] = useState(() => telegramStepClosed());
  const candidate = !me.onboarding_done && !closed;
  const profile = useGetProfile({ query: { enabled: candidate } });
  // Решение принимается один раз, по первому ответу: привязка посреди шага не должна его убирать.
  const [show, setShow] = useState<boolean | null>(null);
  if (show === null && profile.data) setShow(!profile.data.telegram.linked);
  if (show === null && profile.isError) setShow(false);

  if (!candidate) return <>{children}</>;
  if (show === null) {
    return (
      <div role="status" style={{ minHeight: "100dvh", display: "grid", placeItems: "center" }}>
        <Skeleton.Button active size="large" />
      </div>
    );
  }
  if (!show) return <>{children}</>;
  return (
    <TelegramStep
      onDone={() => {
        closeTelegramStep();
        setClosed(true);
      }}
    />
  );
}
