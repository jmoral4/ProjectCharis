# Windows production observations

## Assessment before implementation

At a3f34bf, SEC-002, SEC-003 and RES-003 cover the packaged child,
its environment and resource limits. A launcher can drop a filter or
attach a different job while inference still succeeds. Use only synthetic
requests and a disposable marker. Check the control, launcher and verified
engine directly. Never persist environment values, pointers or handles.
Treat remote lengths, addresses and handle inventories as untrusted.
Bound reads and counts, reject partial and ambiguous observations and
close query handles before awaiting inference. Duplicating the job briefly
affects last-close semantics, so do not use this run to qualify launcher
death. Retain observer cancellation, deadlines and profile cleanup.

Exercise malformed and extra environment entries and altered limits,
then compare two real attempts on Windows x64 with the pinned deployment.
Unsupported layouts or missing controls must produce no passing report.
This observer is outside the package and cannot grant private access.

For W01–W04, use an owner-only disposable directory, a synthetic SQLite
database made with Core's Windows helper and two unsealed write controls.
Request access without writing. Duplicate only the verified engine token
for impersonation on the sampling thread. Revert before any cleanup and
abort on failed reversion. Require owner success, specific access denial,
an allowed staged read under impersonation and a final binding rehash.
These are equivalent-enforcement probes pending independent verification.
