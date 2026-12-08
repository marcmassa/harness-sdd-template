# antigravity adapter

Google Antigravity reads most of the framework natively; the adapter renders one file.

## Native contract (read 2026-12-08 in antigravity.google/docs: rules, skills, hooks)

| Harness element | Antigravity mechanism | Action |
|---|---|---|
| Entry instructions | `AGENTS.md` at the repository root is loaded as an always-on rule | Never rendered |
| Skills | `.agents/skills/<name>/SKILL.md` | Read natively |
| Commands | Workflows are being replaced by skills and their workspace path could not be confirmed | Not emitted; ask the agent to follow `.agents/commands/<name>.md` |
| Checks on edit | `.agents/hooks.json`, event `PostToolUse` | **Rendered**: runs `on-edit` after `write_file`, `edit_file` and `run_command` |
| Permissions | No project file-permission map | Documentation only |

## Limits to know

- The hook only reports. Findings go to standard error and stay pending: the next
  `./.agents/bootstrap.sh on-edit --changed`, which `/implement` asks for, shows them again
  until they are fixed, so nothing is lost if the IDE does not show a hook's output.
- The documentation does not say which directory a hook runs in. The command is relative to
  the repository root; if the workspace is opened elsewhere, the hook does nothing and the
  instruction in `/implement` still applies.
- Keep `AGENTS.md` under 24,000 bytes: larger rule files are cut by the IDE.
- Not exercised against a running Antigravity by the framework's tests; they cover the
  rendered file and the command it calls.
