"""Read the local menu catalogue or discover standalone wrapper workspaces."""

import re
import runpy


def discover(root):
    # Use the same discovery logic as the menu without rewriting tracked config.
    generator = root / "tf/customize/tf-gen-wrapper-groups.py"
    if generator.is_file():
        config = runpy.run_path(str(generator))
        base = [config["BASE_DEFAULT_UNIT"], *config["base_stacks"]()]
        infra = sorted(
            (unit for unit, _ in config["infra_units"]()), key=config["unit_sort_key"]
        )
        return "tf", base + infra
    menu = root / "tf/customize/tf-config.auto.sh"
    if menu.is_file():
        base, infra = re.findall(r'TF_WRAPPER_ALL_UNITS="([^"]*)"', menu.read_text())
        return "tf", (base + " " + infra).split()
    base = [
        f.parent.name
        for f in sorted((root / "base").glob("*/backend.hcl"))
        if f.parent.name != "modules"
    ]
    infra = [
        f.parents[2].name + ":" + f.parent.name
        for f in sorted((root / "infra").glob("*/config/*/backend.hcl"))
        if f.parents[2].name != "modules"
    ]
    return "./tf.sh", base + infra


def state_path(root, folder):
    config = root / folder / "backend.hcl"
    if not config.is_file():
        return None
    target = re.search(r'(?m)^\s*path\s*=\s*"([^"]+)"', config.read_text())
    if not target:
        return None
    f = (root.joinpath(*config.relative_to(root).parts[:2]) / target[1]).resolve()
    if f not in [
        root / folder / "terraform.tfstate",
        root / ".tfstate" / folder / "terraform.tfstate",
    ]:
        return None
    return f if f.is_file() else None
