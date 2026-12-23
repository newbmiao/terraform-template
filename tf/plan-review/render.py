#!/usr/bin/env python3
"""Render Terraform's saved-plan JSON as a local HTML review."""

import argparse
import json
import re
import sys
from difflib import SequenceMatcher, unified_diff
from itertools import groupby, islice
from xml.etree import ElementTree
from collections import Counter, defaultdict
from html import escape
from runpy import run_path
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
    "cdn_frontdoor_rule_set_ids": "Front Door rule sets",
    "cdn_frontdoor_rule_set_id": "Front Door rule set",
    "cdn_frontdoor_endpoint_id": "Front Door endpoint",
    "host_name": "Host name",
    "https_redirect_enabled": "Redirect HTTP to HTTPS",
}
FIELD_ORDER = {name: position for position, name in enumerate(FIELD_LABELS)}
COMPACT_LISTS = {"patterns_to_match": "Path patterns", "supported_protocols": "Supported protocols"}
JSON_WRAP_POINT = re.compile(r'(?<=,)(?=\s*(?:["{\[]|&quot;|&#(?:34|x22);))')
DIFF_TOKEN = re.compile(r"\w+(?:[.-][\w-]+)*|[^\w]+")
WAF_EXCLUSION_SELECTOR = re.compile(
    r"(?P<rule>\$\.managed_rule\[(?P<managed>\d+)\]\.override\[(?P<group>\d+)\]\.rule\[(?P<index>\d+)\])"
    r"\.exclusion\[(?P<exclusion>\d+)\]\.selector$"
)
FRONT_DOOR_GROUP = "azurerm_cdn_frontdoor_origin_group"
FRONT_DOOR_WAF = "azurerm_cdn_frontdoor_firewall_policy"
FRONT_DOOR_DOMAIN = "azurerm_cdn_frontdoor_custom_domain"
FRONT_DOOR_SECURITY = "azurerm_cdn_frontdoor_security_policy"
FRONT_DOOR_ROUTE = "azurerm_cdn_frontdoor_route"
FRONT_DOOR_ORIGIN = "azurerm_cdn_frontdoor_origin"
COMPACT_PRIMARY_FIELDS = {
    FRONT_DOOR_ROUTE: {
        "patterns_to_match", "supported_protocols", "forwarding_protocol",
        "https_redirect_enabled", "link_to_default_domain", "origin_path", "rule_set_ids",
        "cache", "cdn_frontdoor_custom_domain_ids", "cdn_frontdoor_origin_group_id",
    },
    FRONT_DOOR_ORIGIN: {
        "host_name", "origin_host_header", "certificate_name_check_enabled", "private_link",
        "http_port", "https_port",
    },
}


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


def changed_values(before, after, before_sensitive, after_sensitive, unknown, path="$", redact=False):
    if before is after is MISSING and (unknown is MISSING or not unknown):
        return
    if redact or before_sensitive is True or after_sensitive is True:
        sensitivity_changed = (before_sensitive is True) != (after_sensitive is True)
        if sensitivity_changed or type(before) is not type(after) or before != after or unknown is True:
            previous = "—" if before is MISSING else "(sensitive)"
            current = "—" if after is MISSING else "(sensitive)"
            if sensitivity_changed and before is not MISSING and after is not MISSING:
                if before_sensitive is not True:
                    previous = "(value masked)"
                if after_sensitive is not True:
                    current = "(value masked)"
            if unknown is True:
                current = "(sensitive, known after apply)"
            yield path, previous, current
        return
    if unknown is True:
        # A whole container can become unknown. Never render its nested values here.
        previous = "(object or list)" if isinstance(before, (dict, list)) and before else display(before)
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
                child(before_sensitive, key), child(after_sensitive, key),
                child(unknown, key), location, redact=hide,
            )
    elif type(before) is not type(after) or before != after:
        yield path, display(before), display(after)


def field_label(path):
    field_path = path.removeprefix("$.")
    parent, _, field = field_path.rpartition(".")
    name, bracket, index = field.partition("[")
    label = FIELD_LABELS.get(name, name.replace("_", " ").capitalize())
    context = f'<code class="field-context compact-only">{escape(parent.split(".")[-1])}</code>' if parent else ""
    exact = f'<code class="field-context detailed-only">{escape(field_path)}</code>'
    return f'<span>{escape(label + bracket + index)}</span>{context}{exact}'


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


