#!/usr/bin/env python3
"""Backend of AppInstaller.qml: preview and install one .flatpakref, .flatpak or .AppImage.

    python3 -I app-installer.py FILE

One helper per file. It prints one JSON object per line and reads commands ("ok", "install", "run", "cancel") from stdin.
The end of stdin means the window is gone: an open question counts as "cancel", a running Flatpak install is cancelled.

  meta       what the file itself says (name, icon, version ...), before anything is loaded; once more after a preview with
             "details", with what a source added just now knows about the app
  source     a new Flatpak source is needed: waits for "ok" or "cancel", nothing has been added yet
  preview    everything known, waits for "install" (AppImage also: "run") or "cancel"
  installed  this very app is already there
  progress   fraction 0..1, part i of n
  done / cancelled / error (code: what the window explains, detail: the original message, kept: finished parts that stay)
"""
import filecmp
import gzip
import json
import os
import queue
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET

import gi
from gi.repository import Gio, GLib

try:
    gi.require_version("Flatpak", "1.0")
    from gi.repository import Flatpak
except ValueError:  # AppImages work without it
    Flatpak = None

commands = queue.Queue()
cancellable = Gio.Cancellable()
closed = threading.Event()
workdir = ""


def emit(message, **data):
    try:
        print(json.dumps({"type": message, **data}), flush=True)
    except BrokenPipeError:  # the window is gone; stdin reports that too, clean up quietly
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)


def read_commands():
    for line in sys.stdin:
        word = line.strip()
        if word == "cancel":
            break
        commands.put(word)
    closed.set()
    cancellable.cancel()
    commands.put("cancel")


class Failure(Exception):
    """The fields of the "error" message."""

    def __init__(self, code, detail="", kept=""):
        super().__init__(detail)
        self.code, self.detail, self.kept = code, detail, kept


# Flatpak wraps most causes in one general error, OSTree has no codes and AppManager prints a line (translated by GLib): only
# the text tells them apart. [n] is curl's error number.
REASONS = (
    ("space", r"No space left|[Kk]ein Speicherplatz|min-free-space|[Nn]ot enough (disk )?space"),
    ("permission", r"[Pp]ermission denied|Keine Berechtigung|[Rr]ead-only file ?system|nur lesbar"),
    ("untrusted", r"GPG|\[60\]"),
    ("offline", r"\[(5|6|7|16|18|28|35|52|55|56|92)\]"),
    ("busy", r"(HTTP|status) (429|5\d\d)"),
    ("runtime", r"requires the runtime"),
    ("gone", r"(HTTP|status) (404|410)|No such ref|doesn't exist in remote|has no summary file"),
    ("old-flatpak", r"needs a later flatpak version"),
)


def reason(text):
    return next((code for code, pattern in REASONS if re.search(pattern, text)), "failed")


def languages():
    return [x for x in GLib.get_language_names() if "." not in x]


def localized(keyfile, key, group="Desktop Entry"):
    try:
        return keyfile.get_locale_string(group, key, None)
    except GLib.Error:
        return ""


def key(keyfile, group, name):
    try:
        return keyfile.get_string(group, name).strip()
    except GLib.Error:
        return ""


def load_keyfile(data):
    k = GLib.KeyFile()
    k.load_from_bytes(GLib.Bytes.new(data), GLib.KeyFileFlags.KEEP_TRANSLATIONS)
    return k


def desktop_info(path):
    """The entry Spotlight will list: its (translated) name and icon."""
    with open(path, "rb") as f:
        k = load_keyfile(f.read())
    return {"desktop": path, "name": localized(k, "Name"), "icon": key(k, "Desktop Entry", "Icon"),
            "hidden": key(k, "Desktop Entry", "NoDisplay") == "true"}


# ── Flatpak ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def component_info(xml):
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return {}
    c = root if root.tag == "component" else root.find("component")
    if c is None:
        return {}
    lang = "{http://www.w3.org/XML/1998/namespace}lang"

    def text(tag, node=c):
        found = {e.get(lang, "C"): (e.text or "").strip() for e in node.findall(tag)}
        return next((found[x] for x in languages() if found.get(x)), found.get("C", ""))
    dev = c.find("developer")
    rel = c.find("releases/release")
    return {"name": text("name"), "summary": text("summary"), "version": rel.get("version", "") if rel is not None else "",
            "developer": (text("name", dev) if dev is not None else "") or text("developer_name")}


