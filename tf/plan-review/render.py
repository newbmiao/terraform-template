#!/usr/bin/env python3
"""Render Terraform's saved-plan JSON as a local HTML review."""

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from string import Template
from tempfile import NamedTemporaryFile
from uuid import uuid4

MISSING = object()
SECRET_FIELD = re.compile(
    r"(?:^|_)(?:password|secret|token|private_key|api_key|access_key)(?:_|$)", re.I
)
ACTION_ORDER = ("Delete", "Replace", "Update", "Add")
ACTION_LABELS = {
    ("create",): "Add",
    ("update",): "Update",
    ("delete",): "Delete",
    ("delete", "create"): "Replace",
    ("create", "delete"): "Replace",
    ("read",): "Read",
    ("forget",): "Forget",
}
FIELD_LABELS = {
    "patterns_to_match": "Path pattern",
    "cdn_frontdoor_origin_group_id": "Origin group",
    "cdn_frontdoor_custom_domain_ids": "Custom domain",
    "cdn_frontdoor_endpoint_id": "Front Door endpoint",
    "host_name": "Host name",
}
FIELD_ORDER = {name: position for position, name in enumerate(FIELD_LABELS)}
FRONT_DOOR_GROUP = "azurerm_cdn_frontdoor_origin_group"
FRONT_DOOR_WAF = "azurerm_cdn_frontdoor_firewall_policy"


def action_label(resource):
    change = resource["change"]
    actions = tuple(change["actions"])
    if actions != ("no-op",):
        return ACTION_LABELS.get(actions, "Other")
    if change.get("importing"):
        return "Import"
    if resource.get("previous_address"):
        return "Move"
    return None


def child(value, key):
    if isinstance(value, dict):
        return value.get(key, MISSING)
    if isinstance(value, list) and isinstance(key, int) and key < len(value):
        return value[key]
    return MISSING


def display(value):
    return "—" if value is MISSING else json.dumps(value, ensure_ascii=False, sort_keys=True)


def changed_values(before, after, before_sensitive, after_sensitive, unknown, path="$"):
    if before is after is MISSING and not unknown:
        return
    if before_sensitive is True or after_sensitive is True:
        if type(before) is not type(after) or before != after or unknown is True:
            yield path, "(sensitive)", "(sensitive)"
        return
    if unknown is True:
        # A whole container can become unknown. Never render its nested values here.
        previous = "(object or list)" if isinstance(before, (dict, list)) else display(before)
        yield path, previous, "(known after apply)"
        return
    if (before is not MISSING and after is not MISSING and type(before) is not type(after)
            and (isinstance(before, (dict, list)) or isinstance(after, (dict, list)))):
        yield from changed_values(before, MISSING, before_sensitive, None, None, path)
        yield from changed_values(MISSING, after, None, after_sensitive, unknown, path)
        return
    if any(isinstance(value, dict) for value in (before, after, unknown)):
        keys = sorted(set().union(*(value for value in (before, after, unknown) if isinstance(value, dict))))
    elif any(isinstance(value, list) for value in (before, after, unknown)):
        keys = range(max(len(value) for value in (before, after, unknown) if isinstance(value, list)))
    else:
        keys = ()
    if keys:
        for key in keys:
            location = f"{path}[{key}]" if isinstance(key, int) else f"{path}.{key}"
            hide = isinstance(key, str) and bool(SECRET_FIELD.search(key))
            yield from changed_values(
                child(before, key), child(after, key),
                True if hide else child(before_sensitive, key),
                True if hide else child(after_sensitive, key),
                child(unknown, key), location,
            )
    elif type(before) is not type(after) or before != after:
        yield path, display(before), display(after)


def field_label(path):
    parent, _, field = path.removeprefix("$.").rpartition(".")
    name, bracket, index = field.partition("[")
    label = FIELD_LABELS.get(name, name.replace("_", " ").capitalize())
    context = f'<code class="field-context">{escape(parent)}</code>' if parent else ""
    return f'<span>{escape(label + bracket + index)}</span>{context}'


def value_markup(value):
    if value.startswith('"'):
        value = json.loads(value)
    if value.casefold().startswith("/subscriptions/") and "/providers/" in value.casefold():
        name = value.rstrip("/").rsplit("/", 1)[-1]
        return (
            f'<details class="arm-id"><summary><code>{escape(name)}</code></summary>'
            f'<code class="full-id">{escape(value)}</code></details>'
        )
    return f"<code>{escape(value)}</code>"


