#!/usr/bin/env python3
"""Discover and run repository-local operational scripts."""
from __future__ import annotations

import difflib
import json
import os
import runpy
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, Tuple

OPS_DIR = Path(__file__).resolve().parent
REPO_ROOT = OPS_DIR.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
CLI = os.environ.get("OPS_COMMAND", Path(sys.argv[0]).stem)

CUSTOMIZE = OPS_DIR / "customize" / "routes.py"
SETTINGS = runpy.run_path(str(CUSTOMIZE)) if CUSTOMIZE.is_file() else {}
HELPER_ROUTABLE = SETTINGS.get("HELPER_ROUTABLE")
EXCLUDE_BASENAMES = SETTINGS.get("EXCLUDE_BASENAMES", {"common.py", "lib.sh"})
EXTRA_ROUTES = {
    key: REPO_ROOT / path for key, path in SETTINGS.get("EXTRA_ROUTES", {}).items()
}
PYTHON_ENVS = SETTINGS.get("PYTHON_ENVS", {})
HELP_EXAMPLES = SETTINGS.get("HELP_EXAMPLES", ())

GROUP_ALIASES = {
    "misc": "_root",
    "root": "_root",
}

# Scratch directories are outside the command catalogue.
SKIP_TOP_LEVEL_GROUPS = frozenset({"tmp"})
# Under scripts/<group>/ — not CLI entrypoints.
SKIP_SCRIPT_SUBDIRS = frozenset({"cache"})

CATALOG_PATH = REPO_ROOT / SETTINGS.get("CATALOG_PATH", ".cache/ops-catalog.json")
CATALOG_VERSION = 2

FUZZY_MIN_SCORE = 0.38

HELP_FLAGS = frozenset({"-h", "--help"})
APPLY_FLAGS = frozenset({"-y", "--yes", "--apply"})

MENU_TRAIL: list[str] = []
MENU_USE_FZF: bool | None = None

FZF_ARGS = [
    "--height=80%",
    "--reverse",
    "--ansi",
    "--prompt=❯ ",
    "--pointer=▶",
    "--marker=✓",
    "--bind=esc:abort",
    "--bind=tab:down,shift-tab:up",
    "--color=prompt:cyan,pointer:green,marker:yellow,header:blue",
    "--exit-0",
]


@dataclass(frozen=True)
class Command:
    group: str
    name: str
    path: Path
    subdir: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.group, self.subdir, self.name)


Commands = Dict[Tuple[str, str, str], Command]


@dataclass(frozen=True)
class CatalogEntry:
    cmd: Command
    label: str
    invoke: tuple[str, ...]
    search_text: str


def _is_executable_script(path: Path) -> bool:
    if path.suffix not in {".py", ".sh"}:
        return False
    if path.name in EXCLUDE_BASENAMES:
        return False
    if (
        HELPER_ROUTABLE is not None
        and "helpers" in path.relative_to(SCRIPTS_DIR).parts[:-1]
        and path.name not in HELPER_ROUTABLE
    ):
        return False
    try:
        with path.open("rb") as script:
            return script.readline(256).startswith(b"#!")
    except OSError:
        return False


def _command_names(group: str, basename: str) -> list[str]:
    """Prefer short CLI name when script is {group}/{group}-foo.py → <group> foo."""
    stem = Path(basename).stem
    for prefix in (f"{group}-", f"{group.replace('-', '_')}-"):
        if stem.startswith(prefix) and len(stem) > len(prefix):
            return [stem[len(prefix) :]]
    return [stem]


def _script_candidates() -> Iterator[Path]:
    for directory, subdirs, filenames in os.walk(SCRIPTS_DIR):
        parent = Path(directory)
        depth = len(parent.relative_to(SCRIPTS_DIR).parts)
        if depth == 2:
            subdirs.clear()
        else:
            skipped = SKIP_TOP_LEVEL_GROUPS if depth == 0 else SKIP_SCRIPT_SUBDIRS
            subdirs[:] = [name for name in subdirs if name not in skipped]
        for name in filenames:
            path = parent / name
            if path.suffix in {".py", ".sh"} and name not in EXCLUDE_BASENAMES:
                yield path


