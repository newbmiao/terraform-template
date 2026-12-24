# Terraform starter

Shared stacks live in `base/<scope>/`. Team environments live in `infra/<team>/config/<env>/`. Replace the examples before connecting a real backend.

## Quick start

Install [TFGo](https://github.com/newbmiao/tfgo) on PATH so your shell and Git hooks can run `tfgo`. Install Terraform using the version in `.terraform-version`. Run these commands from the checkout root.

```sh
tfgo root                              # confirm the selected project
tfgo conf                              # show Terraform version and workspaces
tfgo                                   # open the menu (defaults to plan)
tfgo b platform validate
tfgo i teama staging plan -refresh=false
tfgo logs teama -d 7
tfgo dashboard --offline
tfgo ops list
tfgo ops tools status
```

Install the Git hooks with `pre-commit install --hook-type pre-commit --hook-type pre-push`. If Git runs from an editor, make sure its PATH also includes `tfgo`.

## Customize

- Set the default stack, environment order and logging in [config.yaml](tf/customize/config.yaml).
- Add scripts under `scripts/<group>/` and run `tfgo ops <group> <command>`. Configure extra routes and Python interpreters by creating `tf/customize/ops.yaml` when needed.
- After editing YAML, run `pre-commit run tfgo --all-files` to validate the configuration.

Keep credentials, state, saved plans and dashboard exports private. A saved plan does not prove that an apply succeeded.
