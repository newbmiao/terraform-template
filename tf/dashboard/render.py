"""Generate the offline Terraform inventory without calling providers or changing state."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from catalogue import discover, state_path
from network_view import network_view, segment
from output_view import project

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEST = ROOT / "tmp" / "dashboard" / "index.html"


def label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w .():/-]{1,150}", value):
        return ""
    if re.search(
        r"[\da-fA-F]{8}-[\da-fA-F]{4}-|\d+\.\d+\.\d+\.\d+|://|/subscriptions/",
        value,
        re.IGNORECASE,
    ):
        return ""
    return value


def category(t):
    if t.startswith(
        (
            "terraform_",
            "random_",
            "time_",
            "null_",
            "local_",
            "tls_",
            "azapi_resource_action",
            "azapi_update_resource",
            "external_",
        )
    ):
        return 2
    if re.search(
        "assignment|_member|_owner|permission|_grant|access_policy|_association|_attachment|_binding|_link$",
        t,
    ):
        return 1
    return 0


def projection_version(fields):
    """Invalidate old display data when filtering code or its settings change."""
    version = hashlib.sha256(json.dumps(fields, sort_keys=True).encode())
    for source in sorted(HERE.glob("*.py")):
        version.update(source.read_bytes())
    return version.hexdigest()


def inventory(path, fields, last):
    f = state_path(ROOT, path)
    if not f:
        return None
    stat = f.stat()
    # Reuse only the filtered record already in the private page. Atomic
    # replacements and same-size edits both invalidate the file identity.
    stamp = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    if last and not last.get("stale") and last.get("stamp") == stamp:
        return last
    state = json.loads(f.read_bytes())
    if state.get("version") != 4:
        return None
    describe = network_view(state)
    rows = []
    for r in state["resources"]:
        if r["mode"] != "managed":
            continue
        t = r["type"]
        module = re.sub(r'\[(?:"(?:[^"\\]|\\.)*"|\d+)\]', "[*]", r.get("module", ""))
        if not re.fullmatch(r"[\w.*\[\]-]*", module):
            module = ""
        block = ".".join(filter(None, [module, t, r["name"]]))
        kind = category(t)
        display_name = (
            kind == 0
            and t.startswith(("azurerm_", "azapi_resource", "azuread_"))
            and not re.search("secret|password|credential|private_key", t)
        )
        for i in r["instances"]:
            if i.get("deposed"):
                continue
            a = i.get("attributes") or {}
            sensitive = {
                part.get("value")
                for attr_path in i.get("sensitive_attributes", [])
                for part in attr_path[:1]
                if part.get("type") == "get_attr"
            }

            def get(k, sensitive=sensitive, a=a):
                return "" if k in sensitive else label(a.get(k))

            name = ""
            if display_name:
                name = get("name") or get("display_name")
            if t == "azurerm_role_assignment":
                name = get("role_definition_name")
            typ = ""
            if t == "azapi_resource" and "type" not in sensitive:
                typ = label(str(a.get("type", "")).split("@", 1)[0])
            info = describe(t, a, sensitive)
            rg = (
                get("resource_group_name")
                or info.get("subnetRG")
                or (
                    segment(a.get("id"), "resourceGroups")
                    if t == "azapi_resource" and "id" not in sensitive
                    else ""
                )
            )
            # Distinguish module and for_each instances without exporting raw keys.
            if "index_key" in i or module != r.get("module", ""):
                identity = json.dumps(
                    [r.get("module"), t, r["name"], i.get("index_key")]
                )
                info["instance"] = hashlib.sha256(identity.encode()).hexdigest()[:24]
            if info.get("nsg") and label(i.get("index_key")):
                info["address"] = block + "[" + json.dumps(i["index_key"]) + "]"
            rows.append(
                [
                    kind,
                    typ or t,
                    name,
                    rg,
                    get("location") or info.get("region", ""),
                    block,
                    i.get("status") == "tainted",
                    info,
                ]
            )
    # Project fields locally before rendering the offline page.
    outputs = []
    for name, meta in state.get("outputs", {}).items():
        typ = meta.get("type", "unknown")
        if isinstance(typ, list):
            typ = typ[0]
        if typ not in (
            "string",
            "number",
            "bool",
            "object",
            "map",
            "tuple",
            "list",
            "set",
        ):
            typ = "unknown"
        outputs.append(
            [
                name,
                typ,
                meta.get("sensitive", False) is not False,
                project(name, meta, fields),
            ]
        )
    return {
        "stamp": stamp,
        "outputs": outputs,
        "time": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
        "rows": rows,
    }


def prior_snapshot(version):
    if not DEST.is_file() or DEST.is_symlink():
        return {}
    try:
        raw = DEST.read_text(encoding="utf-8")
        marker = '<script id="inventory" type="application/json">'
        if marker not in raw or f'data-projection="{version}"' not in raw:
            return {}
        data = json.loads(raw.split(marker, 1)[1].split("</script>", 1)[0])
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def build():
    prefix, units = discover(ROOT)
    if not units:
        raise SystemExit("No workspaces discovered. Existing snapshot retained.")
    settings = ROOT / "tf/customize/dashboard-outputs.json"
    fields = json.loads(settings.read_text()) if settings.is_file() else {}
    version = projection_version(fields)
    previous = prior_snapshot(version)
    data = {}
    for unit in units:
        if not re.fullmatch(
            r"[a-zA-Z0-9_][a-zA-Z0-9_-]*(?::[a-zA-Z0-9_][a-zA-Z0-9_-]*)?", unit
        ):
            raise ValueError("Unsupported workspace identifier")
        name, _, env = unit.partition(":")
        path = ("infra/" if env else "base/") + name
        folder = path + "/config/" + env if env else path
        stack = previous.get(path)
        last = stack.get(env or "base") if isinstance(stack, dict) else None
        if not isinstance(last, dict) or not all(
            isinstance(last.get(key), list) for key in ("rows", "outputs")
        ):
            last = None
        try:
            record = inventory(folder, fields, last)
        except (ValueError, KeyError, OSError, TypeError, AttributeError, IndexError):
            record = None
        if record is None and last:
            record = dict(last, stale=True)
            print("Using last snapshot", unit)
        data.setdefault(path, {})[env or "base"] = record
        if record is None:
            print("Unavailable", unit)

    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    payload = (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    html = (
        (HERE / "index.html")
        .read_text(encoding="utf-8")
        .replace("PROJECTION_HERE", version)
        .replace("STAMP_HERE", ts)
        .replace("PREFIX_HERE", prefix)
        .replace("DATA_HERE", payload)
    )
    with tempfile.NamedTemporaryFile(
        "w", dir=DEST.parent, encoding="utf-8", delete=False
    ) as stream:
        stream.write(html)
    os.replace(stream.name, DEST)
    print(
        "Workspaces",
        sum(map(len, data.values())),
        "managed",
        sum(len(e["rows"]) for s in data.values() for e in s.values() if e),
    )
    print(DEST, flush=True)


def main():
    parser = argparse.ArgumentParser(
        prog="tf dashboard",
        description="Build a private dashboard from local Terraform state and open it in your default browser.",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Regenerate the local HTML without opening a browser.",
    )
    args = parser.parse_args()
    if DEST.parent.resolve() != DEST.parent:
        parser.error(
            "Dashboard directory must be inside the checkout and cannot be a symlink."
        )
    # Serialize readers before taking a snapshot so an older, slower refresh
    # cannot overwrite a newer one after concurrent applies.
    DEST.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (DEST.parent / ".render.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        build()
    if args.no_open:
        return

    # Background refreshes never need browser discovery.
    import webbrowser

    if not webbrowser.open(DEST.as_uri()):
        print("Could not open a browser. Open the file above manually.")


if __name__ == "__main__":
    main()
