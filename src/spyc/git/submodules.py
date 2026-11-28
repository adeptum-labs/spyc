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



from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from spyc.core.submodules import Submodule, submodule_of
from spyc.git.diff import Diff
from spyc.git.repository import Git
from spyc.git.status import SubmoduleChange


# The commit checked out in a submodule that is not the one recorded for it,
# and how far apart the two are.
@dataclass(frozen=True)
class SubmoduleState:
    commit: str
    ahead: int
    behind: int


@dataclass(frozen=True)
class ProjectStatus:
    files: dict[str, str]
    submodules: dict[str, SubmoduleState]


# The repository of the project and those of the submodules checked out in it.
# A path of the project belongs to the innermost one that holds it, and git is
# asked about it there, with the path made relative to that repository.
class Repositories:
    def __init__(self, root: Path, submodules: Iterable[Submodule] = ()) -> None:
        self.root, self.main = root, Git(root)
        self.submodules = tuple(submodules)
        self._checked_out = tuple(submodule for submodule in self.submodules if submodule.checked_out)
        self._inner = {submodule.path: Git(root / submodule.path) for submodule in self._checked_out}

    def resolve(self, path: str) -> tuple[Git, str, Submodule | None]:
        submodule = submodule_of(path, self._checked_out)
        if submodule is None:
            return self.main, path, None
        return self._inner[submodule.path], path[len(submodule.path) + 1:], submodule

    def git_of(self, submodule: str | None) -> Git:
        return self.main if submodule is None else self._inner[submodule]

    def inner(self) -> list[tuple[str, Git]]:
        return list(self._inner.items())

    def working_diff(self, untracked: Sequence[str]) -> Diff | None:
        return self.main.working_diff(untracked, self.inner())

    # A submodule whose files changed shows through those files, so it is
    # listed itself only when another commit is checked out in it.
    def status(self) -> ProjectStatus | None:
        found = self.main.status_with_submodules()
        if found is None:
            return None
        files, changes = found
        for prefix, git in self._inner.items():
            inner = git.status_with_submodules()
            if inner is not None:
                files.update((f"{prefix}/{path}", code) for path, code in inner[0].items())
                changes.update((f"{prefix}/{path}", change) for path, change in inner[1].items())
        for path, change in changes.items():
            if path in self._inner and not change.moved:
                files.pop(path, None)
        states = {path: state for path, change in changes.items()
                  if change.moved and (state := self._state(path, change)) is not None}
        return ProjectStatus(files, states)

    def _state(self, path: str, change: SubmoduleChange) -> SubmoduleState | None:
        git = self._inner.get(path)
        commit = None if git is None else git.head()
        if commit is None:
            return None
        ahead, behind = git.ahead_behind(change.recorded, commit) or (0, 0)
        return SubmoduleState(commit, ahead, behind)
