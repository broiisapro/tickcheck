"""The contributor files, and the walk through adding a check."""

import importlib.util
import re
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


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("tests/tick/test_generated.py", "CASES = {"),
        ("tests/core/test_synth.py", "NAMES = {"),
        ("tickcheck/synth/inject_common.py", 'marks["outlier_prints"] = prices'),
        ("README.md", "## Checks"),
        ("docs/guide/streaming.md", "## What stays in memory"),
        ("examples/trades_checks.yaml", "checks:"),
        ("docs/_scores.py", "def main("),
    ],
)
def test_the_places_the_guide_points_to_are_there(path: str, line: str) -> None:
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()

    assert any(found.strip().startswith(line) for found in lines), line
    assert f"`{path}`" in GUIDE or path.split("/")[-1] in GUIDE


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
