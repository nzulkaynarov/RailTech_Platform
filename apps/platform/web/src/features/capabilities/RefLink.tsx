import type { ButtonProps } from "antd";
import { useContext, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canSee } from "../../app/access";
import { AuthContext } from "../../app/auth/useAuth";
import { LinkButton } from "../../shared/ui/LinkButton";
import { AskAdminLink } from "./AskAdminLink";
import { holdersSentence, isUnnamedOnly, useHolders } from "./holders";

/** The section behind a request or project address, as the route guard of that screen checks it. */
function resourceOf(path: string): "eds.projects" | "erp.calc" | null {
  if (path.startsWith("/eds/projects/")) return "eds.projects";
  return path.startsWith("/erp/calc/") ? "erp.calc" : null;
}

function useMayOpen(path: string) {
  // outside the sign-in gate (a component on its own) there is no viewer to judge: the link stays
  const me = useContext(AuthContext)?.me;
  const resource = resourceOf(path);
  return { resource, allowed: resource === null || me === undefined || canSee(me, { resource }) };
}

/** A number of a request or a project: a link only for those who can open the card (WAY-OUT: no dead link). */
export function RefLink({
  path,
  children,
  className = "pf-focusable",
  fallback = children,
}: {
  path: string;
  children: ReactNode;
  className?: string;
  /** What those who cannot open the card read instead: a «Open …» text would promise what they cannot do */
  fallback?: ReactNode;
}) {
  return useMayOpen(path).allowed ? (
    <Link className={className} to={path}>
      {children}
    </Link>
  ) : (
    <span>{fallback}</span>
  );
}

/** Who can open the card, for those who cannot; nothing for those who can. */
export function RefWho({ path }: { path: string }) {
  const { t } = useTranslation("capabilities");
  const { resource, allowed } = useMayOpen(path);
  const holders = useHolders(resource ?? undefined, "read", !allowed);
  const sentence = allowed ? null : holdersSentence(t, holders.data);
  return sentence === null ? null : (
    <span data-testid="ref-who">
      {sentence}
      {isUnnamedOnly(holders.data) ? <AskAdminLink /> : null}
    </span>
  );
}

/** «Открыть …» as a button; for those who cannot open the card — who can. */
export function RefButton({
  path,
  children,
  ...button
}: Omit<ButtonProps, "href"> & { path: string }) {
  const { allowed } = useMayOpen(path);
  return allowed ? (
    <LinkButton size="small" {...button} to={path}>
      {children}
    </LinkButton>
  ) : (
    <RefWho path={path} />
  );
}
