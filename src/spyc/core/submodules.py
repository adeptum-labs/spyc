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


from collections.abc import Iterable
from dataclasses import dataclass, replace

GITLINK = "160000"
MAX_SUBMODULE_DEPTH = 8


# A repository inside the project. `recorded` is the commit the repository
# around it records for it; `path` is relative to the project root, also for
# a submodule inside a submodule. One that was never initialized is only an
# empty directory, with nothing to list.
@dataclass(frozen=True)
class Submodule:
    path: str
    name: str
    url: str | None
    recorded: str
    checked_out: bool

    def within(self, prefix: str) -> "Submodule":
        return replace(self, path=f"{prefix}/{self.path}")


def parse_gitmodules(output: str) -> dict[str, tuple[str, str | None]]:
    settings: dict[tuple[str, str], str] = {}
    for record in filter(None, output.split("\0")):
        key, _, value = record.partition("\n")
        name, _, setting = key.removeprefix("submodule.").rpartition(".")
        settings[name, setting] = value
    return {path: (name, settings.get((name, "url"))) for (name, setting), path in settings.items()
            if setting == "path"}


def gitlinks(staged: Iterable[tuple[str, str, str]]) -> dict[str, str]:
    return {path: oid for path, mode, oid in staged if mode == GITLINK}


def submodule_of(path: str, submodules: Iterable[Submodule]) -> Submodule | None:
    return max((submodule for submodule in submodules if path.startswith(f"{submodule.path}/")),
               key=lambda submodule: len(submodule.path), default=None)
