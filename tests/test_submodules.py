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

from repos import git, make_superproject, write_files
from spyc.core.file_index import build_index
from spyc.core.project import find_root
from spyc.core.submodules import Submodule, parse_gitmodules, submodule_of
from spyc.core.tree_model import Entry, TreeModel
from spyc.git.diff import parse_diff
from spyc.git.ref_source import GitRefSource
from spyc.git.repository import Git
from spyc.git.status import SubmoduleChange, parse_submodule_changes
from spyc.git.submodules import Repositories, SubmoduleState


@pytest.fixture
def superproject(tmp_path):
    return make_superproject(tmp_path)


def paths_of(submodules):
    return [(submodule.path, submodule.checked_out) for submodule in submodules]


def test_the_files_of_checked_out_submodules_are_listed_with_their_paths(superproject):
    index = build_index(superproject)
    assert {"s.py", "vendor/lib/a.txt", "vendor/lib/src/lib.py", "vendor/lib/deps/nested/n.txt"} <= set(index.paths)
    assert not any(path.startswith("ext/other") for path in index.paths)
    assert paths_of(index.submodules) == [("ext/other", False), ("vendor/lib", True), ("vendor/lib/deps/nested", True)]


def test_a_submodule_knows_its_name_address_and_recorded_commit(superproject):
    lib = next(found for found in build_index(superproject).submodules if found.path == "vendor/lib")
    assert lib.name == "vendor/lib"
    assert lib.url.endswith("/lib")
    assert lib.recorded == git(superproject, "rev-parse", "HEAD:vendor/lib").strip()


def test_the_submodules_are_known_when_ignored_files_are_shown(superproject):
    index = build_index(superproject, show_ignored=True)
    assert "vendor/lib/a.txt" in index.paths
    assert [path for path, _ in paths_of(index.submodules)] == ["ext/other", "vendor/lib", "vendor/lib/deps/nested"]


def test_gitmodules_names_may_hold_dots():
    output = "submodule.a.b.path\nlibs/ab\0submodule.a.b.url\nhttps://example.com/ab.git\0submodule.c.path\nc\0"
    assert parse_gitmodules(output) == {"libs/ab": ("a.b", "https://example.com/ab.git"), "c": ("c", None)}


def test_a_path_belongs_to_the_innermost_submodule_that_holds_it():
    outer, inner = Submodule("lib", "lib", None, "1", True), Submodule("lib/deps/n", "n", None, "2", True)
    assert submodule_of("lib/deps/n/x.py", [outer, inner]) == inner
    assert submodule_of("lib/x.py", [outer, inner]) == outer
    assert submodule_of("library/x.py", [outer, inner]) is None


def test_a_submodule_is_a_directory_of_its_own_even_when_empty_and_is_never_folded():
    lib, empty = Submodule("third/lib", "lib", None, "1", True), Submodule("ext/other", "other", None, "2", False)
    model = TreeModel(["third/lib/src/x.py", "a.py"], [lib, empty])
    assert [entry.name for entry in model.children("")] == ["ext", "third", "a.py"]
    assert model.children("third") == [Entry("lib", "third/lib", True, lib)]
    assert model.children("third/lib") == [Entry("src", "third/lib/src", True)]
    assert model.children("ext") == [Entry("other", "ext/other", True, empty)]
    assert model.children("ext/other") == []


def test_the_submodule_field_of_the_status_says_what_changed():
    line = "1 .M SCMU 160000 160000 160000 " + "a" * 40 + " " + "b" * 40 + " vendor/lib"
    plain = "1 .M N... 100644 100644 100644 " + "c" * 40 + " " + "c" * 40 + " README.md"
    assert parse_submodule_changes(f"{line}\0{plain}\0") == {"vendor/lib": SubmoduleChange("b" * 40, True, True, True)}


def test_changed_files_in_a_submodule_have_their_project_paths(superproject):
    (superproject / "vendor/lib/a.txt").write_text("changed\n")
    write_files(superproject, {"vendor/lib/deps/nested/new.txt": "x"})
    status = Repositories(superproject, build_index(superproject).submodules).status()
    assert status.files == {"vendor/lib/a.txt": "M", "vendor/lib/deps/nested/new.txt": "?"}
    assert status.submodules == {}