def scan_commands() -> Commands:
    commands: Commands = {}

    for path in sorted(_script_candidates()):
        if not path.is_file() or not _is_executable_script(path):
            continue
        if path.suffix == ".py":
            sh = path.with_suffix(".sh")
            if sh.is_file() and _is_executable_script(sh):
                continue
        rel = path.relative_to(SCRIPTS_DIR)
        group = "_root" if len(rel.parts) == 1 else rel.parts[0]

        subdir = rel.parts[1] if len(rel.parts) == 3 else ""
        for name in _command_names(group, path.name):
            cmd = Command(group=group, name=name, path=path, subdir=subdir)
            commands.setdefault(cmd.key, cmd)

    for (group, name), path in EXTRA_ROUTES.items():
        if path.is_file():
            cmd = Command(group=group, name=name, path=path)
            commands[cmd.key] = cmd

    return commands


def _catalog_fingerprint() -> tuple[int, float]:
    count = 0
    max_mtime = 0.0
    for path in _script_candidates():
        if not path.is_file():
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        count += 1
        max_mtime = max(max_mtime, st.st_mtime)
    for path in (*EXTRA_ROUTES.values(), CUSTOMIZE):
        if path.is_file():
            try:
                st = path.stat()
            except OSError:
                continue
            count += 1
            max_mtime = max(max_mtime, st.st_mtime)
    return count, max_mtime


def _commands_from_catalog(data: dict) -> Commands:
    out: Commands = {}
    for row in data.get("commands", []):
        path = REPO_ROOT / row["path"]
        if not path.is_file():
            raise ValueError(f"missing catalog path: {row['path']}")
        cmd = Command(group=row["group"], name=row["name"], path=path, subdir=row.get("subdir", ""))
        out[cmd.key] = cmd
    return out


def _load_catalog() -> Commands | None:
    if not CATALOG_PATH.is_file():
        return None
    try:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if data.get("version") != CATALOG_VERSION:
        return None
    fc, fm = _catalog_fingerprint()
    if fc != data.get("file_count") or abs(fm - float(data.get("max_mtime", -1))) > 1e-3:
        return None
    try:
        return _commands_from_catalog(data)
    except ValueError:
        return None


def write_catalog(commands: Commands) -> None:
    fc, fm = _catalog_fingerprint()
    rows = []
    for cmd in sorted(commands.values(), key=lambda cmd: (cmd.group, cmd.path)):
        rows.append(
            {
                "group": cmd.group,
                "name": cmd.name,
                "path": str(cmd.path.relative_to(REPO_ROOT)),
                **({"subdir": cmd.subdir} if cmd.subdir else {}),
            }
        )
    payload = {
        "version": CATALOG_VERSION,
        "file_count": fc,
        "max_mtime": fm,
        "commands": rows,
    }
    CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def discover_commands(*, force_scan: bool = False) -> Commands:
    if not force_scan:
        loaded = _load_catalog()
        if loaded is not None:
            return loaded
    return scan_commands()


def _display_group(group: str) -> str:
    return "misc" if group == "_root" else group


def _resolve_group(raw: str) -> str:
    return GROUP_ALIASES.get(raw, raw)


RUN_SCRIPT = OPS_DIR / "run_script.py"


def _interpreter(path: Path) -> list[str]:
    if path.suffix == ".py":
        py = sys.executable
        resolved = path.resolve()
        if SCRIPTS_DIR in resolved.parents:
            group = resolved.relative_to(SCRIPTS_DIR).parts[0]
            if group in PYTHON_ENVS:
                venv = REPO_ROOT / PYTHON_ENVS[group]
                if venv.is_file():
                    py = str(venv)
        return [py, str(RUN_SCRIPT), str(path)]
    if path.suffix == ".sh":
        return ["bash", str(path)]
    raise SystemExit(f"unsupported script type: {path}")


