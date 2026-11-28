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


import errno
import os
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from spyc.core.document import FILE_LIMIT, Document, document_of, oversized
from spyc.core.file_index import FileIndex
from spyc.core.source import FileStamp
from spyc.core.submodules import GITLINK, MAX_SUBMODULE_DEPTH, Submodule, parse_gitmodules
from spyc.git.repository import Git, git_environment

READ_TIMEOUT_SECONDS = 10.0


# `repository` is the submodule the file is in, "" for the project itself.
@dataclass(frozen=True)
class TreeEntry:
    oid: str
    size: int
    repository: str = ""


@dataclass
class Listing:
    entries: dict[str, TreeEntry] = field(default_factory=dict)
    submodules: list[Submodule] = field(default_factory=list)


# Only blobs are files: a submodule is listed as a commit and has no content here.
# A link is a blob too, and its content is the path it points to.
def parse_tree(output: str) -> dict[str, TreeEntry]:
    entries = {}
    for record in filter(None, output.split("\0")):
        meta, _, path = record.partition("\t")
        fields = meta.split()
        if len(fields) == 4 and fields[1] == "blob":
            entries[path] = TreeEntry(fields[2], int(fields[3]))
    return entries


def parse_gitlinks(output: str) -> dict[str, str]:
    links = {}
    for record in filter(None, output.split("\0")):
        meta, _, path = record.partition("\t")
        fields = meta.split()
        if len(fields) >= 3 and fields[0] == GITLINK:
            links[path] = fields[2]
    return links


# The files of one commit, read with git alone: the working tree, the index and
# HEAD are never touched, and the commit is fixed so that the view cannot move
# when the branch does. A submodule shows the commit recorded for it, read from
# the repository checked out at its place when that has the commit. The
# contents come through one long-lived `cat-file --batch` per repository,
# which is started when first needed and again if it dies.
class GitRefSource:
    editable = False

    def __init__(self, git: Git, commit: str, ref: str) -> None:
        self._git, self.root, self.commit, self.ref = Git(git.root, offline=True), git.root, commit, ref
        self._listing: Listing | None = None
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._lock = threading.Lock()

    def list_files(self, show_ignored: bool, limit: int) -> FileIndex:
        listing = self._list()
        paths = sorted(listing.entries)
        submodules = tuple(sorted(listing.submodules, key=lambda submodule: submodule.path))
        return FileIndex(self.root, tuple(paths[:limit]), len(paths) > limit, submodules)

    def read(self, path: str, limit: int) -> bytes | None:
        entry = self._tree().get(path)
        return None if entry is None or entry.size > limit else self._blob(entry)

    def stamp(self, path: str) -> FileStamp | None:
        entry = self._tree().get(path)
        return None if entry is None else FileStamp((entry.oid,), entry.size)

    def document(self, path: str) -> Document:
        entry = self._tree().get(path)
        if entry is None:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), path)
        if entry.size > FILE_LIMIT:
            return oversized(Path(path), entry.size, 0.0)
        data = self._blob(entry)
        if data is None:
            raise OSError(errno.EIO, "Could not read the file from git", path)
        return document_of(Path(path), data, 0.0)

    def commit_of(self, submodule: str) -> str | None:
        return next((found.recorded for found in self._list().submodules if found.path == submodule), None)

    def close(self) -> None:
        with self._lock:
            self._stop()

    def _tree(self) -> dict[str, TreeEntry]:
        return self._list().entries

    # The listing runs outside the lock: it can take seconds on a big repository,
    # and whoever wants to close the source or read a file must not wait for it.
    def _list(self) -> Listing:
        with self._lock:
            listing = self._listing
        if listing is None:
            listing = Listing()
            if not self._list_commit(self._git, self.commit, "", listing, MAX_SUBMODULE_DEPTH):
                return listing
            with self._lock:
                self._listing = listing
        return listing

    def _list_commit(self, git: Git, commit: str, prefix: str, listing: Listing, depth: int) -> bool:
        output = git.run("ls-tree", "-r", "-l", "-z", "--full-tree", commit)
        if output is None:
            return False
        within = f"{prefix}/" if prefix else ""
        listing.entries.update((f"{within}{path}", TreeEntry(entry.oid, entry.size, prefix))
                               for path, entry in parse_tree(output).items())
        links = parse_gitlinks(output)
        configured = parse_gitmodules(git.run("config", "-z", "--blob", f"{commit}:.gitmodules", "--get-regexp",
                                              r"^submodule\.") or "") if links else {}
        for path, oid in sorted(links.items()):
            inner = Git(self.root / f"{within}{path}", offline=True)
            listed = depth > 1 and (self.root / f"{within}{path}" / ".git").exists() and \
                self._list_commit(inner, oid, f"{within}{path}", listing, depth - 1)
            listing.submodules.append(Submodule(f"{within}{path}", *configured.get(path, (path, None)), oid, listed))
        return True

    # A reader that stops answering is killed after a while, so that a stalled git
    # cannot hold the lock, and with it the interface, for good.
    def _blob(self, entry: TreeEntry) -> bytes | None:
        with self._lock:
            for _ in range(2):
                watchdog = threading.Timer(READ_TIMEOUT_SECONDS, self._kill)
                watchdog.start()
                try:
                    return self._request(entry)
                except (OSError, ValueError):
                    self._stop()
                finally:
                    watchdog.cancel()
        return None

    def _kill(self) -> None:
        for process in list(self._processes.values()):
            process.kill()

    def _request(self, entry: TreeEntry) -> bytes | None:
        process = self._processes.get(entry.repository)
        if process is None:
            process = self._processes[entry.repository] = subprocess.Popen(
                ["git", "-C", str(self.root / entry.repository), "cat-file", "--batch"], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=git_environment(offline=True))
        process.stdin.write(f"{entry.oid}\n".encode())
        process.stdin.flush()
        header = process.stdout.readline().split()
        if header[1:] == [b"missing"]:
            return None
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError("unexpected answer from git")
        size = int(header[2])
        data = process.stdout.read(size)
        if len(data) != size:
            raise OSError(errno.EPIPE, "git stopped answering")
        process.stdout.read(1)
        return data

    def _stop(self) -> None:
        processes, self._processes = list(self._processes.values()), {}
        for process in processes:
            process.kill()
            # A reader that died is the usual reason to stop it, and closing its pipes then fails.
            for stream in (process.stdin, process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
            process.wait()
