"""Run Checkov with the workaround for its Terraform skip-path regression."""

from __future__ import annotations

import inspect
import runpy
import shutil

from checkov.terraform.module_loading import module_finder


def patch_module_finder() -> None:
    # Upstream Checkov #7543: join() iterates the characters of the pattern list's repr.
    source = inspect.getsource(module_finder.find_modules)
    broken = '''re.compile('|'.join(f"({excluded_paths})")) if excluded_paths else None'''
    if broken not in source:
        return

    # Compile each regex on its own so flags and numbered groups stay local to it.
    source = source.replace(
        f"excluded_paths_regex = {broken}",
        "excluded_patterns = tuple(re.compile(pattern) for pattern in excluded_paths or ())",
    ).replace(
        "excluded_paths_regex and excluded_paths_regex.search(file_path)",
        "any(pattern.search(file_path) for pattern in excluded_patterns)",
    )
    exec(compile(source, module_finder.__file__, "exec"), vars(module_finder))


if __name__ == "__main__":
    patch_module_finder()
    runpy.run_path(shutil.which("checkov"), run_name="__main__")
