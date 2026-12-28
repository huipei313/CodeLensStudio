"""Project import, incremental analysis and the in-memory state behind the API."""

from __future__ import annotations

import logging
import os
import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from pathlib import Path

from . import gitclone
from .audit import run_audit
from .errors import CodeLensError
from .graph import ProjectGraph
from .noise import NoiseClassifier, default_settings, validate_settings
from .parsing import extract_facts
from .scanner import ScanResult, content_hash, read_text, resolve_language, scan_directory
from .store import Store, pack, unpack

log = logging.getLogger(__name__)

PARALLEL_THRESHOLD = 60
MAX_WORKERS = 8
MAX_FILES = 20_000

Progress = Callable[[str, int, int], None]


def _parse_one(task: tuple[str, str, str]) -> tuple[str, bytes | None, str]:
    root, path, language = task
    try:
        return path, pack(extract_facts(read_text(Path(root), path), language)), ""
    except Exception as error:  # noqa: BLE001 - one bad file must not abort the import
        return path, None, f"{type(error).__name__}: {error}"[:200]


def _parse_all(tasks: list[tuple[str, str, str]]) -> Iterator[tuple[str, bytes | None, str]]:
    if len(tasks) < PARALLEL_THRESHOLD:
        yield from map(_parse_one, tasks)
        return
    finished = set()
    try:
        with ProcessPoolExecutor(max_workers=min(MAX_WORKERS, os.cpu_count() or 1)) as pool:
            for result in pool.map(_parse_one, tasks, chunksize=4):
                finished.add(result[0])
                yield result
    except BrokenProcessPool:
        log.warning("worker pool stopped unexpectedly; continuing in a single process")
        yield from map(_parse_one, [t for t in tasks if t[1] not in finished])


@dataclass
class Workspace:
    """One analysed project."""

    project: dict
    facts: dict[str, dict]
    stamps: dict[str, tuple[int, int]]
    scan: ScanResult
    settings: dict
    parsed: int
    graph: ProjectGraph = field(init=False)
    _audit: dict | None = field(default=None, init=False)
    _tree: dict | None = field(default=None, init=False)
    _modules: list[dict] | None = field(default=None, init=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False)

    def __post_init__(self) -> None:
        self.graph = ProjectGraph(self.facts, NoiseClassifier(self.settings))

    @property
    def root(self) -> Path:
        return Path(self.project["root"])

    @property
    def hidden(self) -> set[str]:
        return set(self.settings["hidden_categories"])

    def audit(self) -> dict:
        with self._lock:
            if self._audit is None:
                self._audit = run_audit(self.graph)
            return self._audit

    def apply_settings(self, settings: dict) -> None:
        with self._lock:
            rules_changed = any(settings[k] != self.settings[k] for k in ("disabled_rules", "custom_rules"))
            self.settings = settings
            if rules_changed:
                self.graph = ProjectGraph(self.facts, NoiseClassifier(settings))
                self._audit = None
                self._tree = None
                self._modules = None


@dataclass
class Job:
    id: str
    status: str = "running"
    stage: str = "准备中"
    done: int = 0
    total: int = 0
    project_id: str | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "status": self.status,
            "stage": self.stage,
            "done": self.done,
            "total": self.total,
            "project_id": self.project_id,
            "error": self.error,
        }


