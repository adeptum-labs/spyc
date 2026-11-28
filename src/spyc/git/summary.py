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


from dataclasses import dataclass

from rich.text import Text

from spyc.core.printable import printable
from spyc.core.timeago import age
from spyc.git.log import Commit


@dataclass(frozen=True)
class GitSummary:
    branch: str | None
    changed: int
    last: Commit | None
    submodules: int = 0
    moved: int = 0


def summary_text(summary: GitSummary, now: float) -> Text:
    text = Text()
    text.append(printable(summary.branch or "(no branch)"), style="bold green")
    text.append(" · ")
    text.append(f"{summary.changed} changed" if summary.changed else "clean", style="yellow" if summary.changed else "")
    text.append(" · ")
    if summary.last is None:
        text.append("no commits yet", style="dim")
    else:
        last = summary.last
        text.append(f"last: {last.short} {age(now - last.timestamp)} {printable(last.author)} {printable(last.subject)}")
    if summary.submodules:
        noun = "submodule" if summary.submodules == 1 else "submodules"
        text.append(f" · {summary.submodules} {noun}")
        if summary.moved:
            text.append(f" ({summary.moved} moved)", style="yellow")
    return text
