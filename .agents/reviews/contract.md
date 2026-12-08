---
name: contract
use_when: The change touches a published interface: an HTTP or RPC API, an event, a file format, a CLI, a database schema others read.
---
- Compare what the code answers with what the contract declares: every status, header, field name, type, nullability and enumeration value. Call each operation and validate the real answer against the contract.
- Compatibility: is anything a consumer relies on removed, renamed, narrowed or made required? Additions that old consumers must tolerate are fine; say which they are.
- Errors are part of the contract: codes are stable, bodies have the declared shape, nothing internal leaks.
- Versioning and defaults: what does a consumer written yesterday see today?
- Examples and documentation of the contract still validate against it.
