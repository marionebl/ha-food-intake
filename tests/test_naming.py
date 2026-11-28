"""The project was renamed; the old name must not survive anywhere."""

from __future__ import annotations

from pathlib import Path
import subprocess

ROOT = Path(__file__).parent.parent
OLD = "kal" + "orien"


def _tracked_and_untracked() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.split("\n")
    return [ROOT / p for p in out if p]


def test_old_name_is_in_no_path() -> None:
    assert [str(p) for p in _tracked_and_untracked() if OLD in str(p.relative_to(ROOT)).lower()] == []


def test_old_name_is_in_no_file() -> None:
    hits = [
        str(p.relative_to(ROOT))
        for p in _tracked_and_untracked()
        if OLD in p.read_text(errors="ignore").lower()
    ]
    assert hits == []


def test_domain_directory_has_the_new_name() -> None:
    assert (ROOT / "custom_components" / "food_intake").is_dir()
    assert not (ROOT / "custom_components" / OLD).exists()