def cached_info(installs, url, app):
    """Name, summary and icon from the store data Flatpak already keeps on disk; nothing is fetched for it."""
    for inst in installs:
        for remote in inst.list_remotes(None):
            folder = remote.get_appstream_dir(None)
            if folder is None or (remote.get_url() or "").rstrip("/") != url.rstrip("/"):
                continue
            info, folder = {}, folder.get_path()
            try:
                if os.path.exists(folder + "/appstream.xml"):
                    with open(folder + "/appstream.xml", "rb") as f:
                        data = f.read()
                else:
                    with gzip.open(folder + "/appstream.xml.gz") as f:
                        data = f.read()
                at = max(data.find(b"<id>%s</id>" % app.encode()), data.find(b"<id>%s.desktop</id>" % app.encode()))
                if at >= 0:
                    start, end = data.rfind(b"<component", 0, at), data.find(b"</component>", at)
                    info = component_info(data[start:end + len(b"</component>")])
            except (OSError, EOFError):
                pass
            for size in ("128x128", "64x64"):
                icon = f"{folder}/icons/{size}/{app}.png"
                if os.path.isfile(icon):
                    info["icon"] = icon
                    break
            if info:
                return info
    return {}


def store_data(folder, url, gpg, app):
    """The --store-data process: loads the store data of a source into this folder and prints what it says about the app."""
    text = f"[Flatpak Repo]\nUrl={url}\n" + (f"GPGKey={gpg}\n" if gpg else "")
    inst = Flatpak.Installation.new_for_path(Gio.File.new_for_path(folder), True, None)
    remote = Flatpak.Remote.new_from_file("new", GLib.Bytes.new(text.encode()))
    remote.set_gpg_verify(bool(gpg))
    inst.add_remote(remote, False, None)
    inst.update_appstream_full_sync("new", None, None, None, None, None)
    print(json.dumps({a: b for a, b in cached_info([inst], url, app).items() if b}))


def permissions(keyfile):
    """Codes for what the sandbox lets through; AppInstaller.qml has the texts."""
    def items(name):
        return [x for x in key(keyfile, "Context", name).split(";") if x and not x.startswith("!")]
    out, folders = [], []
    shared, sockets, devices = items("shared"), items("sockets"), items("devices")
    for fs in items("filesystems"):
        path, _, mode = fs.partition(":")
        if path in ("host", "/"):
            out.append({"code": "host" if mode != "ro" else "host-ro"})
        elif path in ("home", "~"):
            out.append({"code": "home" if mode != "ro" else "home-ro"})
        else:
            folders.append(re.sub(r"^xdg-", "", path))
    if folders:
        out.append({"code": "folders", "detail": ", ".join(folders)})
    if "network" in shared:
        out.append({"code": "network"})
    if "pulseaudio" in sockets:
        out.append({"code": "audio"})
    if "all" in devices:
        out.append({"code": "devices"})
    elif [d for d in devices if d != "dri"]:
        out.append({"code": "some-devices", "detail": ", ".join(d for d in devices if d != "dri")})
    if "x11" in sockets and "fallback-x11" not in sockets:
        out.append({"code": "x11"})
    if "session-bus" in sockets or "system-bus" in sockets:
        out.append({"code": "bus"})
    if key(keyfile, "Session Bus Policy", "org.freedesktop.Flatpak") in ("talk", "own"):
        out.append({"code": "escape"})
    return out


def exported(inst, app):
    apps = inst.get_path().get_path() + "/exports/share/applications/"
    try:
        names = sorted(n for n in os.listdir(apps) if n == app + ".desktop" or n.startswith(app + "."))
    except OSError:
        names = []
    names.sort(key=lambda n: n != app + ".desktop")
    for n in names:
        if n.endswith(".desktop"):
            info = desktop_info(apps + n)
            icons = inst.get_path().get_path() + "/exports/share/icons/hicolor/"
            for size in ("256x256", "512x512", "128x128", "scalable", "64x64", "48x48"):
                for ext in (".png", ".svg"):
                    if os.path.isfile(f"{icons}{size}/apps/{info['icon']}{ext}"):
                        return {**info, "icon": f"{icons}{size}/apps/{info['icon']}{ext}"}
            return {**info, "icon": ""}
    return {}


