"""promptfoo provider: evaluation calls go through the CRM gateway client with a call passport.

The gateway refuses a call without a passport (ADR-0035): built-in `openai:` providers do not fit.
The passport is built by the product code (`app.integrations.ai_scope`), function `test`.
"""

import json
import os
from typing import Any

import httpx
from rt_ai.passport import Author, RecordRef

from app.integrations.ai_scope import ai_scope
from app.integrations.litellm import GatewayError, LlmGateway

MAX_TOKENS = 1024
TIMEOUT_S = 120.0
_CALLER = "promptfoo"
#: Tests replace the network only.
TRANSPORT: httpx.AsyncBaseTransport | None = None


def _messages(prompt: str) -> list[dict[str, Any]]:
    """promptfoo passes a chat prompt as a JSON array of messages and a plain prompt as text."""
    try:
        parsed = json.loads(prompt)
    except ValueError:
        parsed = None
    if isinstance(parsed, list) and all(isinstance(m, dict) and "role" in m for m in parsed):
        return parsed
    return [{"role": "user", "content": prompt}]


async def call_api(
    prompt: str, options: dict[str, Any], context: dict[str, Any] | None = None
) -> dict[str, Any]:
    alias = options["config"]["alias"]
    base_url = os.environ.get("PROMPTFOO_LITELLM_URL", "http://localhost:4000")
    client = LlmGateway(
        base_url.rstrip("/").removesuffix("/v1"),
        os.environ["LITELLM_API_KEY"],
        TIMEOUT_S,
        transport=TRANSPORT,
    )
    try:
        with ai_scope(
            author=Author("system_rule", rule=_CALLER), record=RecordRef("check", _CALLER)
        ):
            reply = await client.chat(
                alias,
                _messages(prompt),
                purpose="test",
                max_tokens=MAX_TOKENS,
                step=_CALLER,
            )
    except GatewayError as exc:
        return {"error": exc.message}
    finally:
        await client.close()
    usage = reply.usage
    out: dict[str, Any] = {
        "output": reply.text,
        "tokenUsage": {
            "prompt": usage.input_tokens,
            "completion": usage.output_tokens,
            "total": usage.input_tokens + usage.output_tokens,
        },
    }
    if usage.cost_usd is not None:
        out["cost"] = float(usage.cost_usd)
    return out
