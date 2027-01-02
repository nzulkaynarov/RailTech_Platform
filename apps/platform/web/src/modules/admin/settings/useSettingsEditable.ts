import { canEdit, canEditSystem } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { ruleResources } from "../../../app/gateRules";
import { settingByKey } from "../settingsRegistry";

/** Можно ли менять страницу Настроек: полный доступ к разделу каталога, которым она открыта (`company.settings` или `admin`; для `admin.system` — вместе с `admin`, как на сервере). */
export function useSettingsEditable(key: string): boolean {
  const { me } = useAuth();
  const access = settingByKey(key)?.access;
  // Страница с правилом «любой из» (TEMPLATE-DOOR-1): правит тот, у кого есть полный доступ хотя бы к одному из разделов
  if (access && "anyOf" in access && key === "templates") {
    return access.anyOf.some((resource) => canEdit(me, resource));
  }
  if (access && ruleResources(access).includes("admin.system")) return canEditSystem(me);
  const resource = access && "resource" in access ? access.resource : "admin";
  return canEdit(me, resource);
}
