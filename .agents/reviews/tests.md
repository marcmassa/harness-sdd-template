---
name: tests
use_when: Always worth a pass; essential when the feature's value is in edge cases or failure handling.
---
- For each requirement pick the behaviour most likely to regress, break it in the code, and run the tests. A surviving mutation is a finding: name the mutation and the tests that should have failed.
- Tests that cannot fail: assertions on what the test itself set up, mocks returning the expected value, broad `any` matches, caught exceptions that pass.
- Failure paths: timeouts, unavailable dependencies, partial writes, retries, duplicates, out-of-order events, concurrency. Are they exercised or only the happy path?
- Determinism: time, randomness, ordering and shared state under the test's control; run the suite twice and in a different order.
- The requirement-to-test map names tests that exist and that test what it says.
