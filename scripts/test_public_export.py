"""Public code snapshots must exclude runtime files, even if tracked."""
from pathlib import Path
import subprocess

import pytest

from scripts.export_release import check_public_export_data_policy
from scripts.prepare_public_export import excluded, export_paths, sanitize_text_files


PRIVATE_FILES = (
    "apps/blind-listen/.data/responses.jsonl",
    "apps/blind-listen/.data/private.db",
    ".env.production.local",
    "apps/web/.env.production.local",
    "spaces/grader/audit-private.jsonl",
    "spaces/grader/SEALED/answers.json",
    "spaces/grader/key_eval_public.jsonl.enc",
    "spaces/grader/sealed-key.json",
    "spaces/grader/dev.env.staging.local",
    "apps/web/.algophony/staging/answers.json",
)


@pytest.mark.parametrize("name", PRIVATE_FILES)
def test_runtime_files_blocked_in_both_export_and_hygiene(tmp_path: Path, name: str):
    assert excluded(name)
    (tmp_path / ".algophony-public-export").touch()
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    assert any(name in issue for issue in check_public_export_data_policy(tmp_path))


def test_only_indexed_source_files_and_no_symlinks(tmp_path: Path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for name in (*PRIVATE_FILES, "scripts/tool.py", ".env.example"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    (tmp_path / "scripts/link.py").symlink_to(tmp_path / ".env.production.local")
    subprocess.run(["git", "add", "-f", "."], cwd=tmp_path, check=True)
    (tmp_path / "scripts/local.py").touch()
    assert export_paths(tmp_path) == [".env.example", "scripts/tool.py"]


def test_archive_requires_inventory_and_reapplies_denylist(tmp_path: Path):
    with pytest.raises(ValueError, match="inventory"):
        export_paths(tmp_path)
    (tmp_path / "README.md").touch()
    (tmp_path / ".env.production.local").touch()
    (tmp_path / ".algophony-export-files").write_text("README.md\n.env.production.local\n")
    assert export_paths(tmp_path) == ["README.md"]


def test_home_path_sanitization_preserves_item_schema(tmp_path: Path):
    schema = Path(__file__).resolve().parents[1] / "schemas/algophony-test-item.schema.json"
    exported = tmp_path / schema.name
    exported.write_bytes(schema.read_bytes())
    readme = tmp_path / "README.md"
    readme.write_text("/" + "Users/example-user/sample.wav")
    assert sanitize_text_files(tmp_path, dry_run=False) == ["README.md"]
    assert readme.read_text() == "$HOME/sample.wav"
    assert exported.read_bytes() == schema.read_bytes()