def _catalog_entry(cmd: Command) -> CatalogEntry:
    group = _display_group(cmd.group)
    stem = cmd.path.stem
    if SCRIPTS_DIR not in cmd.path.parents:
        label = f"{group} {cmd.name}"
        invoke = (group, cmd.name)
        rel = cmd.path.relative_to(REPO_ROOT)
        search_text = " ".join((label, str(rel), stem, cmd.name))
        search_text += " " + SETTINGS.get("SEARCH_TERMS", {}).get(group, "")
    else:
        rel = cmd.path.relative_to(SCRIPTS_DIR)
        if cmd.subdir:
            label = f"{group} {cmd.subdir} {cmd.name}"
            invoke = (group, cmd.subdir, cmd.name)
        elif cmd.group == "_root":
            label = stem
            invoke = (stem,)
        else:
            label = f"{group} {cmd.name}"
            invoke = (group, cmd.name)
        search_text = " ".join((label, str(rel), stem, cmd.name, group))
    return CatalogEntry(
        cmd=cmd,
        label=label,
        invoke=invoke,
        search_text=search_text.lower(),
    )


def build_catalog(commands: Commands) -> list[CatalogEntry]:
    catalog: list[CatalogEntry] = []
    seen_paths: set[Path] = set()
    for cmd in sorted(commands.values(), key=lambda cmd: (cmd.group, cmd.path)):
        if cmd.path in seen_paths:
            continue
        seen_paths.add(cmd.path)
        catalog.append(_catalog_entry(cmd))
    return catalog


def _fuzzy_score(query: str, haystack: str) -> float:
    q = query.lower().strip()
    if not q:
        return 0.0
    words = haystack.split()
    if q in haystack:
        return 1.0 + len(q) / max(len(haystack), 1)
    query_tokens = q.split()
    if query_tokens and all(token in haystack for token in query_tokens):
        return 0.95 + len(q) / max(len(haystack), 1)
    whole = difflib.SequenceMatcher(None, q, haystack).ratio()
    word_best = max(
        (difflib.SequenceMatcher(None, q, word).ratio() for word in words),
        default=0.0,
    )
    token_word_best = max(
        (
            difflib.SequenceMatcher(None, qt, word).ratio()
            for qt in query_tokens
            for word in words
        ),
        default=0.0,
    )
    return max(whole, word_best, token_word_best)


def match_commands(
    catalog: list[CatalogEntry],
    query: str,
) -> list[tuple[CatalogEntry, float]]:
    q = query.strip()
    if not q:
        return [(entry, 1.0) for entry in sorted(catalog, key=lambda e: e.label)]
    return fuzzy_search(catalog, q, limit=len(catalog))


def fuzzy_search(
    catalog: list[CatalogEntry],
    query: str,
    *,
    limit: int | None = None,
) -> list[tuple[CatalogEntry, float]]:
    cap = limit if limit is not None else len(catalog)
    q = query.strip().lower()
    scored: list[tuple[CatalogEntry, float]] = []
    for entry in catalog:
        score = _fuzzy_score(q, entry.search_text)
        if score < FUZZY_MIN_SCORE:
            continue
        if q and q not in entry.search_text and score < 0.75:
            continue
        scored.append((entry, score))
    scored.sort(key=lambda item: (-item[1], item[0].label))
    return scored[:cap]


def _format_invoke(invoke: tuple[str, ...]) -> str:
    return " ".join(invoke)


def _invoke_line(entry: CatalogEntry) -> str:
    return f"{CLI} {_format_invoke(entry.invoke)}"


def menu_log(message: str = "") -> None:
    print(message, file=sys.stderr)


def menu_show_trail() -> None:
    if not MENU_TRAIL:
        return
    menu_log("Confirmed:")
    for line in MENU_TRAIL:
        menu_log(f"  ✓ {line}")
    menu_log()


