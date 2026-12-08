---
name: security
use_when: The change handles authentication, authorisation, secrets, tenants, uploads, parsing of untrusted input or anything reachable from outside.
---
- Every entry point: who may call it, and is that checked before the request is read or acted on? Try each one with no credential, an expired one, one of another tenant and one without the permission.
- Isolation: follow every read and write to storage and find the one that forgets the tenant or owner.
- Untrusted input: sizes, depth, counts and formats are bounded before memory is spent. Send the largest, deepest and most malformed input the interface accepts.
- Secrets: never in responses, logs, events, error details or debug output; compared in constant time; stored as digests.
- Tokens and signatures: algorithm fixed, issuer, audience, expiry and not-before all checked; unknown key identifiers refused.
- Failures say the same thing whatever was wrong with a credential, and never say what exists for someone who may not see it.
- Prove each finding with a request or a test that shows the wrong outcome.
