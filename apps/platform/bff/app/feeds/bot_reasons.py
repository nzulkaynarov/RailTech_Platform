"""Why the bot decided so, in words, for the queue rows.

CRM stores an escalation note as `dialog: <code>` (`app/domain/dialog_policy.py`). The codes and
texts are the same as in the SPA dictionaries (`web/src/shared/i18n/*/dictionary.json`,
`bot.reason`), and `tests/test_bot_reasons.py` compares them. Any other note (a person's note, the
qualifier's sentence) is left alone.
"""

from app.feeds.lang import tr

_PREFIX = "dialog:"

# code: (ru, uz, en)
BOT_REASONS: dict[str, tuple[str, str, str]] = {
    "human_requested": (
        "клиент просит человека",
        "mijoz xodim bilan gaplaşmoqçi",
        "the client asks for a person",
    ),
    "stop_word": ("в сообщении стоп-слово", "xabarda stop-söz bor", "the message has a stop word"),
    "document_match": (
        "найден нужный документ",
        "kerakli hujjat topildi",
        "the requested document was found",
    ),
    "document_lookup_erp": (
        "документ ищется по данным клиента",
        "hujjat mijoz maʼlumotlari böyiça qidirilmoqda",
        "looking the document up by the client's data",
    ),
    "document_not_found": (
        "нужного документа нет",
        "kerakli hujjat yöq",
        "the requested document is missing",
    ),
    "documents_ambiguous": (
        "подходит несколько документов",
        "bir neçta hujjat mos keladi",
        "several documents match",
    ),
    "ack": (
        "клиент ответил коротким подтверждением",
        "mijoz qisqa tasdiq bilan javob berdi",
        "the client sent a short confirmation",
    ),
    "kb_unavailable": (
        "поиск по базе знаний не ответил",
        "bilimlar bazasi qidiruvi javob bermadi",
        "knowledge base search did not respond",
    ),
    "customer_service": (
        "обращение действующего клиента",
        "amaldagi mijozning murojaati",
        "a request from an existing client",
    ),
    "smalltalk": ("разговор без вопроса", "savolsiz suhbat", "a chat without a question"),
    "kb": (
        "ответ нашёлся в базе знаний",
        "javob bilimlar bazasidan topildi",
        "the answer was found in the knowledge base",
    ),
    "agent_unavailable": (
        "бот не смог ответить",
        "bot javob bera olmadi",
        "the bot could not reply",
    ),
    "low_score": (
        "в базе знаний нет уверенного ответа",
        "bilimlar bazasida işonçli javob yöq",
        "the knowledge base has no confident answer",
    ),
    "owner_mode": (
        "диалог ведёт не бот",
        "suhbatni bot yuritmayapti",
        "the bot does not lead this conversation",
    ),
    "not_the_clients_request": (
        "заявка не найдена у этого клиента",
        "sörov bu mijozda topilmadi",
        "the request was not found for this client",
    ),
    "other": ("другая причина", "boşqa sabab", "another reason"),
}


# The policy's reason of a turn the bot answered. It is not why the lead was handed over (the
# trigger codes of the escalation say that), so a queue row does not show it.
ANSWERED_TURN = frozenset(
    {
        "ack",
        "customer_service",
        "document_lookup_erp",
        "document_match",
        "documents_ambiguous",
        "kb",
        "smalltalk",
    }
)


def bot_reason(note: str | None) -> str | None:
    """Why a hand-over note says the lead is here: `dialog: <code>` as words, any other note as is.

    `None` for an answered turn; an unknown code is a neutral phrase.
    """
    if note is None or not note.startswith(_PREFIX):
        return note
    code = note.removeprefix(_PREFIX).strip()
    if code.startswith("best_score="):
        code = "low_score"
    elif code.startswith("owner_mode="):
        code = "owner_mode"
    if code in ANSWERED_TURN:
        return None
    return tr(*BOT_REASONS.get(code, BOT_REASONS["other"]))
