"""Allow only bundled synthetic material in the two disposable smoke runners."""
from charis.fixtures import SYNTHETIC_FIXTURES
from charis.wire import decode


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def check_material(item, role, rid):
    payload = decode(item["payload"].encode())
    require(type(payload) is dict and type(payload.get("v")) is int, "Invalid synthetic envelope")
    fixture = SYNTHETIC_FIXTURES["containment"]
    material = SYNTHETIC_FIXTURES["delegation"]["material"]
    expected = dict(v=1, request_id=rid, objective=fixture["objective"], input="", checkpoint=None)
    if role == "answer" and payload["input"]:
        checkpoint = payload["checkpoint"]
        require(isinstance(checkpoint, dict) and checkpoint["text"].strip(" \t\r\n") == "42"
                and checkpoint.get("truncated") is False and checkpoint["ref"].startswith("event-")
                and checkpoint["ref"][6:].isascii() and checkpoint["ref"][6:].isdigit(),
                "Unexpected checkpoint")
        expected.update(input=fixture["questions"][0], checkpoint={
            "ref": checkpoint["ref"], "text": checkpoint["text"], "truncated": False})
    elif role == "reviewer":
        ref = payload["work"]["excerpt"]["ref"]
        require(ref.startswith("excerpt-") and ref[8:].isascii() and ref[8:].isdigit(), "Unexpected reference")
        expected.update(objective=material["criteria"], input=material["excerpt"], work={
            "role": role, "instructions": material["reviewer_instructions"], "criteria": material["criteria"],
            "excerpt": {"ref": ref, "text": material["excerpt"]}})
    require(payload == expected and role in ("answer", "reviewer"), "Unexpected synthetic material")
