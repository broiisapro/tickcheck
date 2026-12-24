"""Configs load from YAML and TOML, and every mistake is reported by name."""

from pathlib import Path

import pytest

from tickcheck.config import Config, load_config
from tickcheck.model import ConfigError
from tickcheck.runner import plan

YAML = """
kind: trades
columns:
  ts: timestamp
  price: px
ts_unit: us
checks:
  nonpositive_values:
  sequence_gaps:
    severity: warn
    params:
      by_channel: true
"""

TOML = """
kind = "trades"
ts_unit = "us"

[columns]
ts = "timestamp"
price = "px"

[checks.nonpositive_values]

[checks.sequence_gaps]
severity = "warn"
params = { by_channel = true }
"""


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def test_yaml_toml_and_dict_give_the_same_config(tmp_path: Path) -> None:
    from_yaml = load_config(write(tmp_path, "checks.yaml", YAML))
    from_toml = load_config(str(write(tmp_path, "checks.toml", TOML)))
    from_dict = load_config(
        {
            "kind": "trades",
            "columns": {"ts": "timestamp", "price": "px"},
            "ts_unit": "us",
            "checks": {
                "nonpositive_values": None,
                "sequence_gaps": {"severity": "warn", "params": {"by_channel": True}},
            },
        }
    )
    assert from_yaml == from_toml == from_dict
    assert from_yaml.checks["nonpositive_values"].severity == "error"
    assert from_yaml.checks["sequence_gaps"].severity == "warn"
    assert from_yaml.checks["sequence_gaps"].params == {"by_channel": True}


def test_a_config_object_is_returned_unchanged() -> None:
    config = Config(kind="bars")
    assert load_config(config) is config


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("kind: trades\nkindd: quotes\n", "unknown key 'kindd'"),
        (
            "kind: trades\nchecks:\n  stale_quotes:\n    sevrity: warn\n",
            "unknown key 'sevrity' in checks.stale_quotes",
        ),
        ("checks: {}\n", "missing key 'kind'"),
        ("kind: trade\n", "kind: "),
        ("kind: trades\nts_unit: minutes\n", "ts_unit: "),
        ("kind: trades\nchecks:\n  a:\n    severity: fatal\n", "checks.a.severity: "),
        ("kind: trades\ncolumns:\n  bid: b\n", "columns: 'bid' is not a column of trades"),
    ],
)
def test_mistakes_are_named(tmp_path: Path, text: str, expected: str) -> None:
    path = write(tmp_path, "checks.yaml", text)
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert expected in str(caught.value)
    assert "checks.yaml" in str(caught.value)


def test_every_mistake_is_listed_at_once() -> None:
    with pytest.raises(ConfigError) as caught:
        load_config({"kind": "trades", "one": 1, "two": 2})
    assert "'one'" in str(caught.value)
    assert "'two'" in str(caught.value)


def test_a_repeated_yaml_key_is_refused(tmp_path: Path) -> None:
    """YAML parsers usually keep the last one, which would drop a check without a word."""
    text = "kind: trades\nchecks:\n  a: {severity: warn}\n  a: {severity: info}\n"
    with pytest.raises(ConfigError, match=r"'a' appears twice"):
        load_config(write(tmp_path, "checks.yaml", text))


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("checks.json", "{}", ".yaml, .yml or .toml"),
        ("checks.yaml", "- just\n- a list\n", "keys and values"),
        ("checks.yaml", "", "keys and values"),
        ("checks.yaml", "kind: [trades\n", "not valid YAML"),
        ("checks.toml", "kind = \n", "not valid TOML"),
    ],
)
def test_unreadable_files(tmp_path: Path, name: str, text: str, expected: str) -> None:
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, name, text))
    assert expected in str(caught.value)


def test_missing_and_undecodable_files(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"nope\.yaml"):
        load_config(tmp_path / "nope.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_bytes(b"kind: \xff\xfe")
    with pytest.raises(ConfigError, match="UTF-8"):
        load_config(bad)


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"kind": "trades", "kindd": "quotes"}, "Did you mean 'kind'?"),
        (
            {"kind": "trades", "checks": {"outlier_prints": {"severty": "warn"}}},
            "unknown key 'severty' in checks.outlier_prints. Did you mean 'severity'?",
        ),
        (
            {"kind": "trades", "sessions": {"calendar": "XNYS", "calendr": "XNYS"}},
            "unknown key 'calendr' in sessions. Did you mean 'calendar'?",
        ),
        (
            {"kind": "trades", "sessions": {"calendr": "XNYS"}},
            "unknown key 'calendr' in sessions. Did you mean 'calendar'?",
        ),
    ],
)
def test_unknown_key_suggests_a_field(config: dict, expected: str) -> None:
    with pytest.raises(ConfigError) as caught:
        load_config(config)
    assert expected in str(caught.value)


def test_unknown_check_parameter_suggests_a_field() -> None:
    with pytest.raises(ConfigError) as caught:
        plan({"kind": "trades", "checks": {"outlier_prints": {"params": {"windw": 10}}}})
    assert "checks.outlier_prints.params: unknown key 'windw'. Did you mean 'window'?" in str(
        caught.value
    )


def test_unknown_key_without_a_close_field_has_no_hint() -> None:
    with pytest.raises(ConfigError) as caught:
        load_config({"kind": "trades", "zzzzzz": 1})
    assert str(caught.value) == "config: unknown key 'zzzzzz'"
