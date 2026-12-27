from pathlib import Path

import pytest

from port_cc_executor.config import resolve_workdir


def test_accepts_a_folder_under_a_root(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert resolve_workdir(str(repo), [tmp_path.resolve()]) == repo.resolve()


def test_accepts_the_root_itself(tmp_path: Path) -> None:
    assert resolve_workdir(str(tmp_path), [tmp_path.resolve()]) == tmp_path.resolve()


@pytest.mark.parametrize("workdir", ["/etc", "relative/path"])
def test_rejects_a_folder_outside_the_roots(tmp_path: Path, workdir: str) -> None:
    with pytest.raises(ValueError):
        resolve_workdir(workdir, [tmp_path.resolve()])


def test_rejects_escaping_with_dot_dot(tmp_path: Path) -> None:
    (tmp_path / "root").mkdir()
    with pytest.raises(ValueError):
        resolve_workdir(
            str(tmp_path / "root" / ".." / "elsewhere"), [(tmp_path / "root").resolve()]
        )


def test_rejects_when_no_root_is_configured(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="none configured"):
        resolve_workdir(str(tmp_path), [])
