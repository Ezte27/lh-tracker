"""LearnHarness scanner: fixtures, skips, warnings, dedupe, read-only."""

import hashlib
from pathlib import Path

from lh_reader import (
    default_learnharness_data_dir,
    resolve_data_dir,
    scan_learnharness,
)
from lh_srs import load_state, main


def _fingerprint_tree(root: Path) -> dict[str, str]:
    digest = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest


def test_scan_finds_session_level_topics_and_skips_propositions(lh_data_dir: Path):
    result = scan_learnharness(lh_data_dir)
    ids = {topic.topic_id for topic in result.topics}
    titles = {topic.title for topic in result.topics}

    assert "chat_bode_teach" in ids
    assert "chat_thevenin_practice" in ids
    assert "legacy_laplace" in ids
    assert "chat_opamp_future" in ids
    assert "src_lab_notes" in ids

    assert "Bode Plots" in " ".join(titles) or "Circuits II - Bode Plots" in titles
    assert "Laplace Transforms" in titles
    assert "Op-Amp Integrators" in titles
    assert "MOSFET Biasing notes" in titles

    # Graph nodes are micro-propositions, not review cards.
    assert "n_bode_corner" not in ids
    assert "n_thevenin" not in ids
    assert result.skipped_propositions >= 3
    assert result.skipped_chains >= 1


def test_scan_warns_on_corrupt_and_unknown_shapes(lh_data_dir: Path):
    result = scan_learnharness(lh_data_dir)
    joined = "\n".join(result.warnings)
    assert "chat_corrupt.json" in joined
    assert "invalid JSON" in joined
    assert "chat_untitled" in joined
    assert "sessions.jsonl" in joined


def test_course_comes_from_field_or_title(lh_data_dir: Path):
    result = scan_learnharness(lh_data_dir)
    by_id = {topic.topic_id: topic for topic in result.topics}
    assert by_id["chat_thevenin_practice"].course == "Circuits II"
    assert by_id["chat_bode_teach"].course == "Circuits II"
    assert by_id["legacy_laplace"].course == "Signals"
    assert by_id["chat_opamp_future"].course == "Electronics"


def test_missing_data_dir_warns_instead_of_crashing(tmp_path: Path):
    result = scan_learnharness(tmp_path / "does-not-exist")
    assert result.topics == []
    assert any("not found" in warning for warning in result.warnings)


def test_resync_does_not_duplicate_cards(lh_data_dir: Path, state_path: Path, capsys):
    args = ["--state", str(state_path), "sync", "--data-dir", str(lh_data_dir)]
    assert main(args) == 0
    first = load_state(state_path)
    first_ids = set(first)
    capsys.readouterr()

    assert main(args) == 0
    second = load_state(state_path)
    assert set(second) == first_ids
    out = capsys.readouterr().out
    assert "Newly added: 0" in out


def test_sync_is_read_only(lh_data_dir: Path, state_path: Path):
    before = _fingerprint_tree(lh_data_dir)
    assert main(["--state", str(state_path), "sync", "--data-dir", str(lh_data_dir)]) == 0
    after = _fingerprint_tree(lh_data_dir)
    assert after == before


def test_manual_add_is_not_duplicated_by_later_sync(lh_data_dir: Path, state_path: Path):
    assert (
        main(
            [
                "--state",
                str(state_path),
                "add",
                "Thevenin Equivalent Practice",
                "--course",
                "Circuits II",
            ]
        )
        == 0
    )
    assert main(["--state", str(state_path), "sync", "--data-dir", str(lh_data_dir)]) == 0
    topics = load_state(state_path)
    matches = [t for t in topics.values() if t.title == "Thevenin Equivalent Practice"]
    assert len(matches) == 1


def test_windows_default_path_uses_appdata():
    path = default_learnharness_data_dir(
        platform="win32",
        environ={"APPDATA": r"C:\Users\Esteban\AppData\Roaming"},
        home=Path("C:/Users/Esteban"),
    )
    assert path == Path(r"C:\Users\Esteban\AppData\Roaming") / "LearnHarness" / "data"


def test_linux_and_macos_fallbacks():
    linux = default_learnharness_data_dir(
        platform="linux",
        environ={},
        home=Path("/home/esteban"),
    )
    assert linux == Path("/home/esteban/.config/LearnHarness/data")

    linux_xdg = default_learnharness_data_dir(
        platform="linux",
        environ={"XDG_CONFIG_HOME": "/custom/config"},
        home=Path("/home/esteban"),
    )
    assert linux_xdg == Path("/custom/config/LearnHarness/data")

    mac = default_learnharness_data_dir(
        platform="darwin",
        environ={},
        home=Path("/Users/esteban"),
    )
    assert mac == Path("/Users/esteban/Library/Application Support/LearnHarness/data")


def test_override_flag_beats_env(tmp_path: Path):
    override = tmp_path / "from-flag"
    env_dir = tmp_path / "from-env"
    resolved = resolve_data_dir(override, environ={"LH_DATA_DIR": str(env_dir)})
    assert resolved == override
    resolved_env = resolve_data_dir(None, environ={"LH_DATA_DIR": str(env_dir)})
    assert resolved_env == env_dir
