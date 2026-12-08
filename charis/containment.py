"""Host-owned private-use decisions. Inventory is descriptive, never authority.

No currently registered inference adapter owns a verified confined runtime.
Adding one requires a launcher which rechecks its evidence before every dispatch;
neither a Relay report nor an edited inventory flag can grant private access.
"""


def private_use_allowed(provider):
    return provider in ("scripted", "scripted-b")


def containment_status(provider):
    return "not_applicable" if private_use_allowed(provider) else "unverified"
