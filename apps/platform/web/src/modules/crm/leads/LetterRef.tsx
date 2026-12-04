import { useTranslation } from "react-i18next";

import type { LeadLetter } from "../../../shared/api/generated/model";
import { LinkButton } from "../../../shared/ui/LinkButton";

/** Письмо, из которого заведён лид: тема и «Открыть письмо» вместо копии текста (тело — только в карточке письма). */
export function LetterRef({ letter }: { letter: LeadLetter }) {
  const { t } = useTranslation("leads");
  return (
    <span className="pf-letter-ref">
      {letter.subject}
      {" · "}
      <LinkButton
        type="link"
        size="small"
        style={{ padding: 0 }}
        to={`/eds/mail/${String(letter.id)}`}
      >
        {t("card.openLetter")}
      </LinkButton>
    </span>
  );
}
