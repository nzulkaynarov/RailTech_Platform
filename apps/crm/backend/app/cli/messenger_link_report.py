"""Read-only report: main contacts of handed-over companies with no Telegram of their own.

    python -m app messenger-link-report

Prints two numbers (how many such contacts, and how many of them have no e-mail). No names and no
addresses, and there is no write mode: ERP is told contact by contact, on the first request of an
acceptance code.
"""

import argparse
import sys

from app.container import get_container
from app.services.client_republish import messenger_link_report


async def run(args: argparse.Namespace) -> int:
    del args
    container = get_container()
    try:
        report = await messenger_link_report(container.session_factory)
    finally:
        await container.aclose()
    sys.stdout.write(f"contacts: {report.contacts}; without e-mail: {report.without_email}\n")
    return 0
