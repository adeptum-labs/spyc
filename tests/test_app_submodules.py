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



import pytest
from textual.widgets import OptionList

from repos import git, make_superproject
from spyc.app import SpycApp
from spyc.screens.changes import ChangesScreen
from spyc.state import StateStore
from spyc.widgets.code_view import CodeView
from spyc.widgets.diff_view import DiffView
from spyc.widgets.file_tree import FileTree
from spyc.widgets.overview_pane import OverviewPane
from spyc.widgets.status_bar import StatusBar
from waiting import until

SIZE = (140, 40)


@pytest.fixture
def superproject(tmp_path):
    return make_superproject(tmp_path / "repos")


def make_app(root, tmp_path):
    return SpycApp(root, None, StateStore(tmp_path / "state.json"))


async def ready(pilot):
    await pilot.app.workers.wait_for_complete()
    await pilot.pause()


def label_of(app, path):
    tree = app.query_one(FileTree)
    tree.reveal(path)
    nodes = [tree.root]
    while nodes:
        node = nodes.pop()
        if node.data is not None and node.data.path == path:
            return str(node.label)
        nodes.extend(node.children)
    return None


def short(root, revision):
    return git(root, "rev-parse", "--short=7", revision).strip()


async def test_a_submodule_is_marked_with_its_commit_and_one_not_checked_out_says_so(superproject, tmp_path):
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        assert label_of(app, "vendor/lib") == f"lib ⧉ {short(superproject, 'HEAD:vendor/lib')}"
        assert label_of(app, "ext/other") == "other ⧉ not checked out"
        assert label_of(app, "vendor/lib/deps/nested/n.txt") == "n.txt"


async def test_a_submodule_at_another_commit_shows_how_far_it_moved(superproject, tmp_path):
    lib = superproject / "vendor/lib"
    (lib / "a.txt").write_text("two\n")
    git(lib, "commit", "-qam", "Two")
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: label_of(app, "vendor/lib") == f"lib ⧉ {short(lib, 'HEAD')} ↑1")
        assert label_of(app, "vendor") == "vendor M"
        overview = app.query_one(OverviewPane).query_one("#git").render().plain
        assert "3 submodules (1 moved)" in overview


async def test_a_changed_file_in_a_submodule_is_marked_in_the_tree_and_its_lines(superproject, tmp_path):
    (superproject / "vendor/lib/a.txt").write_text("a\nmore\n")
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: label_of(app, "vendor/lib/a.txt") == "a.txt M")
        app.open_file("vendor/lib/a.txt")
        await ready(pilot)
        code = app.query_one(CodeView)
        await until(pilot, lambda: "▎" in code.render_line(1).text)
        assert "▎" not in code.render_line(0).text
        assert app.query_one(StatusBar).text.startswith("vendor/lib/a.txt")
        assert "in vendor/lib" in app.query_one(StatusBar).text


async def test_blame_in_a_submodule_comes_from_its_own_history(superproject, tmp_path):
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        app.open_file("vendor/lib/deps/nested/n.txt")
        await ready(pilot)
        await pilot.press("b")
        code = app.query_one(CodeView)
        await until(pilot, lambda: bool(code.blame))
        assert code.blame[0].hash == git(superproject / "vendor/lib/deps/nested", "rev-parse", "HEAD").strip()


async def test_the_changes_hold_those_inside_submodules(superproject, tmp_path):
    (superproject / "vendor/lib/a.txt").write_text("changed\n")
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        await pilot.press("g")
        await until(pilot, lambda: isinstance(app.screen, ChangesScreen) and app.screen.query_one(DiffView).rows)
        rows = app.screen.query_one(DiffView).rows
        assert any(row.kind == "file" and row.path == "vendor/lib/a.txt" for row in rows)


async def test_the_overview_lists_the_submodules_and_enter_shows_one_in_the_tree(superproject, tmp_path):
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        options = app.query_one(OverviewPane).query_one("#submodules", OptionList)
        prompts = [options.get_option_at_index(index).prompt.plain for index in range(options.option_count)]
        assert [prompt.split()[0] for prompt in prompts] == ["ext/other", "vendor/lib", "vendor/lib/deps/nested"]
        assert "not checked out" in prompts[0]
        options.focus()
        options.highlighted = 1
        await pilot.press("enter")
        await pilot.pause()
        tree = app.query_one(FileTree)
        assert tree.has_focus and tree.cursor_node.data.path == "vendor/lib"


async def test_capital_s_enters_the_submodule_of_the_open_file_and_leaves_it_again(superproject, tmp_path):
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        app.open_file("vendor/lib/src/lib.py", 2)
        await ready(pilot)
        await pilot.press("S")
        await ready(pilot)
        code = app.query_one(CodeView)
        await until(pilot, lambda: code.display_path == "src/lib.py")
        assert app.project_root == superproject / "vendor/lib"
        assert app.sub_title.startswith(f"{superproject} › vendor/lib")
        assert [submodule.path for submodule in app.overview.submodules] == ["deps/nested"]
        await pilot.press("S")
        await ready(pilot)
        await until(pilot, lambda: code.display_path == "vendor/lib/src/lib.py")
        assert app.project_root == superproject
        assert app.sub_title.startswith(str(superproject)) and "›" not in app.sub_title


async def test_capital_s_on_a_submodule_in_the_tree_enters_it(superproject, tmp_path):
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        tree = app.query_one(FileTree)
        tree.reveal("ext/other")
        tree.focus()
        await pilot.press("S")
        assert app.project_root == superproject
        tree.reveal("vendor/lib")
        await pilot.press("S")
        await ready(pilot)
        assert app.project_root == superproject / "vendor/lib"
        await pilot.press("S")
        await ready(pilot)
        assert app.project_root == superproject
        await until(pilot, lambda: tree.cursor_node is not None and tree.cursor_node.data.path == "vendor/lib")


async def test_enter_on_a_moved_submodule_in_the_changes_shows_it_in_the_tree(superproject, tmp_path):
    lib = superproject / "vendor/lib"
    (lib / "a.txt").write_text("two\n")
    git(lib, "commit", "-qam", "Two")
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        await pilot.press("g")
        await until(pilot, lambda: isinstance(app.screen, ChangesScreen) and app.screen.query_one(DiffView).rows)
        view = app.screen.query_one(DiffView)
        assert [row.text for row in view.rows if row.kind == "commit"] == ["> Two"]
        view.cursor_row = next(index for index, row in enumerate(view.rows) if row.kind == "commit")
        await pilot.press("enter")
        await pilot.pause()
        tree = app.query_one(FileTree)
        assert len(app.screen_stack) == 1 and tree.cursor_node.data.path == "vendor/lib"


async def test_capital_s_on_a_file_of_a_submodule_in_the_tree_enters_that_submodule(superproject, tmp_path):
    app = make_app(superproject, tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        tree = app.query_one(FileTree)
        tree.reveal("vendor/lib/deps/nested/n.txt")
        tree.focus()
        await pilot.press("S")
        await ready(pilot)
        assert app.project_root == superproject / "vendor/lib/deps/nested"
