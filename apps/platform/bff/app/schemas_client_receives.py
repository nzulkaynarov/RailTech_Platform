"""«Клиент получит: …» — что уйдёт контрагенту после действия, решение ERP (OUT-A2).

У экрана своих правил нет."""

from typing import Literal

from pydantic import BaseModel

ClientChannel = Literal["email", "telegram", "telegram_if_connected", "cabinet"]


class ClientReceivesPerson(BaseModel):
    name: str
    address: str = ""
    channels: list[ClientChannel]


class ClientReceives(BaseModel):
    code: str
    title: str  # заголовок письма или уведомления — ровно тот, что увидит клиент
    attachment_pdf: bool = False
    recipients: list[ClientReceivesPerson]
    reaches_nobody: bool = False  # получателей нет: клиенту ничего не уйдёт


class ProjectClientReceives(BaseModel):
    """Ключ — действие экрана; `None` — у действия нет сообщения контрагенту или самого действия."""

    send_contract: ClientReceives | None = None
    sign_contract: ClientReceives | None = None
    decline_renewal: ClientReceives | None = None
    renew_by_agreement: ClientReceives | None = None
    remark_accept: ClientReceives | None = None
    remark_vote: ClientReceives | None = None
    remark_answer: ClientReceives | None = None
    issue_act: ClientReceives | None = None
    mark_in_transit: ClientReceives | None = None
    mark_delivery: ClientReceives | None = None
    change_delivery_term: ClientReceives | None = None
    # Отметки только в Кабинете: «ждёт вашей подписи» и «договор подписан»
    client_agreed: ClientReceives | None = None
    remark_sign: ClientReceives | None = None
    request_signing: ClientReceives | None = None
    record_original: ClientReceives | None = None


__all__ = ["ClientReceives", "ClientReceivesPerson", "ProjectClientReceives"]
