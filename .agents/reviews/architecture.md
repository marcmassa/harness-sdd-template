---
name: architecture
use_when: The change adds modules or dependencies, moves responsibilities, or the design names layering rules.
---
- Dependency direction: list what each new or changed module depends on and compare with the rules in `DESIGN.md` and the feature's design. Check the resolved dependency graph, not only the manifests.
- Each rule the design states is defended by a check or test that fails when it is broken; break one and see.
- Responsibilities: business rules outside the layer that owns them, adapters that know each other, types of one boundary leaking across another.
- Ports and seams: can each be re-implemented from its interface and its tests alone?
- What the design declared and the code does not do, and what the code does that the design never said.