def compact_lists(rows, action):
    fields = {}
    if action != "Add":
        return fields
    for name, label in COMPACT_LISTS.items():
        items = [row for row in rows if row[0].startswith(f"$.{name}[")]
        if not items or any(
            path != f"$.{name}[{index}]" or before != "—" or not after.startswith('"')
            for index, (path, before, after) in enumerate(items)
        ):
            continue
        values = ", ".join(json.loads(after) for _, _, after in items)
        fields[items[0][0]] = (
            f'<div class="field compact-only"><div class="field-name">{label}</div>'
            f'{diff_line(display(values), "added", "+", "After")}</div>'
        )
        for path, _, _ in items[1:]:
            fields[path] = ""
    return fields


def field_disclosure(label, content):
    return f'<details class="review-fields"><summary>{label}</summary>{"".join(content)}</details>'


def encoded_document(value):
    if not value.startswith('"'):
        return None
    content = json.loads(value)
    if not content.lstrip().startswith(("{", "[")):
        return None
    try:
        return json.loads(content)
    except (ValueError, RecursionError):
        return None


def xml_lines(text):
    # Pretty-print compact XML for comparison. Never expand declared entities.
    if not text.lstrip().startswith("<") or "<!" in text.upper():
        return None
    try:
        root = ElementTree.fromstring(text)
        ElementTree.indent(root)
        return ElementTree.tostring(root, encoding="unicode")
    except (ElementTree.ParseError, RecursionError, ValueError):
        return None


def changed_line_excerpts(before, after):
    old_tokens, new_tokens = (DIFF_TOKEN.findall(line[1:].rstrip("\n")) for line in (before, after))
    matcher = SequenceMatcher(None, old_tokens, new_tokens, autojunk=False)
    excerpts = []
    for group in matcher.get_grouped_opcodes(n=4):
        rows = []
        source = []
        for marker, tokens, offset in (("-", old_tokens, 1), ("+", new_tokens, 3)):
            segments = [(code[0], "".join(tokens[code[offset]:code[offset + 1]])) for code in group]
            if not any(text for operation, text in segments if operation != "equal"):
                continue
            source.append("".join(text for _, text in segments))
            content = []
            for operation, text in segments:
                if operation == "equal":
                    if len(text) > 80:
                        text = text[:40] + " … " + text[-40:]
                    content.append(wrap_diff_text(text))
                elif text:
                    content.append(f'<mark>{wrap_diff_text(text)}</mark>')
            rows.append(diff_row(marker, "".join(content)))
        excerpts.append(("\n".join(source), '<div class="diff-excerpt">' + "".join(rows) + "</div>"))
    return excerpts


def model_diff_groups(preview, deployments):
    groups = defaultdict(list)
    names = defaultdict(set)
    other = []
    for source, markup in preview:
        references = deployments.keys() & set(DIFF_TOKEN.findall(source))
        models = {deployments[name][0] for name in references}
        if len(models) == 1:
            model = models.pop()
            names[model].update(references)
            groups[model].append(markup)
        elif source:
            other.append(markup)
    if not groups:
        return ""

    cards = []
    for model, changes in sorted(groups.items()):
        by_settings = defaultdict(list)
        for name in sorted(names[model]):
            by_settings[deployments[name][1]].append(f"<code>{escape(name)}</code>")
        deployments_markup = "".join(
            '<span class="model-diff-settings">'
            f'{" · ".join(deployment_names + ([escape(settings)] if settings else []))}</span>'
            for settings, deployment_names in by_settings.items()
        )
        cards.append(
            '<details class="model-diff"><summary>'
            f'<strong>{escape(model)}</strong>{deployments_markup}</summary>'
            f'<div class="diff-excerpts">{"".join(changes)}</div></details>'
        )
    if other:
        cards.append(field_disclosure("Other policy changes", [f'<div class="diff-excerpts">{"".join(other)}</div>']))
    return '<div class="model-diffs">' + "".join(cards) + "</div>"


def text_diff(left, right, model_deployments=None):
    old_xml, new_xml = xml_lines(left), xml_lines(right)
    if old_xml is not None and new_xml is not None and old_xml != new_xml:
        left, right = old_xml, new_xml
    elif "\n" not in left and "\n" not in right:
        return None
    # Keeping the original lines also preserves YAML indentation and comments.
    lines = list(islice(unified_diff(left.splitlines(keepends=True), right.splitlines(keepends=True), n=1), 2, None))
    if not lines:
        return None
    full = diff_lines(lines)
    if len(lines) <= 16 and all(len(line) <= 240 for line in lines):
        return full

    preview = []
    for changed, group in groupby(lines, key=lambda line: line[0] in "+-"):
        block = list(group)
        if changed and len(block) == 2 and block[0][0] == "-" and block[1][0] == "+" and max(map(len, block)) > 240:
            preview.extend(changed_line_excerpts(*block))
            continue
        if not changed:
            block = [line if len(line) <= 240 else line[:145] + " … " + line[-90:] for line in block]
        preview.append(("".join(block) if changed else "", diff_lines(block)))
    compact = model_diff_groups(preview, model_deployments) if model_deployments else ""
    if not compact:
        compact = '<div class="diff-excerpts">' + "".join(markup for _, markup in preview) + "</div>"
    return compact + field_disclosure(
        "Show full diff", [f'<div class="full-text-diff">{full}</div>']
    )


