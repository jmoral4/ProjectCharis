"""Host-owned placements and capabilities. No addresses or secrets enter IPC."""

import os
import re
import time

from .local_provider import LocalProvider
from .provider import ProviderError, ScriptedProvider
from .relay_protocol import STALE_SECONDS, WORK_ROLES
from .errors import StoreError
from .relay_files import read_config
from .wire import ProtocolError, decode
from .fixtures import SYNTHETIC_FIXTURES
from .containment import private_use_allowed, containment_status


class PlacementUnavailable(StoreError):
    pass


class UnsupportedRole(StoreError):
    pass


class ProviderRegistry:
    def __init__(self, state_dir):
        device_label = "This PC" if os.name == "nt" else "This Mac"
        self.entries = {
            key: {"provider": key, "label": label, "model": "scripted-v1", "device": "local",
                  "device_label": device_label, "capacity": 1, "ready": True, "loaded": True,
                  "streaming": True, "cancellation": "cooperative", "tools": False,
                  "context_tokens": None, "roles": list(WORK_ROLES), "synthetic_only": False, "reason": None}
            for key, label in (("scripted", "Scripted A"), ("scripted-b", "Scripted B"))
        }
        self.local = None
        self.relay_seen = {}
        self.last_inventory = None
        path = state_dir / "providers.json"
        try:
            raw = read_config(path)
        except FileNotFoundError:
            return
        try:
            config = decode(raw)
            if type(config) is not dict or set(config) - {"endpoint", "model", "api_key"} or not {"endpoint", "model"} <= set(config):
                raise ValueError()
            if type(config["model"]) is not str or not re.fullmatch(r"[^\x00-\x1f\x7f]{1,256}", config["model"]):
                raise ValueError()
            if type(config["endpoint"]) is not str:
                raise ValueError()
            self.local = LocalProvider(config["endpoint"], config.get("api_key"))
        except (ValueError, TypeError, ProtocolError):
            raise StoreError("Invalid private providers.json configuration. A bearer key requires HTTPS.") from None
        self.entries["local-openai"] = {
            "provider": "local-openai", "label": "Local inference", "model": config["model"],
            "device": "local", "device_label": device_label, "capacity": 1, "ready": False,
            "loaded": None, "streaming": True, "cancellation": "connection_only", "tools": False,
            "context_tokens": None, "roles": list(WORK_ROLES), "synthetic_only": True, "reason": "inventory_pending",
        }

    def refresh(self):
        if self.local is None:
            return None
        model = self.entries["local-openai"]["model"]
        try:
            if model not in self.local.inventory():
                return None, "model_unavailable"
        except (ProviderError, OSError):
            return None, "endpoint_unavailable"
        try:
            loaded = self.local.resident_model(model) is not None
        except (ProviderError, OSError):
            return None, "residency_unknown"
        return loaded, None if loaded else "model_not_loaded"

    def apply_inventory(self, result, *, retry_streaming=False):
        if result is not None:
            loaded, reason = result
            self.entries["local-openai"].update(ready=loaded is True, loaded=loaded, reason=reason)
            if retry_streaming and loaded is True:
                self.entries["local-openai"]["streaming"] = True
            elif not self.entries["local-openai"]["streaming"]:
                self.entries["local-openai"].update(ready=False, reason="streaming_unsupported")
            self.last_inventory = time.monotonic()

    def inventory(self):
        result = []
        for key, entry in self.entries.items():
            row = dict(entry)
            row["synthetic_only"] = not private_use_allowed(key)
            row["containment"] = containment_status(key)
            if key == "local-openai" and self.last_inventory is not None and time.monotonic() - self.last_inventory > 30:
                row.update(ready=False, loaded=None, reason="inventory_stale")
            if (key.startswith("relay:") and row["reason"] in (None, "model_unavailable")
                    and (key not in self.relay_seen or time.monotonic() - self.relay_seen[key] > STALE_SECONDS)):
                row.update(ready=False, loaded=None, roles=[], reason="inventory_stale")
            result.append(row)
        return result

    def resolve(self, provider, model, device, mode, *, role, require_ready=False, private_check=None):
        entry = next((row for row in self.inventory() if row["provider"] == provider), None)
        if entry is None or entry["model"] != model or device != entry["device"]:
            raise StoreError("Selected model or device is unavailable.")
        if not private_use_allowed(provider) and mode != "synthetic":
            if mode != "regular" or private_check is None or provider != "relay:" + device:
                raise StoreError("Model inference is restricted to bundled demo chats until containment is verified.")
            private_check()
        if not entry.get("roles") or (require_ready and not entry["ready"]):
            raise PlacementUnavailable("Selected provider is unavailable; refresh inventory before retrying.")
        if role not in entry["roles"]:
            raise UnsupportedRole(f"Selected placement does not support the {role} role.")
        return entry

    def complete(self, provider, model, script, payload, cancel, on_chunk):
        if provider == "local-openai" and self.local is not None:
            return self.local.complete(payload, model=model, cancel=cancel, on_chunk=on_chunk)
        if provider in ("scripted", "scripted-b"):
            return ScriptedProvider(script).complete(payload, cancel=cancel, on_chunk=on_chunk)
        raise ProviderError("No configured local adapter for this provider")

    def preflight(self, provider, model, payload):
        if provider == "local-openai":
            LocalProvider.completion_request(payload, model)

    def cancel(self, provider, request_id):
        if provider == "local-openai" and self.local is not None:
            self.local.cancel(request_id)