def test_a_submodule_at_another_commit_says_how_far_it_moved(superproject):
    lib = superproject / "vendor/lib"
    (lib / "a.txt").write_text("two\n")
    git(lib, "commit", "-qam", "Two")
    status = Repositories(superproject, build_index(superproject).submodules).status()
    assert status.files == {"vendor/lib": "M"}
    assert status.submodules == {"vendor/lib": SubmoduleState(git(lib, "rev-parse", "HEAD").strip(), 1, 0)}


def test_git_is_asked_in_the_repository_that_holds_the_path(superproject):
    repositories = Repositories(superproject, build_index(superproject).submodules)
    git_of, relative, submodule = repositories.resolve("vendor/lib/deps/nested/n.txt")
    assert (git_of.root, relative, submodule.path) == (superproject / "vendor/lib/deps/nested", "n.txt",
                                                       "vendor/lib/deps/nested")
    assert repositories.resolve("s.py")[:2] == (repositories.main, "s.py")
    assert repositories.resolve("ext/other/o.txt")[:2] == (repositories.main, "ext/other/o.txt")
    git_of, relative, _ = repositories.resolve("vendor/lib/a.txt")
    assert len(git_of.blame(relative)) == 1


def test_the_changes_hold_those_of_each_submodule_and_the_commits_it_moved_by(superproject):
    lib = superproject / "vendor/lib"
    (lib / "src/lib.py").write_text("def lib():\n    return 2\n")
    git(lib, "commit", "-qam", "Return two")
    (lib / "a.txt").write_text("dirty\n")
    diff = Repositories(superproject, build_index(superproject).submodules).working_diff([])
    files = {file.path: file for file in diff.files}
    assert set(files) == {"vendor/lib", "vendor/lib/a.txt"}
    pointer = files["vendor/lib"]
    assert pointer.status == "submodule" and pointer.additions == 1
    assert [line.text for line in pointer.lines if line.kind == "commit"] == ["> Return two"]


def test_the_log_of_a_submodule_is_parsed_into_its_commits():
    diff = parse_diff("Submodule lib 1234567..89abcde:\n  > Newer\n  < Dropped\n"
                      "Submodule new 0000000...1111111 (new submodule)\n"
                      "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n")
    lib, new, plain = diff.files
    assert (lib.path, lib.status, lib.additions, lib.deletions) == ("lib", "submodule", 1, 1)
    assert [(line.kind, line.text) for line in lib.lines] == [
        ("note", "1234567..89abcde"), ("commit", "> Newer"), ("commit", "< Dropped")]
    assert [line.text for line in new.lines] == ["0000000...1111111 (new submodule)"]
    assert plain.path == "x.py" and plain.additions == 1


def test_a_branch_shows_its_submodules_at_the_commits_it_records(superproject):
    lib = superproject / "vendor/lib"
    (lib / "a.txt").write_text("branch\n")
    git(lib, "commit", "-qam", "Branch change")
    git(superproject, "checkout", "-q", "-b", "feature")
    git(superproject, "commit", "-qam", "Move lib")
    git(superproject, "checkout", "-q", "-")
    git(lib, "checkout", "-q", "HEAD~1")
    source = GitRefSource(Git(superproject), git(superproject, "rev-parse", "feature").strip(), "feature")
    try:
        index = source.list_files(False, 100)
        assert "vendor/lib/deps/nested/n.txt" in index.paths
        assert paths_of(index.submodules) == [("ext/other", False), ("vendor/lib", True),
                                              ("vendor/lib/deps/nested", True)]
        assert source.read("vendor/lib/a.txt", 100) == b"branch\n"
        assert source.document("vendor/lib/deps/nested/n.txt").text == "nested"
        assert source.commit_of("vendor/lib") == git(superproject, "rev-parse", "feature:vendor/lib").strip()
        assert (lib / "a.txt").read_text() == "a\n"
    finally:
        source.close()


def test_a_path_inside_a_submodule_opens_the_project_around_it(superproject):
    assert find_root(superproject / "vendor/lib/deps/nested/n.txt") == superproject.resolve()