def wrap_diff_text(content):
    return "<wbr>".join(map(escape, JSON_WRAP_POINT.split(content)))


def diff_row(marker, content):
    style = {"+": "added", "-": "removed"}.get(marker, "")
    return (
        f'<span class="json-line {style}"><span class="json-marker">{marker}</span>'
        f'<span class="json-line-text">{content}</span></span>'
    )


def diff_lines(lines):
    markup = []
    for line in lines:
        marker = line[:1] if line[:1] in ("+", "-", " ") else ""
        content = line[len(marker):].rstrip("\n")
        markup.append(diff_row(marker, wrap_diff_text(content)))
    return "".join(markup)


def document_changes(old, new, path="$"):
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            left, right = old.get(key, MISSING), new.get(key, MISSING)
            location = f"{path}.{key}"
            if SECRET_FIELD.search(key):
                yield from changed_values(left, right, None, None, None, location, redact=True)
            else:
                yield from document_changes(left, right, location)
        return
    if isinstance(old, list) and isinstance(new, list):
        # Anchor unchanged items by canonical JSON so an insertion cannot relabel the tail.
        matcher = SequenceMatcher(None, list(map(display, old)), list(map(display, new)), autojunk=False)
        for operation, i, end_i, j, end_j in matcher.get_opcodes():
            if operation == "equal":
                continue
            for offset in range(max(end_i - i, end_j - j)):
                left = old[i + offset] if i + offset < end_i else MISSING
                right = new[j + offset] if j + offset < end_j else MISSING
                index = (i if right is MISSING else j) + offset
                yield from document_changes(left, right, f"{path}[{index}]")
        return
    item = new if old is MISSING else old
    if ((old is MISSING or new is MISSING) and isinstance(item, dict)
            and set(item) == {"label", "value"} and isinstance(item["label"], str)
            and item["label"] == item["value"]):
        yield path + " (label and value)", display(old if old is MISSING else item["label"]), display(new if new is MISSING else item["label"])
        return
    yield from changed_values(old, new, None, None, None, path)


def document_diff(before, after, model_deployments=None):
    old, new = encoded_document(before), encoded_document(after)
    if old is None and new is None:
        if not before.startswith('"') or not after.startswith('"'):
            return None
        lines = text_diff(json.loads(before), json.loads(after), model_deployments)
        return f'<div class="json-diff">{lines}</div>' if lines else None
    fields = []
    if old is None:
        fields.append(diff_line(before, "removed", "−", "Before"))
    if new is None:
        fields.append(diff_line(after, "added", "+", "After"))
    for path, previous, current in document_changes(
        MISSING if old is None else old, MISSING if new is None else new
    ):
        body = document_diff(previous, current)
        if body is None:
            body = diff_line(previous, "removed", "−", "Before") + diff_line(current, "added", "+", "After")
        fields.append(f'<div class="json-path"><code>{escape(path)}</code>{body}</div>')
    if not fields:
        fields.append('<div class="json-path">JSON serialization changed; parsed values are equal.</div>')
    return '<div class="json-diff">' + "".join(fields) + "</div>"


def route_preview(rows):
    observed = {path: after for path, _, after in rows}
    patterns = [after for path, _, after in rows if re.fullmatch(r"\$\.patterns_to_match\[\d+\]", path)]
    notes = []
    if patterns and all(value.startswith('"') for value in patterns):
        notes.append(", ".join(json.loads(value) for value in patterns[:2]))
        if len(patterns) > 2:
            notes.append(f"{len(patterns) - 2} more paths")
    if observed.get("$.https_redirect_enabled") == "true":
        notes.append("HTTP redirects to HTTPS")
    if observed.get("$.forwarding_protocol") == '"HttpsOnly"':
        notes.append("HTTPS to origin")
    return " · ".join(notes)