def done(found):
    """Qt reads the icon caches once, so a running MacShell cannot find an icon that came later: tell it the file."""
    if found.get("desktop") and found["icon"] and not found["icon"].startswith(workdir):
        try:
            subprocess.run(["qs", "-c", "MacShell", "ipc", "call", "spotlight", "icon", desktop_info(found["desktop"])["icon"], found["icon"]],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    emit("done", **found)


def flatpak(path):
    if not Flatpak:
        raise Failure("no-flatpak")
    user = Flatpak.Installation.new_user(None)
    installs = [user]
    try:
        installs.append(Flatpak.Installation.new_system(None))
    except GLib.Error:
        pass
    gfile, meta, ref_data, gpg = Gio.File.new_for_path(path), {"kind": "flatpak"}, None, ""
    if path.lower().endswith(".flatpak"):
        try:
            bundle = Flatpak.BundleRef.new(gfile)
        except GLib.Error as e:
            raise Failure("broken", e.message) from e
        app, branch, arch, is_app = bundle.get_name(), bundle.get_branch(), bundle.get_arch(), bundle.get_kind() == Flatpak.RefKind.APP
        url = bundle.get_origin() or ""
        stream = bundle.get_appstream()
        if stream:
            meta.update(component_info(gzip.decompress(stream.get_data())))
        icon = bundle.get_icon(128)
        if icon:
            meta["icon"] = workdir + "/icon.png"
            with open(meta["icon"], "wb") as f:
                f.write(icon.get_data())
    else:
        with open(path, "rb") as f:
            ref_data = f.read(1 << 20)
        try:
            k = load_keyfile(ref_data)
            app, url = k.get_string("Flatpak Ref", "Name"), k.get_string("Flatpak Ref", "Url")
        except GLib.Error as e:
            raise Failure("broken", e.message) from e
        branch, arch = key(k, "Flatpak Ref", "Branch") or "master", None
        is_app, gpg = key(k, "Flatpak Ref", "IsRuntime") != "true", key(k, "Flatpak Ref", "GPGKey")
        meta.update({a: b for a, b in cached_info(installs, url, app).items() if b})
        meta.setdefault("summary", key(k, "Flatpak Ref", "Comment"))
        title = key(k, "Flatpak Ref", "Title")
        if title and not title.startswith(app):     # Flathub writes "<app ID> from flathub"
            meta.setdefault("name", title)
    meta["id"] = app
    meta["name"] = meta.get("name") or app.lower().removesuffix(".desktop").rsplit(".", 1)[-1].capitalize()
    meta["origin"] = re.sub(r"^\w+://([^/]*).*$", r"\1", url)
    emit("meta", **meta)

    kind = Flatpak.RefKind.APP if is_app else Flatpak.RefKind.RUNTIME
    for inst in installs:
        try:
            there = inst.get_installed_ref(kind, app, arch, branch, None)
        except GLib.Error:
            continue
        found = exported(inst, app)
        emit("installed", **{**found, "version": there.get_appdata_version() or "", "app": app})
        return

    before = {r.get_name() for r in user.list_remotes(None)}
    asked, finished, state = [], [], {"accepted": False, "best": 0.0}
    t = Flatpak.Transaction.new_for_installation(user, None)

    def new_remote(_t, _reason, _from, name, remote_url):
        # libflatpak asks again for the runtime's source, even after a "no"
        if name in asked:
            return True
        if not closed.is_set():
            emit("source", name=name, url=remote_url)
        if closed.is_set() or commands.get() != "ok":
            cancellable.cancel()
            return False
        asked.append(name)
        return True

    def same_url(remote):
        return (remote.get_url() or "").rstrip("/") == url.rstrip("/")

    def load_details():
        """The store data of the new source: tens of MB, so the preview does not wait for it. Returns what ends it. A process of
        its own, because libflatpak notices a cancel only after half a minute when the server is silent, and a folder of its own,
        because Flatpak keeps what a cancelled download left behind."""
        os.makedirs(GLib.get_user_cache_dir(), exist_ok=True)
        folder = tempfile.mkdtemp(prefix="macshell-app-installer-", dir=GLib.get_user_cache_dir())
        try:
            child = subprocess.Popen([sys.executable, "-I", __file__, "--store-data", folder, url, gpg, app], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)
            raise

        def tell():
            out = child.communicate()[0]
            if child.returncode == 0:
                found = json.loads(out)
                if "icon" in found:
                    found["icon"] = shutil.copy(found["icon"], workdir + "/icon.png")
                meta.update(found)
            if child.returncode != -signal.SIGKILL:
                emit("meta", **meta)
        teller = threading.Thread(target=tell)
        teller.start()

        def stop():
            child.kill()
            teller.join()
            shutil.rmtree(folder, ignore_errors=True)
        return stop

    def ready(tr):
        ops = tr.get_operations()
        main = next((o for o in ops if o.get_ref().split("/")[1] == app), ops[-1])
        silent = {r.get_name() for r in user.list_remotes(None)} - before - set(asked)
        # a bundle brings its own icon and version
        details = bool(asked and ref_data and not (meta.get("icon") and meta.get("version")))
        emit("preview", details=details, download=sum(o.get_download_size() for o in ops), size=sum(o.get_installed_size() for o in ops),
             extra=len(ops) - 1, newSource=bool(asked or silent), permissions=permissions(main.get_metadata()) if is_app else [])
        stop = None
        if details:
            try:
                stop = load_details()
            except OSError as e:
                print("store data:", e, file=sys.stderr)
                emit("meta", **meta)
        state["accepted"] = commands.get() == "install"
        if stop:      # the install gets the whole line
            stop()
        state["total"] = sum(max(o.get_download_size(), 1 << 20) for o in ops)
        state["count"] = len(ops)
        return state["accepted"]

    def show_progress(now=0.0):
        done = sum(max(o.get_download_size(), 1 << 20) for o in finished)
        state["best"] = max(state["best"], (done + now) / state["total"])
        emit("progress", fraction=min(1.0, state["best"]), part=min(len(finished) + 1, state["count"]), parts=state["count"])

    def new_operation(_t, op, progress):
        progress.set_update_frequency(100)
        progress.connect("changed", lambda p: show_progress(max(op.get_download_size(), 1 << 20) * p.get_progress() / 100))
        show_progress()

    def operation_done(_t, op, _commit, _result):
        finished.append(op)
        show_progress()

    t.connect("add-new-remote", new_remote)
    t.connect("ready", ready)
    t.connect("new-operation", new_operation)
    t.connect("operation-done", operation_done)
    failure = None
    try:
        if ref_data is None:
            t.add_install_bundle(gfile, None)
        else:
            t.add_install_flatpakref(GLib.Bytes.new(ref_data))
        t.run(cancellable)
    except GLib.Error as e:
        failure = e
    user.drop_caches(None)
    if failure is None:
        done({"name": meta["name"], "icon": meta.get("icon", ""), **{a: b for a, b in exported(user, app).items() if b}, "app": app})
        return
    detail = failure.message
    if reason(detail) in ("gone", "runtime"):       # Flatpak says so for every source it cannot read: ask that source why
        try:
            for remote in user.list_remotes(None):
                if same_url(remote):
                    user.list_remote_refs_sync(remote.get_name(), cancellable)
        except GLib.Error as e:
            detail = e.message
    kept = clean_up(user, before, asked, finished)
    if cancellable.is_cancelled() or not state["accepted"] and failure.matches(Flatpak.Error.quark(), Flatpak.Error.ABORTED):
        emit("cancelled", kept=kept)
        return
    raise Failure(reason(detail), detail, kept)


def clean_up(user, before, asked, finished):
    """After a cancel or an error: no source stays that this run added. Finished runtimes stay for the next try, unless they
    came with such a source. Returns what stayed."""
    names = {r.get_name() for r in user.list_remotes(None)} - before
    added = [n for n in names if n in asked or n.endswith("-origin")]
    kept = []
    for op in finished:
        ref = Flatpak.Ref.parse(op.get_ref())
        if op.get_operation_type() != Flatpak.TransactionOperationType.INSTALL:
            continue
        if not added:
            kept.append(ref.get_name())
            continue
        try:
            user.uninstall_full(Flatpak.UninstallFlags.NO_TRIGGERS, ref.get_kind(), ref.get_name(), ref.get_arch(), ref.get_branch(), None, None, None)
        except GLib.Error as e:
            print("uninstall:", e.message, file=sys.stderr)
    for name in added:
        try:
            user.remove_remote(name, None)
        except GLib.Error as e:
            print("remove remote:", e.message, file=sys.stderr)
    return ", ".join(dict.fromkeys(kept))


# ── AppImage ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def elf_layout(f):
    """(update information, offset of the image behind the ELF part)"""
    head = f.read(64)
    if len(head) < 64 or head[:4] != b"\x7fELF" or head[4] != 2:
        raise Failure("broken", "no 64-bit ELF header")
    if head[8:11] == b"AI\x01":
        raise Failure("type1")
    if head[8:11] != b"AI\x02":
        raise Failure("broken", "no AppImage signature")
    table, = struct.unpack_from("<Q", head, 40)
    entry, count, names = struct.unpack_from("<HHH", head, 58)
    f.seek(table)
    raw = f.read(entry * count)
    try:
        sections = [struct.unpack_from("<IIQQQQ", raw, i * entry) for i in range(count)]
        f.seek(sections[names][4])
        strings = f.read(sections[names][5])
    except (struct.error, IndexError) as e:
        raise Failure("broken", str(e)) from e
    update = b""
    for s in sections:
        if strings[s[0]:].split(b"\0", 1)[0] == b".upd_info":
            f.seek(s[4])
            update = f.read(min(s[5], 4096)).strip(b"\0")
    return update.decode(errors="replace"), max([table + entry * count] + [s[4] + s[5] for s in sections if s[1] != 8])


def appimage_files(path, offset, magic):
    """Unpacks the desktop entry and the icon, never runs the file. Returns (entry, icon), each a path or ''."""
    root = workdir + "/root"

    def extract(*names):
        if magic == "squashfs":
            cmd = ["unsquashfs", "-q", "-n", "-no-xattrs", "-f", "-o", str(offset), "-d", root, path, *names]
        else:
            os.makedirs(root, exist_ok=True)
            cmd = ["dwarfsextract", "-i", path, "-O", str(offset), "-o", root, *(x for n in names for x in ("--pattern", n))]
        try:
            subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def follow(p, depth=0):
        """Links inside the image are followed one by one; one that leaves it leads nowhere."""
        if os.path.islink(p) and depth < 6:
            target = os.path.normpath(os.path.join(os.path.dirname(p), os.readlink(p)))
            if not target.startswith(root + "/"):
                return ""
            if not os.path.lexists(target):
                extract(os.path.relpath(target, root))
            return follow(target, depth + 1)
        return p if os.path.isfile(p) and os.path.realpath(p).startswith(os.path.realpath(root) + "/") else ""
    extract("*.desktop", ".DirIcon")
    try:
        top = sorted(os.listdir(root))
    except OSError:
        return "", ""
    entry = next((e for e in (follow(f"{root}/{n}") for n in top if n.endswith(".desktop")) if e), "")
    icon = follow(root + "/.DirIcon")
    if not icon and entry:
        name = desktop_info(entry)["icon"]
        extract(name + ".png", name + ".svg")
        icon = follow(f"{root}/{name}.png") or follow(f"{root}/{name}.svg")
    return entry, icon


def registry():
    """The apps AppManager looks after (read only)."""
    try:
        with open(GLib.get_user_data_dir() + "/app-manager/installations.json", encoding="utf-8") as f:
            found = json.load(f).get("installations", [])
        return [x for x in found if os.path.isfile(x.get("installed_path", ""))]
    except (OSError, ValueError, AttributeError):
        return []


def appimage(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        update, start = elf_layout(f)
        f.seek(start)
        block = f.read(1 << 20)
        at = {m: i for m, i in (("squashfs", block.find(b"hsqs")), ("dwarfs", block.find(b"DWARFS"))) if i >= 0}
        if not at:
            raise Failure("broken", "no image behind the ELF part")
        magic = min(at, key=at.get)
        start += at[magic]
        if magic == "squashfs" and len(block) >= at[magic] + 48 and start + struct.unpack_from("<Q", block, at[magic] + 40)[0] > size:
            raise Failure("truncated")
    entry, icon = appimage_files(path, start, magic)
    meta = {"kind": "appimage", "name": re.sub(r"\.appimage$", "", os.path.basename(path), flags=re.I), "icon": icon, "size": size, "version": ""}
    if entry:
        with open(entry, "rb") as f:
            try:
                k = load_keyfile(f.read())
            except GLib.Error:
                k = GLib.KeyFile()
        original = key(k, "Desktop Entry", "Name")
        meta.update(name=localized(k, "Name") or meta["name"], summary=localized(k, "Comment"), version=key(k, "Desktop Entry", "X-AppImage-Version"))
    emit("meta", **meta)

    def describe(app):
        return {**desktop_info(app["desktop_file"]), "icon": app.get("icon_path", ""), "path": app["installed_path"]}

    known = [x for x in registry() if entry and x.get("original_name") == original and os.path.isfile(x.get("desktop_file", ""))]
    same = next((x for x in known if filecmp.cmp(path, x["installed_path"], shallow=os.path.samefile(path, x["installed_path"]))), None)
    if same:
        emit("installed", **{**describe(same), "version": same.get("version") or meta["version"],
                             "again": not os.path.samefile(path, same["installed_path"])})
    else:
        emit("preview", size=size, updates=bool(update), installable=bool(entry) and shutil.which("app-manager") is not None, hasEntry=bool(entry),
             replaces={"version": known[0].get("version", "")} if known else None)
    word = commands.get()
    if word == "run":
        os.chmod(path, os.stat(path).st_mode | 0o100)
        env = dict(os.environ)
        if not shutil.which("fusermount3") and not shutil.which("fusermount"):
            env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
        subprocess.Popen([path], cwd=os.path.dirname(path), env=env, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        emit("started")
        return
    if word != "install":
        emit("cancelled", kept="")
        return
    # AppManager stays the one owner of all AppImages: it moves the file to its folder, writes the desktop entry and the
    # icon, keeps the replaced version in the trash and does the updates. It takes about a second and is never interrupted.
    earlier = {x["installed_path"]: (x.get("installed_at"), x.get("updated_at"), x.get("source_checksum")) for x in registry()}
    emit("progress", fraction=-1, part=1, parts=1)
    r = subprocess.run(["app-manager", "install", path], stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True, check=False)
    changed = [x for x in registry() if earlier.get(x["installed_path"]) != (x.get("installed_at"), x.get("updated_at"), x.get("source_checksum"))]
    mine = [x for x in changed if x.get("source_path") == path] or [x for x in changed if entry and x.get("original_name") == original]
    if r.returncode != 0 or not mine or not os.path.isfile(mine[0].get("desktop_file", "")):
        detail = (r.stderr.strip() or r.stdout.strip()).split("\n")[-1]
        raise Failure(reason(detail), detail)
    done(describe(mine[0]))


def main():
    global workdir
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # the end of stdin is the stop signal, it leaves time to clean up
    GLib.set_prgname("macshell-app-installer")
    path = os.path.realpath(sys.argv[1])
    threading.Thread(target=read_commands, daemon=True).start()
    workdir = tempfile.mkdtemp(prefix="macshell-app-installer-", dir=GLib.get_user_runtime_dir())
    try:
        if not os.path.isfile(path):
            raise Failure("missing")
        (appimage if path.lower().endswith(".appimage") or open(path, "rb").read(4) == b"\x7fELF" else flatpak)(path)
        closed.wait()  # the window still shows the icon from workdir; it closes our stdin when it is done
    except Failure as e:
        emit("error", code=e.code, detail=e.detail, kept=e.kept)
    except (GLib.Error, OSError, ValueError) as e:
        detail = getattr(e, "message", None) or str(e)
        emit("error", code=reason(detail), detail=detail, kept="")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1] == "--store-data":
        store_data(*sys.argv[2:])
    else:
        main()