def menu_confirm_step(label: str, value: str) -> None:
    MENU_TRAIL.append(f"{label}: {value}")


def menu_banner(step: str) -> None:
    if sys.stderr.isatty():
        print("\033[2J\033[H", end="", file=sys.stderr)
    menu_log(CLI)
    menu_log()
    menu_show_trail()
    menu_log(f"Step: {step}")
    menu_log("  ↑/↓ navigate · type to filter · Enter select · Esc cancel")
    menu_log()


def menu_has_fzf() -> bool:
    global MENU_USE_FZF
    if MENU_USE_FZF is None:
        MENU_USE_FZF = shutil.which("fzf") is not None
    return MENU_USE_FZF


def menu_sanitize_choice(raw: str) -> str:
    lines = [line.strip() for line in raw.replace("\r", "").splitlines() if line.strip()]
    return lines[-1] if lines else ""


def menu_numbered_one(items: list[str]) -> str | None:
    for index, item in enumerate(items, start=1):
        menu_log(f"{index:3d}. {item}")
    menu_log()
    choice = _read_tty("❯ ")
    if choice is None:
        return None
    choice = choice.strip()
    if not choice.isdigit() or not (1 <= int(choice) <= len(items)):
        menu_log("Cancelled.")
        return None
    return items[int(choice) - 1]


def menu_fzf_one(
    step: str,
    items: list[str],
    *,
    query: str = "",
) -> str | None:
    if not items:
        return None
    menu_banner(step)
    if menu_has_fzf():
        args = [
            "fzf",
            *FZF_ARGS,
            f"--header={step}",
        ]
        if query:
            args.append(f"--query={query}")
        try:
            proc = subprocess.run(
                args,
                input="\n".join(items),
                text=True,
                capture_output=True,
            )
        except KeyboardInterrupt:
            menu_log("Cancelled.")
            return None
        if proc.returncode != 0:
            menu_log("Cancelled.")
            return None
        choice = menu_sanitize_choice(proc.stdout)
        return choice or None

    if query:
        menu_log(f"Filter: {query}")
        lowered = query.lower()
        items = [item for item in items if lowered in item.lower()] or items
    menu_log("Note: fzf not found — using numbered menu (brew install fzf for realtime filter)")
    return menu_numbered_one(items)


def catalog_invoke_lines(catalog: list[CatalogEntry]) -> list[str]:
    return [_invoke_line(entry) for entry in sorted(catalog, key=lambda e: e.label)]


def entry_for_invoke(
    catalog: list[CatalogEntry],
    invoke_line: str,
) -> CatalogEntry | None:
    for entry in catalog:
        if _invoke_line(entry) == invoke_line:
            return entry
    return None


def print_match_list(
    matches: list[tuple[CatalogEntry, float]],
    *,
    query: str | None = None,
    show_score: bool = False,
) -> None:
    if query:
        print(f"{len(matches)} match(es) for '{query}':")
    else:
        print(f"{len(matches)} command(s):")
    for index, (entry, score) in enumerate(matches, start=1):
        line = f"  {index:2}. {_invoke_line(entry)}"
        if show_score and query:
            line += f"  [{score:.2f}]"
        print(line)


def cmd_search(catalog: list[CatalogEntry], query: str) -> int:
    if sys.stdin.isatty() and sys.stdout.isatty():
        return cmd_pick(catalog, initial_query=query)
    matches = match_commands(catalog, query)
    if not matches:
        label = f"'{query}'" if query.strip() else "catalogue"
        print(f"No matches for {label}.")
        return 1
    print_match_list(matches, query=query.strip() or None, show_score=bool(query.strip()))
    return 0


def _read_tty(prompt: str) -> str | None:
    try:
        with open("/dev/tty", "w", encoding="utf-8") as out:
            out.write(prompt)
            out.flush()
        with open("/dev/tty", encoding="utf-8") as inp:
            return inp.readline().rstrip("\n")
    except KeyboardInterrupt:
        menu_log()
        return None
    except (EOFError, OSError):
        menu_log()
        return None


