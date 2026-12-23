"""The contributor files, and the walk through adding a check."""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import polars as pl
import pytest
import yaml
from conftest import find_on_both

from tickcheck import checks

ROOT = Path(__file__).parents[2]
GUIDE = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")


def saved_as(path: str) -> str:
    """The file that the guide says to save at this path."""
    fence = r"(?P<fence>`{3,4})\w+\n(.*?)^(?P=fence)$"
    found = re.search(rf"Save this as `{re.escape(path)}`:\n\n{fence}", GUIDE, re.M | re.S)
    assert found, path
    return found.group(2)


def load(folder: Path, name: str, code: str) -> ModuleType:
    path = folder / f"{name}.py"
    path.write_text(code, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_the_check_in_the_guide_works_on_both_engines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = load(tmp_path, "guide_check", saved_as("tickcheck/checks/tick/small.py"))
    (check,) = module.CHECKS
    registry = dict(checks._own()) | {check.name: check}
    monkeypatch.setattr(checks, "_own", lambda: registry)
    checks.registry.cache_clear()
    trades = pl.DataFrame(
        {"ts": [1, 2, 3], "symbol": ["A"] * 3, "price": [1.0] * 3, "size": [0.5, 2.0, None]}
    )

    try:
        found = find_on_both(check.name, trades, "trades", None, {})
    finally:
        checks.registry.cache_clear()

    assert found.violations["row"].to_list() == [0]


def test_the_generator_in_the_guide_loads(tmp_path: Path) -> None:
    code = saved_as("tickcheck/synth/inject_tick_small_trades.py")
    (injector,) = load(tmp_path, "guide_injector", code).INJECTORS

    assert injector.name == "small_trades"


FENCE = r"\n\n(?P<fence>`{3,4})\w+\n(?P<body>.*?)^(?P=fence)$"


def after(sentence: str, steps: str) -> list[re.Match[str]]:
    """Each block of code that follows a sentence of this shape."""
    return list(re.finditer(sentence + FENCE, steps, re.MULTILINE | re.DOTALL))


def change(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{path.name}: {old!r}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def follow_the_steps(clone: Path) -> None:
    """Do to a copy of the repository what the five steps say, and nothing else."""
    steps = GUIDE.split("## Add a check in five steps")[1]
    applied: list[re.Match[str]] = []

    def blocks(sentence: str) -> list[re.Match[str]]:
        found = after(sentence, steps)
        applied.extend(found)
        return found

    saved = blocks(r"Save this as `(?P<path>[^`]+)`:")
    assert len(saved) == 3
    for found in saved:
        (clone / found["path"]).write_text(found["body"], encoding="utf-8")

    for found in blocks(
        r"In\s+`(?P<path>[^`]+)`, add this line, with the same indentation, below the line\s+"
        r"`(?P<line>[^`]+)`:"
    ):
        path = clone / found["path"]
        (indent,) = re.findall(rf"^( *){re.escape(found['line'])}$", path.read_text(), re.MULTILINE)
        old = f"{indent}{found['line']}\n"
        change(path, old, old + indent + found["body"])

    # Code that goes above a line, and lines that go right after one.
    for found in blocks(
        r"In\s+`(?P<path>[^`]+)`, add this\s+function\s+above\s+the\s+line\s+`(?P<line>[^`]+)`:"
    ):
        line = f"\n{found['line']}\n"
        change(clone / found["path"], line, f"\n\n{found['body']}\n{line}")
    for found in blocks(
        r"add this\s+line(?:\s+inside `\w+`)?(?:\s+inside it)?,\s+right after `(?P<line>[^`]+)`"
        r"(?:\s+in\s+`(?P<path>[^`]+)`)?:",
    ):
        before = steps[: found.start()]
        path = found["path"] or re.findall(r"`((?:tests|benchmarks)/[^`]+\.py)`", before)[-1]
        line = f"{found['line']}\n"
        change(clone / path, line, line + found["body"])

    for found in blocks(
        r'Add this row to the table under "(?P<title>[^"]+)" in `(?P<path>[^`]+)`:'
    ):
        path = clone / found["path"]
        head, title, rest = path.read_text(encoding="utf-8").partition(f"\n## {found['title']}\n")
        table = re.search(r"(?:^\|.*\n)+", rest, re.MULTILINE)
        assert title, found["path"]
        assert table, found["path"]
        rest = rest[: table.end()] + found["body"] + rest[table.end() :]
        path.write_text(head + title + rest, encoding="utf-8")

    for found in blocks(r"Add this line at the end of `(?P<path>[^`]+)`:"):
        path = clone / found["path"]
        path.write_text(path.read_text().rstrip("\n") + "\n" + found["body"], encoding="utf-8")

    # Every block of the steps is one of these edits, except the command that measures the check.
    every = re.findall(r"^(`{3,4})(\w+)\n.*?^\1$", steps, re.MULTILINE | re.DOTALL)
    assert len(applied) == len([language for _, language in every if language != "bash"])


@pytest.mark.skipif(sys.platform == "win32", reason="the benchmark needs macOS or Linux")
@pytest.mark.skipif(
    (ROOT / "tickcheck" / "checks" / "tick" / "small.py").exists(),
    reason="the steps have been followed in this copy already",
)
def test_following_the_five_steps_gives_a_check_that_everything_accepts(tmp_path: Path) -> None:
    clone = tmp_path / "tickcheck"
    ignore = shutil.ignore_patterns(".git", ".venv", "site", "__pycache__", ".*_cache")
    shutil.copytree(ROOT, clone, ignore=ignore)
    follow_the_steps(clone)
    env = os.environ | {"PYTHONPATH": str(clone), "NO_MKDOCS_2_WARNING": "1"}

    def run(*arguments: str) -> str:
        done = subprocess.run(
            [sys.executable, *arguments],
            cwd=clone,
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
        assert done.returncode == 0, done.stdout[-6000:] + done.stderr[-3000:]
        return done.stdout

    assert str(clone) in run("-c", "import tickcheck; print(tickcheck.__file__)")
    assert "uv run python docs/_scores.py" in GUIDE
    run("docs/_scores.py")
    # The tests of one check at a time are left out for the checks that were there before. What
    # remains are the new check's own, and every test that goes through all of them.
    others = " and ".join(f"not {name}" for name in sorted(checks._own()))
    run(
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "tests",
        "--ignore=tests/release/test_contributing.py",
        "--ignore=tests/test_streaming_equivalence.py",
        "-k",
        others,
    )
    run("benchmarks/run.py", "--rows", "20000", "--kinds", "trades", "--out", "measured.json")


@pytest.mark.parametrize("name", ["CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md"])
def test_the_links_between_the_contributor_files_work(name: str) -> None:
    text = (ROOT / name).read_text(encoding="utf-8")
    # Not the links inside a page that the guide asks you to save.
    text = re.sub(r"^(`{3,4})\w+\n.*?^\1$", "", text, flags=re.M | re.S)

    for link in re.findall(r"\]\((?!https://|#)([^)]+)\)", text):
        assert (ROOT / link).is_file(), link
    assert "INSERT CONTACT METHOD" not in text
    assert "security/advisories/new" in text or name == "CONTRIBUTING.md"


def test_the_issue_forms_are_complete() -> None:
    folder = ROOT / ".github" / "ISSUE_TEMPLATE"
    forms = [path for path in folder.glob("*.yml") if path.name != "config.yml"]
    assert len(forms) == 2
    for path in forms:
        form = yaml.safe_load(path.read_text(encoding="utf-8"))
        for key in ("name", "description", "labels"):
            assert form[key], f"{path.name}: {key}"
        assert any(part["type"] == "textarea" for part in form["body"]), path.name
    assert (ROOT / ".github" / "pull_request_template.md").is_file()
