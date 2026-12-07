"""Pure offline provider and bounded answer contract; no tools or external I/O."""

import json
import threading


MAX_MESSAGE_BYTES = 64 * 1024
MAX_EXCERPT_BYTES = 8 * 1024
SCRIPT_SCENARIOS = ("answer", "fail", "invalid", "slow")
SCRIPT_DELAY_SECONDS = 2
SCRIPTED_ANSWER = "Scripted provider completed this turn. No model inference was performed."


class ProviderError(Exception):
    """A scripted failure. Diagnostics must never enter audit records."""


class CapabilityUnavailable(ProviderError):
    """A configured endpoint cannot provide a required adapter capability."""


class InvalidReply(Exception):
    """Untrusted reply failed the worker contract."""


def encode_request(value):
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_MESSAGE_BYTES:
        raise ValueError("Request exceeds the 64 KiB envelope limit.")
    return encoded


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidReply()
        result[key] = value
    return result


def _invalid_number(value):
    raise InvalidReply()


def validate_answer(raw, request_id, allowed_refs):
    """Validate bytes before accepting any provider-controlled state."""
    if not isinstance(raw, bytes) or len(raw) > MAX_MESSAGE_BYTES:
        raise InvalidReply()
    try:
        reply = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=_invalid_number)
        if not isinstance(reply, dict) or set(reply) != {"v", "request_id", "op", "text", "refs"}:
            raise InvalidReply()
        if type(reply["v"]) is not int or reply["v"] != 1:
            raise InvalidReply()
        if reply["request_id"] != request_id or reply["op"] != "answer":
            raise InvalidReply()
        if not isinstance(reply["text"], str) or not reply["text"].strip():
            raise InvalidReply()
        reply["text"].encode("utf-8", errors="strict")
        refs = reply["refs"]
        if (not isinstance(refs, list) or any(type(ref) is not str for ref in refs)
                or len(set(refs)) != len(refs) or not set(refs).issubset(allowed_refs)):
            raise InvalidReply()
        return reply
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise InvalidReply() from None


class ScriptedProvider:
    """Fixed owner-selected fixtures. Input text cannot select code or behavior."""

    def __init__(self, scenario="answer"):
        if scenario not in SCRIPT_SCENARIOS:
            raise ValueError("Unknown scripted scenario.")
        self.scenario = scenario

    def complete(self, payload, *, cancel=None, on_chunk=None):
        request = json.loads(payload)
        if self.scenario == "slow":
            chunks = ("Scripted provider ", "completed this turn. ", "No model inference ", "was performed.")
            for chunk in chunks:
                if (cancel or threading.Event()).wait(SCRIPT_DELAY_SECONDS / len(chunks)):
                    raise ProviderError("Synthetic provider cancelled")
                if on_chunk is not None:
                    on_chunk(chunk)
        if self.scenario == "fail":
            raise ProviderError("Synthetic provider failure")
        reply = {"v": 1, "request_id": request["request_id"], "op": "answer",
                 "text": SCRIPTED_ANSWER, "refs": []}
        if self.scenario == "invalid":
            reply["executable"] = "/untrusted/proposed-command"
        return json.dumps(reply).encode("utf-8")
