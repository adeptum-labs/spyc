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


from rich.text import Text
from textual.binding import Binding
from textual.message import Message
from textual.widgets import Tree
from textual.widgets.tree import TreeNode

from spyc.core.printable import printable
from spyc.core.tree_model import Entry, TreeModel
from spyc.coverage.text import percent_style, percent_text
from spyc.git.status import rollup
from spyc.git.submodules import SubmoduleState

STATUS_STYLES = {"M": "yellow", "A": "green", "D": "red", "R": "cyan", "?": "bright_black", "U": "bold red"}
SUBMODULE_MARK = "⧉"
SHORT_COMMIT = 7


class FileTree(Tree[Entry]):
    BINDINGS = [
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
        Binding("right", "open_directory", show=False),
        Binding("left", "close_directory", show=False),
    ]

    class FileChosen(Message):
        def __init__(self, path: str) -> None:
            super().__init__()
            self.path = path

    def __init__(self, **kwargs) -> None:
        super().__init__("files", **kwargs)
        self.show_root = False
        self.guide_depth = 2
        self._model = TreeModel([])
        self._populated: set[int] = set()
        self._file_status: dict[str, str] = {}
        self._directory_status: dict[str, str] = {}
        self._file_coverage: dict[str, float] = {}
        self._directory_coverage: dict[str, float] = {}
        self._submodule_states: dict[str, SubmoduleState] = {}

    def set_coverage(self, files: dict[str, float], directories: dict[str, float]) -> None:
        self._file_coverage, self._directory_coverage = files, directories
        self._relabel(self.root)

    # The directories can be worked out by the caller, off the UI thread: for
    # a tree with hundreds of thousands of changes it takes seconds.
    def set_status(self, files: dict[str, str], directories: dict[str, str] | None = None,
                   submodules: dict[str, SubmoduleState] | None = None) -> None:
        self._file_status = files
        self._directory_status = rollup(files) if directories is None else directories
        self._submodule_states = submodules or {}
        self._relabel(self.root)

    def _relabel(self, node: TreeNode[Entry]) -> None:
        for child in node.children:
            if child.data is not None:
                child.set_label(self._label(child.data))
            self._relabel(child)

    def _label(self, entry: Entry) -> Text:
        label = Text(printable(entry.name), style="bold" if entry.is_dir else "")
        code = (self._directory_status if entry.is_dir else self._file_status).get(entry.path)
        if code:
            label.append(f" {code}", style=STATUS_STYLES[code])
        percent = (self._directory_coverage if entry.is_dir else self._file_coverage).get(entry.path)
        if percent is not None:
            label.append(f" {percent_text(percent)}", style=percent_style(percent))
        if entry.submodule is not None:
            self._mark_submodule(label, entry)
        return label

    # A submodule shows the commit that is checked out in it, and how far that
    # is from the one recorded for it when they differ.
    def _mark_submodule(self, label: Text, entry: Entry) -> None:
        submodule = entry.submodule
        if not submodule.checked_out:
            label.append(f" {SUBMODULE_MARK} not checked out", style="dim")
            return
        state = self._submodule_states.get(entry.path)
        label.append(f" {SUBMODULE_MARK} {(state.commit if state else submodule.recorded)[:SHORT_COMMIT]}", style="dim")
        if state is not None:
            label.append(f" {moved_text(state)}", style="yellow")

    def load(self, model: TreeModel) -> None:
        self._model = model
        self._populated.clear()
        self.clear()
        self._populate(self.root)
        self.root.expand()
        if self.root.children:
            self.cursor_line = 0

    # Children are added when a directory is first opened, so a project with
    # hundreds of thousands of files costs only the rows that are visible.
    def _populate(self, node: TreeNode[Entry]) -> None:
        if node.id in self._populated:
            return
        self._populated.add(node.id)
        for entry in self._model.children(node.data.path if node.data else ""):
            if entry.is_dir:
                node.add(self._label(entry), data=entry, allow_expand=True)
            else:
                node.add_leaf(self._label(entry), data=entry)

    def on_tree_node_expanded(self, event: Tree.NodeExpanded[Entry]) -> None:
        self._populate(event.node)

    def on_tree_node_selected(self, event: Tree.NodeSelected[Entry]) -> None:
        if event.node.data is not None and not event.node.data.is_dir:
            self.post_message(self.FileChosen(event.node.data.path))

    def reveal(self, path: str) -> None:
        node: TreeNode[Entry] | None = self.root
        for directory in self._model.directories_above(path):
            node = self._child(node, directory.path)
            if node is None:
                return
            self._populate(node)
            node.expand()
        target = self._child(node, path)
        if target is not None:
            if target.allow_expand:
                self._populate(target)
                target.expand()
            # The visible lines are rebuilt lazily; the cursor needs the new line numbers.
            self._tree_lines
            self.move_cursor(target)

    @staticmethod
    def _child(node: TreeNode[Entry], path: str) -> TreeNode[Entry] | None:
        return next((child for child in node.children if child.data is not None and child.data.path == path), None)

    def action_open_directory(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.allow_expand and not node.is_expanded:
            node.expand()
        elif node.is_expanded and node.children:
            self.action_cursor_down()

    def action_close_directory(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.allow_expand and node.is_expanded:
            node.collapse()
        elif node.parent is not None and node.parent is not self.root:
            self.move_cursor(node.parent)


def moved_text(state: SubmoduleState) -> str:
    parts = [f"↑{state.ahead}" if state.ahead else "", f"↓{state.behind}" if state.behind else ""]
    return "".join(parts) or "moved"
