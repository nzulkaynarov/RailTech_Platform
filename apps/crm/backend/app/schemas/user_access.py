"""DTO личной строки прав сотрудника (`PUT /api/v1/users/{id}/access`, ADR-0033)."""

from pydantic import BaseModel, Field

from app.schemas.platform_roles import AccessLevel


class PersonalAccessOut(BaseModel):
    """Матрица разделов и поля личной строки сотрудника и её версия."""

    # Раздел каталога -> `full|read`; скрытые разделы не хранятся.
    access: dict[str, AccessLevel]
    restricted_fields: list[str]
    # Растёт при каждом изменении строки; запись присылает прочитанную (иначе 409
    # `access_version_conflict`).
    version: int


class UserAccessIn(BaseModel):
    """Новая матрица сотрудника целиком (замена, не дельта: дельту считает BFF)."""

    access: dict[str, AccessLevel]
    restricted_fields: list[str] = Field(default_factory=list)
    version: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Версия личной строки, которую прочитал клиент. Строки не было (карточка отдала "
            "`derived_access` с версией 0) — 0 или без поля: запись заведёт строку из текущих "
            "ролей сотрудника. Строка уже есть, а пришло 0, — 409 `access_version_conflict`."
        ),
    )


class UserAccessOut(PersonalAccessOut):
    """Новая личная строка после записи."""

    user_id: int
    # Набор, которым строка была заполнена: ручная правка его не сбрасывает (живой связи нет).
    applied_set_id: int | None = None
    is_platform_owner: bool = False
