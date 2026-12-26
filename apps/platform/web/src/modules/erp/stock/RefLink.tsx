import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { holdersSentence, useHolders } from "../../../features/capabilities/holders";
import { LinkButton } from "../../../shared/ui/LinkButton";

/** The section behind a request or project address, as the route guard of that screen checks it. */
function resourceOf(path: string): "eds.projects" | "erp.calc" | null {
  if (path.startsWith("/eds/projects/")) return "eds.projects";
  return path.startsWith("/erp/calc/") ? "erp.calc" : null;
}

function useMayOpen(path: string) {
  const { me } = useAuth();
  const resource = resourceOf(path);
  return { resource, allowed: resource === null || canSee(me, { resource }) };
}

/** A number of a request or a project: a link only for those who can open the card (WAY-OUT: no dead link). */
export function RefLink({ path, children }: { path: string; children: ReactNode }) {
  return useMayOpen(path).allowed ? (
    <Link className="pf-focusable" to={path}>
      {children}
    </Link>
  ) : (
    <span>{children}</span>
  );
}

/** «Открыть …» as a button; for those who cannot open the card — who can. */
export function RefButton({ path, children }: { path: string; children: ReactNode }) {
  const { t } = useTranslation("capabilities");
  const { resource, allowed } = useMayOpen(path);
  const holders = useHolders(resource ?? undefined, "read", !allowed);
  if (allowed) {
    return (
      <LinkButton size="small" to={path}>
        {children}
      </LinkButton>
    );
  }
  const sentence = holdersSentence(t, holders.data);
  return sentence === null ? null : <span data-testid="ref-who">{sentence}</span>;
}