def diff_line(value, operation, marker, label):
    if value == "—":
        return ""
    return (
        f'<div class="line {operation}">'
        f'<span class="marker" aria-label="{label}">{marker}</span>'
        f'<div class="value">{value_markup(value)}</div></div>'
    )


def resource_card(resource, action, parent_name=None):
    change = resource["change"]
    rows = list(changed_values(
        MISSING if change.get("before") is None else change["before"],
        MISSING if change.get("after") is None else change["after"],
        change.get("before_sensitive"), change.get("after_sensitive"),
        change.get("after_unknown"),
    ))
    rows.sort(key=lambda row: FIELD_ORDER.get(
        row[0].removeprefix("$.").split("[", 1)[0], len(FIELD_ORDER)
    ))
    changes = []
    computed = []
    for path, before, after in rows:
        low_signal = action == "Add" and before == "—" and after in (
            "(known after apply)", "null", "{}", "[]"
        )
        target = computed if low_signal else changes
        target.append(
            f'<div class="field" title="{escape(path.removeprefix("$."))}">'
            f'<div class="field-name">{field_label(path)}</div>'
            f'{diff_line(before, "removed", "−", "Before")}'
            f'{diff_line(after, "added", "+", "After")}</div>'
        )
    diff = "".join(changes)
    if computed:
        diff += (
            f'<details class="computed"><summary>Computed and empty fields ({len(computed)})</summary>'
            f'{"".join(computed)}</details>'
        )
    if not diff:
        diff = "<p>No attribute differences shown.</p>"
    replacement = ""
    if action == "Replace":
        order = "Create, then delete" if change["actions"][0] == "create" else "Delete, then create"
        paths = ", ".join(".".join(map(str, path)) for path in change.get("replace_paths", []))
        reason = f" · Triggered by {escape(paths)}" if paths else ""
        replacement = f"<p>{order}{reason}</p>"
    address = escape(resource["address"])
    source_address = resource.get("previous_address")
    move = f'<p>Moved from <code>{escape(source_address)}</code></p>' if source_address else ""
    resource_type = resource.get("type", "").removeprefix("azurerm_")
    kind = resource_type.replace("cdn_frontdoor_", "Front Door ").replace("_", " ")
    kind = kind[:1].upper() + kind[1:] or "Resource"
    identity = resource.get("index", resource.get("name", resource["address"]))
    detail = kind
    if str(identity) == parent_name:
        identity = kind.removeprefix("Front Door ").capitalize()
        detail = ""
        for path, before, after in rows:
            if path == "$.host_name" or path.startswith("$.patterns_to_match["):
                value = before if action == "Delete" else after
                if value.startswith('"'):
                    detail = ", ".join(filter(None, (detail, json.loads(value))))
    if resource.get("deposed"):
        detail = f"{detail} · Deposed instance {resource['deposed']}".lstrip(" ·")
    return (
        f'<details class="resource" data-action="{action}"><summary class="resource-summary">'
        f'<span class="resource-name">{escape(str(identity))}</span>'
        f'<span class="resource-kind">{escape(detail)}</span>'
        f'<span class="badge">{action}</span><span class="reviewed-label" hidden>Reviewed</span></summary>'
        f'<div class="diff"><div class="diff-toolbar"><code class="address">{address}</code>'
        '<button class="review">Mark reviewed</button></div>'
        f'{move}{replacement}{diff}</div></details>'
    )


def arm_id(resource, *path):
    change = resource["change"]
    side = "after" if change.get("after") is not None else "before"
    value, sensitive = change.get(side), change.get(f"{side}_sensitive")
    for key in path:
        if sensitive is True:
            return None
        value, sensitive = child(value, key), child(sensitive, key)
    if sensitive is not True and isinstance(value, str) and value.lower().startswith("/subscriptions/"):
        return value
    return None


