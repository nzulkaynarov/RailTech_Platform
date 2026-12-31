"""SEC-ERP-1: the names a stored template may see keep up with the system letter and with the code that sends it.

A new name in a system template or in a context has to be listed (or named here as not a letter name), otherwise a
stored template of that letter would render a hole.
"""

import ast
import re
from pathlib import Path

import pytest

from notifications.emails import _COMMON_LETTER_NAMES, _LETTER_NAMES, _LETTER_ROWS

BACKEND = Path(__file__).resolve().parents[2]

#: Letter -> the functions that build its context.
SENDERS = {
    "document_link_sent": [
        ("crm/services/document_letters.py", "deliver_document_letter"),
        ("crm/services/document_letters.py", "_facts"),
    ],
    "generated_document": [("crm/tasks.py", "send_document_email")],
    "new_rfq_seller": [
        ("notifications/signals.py", "notify_new_rfq_by_email"),
        ("notifications/signals.py", "notify_client_manager"),
    ],
    "partner_card_published": [
        ("portal/services/partner_decision_mail.py", "notify_decision"),
        ("portal/services/partner_decision_mail.py", "notify_decisions"),
        ("portal/services/partner_decision_mail.py", "batch_context"),
    ],
    "partner_card_returned": [
        ("portal/services/partner_decision_mail.py", "notify_decision"),
        ("portal/services/partner_decision_mail.py", "notify_decisions"),
        ("portal/services/partner_decision_mail.py", "batch_context"),
    ],
    "partner_document_sent": [("portal/services/partner_letters.py", "send_letter")],
    "payment_received": [("crm/services/deal_emails.py", "email_payment_received")],
    "portal_notice": [("portal/services/notices.py", "email_context")],
    "price_request": [("supply/services/price_requests.py", "_dispatch")],
    "quote_accepted_contact": [("crm/services/public_page.py", "_send_accepted_next_step_email")],
    "quote_sent": [("crm/tasks.py", "send_quote_email")],
    "supplier_order": [("supply/services/orders.py", "send_order")],
}
#: Dictionary keys in those functions that are not names of a letter context.
NOT_CONTEXT: dict[str, set[str]] = {
    # the task's own result
    "document_link_sent": {"id", "status", "to"},
    "generated_document": {"document_id", "status", "to"},
    "quote_sent": {"quote_id", "reason", "status", "to"},
    # parameters of the bell event
    "new_rfq_seller": {"company", "deal_id"},
    # one function writes both decisions: these belong to the «returned» letter
    "partner_card_published": {"reason", "issues", "label", "comment"},
}

_WORDS = {"if", "elif", "else", "for", "in", "not", "and", "or", "as", "with", "True", "False", "None", "forloop"}


def listed(key: str) -> set[str]:
    return set(_COMMON_LETTER_NAMES | _LETTER_NAMES[key] | set(_LETTER_ROWS.get(key, {})))


def template_names(key: str) -> set[str]:
    """Head names of the variables the system templates of the letter read."""
    names: set[str] = set()
    local: set[str] = set()
    for path in (BACKEND / "templates" / "emails").glob(f"{key}*"):
        if path.stem not in (key, f"{key}_subject"):
            continue
        for variable, tag in re.findall(r"{{(.*?)}}|{%(.*?)%}", path.read_text(), flags=re.S):
            expression = re.sub(r"\"[^\"]*\"|'[^']*'|\|\s*\w+(:\S+)?", " ", variable or tag).strip()
            if tag:
                head, _, expression = expression.partition(" ")
                if head not in ("if", "elif", "for", "with", "firstof", "blocktranslate"):
                    continue
                local.update(re.findall(r"\bas\s+(\w+)", expression))
                if head == "for":
                    loop, _, expression = expression.partition(" in ")
                    local.update(re.findall(r"\w+", loop))
                if head in ("with", "blocktranslate"):
                    local.update(re.findall(r"(\w+)=", expression))
                    expression = " ".join(re.findall(r"=([\w.]+)", expression))
            names.update(re.findall(r"(?<![\w.])([A-Za-z_]\w*)", expression))
    return names - local - _WORDS


def context_keys(path: str, function: str) -> set[str]:
    """String keys of the dictionaries and `context[...]` assignments inside the function."""
    tree = ast.parse((BACKEND / path).read_text())
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == function]
    assert nodes, f"{path}: no function {function}"
    keys: set[str] = set()
    for node in ast.walk(nodes[0]):
        if isinstance(node, ast.Dict):
            keys.update(k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str))
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                keys.add(node.slice.value)
    return keys


def test_every_listed_letter_has_its_sender_here():
    assert set(SENDERS) == set(_LETTER_NAMES)


@pytest.mark.parametrize("key", sorted(_LETTER_NAMES))
def test_system_template_reads_only_listed_names(key):
    assert template_names(key) - listed(key) == set()


@pytest.mark.parametrize("key", sorted(_LETTER_NAMES))
def test_sender_passes_only_listed_names(key):
    passed = set().union(*(context_keys(path, function) for path, function in SENDERS[key]))
    rows = set().union(*_LETTER_ROWS.get(key, {}).values()) if key in _LETTER_ROWS else set()

    assert passed - listed(key) - rows - NOT_CONTEXT.get(key, set()) == set()
