"""Модели «Что может человек» (ДОСТ-1): схемы `Capability*` и `EmployeeCapabilities` контракта.

Только чтение: ответ показывает сегодняшние права, ничего не выдаёт. Тексты — на трёх языках
(как в каталоге), язык выбирает экран.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas import RoleRef
from app.schemas_eds_documents import EdsMoney
from app.schemas_profile import DeputyPeriod
from app.schemas_zones import ZoneText

CapabilityLevel = Literal["none", "view", "work", "decide"]
ActionLevel = Literal["view", "work", "decide"]
ZoneRole = Literal["responsible", "deputy", "curator"]
WarningCode = Literal["only_decider", "nobody_decides"]


class CapabilityText(BaseModel):
    ru: str
    uz: str
    en: str


class CapabilityPerson(BaseModel):
    id: str
    name: str
    initials: str = Field(max_length=3)
    position: str | None = None
    avatar_url: str | None = None
    #: only when true: a holder whose record has no name; the screen words it
    nameless: bool | None = None


class CapabilityHolders(BaseModel):
    """Кто может это сделать (ACCESS-HINT): активные сотрудники с разделом на уровне.

    `known=false` — список не прочитался (это не «никого нет»).
    """

    known: bool
    items: list[CapabilityPerson]
    #: only when true (the route drops `None`)
    unnamed_holders: bool | None = None


class CapabilityAction(BaseModel):
    key: str
    text: CapabilityText
    on: bool
    # Условия BFF «раздел:уровень» (через «|» — любое из): по ним «Нет доступа» называет возможность
    gates: list[str]


class CapabilityLevelActions(BaseModel):
    level: ActionLevel
    actions: list[CapabilityAction]


class CapabilityFlag(BaseModel):
    """Отметка-ограничение в строке (например, «Каталог: свои карточки»): включена — права человека
    в этой строке сужены; выставляется на его странице вместе с уровнем строки."""

    field: Literal["catalog_own_only"]
    name: CapabilityText
    on: bool


class CapabilityRow(BaseModel):
    key: str
    group: str
    name: CapabilityText
    level: CapabilityLevel
    # «Не всё»: часть действий этого и нижних уровней выключена
    partial: bool
    levels: list[CapabilityLevelActions]
    # Роли, из которых строка получена (у каждой роли в отдельности строка не «нет»)
    from_roles: list[RoleRef]
    # Кто ещё держит строку на этом же уровне или выше (карточка человека); не более пяти
    others: list[CapabilityPerson] = []
    others_total: int = Field(default=0, ge=0)
    # Только карточка человека: строку можно выставить на его странице; самый высокий уровень,
    # который может выдать читающий (по его матрице; владелец платформы — любой).
    editable: bool | None = None
    max_level: CapabilityLevel | None = None
    # Отметки-ограничения строки; есть только в карточке человека
    flags: list[CapabilityFlag] | None = None


class CapabilityGroup(BaseModel):
    key: str
    step: CapabilityText
    name: CapabilityText
    rows: list[CapabilityRow]


class CapabilitySummary(BaseModel):
    """Итог словами из текстов каталога (без модели): пусто — значит, сказать нечего."""

    does: CapabilityText | None = None
    decides: CapabilityText | None = None
    lacks: CapabilityText | None = None


class CapabilityZone(BaseModel):
    id: str
    code: str
    name: ZoneText
    role: ZoneRole
    valid_to: str | None = None


class CapabilityAuthority(BaseModel):
    id: str
    kinds: list[str]
    limit: EdsMoney | None = None
    basis: Literal["charter", "order", "power_of_attorney"]
    basis_number: str | None = None
    valid_to: str | None = None


class CapabilityWarning(BaseModel):
    code: WarningCode
    capability: str | None = None
    person: CapabilityPerson | None = None
    has_deputy: bool | None = None


class EmployeeCapabilities(BaseModel):
    employee: CapabilityPerson
    roles: list[RoleRef]
    summary: CapabilitySummary
    groups: list[CapabilityGroup]
    # Подпись и зоны читают те, у кого есть на то раздел; «нет данных» — не то же, что «нет подписи»
    signing_known: bool
    signing: list[CapabilityAuthority]
    zones_known: bool
    zones: list[CapabilityZone]
    deputy: DeputyPeriod | None = None
    warnings: list[CapabilityWarning]
    free_for_all: CapabilityText
    # «Нет доступа»: кто выдаёт («Сотрудники и возможности: работать»); нет поля — не известно
    grantors: list[CapabilityPerson] | None = None
    # Версия личной строки прав человека: её присылает запись (`PUT`); 0 — строки ещё нет (права
    # выведены из ролей, первая запись заведёт её); вывести нечего — нет поля
    version: int | None = Field(default=None, ge=0)
    # Строки нет и лениво завести нельзя: `admin` — права администратора, `erp_roles` — выбраны роли
    # ERP; права меняют набором ролей (редактора нет, экран объясняет)
    access_refusal: Literal["admin", "erp_roles"] | None = None
    # Версия 0: что первое сохранение добавит сверх прежних прав (одна строка на экране)
    access_adds: (
        list[Literal["files_upload", "people_read", "documents_read", "kb_read"]] | None
    ) = None


class MatrixCell(BaseModel):
    level: CapabilityLevel
    partial: bool


class MatrixCapability(BaseModel):
    key: str
    name: CapabilityText
    levels: list[ActionLevel]


class MatrixGroup(BaseModel):
    key: str
    step: CapabilityText
    name: CapabilityText
    capabilities: list[MatrixCapability]


class MatrixEmployee(BaseModel):
    person: CapabilityPerson
    roles: list[RoleRef]
    cells: dict[str, MatrixCell]
    signing: list[CapabilityAuthority]
    zones: list[CapabilityZone]
    deputy: DeputyPeriod | None = None


class CapabilityMatrix(BaseModel):
    groups: list[MatrixGroup]
    employees: list[MatrixEmployee]
    signing_known: bool
    zones_known: bool
    warnings: list[CapabilityWarning]
    free_for_all: CapabilityText


class EmployeeCapabilitiesChange(BaseModel):
    """Правка уровней строк каталога одному человеку (предпросмотр)."""

    model_config = ConfigDict(extra="forbid")

    levels: dict[str, CapabilityLevel] = Field(default_factory=dict)
    flags: dict[str, bool] = Field(default_factory=dict)


class EmployeeCapabilitiesUpdate(EmployeeCapabilitiesChange):
    """Запись правки: версия личной строки, которую прочитал клиент. 0 — строки ещё нет
    (карточка отдала матрицу из ролей человека): первая запись заводит её (ACCESS-PERSON-ROW)."""

    version: int = Field(ge=0)


class CapabilityEffect(BaseModel):
    """Строка, которую не правили, но она изменилась вместе с правленой."""

    key: str
    before: CapabilityLevel
    after: CapabilityLevel
    partial_before: bool
    partial_after: bool


class CapabilityChangePreview(BaseModel):
    reached: dict[str, CapabilityLevel]
    together: list[CapabilityEffect]
    # Правка что-то повышает: запись потребует свежий второй фактор
    raises: bool
    # Новые предупреждения, которых до правки не было
    warnings: list[CapabilityWarning]
