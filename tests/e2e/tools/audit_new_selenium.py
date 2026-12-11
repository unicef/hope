"""Scan tests/e2e/new_selenium for violations of the rules in SELENIUM_E2E_PATTERNS.md.

Usage: python tests/e2e/tools/audit_new_selenium.py [path ...]
Defaults to the whole new_selenium suite. Prints one line per finding; exit code 1 if any.
"""

import ast
import os
from pathlib import Path
import re
import sys

NEW_SELENIUM = Path(__file__).resolve().parent.parent / "new_selenium"

LINE_RULES = {
    "sleep": re.compile(r"\.sleep\("),
    "xpath": re.compile(r"""by="xpath"|By\.XPATH|['"]//"""),
    "css-class selector": re.compile(r"\.Mui[A-Za-z-]+"),
    # A module-level constant whose value looks like a CSS selector (data constants such as names are fine).
    "selector constant": re.compile(
        r"""^[A-Z][A-Z0-9_]{2,} = f?['"](#|\.[a-zA-Z]|\[|//|\{|[a-z][a-z0-9]*([\[#.:>]| [a-z#.\[]))"""
    ),
    "login alias": re.compile(r"=\s*login\s*$"),
    "old factories": re.compile(r"old_factories"),
    "transactional db": re.compile(r"transaction=True|transactional_db"),
}
ORM_SETUP_SUFFIXES = (".objects.create", ".save", ".bulk_create")
INFRA_AUTOUSE_FIXTURES = {"celery_always_eager", "reuse_browser_session"}


def scan_tree(path: Path, tree: ast.Module) -> list[str]:
    findings = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            findings.append(f"{path}:{node.lineno}: test class {node.name}")
        if not isinstance(node, ast.FunctionDef):
            continue
        decorators = " ".join(ast.unparse(d) for d in node.decorator_list)
        if "autouse=True" in decorators and node.name not in INFRA_AUTOUSE_FIXTURES:
            findings.append(f"{path}:{node.lineno}: autouse fixture {node.name}")
        if not node.name.startswith("test_"):
            continue
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.For, ast.While)):
                findings.append(f"{path}:{child.lineno}: control flow in {node.name}")
            if isinstance(child, ast.Call):
                func = ast.unparse(child.func)
                if "Factory" in func:
                    findings.append(f"{path}:{child.lineno}: factory in {node.name}: {func}")
                if func.endswith(ORM_SETUP_SUFFIXES):
                    findings.append(f"{path}:{child.lineno}: data setup in {node.name}: {func}")
                if func.endswith(".assert_text"):
                    findings.append(f"{path}:{child.lineno}: assert_text (use assert_exact_text) in {node.name}")
    return findings


def scan_file(path: Path) -> list[str]:
    source = path.read_text()
    findings = [
        f"{path}:{lineno}: {rule}"
        for lineno, line in enumerate(source.splitlines(), start=1)
        for rule, pattern in LINE_RULES.items()
        if pattern.search(line)
    ]
    return findings + scan_tree(path, ast.parse(source))


def main(paths: list[str]) -> int:
    roots = [Path(p).resolve() for p in paths] or [NEW_SELENIUM]
    files = sorted(f for root in roots for f in ([root] if root.is_file() else root.rglob("*.py")))
    findings = [finding for f in files for finding in scan_file(Path(os.path.relpath(f)))]
    sys.stdout.write("".join(f"{finding}\n" for finding in findings))
    sys.stderr.write(f"{len(findings)} finding(s) in {len(files)} file(s)\n")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
