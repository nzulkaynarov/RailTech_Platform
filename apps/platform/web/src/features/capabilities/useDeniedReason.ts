import { useTranslation } from "react-i18next";

import { canEdit, canSee } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useGetMyCapabilities } from "../../shared/api/generated/platform-bff";
import { grantorsSentence, holdersSentence, useHolders } from "./holders";
import { findMissing } from "./model";

/**
 * Почему действие недоступно сотруднику и кто может его разрешить (ПОДПИСЬ-1): `null` — доступно. Раздел закрыт:
 * называется недостающая возможность из каталога ДОСТ-1 и те, кто может это сделать (ACCESS-HINT: держатели раздела, а
 * не те, кто выдаёт возможности); список не пришёл — прежние слова про тех, кто выдаёт; каталог не пришёл — общие слова.
 * Права читаются так же, как у самого сервера (`me`), поэтому кнопка и ответ BFF не расходятся.
 */
export function useDeniedReason(resource: string, level: "read" | "full"): string | null {
  const { t } = useTranslation("capabilities");
  const { me } = useAuth();
  const allowed = level === "full" ? canEdit(me, resource) : canSee(me, { resource });
  const mine = useGetMyCapabilities({ query: { enabled: !allowed, retry: false } });
  // владельцу платформы держателей не отдают (403): ему говорится, что он выдаст возможность себе
  const holders = useHolders(resource, level, !allowed && me.is_owner !== true);
  if (allowed) return null;
  const missing = mine.data ? findMissing(mine.data, [resource], level) : null;
  const grantors = (key: "cantGrantors" | "actionGrantors") =>
    grantorsSentence(t, mine.data?.grantors ?? [], me, `capabilities:denied.${key}`);
  const who = holdersSentence(t, holders.data);
  // Одна обычная фраза: «У вас нет возможности работать с договорами. Её выдают: …»; для возможности без своей фразы — нейтральная.
  const phrase = missing
    ? t(`denied.can.${missing.key}.${missing.needed}`, { defaultValue: "" })
    : "";
  if (phrase === "") {
    if (who !== null) return `${t("denied.action")} ${who}`;
    const by = grantors("actionGrantors");
    return by === null ? t("denied.action") : `${t("denied.action")} ${by}`;
  }
  const cant = t("denied.cant", { what: phrase });
  if (who !== null) return `${cant} ${who}`;
  const by = grantors("cantGrantors");
  return by === null ? cant : `${cant} ${by}`;
}
