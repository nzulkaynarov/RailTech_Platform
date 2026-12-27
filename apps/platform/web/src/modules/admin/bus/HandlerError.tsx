import { useTranslation } from "react-i18next";

import { TechnicalDetails } from "../integrations/HealthParts";
import { handlerErrorText, subscriberName } from "./format";

/**
 * The failure in words; the raw handler text (for the administrator and support) is one click away. The same
 * block in the journal panels and in the subscribers list; `prefix` goes before the words («2 in a row · »).
 */
export function HandlerError({
  raw,
  receiver,
  since,
  prefix = "",
  className,
}: {
  raw: string;
  receiver: string;
  since: string;
  prefix?: string;
  className?: string;
}) {
  const { t } = useTranslation("bus");
  const name = subscriberName(t, receiver);
  return (
    <div>
      <div className={className}>
        {prefix}
        {handlerErrorText(t, raw)}
      </div>
      <TechnicalDetails
        lines={[raw]}
        context={{ services: name, state: handlerErrorText(t, raw), since }}
      />
    </div>
  );
}