def _run_status(exit_code: int) -> str:
    if exit_code == 130:
        return "interrupted (Ctrl+C)"
    if exit_code == 0:
        return "ok"
    return f"failed (exit {exit_code})"


def menu_after_run(exit_code: int) -> str:
    menu_log()
    menu_log(f"Run {_run_status(exit_code)}.")
    menu_log("  r) retry args · b) back to list · q) quit")
    while True:
        try:
            choice = _read_tty("❯ ")
        except KeyboardInterrupt:
            menu_log()
            return "back"
        if choice is None:
            return "back"
        key = choice.strip().lower()
        if key in {"r", "retry"}:
            return "retry"
        if key in {"b", "back", "list"}:
            return "back"
        if key in {"q", "quit", "exit"}:
            return "quit"
        menu_log("Enter r (retry), b (back), or q (quit).")


def _apply_post_run(action: str) -> tuple[str, int | None]:
    """Returns (next_step, exit_code). next_step: args|list|exit."""
    if action == "retry":
        return ("args", None)
    if action == "back":
        return ("list", None)
    return ("exit", None)


def cmd_pick(
    catalog: list[CatalogEntry],
    *,
    initial_query: str = "",
) -> int:
    global MENU_TRAIL
    if not catalog:
        print(f"No commands found. Add a shell or Python script with a shebang under scripts/<group>/, then run {CLI} list.")
        return 0
    if not sys.stdin.isatty():
        print(f"{CLI} pick requires a TTY. Try: {CLI} search", file=sys.stderr)
        return 2

    seed_query = initial_query.strip()
    last_exit = 0

    try:
        while True:
            MENU_TRAIL = []
            items = catalog_invoke_lines(catalog)
            invoke_line = menu_fzf_one("command", items, query=seed_query)
            seed_query = ""
            if invoke_line is None:
                return 130

            entry = entry_for_invoke(catalog, invoke_line)
            if entry is None:
                raise SystemExit(f"unknown selection: {invoke_line}")

            menu_confirm_step("command", invoke_line)
            last_args = ""

            while True:
                menu_banner("args")
                menu_show_trail()
                suffix = f" {last_args}" if last_args else ""
                try:
                    args_line = _read_tty(f"args> {invoke_line}{suffix} ")
                except KeyboardInterrupt:
                    menu_log()
                    args_line = None

                if args_line is None:
                    step, _ = _apply_post_run(menu_after_run(130))
                    if step == "args":
                        last_args = ""
                        continue
                    if step == "list":
                        break
                    return 130

                args_line = args_line.strip()
                if not args_line and last_args:
                    args_line = last_args
                last_args = args_line
                rest = shlex.split(args_line) if args_line else []

                try:
                    last_exit = run_command(entry.cmd, rest)
                except KeyboardInterrupt:
                    menu_log()
                    last_exit = 130

                step, _ = _apply_post_run(menu_after_run(last_exit))
                if step == "args":
                    last_args = ""
                    continue
                if step == "list":
                    break
                return last_exit
    except KeyboardInterrupt:
        menu_log()
        return 130


def run_command(cmd: Command, rest: list[str]) -> int:
    argv = _interpreter(cmd.path) + rest
    if cmd.path.suffix == ".sh" and not shutil.which(argv[0]):
        raise SystemExit("bash not found")
    try:
        proc = subprocess.run(argv, cwd=REPO_ROOT)
        return proc.returncode
    except KeyboardInterrupt:
        menu_log()
        return 130


