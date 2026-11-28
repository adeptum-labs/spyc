# spyc is a terminal viewer for browsing code bases.
# Copyright © 2026 Adam Waldenberg, Adeptum AB, Org.nr 559494-1824.
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 3 of the License, or (at your option)
# any later version.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY
# or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License for
# more details.
#
# You should have received a copy of the GNU General Public License along
# with this program. If not, see <https://www.gnu.org/licenses/>.
#
# Website: https://www.adeptum.se
# Contact: info@adeptum.se


import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from spyc.core.submodules import MAX_SUBMODULE_DEPTH, Submodule, gitlinks, parse_gitmodules

MAX_INDEXED_FILES = 200_000
SKIPPED_DIRECTORIES = frozenset({
    ".git", ".hg", ".svn", "node_modules", "target", "build", "dist", "out", "__pycache__",
    ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache", ".gradle", ".idea", ".next",
})
GIT_METADATA = frozenset({".git"})
SYMLINK = "120000"


@dataclass(frozen=True)
class FileIndex:
    root: Path
    paths: tuple[str, ...]
    truncated: bool
    submodules: tuple[Submodule, ...] = ()


# Submodules are found from git also when the ignored files are shown, as the
# walk of the disk cannot tell a submodule from any other directory.
def build_index(root: Path, show_ignored: bool = False, limit: int = MAX_INDEXED_FILES) -> FileIndex:
    listed = _git_files(root, MAX_SUBMODULE_DEPTH)
    paths, submodules = listed if listed is not None else (None, [])
    if paths is None or show_ignored:
        paths = _walk_files(root, limit + 1, GIT_METADATA if show_ignored else SKIPPED_DIRECTORIES)
    return FileIndex(root, tuple(sorted(paths[:limit])), len(paths) > limit, tuple(submodules))


def _git_lines(root: Path, *arguments: str) -> list[str] | None:
    try:
        result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return [path for path in result.stdout.decode("utf-8", errors="replace").split("\0") if path]


# The files of the repository at root and of every submodule that is checked
# out in it, down to the given depth, with the submodules they are in.
def _git_files(root: Path, depth: int) -> tuple[list[str], list[Submodule]] | None:
    listed = _repository_files(root)
    if listed is None:
        return None
    files, links = listed
    submodules = _submodules(root, links)
    for submodule in list(submodules) if depth > 1 else ():
        inner = _git_files(root / submodule.path, depth - 1) if submodule.checked_out else None
        if inner is not None:
            files += (f"{submodule.path}/{path}" for path in inner[0])
            submodules += (nested.within(submodule.path) for nested in inner[1])
    return files, submodules


# `--cached` still lists files deleted from the working tree, and lists a
# conflicted file once per stage, so both are filtered out here. Submodules,
# nested repositories and links to directories are directories, not files.
def _repository_files(root: Path) -> tuple[list[str], dict[str, str]] | None:
    listed = _git_lines(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    deleted = _git_lines(root, "ls-files", "-z", "--deleted")
    staged = _git_lines(root, "ls-files", "-z", "--stage")
    if listed is None or deleted is None or staged is None:
        return None
    entries = [_stage_entry(entry) for entry in staged]
    links = gitlinks(entries)
    gone = set(deleted) | links.keys()
    gone.update(path for path, mode, _ in entries if mode == SYMLINK and (root / path).is_dir())
    return [path for path in dict.fromkeys(listed) if path not in gone and not path.endswith("/")], links


def _stage_entry(entry: str) -> tuple[str, str, str]:
    meta, _, path = entry.partition("\t")
    mode, oid, _ = meta.split(" ", 2)
    return path, mode, oid


def _submodules(root: Path, links: dict[str, str]) -> list[Submodule]:
    if not links:
        return []
    configured = parse_gitmodules("\0".join(_git_lines(root, "config", "-z", "--file", ".gitmodules",
                                                         "--get-regexp", r"^submodule\.") or []))
    return [Submodule(path, *configured.get(path, (path, None)), oid, (root / path / ".git").exists())
            for path, oid in sorted(links.items())]


# Directory symlinks are never entered, so a link back to an ancestor cannot loop.
def _walk_files(root: Path, limit: int, skipped: frozenset[str]) -> list[str]:
    found: list[str] = []
    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = [name for name in subdirectories
                             if name not in skipped and not os.path.islink(os.path.join(directory, name))]
        relative = Path(directory).relative_to(root)
        found.extend((relative / name).as_posix() for name in files)
        if len(found) >= limit:
            break
    return found
