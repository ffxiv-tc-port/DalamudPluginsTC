#!/usr/bin/env python3
"""mirror_releases.gh_write 的就地重試與離開碼 3 的離線測試。

    python scripts/test_mirror_write_retry.py

gh 換成腳本化替身、sleep 換成記錄器；不碰 GitHub、不真的等待。
"""
import io
import os
import pathlib
import sys
from contextlib import redirect_stdout

SCRIPTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import mirror_releases as m  # noqa: E402

FAILURES = []


def check(label, ok, detail=""):
    print(f"  [{'ok' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(label)


E500 = RuntimeError("gh release create failed:\ngh: Server Error (HTTP 500)")
E502 = RuntimeError("gh release create failed:\nHTTP 502: Bad Gateway")
E422 = RuntimeError("gh release create failed:\nHTTP 422: Validation Failed (already_exists)")
E403 = RuntimeError("gh release create failed:\nHTTP 403: rate limit exceeded")
ECONN = RuntimeError("gh release create failed:\nPost https://api.github.com/x: dial tcp: i/o timeout")


def run(script, done_check=None):
    """script：依序回應的清單（例外＝擲出、其他＝回傳值）。回 (結果或例外, gh 呼叫數, sleep 序列)。"""
    calls, slept = [], []

    def fake_gh(*args, **kw):
        calls.append(args)
        r = script[min(len(calls) - 1, len(script) - 1)]
        if isinstance(r, Exception):
            raise r
        return r

    real_gh, real_sleep = m.gh, m._sleep
    m.gh, m._sleep = fake_gh, slept.append
    try:
        with redirect_stdout(io.StringIO()):
            try:
                res = m.gh_write("release", "create", "t", done_check=done_check)
            except Exception as exc:  # noqa: BLE001
                res = exc
    finally:
        m.gh, m._sleep = real_gh, real_sleep
    return res, len(calls), slept


print("[分類]")
check("HTTP 500 暫時性", m.is_transient_error(str(E500)))
check("HTTP 502 暫時性", m.is_transient_error(str(E502)))
check("連線逾時暫時性", m.is_transient_error(str(ECONN)))
check("422 不是", not m.is_transient_error(str(E422)))
check("403 不是", not m.is_transient_error(str(E403)))
check("4xx 與 server error 字樣並存 → 不重試", not m.is_transient_error("HTTP 404 Server Error"))

print("[重試]")
r, n, sl = run([E500, E500, "ok"])
check("兩次 500 後成功：回 ok、共 3 次呼叫、sleep 5/15", r == "ok" and n == 3 and sl == [5, 15], (r, n, sl))
r, n, sl = run([E500])
check("500 到底：1+3 次呼叫、sleep 5/15/45、擲最後例外", n == 4 and sl == [5, 15, 45] and r is E500, (n, sl))
r, n, sl = run([E403])
check("403 不重試", n == 1 and sl == [] and r is E403)
r, n, sl = run([E500, E422])
check("重試後遇 4xx 立刻停", n == 2 and sl == [5] and r is E422, (n, sl))
r, n, sl = run([ECONN, "ok"])
check("連線錯誤也重試", r == "ok" and n == 2)
r, n, sl = run([E500, E422], done_check=lambda: True)
check("done_check 為真＝上次其實成功，不再重送", n == 1 and r == "", (r, n))
r, n, sl = run([E500, "ok"], done_check=lambda: False)
check("done_check 為假照常重送", r == "ok" and n == 2)

print("[寫入權杖分流]")


def _with_write_token(value, fn):
    saved_env, saved_gh_env = os.environ.get("FEED_WRITE_TOKEN"), m._gh_env
    m._gh_env = lambda: {"GH_TOKEN": "app-read"}
    try:
        if value is None:
            os.environ.pop("FEED_WRITE_TOKEN", None)
        else:
            os.environ["FEED_WRITE_TOKEN"] = value
        return fn()
    finally:
        m._gh_env = saved_gh_env
        if saved_env is None:
            os.environ.pop("FEED_WRITE_TOKEN", None)
        else:
            os.environ["FEED_WRITE_TOKEN"] = saved_env


def write_env_used(value):
    seen = []

    def fake_gh(*args, **kw):
        seen.append(kw.get("env"))
        return "ok"

    def go():
        real_gh = m.gh
        m.gh = fake_gh
        try:
            with redirect_stdout(io.StringIO()):
                m.gh_write("release", "create", "t")
        finally:
            m.gh = real_gh
        return seen[0]
    return _with_write_token(value, go)


def read_env_used():
    seen = []

    class Done:
        returncode, stdout, stderr = 0, "x", ""

    def fake_run(argv, **kw):
        seen.append(kw.get("env"))
        return Done()

    def go():
        real_run = m.subprocess.run
        m.subprocess.run = fake_run
        try:
            m.gh("release", "view", "t")
        finally:
            m.subprocess.run = real_run
        return seen[0]
    return _with_write_token("ci-write", go)


e = write_env_used("ci-write")
check("設了 FEED_WRITE_TOKEN：寫入的 GH_TOKEN／GITHUB_TOKEN 都用它",
      bool(e) and e.get("GH_TOKEN") == "ci-write" and e.get("GITHUB_TOKEN") == "ci-write", e and e.get("GH_TOKEN"))
e = write_env_used(None)
check("沒設：寫入沿用 _gh_env（本機 release_plugin 行為不變）", e == {"GH_TOKEN": "app-read"}, e)
e = write_env_used("   ")
check("只有空白＝當沒設", e == {"GH_TOKEN": "app-read"}, e)
e = read_env_used()
check("讀取不受 FEED_WRITE_TOKEN 影響：仍用 _gh_env", e == {"GH_TOKEN": "app-read"}, e)

print("[離開碼]")
rep = m.MirrorReport(3)
check("全綠 0", rep.exit_code == 0)
rep.warn("orphan", "A", "x")
rep.warn("icon", "B", "x")
check("orphan／icon 警告仍是 0", rep.exit_code == 0)
with redirect_stdout(io.StringIO()):
    rep.warn("mirror", "C", "gh release create failed HTTP 500")
check("mirror 警告 → 3", rep.exit_code == 3)
check("stale_plugins 只有 C", [n for n, _ in rep.stale_plugins] == ["C"])
buf = io.StringIO()
with redirect_stdout(buf):
    rep.print_tail()
check("尾端醒目列出 C 與原因", "[summary] 🔴 1 個插件沒有更新" in buf.getvalue() and "- C: gh release create failed HTTP 500" in buf.getvalue())
with redirect_stdout(io.StringIO()):
    rep.fatal("persist", "-", "x")
check("硬失敗優先 → 2", rep.exit_code == 2)

print(f"{'PASS' if not FAILURES else 'FAIL'}（{len(FAILURES)} 項失敗）")
sys.exit(1 if FAILURES else 0)
