#!/usr/bin/env python3
"""Resolve a freedesktop trash:// URI for a trashed original path, or restore it directly."""
import json
import os
import shutil
import sys
import urllib.parse
from pathlib import Path


def _trash_dirs(orig):
    dirs = []
    home = os.path.expanduser("~")
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    dirs.append(Path(xdg) / "Trash")
    dirs.append(Path(home) / ".local" / "share" / "Trash")
    uid = os.getuid()
    p = Path(orig).parent
    for parent in [p, *p.parents]:
        for cand in (parent / (".Trash-%d" % uid), parent / ".Trash" / str(uid)):
            if cand.is_dir():
                dirs.append(cand)
                break
        else:
            continue
        break
    out = []
    seen = set()
    for d in dirs:
        key = str(d.resolve()) if d.exists() else str(d)
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
    return out


def _parse_info(path):
    orig = None
    date = ""
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Path="):
                orig = urllib.parse.unquote(line[5:].strip())
            elif line.startswith("DeletionDate="):
                date = line[13:].strip()
    except OSError:
        return None
    if not orig:
        return None
    return {"orig": os.path.normpath(orig), "date": date}


def find_entry(orig):
    target = os.path.normpath(orig)
    best = None
    for trash in _trash_dirs(target):
        for info_dir, files_dir in ((trash / "info", trash / "files"), (trash / "files" / "info", trash / "files")):
            if not info_dir.is_dir():
                continue
            try:
                entries = list(info_dir.glob("*.trashinfo"))
            except OSError:
                continue
            for info in entries:
                meta = _parse_info(info)
                if not meta or meta["orig"] != target:
                    continue
                name = info.name[:-len(".trashinfo")]
                stored = files_dir / name
                try:
                    mtime_ns = info.stat().st_mtime_ns
                except OSError:
                    mtime_ns = 0
                cand = {
                    "orig": meta["orig"],
                    "date": meta["date"],
                    "name": name,
                    "file": str(stored),
                    "info": str(info),
                    "uri": "trash:///" + urllib.parse.quote(name, safe=""),
                    "sort": (meta["date"], mtime_ns),
                }
                if best is None or cand["sort"] > best["sort"]:
                    best = cand
    return best


def cmd_find(orig):
    e = find_entry(orig)
    if not e:
        return 1
    print(e["uri"])
    return 0


def cmd_restore(orig):
    e = find_entry(orig)
    if not e:
        print(json.dumps({"ok": False, "error": "trash entry not found"}))
        return 1
    src = Path(e["file"])
    dst = Path(e["orig"])
    if not src.exists():
        print(json.dumps({"ok": False, "error": "trashed file missing"}))
        return 1
    if dst.exists():
        print(json.dumps({"ok": False, "error": "original path already exists"}))
        return 1
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        try:
            Path(e["info"]).unlink()
        except OSError:
            pass
    except Exception as ex:
        print(json.dumps({"ok": False, "error": str(ex)}))
        return 1
    print(json.dumps({"ok": True, "path": str(dst), "uri": e["uri"]}))
    return 0


def main(argv):
    if len(argv) < 3:
        print(json.dumps({"ok": False, "error": "usage: trash-uri.py find|restore <original-path>"}))
        return 2
    mode, orig = argv[1], argv[2]
    if mode == "find":
        return cmd_find(orig)
    if mode == "restore":
        return cmd_restore(orig)
    print(json.dumps({"ok": False, "error": "unknown mode"}))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
