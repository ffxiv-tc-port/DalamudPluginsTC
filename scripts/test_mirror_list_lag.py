#!/usr/bin/env python3
"""mirror_releases.latest_release 的列表落後備援（`releases/latest`）離線測試。

    python scripts/test_mirror_list_lag.py

gh 換成依 API 路徑回應的替身，不碰 GitHub、不寫 feed 檔。最後一段走真的 gh() 包裝，
確認 404 與 5xx 的錯誤形狀被分開處理。
"""
import io
import json
import pathlib
import sys
from contextlib import redirect_stdout

SCRIPTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import mirror_releases as m  # noqa: E402

REPO = "example-invalid/Fake"
FAILURES = []


def check(label, ok, detail=""):
    print(f"  [{'ok' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(label)


def rel(tag, asset="Fake.zip"):
    return {"tag": tag, "published": "2026-12-02T17:06:58Z",
            "assets": [{"name": asset, "url": f"https://example.invalid/{tag}/{asset}"}]}


def fake_gh(listed, latest):
    """listed／latest：dict＝那一筆、None＝空（列表 null／latest 404）、Exception＝那個呼叫擲出。"""
    calls = []

    def gh(*args, **kwargs):
        path = args[1]
        calls.append(path)
        if path.endswith("/releases/latest"):
            if isinstance(latest, Exception):
                raise latest
            if latest is None:
                raise RuntimeError(f"gh api {path} failed:\ngh: Not Found (HTTP 404)")
            return json.dumps(latest)
        if isinstance(listed, Exception):
            raise listed
        return "" if listed is None else json.dumps(listed)
    gh.calls = calls
    return gh


def run(listed, latest):
    saved = m.gh
    m.gh = fake_gh(listed, latest)
    report, out = m.MirrorReport(1), io.StringIO()
    try:
        with redirect_stdout(out):
            got = m.latest_release(REPO, report=report)
        return got, out.getvalue(), report, m.gh.calls
    finally:
        m.gh = saved


def real_gh_error_shape(stderr):
    """真的 gh() 包裝：`gh api` HTTP 錯誤時 stdout 是錯誤 JSON、離開碼 1。"""
    class Done:
        returncode = 1
        stdout = '{"message":"x","status":"0"}'

    Done.stderr = stderr
    saved_run, saved_env = m.subprocess.run, m._gh_env
    m.subprocess.run = lambda *a, **k: Done()
    m._gh_env = lambda: None
    report, out = m.MirrorReport(1), io.StringIO()
    try:
        with redirect_stdout(out):
            got = m._latest_endpoint_release(REPO, report)
        return got, report
    finally:
        m.subprocess.run, m._gh_env = saved_run, saved_env


def main():
    print("== 列表落後、latest 較新 ⇒ 整筆改用 latest ==")
    got, out, report, calls = run(rel("v7.30.0.8", "Old.zip"), rel("v7.30.0.9", "New.zip"))
    check("回 latest 的 tag", got and got["tag"] == "v7.30.0.9", repr(got))
    check("資產清單也取自 latest", got and [a["name"] for a in got["assets"]] == ["New.zip"], repr(got))
    check("印 [list-lag] 行", f"[list-lag] {REPO}: list=v7.30.0.8 latest=v7.30.0.9" in out, out)
    check("list-lag 不記 warn／不算失敗", report.warns == [] and not report.hard_fail)
    check("先查列表再查 latest、各一次",
          calls == [f"repos/{REPO}/releases", f"repos/{REPO}/releases/latest"], repr(calls))

    print("== 版號比較不是字串比較 ==")
    got, out, _, _ = run(rel("v7.30.0.9"), rel("v7.30.0.10"))
    check(".10 比 .9 新（字串比較會判反）", got and got["tag"] == "v7.30.0.10", repr(got))

    print("== 列表正常（與 latest 同一筆）⇒ 不變 ==")
    got, out, report, _ = run(rel("v7.30.0.9", "List.zip"), rel("v7.30.0.9", "Latest.zip"))
    check("回列表那筆", got and [a["name"] for a in got["assets"]] == ["List.zip"], repr(got))
    check("不印 [list-lag]、不記 warn", "[list-lag]" not in out and report.warns == [], out)

    print("== 列表空、latest 404 ⇒ None ==")
    got, out, report, _ = run(None, None)
    check("回 None", got is None, repr(got))
    check("404 不記 warn", report.warns == [] and out == "", out)

    print("== 列表空、latest 有一筆（落後到連第一筆都沒有）⇒ 用 latest ==")
    got, out, report, _ = run(None, rel("v7.30.0.1"))
    check("回 latest", got and got["tag"] == "v7.30.0.1", repr(got))
    check("印 list=(empty)", f"[list-lag] {REPO}: list=(empty) latest=v7.30.0.1" in out, out)

    print("== latest 失敗（5xx）⇒ 沿用列表＋記 warn ==")
    err = RuntimeError("gh api repos/x/releases/latest failed:\ngh: HTTP 502: Bad Gateway")
    got, out, report, _ = run(rel("v7.30.0.8"), err)
    check("回列表那筆", got and got["tag"] == "v7.30.0.8", repr(got))
    check("記一筆 latest-check warn",
          [(k, n) for k, n, _ in report.warns] == [("latest-check", REPO)], repr(report.warns))
    check("那筆 warn 不算外掛失敗、不是硬失敗", report.failed_plugins == set() and not report.hard_fail)

    print("== latest 回非 JSON ⇒ 沿用列表＋記 warn ==")
    saved = m.gh
    m.gh = lambda *a, **k: "not json" if a[1].endswith("/latest") else json.dumps(rel("v7.30.0.8"))
    report = m.MirrorReport(1)
    try:
        with redirect_stdout(io.StringIO()):
            got = m.latest_release(REPO, report=report)
    finally:
        m.gh = saved
    check("回列表那筆＋warn", got and got["tag"] == "v7.30.0.8" and len(report.warns) == 1, repr(got))

    print("== latest 比列表舊（列表第一筆是 prerelease）⇒ 用列表 ==")
    got, out, report, _ = run(rel("v7.30.0.10"), rel("v7.30.0.9"))
    check("回列表那筆", got and got["tag"] == "v7.30.0.10", repr(got))
    check("不印 [list-lag]", "[list-lag]" not in out, out)

    print("== tag 解析不出版號 ⇒ 用列表 ==")
    got, out, _, _ = run(rel("nightly"), rel("v7.30.0.9"))
    check("回列表那筆", got and got["tag"] == "nightly", repr(got))

    print("== 列表本身失敗 ⇒ 照舊擲出（交給 main 的逐插件分級），不去查 latest ==")
    try:
        _, _, _, calls = run(RuntimeError("gh api list failed: HTTP 503"), rel("v7.30.0.9"))
        raised = False
    except RuntimeError:
        raised = True
    check("擲 RuntimeError", raised)

    print("== 沒給 report（外部腳本直接呼叫）⇒ 印 [warn] 行、不擲 ==")
    saved = m.gh
    m.gh = fake_gh(rel("v7.30.0.8"), RuntimeError("gh: HTTP 500"))
    out = io.StringIO()
    try:
        with redirect_stdout(out):
            got = m.latest_release(REPO)
    finally:
        m.gh = saved
    check("回列表那筆＋印 [warn] latest-check",
          got and got["tag"] == "v7.30.0.8" and f"[warn] latest-check {REPO}:" in out.getvalue(), out.getvalue())

    print("== 真的 gh() 包裝的錯誤形狀 ==")
    got, report = real_gh_error_shape("gh: Not Found (HTTP 404)")
    check("HTTP 404 ⇒ None、不記 warn", got is None and report.warns == [], repr(report.warns))
    got, report = real_gh_error_shape("gh: HTTP 502: Bad Gateway (https://api.github.com/...)")
    check("HTTP 502 ⇒ None＋記 warn", got is None and len(report.warns) == 1, repr(report.warns))

    print("")
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s): {FAILURES}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
