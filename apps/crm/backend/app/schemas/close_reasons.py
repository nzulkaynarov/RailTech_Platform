"""DTO причин закрытия: значение справочника ERP для форм и подпись по коду (DM-CLOSE-REASONS-1)."""

from pydantic import BaseModel

from app.domain.close_reasons import CloseReason


class LocalizedName(BaseModel):
    ru: str
    uz: str
    en: str


class CloseReasonOption(BaseModel):
    """Значение для выбора: код хранится в записи, подпись берётся на языке интерфейса."""

    code: str
    name: LocalizedName
    requires_comment: bool = False


def name_of(reason: CloseReason) -> LocalizedName:
    return LocalizedName(ru=reason.name_ru, uz=reason.name_uz, en=reason.name_en)


def option_of(reason: CloseReason) -> CloseReasonOption:
    return CloseReasonOption(
        code=reason.code, name=name_of(reason), requires_comment=reason.requires_comment
    )
