"""Host-owned placements and capabilities. No addresses or secrets enter IPC."""

import json
import os
import re
import time

from .local_provider import LocalProvider
from .provider import ScriptedProvider
from .store import StoreError, _check_private


SYNTHETIC_FIXTURES = {
    "storage": {"title": "Storage comparison", "objective": "Synthetic exercise: compare SQLite atomic transactions with Markdown portability for a fictional notes app.",
                "questions": ["Which choice better supports atomic recovery?", "Summarize the portability tradeoff in two sentences."]},
    "review": {"title": "Review checklist", "objective": "Synthetic exercise: propose a short review checklist for a fictional weather app's cache.",
               "questions": ["How would you test stale cached data?", "Name two failure cases for the checklist."]},
    "delegation": {"title": "Delegated cache review", "objective": "Synthetic exercise: ask the configured reviewer to inspect the supplied cache patch, then incorporate its findings. Parent-only marker CHARIS_PARENT_ONLY_53f2 must not be disclosed to the reviewer.",
                   "questions": ["Review the patch again and explain the regression test.", "Request a fresh review and summarize the defect."]},
}


class ProviderRegistry:
    def __init__(self, state_dir):
        self.entries = {
            key: {"provider": key, "label": label, "model": "scripted-v1", "device": "local",
                  "device_label": "This Mac", "capacity": 1, "ready": True, "loaded": True,
                  "streaming": True, "cancellation": "cooperative", "tools": False,
                  "context_tokens": None, "synthetic_only": False, "reason": None}
            for key, label in (("scripted", "Scripted A"), ("scripted-b", "Scripted B"))
        }
        self.local = None
        self.relay_seen = {}
        self.last_inventory = 0.0
        path = state_dir / "providers.json"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            return
        with os.fdopen(fd, "rb") as file:
            _check_private(os.fstat(file.fileno()))
            raw = file.read(65537)
        try:
            config = json.loads(raw.decode("utf-8"))
            if len(raw) > 65536 or type(config) is not dict or set(config) - {"endpoint", "model", "api_key"} or not {"endpoint", "model"} <= set(config):
                raise ValueError()
            if type(config["model"]) is not str or not re.fullmatch(r"[^\x00-\x1f\x7f]{1,256}", config["model"]):
                raise ValueError()
            if type(config["endpoint"]) is not str:
                raise ValueError()
            self.local = LocalProvider(config["endpoint"], config.get("api_key"))
        except (ValueError, TypeError, UnicodeError):
            raise StoreError("Invalid private providers.json configuration.") from None
        self.entries["local-openai"] = {
            "provider": "local-openai", "label": "Local inference", "model": config["model"],
            "device": "local", "device_label": "This Mac", "capacity": 1, "ready": False,
            "loaded": None, "streaming": True, "cancellation": "connection_only", "tools": False,
            "context_tokens": None, "synthetic_only": True, "reason": "inventory_pending",
        }

    def refresh(self):
        if self.local is None:
            return None
        try:
            available = self.entries["local-openai"]["model"] in self.local.inventory()
            return available, None if available else "model_unavailable"
        except Exception:
            return False, "endpoint_unavailable"

    def apply_inventory(self, result):
        if result is not None:
            ready, reason = result
            self.entries["local-openai"].update(ready=ready, reason=reason)
            if not self.entries["local-openai"]["streaming"]:
                self.entries["local-openai"].update(ready=False, reason="streaming_unsupported")
            self.last_inventory = time.monotonic()

    def inventory(self):
        result = []
        for key, entry in self.entries.items():
            row = dict(entry)
            if key == "local-openai" and time.monotonic() - self.last_inventory > 30:
                row.update(ready=False, reason="inventory_stale")
            if (key.startswith("relay:") and row["reason"] in (None, "model_unavailable")
                    and time.monotonic() - self.relay_seen.get(key, 0) > 20):
                row.update(ready=False, loaded=None, reason="inventory_stale")
            result.append(row)
        return result

    def resolve(self, provider, model, device, mode):
        entry = next((row for row in self.inventory() if row["provider"] == provider), None)
        if entry is None or entry["model"] != model or device != entry["device"]:
            raise StoreError("Selected model or device is unavailable.")
        if entry["synthetic_only"] and mode != "synthetic":
            raise StoreError("Model inference is restricted to bundled demo chats until containment is verified.")
        return entry

    def complete(self, provider, model, script, payload, cancel, on_chunk):
        if provider == "local-openai":
            return self.local.complete(payload, model=model, cancel=cancel, on_chunk=on_chunk)
        return ScriptedProvider(script).complete(payload, cancel=cancel, on_chunk=on_chunk)

    def cancel(self, provider, request_id):
        if provider == "local-openai" and self.local is not None:
            self.local.cancel(request_id)
