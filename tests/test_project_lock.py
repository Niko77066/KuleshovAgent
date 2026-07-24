"""项目级 produce 互斥锁（producer/gates.py 的 ProjectLock）。

跑砸复盘（2026-07-23/24）：两个 Claude Code 会话几乎同时对同一项目调用
`runtime/run_e2e.py produce`，互相不知道对方存在——一个的 dry-run 进程被另一个
当"污染产物"直接清空重建项目目录连锅端；另一次续跑进程刚起几秒就静默退出。

锁用 fcntl.flock 执法（不是"读 PID + os.kill 判活 + 覆写"），所以这里的测试全走
真子进程跨进程验证——这才是锁真正要防的场景，也顺带证明两件事：
① SIGKILL 掉持有者后，内核自动释放它的 flock，下一个进程能干净接管（复刻事故里
   PID 13635 被强杀的情形，且无需任何"陈旧检测"代码——TOCTOU 洞根本不存在）；
② 裸 produce 与 produce --json 两条入口共用同一把 .produce.lock，跨入口并发即互斥
   （不再各锁各的文件互相看不见）。

锁文件里的 PID+时间只是给人看的诊断元数据（拒绝时报"被谁占用"），不是执法依据。
"""

import contextlib
import importlib
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from producer import gates

REPO_ROOT = Path(__file__).resolve().parent.parent

# 子进程：抢到锁 → 打印 READY（供父进程同步，确认锁已握住）→ 阻塞到父进程关 stdin。
# 被 SIGKILL 时 finally 不会跑——正是要测的：内核替死者释放 flock。
_HOLDER = (
    "import sys; sys.path.insert(0, sys.argv[1]);"
    "from producer import gates;"
    "lock = gates.acquire_project_lock(sys.argv[2]);"
    "sys.stdout.write('READY\\n'); sys.stdout.flush();"
    "\ntry:\n sys.stdin.readline()\nfinally:\n lock.release()"
)


@contextlib.contextmanager
def _holder_process(project):
    """起一个真子进程持住锁，yield Popen；退出时保证清理。父进程读到 READY 才继续，
    确保锁已被子进程握住（无 sleep，靠 stdout 同步）。"""
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, str(REPO_ROOT), str(project)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline().strip()
        assert line == "READY", f"holder 子进程没起来: {line!r}"
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def _holder_meta(project) -> dict:
    return json.loads((Path(project) / ".produce.lock").read_text())


# ---------------------------------------------------------------- 基础获取/释放

def test_acquire_writes_holder_metadata(tmp_path):
    project = tmp_path / "film-meta"
    lock = gates.acquire_project_lock(project)
    try:
        meta = _holder_meta(project)
        assert meta["pid"] == os.getpid()
        assert "started_at" in meta
    finally:
        lock.release()


def test_release_then_reacquire_succeeds(tmp_path):
    project = tmp_path / "film-roundtrip"
    gates.acquire_project_lock(project).release()
    # 释放后能再抢到；锁文件故意不 unlink（避免 unlink 与他人 open 的竞态），仍在
    assert (project / ".produce.lock").is_file()
    gates.acquire_project_lock(project).release()


def test_context_manager_releases_on_exit(tmp_path):
    project = tmp_path / "film-ctx"
    with gates.ProjectLock(project):
        assert _holder_meta(project)["pid"] == os.getpid()
    # with 退出即释放 → 能再抢
    gates.acquire_project_lock(project).release()


# ---------------------------------------------------------------- 活锁拒绝（跨进程）

def test_live_holder_is_rejected_with_pid_in_message(tmp_path):
    project = tmp_path / "film-live"
    with _holder_process(project) as holder:
        with pytest.raises(gates.ProjectLocked) as ei:
            gates.acquire_project_lock(project)
        # 报错信息带持有者 PID，方便人去查/等它结束
        assert str(holder.pid) in str(ei.value)
        assert ei.value.holder.get("pid") == holder.pid


def test_release_by_holder_lets_next_acquire(tmp_path):
    project = tmp_path / "film-handoff"
    with _holder_process(project) as holder:
        with pytest.raises(gates.ProjectLocked):
            gates.acquire_project_lock(project)
        holder.stdin.close()      # 优雅释放：子进程 readline 返回 → finally 释放锁
        holder.wait()
    lock = gates.acquire_project_lock(project)   # 现在抢得到
    lock.release()


# ---------------------------------------------------------------- SIGKILL 接管（事故复刻）

def test_sigkilled_holder_lock_is_reclaimed(tmp_path):
    """复刻事故：持有者被 -9 强杀（finally 不跑，锁文件带着它的 PID 赖在磁盘上）。
    内核已替它释放 flock，所以下一个进程直接抢得到——不需要任何判活/接管代码。"""
    project = tmp_path / "film-sigkill"
    with _holder_process(project) as holder:
        killed_pid = holder.pid
        holder.kill()             # SIGKILL
        holder.wait()
    # 锁文件还在、还记着死者 PID——但 flock 已随进程死亡释放
    assert _holder_meta(project)["pid"] == killed_pid
    lock = gates.acquire_project_lock(project)
    try:
        assert _holder_meta(project)["pid"] == os.getpid()   # 接管后覆写为自己
    finally:
        lock.release()


# ---------------------------------------------------------------- 陈旧/损坏锁文件不挡路

def test_leftover_lock_file_from_dead_holder_is_reclaimed(tmp_path):
    """没有任何进程持 flock、只有一份死者留下的锁文件 → 直接抢得到（对应用户原始
    需求里的"陈旧锁应被接管"，flock 语义下退化成"根本不构成阻挡"）。"""
    project = tmp_path / "film-leftover"
    project.mkdir()
    dead = subprocess.Popen([sys.executable, "-c", "pass"]); dead.wait()
    (project / ".produce.lock").write_text(json.dumps(
        {"pid": dead.pid, "started_at": "2020-01-01T00:00:00+00:00"}))
    lock = gates.acquire_project_lock(project)
    try:
        assert _holder_meta(project)["pid"] == os.getpid()
    finally:
        lock.release()


def test_corrupt_lock_file_is_reclaimed(tmp_path):
    project = tmp_path / "film-corrupt"
    project.mkdir()
    (project / ".produce.lock").write_text("{not json")
    lock = gates.acquire_project_lock(project)   # 读不出元数据也不该卡死
    try:
        assert _holder_meta(project)["pid"] == os.getpid()
    finally:
        lock.release()


# ---------------------------------------------------------------- 跨入口共用同一把锁（issue 1）

def test_json_entry_delegates_to_shared_lock():
    """回归门：produce --json 不再各锁各的 job.lock，而是走同一把
    gates.acquire_project_lock(.produce.lock)——否则裸 produce 与 --json 并发时
    互相看不见（跨入口并发事故的根因）。"""
    sys.path.insert(0, str(REPO_ROOT / "runtime"))
    produce_json = importlib.import_module("produce_json")
    src = inspect.getsource(produce_json)
    assert "gates.acquire_project_lock" in src
    assert "job.lock" not in src                       # 旧的独立锁文件彻底废弃
    assert not hasattr(produce_json, "_acquire_job_lock")
