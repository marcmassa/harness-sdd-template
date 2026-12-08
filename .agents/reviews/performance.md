---
name: performance
use_when: The change is on a hot path, handles large inputs, or adds queries, loops over collections or network calls.
---
- Work per request or per item: queries or calls inside loops, repeated parsing, whole collections loaded to use a few elements.
- Memory: what grows with the size of the input, and is it bounded? Measure with the largest input the limits allow.
- Blocking work on a path that must stay responsive; unbounded concurrency or queues.
- Measure before claiming: give the input, the command and the numbers.
