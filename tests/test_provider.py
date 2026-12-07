import json
import unittest

from charis.provider import InvalidReply, MAX_MESSAGE_BYTES, encode_request, validate_answer


class ContractTests(unittest.TestCase):
    def reply(self, **changes):
        value = {"v": 1, "request_id": "r1", "op": "answer", "text": "Synthetic answer", "refs": []}
        value.update(changes)
        return json.dumps(value).encode()

    def test_valid_scoped_references(self):
        result = validate_answer(self.reply(refs=["event-2"]), "r1", {"event-2"})
        self.assertEqual(result["refs"], ["event-2"])

    def test_rejects_hostile_malformed_and_cross_request_responses(self):
        invalid = [
            self.reply(v=True), self.reply(v=1.0), self.reply(v=2),
            self.reply(request_id="another-request"), self.reply(request_id=1),
            self.reply(op="delegate"), self.reply(op="configure", permissions={"shell": True}),
            self.reply(op="propose_progress"), self.reply(op="propose_memory"),
            self.reply(environment={"PATH": "/hostile"}), self.reply(executable="/hostile"),
            self.reply(text={"instruction": "run"}), self.reply(text=""), self.reply(text="\ud800"),
            self.reply(refs="event-2"), self.reply(refs=[{}]), self.reply(refs=["other-task"]),
            self.reply(refs=["event-2", "event-2"]), self.reply(refs=[True]),
            self.reply(text=float("nan")), self.reply(text=float("inf")),
            self.reply().replace(b'"v": 1', b'"v": 1, "v": 1'),
            self.reply().replace(b'"v": 1', b'"v": 999999999999999999999999999999'),
            b"\xff", b"[]", b"null", b"{}", b"[" * 2000 + b"]" * 2000,
            self.reply() + b" {}", self.reply().decode(),
        ]
        for index, raw in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(InvalidReply):
                validate_answer(raw, "r1", {"event-2"})

    def test_response_byte_boundary(self):
        raw = self.reply(text="x")
        raw = self.reply(text="x" * (MAX_MESSAGE_BYTES - len(raw) + 1))
        self.assertEqual(len(raw), MAX_MESSAGE_BYTES)
        validate_answer(raw, "r1", set())
        with self.assertRaises(InvalidReply):
            validate_answer(raw + b" ", "r1", set())

    def test_request_byte_boundary(self):
        value = {"text": ""}
        overhead = len(encode_request(value))
        value["text"] = "x" * (MAX_MESSAGE_BYTES - overhead)
        self.assertEqual(len(encode_request(value)), MAX_MESSAGE_BYTES)
        value["text"] += "x"
        with self.assertRaises(ValueError):
            encode_request(value)