def waf_exclusion_preview(resource, rows):
    if any(before != "—" for _, before, _ in rows):
        return ""

    additions = {path: after for path, _, after in rows}
    covered = set()
    exclusions = []
    for path in additions:
        match = WAF_EXCLUSION_SELECTOR.fullmatch(path)
        if not match:
            continue
        managed, group, rule, exclusion = (
            int(match[name]) for name in ("managed", "group", "index", "exclusion")
        )
        group_keys = ("managed_rule", managed, "override", group)
        rule_keys = (*group_keys, "rule", rule)
        exclusion_keys = (*rule_keys, "exclusion", exclusion)
        fields = ("selector", "match_variable", "operator")
        exclusion_path = path.removesuffix(".selector")
        field_paths = {f"{exclusion_path}.{field}" for field in fields}
        if not field_paths <= additions.keys():
            continue

        group_name = public_string(resource, *group_keys, "rule_group_name")
        rule_id = public_string(resource, *rule_keys, "rule_id")
        values = [public_string(resource, *exclusion_keys, field) for field in fields]
        if not group_name or not rule_id or not all(values):
            continue

        exclusions.append((group_name, rule_id, *values))
        covered.update(field_paths)
        rule_path = match["rule"]
        group_path = rule_path.rsplit(".rule[", 1)[0]
        default_fields = {
            f"{group_path}.exclusion": "[]",
            f"{group_path}.rule_group_name": display(group_name),
            f"{rule_path}.rule_id": display(rule_id),
            f"{rule_path}.action": display("AnomalyScoring"),
            f"{rule_path}.enabled": "true",
        }
        covered.update(field for field, value in default_fields.items() if additions.get(field) == value)

    if not exclusions or additions.keys() != covered:
        return ""

    summary = "".join(
        '<tr>'
        f'<td><code>{escape(selector)}</code></td>'
        f'<td><code>{escape(rule_id)}</code> <span>{escape(group)}</span></td>'
        f'<td><code>{escape(operator)}</code> <span>{escape(variable)}</span></td>'
        '</tr>'
        for group, rule_id, selector, variable, operator in exclusions
    )
    return (
        '<table class="exclusion-preview compact-only">'
        '<caption>Managed rule exclusions to add</caption>'
        '<thead><tr><th scope="col">Field</th><th scope="col">Rule</th><th scope="col">Match</th></tr></thead>'
        f'<tbody>{summary}</tbody></table>'
    )


WAF_LIST = re.compile(
    r"\$\.(managed_rule\[\d+\](?:\.override\[\d+\](?:\.rule\[\d+\])?)?\.exclusion"
    r"|custom_rule\[\d+\]\.match_condition\[\d+\]\.match_values)\[\d+\](?:\.\w+)?"
)


def waf_paths(pattern):
    """Expand only simple URI alternatives. Never run a plan-supplied regex."""
    suffix = r"/?(\?|$)"
    prefixes = {"^[^?]*/": "Any path prefix", "^(https?://[^/?]+)?/": "Root path", "^/": "Root path"}
    prefix = next((p for p in prefixes if pattern.startswith(p)), None)
    if not prefix or not pattern.endswith(suffix) or len(pattern) > 256:
        return None
    path = "/" + pattern[len(prefix):-len(suffix)]
    if "{" in path or "}" in path:
        return None
    path = path.replace("[0-9]+", "{id}").replace("[^/?]+", "{segment}").replace("[^/]+", "{segment}")
    if not re.fullmatch(r"[\w/()|?-]+(?:\{(?:id|segment)\}[\w/()|?-]*)*", path):
        return None
    pending, paths = [path], set()
    budget = 256
    while pending:
        budget -= 1
        if budget < 0:
            return None
        value = pending.pop()
        match = re.search(r"\(([^()]*)\)(\?)?", value)
        if not match:
            if re.search(r"[()?|]", value):
                return None
            paths.add(value)
            continue
        choices = match[1].split("|")
        if match[2]:
            choices.append("")
        if len(pending) + len(paths) + len(choices) > 64:
            return None
        pending.extend(value[:match.start()] + choice + value[match.end():] for choice in choices)
    return prefixes[prefix], paths


def waf_regex_preview(before, after):
    old, new = waf_paths(before), waf_paths(after)
    if old and new and old[1] != new[1]:
        scope = ""
        if old[0] != new[0]:
            scope = f'<span>{old[0]} → {new[0]}</span>'
        if "[^/]+" in before and "[^/]+" not in after and "[^/?]+" in after:
            scope += "<span>Segment matching now stops at the query string.</span>"
        return scope + "".join(
            diff_row(marker, escape(path))
            for marker, paths in (("-", old[1] - new[1]), ("+", new[1] - old[1]))
            for path in sorted(paths)
        ) + '<span class="field-count">Path patterns only · See Terraform field changes for the exact regex.</span>'
    return diff_row("-", escape(before)) + diff_row("+", escape(after))


def waf_entries(resource, keys, side):
    values = public_value(resource, *keys, side=side)
    if not isinstance(values, list):
        return None
    entries = Counter()
    for i, value in enumerate(values):
        if keys[-1] == "exclusion":
            attrs = ("selector", "operator", "match_variable")
            if not isinstance(value, dict) or set(value) != set(attrs):
                return None
            entry = tuple(public_string(resource, *keys, i, attr, side=side) for attr in attrs)
        else:
            entry = (public_string(resource, *keys, i, side=side),)
        if not all(entry):
            return None
        entries[entry] += 1
    return entries


