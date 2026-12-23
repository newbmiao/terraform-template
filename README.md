# terraform-template

Starter for **base** (shared) + **infra** (per-team) Terraform with separate state per stack. Sample teams `teama` / `teamb` — rename dirs and run `./tf.sh conf -g` after you fork.

Platform facts reach teams through **checked-in config**, not `terraform_remote_state`. Sample `.tf` is placeholder until you wire your cloud; secrets stay in gitignored `.env`.

```
base/<scope>/     shared stack (e.g. platform, permissions)
infra/<team>/     team .tf + config/<env>/ (*.auto.tfvars, backend.hcl)
tf.sh             wrapper entrypoint
tf/               policies, linters, install helpers
ops.sh           operational script entrypoint
ops/              script discovery and execution
scripts/          local operational commands
```

## Commands

```bash
./tf.sh conf
./tf.sh dashboard                # open local inventory (Python 3.9+)
./tf.sh dashboard --no-open      # refresh without opening a browser
./tf.sh b platform init
./tf.sh i teama staging plan -refresh=false
./tf.sh b platform -ioj          # JSON outputs
./tf.sh install
./tf.sh lint                     # TFLint and OPA checks
./tf.sh checkov                  # Security scan (needs Docker)
./tf.sh -i                       # menu (needs fzf)
```

Successful applies refresh the local dashboard in the background. Reload the tab to see changes. Keep `tmp/dashboard/index.html` private because it contains resource details and selected output values.

| Pattern | Meaning |
|---------|---------|
| `b <scope> <cmd>` | `base/` stack |
| `i <team> <env> <cmd>` | `infra/` stack + env tfvars |
| `-io` / `-ioj` | output / JSON output |
| `lint [file ...]` | TFLint and OPA for repository-relative files, or all tracked Terraform files by default |
| `checkov [directory]` | Scan `base/` and `infra/`, or a specific directory, using `tf/.checkov.yaml` |

Wrapper refreshes backend config, guards mutations, optional saved-plan review, Conftest on `*/policies/*.rego`, and hooks for TFLint/OPA (pre-commit) and Checkov (pre-push). Tooling lives under `tf/` — run `./tf.sh install` or see **<https://leanpub.com/terraform-on-azure>** for full setup.

Optional [HashiCorp Terraform Agent Skills](https://github.com/hashicorp/agent-skills/tree/main/plugins/terraform/skills) for assistants (`terraform-policy`, `terraform-test`, `refactor-module`, etc.) — not required for the default scaffold.

## Operational scripts

Run `./ops.sh` to open the menu or `./ops.sh list` to list commands.

- `./ops.sh dns lookup app.example.com` checks A, CNAME, and the host's `_dnsauth` TXT record. It succeeds when the host has an A or CNAME record and the TXT record exists. Pass a record type, as in `./ops.sh dns lookup example.com MX`, for a single lookup.
- `./ops.sh k8s status` shows the top 20 pods by CPU in the current kubeconfig context and namespace. Add `-a` for all namespaces, `--sort-by=mem` to rank by memory, or `-n 50` to change the limit. Pass a context and optionally a namespace to override kubeconfig defaults. Add `--nodes` for node status. If metrics are unavailable, the command shows pod status.
- `./ops.sh tools status` reports whether Bash, Python 3, Terraform, fzf, and dig are available. fzf and dig are optional for the template.

Add a shell or Python script with a shebang under `scripts/<group>/`, then run `./ops.sh <group> <command>`.

Use [`ops/customize/routes.py`](ops/customize/routes.py) to register commands outside `scripts/` or select a Python interpreter for a group. Paths are relative to the repository root.
