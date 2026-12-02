"""Конвертер адреса `<import_id>`: любой сегмент, не являющийся UUID, превращается в нулевой UUID (такого импорта нет → 404
`import_not_found`), а не в 404 адреса. Так права проверяются раньше, чем существование: роль без права получает 403, а не
подсказку, что адрес неверен (матрица ролей, CONVENTIONS ERP §5)."""

import uuid

from django.urls.converters import UUIDConverter

NIL = uuid.UUID(int=0)


class LooseUUIDConverter(UUIDConverter):
    regex = "[^/]+"

    def to_python(self, value: str) -> uuid.UUID:
        try:
            return uuid.UUID(value)
        except ValueError:
            return NIL