def waf_list_preview(resource, rows):
    """Compare unordered entries only within a stable rule and condition."""
    paths = defaultdict(list)
    for path, _, _ in rows:
        match = WAF_LIST.fullmatch(path)
        if match:
            paths[match[1]].append(path)

    previews, covered = [], set()
    for prefix, fields in paths.items():
        keys = tuple(int(k) if k.isdigit() else k for k in re.findall(r"\w+", prefix))
        scope = keys[:-1]

        def stable(*path):
            old = public_string(resource, *path, side="before")
            return old if old and old == public_string(resource, *path, side="after") else None

        if keys[-1] == "exclusion":
            labels = [stable(*scope[:2], "type"), stable(*scope[:2], "version")]
            if "override" in keys:
                labels.append(stable(*scope[:4], "rule_group_name"))
            if "rule" in keys:
                labels.append(stable(*scope, "rule_id"))
            title = "Managed rule exclusions"
        else:
            labels = [stable(*scope[:2], "name"), stable(*scope, "match_variable"), stable(*scope, "operator")]
            title = "Custom rule"
        if not all(labels):
            continue

        # Never reconstruct values from masked or partially known lists.
        if any(old.startswith("(") or new.startswith("(") for path, old, new in rows if path in fields):
            continue
        old = waf_entries(resource, keys, "before")
        new = waf_entries(resource, keys, "after")
        if old is None or new is None:
            continue
        removed, added = list((old - new).elements()), list((new - old).elements())
        caption = escape(" · ".join([title, *labels]))
        if not removed and not added:
            body = '<p>Order changed only</p>'
        elif labels[-2:] == ["RequestUri", "RegEx"] and len(removed) == len(added) == 1:
            body = waf_regex_preview(removed[0][0], added[0][0])
        else:
            body = "".join(
                diff_row(marker, " · ".join(map(escape, entry)))
                for marker, entries in (("-", removed), ("+", added)) for entry in entries
            )
        if body:
            previews.append(f'<div class="compact-only diff-excerpts"><strong>{caption}</strong>{body}</div>')
            covered.update(fields)
    return "".join(previews), covered