class Studio:
    """Application service: owns the store, open workspaces and background jobs."""

    def __init__(self, store: Store):
        self.store = store
        self.workspaces: dict[str, Workspace] = {}
        self.jobs: dict[str, Job] = {}
        self._jobs_lock = threading.Lock()
        self._import_lock = threading.Lock()
        gitclone.remove_abandoned(store.repos)

    # ---- jobs ------------------------------------------------------------------------------------

    def _start(self, work: Callable[[Job], str]) -> Job:
        job = Job(uuid.uuid4().hex[:12])
        with self._jobs_lock:
            for old in [j for j in self.jobs.values() if j.status != "running"][:-20]:
                self.jobs.pop(old.id, None)
            self.jobs[job.id] = job

        def run() -> None:
            try:
                if self._import_lock.locked():
                    job.stage = "等待前一个导入完成"
                with self._import_lock:
                    job.project_id = work(job)
                job.status = "done"
            except CodeLensError as error:
                job.error, job.status = error.message, "error"
            except Exception as error:
                log.exception("import failed")
                job.error, job.status = f"分析时发生内部错误：{type(error).__name__}: {error}", "error"

        threading.Thread(target=run, name=f"import-{job.id}", daemon=True).start()
        return job

    def job(self, job_id: str) -> Job:
        with self._jobs_lock:
            if job_id not in self.jobs:
                raise CodeLensError("任务不存在，服务可能已重启。", 404)
            return self.jobs[job_id]

    # ---- importing -------------------------------------------------------------------------------

    def import_local(self, raw_path: str) -> Job:
        root = self._check_directory(raw_path)
        return self._start(lambda job: self._analyse_local(root, job))

    def _check_directory(self, raw_path: str) -> Path:
        text = raw_path.strip().strip('"')
        if not text:
            raise CodeLensError("请输入目录路径。")
        path = Path(text)
        if not path.is_absolute():
            raise CodeLensError("请输入完整的绝对路径。")
        if not path.exists():
            raise CodeLensError(f"目录不存在：{path}", 404)
        if not path.is_dir():
            raise CodeLensError(f"这不是一个目录：{path}")
        path = Path(os.path.abspath(path))
        home = self.store.home
        if path == home or path in home.parents:
            raise CodeLensError("该目录包含本软件的数据目录，请选择更具体的项目目录。")
        repos = Path(os.path.abspath(self.store.repos))
        if path == repos or repos in path.parents:
            raise CodeLensError("不能将软件缓存的克隆目录作为本地项目打开。")
        return path

    def _analyse_local(self, root: Path, job: Job) -> str:
        project = {"id": None, "name": root.name or str(root), "root": str(root), "kind": "local"}
        return self._analyse(project, job)

    def import_github(self, url: str, refresh: bool = False) -> Job:
        ref = gitclone.parse_url(url)

        def work(job: Job) -> str:
            target = self.store.repos / ref.directory
            known = next((p for p in self.store.projects() if Path(p["root"]) == target), None)
            if refresh or known is None or not target.is_dir():
                target, revision = gitclone.clone(ref, self.store.repos, lambda text: setattr(job, "stage", text))
            else:
                revision = known["revision"]
            return self._analyse(
                {
                    "name": ref.label,
                    "root": str(target),
                    "kind": "github",
                    "origin": f"https://github.com/{ref.owner}/{ref.repo}" + (f"/tree/{ref.branch}" if ref.branch else ""),
                    "revision": revision,
                },
                job,
            )

        return self._start(work)

    def reopen(self, pid: str, refresh: bool = False) -> Job:
        project = self.store.project(pid)
        if project["kind"] == "github" and (refresh or not Path(project["root"]).is_dir()):
            return self.import_github(project["origin"], refresh=True)
        self._check_directory(project["root"]) if project["kind"] == "local" else None
        return self._start(lambda job: self._analyse(project, job))

    def _analyse(self, project: dict, job: Job) -> str:
        root = Path(project["root"])

        def report(stage: str, done: int, total: int) -> None:
            job.stage, job.done, job.total = stage, done, total

        report("扫描目录", 0, 0)
        scan = scan_directory(root)
        if not scan.files:
            raise CodeLensError("这个目录里没有找到 C、C++、Python 或汇编源文件。")
        if len(scan.files) > MAX_FILES:
            raise CodeLensError(f"源文件超过 {MAX_FILES} 个，请选择更具体的子目录。")

        saved = self.store.save_project(
            project["name"], project["root"], project["kind"], project.get("origin", ""), project.get("revision", "")
        )
        blobs, index, parsed = self._collect(saved["id"], root, scan, report)
        report("建立跨文件关系", len(index), len(index))
        settings = validate_settings(saved["settings"]) if saved["settings"] else default_settings()
        workspace = Workspace(
            project=saved,
            facts={path: unpack(blob) for path, blob in blobs.items()},
            stamps={path: (size, mtime) for path, size, mtime, _, _ in index},
            scan=scan,
            settings=settings,
            parsed=parsed,
        )
        self.store.replace_file_index(saved["id"], index)
        self.workspaces[saved["id"]] = workspace
        return saved["id"]

    def _collect(
        self, pid: str, root: Path, scan: ScanResult, report: Progress
    ) -> tuple[dict[str, bytes], list[tuple[str, int, int, str, str]], int]:
        """Facts for every scanned file, parsing only content that is not cached yet."""
        known = self.store.file_index(pid)
        blobs: dict[str, bytes] = {}
        index: dict[str, tuple[str, int, int, str, str]] = {}
        tasks: list[tuple[str, str, str]] = []
        total = len(scan.files)
        for position, item in enumerate(sorted(scan.files, key=lambda f: -f.size)):
            if position % 25 == 0:
                report("读取文件", position, total)
            row = known.get(item.path)
            if row and row["size"] == item.size and row["mtime_ns"] == item.mtime_ns:
                digest, language = row["hash"], row["language"]
            else:
                try:
                    text = read_text(root, item.path)
                except OSError:
                    scan.skipped.append({"path": item.path, "reason": "文件无法读取"})
                    continue
                digest, language = content_hash(text), resolve_language(item.kind, text)
            index[item.path] = (item.path, item.size, item.mtime_ns, digest, language)
            blob = self.store.load_facts(digest, language)
            if blob is None:
                tasks.append((str(root), item.path, language))
            else:
                blobs[item.path] = blob

        report("解析语法", 0, len(tasks))
        fresh: list[tuple[str, str, bytes]] = []
        for count, (path, blob, error) in enumerate(_parse_all(tasks), 1):
            if blob is None:
                log.warning("cannot parse %s: %s", path, error)
                scan.skipped.append({"path": path, "reason": "解析失败"})
                del index[path]
            else:
                blobs[path] = blob
                fresh.append((index[path][3], index[path][4], blob))
            if count % 10 == 0 or count == len(tasks):
                report("解析语法", count, len(tasks))
        self.store.save_facts(fresh)
        return blobs, [index[path] for path in sorted(index)], len(fresh)

    # ---- open projects ---------------------------------------------------------------------------

    def workspace(self, pid: str) -> Workspace:
        if pid not in self.workspaces:
            self.store.project(pid)
            raise CodeLensError("项目尚未载入，请重新打开。", 409)
        return self.workspaces[pid]

    def update_settings(self, pid: str, raw: dict) -> dict:
        workspace = self.workspace(pid)
        settings = validate_settings(raw)
        workspace.apply_settings(settings)
        self.store.save_settings(pid, settings)
        return settings

    def delete(self, pid: str) -> None:
        """Forget a project. Local directories are left alone; only our own clone cache is removed."""
        project = self.store.project(pid)
        with self._import_lock:
            self.workspaces.pop(pid, None)
            if project["kind"] == "github":
                gitclone.remove_tree(Path(project["root"]), self.store.repos)
            self.store.delete_project(pid)
