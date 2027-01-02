"""SEND-TRUE-2: состояние письма на объекте — словарь `MailState` / `MailRefusalReason` (`portal.services.letter_state`)."""

from portal.services import letter_state
from rest_framework import serializers


class LetterMailSerializer(serializers.Serializer):
    state = serializers.ChoiceField(
        choices=[letter_state.QUEUED, letter_state.SENT, letter_state.FAILED],
        help_text="queued — поставлено в отправку; sent — почтовый сервер принял (не «доставлено»); failed — не дошло",
    )
    reason = serializers.ChoiceField(choices=list(letter_state.REASONS), allow_null=True, help_text="Только при failed")
    queued_on = serializers.DateField(allow_null=True, help_text="День последней отправки этого письма")
