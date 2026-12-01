# AGENTS.md

## Project overview

`base/` scopes + `infra/<team>/` + `config/<env>/`. Entrypoint **`./tf.sh`** (`b` = base, `i` = infra). Cloud-neutral scaffold; state per stack/env.

## Commands

Explicit `b` / `i` args — **never** `./tf.sh -i` or menus (humans).

```bash
./tf.sh b <scope> <cmd>
./tf.sh i <team> <env> <cmd>
```

Repeatable checks → commands documented in `tf/` or stack README. No ad-hoc shell loops in chat.

## Testing instructions

After `.tf` / `.tfvars` edits on a unit:

1. `./tf.sh b <scope> fmt` or `./tf.sh i <team> <env> fmt`
2. Repeat with `validate`
3. Repeat with `plan`: scoped `-target` when the address is known and the change is isolated; full stack when shared logic or uncertain blast radius may affect other resources

If policy checks are enabled, prefer **tfpolicy** with TFE/HCP; otherwise use **Conftest + Rego**.

## Security considerations

- No `apply`, `destroy`, CLI `import`, `refresh`, state `rm`/`mv`/`push`, or `-auto-approve`.
- Never use targeted apply. User-run destroy follows the wrapper's explicit approval and target safeguards.
- No raw `terraform`, interactive `./tf.sh`, or console/API writes for TF-managed resources.
- No secret values in chat or commits.
- No commits or PRs unless the user asks.

For mutations, hand off one explicit `./tf.sh …` command; user runs it; stop.

## Code style guidelines

- Edit `.tf`, `.tfvars`, `moved {}` / `import {}` blocks; surgical diff; match the stack. CLI `import` remains user-run.
- If uncertainty changes the result, ask one focused question; do not guess.
- Use the simplest sufficient change; no speculative features, abstractions, or unrelated cleanup.
- Read-only CLI: `output`, `state list`, `state show` via `./tf.sh`.
- **base** before **infra** when both change.
- Read Terraform first; one scoped live check only if code gaps.

**Scope:** one `b` or `i` unit unless the user widens.

## Review before new infrastructure

When a user forwards a request to add infrastructure, access, networking, or secrets, treat it as a proposal—not an approved design:

1. Compare it with the relevant section of `best-practices.md`, if present.
2. Show the gaps and recommended approach; **wait** for approval.
3. Implement the approved approach by matching the nearest stack/env pattern.
4. Record the confirmed reusable pattern afterward.

Skip this review when the approach was already approved in this thread or the task is a narrow fix.

## Handoff instructions

Name stack/env and prod vs nonprod. Summarize plan; flag surprise destroys. One rollback line. One fenced apply/import/state `./tf.sh` for the user.

More detail in stack READMEs and `tf/`.