def cmd_list(commands: Commands) -> None:
    rows: list[tuple[str, str, str]] = []
    seen_paths: set[Path] = set()
    for cmd in sorted(commands.values(), key=lambda cmd: (cmd.group, cmd.path)):
        if cmd.path in seen_paths:
            continue
        seen_paths.add(cmd.path)
        rel = cmd.path.relative_to(REPO_ROOT)
        rows.append((_display_group(cmd.group), cmd.name, str(rel)))
    width_g = max(len(r[0]) for r in rows) if rows else 5
    width_n = max(len(r[1]) for r in rows) if rows else 7
    print(f"{'GROUP'.ljust(width_g)}  {'COMMAND'.ljust(width_n)}  PATH")
    print(f"{'-' * width_g}  {'-' * width_n}  {'-' * 4}")
    for group, name, rel in rows:
        print(f"{group.ljust(width_g)}  {name.ljust(width_n)}  {rel}")


def _help_entries(
    commands: Commands,
    resolved: str,
) -> list[tuple[str, str, Path]]:
    rows: list[tuple[str, str, Path]] = []
    seen_paths: set[Path] = set()
    for cmd in sorted(commands.values(), key=lambda cmd: (cmd.group, cmd.path)):
        if cmd.group != resolved or cmd.path in seen_paths:
            continue
        seen_paths.add(cmd.path)
        rows.append((cmd.subdir, cmd.name, cmd.path))
    return rows


def cmd_help(commands: Commands, group: str | None) -> None:
    print(f"Usage: {CLI}                  # fzf → args → run; then r/b/q (TTY)")
    print(f"       {CLI} search [query]     # TTY: fzf (+ optional seed query); pipe: numbered list")
    print(f"       {CLI} pick | {CLI} -i   # same as bare {CLI}")
    print(f"       {CLI} list [--refresh]")
    print(f"       {CLI} help [group]             # same as {CLI} [group] -h")
    print(f"       {CLI} <group> <command> [args…]")
    print(f"       {CLI} <group> <subdir> <command> [args…]   # three-level groups (e.g. scripts/<group>/<sub>/)")
    print(f"       {CLI} <command> [args…]          # when unique across groups")
    print(f"       {CLI} <group> -h                 # list commands in group (also: {CLI} <group> help)")
    print(f"       {CLI} <group> <command> -h       # script help (also --help)")
    print(f"       {CLI} <group> <command> … -y       # apply (scripts: -y / --apply / --yes)")
    print()
    if HELP_EXAMPLES:
        print("Examples:")
        for example in HELP_EXAMPLES:
            print(f"  {CLI}{example}")
        print()
    if group:
        resolved = _resolve_group(group)
        rows = _help_entries(commands, resolved)
        if not rows:
            print(f"No commands in group '{group}'.")
            return
        print(f"Group '{_display_group(resolved)}':")
        root_rows = [(name, path) for sub, name, path in rows if not sub]
        subdirs = sorted({sub for sub, _, _ in rows if sub})
        for name, path in root_rows:
            print(f"  {name:<32} {path.relative_to(REPO_ROOT)}")
        for sub in subdirs:
            print(f"  {sub}/")
            for _, name, path in sorted((s, n, p) for s, n, p in rows if s == sub):
                print(f"    {name:<30} {path.relative_to(REPO_ROOT)}")
        return
    groups = sorted({_display_group(g) for g, _ in commands})
    print(f"Groups: {', '.join(groups)}")
    print(f"Run: {CLI} help <group>  ·  {CLI} search <query>")


def _lookup(commands: Commands, group: str | None, name: str) -> Command | None:
    resolved = _resolve_group(group) if group is not None else None
    direct = commands.get((resolved, "", name)) if resolved is not None else None
    if direct is not None:
        return direct
    matches = [
        cmd for cmd in commands.values()
        if cmd.name == name and (resolved is None or cmd.group == resolved)
    ]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        choices = ", ".join(sorted(
            " ".join(filter(None, (_display_group(cmd.group), cmd.subdir, cmd.name)))
            for cmd in matches
        ))
        raise SystemExit(f"ambiguous command '{name}' — choose one of: {choices}")
    return None


def _suggest(catalog: list[CatalogEntry], token: str) -> list[str]:
    matches = fuzzy_search(catalog, token, limit=8)
    return [_invoke_line(entry) for entry, _ in matches]


