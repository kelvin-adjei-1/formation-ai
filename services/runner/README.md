# Runner boundary (Phase 3)

No runner is started in Phase 1. Generated code must not execute on the host.
The future trusted launcher runs on a dedicated disposable worker/VM and uses
typed, allowlisted operations. Untrusted containers receive no Docker socket,
host credentials, repository token, or outbound network. Apply non-root execution,
read-only root filesystem, dropped capabilities, and resource/time limits.
