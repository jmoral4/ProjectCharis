# Windows creation and interruption evidence

## Assessment before implementation

Base a1b2dfc. SEC-002, SEC-003, SEC-005 and RES-003 cover authority
inherited at process creation, unexpected executable images and replies
after cancellation. A late sample can miss a transient handle or library.
Use synthetic prompts only, a pinned archive and a disposable profile.
Keep inspection outside the deployed package. Bind observations to the
specific parent and child, bound event counts, memory reads and deadlines,
and fail closed on missing controls, ambiguous events or process reuse.
Keep handles, addresses, environment values and output out of reports.

Run interruption tests without a debugger or extra job handle. Interrupt
only the verified attempt during real output, require rejection, check
process exit against one five-second deadline and look for remaining
descendants. Exercise normal inference separately. Use Windows debug
events for a separate creation-time run, check an unconfined marker and
sentinels and exercise short-lived DLL load and unload. Reject partial
traces and wrong identities. Close event files and test pipes, release
the profile and staging on exit. Use Windows x64 only. These tests cannot
authorize a release or replace independent review.

For W01–W04, a token substitution, stale process or append-only grant
could invalidate a denial. Compare the effective thread SID and capabilities
with the live process, bracket probes with liveness checks, and test separate
write and append opens with successful controls and no data mutation.
