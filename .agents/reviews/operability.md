---
name: operability
use_when: The change adds a service, a background job, configuration, migrations or anything someone must run and diagnose.
---
- Start-up and shutdown: fails fast and clearly on bad configuration; stops without losing accepted work.
- When a dependency is down: what the caller sees, what is retried, what is lost, and how it recovers.
- Diagnosis: can an operator tell from the outside what failed and for which request, without secrets in the output?
- Changes to stored data are reversible or staged, and old and new versions can run side by side during a deploy.
- Defaults are safe; every limit and timeout is configurable and documented.
