# terraform-template

Starter for **base** (shared) + **infra** (per-team) Terraform with separate state per stack. Sample teams `teama` / `teamb` — rename dirs and run `./tf.sh conf -g` after you fork.

Platform facts reach teams through **checked-in config**, not `terraform_remote_state`. Sample `.tf` is placeholder until you wire your cloud; secrets stay in gitignored `.env`.

```
base/<scope>/     shared stack (e.g. platform, permissions)
infra/<team>/     team .tf + config/<env>/ (*.auto.tfvars, backend.hcl)
tf.sh             wrapper entrypoint
tf/               policies, linters, install helpers
```

## Commands

```bash
./tf.sh conf
./tf.sh b platform init
./tf.sh i teama staging plan -refresh=false
./tf.sh b platform -ioj          # JSON outputs
./tf.sh install
./tf.sh -i                       # menu (needs fzf)
```

| Pattern | Meaning |
|---------|---------|
| `b <scope> <cmd>` | `base/` stack |
| `i <team> <env> <cmd>` | `infra/` stack + env tfvars |
| `-io` / `-ioj` | output / JSON output |

Wrapper refreshes backend config, guards mutations, optional saved-plan review, Conftest on `*/policies/*.rego`, and hooks for TFLint/OPA/tfpolicy (pre-commit) and Checkov (pre-push). Tooling lives under `tf/` — run `./tf.sh install` or see **<https://leanpub.com/terraform-on-azure>** for full setup.

Optional [HashiCorp Terraform Agent Skills](https://github.com/hashicorp/agent-skills/tree/main/plugins/terraform/skills) for assistants (`terraform-policy`, `terraform-test`, `refactor-module`, etc.) — not required for the default scaffold.
