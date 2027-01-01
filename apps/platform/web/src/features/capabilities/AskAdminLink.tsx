import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { WriteToAdminModal } from "../tickets/WriteToAdminModal";

/**
 * Дверь к подсказке, в которой назвать некого (WHO-CAN-TRUE-1): то же окно обращения, что в «Помощи» и на «Нет доступа», с темой
 * «доступ». Окно монтируется при первом нажатии: подсказка бывает и там, где сессии ещё нет.
 */
export function AskAdminLink() {
  const { t } = useTranslation("capabilities");
  const [writing, setWriting] = useState(false);
  return (
    <>
      {" "}
      <Button
        type="link"
        size="small"
        className="pf-inline-link"
        onClick={() => {
          setWriting(true);
        }}
      >
        {t("denied.write")}
      </Button>
      {writing ? (
        <WriteToAdminModal
          open
          defaultSubject="access"
          onClose={() => {
            setWriting(false);
          }}
        />
      ) : null}
    </>
  );
}