def resource_card(resource, action, parent_name=None, domain_changes=None, path_role=None):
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
    waf_preview, waf_fields, waf_details = "", set(), []
    if action == "Update" and resource.get("type") == FRONT_DOOR_WAF:
        waf_preview = waf_exclusion_preview(resource, rows)
        if waf_preview:
            waf_fields = {path for path, _, _ in rows}
        else:
            waf_preview, waf_fields = waf_list_preview(resource, rows)
    changes = []
    association_fields = None
    if domain_changes:
        added, removed, domain_path = domain_changes
        association_fields = re.compile(rf"{re.escape(domain_path)}\[\d+\]\.(active|cdn_frontdoor_domain_id)")
        for hosts, operation, marker, label in (
            (added, "added", "+", "Add domain to WAF association"),
            (removed, "removed", "−", "Remove domain from WAF association"),
        ):
            changes.extend(
                f'<div class="field compact-only"><div class="field-name">{label}</div>'
                f'{diff_line(display(hostname), operation, marker, label)}</div>'
                for hostname in hosts
            )
    secondary = []
    computed = []
    primary_fields = COMPACT_PRIMARY_FIELDS.get(resource.get("type")) if action == "Add" else None
    merged_lists = compact_lists(rows, action)
    old_map, new_map = change.get("before"), change.get("after")
    new_records = {}
    if action == "Update" and isinstance(old_map, dict) and isinstance(new_map, dict):
        new_records = {
            key: [] for key in new_map.keys() - old_map.keys()
            if isinstance(new_map[key], dict) and re.fullmatch(r"[\w-]+", key)
        }
    for path, before, after in rows:
        hint = resource.get("_reference_hints", {}).get(path)
        if hint and after == "(known after apply)":
            after = display(f"{hint}\n(ID known after apply)")
        low_signal = action == "Add" and before == "—" and after in (
            "(known after apply)", "null", "{}", "[]"
        )
        association_detail = association_fields and association_fields.fullmatch(path)
        top_level = re.split(r"[.\[]", path.removeprefix("$."), maxsplit=1)[0]
        target = waf_details if path in waf_fields else changes
        if top_level in new_records and path.startswith(f"$.{top_level}."):
            target = new_records[top_level]
        elif low_signal and not association_detail:
            target = computed
        elif primary_fields and top_level not in primary_fields and not (
            (top_level == "enabled" and after == "false") or "(sensitive)" in (before, after)
        ):
            target = secondary
        detail_class = " detailed-only" if path in merged_lists or association_detail else ""
        comparison_class = (
            " comparison" if before != "—" and after != "—" and max(len(before), len(after)) <= 160 else ""
        )
        if path in merged_lists and merged_lists[path]:
            target.append(merged_lists[path])
        values = document_diff(before, after, resource.get("_model_deployments"))
        if values is None:
            values = diff_line(before, "removed", "−", "Before") + diff_line(after, "added", "+", "After")
            if max(len(before), len(after)) > 640:
                values = field_disclosure("Show field values", [values])
        target.append(
            f'<div class="field{detail_class}{comparison_class}" title="{escape(path.removeprefix("$."))}">'
            f'<div class="field-name">{field_label(path)}</div>'
            f'{values}</div>'
        )
    diff = "".join(changes)
    for name, fields in sorted(new_records.items()):
        if fields:
            diff += (
                f'<div class="new-record"><div class="record-title">Added entry · {escape(name)}</div>'
                f'{"".join(fields)}</div>'
            )
    if secondary:
        diff += field_disclosure(f"More settings ({len(secondary)})", secondary)
    if computed:
        diff += field_disclosure(f"Provider details ({len(computed)})", computed)
    if waf_preview:
        diff = waf_preview + diff + field_disclosure(f"Terraform field changes ({len(waf_details)})", waf_details)
    if not diff:
        diff = "<p>No attribute differences shown.</p>"
    replacement = ""
    if action == "Replace":
        order = "Create, then delete" if change["actions"][0] == "create" else "Delete, then create"
        paths = ", ".join(".".join(map(str, path)) for path in change.get("replace_paths", []))
        reason = f" · Triggered by {escape(paths)}" if paths else ""
        replacement = f"<p>{order}{reason}</p>"
    address = escape(resource["address"])
    review_key = escape(json.dumps([action == "Drift", resource["address"], resource.get("deposed")]))
    source_address = resource.get("previous_address")
    move = f'<p>Moved from <code>{escape(source_address)}</code></p>' if source_address else ""
    resource_type = resource.get("type", "").removeprefix("azurerm_")
    kind = resource_type.replace("cdn_frontdoor_", "Front Door ").replace("_", " ")
    kind = kind[:1].upper() + kind[1:] or "Resource"
    if resource_type == "application_insights_workbook":
        kind = "Application Insights workbook"
    identity = resource.get("index", resource.get("name", resource["address"]))
    detail = kind
    if resource.get("type") == "output":
        identity = str(identity).replace("_", " ").capitalize()
        detail = "Terraform output"
    elif str(identity) == parent_name:
        identity = kind.removeprefix("Front Door ").capitalize()
        detail = ""
        for path, before, after in rows:
            if path == "$.host_name" or path.startswith("$.patterns_to_match["):
                value = before if action == "Delete" else after
                if value.startswith('"'):
                    detail = ", ".join(filter(None, (detail, json.loads(value))))
    else:
        identity = (
            public_string(resource, "display_name")
            or (public_string(resource, "host_name") if resource.get("type") == FRONT_DOOR_DOMAIN else None)
            or public_string(resource, "name")
            or identity
        )
    if path_role:
        if path_role == "WAF policy":
            detail = parent_name
        elif path_role == "Origin":
            detail = public_string(resource, "host_name") or str(identity)
        else:
            detail = str(identity)
        identity = path_role
    if resource.get("deposed"):
        detail = f"{detail} · Deposed instance {resource['deposed']}".lstrip(" ·")
    preview = route_preview(rows) if action == "Add" and resource.get("type") == FRONT_DOOR_ROUTE else ""
    preview_label = f'<span class="route-preview compact-only">{escape(preview)}</span>' if preview else ""
    expanded = " open" if waf_preview else ""
    field_count = f'<span class="field-count">{len(rows)} {"field" if len(rows) == 1 else "fields"}</span>'
    if waf_preview:
        field_count = f'<span class="field-count compact-only">WAF changes</span><span class="detailed-only">{field_count}</span>'
    return (
        f'<details class="resource"{expanded} data-action="{action}" data-filter="{filter_category(action, resource)}" data-review-key="{review_key}"><summary class="resource-summary">'
        f'<span class="resource-name">{escape(str(identity))}</span>'
        f'<span class="resource-kind">{escape(detail)}</span>'
        f'<span class="badge">{action}</span><span class="reviewed-label" hidden>Reviewed</span>'
        f'<code class="address">{address}</code>{preview_label}</summary>'
        '<div class="diff"><div class="diff-toolbar">'
        f'{field_count}<button class="review">Mark reviewed</button></div>'
        f'{move}{replacement}{diff}</div></details>'
    )


