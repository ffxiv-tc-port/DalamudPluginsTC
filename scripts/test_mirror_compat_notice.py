#!/usr/bin/env python3
"""mirror_releases.py 在 Description 結尾接【相容性】提醒的離線測試。

    python scripts/test_mirror_compat_notice.py

gh、下載、source archive、帳號痕跡閘門全部換成替身，不碰 GitHub，也不寫 repo 裡的 feed 檔。
"""
import copy
import io
import json
import pathlib
import sys
import tempfile
from contextlib import redirect_stdout

SCRIPTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import mirror_releases as m  # noqa: E402

NL = chr(10)
CRLF = chr(13) + chr(10)
FAILURES = []
SRC, PREV, TAG = "example-invalid/Fake", "v7.30.0.4", "v7.30.0.5"
REPO_URL = "https://github.com/ffxiv-tc-port/Fake"


def check(label, ok, detail=""):
    print(f"  [{'ok' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(label)


def unit():
    print("情境 1  with_compat_notice 本身")
    n = m.COMPAT_NOTICE
    check("提醒以標記開頭", n.startswith(m.COMPAT_MARKER))
    check("單行說明 ⇒ 空一行接提醒", m.with_compat_notice("甲") == "甲" + NL + NL + n)
    multi = "甲" + NL + NL + "- 乙" + NL + "- 丙"
    out = m.with_compat_notice(multi)
    check("多行說明 ⇒ 原文一字不改、結尾空一行接提醒", out == multi + NL + NL + n, repr(out))
    check("結尾多餘的換行不疊成兩個空行", m.with_compat_notice("甲" + NL) == "甲" + NL + NL + n)
    check("原文用 CRLF ⇒ 接的也是 CRLF", m.with_compat_notice("甲" + CRLF + "乙") == "甲" + CRLF + "乙" + CRLF + CRLF + n)
    once = m.with_compat_notice("甲")
    check("冪等：再套一次不重複", m.with_compat_notice(once) == once and once.count(m.COMPAT_MARKER) == 1)
    check("None 原樣回傳", m.with_compat_notice(None) is None)
    check("空字串原樣回傳", m.with_compat_notice("") == "")
    check("非字串原樣回傳", m.with_compat_notice(5) == 5)


def run_mirror(tmp, entry, manifest):
    m.latest_release = lambda repo, **_: {"tag": TAG, "published": "2026-11-30T00:00:00Z",
                                     "assets": [{"name": "Fake.zip", "url": "u1"}, {"name": "Fake.json", "url": "u2"}]}

    def download(url, dest):
        body = json.dumps(manifest, ensure_ascii=False) if str(dest).endswith(".json") else "zip"
        pathlib.Path(dest).write_text(body, encoding="utf-8")
    m.download_asset = download
    state, report, out = {"Fake": PREV}, m.MirrorReport(1), io.StringIO()
    with redirect_stdout(out):
        changed = m.mirror_one("Fake", SRC, state, {"Fake": entry}, report)
    return changed, out.getvalue()


def chain(tmp):
    print("情境 2  呼叫鏈：真的跑 mirror_one()")
    m.gh = lambda *a, **k: ""
    src_zip = tmp / "src.zip"
    src_zip.write_bytes(b"PK")
    m.build_source_archive = lambda source_repo, tag: src_zip
    m.leak_guard.check_files = lambda files: (True, "stub")
    m.resolve_download_url = lambda *a, **k: "https://example.invalid/asset/1"
    m.CHANGELOG_OVERRIDES_FILE = tmp / "no-overrides.json"
    m._changelog_overrides_cache.clear()
    m._changelog_notes.clear()

    base = {"InternalName": "Fake", "Name": "Fake", "RepoUrl": REPO_URL, "Punchline": "一句話",
            "Description": "舊說明" + NL + NL + m.COMPAT_NOTICE, "AssemblyVersion": "7.30.0.4"}

    entry = copy.deepcopy(base)
    changed, out = run_mirror(tmp, entry, {"AssemblyVersion": "7.30.0.5", "Description": "新說明" + NL + "- 甲",
                                           "Punchline": "新的一句話"})
    check("鏡像成功", changed is True and entry["AssemblyVersion"] == "7.30.0.5", out)
    check("manifest 的新說明蓋回後仍恰有一段提醒",
          entry["Description"] == "新說明" + NL + "- 甲" + NL + NL + m.COMPAT_NOTICE, repr(entry["Description"]))
    check("Punchline 照抄 manifest、不接提醒", entry["Punchline"] == "新的一句話")
    check("RepoUrl／InternalName 不變", entry["RepoUrl"] == REPO_URL and entry["InternalName"] == "Fake")

    entry = copy.deepcopy(base)
    run_mirror(tmp, entry, {"AssemblyVersion": "7.30.0.5"})
    check("manifest 沒帶 Description ⇒ 沿用舊說明、不重複接",
          entry["Description"] == base["Description"], repr(entry["Description"]))

    entry = copy.deepcopy(base)
    entry["Description"] = "還沒補過的舊說明"
    run_mirror(tmp, entry, {"AssemblyVersion": "7.30.0.5"})
    check("舊條目還沒有提醒 ⇒ 這次鏡像補上", entry["Description"] == "還沒補過的舊說明" + NL + NL + m.COMPAT_NOTICE)

    entry = copy.deepcopy(base)
    del entry["Description"]
    changed, out = run_mirror(tmp, entry, {"AssemblyVersion": "7.30.0.5"})
    check("條目沒有 Description ⇒ 照常鏡像、不自己生出 Description",
          changed is True and "Description" not in entry and entry["AssemblyVersion"] == "7.30.0.5", out)
    others = {k: v for k, v in entry.items() if k not in ("AssemblyVersion", "DownloadLinkInstall", "DownloadLinkUpdate", "LastUpdate")}
    check("其他欄位不變", others == {k: v for k, v in base.items() if k not in ("Description", "AssemblyVersion")}, repr(others))


def main():
    saved = {k: getattr(m, k) for k in ("gh", "CHANGELOG_OVERRIDES_FILE", "latest_release", "download_asset",
                                        "build_source_archive", "resolve_download_url")}
    saved_guard = m.leak_guard.check_files
    try:
        unit()
        with tempfile.TemporaryDirectory() as tmpdir:
            chain(pathlib.Path(tmpdir))
    finally:
        for k, v in saved.items():
            setattr(m, k, v)
        m.leak_guard.check_files = saved_guard
        m._changelog_overrides_cache.clear()
        m._changelog_notes.clear()

    print("")
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s): {FAILURES}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