def _is_help_flag(token: str) -> bool:
    return token in HELP_FLAGS


def _is_apply_flag(token: str) -> bool:
    return token in APPLY_FLAGS


def _group_help_or_apply_hint(
    commands: Commands,
    group: str | None,
    name: str,
) -> int | None:
    """Group-level -h/--help/help, or misplaced apply flag before a command name."""
    if not _is_help_flag(name) and not _is_apply_flag(name) and name != "help":
        return None
    if group is None:
        return None
    if _is_help_flag(name) or name == "help":
        # A real script named `help` in the group wins over the alias.
        if name == "help" and _lookup(commands, group, name) is not None:
            return None
        cmd_help(commands, group)
        return 0
    example = f"{CLI} {_display_group(_resolve_group(group))} <command> {name}"
    raise SystemExit(
        f"apply flag '{name}' must follow a command name (e.g. {example})"
    )


def _known_display_groups(commands: Commands) -> set[str]:
    return {_display_group(cmd.group) for cmd in commands.values()} | set(GROUP_ALIASES)


def main(argv: list[str]) -> int:
    commands = discover_commands()
    catalog = build_catalog(commands)
    known_groups = _known_display_groups(commands)

    if not argv:
        if not catalog or sys.stdin.isatty():
            return cmd_pick(catalog)
        cmd_help(commands, None)
        return 0

    if argv[0] in HELP_FLAGS or argv[0] == "help":
        cmd_help(commands, argv[1] if len(argv) > 1 and argv[0] == "help" else None)
        return 0

    if argv[0] in {"search", "find"}:
        if len(argv) == 2 and _is_help_flag(argv[1]):
            cmd_help(commands, None)
            return 0
        return cmd_search(catalog, " ".join(argv[1:]))

    if argv[0] in {"pick", "-i", "--interactive"}:
        if len(argv) == 2 and _is_help_flag(argv[1]):
            cmd_help(commands, None)
            return 0
        return cmd_pick(catalog)

    if argv[0] == "list":
        if len(argv) == 2 and _is_help_flag(argv[1]):
            cmd_help(commands, None)
            return 0
        if len(argv) == 2 and argv[1] in {"--refresh", "refresh"}:
            commands = scan_commands()
            write_catalog(commands)
            print(f"refreshed {CATALOG_PATH.relative_to(REPO_ROOT)}")
            cmd_list(commands)
            return 0
        cmd_list(commands)
        return 0

    group: str | None
    name: str
    rest: list[str]

    resolved_first = _resolve_group(argv[0]) if argv else ""
    if len(argv) >= 3:
        nested = commands.get((resolved_first, argv[1], argv[2]))
        if nested is not None:
            return run_command(nested, argv[3:])
    if len(argv) >= 2 and (resolved_first, "", argv[1]) in commands:
        group, name, rest = argv[0], argv[1], argv[2:]
    elif argv[0] in known_groups:
        if len(argv) < 2:
            cmd_help(commands, argv[0])
            return 0
        group, name, rest = argv[0], argv[1], argv[2:]
    else:
        group, name, rest = None, argv[0], argv[1:]

    if not rest:
        group_help = _group_help_or_apply_hint(commands, group, name)
        if group_help is not None:
            return group_help

    cmd = _lookup(commands, group, name)
    if cmd is None:
        resolved_group = _resolve_group(group) if group else None
        label = f"{group} {name}" if group else name
        hints = _suggest(catalog, name if group else f"{argv[0]} {' '.join(rest)}".strip())
        msg = f"unknown command: {label}"
        if hints:
            msg += f"\nDid you mean:\n  " + "\n  ".join(hints)
            msg += f"\nOr: {CLI} search {name}"
        elif resolved_group:
            msg += f"\nRun: {CLI} help {group}"
        else:
            msg += f"\nRun: {CLI} search <query>"
        raise SystemExit(msg)

    return run_command(cmd, rest)


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        menu_log()
        raise SystemExit(130)