def public_value(resource, *path, side=None):
    change = resource["change"]
    side = side or ("after" if change.get("after") is not None else "before")
    value, sensitive = change.get(side), change.get(f"{side}_sensitive")
    other_sensitive = change.get("before_sensitive" if side == "after" else "after_sensitive")
    for key in path:
        if other_sensitive is True or sensitive is True:
            return None
        other_sensitive = child(other_sensitive, key)
        value, sensitive = child(value, key), child(sensitive, key)
    if other_sensitive is not True and sensitive is not True:
        return value
    return None


def public_string(resource, *path, side=None):
    value = public_value(resource, *path, side=side)
    return value if isinstance(value, str) and value else None


def added_model_deployments(resources):
    deployments = {}
    for action, resource in resources:
        if action != "Add":
            continue
        if resource.get("type") == "azurerm_cognitive_deployment":
            model_path, sku_path = ("model", 0), ("sku", 0)
        elif resource.get("type") == "azapi_resource":
            arm_type = public_string(resource, "type") or ""
            if arm_type.split("@", 1)[0].casefold() != "microsoft.cognitiveservices/accounts/deployments":
                continue
            model_path, sku_path = ("body", "properties", "model"), ("body", "sku")
        else:
            continue
        deployment = public_string(resource, "name")
        model = public_string(resource, *model_path, "name")
        if not deployment or not model:
            continue
        version = public_string(resource, *model_path, "version")
        sku = public_string(resource, *sku_path, "name")
        capacity = public_value(resource, *sku_path, "capacity")
        settings = " · ".join(filter(None, (
            f"Version {version}" if version else None,
            sku,
            f"Capacity {capacity:,}" if type(capacity) is int else None,
        )))
        deployments[deployment] = (model, settings)
    return deployments


def arm_id(resource, *path):
    value = public_string(resource, *path)
    return value if value and value.lower().startswith("/subscriptions/") else None


def parent_binding(resource):
    resource_type = resource.get("type")
    if resource_type in (FRONT_DOOR_ROUTE, FRONT_DOOR_ORIGIN):
        parent = arm_id(resource, "cdn_frontdoor_origin_group_id")
        if parent:
            return "Front Door origin group", parent
    if resource_type == FRONT_DOOR_SECURITY:
        parent = arm_id(resource, "security_policies", 0, "firewall", 0, "cdn_frontdoor_firewall_policy_id")
        if parent:
            return "WAF policy", parent
    return None


def change_summary(actions):
    counts = Counter(actions)
    total = sum(counts.values())
    parts = [f"{total} {'change' if total == 1 else 'changes'}"]
    parts.extend(f"{action} {count}" for action, count in sorted(counts.items()))
    return " · ".join(parts)


def dependency_group(name, description, cards, traffic_path=False):
    style = "dependency traffic-path" if traffic_path else "dependency"
    return (
        f'<details class="{style}" open><summary>{escape(name)} '
        f'<span class="dependency-kind">{escape(description)}</span></summary>'
        f'<div class="dependency-children">{cards}</div></details>'
    )


def provider_groups(resources, plan):
    """Apply checkout-owned customize/plan_review/<provider>.py hooks to their own changes."""
    by_provider = defaultdict(list)
    for action, resource in resources:
        source = resource.get("provider_name")
        if source:
            by_provider[source.rsplit("/", 1)[-1]].append((action, resource))
        elif resource.get("type") != "output":
            # Older inputs can identify a provider only by its resource-type prefix.
            by_provider[resource["type"].partition("_")[0]].append((action, resource))

    sections, placed, options = [], set(), {}
    directory = Path(__file__).resolve().parents[1] / "customize" / "plan_review"
    for adapter in sorted(directory.glob("*.py")):
        candidates = by_provider.get(adapter.stem)
        if not candidates:
            continue
        hook = run_path(str(adapter))
        scoped = [(action, resource) for action, resource in candidates
                  if resource.get("provider_name") in (None, hook["PROVIDER_SOURCE"])]
        if scoped:
            groups, claimed, card_options = hook["group_changes"](scoped, plan)
            sections.extend(groups)
            placed.update(claimed)
            options.update(card_options)
    return sections, placed, options


