import subprocess
import time

import pytest

from codelens import gitclone
from codelens.errors import CodeLensError
from codelens.gitclone import RepoRef, clone, parse_url, remove_tree

from .conftest import wait


@pytest.fixture
def origin(tmp_path):
    """A local repository standing in for GitHub, so tests never use the network."""
    root = tmp_path / "origin"
    root.mkdir()
    (root / "main.c").write_text("int main(void) { return 0; }\n")
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
    for command in (["init", "-q", "-b", "trunk"], ["add", "."], [*identity, "commit", "-q", "-m", "first"]):
        subprocess.run(["git", "-C", str(root), *command], check=True, capture_output=True)
    return root


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/owner/repo", RepoRef("owner", "repo")),
        (" github.com/owner/repo.git ", RepoRef("owner", "repo")),
        ("https://github.com/owner/my.repo/tree/feature/x", RepoRef("owner", "my.repo", "feature/x")),
        ("https://www.github.com/owner/repo/?tab=readme", RepoRef("owner", "repo")),
    ],
)
def test_accepted_urls(url, expected):
    assert parse_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "", "https://gitlab.com/a/b", "https://github.com/owner", "file:///C:/x", "ext::sh -c x",
        "https://github.com.evil.example/a/b", "https://user:token@github.com/a/b", "https://github.com/a/..",
        "https://github.com/a/b/tree/--upload-pack", "https://github.com/a/b/tree/x/../y",
    ],
)  # fmt: skip
def test_rejected_urls(url):
    with pytest.raises(CodeLensError):
        parse_url(url)


def test_clone_and_refresh(origin, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    ref = RepoRef("owner", "repo")
    target, revision = clone(ref, cache, source=origin.as_uri())
    assert (target / "main.c").exists()
    assert len(revision) == 40
    assert not (target / ".git").exists()
    (target / "leftover.c").write_text("")
    clone(ref, cache, source=origin.as_uri())
    assert [p.name for p in cache.iterdir()] == ["owner__repo"]
    assert not (target / "leftover.c").exists()


def test_missing_branch_is_not_retried(origin, tmp_path):
    messages = []
    with pytest.raises(CodeLensError, match="没有分支"):
        clone(RepoRef("o", "r", "nope"), tmp_path, messages.append, source=origin.as_uri())
    assert len(messages) == 1


def test_network_failure_retries_then_explains(tmp_path, monkeypatch):
    monkeypatch.setattr(gitclone, "_run", lambda *_: (128, "fatal: unable to access: Failed to connect to github.com"))
    messages = []
    with pytest.raises(CodeLensError, match="连接 GitHub 失败"):
        clone(RepoRef("o", "r"), tmp_path, messages.append, backoff=0)
    assert len(messages) == 3


def test_timeout_is_reported(tmp_path, monkeypatch):
    def slow(arguments, timeout):
        raise subprocess.TimeoutExpired("git", timeout)

    monkeypatch.setattr(gitclone, "_run", slow)
    started = time.monotonic()
    with pytest.raises(CodeLensError, match="仍未完成"):
        clone(RepoRef("o", "r"), tmp_path, timeout=1, backoff=0)
    assert time.monotonic() - started < 5


def test_remove_tree_refuses_paths_outside_the_cache(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        remove_tree(tmp_path, tmp_path / "cache")


def test_github_import_through_the_api(client, origin, monkeypatch):
    real = gitclone.clone
    monkeypatch.setattr(gitclone, "clone", lambda ref, cache, report: real(ref, cache, report, source=origin.as_uri()))
    job = wait(client, client.post("/api/projects/github", json={"url": "https://github.com/owner/repo"}))
    assert job["status"] == "done", job
    project = client.get("/api/projects").json()[0]
    assert (project["name"], project["kind"], len(project["revision"])) == ("owner/repo", "github", 40)
    assert client.delete(f"/api/projects/{project['id']}").status_code == 204
    assert client.post("/api/projects/github", json={"url": "https://example.com/a/b"}).status_code == 400


def test_branch_directory_avoids_slash_hyphen_collision():
    assert RepoRef("o", "r", "feat/a").directory != RepoRef("o", "r", "feat-a").directory
    assert RepoRef("o", "r", "main").directory == "o__r__main"
    assert RepoRef("o", "r").directory == "o__r"


def test_empty_repo_is_rejected_without_destroying_existing_cache(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    ref = RepoRef("o", "r")
    existing = cache / ref.directory
    existing.mkdir()
    (existing / "keep.c").write_text("int ok;\n")

    def fake_run(args, timeout):
        if "rev-parse" in args:
            return 128, "fatal: ambiguous argument 'HEAD'"
        return 0, ""

    monkeypatch.setattr(gitclone, "_run", fake_run)
    with pytest.raises(CodeLensError, match="没有任何提交"):
        clone(ref, cache, backoff=0)
    assert (existing / "keep.c").exists()


def test_os_replace_failure_restores_previous_cache(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    ref = RepoRef("o", "r")
    existing = cache / ref.directory
    existing.mkdir()
    (existing / "keep.c").write_text("int ok;\n")

    def fake_run(args, timeout):
        if "clone" in args:
            staging = gitclone.Path(args[-1])
            (staging / ".git").mkdir(parents=True)
            (staging / "new.c").write_text("int new;\n")
            return 0, ""
        return 0, "a" * 40 + "\n"

    real_replace = gitclone.os.replace

    def flaky_replace(src, dst):
        if gitclone.Path(dst) == existing and gitclone.Path(src).name.startswith(".tmp-"):
            raise PermissionError("locked")
        return real_replace(src, dst)

    monkeypatch.setattr(gitclone, "_run", fake_run)
    monkeypatch.setattr(gitclone.os, "replace", flaky_replace)
    with pytest.raises(CodeLensError, match="无法更新本地克隆缓存"):
        clone(ref, cache, backoff=0)
    assert (existing / "keep.c").exists()
