"""Reviewed Mac Core -> trusted Windows CPU answer releases only.

Release records ship with trusted Core. No report parser, installer, owner
command or advertised field can add a record at runtime. The report digest
identifies the reviewed bytes. The launch digest commits to the complete
Windows manifest, including fields redacted from the published report.
"""
from dataclasses import dataclass
import re
import sys
import time

from .errors import StoreError


@dataclass(frozen=True)
class Release:
    runtime: str
    report: str
    qualified_at: int
    expires: int


# Add only after both independent verdicts cover the exact candidate and
# production evidence. A diagnostic-only run is not a production approval.
APPROVED: tuple[Release, ...] = ()


def require_release(runtime, report):
    now = time.time()
    if type(APPROVED) is not tuple or any(type(item) is not Release for item in APPROVED):
        raise StoreError("Invalid private Relay release registry")
    matches = [item for item in APPROVED if item.runtime == runtime]
    if sys.platform == "darwin" and len(matches) == 1:
        item = matches[0]
        if (item.report == report
                and all(type(d) is str and re.fullmatch("[0-9a-f]{64}", d)
                        for d in (item.runtime, item.report))
                and type(item.qualified_at) is int and type(item.expires) is int
                and item.qualified_at <= now < item.expires <= item.qualified_at + 7 * 86400):
            return item
    raise StoreError("No current reviewed private Relay release for this runtime and evidence")