def parent_binding(resource):
    resource_type = resource.get("type")
    if resource_type in ("azurerm_cdn_frontdoor_route", "azurerm_cdn_frontdoor_origin"):
        parent = arm_id(resource, "cdn_frontdoor_origin_group_id")
        if parent:
            return "Front Door origin group", parent
    if resource_type == "azurerm_cdn_frontdoor_security_policy":
        parent = arm_id(resource, "security_policies", 0, "firewall", 0, "cdn_frontdoor_firewall_policy_id")
        if parent:
            return "Front Door WAF policy", parent
    return None


def grouped_cards(resources):
    children = defaultdict(list)
    parents = {}
    for action, resource in resources:
        binding = parent_binding(resource)
        if binding:
            kind, parent_id = binding
            children[kind, parent_id.casefold()].append((action, resource, parent_id))
        if resource.get("type") in (FRONT_DOOR_GROUP, FRONT_DOOR_WAF):
            resource_id = arm_id(resource, "id")
            if resource_id:
                parents[resource_id.casefold()] = action, resource

    placed = set()
    groups = []
    for (kind, parent_id), members in children.items():
        entries = [(action, resource) for action, resource, _ in members]
        if parent_id in parents:
            entries.insert(0, parents[parent_id])
        name = members[0][2].rstrip("/").rsplit("/", 1)[-1]
        group_cards = "".join(resource_card(resource, action, name) for action, resource in entries)
        placed.update((resource["address"], resource.get("deposed")) for _, resource in entries)
        groups.append(
            f'<details class="dependency" open><summary>{escape(name)}'
            f'<span class="dependency-kind">{kind} · {len(entries)} changes</span></summary>'
            f'<div class="dependency-children">{group_cards}</div></details>'
        )
    standalone = "".join(
        resource_card(resource, action)
        for action, resource in resources
        if (resource["address"], resource.get("deposed")) not in placed
    )
    return "".join(groups) + standalone


def render(plan, name, skip_empty=False):
    resources = []
    for resource in plan.get("resource_changes") or []:
        action = action_label(resource)
        if action:
            resources.append((action, resource))
    for output_name, change in (plan.get("output_changes") or {}).items():
        output = {"address": f"output.{output_name}", "name": output_name,
                  "type": "output", "change": change}
        action = action_label(output)
        if action:
            resources.append((action, output))
    drift = [resource for resource in plan.get("resource_drift") or [] if action_label(resource)]
    if skip_empty and not resources and not drift and not plan.get("errored") and plan.get("complete") is not False:
        return None
    counts = Counter(action for action, _ in resources)
    if drift:
        counts["Drift"] = len(drift)
    actions = (*ACTION_ORDER, *sorted(counts.keys() - set(ACTION_ORDER)))
    resources.sort(key=lambda item: (actions.index(item[0]), item[1]["address"]))
    filters = "".join(
        f'<button data-action="{action}" aria-pressed="false">{action} <strong>{counts[action]}</strong></button>'
        for action in actions
    )
    cards = grouped_cards(resources) + "".join(resource_card(resource, "Drift") for resource in drift)
    notice = ""
    if plan.get("errored"):
        notice = '<p class="notice">Terraform reported an error. This plan may be partial.</p>'
    elif plan.get("complete") is False:
        notice = '<p class="notice">Terraform marked this plan incomplete.</p>'
    template = Template(Path(__file__).with_name("index.html").read_text(encoding="utf-8"))
    report_id = uuid4().hex
    return template.substitute(name=escape(name), filters=filters, cards=cards,
                               notice=notice, report_id=report_id)


def main():
    parser = argparse.ArgumentParser(prog="tf review", description=__doc__)
    parser.add_argument("-o", "--output", type=Path, required=True, help="write the HTML report here")
    parser.add_argument("--skip-empty", action="store_true", help="skip complete plans with no changes")
    args = parser.parse_args()
    temp_path = None
    try:
        plan = json.load(sys.stdin)
        if not isinstance(plan, dict) or "planned_values" not in plan:
            parser.error("expected a saved Terraform plan from tf … show -json")
        name = args.output.name.removesuffix(".review.html").removesuffix(".html")
        report = render(plan, name, skip_empty=args.skip_empty)
        if report is None:
            args.output.unlink(missing_ok=True)
            return
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False) as temp:
            temp_path = Path(temp.name)
            temp.write(report)
        temp_path.replace(args.output)
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(1, f"Plan review failed ({type(error).__name__}). Check the JSON input and output path.\n")
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)
    print(args.output)


if __name__ == "__main__":
    main()
