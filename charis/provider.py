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


class OutputLimitExceeded(ProviderError):
    """A bounded model completion stopped at its output limit, not a final answer."""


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


def validate_answer(raw, request_id, allowed_refs, *, allow_delegate=False, review_status=None):
    """Validate bytes before accepting any provider-controlled state."""
    if not isinstance(raw, bytes) or len(raw) > MAX_MESSAGE_BYTES:
        raise InvalidReply()
    try:
        reply = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=_invalid_number)
        if not isinstance(reply, dict):
            raise InvalidReply()
        delegated = allow_delegate and reply.get("op") == "delegate"
        keys = {"v", "request_id", "op", "refs"} | ({"role", "criteria"} if delegated else {"text"})
        if review_status is not None and not delegated:
            keys.add("review_status")
        if set(reply) != keys or type(reply["v"]) is not int or reply["v"] != 1:
            raise InvalidReply()
        if reply["request_id"] != request_id or reply["op"] != ("delegate" if delegated else "answer"):
            raise InvalidReply()
        text = reply.get("criteria") if delegated else reply.get("text")
        if not isinstance(text, str) or not text.strip():
            raise InvalidReply()
        size = len(text.encode("utf-8", errors="strict"))
        if delegated and (reply["role"] != "reviewer" or size > MAX_EXCERPT_BYTES):
            raise InvalidReply()
        if review_status is not None and not delegated and reply["review_status"] != review_status:
            raise InvalidReply()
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
        work = request.get("work")
        if work and self.scenario in ("answer", "slow"):
            review = work.get("review_result")
            if work["role"] == "main" and work.get("can_delegate"):
                reply = {"v": 1, "request_id": request["request_id"], "op": "delegate", "role": "reviewer",
                         "criteria": work["criteria"], "refs": [work["excerpt"]["ref"]]}
            elif work["role"] == "reviewer":
                reply.update(text="Simulated reviewer: the cache returns expired values. Check expiry before returning cached data.", refs=[work["excerpt"]["ref"]])
            elif review:
                reply.update(text="Simulated main: review " + review["status"] + ". " + review["text"],
                             refs=[review["ref"]], review_status=review["status"])
        if self.scenario == "invalid":
            reply["executable"] = "/untrusted/proposed-command"
        return json.dumps(reply).encode("utf-8")