def reference_hints(resources, plan):
    """Match pending root-module IDs to public names. References are dependencies, not values."""
    root = (plan.get("configuration") or {}).get("root_module") or {}
    configs = {item["address"]: item for item in root.get("resources") or []}
    pending = {r["address"]: r for _, r in resources
               if not r.get("module_address") and not r.get("deposed")
               and child(r["change"].get("after_unknown"), "id") is True}
    hints = defaultdict(dict)
    for _, resource in resources:
        if resource.get("module_address") or resource.get("deposed"):
            continue
        address = resource["address"]
        base = address.partition("[")[0]
        suffix = address[len(base):]
        config = configs.get(base, {})
        unknown = resource["change"].get("after_unknown")
        for field, expr in (config.get("expressions") or {}).items():
            mask = child(unknown, field)
            if not field.endswith(("_id", "_ids")) or not (mask is True or mask == [True]):
                continue
            refs = set(expr.get("references") or [])
            if "each.value.id" in refs:
                refs.update(config.get("for_each_expression", {}).get("references") or [])
            candidates = {ref.removesuffix(".id") for ref in refs if ref.endswith(".id")}
            if suffix and refs.intersection({"each.key", "each.value.id", "count.index"}):
                candidates.update(ref + suffix for ref in refs if "[" not in ref)
            matches = pending.keys() & candidates
            if len(matches) == 1:
                target = pending[matches.pop()]
                name = public_string(target, "name", side="after") or public_string(
                    target, "display_name", side="after"
                )
                if name:
                    path = f"$.{field}" if mask is True else f"$.{field}[0]"
                    hints[address][path] = name
    return hints


def grouped_cards(resources, plan):
    hints = reference_hints(resources, plan)
    deployments = added_model_deployments(resources)
    resources = [(action, dict(r, _reference_hints=hints[r["address"]]))
                 if r["address"] in hints else (action, r) for action, r in resources]
    if deployments:
        policy_types = {
            "azurerm_api_management_api_policy",
            "azurerm_api_management_policy_fragment",
            "azurerm_api_management_product_policy",
        }
        resources = [(action, dict(resource, _model_deployments=deployments))
                     if resource.get("type") in policy_types else (action, resource)
                     for action, resource in resources]
    children = defaultdict(list)
    parents = {}
    paths, placed, options = provider_groups(resources, plan)
    for action, resource in resources:
        binding = parent_binding(resource)
        if binding:
            kind, parent_id = binding
            children[kind, parent_id.casefold()].append((action, resource, parent_id))
        if resource.get("type") in (FRONT_DOOR_GROUP, FRONT_DOOR_WAF):
            resource_id = arm_id(resource, "id")
            if resource_id:
                parents[resource_id.casefold()] = action, resource

    groups = []
    for (kind, parent_id), members in children.items():
        entries = [(action, resource) for action, resource, _ in members
                   if (resource["address"], resource.get("deposed")) not in placed]
        if not entries:
            continue
        if parent_id in parents:
            parent_entry = parents[parent_id]
            parent = parent_entry[1]
            if (parent["address"], parent.get("deposed")) not in placed:
                entries.insert(0, parent_entry)
        name = members[0][2].rstrip("/").rsplit("/", 1)[-1]
        group_cards = "".join(
            resource_card(resource, action, name, **options.get(resource["address"], {}))
            for action, resource in entries
        )
        count = change_summary(action for action, _ in entries)
        placed.update((resource["address"], resource.get("deposed")) for _, resource in entries)
        groups.append(dependency_group(name, f"{kind} · {count}", group_cards))
    standalone = "".join(
        resource_card(resource, action, **options.get(resource["address"], {}))
        for action, resource in resources
        if (resource["address"], resource.get("deposed")) not in placed
    )
    remaining = "".join(groups) + standalone
    if paths and remaining:
        remaining = '<div class="other-resources"><h2 class="other-changes">Other changes</h2>' + remaining + "</div>"
    return "".join(paths) + remaining


def filter_category(action, resource):
    return "Outputs" if resource.get("type") == "output" else action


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
    counts = Counter(filter_category(action, resource) for action, resource in resources)
    if drift:
        counts["Drift"] = len(drift)
    actions = (*ACTION_ORDER, *sorted(counts.keys() - set(ACTION_ORDER)))
    sort_order = (*ACTION_ORDER, *sorted({action for action, _ in resources} - set(ACTION_ORDER)))
    resources.sort(key=lambda item: (sort_order.index(item[0]), item[1]["address"]))
    filters = "".join(
        f'<button data-action="{action}" aria-pressed="false">{action} <strong>{counts[action]}</strong></button>'
        for action in actions if counts[action]
    )
    cards = grouped_cards([(a, r) for a, r in resources if r.get("type") != "output"], plan)
    cards += "".join(resource_card(resource, "Drift") for resource in drift)
    cards += "".join(resource_card(resource, action) for action, resource in resources
                     if resource.get("type") == "output")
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
        name = name.split("-tf-conftest-plan.", 1)[0]
        if name == "waf":
            name = "WAF"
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
