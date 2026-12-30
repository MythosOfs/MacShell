import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import unquote, urlparse

from strict_timing import TIME_FACTOR

try:
    from PyQt6.QtCore import QUrl as _QUrl
except Exception:
    _QUrl = None


ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST_PATH = ROOT / "tests" / "qml_ast_allowlist.json"
SINKS_INVENTORY_PATH = ROOT / "tests" / "qml_sinks_inventory.json"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "qml_isolation"

# Pinned allowlist integrity (R9 Info 5 + R10): adding/editing any entry forces a visible reviewable diff here too.
EXPECTED_ALLOWLIST_COUNT = 29
EXPECTED_ALLOWLIST_SHA256 = "e1500ff95abbc0f8c1257655f51219fcf05ab651eac361dde9d5ed72ff5ff169"

# Existing socket-file wait loops outside daemon_ready.wait_ready; every entry must still occur exactly as counted.
SOCKET_EXISTS_WAIT_ALLOWLIST = {
    # Benchmark harness: waits for shell-ai bind before measuring idle context switches.
    "tests/bench_hillclimb_wave11.py": {
        "while not sock.exists() and time.monotonic() < end:": 1,
    },
    # live-transcribe uses {"cmd": ...} requests, not wait_ready's {"op": ...} envelope.
    "tests/test_ai2_wave3_transcribe.py": {
        "while not os.path.exists(sock) and time.monotonic() < deadline:": 1,
    },
    # Idle-stop lifecycle test waits for bind before sending {"op": "stop"}, not ping readiness.
    "tests/test_ai2_wave4_writing_notif.py": {
        "while time.monotonic() < end and not sock.exists() and proc.poll() is None:": 1,
    },
    # Multi-process bind race: several serve() processes compete for the same socket.
    "tests/test_ai2_wave5_qml_zerofork.py": {
        "if os.path.exists(sock):": 1,
    },
    # Shared helper for daemons with different wire protocols (shell-ai/writing use status, not ping).
    "tests/test_ai4_wave1_core_clients.py": {
        "if sock_path.exists():": 1,
    },
    # In-process daemon threads have no subprocess handle for wait_ready.
    "tests/test_ai4_wave5_stt_dual_model.py": {
        "while not os.path.exists(sock_path) and time.monotonic() < deadline:": 2,
    },
    # Shared helper for daemons with different wire protocols (shell-ai/writing use status, not ping).
    "tests/test_ai5_wave1_ipc_llm_chaos.py": {
        "if sock_path.exists():": 1,
    },
    # Generic e2e helper probes connectability; daemons do not share one JSON envelope.
    "tests/test_ai5_wave7_qml_e2e_full.py": {
        "if sock_path.exists():": 1,
    },
    # First wait is an in-process serve thread; second fills all accept slots before any ping.
    "tests/test_ai6_wave1_notif_fifo.py": {
        "while time.monotonic() < end and not sock_path.exists():": 1,
        "while time.monotonic() < end and not sock_path.exists() and proc.poll() is None:": 1,
    },
    # In-process FakeWatchDaemon thread (socket is bound before run()).
    "tests/test_ai7_wave2_screenshot_push.py": {
        "while not os.path.exists(sock) and time.monotonic() < deadline:": 1,
    },
    # Shared helper for daemons with different wire protocols (shell-ai/writing use status, not ping).
    "tests/test_ai7_wave5_llm_daemons.py": {
        "if sock_path.exists():": 1,
    },
    # In-process semantic daemon simulation inside this test.
    "tests/test_ai8_wave2_semantic_simd.py": {
        "if sock_path.exists():": 1,
    },
    # Shared helper for daemons with different wire protocols (shell-ai/writing use status, not ping).
    "tests/test_ai8_wave6_llm_daemons.py": {
        "if sock_path.exists():": 1,
    },
    # shell-ai daemon answers status, not wait_ready's default ping op.
    "tests/test_ai_wave345_gpu_server.py": {
        "while not sock.exists():": 1,
    },
    # Idle-exit race test: either the socket appears or the process exits first by design.
    "tests/test_dx1_w3_idle_resources.py": {
        "if self.sock.exists() or proc.poll() is not None:": 1,
    },
    # Idle-daemon lifetime test waits for bind and then self-exit; no ping is part of the scenario.
    "tests/test_notif_ai.py": {
        "while time.monotonic() < deadline and not sock.exists() and proc.poll() is None:": 1,
    },
    # Helium bridge uses {"type": "ping"} / {"type": "pong"}, not wait_ready's op/ok envelope.
    "tests/test_overnight_hardening_wave11_tools.py": {
        "if os.path.exists(self.sock_path):": 1,
    },
    # Multi-process bind race / daemon lock contention tests.
    "tests/test_r4_wave6_daemons.py": {
        "while time.monotonic() < deadline and not os.path.exists(sock_path):": 1,
    },
    # mac-earbuds daemon uses an OK/ERR line protocol, not wait_ready's JSON op/ok envelope.
    "tests/test_r5_wave6_daemons.py": {
        "while time.monotonic() < deadline and not os.path.exists(sock_path):": 1,
    },
    # Wayland compositor (mutter) socket, not a JSON helper daemon.
    "tests/test_shell_config_load_smoke.py": {
        "if sock.exists() and proc.poll() is None:": 1,
    },
}

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[.-][0-9A-Za-z]+)*$")
TAR_VARIANT_RE = re.compile(r"\.tar\.[^/]+$")
ARCHIVE_SUFFIXES = (
    ".tar",
    ".tgz",
    ".tbz2",
    ".txz",
    ".zip",
    ".7z",
    ".rar",
    ".gz",
    ".xz",
    ".zst",
    ".lzma",
)
BYTECODE_SUFFIXES = (".pyc", ".pyo", ".pyd")
CODE_TOKEN_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*[\s\S]*?\*/|//[^\n]*'
)
SHELL_NAMES = frozenset({"sh", "bash", "zsh", "dash", "ash", "ksh"})

# Machine-derived sink inventory from installed Qt6 + Quickshell .qmltypes files (incl. recursive nested/grouped sinks).
QMLTYPES_ROOT = Path("/usr/lib/qt6/qml")
QMLTYPES_SCAN_TARGETS = (
    "builtins.qmltypes",
    "jsroot.qmltypes",
    "QtQml",
    "QtQuick",
    "QtMultimedia",
    "QtCore",
    "Quickshell",
)
_COMP_START_RE = re.compile(r"^\s*Component\s*\{")
_PROP_START_RE = re.compile(r"^\s*Property\s*\{")
_METH_START_RE = re.compile(r"^\s*Method\s*\{")
_NAME_RE = re.compile(r'name:\s*"([^"]+)"')
_TYPE_RE = re.compile(r'type:\s*"([^"]+)"')
_PROTO_RE = re.compile(r'prototype:\s*"([^"]+)"')
_URL_COMP_TYPES = frozenset({"QUrl", "QQmlComponent", "QQmlComponent*"})
_COMP_LOADER_CLASSES = frozenset({
    "QQuickStackView", "QQuickLoader", "QQmlComponent", "QQuickItem",
    "QtObject", "QJSEngine", "QQuickSwipeView", "LazyLoader",
})
_COMP_METHOD_HINTS = frozenset({
    "createObject", "incubateObject", "createComponent", "createQmlObject",
    "include", "setSource", "push", "pushItem", "pushItems",
    "replace", "replaceCurrentItem", "loadUrl", "openUrlExternally",
})


_QML_SINKS_CACHE_RACY_NS = 2_000_000_000


@functools.lru_cache(maxsize=1)
def _self_source_sha256() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


_REPO_TEXT_CACHE: dict[tuple[Path, str], str] = {}
_REPO_BYTES_CACHE: dict[Path, bytes] = {}


def _read_repo_text(path: Path, errors: str = "strict") -> str:
    key = (path, errors)
    try:
        return _REPO_TEXT_CACHE[key]
    except KeyError:
        text = path.read_text(encoding="utf-8", errors=errors)
        _REPO_TEXT_CACHE[key] = text
        return text


def _read_repo_bytes(path: Path) -> bytes:
    try:
        return _REPO_BYTES_CACHE[path]
    except KeyError:
        data = path.read_bytes()
        _REPO_BYTES_CACHE[path] = data
        return data


_GIT_PATHS_CACHE: dict[tuple[str, ...], tuple[str, ...]] = {}


def _copy_module_tree(src: Path, dst: Path, suffixes: tuple[str, ...], ignore_shared: bool = False) -> None:
    def ignore(dirpath: str, names: list[str]) -> set[str]:
        ignored: set[str] = set()
        dp = Path(dirpath)
        for name in names:
            if ignore_shared and name == "shared":
                ignored.add(name)
                continue
            if dp == src and src.name == "MacShell" and name == "assets" and (src / "assets").is_dir():
                ignored.add(name)
                continue
            p = dp / name
            if p.is_file() and not p.is_symlink() and p.suffix not in suffixes:
                ignored.add(name)
        return ignored

    shutil.copytree(src, dst, symlinks=False, ignore=ignore)


def derive_qml_sinks_inventory(qml_root: Path = QMLTYPES_ROOT) -> dict:
    """Mechanically derive all top-level and recursive nested/grouped URL/component sinks from Qt6 + Quickshell .qmltypes."""
    qmltypes_files: list[Path] = []
    for rel in QMLTYPES_SCAN_TARGETS:
        sr = qml_root / rel
        if sr.is_file():
            qmltypes_files.append(sr)
        elif sr.is_dir():
            qmltypes_files.extend(sorted(sr.rglob("*.qmltypes")))

    use_cache = os.environ.get("MACSHELL_CHECK_NOCACHE", "").strip() != "1"
    cache_path: Path | None = None
    sig_key = ""
    if use_cache:
        try:
            now_ns = __import__("time").time_ns()
            sig_parts = [f"v2\0self={_self_source_sha256()}\0root={qml_root.resolve()}"]
            racy = False
            for p in qmltypes_files:
                st = p.stat()
                if (now_ns - st.st_mtime_ns) < _QML_SINKS_CACHE_RACY_NS or (now_ns - st.st_ctime_ns) < _QML_SINKS_CACHE_RACY_NS:
                    racy = True
                    break
                sig_parts.append(
                    f"{p.relative_to(qml_root).as_posix()}:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}:{st.st_ctime_ns}"
                )
            if not racy:
                sig_key = hashlib.sha256("\0".join(sig_parts).encode("utf-8")).hexdigest()
                cache_path = _qml_audit_cache_dir() / "qml-sinks-v1.json"
                if cache_path.is_file():
                    cached = json.loads(cache_path.read_text(encoding="utf-8"))
                    if isinstance(cached, dict) and cached.get("sig") == sig_key and isinstance(cached.get("inventory"), dict):
                        return cached["inventory"]
        except (OSError, ValueError):
            cache_path = None
            sig_key = ""

    url_props: dict[str, set[str]] = {}
    comp_props: dict[str, set[str]] = {}
    loader_methods: dict[str, set[str]] = {}
    protos: dict[str, str] = {}
    class_props: dict[str, dict[str, str]] = {}

    for f in qmltypes_files:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        cur_comp = ""
        i = 0
        n = len(lines)
        while i < n:
            ln = lines[i]
            if _COMP_START_RE.match(ln):
                cur_comp = ""
                for j in range(i + 1, min(i + 10, n)):
                    if not cur_comp:
                        m = _NAME_RE.search(lines[j])
                        if m:
                            cur_comp = m.group(1)
                    pm = _PROTO_RE.search(lines[j])
                    if pm and cur_comp:
                        protos[cur_comp] = pm.group(1)
                i += 1
                continue
            if _PROP_START_RE.match(ln):
                depth = ln.count("{") - ln.count("}")
                block = [ln]
                i += 1
                while i < n and depth > 0:
                    depth += lines[i].count("{") - lines[i].count("}")
                    block.append(lines[i])
                    i += 1
                txt = "\n".join(block)
                nm = _NAME_RE.search(txt)
                tp = _TYPE_RE.search(txt)
                if nm and tp:
                    pname, ptype = nm.group(1), tp.group(1)
                    if cur_comp:
                        class_props.setdefault(cur_comp, {})[pname] = ptype
                    if ptype == "QUrl":
                        url_props.setdefault(pname, set()).add(f"{cur_comp}:{ptype}")
                    elif ptype in ("QQmlComponent", "QQmlComponent*"):
                        comp_props.setdefault(pname, set()).add(f"{cur_comp}:{ptype}")
                    elif cur_comp == "QQuickStackView" and pname == "initialItem":
                        url_props.setdefault(pname, set()).add(f"{cur_comp}:{ptype}")
                    elif "FileView" in cur_comp and pname == "path":
                        url_props.setdefault(pname, set()).add(f"{cur_comp}:{ptype}")
                continue
            if _METH_START_RE.match(ln):
                depth = ln.count("{") - ln.count("}")
                block = [ln]
                i += 1
                while i < n and depth > 0:
                    depth += lines[i].count("{") - lines[i].count("}")
                    block.append(lines[i])
                    i += 1
                txt = "\n".join(block)
                nm = _NAME_RE.search(txt)
                if not nm:
                    continue
                mname = nm.group(1)
                ptypes = [
                    tm.group(1)
                    for pm in re.finditer(r"Parameter\s*\{([^}]*)\}", txt, re.S)
                    for tm in [_TYPE_RE.search(pm.group(1))]
                    if tm
                ]
                has_url_param = any(pt in _URL_COMP_TYPES for pt in ptypes)
                is_comp_loader = (
                    mname in _COMP_METHOD_HINTS
                    and (
                        cur_comp in _COMP_LOADER_CLASSES
                        or any(pt in _URL_COMP_TYPES or pt in ("QVariant", "QQmlV4FunctionPtr", "QJSValue") for pt in ptypes)
                    )
                )
                if has_url_param or is_comp_loader:
                    loader_methods.setdefault(mname, set()).add(f"{cur_comp}({','.join(ptypes)})")
                continue
            i += 1

    url_props.setdefault("path", set()).add("FileView:QString")

    # Recursively expand object-typed properties (e.g. QQuickTextEdit.textDocument(QQuickTextDocument).source:QUrl)
    all_props_cache: dict[str, dict[str, str]] = {}

    def all_props(cls: str, seen: set[str] | None = None) -> dict[str, str]:
        if cls in all_props_cache:
            return all_props_cache[cls]
        if seen is None:
            seen = set()
        if not cls or cls in seen:
            return {}
        seen.add(cls)
        out = dict(all_props(protos.get(cls, ""), seen))
        out.update(class_props.get(cls, {}))
        all_props_cache[cls] = out
        return out

    # Depth-first over object-typed properties; cycle guard on the class path, depth cap for grouped chains.
    nested_url_props: dict[str, set[str]] = {}

    def expand(root_cls: str, path: list[str], cls: str, chain: tuple[str, ...]) -> None:
        if len(path) > 4:
            return
        for sp, st in all_props(cls).items():
            base = st.rstrip("*").strip()
            if st == "QUrl":
                nested_url_props.setdefault(".".join(path + [sp]), set()).add(
                    f"{root_cls}.{'.'.join(path + [sp])}:QUrl"
                )
            elif (base in class_props or base in protos) and base not in chain:
                expand(root_cls, path + [sp], base, chain + (base,))

    for cls in sorted(class_props.keys()):
        for pname, ptype in class_props[cls].items():
            base1 = ptype.rstrip("*").strip()
            if base1 in class_props or base1 in protos:
                expand(cls, [pname], base1, (cls, base1))

    inventory = {
        "qmltypes_files_scanned": [p.relative_to(qml_root).as_posix() for p in qmltypes_files],
        "url_properties": sorted(url_props.keys()),
        "nested_url_properties": sorted(nested_url_props.keys()),
        "component_properties": sorted(comp_props.keys()),
        "loader_methods": sorted(loader_methods.keys()),
        "url_property_sources": {k: sorted(v) for k, v in sorted(url_props.items())},
        "nested_url_property_sources": {k: sorted(v) for k, v in sorted(nested_url_props.items())},
        "component_property_sources": {k: sorted(v) for k, v in sorted(comp_props.items())},
        "loader_method_sources": {k: sorted(v) for k, v in sorted(loader_methods.items())},
    }
    if use_cache and cache_path is not None and sig_key:
        _atomic_write_json(cache_path, {"sig": sig_key, "inventory": inventory})
    return inventory


# Unified Qt6 C++ audit tool (R10):
#   --ast <cfg_dir> <other_name> <repo_root> <sinks_tsv> <allowlist_tsv> <file...>
#       1. Computed method calls `x[expr](...)`: unconditionally rejected unless `expr` is a StringLiteral
#          (then routed through the exact same method rules as `x.name(...)`) or explicitly allowlisted.
#       2. Plain-local-map rule: ONLY top-level `var`/`const` in the function/handler body initialized
#          strictly to `{}` / `[]` / `Object.assign({}, ...)`, never shadowed by a QML id, and NEVER
#          rebound anywhere (assignment, destructuring, for-of/for-in, ++/--, nested declaration).
#       3. Transitive local QML root-type resolution across cfg_dir (wrappers around StackView/Loader/Image
#          inherit the root type's sinks and alias bans).
#       4. Allowlist keys bind to: full enclosing function/handler source hash (`scope_sha256`), resolved
#          target QML type (`target_type`), RHS same-file QML property dependency hash (`rhs_deps_sha256`),
#          normalized expression hash (`expr_sha256`), AND exact `expected_count`.
#       5. Sink inventory includes top-level AND recursive nested/grouped URL properties (e.g. textDocument.source).
QML_AUDIT_CPP = r"""
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QDirIterator>
#include <QRegularExpression>
#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <QQmlAbstractUrlInterceptor>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QUrl>
#include <QVariantMap>
#include "stub_wlr.h"
#include <private/qqmljsast_p.h>
#include <private/qqmljsastvisitor_p.h>
#include <private/qqmljsengine_p.h>
#include <private/qqmljslexer_p.h>
#include <private/qqmljsparser_p.h>
#include <cstdio>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <vector>

using namespace QQmlJS::AST;

static QString qualifiedName(UiQualifiedId *id) {
    QStringList parts;
    for (auto *cur = id; cur; cur = cur->next)
        parts.append(cur->name.toString());
    return parts.join(QLatin1Char('.'));
}

static QString shortTypeName(const QString &tname) {
    int dot = tname.lastIndexOf(QLatin1Char('.'));
    return dot >= 0 ? tname.mid(dot + 1) : tname;
}

static bool isWithinDir(const QString &targetPath, const QString &rootDir) {
    QString normTarget = QDir::cleanPath(QFileInfo(targetPath).canonicalFilePath());
    if (normTarget.isEmpty())
        normTarget = QDir::cleanPath(QFileInfo(targetPath).absoluteFilePath());
    QString normRoot = QDir::cleanPath(QFileInfo(rootDir).canonicalFilePath());
    if (normRoot.isEmpty())
        normRoot = QDir::cleanPath(QFileInfo(rootDir).absoluteFilePath());
    if (normTarget == normRoot) return true;
    return normTarget.startsWith(normRoot + QLatin1Char('/'));
}

static QString checkUrlInModule(const QString &sourceFile, const QString &raw, const QString &cfgDir) {
    if (raw.isEmpty()) return QString();
    QUrl base = QUrl::fromLocalFile(QFileInfo(sourceFile).absoluteFilePath());
    QUrl resolved = base.resolved(QUrl(raw));
    if (!resolved.isValid())
        return QStringLiteral("invalid URL: ") + raw;
    QString scheme = resolved.scheme().toLower();
    if (scheme == QLatin1String("qrc"))
        return QString();
    if (scheme == QLatin1String("file")) {
        QString local = resolved.toLocalFile();
        // shared/ sits next to the config folders in the repo (and is copied into them on install); it is an
        // intentional module boundary, not an escape.
        QString sharedDir = QFileInfo(cfgDir).dir().filePath(QStringLiteral("shared"));
        if (!isWithinDir(local, cfgDir) && !isWithinDir(local, sharedDir))
            return QStringLiteral("URL escapes module (") + raw + QStringLiteral(" -> ") + local + QStringLiteral(")");
        return QString();
    }
    return QStringLiteral("disallowed URL scheme '") + scheme + QStringLiteral("' in ") + raw;
}

static bool hasQmlAssetSuffix(const QString &s) {
    QString dec = QUrl::fromPercentEncoding(s.toUtf8());
    int q = dec.indexOf(QLatin1Char('?'));
    if (q >= 0) dec = dec.left(q);
    int h = dec.indexOf(QLatin1Char('#'));
    if (h >= 0) dec = dec.left(h);
    QString lo = dec.toLower();
    return lo.endsWith(QLatin1String(".qml"))
        || lo.endsWith(QLatin1String(".js"))
        || lo.endsWith(QLatin1String(".frag"))
        || lo.endsWith(QLatin1String(".qsb"));
}

static QString sliceSrc(const QString &src, Node *n) {
    if (!n) return QString();
    auto s = n->firstSourceLocation();
    auto e = n->lastSourceLocation();
    if (!s.isValid() || !e.isValid()) return QString();
    quint32 start = s.offset;
    quint32 end = e.offset + e.length;
    if (start > static_cast<quint32>(src.size()) || end > static_cast<quint32>(src.size()) || end < start)
        return QString();
    return src.mid(start, end - start).simplified();
}

static QString sha256Hex(const QString &text) {
    return QString::fromLatin1(QCryptographicHash::hash(text.toUtf8(), QCryptographicHash::Sha256).toHex());
}

static ExpressionNode *unwrapExpr(ExpressionNode *e) {
    while (auto *ne = cast<NestedExpression *>(e))
        e = ne->expression;
    return e;
}

static bool evalPureStringLiteral(ExpressionNode *e, QString &outLit) {
    e = unwrapExpr(e);
    if (!e) return false;
    if (auto *sl = cast<StringLiteral *>(e)) {
        outLit = sl->value.toString();
        return true;
    }
    if (auto *be = cast<BinaryExpression *>(e)) {
        if (be->op == QSOperator::Add) {
            QString l, r;
            if (evalPureStringLiteral(be->left, l) && evalPureStringLiteral(be->right, r)) {
                outLit = l + r;
                return true;
            }
        }
        return false;
    }
    if (auto *ce = cast<CallExpression *>(e)) {
        if (auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base))) {
            if (auto *id = cast<IdentifierExpression *>(unwrapExpr(fm->base))) {
                if (id->name == QLatin1String("Qt") && fm->name == QLatin1String("resolvedUrl")) {
                    if (ce->arguments && !ce->arguments->next) {
                        return evalPureStringLiteral(ce->arguments->expression, outLit);
                    }
                }
            }
        }
    }
    return false;
}

static bool isSafeNonUrlPathProperty(const QString &typeName, const QString &propLast) {
    // PathSvg.path is an SVG path-data string (QString), never a file or URL sink.
    return typeName == QLatin1String("PathSvg") && propLast == QLatin1String("path");
}

static bool isSafeNonUrlPathLiteral(const QString &typeName, const QString &propLast, const QString &lit) {
    if (propLast != QLatin1String("path")) return false;
    if (typeName == QLatin1String("PathSvg")) return true;
    if (lit.startsWith(QLatin1String("/proc/")) || lit.endsWith(QLatin1String(".json")) || lit.endsWith(QLatin1String(".md")))
        return true;
    return false;
}

static bool isAssignmentOp(int op) {
    switch (op) {
    case QSOperator::Assign:
    case QSOperator::InplaceAdd:
    case QSOperator::InplaceSub:
    case QSOperator::InplaceMul:
    case QSOperator::InplaceDiv:
    case QSOperator::InplaceMod:
    case QSOperator::InplaceExp:
    case QSOperator::InplaceAnd:
    case QSOperator::InplaceOr:
    case QSOperator::InplaceXor:
    case QSOperator::InplaceLeftShift:
    case QSOperator::InplaceRightShift:
    case QSOperator::InplaceURightShift:
        return true;
    default:
        return false;
    }
}

static bool isQtSafeMember(const QString &name) {
    if (name.startsWith(QLatin1String("Key_"))) return true;
    static const std::set<QString> safe = {
        QStringLiteral("AllButtons"), QStringLiteral("AltModifier"), QStringLiteral("ArrowCursor"),
        QStringLiteral("binding"), QStringLiteral("BottomEdge"), QStringLiteral("callLater"),
        QStringLiteral("Checked"), QStringLiteral("ClosedHandCursor"), QStringLiteral("color"),
        QStringLiteral("ControlModifier"), QStringLiteral("CrossCursor"), QStringLiteral("darker"),
        QStringLiteral("exit"), QStringLiteral("fontFamilies"), QStringLiteral("formatDate"), QStringLiteral("formatDateTime"),
        QStringLiteral("formatTime"), QStringLiteral("FramelessWindowHint"), QStringLiteral("hsla"),
        QStringLiteral("IBeamCursor"), QStringLiteral("LeftButton"), QStringLiteral("LeftEdge"),
        QStringLiteral("locale"), QStringLiteral("MetaModifier"), QStringLiteral("MiddleButton"),
        QStringLiteral("NoButton"), QStringLiteral("OpenHandCursor"), QStringLiteral("point"),
        QStringLiteral("PointingHandCursor"), QStringLiteral("quit"), QStringLiteral("rect"),
        QStringLiteral("rgba"), QStringLiteral("RightButton"), QStringLiteral("RightEdge"),
        QStringLiteral("ShiftModifier"), QStringLiteral("size"), QStringLiteral("SizeBDiagCursor"),
        QStringLiteral("SizeFDiagCursor"), QStringLiteral("SizeHorCursor"), QStringLiteral("SizeVerCursor"),
        QStringLiteral("TopEdge"), QStringLiteral("uiLanguage"), QStringLiteral("vector2d"),
        QStringLiteral("vector4d"), QStringLiteral("Window"),
    };
    return safe.count(name) > 0;
}

static bool isPlainMapOrArrayInit(ExpressionNode *init) {
    init = unwrapExpr(init);
    if (!init) return false;
    if (auto *op = cast<ObjectPattern *>(init))
        return !op->properties;
    if (auto *ap = cast<ArrayPattern *>(init))
        return !ap->elements;
    if (auto *ce = cast<CallExpression *>(init)) {
        if (auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base))) {
            // R11: copies like `xs.filter(f)` / `(xs || []).slice()` count as fresh arrays. Threat model is agent
            // mistakes, not deliberate bypass: a receiver whose own filter/slice returns a StackView is a known hole.
            if (fm->name == QLatin1String("filter") || fm->name == QLatin1String("slice")
                || fm->name == QLatin1String("map") || fm->name == QLatin1String("concat"))
                return true;
            if (auto *id = cast<IdentifierExpression *>(unwrapExpr(fm->base))) {
                if (id->name == QLatin1String("Object") && fm->name == QLatin1String("assign") && ce->arguments) {
                    auto *a0 = cast<ObjectPattern *>(unwrapExpr(ce->arguments->expression));
                    if (a0 && !a0->properties) return true;
                }
            }
        }
    }
    return false;
}

static QString functionSig(FunctionExpression *fn) {
    QString nm = fn->name.isEmpty() ? QStringLiteral("<anon>") : fn->name.toString();
    QStringList params;
    for (auto *f = fn->formals; f; f = f->next) {
        if (f->element)
            params.append(f->element->bindingIdentifier.toString());
    }
    return QStringLiteral("fn:") + nm + QLatin1Char('(') + params.join(QLatin1Char(',')) + QLatin1Char(')');
}

// Helper: collect all IdentifierExpression / PatternElement binding identifiers in a subtree
class IdentCollector : public Visitor {
public:
    std::set<QString> names;
    void throwRecursionDepthError() override {}
    bool visit(IdentifierExpression *n) override { names.insert(n->name.toString()); return true; }
    bool visit(PatternElement *n) override {
        if (!n->bindingIdentifier.isEmpty()) names.insert(n->bindingIdentifier.toString());
        return true;
    }
};

// Module-wide pre-pass: map local QML type names (`R10Stack`, inline `component X: StackView`, qmldir aliases)
// -> root QML type (`StackView`), transitively. A name with two different roots is ambiguous and reported.
class InlineComponentCollector : public Visitor {
public:
    std::vector<std::pair<QString, QString>> found;
    void throwRecursionDepthError() override {}
    bool visit(UiInlineComponent *n) override {
        if (n->component)
            found.emplace_back(n->name.toString(), shortTypeName(qualifiedName(n->component->qualifiedTypeNameId)));
        return true;
    }
};

static std::map<QString, QString> buildLocalRootTypeMap(const QString &cfgDir, std::set<QString> &ambiguous) {
    std::map<QString, std::set<QString>> roots;
    std::map<QString, QString> fileRoot;  // absolute file path -> root short type
    QDirIterator it(cfgDir, QStringList{QStringLiteral("*.qml")}, QDir::Files, QDirIterator::Subdirectories);
    while (it.hasNext()) {
        QString p = it.next();
        QFile f(p);
        if (!f.open(QIODevice::ReadOnly)) continue;
        QString src = QString::fromUtf8(f.readAll());
        QQmlJS::Engine eng;
        QQmlJS::Lexer lex(&eng);
        lex.setCode(src, 1, true);
        QQmlJS::Parser parser(&eng);
        if (!parser.parse() || !parser.rootNode()) continue;
        auto *prog = cast<UiProgram *>(parser.rootNode());
        if (!prog) continue;
        InlineComponentCollector icc;
        Node::accept(prog, &icc);
        for (const auto &kv : icc.found) roots[kv.first].insert(kv.second);
        if (prog->members && prog->members->member) {
            if (auto *obj = cast<UiObjectDefinition *>(prog->members->member)) {
                QString root = shortTypeName(qualifiedName(obj->qualifiedTypeNameId));
                fileRoot[QFileInfo(p).absoluteFilePath()] = root;
                QString typeName = QFileInfo(p).completeBaseName();
                if (!typeName.isEmpty() && typeName[0].isUpper()) roots[typeName].insert(root);
            }
        }
    }
    QDirIterator qd(cfgDir, QStringList{QStringLiteral("qmldir")}, QDir::Files, QDirIterator::Subdirectories);
    while (qd.hasNext()) {
        QString p = qd.next();
        QFile f(p);
        if (!f.open(QIODevice::ReadOnly)) continue;
        for (const QString &line : QString::fromUtf8(f.readAll()).split(QLatin1Char('\n'))) {
            QStringList t = line.simplified().split(QLatin1Char(' '), Qt::SkipEmptyParts);
            if (!t.isEmpty() && (t[0] == QLatin1String("singleton") || t[0] == QLatin1String("internal"))) t.removeFirst();
            if (t.size() < 2 || !t.last().endsWith(QLatin1String(".qml"))) continue;
            QString target = QFileInfo(QFileInfo(p).absolutePath() + QLatin1Char('/') + t.last()).absoluteFilePath();
            auto fr = fileRoot.find(target);
            roots[t[0]].insert(fr != fileRoot.end() ? fr->second : QStringLiteral("?unresolved-qmldir"));
        }
    }
    std::map<QString, QString> direct;
    for (const auto &kv : roots) {
        if (kv.second.size() > 1) ambiguous.insert(kv.first);
        direct[kv.first] = *kv.second.begin();
    }
    std::map<QString, QString> resolved;
    for (const auto &kv : direct) {
        QString cur = kv.second;
        std::set<QString> seen = { kv.first };
        while (direct.count(cur) && !seen.count(cur)) {
            seen.insert(cur);
            if (ambiguous.count(cur)) ambiguous.insert(kv.first);
            cur = direct[cur];
        }
        resolved[kv.first] = cur;
    }
    return resolved;
}

static QString resolveType(const std::map<QString, QString> &localRoots, const QString &shortTy) {
    auto it = localRoots.find(shortTy);
    return it != localRoots.end() ? it->second : shortTy;
}

// Per-file pre-pass: any declaration named `Qt` (var/let/const, parameter, function, property, signal, id, import
// qualifier, component) would stand in for the global `Qt.resolvedUrl`, and any one named `setSource` for
// Loader.setSource (an override in a Loader subclass); both are rejected wherever they appear.
class ReservedDeclCollector : public Visitor {
public:
    std::vector<std::pair<QString, Node *>> found;
    void throwRecursionDepthError() override {}
    void check(QStringView name, Node *n) {
        if (name == QLatin1String("Qt") || name == QLatin1String("setSource")) found.emplace_back(name.toString(), n);
    }
    bool visit(PatternElement *n) override { check(n->bindingIdentifier, n); return true; }
    bool visit(PatternProperty *n) override { check(n->bindingIdentifier, n); return true; }
    bool visit(FunctionExpression *n) override { check(n->name, n); return true; }
    bool visit(FunctionDeclaration *n) override { check(n->name, n); return true; }
    bool visit(ClassExpression *n) override { check(n->name, n); return true; }
    bool visit(ClassDeclaration *n) override { check(n->name, n); return true; }
    bool visit(UiPublicMember *n) override { check(n->name, n); return true; }
    bool visit(UiParameterList *n) override { check(n->name, n); return true; }
    bool visit(UiImport *n) override { check(n->importId, n); return true; }
    bool visit(UiInlineComponent *n) override { check(n->name, n); return true; }
    bool visit(UiEnumDeclaration *n) override { check(n->name, n); return true; }
    bool visit(UiScriptBinding *n) override {
        if (qualifiedName(n->qualifiedId) == QLatin1String("id"))
            if (auto *es = cast<ExpressionStatement *>(n->statement))
                if (auto *id = cast<IdentifierExpression *>(unwrapExpr(es->expression))) check(id->name, n);
        return true;
    }
};

// Any object or array literal in a setSource() initial-properties value outside a function body: Qt applies a nested
// object to a grouped property, so `{ cfg: { source: x } }` would reach a URL sink past the top-level key check.
class AggregateLiteralFinder : public Visitor {
public:
    bool found = false;
    void throwRecursionDepthError() override { found = true; }
    bool visit(ObjectPattern *) override { found = true; return false; }
    bool visit(ArrayPattern *) override { found = true; return false; }
    bool visit(FunctionExpression *) override { return false; }
    bool visit(FunctionDeclaration *) override { return false; }
};

// Per-file pre-pass: collect QML object ids (with transitive resolved root type!) and QML property declarations
class FileMetaCollector : public Visitor {
public:
    const std::map<QString, QString> *localRoots = nullptr;
    QString src;
    std::map<QString, QString> idTypes;
    std::map<QString, QString> propDecls;
    std::map<QString, QString> propTypes;
    // R12: file properties that can hold a StackView -> true if declared as StackView, false if an untyped/Item value
    // without a literal initializer
    std::map<QString, bool> stackViewProps;
    bool fileUrlImported = false;
    bool fileUrlMethodShadowed = false;
    bool stringNameMethodShadowed = false;
    int fileUrlAliasImports = 0;
    int localFileUrlDecls = 0;
    int localFileUrlSafeDecls = 0;
    bool rootHasLocalFileUrlProperty = false;
    QString rootId;
    int objDepth = 0;
    void throwRecursionDepthError() override {}
    void captureRootId(UiObjectInitializer *init) {
        if (!init || !rootId.isEmpty()) return;
        for (auto *m = init->members; m; m = m->next) {
            if (auto *sb = cast<UiScriptBinding *>(m->member)) {
                if (qualifiedName(sb->qualifiedId) == QLatin1String("id")) {
                    if (auto *es = cast<ExpressionStatement *>(sb->statement)) {
                        if (auto *id = cast<IdentifierExpression *>(unwrapExpr(es->expression)))
                            rootId = id->name.toString();
                    }
                }
            }
        }
    }
    void inspectObj(const QString &typeName, UiObjectInitializer *init, bool isRoot = false) {
        QString shortTy = shortTypeName(typeName);
        QString rootTy = localRoots ? resolveType(*localRoots, shortTy) : shortTy;
        if (!init) return;
        for (auto *m = init->members; m; m = m->next) {
            if (auto *sb = cast<UiScriptBinding *>(m->member)) {
                if (qualifiedName(sb->qualifiedId) == QLatin1String("id")) {
                    if (auto *es = cast<ExpressionStatement *>(sb->statement)) {
                        if (auto *id = cast<IdentifierExpression *>(unwrapExpr(es->expression))) {
                            idTypes[id->name.toString()] = rootTy;
                        }
                    }
                }
            } else if (auto *pm = cast<UiPublicMember *>(m->member)) {
                if (pm->type == UiPublicMember::Property && !pm->name.isEmpty()) {
                    if (isRoot && pm->name == QLatin1String("localFileUrl"))
                        rootHasLocalFileUrlProperty = true;
                    propDecls[pm->name.toString()] = sliceSrc(src, pm);
                    QString ty = pm->memberType ? shortTypeName(qualifiedName(pm->memberType)) : QString();
                    QString tyRoot = localRoots ? resolveType(*localRoots, ty) : ty;
                    propTypes[pm->name.toString()] = tyRoot;
                    auto *es = cast<ExpressionStatement *>(pm->statement);
                    ExpressionNode *init0 = es ? unwrapExpr(es->expression) : nullptr;
                    bool literalInit = init0 && (cast<ArrayPattern *>(init0) || cast<ObjectPattern *>(init0)
                        || cast<StringLiteral *>(init0) || cast<NumericLiteral *>(init0) || cast<TemplateLiteral *>(init0));
                    if (tyRoot == QLatin1String("StackView"))
                        stackViewProps[pm->name.toString()] = true;
                    else if ((ty == QLatin1String("var") || ty == QLatin1String("variant") || ty == QLatin1String("Item")
                              || ty == QLatin1String("QtObject")) && !literalInit)
                        stackViewProps[pm->name.toString()] = false;
                }
            }
        }
    }
    bool visit(UiImport *n) override {
        if (n->importId.toString() == QLatin1String("FileUrl")) {
            ++fileUrlAliasImports;
            QString f = n->fileName.toString().trimmed();
            fileUrlImported = fileUrlAliasImports == 1
                && (f == QLatin1String("shared/FileUrl.js") || f == QLatin1String("../shared/FileUrl.js"));
        }
        return true;
    }
    bool visit(FunctionDeclaration *n) override {
        if (n->name == QLatin1String("FileUrl")) fileUrlMethodShadowed = true;
        if (n->name == QLatin1String("String")) stringNameMethodShadowed = true;
        if (n->name == QLatin1String("localFileUrl")) {
            ++localFileUrlDecls;
            static const QRegularExpression wrapperRe(QStringLiteral(
                "^function\\s+localFileUrl\\s*\\(\\s*path\\s*\\)\\s*\\{\\s*return\\s+FileUrl\\.fromPath\\s*\\(\\s*path\\s*\\)\\s*;?\\s*\\}$"));
            if (objDepth == 1 && wrapperRe.match(sliceSrc(src, n).simplified()).hasMatch()) ++localFileUrlSafeDecls;
        }
        return true;
    }
    bool visit(UiObjectDefinition *n) override {
        bool isRoot = objDepth == 0;
        if (isRoot) captureRootId(n->initializer);
        inspectObj(qualifiedName(n->qualifiedTypeNameId), n->initializer, isRoot);
        ++objDepth;
        return true;
    }
    void endVisit(UiObjectDefinition *) override { if (objDepth > 0) --objDepth; }
    bool visit(UiObjectBinding *n) override {
        bool isRoot = objDepth == 0;
        inspectObj(qualifiedName(n->qualifiedTypeNameId), n->initializer, isRoot);
        ++objDepth;
        return true;
    }
    void endVisit(UiObjectBinding *) override { if (objDepth > 0) --objDepth; }
};

// Sound PlainLocalMap analyzer (R10 #2):
// - Candidates are ONLY top-level `var`/`const` declarations directly in the function/handler body
//   initialized strictly to `{}` / `[]` / `Object.assign({}, ...)`, NOT shadowing any QML id, NOT declared twice.
// - Disqualified if rebound ANYWHERE in the scope via assignment, destructuring, for-of/for-in, ++/--, or nested decl!
// Collect identifiers directly rebound by an assignment LHS (bare `x = ...`, destructuring `[x] = ...` / `({a: x} = ...)`,
// NOT property writes `x[k] = ...` or `x.p = ...` which mutate an object rather than rebinding `x`).
class DirectRebindIdentCollector : public Visitor {
public:
    std::set<QString> names;
    void throwRecursionDepthError() override {}
    bool visit(FieldMemberExpression *) override { return false; }
    bool visit(ArrayMemberExpression *) override { return false; }
    bool visit(IdentifierExpression *n) override { names.insert(n->name.toString()); return true; }
    bool visit(PatternElement *n) override {
        if (!n->bindingIdentifier.isEmpty()) names.insert(n->bindingIdentifier.toString());
        return true;
    }
};

class RebindDisqualifier : public Visitor {
public:
    std::set<QString> disqualified;
    std::set<QString> allLocalVars;
    std::set<Node *> topDeclNodes;
    std::map<QString, std::set<QString>> localVarInitRefs;
    std::map<QString, std::vector<ExpressionNode *>> localVarSources;
    void throwRecursionDepthError() override {}
    bool visit(PatternElement *n) override {
        if (!n->bindingIdentifier.isEmpty()) {
            QString vn = n->bindingIdentifier.toString();
            allLocalVars.insert(vn);
            if (n->initializer) {
                localVarSources[vn].push_back(n->initializer);
                IdentCollector ic;
                Node::accept(n->initializer, &ic);
                for (const QString &r : ic.names) localVarInitRefs[vn].insert(r);
            }
            if (!topDeclNodes.count(n))
                disqualified.insert(vn);
        }
        return true;
    }
    bool visit(BinaryExpression *n) override {
        if (isAssignmentOp(n->op)) {
            DirectRebindIdentCollector ic;
            Node::accept(n->left, &ic);
            for (const QString &nm : ic.names) { disqualified.insert(nm); localVarSources[nm].push_back(n->right); }
        }
        return true;
    }
    bool visit(ForEachStatement *n) override {
        if (n->lhs) {
            IdentCollector ic;
            Node::accept(n->lhs, &ic);
            for (const QString &nm : ic.names) { disqualified.insert(nm); localVarSources[nm].push_back(n->expression); }
        }
        return true;
    }
    bool visit(PreIncrementExpression *n) override {
        IdentCollector ic; Node::accept(n->expression, &ic);
        for (const QString &nm : ic.names) disqualified.insert(nm);
        return true;
    }
    bool visit(PreDecrementExpression *n) override {
        IdentCollector ic; Node::accept(n->expression, &ic);
        for (const QString &nm : ic.names) disqualified.insert(nm);
        return true;
    }
    bool visit(PostIncrementExpression *n) override {
        IdentCollector ic; Node::accept(n->base, &ic);
        for (const QString &nm : ic.names) disqualified.insert(nm);
        return true;
    }
    bool visit(PostDecrementExpression *n) override {
        IdentCollector ic; Node::accept(n->base, &ic);
        for (const QString &nm : ic.names) disqualified.insert(nm);
        return true;
    }
};

struct ScopeFrame {
    QString label;
    QString scopeSha256;
    std::set<QString> plainLocalMaps;
    std::set<QString> localVars;
    std::map<QString, std::set<QString>> localVarInitRefs;
    std::map<QString, std::vector<ExpressionNode *>> localVarSources;  // initializers and rebinds (R12)
    // R2-Wave 10 Rule 5: block-local var/const strictly initialized to {}/[]/Object.assign({}, ...),
    // declared exactly once in the function, never a QML id or QML property, never rebound anywhere in the function.
    // Maps VariableStatement* (only direct statements of a Block/body StatementList) -> eligible variable names.
    std::map<VariableStatement *, std::set<QString>> blockPlainDeclMap;
};

// Collect VariableStatement nodes directly owned by a Block's StatementList (never unbraced if/for/while or case labels!).
class DirectBlockVarStmtCollector : public Visitor {
public:
    std::vector<VariableStatement *> stmts;
    void throwRecursionDepthError() override {}
    bool visit(FunctionDeclaration *) override { return false; }
    bool visit(FunctionExpression *) override { return false; }
    bool visit(Block *b) override {
        for (auto *sl = b->statements; sl; sl = sl->next) {
            if (auto *vs = cast<VariableStatement *>(sl->statement))
                stmts.push_back(vs);
        }
        return true;
    }
};

static ScopeFrame analyzeScopeFrame(
    const QString &label,
    const QString &src,
    Node *scopeNode,
    StatementList *topStmts,
    FormalParameterList *formals,
    const std::map<QString, QString> &idTypes,
    const std::map<QString, QString> &propDecls
) {
    ScopeFrame fr;
    fr.label = label;
    fr.scopeSha256 = sha256Hex(sliceSrc(src, scopeNode));

    std::set<QString> candidates;
    std::set<QString> seenTopNames;
    std::set<QString> dupNames;
    std::set<Node *> topDeclNodes;
    std::map<QString, int> allDeclCounts;
    std::map<VariableStatement *, std::set<QString>> blockCandidates;

    // Collect direct top-level `var` / `const` declarations in `topStmts`.
    for (auto *sl = topStmts; sl; sl = sl->next) {
        auto *vs = cast<VariableStatement *>(sl->statement);
        if (!vs) continue;
        auto kwLoc = vs->firstSourceLocation();
        QString kw = src.mid(kwLoc.offset, kwLoc.length).trimmed();
        bool isVarOrConst = (kw == QLatin1String("var") || kw == QLatin1String("const"));
        for (auto *vd = vs->declarations; vd; vd = vd->next) {
            PatternElement *pe = vd->declaration;
            if (!pe || pe->bindingIdentifier.isEmpty()) continue;
            QString vn = pe->bindingIdentifier.toString();
            if (seenTopNames.count(vn)) dupNames.insert(vn);
            seenTopNames.insert(vn);
            if (isVarOrConst && isPlainMapOrArrayInit(pe->initializer) && !idTypes.count(vn)) {
                candidates.insert(vn);
                topDeclNodes.insert(pe);
            }
        }
    }

    // Collect direct `var` / `const` declarations inside nested Block statements of the SAME function scope.
    DirectBlockVarStmtCollector bvc;
    if (topStmts) Node::accept(topStmts, &bvc);
    for (VariableStatement *vs : bvc.stmts) {
        auto kwLoc = vs->firstSourceLocation();
        QString kw = src.mid(kwLoc.offset, kwLoc.length).trimmed();
        if (kw != QLatin1String("var") && kw != QLatin1String("const")) continue;
        for (auto *vd = vs->declarations; vd; vd = vd->next) {
            PatternElement *pe = vd->declaration;
            if (!pe || pe->bindingIdentifier.isEmpty()) continue;
            QString vn = pe->bindingIdentifier.toString();
            if (!isPlainMapOrArrayInit(pe->initializer)) continue;
            if (idTypes.count(vn) || propDecls.count(vn)) continue;
            blockCandidates[vs].insert(vn);
            topDeclNodes.insert(pe);
        }
    }

    // Count ALL PatternElement binding identifiers in this function scope to reject any duplicate/shadowing declaration.
    class DeclCounter : public Visitor {
    public:
        std::map<QString, int> *counts = nullptr;
        void throwRecursionDepthError() override {}
        bool visit(PatternElement *n) override {
            if (!n->bindingIdentifier.isEmpty())
                (*counts)[n->bindingIdentifier.toString()]++;
            return true;
        }
    } dc;
    dc.counts = &allDeclCounts;
    if (topStmts) Node::accept(topStmts, &dc);
    else if (scopeNode) Node::accept(scopeNode, &dc);

    RebindDisqualifier disq;
    disq.topDeclNodes = topDeclNodes;
    if (topStmts) Node::accept(topStmts, &disq);
    else if (scopeNode) Node::accept(scopeNode, &disq);

    for (auto *f = formals; f; f = f->next) {
        if (f->element && !f->element->bindingIdentifier.isEmpty()) {
            QString pn = f->element->bindingIdentifier.toString();
            disq.disqualified.insert(pn);
            disq.allLocalVars.insert(pn);
        }
    }

    for (const QString &c : candidates) {
        if (!disq.disqualified.count(c) && !dupNames.count(c))
            fr.plainLocalMaps.insert(c);
    }
    for (const auto &kv : blockCandidates) {
        for (const QString &c : kv.second) {
            if (!disq.disqualified.count(c) && allDeclCounts[c] == 1 && !dupNames.count(c))
                fr.blockPlainDeclMap[kv.first].insert(c);
        }
    }
    fr.localVars = std::move(disq.allLocalVars);
    fr.localVarInitRefs = std::move(disq.localVarInitRefs);
    fr.localVarSources = std::move(disq.localVarSources);
    return fr;
}

class LhsTargetCollector : public Visitor {
public:
    std::vector<FieldMemberExpression *> fields;
    std::vector<ArrayMemberExpression *> arrays;
    bool hasPattern = false;
    void throwRecursionDepthError() override {}
    bool visit(ArrayPattern *) override { hasPattern = true; return true; }
    bool visit(ObjectPattern *) override { hasPattern = true; return true; }
    bool visit(FieldMemberExpression *n) override { fields.push_back(n); return false; }
    bool visit(ArrayMemberExpression *n) override { arrays.push_back(n); return false; }
};

class AstAuditor : public Visitor {
public:
    QString filePath;
    QString relPath;
    QString cfgDir;
    QString otherName;
    QString src;
    const std::map<QString, QString> *localRoots = nullptr;
    const std::set<QString> *urlSinkProps = nullptr;
    const std::set<QString> *nestedUrlProps = nullptr;
    const std::set<QString> *loaderMethods = nullptr;
    const std::set<QString> *allowlist = nullptr;
    bool dumpAllowlist = false;
    std::map<QString, QString> idTypes;
    std::map<QString, QString> propDecls;
    std::map<QString, QString> propTypes;
    std::map<QString, bool> stackViewProps;
    bool fileUrlImported = false;
    bool fileUrlMethodShadowed = false;
    bool stringNameMethodShadowed = false;
    bool localFileUrlWrapperSafe = false;
    QString rootId;

    struct BlockLocalFrame {
        bool isFuncDeclBarrier = false;
        std::set<QString> vars;
    };
    std::vector<QString> typeStack;
    std::vector<std::map<QString, QString>> objPropTypesStack;
    std::vector<ScopeFrame> scopeStack;
    std::vector<BlockLocalFrame> blockLocalStack;
    std::set<Node *> allowedQtIdentifiers;
    std::set<Node *> allowedStackViewIdentifiers;
    std::set<Node *> allowedStackViewViewNodes;
    std::set<QString> jsTopLevelVars;
    std::set<Node *> allowedObjectAssignFields;
    std::set<Node *> allowedSetSourceFields;
    std::vector<QString> objIdStack;  // `id:` of each enclosing QML object, innermost last ("" when it has none)
    bool reservedDeclared = false;
    std::vector<QString> violations;

    QString currentType() const {
        return typeStack.empty() ? QStringLiteral("JS") : typeStack.back();
    }

    QString currentScope() const {
        return scopeStack.empty() ? QStringLiteral("<top>") : scopeStack.back().label;
    }

    QString currentScopeSha() const {
        return scopeStack.empty() ? QStringLiteral("top") : scopeStack.back().scopeSha256;
    }

    // Resolved in the nearest frame that declares the name, so a callback (`forEach(x => out.push(x))`) sees the
    // outer plain local; RebindDisqualifier walks nested functions, so any rebinding or shadowing there disqualifies.
    // R2-Wave 10 Rule 5: also accept block-local var/const strictly initialized to {}/[]/Object.assign({}, ...)
    // that lexically dominates the write within the same Block (never crossing a hoisted FunctionDeclaration barrier).
    bool isPlainLocalMap(const QString &varName) const {
        for (auto it = blockLocalStack.rbegin(); it != blockLocalStack.rend(); ++it) {
            if (it->vars.count(varName) > 0)
                return true;
            if (it->isFuncDeclBarrier)
                break;
        }
        for (auto it = scopeStack.rbegin(); it != scopeStack.rend(); ++it) {
            if (it->localVars.count(varName) > 0)
                return it->plainLocalMaps.count(varName) > 0;
        }
        return false;
    }

    static QString objectIdOf(UiObjectInitializer *init) {
        for (auto *m = init ? init->members : nullptr; m; m = m->next)
            if (auto *sb = cast<UiScriptBinding *>(m->member); sb && qualifiedName(sb->qualifiedId) == QLatin1String("id"))
                if (auto *es = cast<ExpressionStatement *>(sb->statement))
                    if (auto *id = cast<IdentifierExpression *>(unwrapExpr(es->expression))) return id->name.toString();
        return QString();
    }

    void collectObjPropTypes(UiObjectInitializer *init, std::map<QString, QString> &out) const {
        if (!init) return;
        for (auto *m = init->members; m; m = m->next) {
            auto *pm = cast<UiPublicMember *>(m->member);
            if (!pm || pm->type != UiPublicMember::Property || pm->name.isEmpty()) continue;
            QString ty = pm->memberType ? shortTypeName(qualifiedName(pm->memberType)) : QString();
            out[pm->name.toString()] = localRoots ? resolveType(*localRoots, ty) : ty;
        }
    }

    bool isSafeItemSourceRef(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (lastProp != QLatin1String("source")) return false;
        if (curType != QLatin1String("MultiEffect")
            && curType != QLatin1String("ShaderEffect")
            && curType != QLatin1String("Item"))
            return false;
        ExpressionNode *u = unwrapExpr(rhs);
        if (auto *cond = cast<ConditionalExpression *>(u)) {
            return isSafeItemSourceRef(curType, lastProp, cond->ok)
                && isSafeItemSourceRef(curType, lastProp, cond->ko);
        }
        if (auto *id = cast<IdentifierExpression *>(u)) {
            const QString nm = id->name.toString();
            if (isShadowedLocalVar(nm)) return false;
            // Only the innermost (current object) property scope may supply a typed Item property,
            // and any property declaration with the same name in an enclosing object rejects lookup
            // so ancestor/shadowing properties (e.g. string "file:///etc/passwd") cannot bypass audit.
            if (!objPropTypesStack.empty()) {
                auto pit = objPropTypesStack.back().find(nm);
                if (pit != objPropTypesStack.back().end()) {
                    return pit->second == QLatin1String("Item")
                        || pit->second == QLatin1String("Image")
                        || pit->second == QLatin1String("ShaderEffectSource");
                }
            }
            if (objPropTypesStack.size() > 1) {
                for (size_t idx = objPropTypesStack.size() - 1; idx-- > 0; ) {
                    if (objPropTypesStack[idx].count(nm) > 0) return false;
                }
            }
            auto it = idTypes.find(nm);
            if (it != idTypes.end()) {
                return it->second != QLatin1String("Component")
                    && it->second != QLatin1String("FileView");
            }
            return false;
        }
        if (auto *fm = cast<FieldMemberExpression *>(u)) {
            if (fm->name != QLatin1String("glassSrc")) return false;
            auto *baseId = cast<IdentifierExpression *>(unwrapExpr(fm->base));
            if (!baseId || isShadowedLocalVar(baseId->name.toString())) return false;
            auto pt = propTypes.find(QStringLiteral("glassSrc"));
            if (pt != propTypes.end() && pt->second != QLatin1String("Item") && pt->second != QLatin1String("ShaderEffectSource"))
                return false;
            return true;
        }
        return false;
    }

    bool isShadowedName(const QString &nm) const {
        if (isShadowedLocalVar(nm)) return true;
        if (nm == QLatin1String("FileUrl") && fileUrlMethodShadowed) return true;
        if (propDecls.count(nm) > 0) return true;
        for (auto sit = objPropTypesStack.rbegin(); sit != objPropTypesStack.rend(); ++sit) {
            if (sit->count(nm) > 0) return true;
        }
        return false;
    }

    bool isQuickshellEnvCall(ExpressionNode *e, const QString &varName) const {
        auto *ce = cast<CallExpression *>(unwrapExpr(e));
        if (!ce) return false;
        auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base));
        auto *baseId = fm ? cast<IdentifierExpression *>(unwrapExpr(fm->base)) : nullptr;
        if (!baseId || baseId->name != QLatin1String("Quickshell") || fm->name != QLatin1String("env"))
            return false;
        if (isShadowedName(QStringLiteral("Quickshell"))) return false;
        if (!ce->arguments || ce->arguments->next) return false;
        auto *sl = cast<StringLiteral *>(unwrapExpr(ce->arguments->expression));
        return sl && sl->value == varName;
    }

    bool isSafeLiteralFontPath(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (curType != QLatin1String("FontLoader") || lastProp != QLatin1String("source"))
            return false;
        auto *ce = cast<CallExpression *>(unwrapExpr(rhs));
        if (!ce || !ce->arguments || ce->arguments->next) return false;
        auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base));
        auto *baseId = fm ? cast<IdentifierExpression *>(unwrapExpr(fm->base)) : nullptr;
        if (!baseId || baseId->name != QLatin1String("FileUrl") || fm->name != QLatin1String("fromPath"))
            return false;
        if (!fileUrlImported || fileUrlMethodShadowed) return false;
        if (isShadowedName(QStringLiteral("FileUrl"))) return false;
        auto *be = cast<BinaryExpression *>(unwrapExpr(ce->arguments->expression));
        if (!be || be->op != QSOperator::Add) return false;
        if (!isSafeConfigBase(be->left)) return false;
        QString lit;
        if (!evalPureStringLiteral(be->right, lit)) return false;
        if (!lit.startsWith(QLatin1String("/.local/share/fonts/"))) return false;
        if (lit.contains(QLatin1Char('\\')) || lit.contains(QLatin1Char(':')) || lit.contains(QChar('\0'))) return false;
        if (lit.contains(QLatin1Char('?')) || lit.contains(QLatin1Char('#'))) return false;
        if (lit.split(QLatin1Char('/')).contains(QLatin1String(".."))) return false;
        QString low = lit.toLower();
        return low.endsWith(QLatin1String(".ttf")) || low.endsWith(QLatin1String(".otf"));
    }

    bool isSafeRuntimeSocketPath(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (curType != QLatin1String("Socket") || lastProp != QLatin1String("path"))
            return false;
        ExpressionNode *u = unwrapExpr(rhs);
        if (auto *cond = cast<ConditionalExpression *>(u)) {
            if (!isQuickshellEnvCall(cond->expression, QStringLiteral("XDG_RUNTIME_DIR")))
                return false;
            QString koLit;
            if (!evalPureStringLiteral(cond->ko, koLit) || !koLit.isEmpty())
                return false;
            u = unwrapExpr(cond->ok);
        }
        auto *be = cast<BinaryExpression *>(u);
        if (!be || be->op != QSOperator::Add) return false;
        if (!isQuickshellEnvCall(be->left, QStringLiteral("XDG_RUNTIME_DIR"))) return false;
        QString lit;
        if (!evalPureStringLiteral(be->right, lit)) return false;
        static const QRegularExpression sockRe(QStringLiteral("^/[A-Za-z0-9._/-]+\\.sock$"));
        if (!sockRe.match(lit).hasMatch() || lit.startsWith(QLatin1String("//"))) return false;
        if (lit.split(QLatin1Char('/')).contains(QLatin1String(".."))) return false;
        return !hasQmlAssetSuffix(lit);
    }

    bool isQuickshellHomePlusExactLiteral(ExpressionNode *e, const QString &expectedLit) const {
        auto *be = cast<BinaryExpression *>(unwrapExpr(e));
        if (!be || be->op != QSOperator::Add) return false;
        if (!isQuickshellEnvCall(be->left, QStringLiteral("HOME"))) return false;
        QString lit;
        if (!evalPureStringLiteral(be->right, lit)) return false;
        return lit == expectedLit;
    }

    bool isSafeConfigBase(ExpressionNode *e) const {
        e = unwrapExpr(e);
        if (auto *id = cast<IdentifierExpression *>(e)) {
            return id->name == QLatin1String("HOME")
                && !isShadowedLocalVar(QStringLiteral("HOME"))
                && !propDecls.count(QStringLiteral("HOME"));
        }
        if (auto *fm = cast<FieldMemberExpression *>(e)) {
            auto *baseId = cast<IdentifierExpression *>(unwrapExpr(fm->base));
            if (!baseId || baseId->name != QLatin1String("root") || isShadowedName(QStringLiteral("root")))
                return false;
            const QString mn = fm->name.toString();
            return mn == QLatin1String("home")
                || mn == QLatin1String("configDir")
                || mn == QLatin1String("dockConfigDir")
                || mn == QLatin1String("settingsDir")
                || mn == QLatin1String("cfgDir");
        }
        if (auto *be = cast<BinaryExpression *>(e); be && be->op == QSOperator::Or) {
            // Exact XDG state fallback: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state"))
            if (!isQuickshellEnvCall(be->left, QStringLiteral("XDG_STATE_HOME"))) return false;
            return isQuickshellHomePlusExactLiteral(be->right, QStringLiteral("/.local/state"));
        }
        if (auto *ce = cast<CallExpression *>(e)) {
            auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base));
            auto *baseId = fm ? cast<IdentifierExpression *>(unwrapExpr(fm->base)) : nullptr;
            if (!baseId || baseId->name != QLatin1String("Quickshell") || fm->name != QLatin1String("env"))
                return false;
            if (isShadowedLocalVar(QStringLiteral("Quickshell"))) return false;
            if (!ce->arguments || ce->arguments->next) return false;
            auto *sl = cast<StringLiteral *>(unwrapExpr(ce->arguments->expression));
            return sl && sl->value == QLatin1String("HOME");
        }
        return false;
    }

    bool isSafeLiteralConfigPath(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (curType != QLatin1String("FileView") || lastProp != QLatin1String("path"))
            return false;
        auto *be = cast<BinaryExpression *>(unwrapExpr(rhs));
        if (!be || be->op != QSOperator::Add)
            return false;
        if (!isSafeConfigBase(be->left))
            return false;
        QString lit;
        if (!evalPureStringLiteral(be->right, lit))
            return false;
        if (!lit.startsWith(QLatin1Char('/')) || lit.startsWith(QLatin1String("//")))
            return false;
        if (lit.contains(QLatin1Char('\\')) || lit.contains(QLatin1Char(':')) || lit.contains(QChar('\0')))
            return false;
        if (lit.contains(QLatin1Char('?')) || lit.contains(QLatin1Char('#')))
            return false;
        if (lit.split(QLatin1Char('/')).contains(QLatin1String("..")))
            return false;
        if (hasQmlAssetSuffix(lit))
            return false;
        return true;
    }

    bool isPureIdentifierMemberChain(ExpressionNode *e) const {
        e = unwrapExpr(e);
        if (cast<IdentifierExpression *>(e)) return true;
        if (auto *fm = cast<FieldMemberExpression *>(e))
            return isPureIdentifierMemberChain(fm->base);
        return false;
    }

    bool isUnshadowedFileUrlFromPathCall(ExpressionNode *e) const {
        if (!fileUrlImported || fileUrlMethodShadowed) return false;
        auto *ce = cast<CallExpression *>(unwrapExpr(e));
        if (!ce || !ce->arguments || ce->arguments->next) return false;
        auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base));
        auto *baseId = fm ? cast<IdentifierExpression *>(unwrapExpr(fm->base)) : nullptr;
        if (!baseId || baseId->name != QLatin1String("FileUrl") || fm->name != QLatin1String("fromPath")) return false;
        if (isShadowedName(QStringLiteral("FileUrl"))) return false;
        return idTypes.count(QStringLiteral("FileUrl")) == 0;
    }

    bool isSafeLocalFileUrlCall(ExpressionNode *e) const {
        if (!fileUrlImported || fileUrlMethodShadowed || !localFileUrlWrapperSafe || rootId.isEmpty())
            return false;
        if (isShadowedName(QStringLiteral("FileUrl")) || idTypes.count(QStringLiteral("FileUrl")) > 0)
            return false;
        auto *ce = cast<CallExpression *>(unwrapExpr(e));
        if (!ce || !ce->arguments || ce->arguments->next) return false;
        auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base));
        auto *baseId = fm ? cast<IdentifierExpression *>(unwrapExpr(fm->base)) : nullptr;
        if (!baseId || baseId->name != rootId || fm->name != QLatin1String("localFileUrl")) return false;
        return !isShadowedName(rootId);
    }

    bool isSafeFaceFromPathCall(ExpressionNode *e) const {
        if (!isUnshadowedFileUrlFromPathCall(e)) return false;
        auto *ce = cast<CallExpression *>(unwrapExpr(e));
        return isQuickshellHomePlusExactLiteral(ce->arguments->expression, QStringLiteral("/.face"));
    }

    bool isSafeLiteralHomeFaceSource(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (curType != QLatin1String("Image") || lastProp != QLatin1String("source")) return false;
        ExpressionNode *u = unwrapExpr(rhs);
        if (isSafeFaceFromPathCall(u)) return true;
        auto *be = cast<BinaryExpression *>(u);
        if (!be || be->op != QSOperator::Add) return false;
        auto *qbe = cast<BinaryExpression *>(unwrapExpr(be->left));
        if (!qbe || qbe->op != QSOperator::Add) return false;
        QString qlit;
        if (!evalPureStringLiteral(qbe->right, qlit) || qlit != QLatin1String("?")) return false;
        if (!isSafeFaceFromPathCall(qbe->left)) return false;
        return isPureIdentifierMemberChain(be->right);
    }

    bool isSafeMediaFileUrlSource(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (lastProp != QLatin1String("source")) return false;
        if (curType != QLatin1String("Image")
            && curType != QLatin1String("AnimatedImage")
            && curType != QLatin1String("MediaPlayer"))
            return false;
        ExpressionNode *u = unwrapExpr(rhs);
        if (auto *cond = cast<ConditionalExpression *>(u)) {
            QStringList okUrls, koUrls;
            std::vector<Node *> okQtIds, koQtIds;
            const bool okSafe = isUnshadowedFileUrlFromPathCall(cond->ok) || isSafeLocalFileUrlCall(cond->ok)
                || (isSafeLiteralResolvedUrlOrIconPath(cond->ok, okUrls, okQtIds) && okUrls.isEmpty());
            if (!okSafe) return false;
            QString ko;
            if (evalPureStringLiteral(unwrapExpr(cond->ko), ko)) return ko.isEmpty();
            return isSafeLiteralResolvedUrlOrIconPath(cond->ko, koUrls, koQtIds) && koUrls.isEmpty();
        }
        return isUnshadowedFileUrlFromPathCall(u) || isSafeLocalFileUrlCall(u);
    }

    bool isSafeSysfsBacklightPath(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (curType != QLatin1String("FileView") || lastProp != QLatin1String("path")) return false;
        auto *cond = cast<ConditionalExpression *>(unwrapExpr(rhs));
        if (!cond) return false;
        QString ko;
        if (!evalPureStringLiteral(cond->ko, ko) || !ko.isEmpty()) return false;
        auto *be = cast<BinaryExpression *>(unwrapExpr(cond->ok));
        if (!be || be->op != QSOperator::Add) return false;
        QString suffix;
        if (!evalPureStringLiteral(be->right, suffix)) return false;
        if (suffix != QLatin1String("/brightness") && suffix != QLatin1String("/max_brightness")) return false;
        auto *inner = cast<BinaryExpression *>(unwrapExpr(be->left));
        if (!inner || inner->op != QSOperator::Add) return false;
        QString prefix;
        if (!evalPureStringLiteral(inner->left, prefix) || prefix != QLatin1String("/sys/class/backlight/")) return false;
        ExpressionNode *chain = unwrapExpr(inner->right);
        if (!isPureIdentifierMemberChain(chain)) return false;
        while (auto *fm = cast<FieldMemberExpression *>(chain)) chain = unwrapExpr(fm->base);
        auto *baseId = cast<IdentifierExpression *>(chain);
        if (!baseId) return false;
        if (isShadowedName(baseId->name.toString())) return false;
        return true;
    }

    bool isSafeSysfsSensorPath(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (curType != QLatin1String("FileView") || lastProp != QLatin1String("path")) return false;
        ExpressionNode *u = unwrapExpr(rhs);
        if (auto *cond = cast<ConditionalExpression *>(u)) {
            QString ko;
            if (!evalPureStringLiteral(cond->ko, ko) || !ko.isEmpty()) return false;
            u = unwrapExpr(cond->ok);
        }
        std::vector<ExpressionNode *> work, parts;
        work.push_back(u);
        while (!work.empty()) {
            ExpressionNode *e = unwrapExpr(work.back());
            work.pop_back();
            if (auto *be = cast<BinaryExpression *>(e); be && be->op == QSOperator::Add) {
                work.push_back(be->right);
                work.push_back(be->left);
            } else {
                parts.push_back(e);
            }
        }
        QString prefix, suffix;
        ExpressionNode *chain = nullptr;
        if (parts.size() == 2) {
            if (!evalPureStringLiteral(parts[0], prefix)) return false;
            chain = parts[1];
        } else if (parts.size() == 3) {
            if (!evalPureStringLiteral(parts[0], prefix)) return false;
            if (!evalPureStringLiteral(parts[2], suffix)) return false;
            chain = parts[1];
        } else {
            return false;
        }
        if (!((prefix == QLatin1String("/sys/class/drm/") && suffix.isEmpty())
              || (prefix == QLatin1String("/sys/class/thermal/thermal_zone") && suffix == QLatin1String("/temp"))))
            return false;
        if (!isPureIdentifierMemberChain(chain)) return false;
        ExpressionNode *base = unwrapExpr(chain);
        while (auto *fm = cast<FieldMemberExpression *>(base)) base = unwrapExpr(fm->base);
        auto *baseId = cast<IdentifierExpression *>(base);
        if (!baseId) return false;
        const QString baseName = baseId->name.toString();
        if (baseName == QLatin1String("modelData")) {
            if (isShadowedLocalVar(baseName) || idTypes.count(baseName) > 0) return false;
            for (auto sit = objPropTypesStack.rbegin(); sit != objPropTypesStack.rend(); ++sit) {
                if (sit->count(baseName) > 0) return false;
            }
        } else if (isShadowedName(baseName)) {
            return false;
        }
        return true;
    }

    bool isRuntimeJsonNameChain(ExpressionNode *e) const {
        e = unwrapExpr(e);
        auto *nameFm = cast<FieldMemberExpression *>(e);
        if (!nameFm || nameFm->name != QLatin1String("name") || !isPureIdentifierMemberChain(e)) return false;
        ExpressionNode *base = e;
        while (auto *m = cast<FieldMemberExpression *>(base)) base = unwrapExpr(m->base);
        auto *id = cast<IdentifierExpression *>(base);
        return id && !isShadowedName(id->name.toString());
    }

    bool isSafeSanitizedRuntimeJsonPath(const QString &curType, const QString &lastProp, ExpressionNode *rhs) const {
        if (curType != QLatin1String("FileView") || lastProp != QLatin1String("path")) return false;
        std::vector<ExpressionNode *> work, parts;
        work.push_back(unwrapExpr(rhs));
        while (!work.empty()) {
            ExpressionNode *e = unwrapExpr(work.back());
            work.pop_back();
            if (auto *be = cast<BinaryExpression *>(e); be && be->op == QSOperator::Add) {
                work.push_back(be->right);
                work.push_back(be->left);
            } else {
                parts.push_back(e);
            }
        }
        if (parts.size() != 4) return false;
        auto *baseFm = cast<FieldMemberExpression *>(parts[0]);
        auto *baseId = baseFm ? cast<IdentifierExpression *>(unwrapExpr(baseFm->base)) : nullptr;
        if (!baseFm || !baseId || baseId->name != QLatin1String("root")
            || baseFm->name != QLatin1String("genieRuntime") || isShadowedName(QStringLiteral("root")))
            return false;
        QString prefix, suffix;
        if (!evalPureStringLiteral(parts[1], prefix) || prefix != QLatin1String("/macshell-dock-rects-")) return false;
        if (!evalPureStringLiteral(parts[3], suffix) || suffix != QLatin1String(".json")) return false;
        auto *ce = cast<CallExpression *>(parts[2]);
        if (!ce || !ce->arguments || !ce->arguments->next || ce->arguments->next->next) return false;
        auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base));
        if (!fm || fm->name != QLatin1String("replace")) return false;
        ExpressionNode *replaceBase = unwrapExpr(fm->base);
        bool coerced = false;
        if (auto *strCall = cast<CallExpression *>(replaceBase)) {
            auto *strId = cast<IdentifierExpression *>(unwrapExpr(strCall->base));
            if (strId && strId->name == QLatin1String("String") && !isShadowedName(QStringLiteral("String"))
                && !stringNameMethodShadowed && idTypes.count(QStringLiteral("String")) == 0
                && strCall->arguments && !strCall->arguments->next
                && isRuntimeJsonNameChain(strCall->arguments->expression))
                coerced = true;
        }
        if (!coerced) {
            if (auto *abe = cast<BinaryExpression *>(replaceBase); abe && abe->op == QSOperator::Add) {
                QString leftLit, rightLit;
                const bool leftEmpty = evalPureStringLiteral(abe->left, leftLit) && leftLit.isEmpty();
                const bool rightEmpty = evalPureStringLiteral(abe->right, rightLit) && rightLit.isEmpty();
                if ((leftEmpty && isRuntimeJsonNameChain(abe->right))
                    || (rightEmpty && isRuntimeJsonNameChain(abe->left)))
                    coerced = true;
            }
        }
        if (!coerced) return false;
        auto *re = cast<RegExpLiteral *>(unwrapExpr(ce->arguments->expression));
        if (!re || sliceSrc(src, ce->arguments->expression).trimmed() != QLatin1String("/[^a-zA-Z0-9_.-]/g"))
            return false;
        QString repl;
        if (!evalPureStringLiteral(ce->arguments->next->expression, repl) || repl != QLatin1String("_")) return false;
        return true;
    }

    static bool isSafeBareIconName(const QString &lit) {
        static const QRegularExpression iconRe(QStringLiteral("^[A-Za-z0-9][A-Za-z0-9._-]*$"));
        if (!iconRe.match(lit).hasMatch()) return false;
        if (lit.contains(QStringLiteral(".."))) return false;
        if (hasQmlAssetSuffix(lit)) return false;
        return true;
    }

    bool collectLiteralBranches(ExpressionNode *e, QStringList &out) const {
        e = unwrapExpr(e);
        if (!e) return false;
        QString lit;
        if (evalPureStringLiteral(e, lit)) {
            out.append(lit);
            return true;
        }
        if (auto *ce = cast<ConditionalExpression *>(e)) {
            return collectLiteralBranches(ce->ok, out) && collectLiteralBranches(ce->ko, out);
        }
        return false;
    }

    bool isSafeIconNameStringCall(ExpressionNode *e) const {
        auto *ce = cast<CallExpression *>(unwrapExpr(e));
        if (!ce || !ce->arguments || ce->arguments->next) return false;
        auto *id = cast<IdentifierExpression *>(unwrapExpr(ce->base));
        if (!id || id->name != QLatin1String("String") || isShadowedName(QStringLiteral("String"))) return false;
        if (stringNameMethodShadowed || idTypes.count(QStringLiteral("String")) > 0) return false;
        return isSafeSanitizedIconNamePart(ce->arguments->expression);
    }

    bool hasIconNameStringCoercion(ExpressionNode *e) const {
        e = unwrapExpr(e);
        if (!e) return false;
        QString lit;
        if (evalPureStringLiteral(e, lit)) return true;
        if (isSafeIconNameStringCall(e)) return true;
        if (auto *be = cast<BinaryExpression *>(e); be && be->op == QSOperator::Add)
            return isSafeSanitizedIconNamePart(e)
                && (hasIconNameStringCoercion(be->left) || hasIconNameStringCoercion(be->right));
        if (auto *be = cast<BinaryExpression *>(e); be && be->op == QSOperator::Or)
            return isSafeSanitizedIconNamePart(e)
                && hasIconNameStringCoercion(be->left) && hasIconNameStringCoercion(be->right);
        return false;
    }

    bool isSafeSanitizedIconNamePart(ExpressionNode *e) const {
        e = unwrapExpr(e);
        if (!e) return false;
        QString lit;
        if (evalPureStringLiteral(e, lit)) {
            static const QRegularExpression partRe(QStringLiteral("^[A-Za-z0-9_-]*$"));
            return partRe.match(lit).hasMatch();
        }
        if (auto *be = cast<BinaryExpression *>(e); be && be->op == QSOperator::Add)
            return isSafeSanitizedIconNamePart(be->left) && isSafeSanitizedIconNamePart(be->right);
        if (auto *be = cast<BinaryExpression *>(e); be && be->op == QSOperator::Or)
            return isSafeSanitizedIconNamePart(be->left) && isSafeSanitizedIconNamePart(be->right);
        if (auto *ce = cast<CallExpression *>(e)) {
            auto *id = cast<IdentifierExpression *>(unwrapExpr(ce->base));
            if (id && id->name == QLatin1String("String") && !isShadowedName(QStringLiteral("String"))
                && !stringNameMethodShadowed && idTypes.count(QStringLiteral("String")) == 0)
                return isSafeIconNameStringCall(e);
            return false;
        }
        if (!isPureIdentifierMemberChain(e)) return false;
        ExpressionNode *base = e;
        while (auto *fm = cast<FieldMemberExpression *>(base)) base = unwrapExpr(fm->base);
        auto *id = cast<IdentifierExpression *>(base);
        return id && !isShadowedName(id->name.toString());
    }

    bool isSafeSanitizedIconNameExpr(ExpressionNode *e) const {
        auto *ce = cast<CallExpression *>(unwrapExpr(e));
        if (!ce || !ce->arguments || !ce->arguments->next || ce->arguments->next->next) return false;
        auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base));
        if (!fm || fm->name != QLatin1String("replace")) return false;
        if (!isSafeSanitizedIconNamePart(fm->base)) return false;
        if (!hasIconNameStringCoercion(fm->base)) return false;
        if (!cast<RegExpLiteral *>(unwrapExpr(ce->arguments->expression))) return false;
        if (sliceSrc(src, ce->arguments->expression).trimmed() != QLatin1String("/[^A-Za-z0-9_-]/g")) return false;
        QString repl;
        if (!evalPureStringLiteral(ce->arguments->next->expression, repl) || repl != QLatin1String("_")) return false;
        return true;
    }

    bool isSafeLiteralResolvedUrlOrIconPath(ExpressionNode *rhs, QStringList &outUrls, std::vector<Node *> &outQtIds) const {
        ExpressionNode *u = unwrapExpr(rhs);
        if (!u) return false;
        if (auto *cond = cast<ConditionalExpression *>(u)) {
            return isSafeLiteralResolvedUrlOrIconPath(cond->ok, outUrls, outQtIds)
                && isSafeLiteralResolvedUrlOrIconPath(cond->ko, outUrls, outQtIds);
        }
        auto *ce = cast<CallExpression *>(u);
        if (!ce) return false;
        auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base));
        auto *baseId = fm ? cast<IdentifierExpression *>(unwrapExpr(fm->base)) : nullptr;
        if (!baseId) return false;
        if (baseId->name == QLatin1String("Qt") && fm->name == QLatin1String("resolvedUrl")) {
            if (!ce->arguments || ce->arguments->next) return false;
            if (!collectLiteralBranches(ce->arguments->expression, outUrls)) return false;
            outQtIds.push_back(baseId);
            return true;
        }
        if (baseId->name == QLatin1String("Quickshell") && fm->name == QLatin1String("iconPath")) {
            if (isShadowedName(QStringLiteral("Quickshell"))) return false;
            if (!ce->arguments) return false;
            QString nameLit;
            if (!evalPureStringLiteral(ce->arguments->expression, nameLit)) {
                if (!isSafeSanitizedIconNameExpr(ce->arguments->expression)) return false;
            } else if (!isSafeBareIconName(nameLit)) {
                return false;
            }
            if (ce->arguments->next) {
                if (ce->arguments->next->next) return false;
                ExpressionNode *arg1 = unwrapExpr(ce->arguments->next->expression);
                if (!cast<TrueLiteral *>(arg1) && !cast<FalseLiteral *>(arg1)) {
                    QString fbLit;
                    if (!evalPureStringLiteral(arg1, fbLit) || !isSafeBareIconName(fbLit))
                        return false;
                }
            }
            return true;
        }
        return false;
    }

    bool isShadowedLocalVar(const QString &varName) const {
        for (auto it = scopeStack.rbegin(); it != scopeStack.rend(); ++it) {
            if (it->localVars.count(varName) > 0) return true;
        }
        return false;
    }

    bool isUrlSinkProp(const QString &prop) const {
        if (urlSinkProps && urlSinkProps->count(prop) > 0) return true;
        if (nestedUrlProps && nestedUrlProps->count(prop) > 0) return true;
        return false;
    }

    bool isLocalComponentId(ExpressionNode *e) const {
        if (auto *id = cast<IdentifierExpression *>(unwrapExpr(e))) {
            auto it = idTypes.find(id->name.toString());
            return it != idTypes.end() && it->second == QLatin1String("Component");
        }
        return false;
    }

    // Resolve QML target type(s) of an assignment LHS base (R10 #4)
    QString resolveTargetType(ExpressionNode *lhsBase) const {
        IdentCollector ic;
        Node::accept(lhsBase, &ic);
        std::set<QString> types;
        for (const QString &nm : ic.names) {
            auto it = idTypes.find(nm);
            if (it != idTypes.end()) {
                types.insert(it->second);
            } else if (!scopeStack.empty()) {
                auto rit = scopeStack.back().localVarInitRefs.find(nm);
                if (rit != scopeStack.back().localVarInitRefs.end()) {
                    for (const QString &ref : rit->second) {
                        auto it2 = idTypes.find(ref);
                        if (it2 != idTypes.end()) types.insert(it2->second);
                    }
                }
            }
        }
        if (types.empty()) return QStringLiteral("js");
        QStringList out;
        for (const QString &t : types) out.append(t);
        return out.join(QLatin1Char('|'));
    }

    // Hash same-file QML property declarations feeding RHS (R10 #4: e.g. coverUrl binding)
    QString resolveRhsDepsHash(ExpressionNode *rhs) const {
        if (!rhs) return QStringLiteral("none");
        IdentCollector ic;
        Node::accept(rhs, &ic);
        // Transitive closure: coverUrl -> its own deps -> ... (identifier tokens of each declaration source)
        static const QRegularExpression identRe(QStringLiteral("[A-Za-z_$][A-Za-z0-9_$]*"));
        std::set<QString> seen;
        std::vector<QString> work(ic.names.begin(), ic.names.end());
        QStringList decls;
        while (!work.empty()) {
            QString nm = work.back();
            work.pop_back();
            if (!seen.insert(nm).second) continue;
            auto it = propDecls.find(nm);
            if (it == propDecls.end()) continue;
            decls.append(nm + QLatin1Char('=') + it->second);
            for (auto m = identRe.globalMatch(it->second); m.hasNext();)
                work.push_back(m.next().captured(0));
        }
        if (decls.isEmpty()) return QStringLiteral("none");
        decls.sort();
        return sha256Hex(decls.join(QLatin1Char('\n')));
    }

    QString allowKey(
        const QString &objType,
        const QString &kind,
        const QString &prop,
        const QString &exprNorm,
        const QString &targetType,
        const QString &rhsDepsSha
    ) const {
        return relPath + QLatin1Char('\t') + objType + QLatin1Char('\t') + currentScope()
            + QLatin1Char('\t') + currentScopeSha() + QLatin1Char('\t') + targetType
            + QLatin1Char('\t') + kind + QLatin1Char('\t') + prop
            + QLatin1Char('\t') + sha256Hex(exprNorm) + QLatin1Char('\t') + rhsDepsSha;
    }

    bool checkOrDumpAllowlist(
        const QString &objType,
        const QString &kind,
        const QString &prop,
        const QString &exprNorm,
        const QString &targetType = QStringLiteral("none"),
        const QString &rhsDepsSha = QStringLiteral("none")
    ) {
        QString key = allowKey(objType, kind, prop, exprNorm, targetType, rhsDepsSha);
        if (dumpAllowlist) {
            std::printf("ALLOW_CAND\t%s\t%s\n", key.toUtf8().constData(), exprNorm.left(120).toUtf8().constData());
            return true;
        }
        if (allowlist && allowlist->count(key) > 0) {
            std::printf("ALLOW_HIT\t%s\n", key.toUtf8().constData());
            return true;
        }
        return false;
    }

    void addViolation(Node *n, const QString &msg) {
        quint32 line = n ? n->firstSourceLocation().startLine : 0;
        violations.push_back(QStringLiteral("%1:%2: %3").arg(relPath).arg(line).arg(msg));
    }

    void checkPureLiteralSink(Node *n, ExpressionNode *expr, const QString &ctx, bool allowComponentId = false) {
        if (allowComponentId && isLocalComponentId(expr))
            return;
        QString lit;
        if (!evalPureStringLiteral(expr, lit)) {
            addViolation(n, ctx + QStringLiteral(": non-literal expression rejected (deny-by-default): ") + sliceSrc(src, expr));
            return;
        }
        QString err = checkUrlInModule(filePath, lit, cfgDir);
        if (!err.isEmpty())
            addViolation(n, ctx + QStringLiteral(": ") + err);
    }

    void inspectObjectLiteralProps(ExpressionNode *expr, const QString &ctx) {
        auto *op = cast<ObjectPattern *>(unwrapExpr(expr));
        if (!op) return;
        for (auto *pl = op->properties; pl; pl = pl->next) {
            PatternProperty *pp = pl->property;
            if (!pp || !pp->name) continue;
            if (cast<ComputedPropertyName *>(pp->name)) {
                addViolation(pp, ctx + QStringLiteral(": computed property key in component init object literal rejected (deny-by-default)"));
                continue;
            }
            QString key = pp->name->asString();
            // a dotted key ("img.source") sets that nested property, so its last segment is checked too
            if (isUrlSinkProp(key) || isUrlSinkProp(key.section(QLatin1Char('.'), -1))) {
                checkPureLiteralSink(pp, pp->initializer, ctx + QStringLiteral(" { ") + key + QStringLiteral(": ... }"), key == QLatin1String("initialItem"));
            }
        }
    }

    void inspectPropertyTargetObject(const QString &typeName, UiObjectInitializer *init) {
        if (!init) return;
        ExpressionNode *propExpr = nullptr;
        ExpressionNode *valExpr = nullptr;
        UiScriptBinding *valNode = nullptr;
        for (auto *m = init->members; m; m = m->next) {
            if (auto *sb = cast<UiScriptBinding *>(m->member)) {
                QString pn = qualifiedName(sb->qualifiedId);
                auto *es = cast<ExpressionStatement *>(sb->statement);
                if (pn == QLatin1String("property") && es) propExpr = es->expression;
                if (pn == QLatin1String("value") && es) { valExpr = es->expression; valNode = sb; }
            }
        }
        if (propExpr) {
            QString pLit;
            bool isPure = evalPureStringLiteral(propExpr, pLit);
            bool targetsSensitive = !isPure || isUrlSinkProp(pLit);
            if (targetsSensitive) {
                if (!valExpr)
                    addViolation(init, typeName + QStringLiteral(" targeting URL sink (or dynamic property) missing literal value"));
                else
                    checkPureLiteralSink(valNode, valExpr, typeName + QStringLiteral("(property)"), pLit == QLatin1String("initialItem"));
            }
        }
    }

    void inspectOnTargetObject(const QString &typeName, const QString &onProp, UiObjectInitializer *init) {
        if (!init) return;
        QString last = onProp.contains(QLatin1Char('.')) ? onProp.section(QLatin1Char('.'), -1) : onProp;
        if (!isUrlSinkProp(onProp) && !isUrlSinkProp(last)) return;
        ExpressionNode *valExpr = nullptr;
        UiScriptBinding *valNode = nullptr;
        for (auto *m = init->members; m; m = m->next) {
            if (auto *sb = cast<UiScriptBinding *>(m->member)) {
                if (qualifiedName(sb->qualifiedId) == QLatin1String("value")) {
                    if (auto *es = cast<ExpressionStatement *>(sb->statement)) {
                        valExpr = es->expression;
                        valNode = sb;
                    }
                }
            }
        }
        if (!valExpr)
            addViolation(init, typeName + QStringLiteral(" on ") + onProp + QStringLiteral(" missing pure literal value"));
        else
            checkPureLiteralSink(valNode, valExpr, typeName + QStringLiteral(" on ") + onProp, last == QLatin1String("initialItem"));
    }

    // One StackView.push/replace argument (R11 #2): regex/function/number/bool/null are neither URL, Component nor Item
    // for StackView.parseElements; a ternary is allowed when both branches are; strings stay literal-checked.
    void checkStackViewArg(Node *n, ExpressionNode *a, const QString &ctx) {
        ExpressionNode *u = unwrapExpr(a);
        if (cast<ObjectPattern *>(u)) {
            inspectObjectLiteralProps(a, ctx);
            return;
        }
        if (cast<RegExpLiteral *>(u) || cast<FunctionExpression *>(u) || cast<NumericLiteral *>(u)
            || cast<TrueLiteral *>(u) || cast<FalseLiteral *>(u) || cast<NullExpression *>(u))
            return;
        if (auto *ce = cast<ConditionalExpression *>(u)) {
            checkStackViewArg(n, ce->ok, ctx);
            checkStackViewArg(n, ce->ko, ctx);
            return;
        }
        auto *fm = cast<FieldMemberExpression *>(u);
        auto *fmBase = fm ? cast<IdentifierExpression *>(fm->base) : nullptr;
        if (fmBase && fmBase->name == QLatin1String("StackView") && !isShadowedLocalVar(QStringLiteral("StackView")))
            return;
        checkPureLiteralSink(n, a, ctx, true);
    }

    // Unified method-call enforcement used for BOTH `x.name(...)` AND `x["name"](...)` (R10 #1)!
    static bool isStringMethod(const QString &m) {
        static const std::set<QString> names = {
            QStringLiteral("toString"), QStringLiteral("toLowerCase"), QStringLiteral("toUpperCase"), QStringLiteral("trim"),
            QStringLiteral("replace"), QStringLiteral("replaceAll"), QStringLiteral("substring"), QStringLiteral("substr"),
            QStringLiteral("padStart"), QStringLiteral("padEnd"), QStringLiteral("join"), QStringLiteral("arg")};
        return names.count(m) > 0;
    }

    // `StackView.view` or `<x>.StackView.view` (attached property naming the enclosing StackView)
    bool isAttachedStackViewView(ExpressionNode *e) const {
        auto *fm = cast<FieldMemberExpression *>(unwrapExpr(e));
        if (!fm || fm->name != QLatin1String("view")) return false;
        ExpressionNode *b = unwrapExpr(fm->base);
        if (auto *bid = cast<IdentifierExpression *>(b))
            return bid->name == QLatin1String("StackView") && !isShadowedLocalVar(QStringLiteral("StackView"));
        if (auto *bfm = cast<FieldMemberExpression *>(b))
            return bfm->name == QLatin1String("StackView");
        return false;
    }

    static bool isNavMember(const QString &m) {
        return m == QLatin1String("parent") || m == QLatin1String("children")
            || m == QLatin1String("visibleChildren") || m == QLatin1String("contentChildren")
            || m == QLatin1String("itemAt") || m == QLatin1String("childAt");
    }

    // R12: the StackView sink is bound to the receiver, not the file. A value can be a StackView if it is a StackView id
    // (or, as receiver, any QML id called directly), the attached `StackView.view`, a file property that can hold a
    // StackView, a chain through parent/children/itemAt, `this`, or a local var with such a source (init or rebind).
    // As a receiver (`asRecv`), untyped `property var`/Item values and any other non-local root (unknown/context names
    // like model, globals) count too; as a local's source only StackView-typed properties do.
    // Parameters, plain local arrays/strings, other file properties and plain member chains off ids are no sinks.
    bool mayBeStackView(ExpressionNode *expr, bool asRecv, int depth = 0) const {
        ExpressionNode *e = unwrapExpr(expr);
        if (!e || depth > 8) return false;
        if (auto *ce = cast<ConditionalExpression *>(e))
            return mayBeStackView(ce->ok, asRecv, depth + 1) || mayBeStackView(ce->ko, asRecv, depth + 1);
        if (auto *be = cast<BinaryExpression *>(e); be && (be->op == QSOperator::And || be->op == QSOperator::Or || be->op == QSOperator::Coalesce))
            return mayBeStackView(be->left, asRecv, depth + 1) || mayBeStackView(be->right, asRecv, depth + 1);
        bool chained = false;
        for (;;) {
            if (isAttachedStackViewView(e)) return true;
            if (auto *fm = cast<FieldMemberExpression *>(e)) {
                if (isNavMember(fm->name.toString())) return true;
                e = unwrapExpr(fm->base); chained = true; continue;
            }
            if (auto *am = cast<ArrayMemberExpression *>(e)) { e = unwrapExpr(am->base); chained = true; continue; }
            if (auto *ce = cast<CallExpression *>(e)) {
                ExpressionNode *callee = unwrapExpr(ce->base);
                // a string value is never a StackView: String(x), x.toString(), x.replace(...), ...
                if (auto *cid = cast<IdentifierExpression *>(callee); cid && cid->name == QLatin1String("String")) return false;
                if (auto *cfm = cast<FieldMemberExpression *>(callee); cfm && isStringMethod(cfm->name.toString())) return false;
                e = callee; chained = true; continue;
            }
            break;
        }
        if (cast<ThisExpression *>(e)) return true;
        auto *id = cast<IdentifierExpression *>(e);
        if (!id) return false;
        const QString n = id->name.toString();
        for (auto it = scopeStack.rbegin(); it != scopeStack.rend(); ++it) {
            if (!it->localVars.count(n)) continue;
            auto src = it->localVarSources.find(n);
            if (src != it->localVarSources.end())
                for (ExpressionNode *v : src->second)
                    if (mayBeStackView(v, false, depth + 1)) return true;
            return false;
        }
        if (jsTopLevelVars.count(n)) return false;
        auto it = idTypes.find(n);
        if (it != idTypes.end()) return it->second == QLatin1String("StackView") || (asRecv && !chained);
        if (propDecls.count(n)) {
            auto sp = stackViewProps.find(n);
            return sp != stackViewProps.end() && (asRecv || sp->second);
        }
        return asRecv || n == QLatin1String("parent");
    }

    // The receiver is the id of the innermost enclosing QML object, and that object is a Loader: its own id resolves in
    // its own context ahead of any scope-object property, so a same-named property, an id in another component or a
    // non-Loader object cannot stand in for it (a Loader subclass overriding setSource is a reserved declaration).
    // The call is `.setSource` (no bracket), 1-2 args, the first `Qt.resolvedUrl(<pure string literal>)` with `Qt`
    // undeclared in the file, the optional second an object literal with plain identifier keys and no nested literal.
    bool isLiteralLoaderSetSource(IdentifierExpression *recvId, Node *baseFieldNode, const std::vector<ExpressionNode *> &args) {
        if (!recvId || !cast<FieldMemberExpression *>(baseFieldNode) || objIdStack.empty())
            return false;
        const QString recv = recvId->name.toString();
        if (objIdStack.back() != recv || currentType() != QLatin1String("Loader") || isShadowedName(recv)
            || reservedDeclared)
            return false;
        if (args.empty() || args.size() > 2)
            return false;
        auto *uc = cast<CallExpression *>(unwrapExpr(args[0]));
        auto *ufm = uc ? cast<FieldMemberExpression *>(unwrapExpr(uc->base)) : nullptr;
        auto *uq = ufm ? cast<IdentifierExpression *>(unwrapExpr(ufm->base)) : nullptr;
        if (!uq || uq->name != QLatin1String("Qt") || ufm->name != QLatin1String("resolvedUrl")
            || !uc->arguments || uc->arguments->next)
            return false;
        QString lit;
        if (!evalPureStringLiteral(uc->arguments->expression, lit))
            return false;
        if (args.size() == 2) {
            auto *op = cast<ObjectPattern *>(unwrapExpr(args[1]));
            if (!op)
                return false;
            for (auto *pl = op->properties; pl; pl = pl->next) {
                PatternProperty *pp = pl->property;
                if (!pp || !cast<IdentifierPropertyName *>(pp->name) || pp->type != PatternElement::Literal)
                    return false;
                AggregateLiteralFinder agg;
                Node::accept(pp->initializer, &agg);
                if (agg.found)
                    return false;
            }
        }
        return true;
    }

    void checkNamedMethodCall(CallExpression *node, ExpressionNode *recvExpr, Node *baseFieldNode, const QString &mname, const std::vector<ExpressionNode *> &args) {
        ExpressionNode *arg0 = args.empty() ? nullptr : args[0];
        auto *recvId = cast<IdentifierExpression *>(unwrapExpr(recvExpr));

        if (recvId && recvId->name == QLatin1String("Qt") && mname == QLatin1String("resolvedUrl")) {
            QString lit;
            QString argNorm = sliceSrc(src, arg0);
            QStringList branchUrls;
            if (evalPureStringLiteral(arg0, lit)) {
                allowedQtIdentifiers.insert(recvId);
                QString err = checkUrlInModule(filePath, lit, cfgDir);
                if (!err.isEmpty())
                    addViolation(node, QStringLiteral("Qt.resolvedUrl(): ") + err);
            } else if (collectLiteralBranches(arg0, branchUrls)) {
                allowedQtIdentifiers.insert(recvId);
                for (const QString &u : branchUrls) {
                    QString err = checkUrlInModule(filePath, u, cfgDir);
                    if (!err.isEmpty())
                        addViolation(node, QStringLiteral("Qt.resolvedUrl(): ") + err);
                }
            } else if (checkOrDumpAllowlist(currentType(), QStringLiteral("RESOLVED_URL"), QStringLiteral("Qt.resolvedUrl"), argNorm, QStringLiteral("Qt"), resolveRhsDepsHash(arg0))) {
                allowedQtIdentifiers.insert(recvId);
            } else {
                allowedQtIdentifiers.insert(recvId);
                addViolation(node, QStringLiteral("Qt.resolvedUrl(): non-literal argument rejected (deny-by-default): ") + argNorm);
            }
            return;
        }

        if (recvId && recvId->name == QLatin1String("Object") && mname == QLatin1String("assign")) {
            auto *ol = arg0 ? cast<ObjectPattern *>(unwrapExpr(arg0)) : nullptr;
            bool isEmptyObj = (ol && !ol->properties) && !isShadowedLocalVar(QStringLiteral("Object"));
            if (isEmptyObj) {
                allowedObjectAssignFields.insert(baseFieldNode);
                for (size_t k = 1; k < args.size(); ++k) {
                    if (cast<ObjectPattern *>(unwrapExpr(args[k])))
                        inspectObjectLiteralProps(args[k], QStringLiteral("Object.assign()"));
                }
            }
            return;
        }

        // The one accepted setSource shape: `<Loader id>.setSource(Qt.resolvedUrl("<in-config literal>")[, { ... }])`,
        // with the same URL check as `source: Qt.resolvedUrl(...)` and named-key-only initial properties.
        if (mname == QLatin1String("setSource") && isLiteralLoaderSetSource(recvId, baseFieldNode, args)) {
            QString lit;
            evalPureStringLiteral(cast<CallExpression *>(unwrapExpr(arg0))->arguments->expression, lit);
            QString err = checkUrlInModule(filePath, lit, cfgDir);
            if (!err.isEmpty())
                addViolation(node, QStringLiteral("setSource(): ") + err);
            if (args.size() == 2)
                inspectObjectLiteralProps(args[1], QStringLiteral("setSource()"));
            allowedSetSourceFields.insert(baseFieldNode);
            return;
        }

        if (mname == QLatin1String("setSource") || mname == QLatin1String("incubateObject")) {
            addViolation(node, mname + QStringLiteral("() rejected (deny-by-default): ") + sliceSrc(src, node));
            return;
        }

        if (mname == QLatin1String("createObject")) {
            bool recvIsLocalComp = recvId && idTypes.count(recvId->name.toString()) && idTypes[recvId->name.toString()] == QLatin1String("Component");
            if (!recvIsLocalComp) {
                addViolation(node, QStringLiteral("createObject() on non-local Component receiver rejected (deny-by-default): ") + sliceSrc(src, node));
            }
            if (args.size() >= 2) {
                if (cast<ObjectPattern *>(unwrapExpr(args[1]))) {
                    inspectObjectLiteralProps(args[1], QStringLiteral("createObject()"));
                } else {
                    addViolation(node, QStringLiteral("createObject() non-literal initial-properties argument rejected (deny-by-default): ") + sliceSrc(src, args[1]));
                }
            }
            return;
        }

        if (mname == QLatin1String("pushItem") || mname == QLatin1String("pushItems")
            || mname == QLatin1String("replaceCurrentItem") || mname == QLatin1String("loadUrl")
            || mname == QLatin1String("openUrlExternally") || mname == QLatin1String("loadImage")
            || mname == QLatin1String("loadResource") || mname == QLatin1String("setDelegate")
            || mname == QLatin1String("setNoiseSource")) {
            if (recvId && idTypes.count(recvId->name.toString()) && idTypes[recvId->name.toString()] == QLatin1String("StackView"))
                allowedStackViewIdentifiers.insert(recvId);
            checkPureLiteralSink(node, arg0, mname + QStringLiteral("()"), true);
            for (size_t k = 1; k < args.size(); ++k) {
                if (cast<ObjectPattern *>(unwrapExpr(args[k])))
                    inspectObjectLiteralProps(args[k], mname + QStringLiteral("()"));
            }
            return;
        }

        if (mname == QLatin1String("push") || mname == QLatin1String("replace")) {
            bool isStackViewRecv = recvId && idTypes.count(recvId->name.toString())
                && idTypes[recvId->name.toString()] == QLatin1String("StackView")
                && !isShadowedLocalVar(recvId->name.toString());
            // R12: no file mode; every argument of a call on a StackView-capable receiver is checked (StackView.parseElements
            // skips invalid args and loads later ones, R10 Info 9).
            if (isStackViewRecv || mayBeStackView(recvExpr, true)) {
                if (isStackViewRecv)
                    allowedStackViewIdentifiers.insert(recvId);
                if (isAttachedStackViewView(recvExpr))
                    allowedStackViewViewNodes.insert(unwrapExpr(recvExpr));
                const QString ctx = QStringLiteral("StackView.") + mname + QStringLiteral("()");
                if (!arg0)
                    addViolation(node, ctx + QStringLiteral(": missing item argument"));
                for (ExpressionNode *a : args)
                    checkStackViewArg(node, a, ctx);
            }
            return;
        }

        if (recvId && idTypes.count(recvId->name.toString()) && idTypes[recvId->name.toString()] == QLatin1String("StackView")) {
            if (mname == QLatin1String("pop") || mname == QLatin1String("clear"))
                allowedStackViewIdentifiers.insert(recvId);
        }
        if (isAttachedStackViewView(recvExpr) && (mname == QLatin1String("pop") || mname == QLatin1String("clear")))
            allowedStackViewViewNodes.insert(unwrapExpr(recvExpr));
    }

    void throwRecursionDepthError() override {}

    // R12: top-level `var`/`function` names of a .js file are file-local like QML properties
    bool visit(Program *node) override {
        struct TopLevelNames : Visitor {
            std::set<QString> *out;
            void throwRecursionDepthError() override {}
            bool visit(PatternElement *n) override { if (!n->bindingIdentifier.isEmpty()) out->insert(n->bindingIdentifier.toString()); return true; }
            bool visit(FunctionDeclaration *n) override { out->insert(n->name.toString()); return false; }
            bool visit(FunctionExpression *) override { return false; }
        } tl;
        tl.out = &jsTopLevelVars;
        Node::accept(node->statements, &tl);
        return true;
    }

    bool visit(FunctionDeclaration *node) override {
        scopeStack.push_back(analyzeScopeFrame(functionSig(node), src, node, node->body, node->formals, idTypes, propDecls));
        BlockLocalFrame bf;
        bf.isFuncDeclBarrier = true;
        blockLocalStack.push_back(std::move(bf));
        return true;
    }
    void endVisit(FunctionDeclaration *) override {
        if (!blockLocalStack.empty()) blockLocalStack.pop_back();
        if (!scopeStack.empty()) scopeStack.pop_back();
    }

    bool visit(FunctionExpression *node) override {
        scopeStack.push_back(analyzeScopeFrame(functionSig(node), src, node, node->body, node->formals, idTypes, propDecls));
        blockLocalStack.push_back(BlockLocalFrame{});
        return true;
    }
    void endVisit(FunctionExpression *) override {
        if (!blockLocalStack.empty()) blockLocalStack.pop_back();
        if (!scopeStack.empty()) scopeStack.pop_back();
    }

    bool visit(Block *) override {
        blockLocalStack.push_back(BlockLocalFrame{});
        return true;
    }
    void endVisit(Block *) override {
        if (!blockLocalStack.empty()) blockLocalStack.pop_back();
    }

    void endVisit(VariableStatement *node) override {
        if (scopeStack.empty() || blockLocalStack.empty()) return;
        const auto &bmap = scopeStack.back().blockPlainDeclMap;
        auto it = bmap.find(node);
        if (it != bmap.end()) {
            for (const QString &vn : it->second)
                blockLocalStack.back().vars.insert(vn);
        }
    }

    bool visit(UiImport *node) override {
        if (!node->fileName.isEmpty()) {
            QString err = checkUrlInModule(filePath, node->fileName.toString().trimmed(), cfgDir);
            if (!err.isEmpty())
                addViolation(node, QStringLiteral("import: ") + err);
        } else if (node->importUri) {
            QString uri = qualifiedName(node->importUri);
            for (const QString &part : uri.split(QLatin1Char('.'))) {
                if (part == otherName)
                    addViolation(node, QStringLiteral("imports forbidden module ") + uri);
            }
        }
        return true;
    }

    bool visit(UiPublicMember *node) override {
        // R11 #3: `property var x: { var out = []; ... }` gets the same plain-local scope frame as a script binding
        if (auto *blk = cast<Block *>(node->statement))
            scopeStack.push_back(analyzeScopeFrame(QStringLiteral("bind:") + node->name.toString(), src, node, blk->statements, nullptr, idTypes, propDecls));
        if (node->type == UiPublicMember::Property && node->memberType
            && qualifiedName(node->memberType) == QLatin1String("alias")) {
            QString target = sliceSrc(src, node->statement);
            if (target.endsWith(QLatin1Char(';'))) target.chop(1);
            target = target.trimmed();
            QString last = target.contains(QLatin1Char('.')) ? target.section(QLatin1Char('.'), -1) : target;
            if (isUrlSinkProp(target) || isUrlSinkProp(last)) {
                addViolation(node, QStringLiteral("property alias to URL sink property '") + target + QStringLiteral("' rejected (deny-by-default)"));
            }
        }
        return true;
    }
    void endVisit(UiPublicMember *node) override {
        if (cast<Block *>(node->statement) && !scopeStack.empty()) scopeStack.pop_back();
    }

    bool visit(UiObjectDefinition *node) override {
        QString shortName = shortTypeName(qualifiedName(node->qualifiedTypeNameId));
        QString resolved = localRoots ? resolveType(*localRoots, shortName) : shortName;
        typeStack.push_back(resolved);
        objIdStack.push_back(objectIdOf(node->initializer));
        std::map<QString, QString> pmap;
        collectObjPropTypes(node->initializer, pmap);
        objPropTypesStack.push_back(std::move(pmap));
        if (resolved == QLatin1String("Binding") || resolved == QLatin1String("PropertyAction"))
            inspectPropertyTargetObject(resolved, node->initializer);
        return true;
    }
    void endVisit(UiObjectDefinition *) override {
        if (!objPropTypesStack.empty()) objPropTypesStack.pop_back();
        if (!typeStack.empty()) typeStack.pop_back();
        if (!objIdStack.empty()) objIdStack.pop_back();
    }

    bool visit(UiObjectBinding *node) override {
        QString shortName = shortTypeName(qualifiedName(node->qualifiedTypeNameId));
        QString resolved = localRoots ? resolveType(*localRoots, shortName) : shortName;
        typeStack.push_back(resolved);
        objIdStack.push_back(objectIdOf(node->initializer));
        std::map<QString, QString> pmap;
        collectObjPropTypes(node->initializer, pmap);
        objPropTypesStack.push_back(std::move(pmap));
        if (node->hasOnToken) {
            inspectOnTargetObject(resolved, qualifiedName(node->qualifiedId), node->initializer);
        } else if (resolved == QLatin1String("Binding") || resolved == QLatin1String("PropertyAction")) {
            inspectPropertyTargetObject(resolved, node->initializer);
        }
        return true;
    }
    void endVisit(UiObjectBinding *) override {
        if (!objPropTypesStack.empty()) objPropTypesStack.pop_back();
        if (!typeStack.empty()) typeStack.pop_back();
        if (!objIdStack.empty()) objIdStack.pop_back();
    }

    bool visit(UiScriptBinding *node) override {
        QString prop = qualifiedName(node->qualifiedId);
        StatementList *topStmts = nullptr;
        if (auto *blk = cast<Block *>(node->statement)) topStmts = blk->statements;
        scopeStack.push_back(analyzeScopeFrame(QStringLiteral("bind:") + prop, src, node, topStmts, nullptr, idTypes, propDecls));
        if (prop == QLatin1String("id")) {
            // R11 #1: the `id:` declaration itself is not a use of the StackView
            if (auto *es = cast<ExpressionStatement *>(node->statement))
                if (auto *idExpr = cast<IdentifierExpression *>(unwrapExpr(es->expression)))
                    allowedStackViewIdentifiers.insert(idExpr);
            return true;
        }

        QString last = prop.contains(QLatin1Char('.')) ? prop.section(QLatin1Char('.'), -1) : prop;
        if (!isUrlSinkProp(prop) && !isUrlSinkProp(last)) return true;

        QString curType = currentType();
        auto *es = cast<ExpressionStatement *>(node->statement);
        ExpressionNode *rhs = es ? es->expression : nullptr;
        if (last == QLatin1String("initialItem") && isLocalComponentId(rhs))
            return true;
        if (isSafeItemSourceRef(curType, last, rhs))
            return true;
        if (isSafeMediaFileUrlSource(curType, prop, rhs))
            return true;
        if (isSafeSysfsBacklightPath(curType, prop, rhs))
            return true;
        if (isSafeSysfsSensorPath(curType, prop, rhs))
            return true;
        if (isSafeSanitizedRuntimeJsonPath(curType, prop, rhs))
            return true;
        if (isSafeLiteralConfigPath(curType, last, rhs))
            return true;
        if (isSafeLiteralFontPath(curType, last, rhs))
            return true;
        if (isSafeRuntimeSocketPath(curType, last, rhs))
            return true;
        if (isSafeLiteralHomeFaceSource(curType, last, rhs))
            return true;
        if (isSafeNonUrlPathProperty(curType, last))
            return true;
        QStringList safeLitUrls;
        std::vector<Node *> safeQtIds;
        if (isSafeLiteralResolvedUrlOrIconPath(rhs, safeLitUrls, safeQtIds)) {
            for (Node *qid : safeQtIds)
                allowedQtIdentifiers.insert(qid);
            for (const QString &u : safeLitUrls) {
                QString err = checkUrlInModule(filePath, u, cfgDir);
                if (!err.isEmpty())
                    addViolation(node, prop + QStringLiteral(": ") + err);
            }
            return true;
        }
        QString lit;
        if (evalPureStringLiteral(rhs, lit)) {
            if (isSafeNonUrlPathLiteral(curType, last, lit))
                return true;
            QString err = checkUrlInModule(filePath, lit, cfgDir);
            if (!err.isEmpty())
                addViolation(node, prop + QStringLiteral(": ") + err);
            return true;
        }
        QString exprNorm = sliceSrc(src, node->statement);
        if (checkOrDumpAllowlist(curType, QStringLiteral("BIND"), prop, exprNorm, curType, resolveRhsDepsHash(rhs)))
            return true;
        addViolation(node, curType + QLatin1Char('.') + prop + QStringLiteral(": non-literal URL-sink binding rejected (deny-by-default): ") + exprNorm);
        return true;
    }
    void endVisit(UiScriptBinding *) override { if (!scopeStack.empty()) scopeStack.pop_back(); }

    bool visit(BinaryExpression *node) override {
        if (!isAssignmentOp(node->op)) return true;
        ExpressionNode *lhs = unwrapExpr(node->left);
        ExpressionNode *rhs = unwrapExpr(node->right);

        LhsTargetCollector col;
        Node::accept(lhs, &col);

        for (FieldMemberExpression *fm : col.fields) {
            QString prop = fm->name.toString();
            if (!isUrlSinkProp(prop)) continue;
            if (col.hasPattern || node->op != QSOperator::Assign) {
                addViolation(node, QStringLiteral("compound/destructuring assignment to URL sink '") + sliceSrc(src, fm) + QStringLiteral("' rejected (deny-by-default)"));
                continue;
            }
            if (prop == QLatin1String("initialItem") && isLocalComponentId(rhs))
                continue;
            QString lit;
            if (evalPureStringLiteral(rhs, lit)) {
                if (lit.isEmpty()) continue;
                QString err = checkUrlInModule(filePath, lit, cfgDir);
                if (!err.isEmpty())
                    addViolation(node, sliceSrc(src, fm) + QStringLiteral(" =: ") + err);
                continue;
            }
            QString lhsText = sliceSrc(src, fm);
            QString rhsNorm = sliceSrc(src, rhs);
            QString ttype = resolveTargetType(fm->base);
            QString depsSha = resolveRhsDepsHash(rhs);
            if (checkOrDumpAllowlist(currentType(), QStringLiteral("ASSIGN"), lhsText, rhsNorm, ttype, depsSha))
                continue;
            addViolation(node, lhsText + QStringLiteral(" =: non-literal assignment rejected (deny-by-default): ") + rhsNorm);
        }

        for (ArrayMemberExpression *am : col.arrays) {
            if (col.hasPattern || node->op != QSOperator::Assign) {
                addViolation(node, QStringLiteral("compound/destructuring computed member assignment rejected (deny-by-default): ") + sliceSrc(src, am));
                continue;
            }
            if (auto *ksl = cast<StringLiteral *>(unwrapExpr(am->expression))) {
                QString key = ksl->value.toString();
                if (isUrlSinkProp(key)) {
                    QString lit;
                    if (evalPureStringLiteral(rhs, lit)) {
                        if (lit.isEmpty()) continue;
                        QString err = checkUrlInModule(filePath, lit, cfgDir);
                        if (!err.isEmpty())
                            addViolation(node, sliceSrc(src, am) + QStringLiteral(" =: ") + err);
                        continue;
                    }
                    addViolation(node, sliceSrc(src, am) + QStringLiteral(" =: non-literal bracket assignment rejected (deny-by-default): ") + sliceSrc(src, rhs));
                }
                continue;
            }
            if (auto *baseId = cast<IdentifierExpression *>(unwrapExpr(am->base))) {
                if (isPlainLocalMap(baseId->name.toString()))
                    continue;
            }
            QString lhsText = sliceSrc(src, am);
            QString rhsNorm = sliceSrc(src, rhs);
            QString ttype = resolveTargetType(am->base);
            QString depsSha = resolveRhsDepsHash(rhs);
            if (checkOrDumpAllowlist(currentType(), QStringLiteral("COMP_ASSIGN"), lhsText, rhsNorm, ttype, depsSha))
                continue;
            addViolation(node, QStringLiteral("computed member assignment rejected (deny-by-default): ") + lhsText + QStringLiteral(" = ") + rhsNorm);
        }
        return true;
    }

    bool visit(CallExpression *node) override {
        ExpressionNode *base = unwrapExpr(node->base);
        std::vector<ExpressionNode *> args;
        for (auto *a = node->arguments; a; a = a->next)
            args.push_back(a->expression);

        if (auto *fm = cast<FieldMemberExpression *>(base)) {
            checkNamedMethodCall(node, fm->base, fm, fm->name.toString(), args);
            return true;
        }
        // R12: unqualified `push(u)` / `replace(u)` inside a StackView object resolves to the StackView's own method
        if (auto *bid = cast<IdentifierExpression *>(base)) {
            const QString fn = bid->name.toString();
            if ((fn == QLatin1String("push") || fn == QLatin1String("replace")) && !isShadowedLocalVar(fn)
                && std::find(typeStack.begin(), typeStack.end(), QStringLiteral("StackView")) != typeStack.end()) {
                const QString ctx = QStringLiteral("StackView.") + fn + QStringLiteral("()");
                if (args.empty())
                    addViolation(node, ctx + QStringLiteral(": missing item argument"));
                for (ExpressionNode *x : args)
                    checkStackViewArg(node, x, ctx);
            }
            return true;
        }
        // R10 #1: ANY call with ArrayMemberExpression base `x[expr](...)`
        if (auto *am = cast<ArrayMemberExpression *>(base)) {
            if (auto *ksl = cast<StringLiteral *>(unwrapExpr(am->expression))) {
                checkNamedMethodCall(node, am->base, am, ksl->value.toString(), args);
            } else {
                QString baseText = sliceSrc(src, am);
                QString callNorm = sliceSrc(src, node);
                QString ttype = resolveTargetType(am->base);
                if (!checkOrDumpAllowlist(currentType(), QStringLiteral("COMP_CALL"), baseText, callNorm, ttype, QStringLiteral("none"))) {
                    addViolation(node, QStringLiteral("computed method call rejected (deny-by-default): ") + callNorm);
                }
            }
            return true;
        }
        return true;
    }

    static bool isStackViewSafeMember(const QString &m) {
        return m == QLatin1String("depth") || m == QLatin1String("currentItem")
            || m == QLatin1String("busy") || m == QLatin1String("empty")
            || m == QLatin1String("anchors") || m == QLatin1String("visible")
            || m == QLatin1String("width") || m == QLatin1String("height");
    }

    bool visit(FieldMemberExpression *node) override {
        QString mname = node->name.toString();
        if (isAttachedStackViewView(node->base) && isStackViewSafeMember(mname))
            allowedStackViewViewNodes.insert(unwrapExpr(node->base));
        // R12: `StackView.view` as a value (alias, argument, return) escapes the receiver-bound check
        if (isAttachedStackViewView(node) && !allowedStackViewViewNodes.count(node))
            addViolation(node, QStringLiteral("aliased/non-allowlisted use of StackView.view rejected (deny-by-default): ") + sliceSrc(src, node));
        if (auto *id = cast<IdentifierExpression *>(unwrapExpr(node->base))) {
            if (id->name == QLatin1String("Qt")) {
                if (isQtSafeMember(mname)) {
                    allowedQtIdentifiers.insert(id);
                } else if (!allowedQtIdentifiers.count(id)) {
                    allowedQtIdentifiers.insert(id);
                    addViolation(node, QStringLiteral("Qt.") + mname + QStringLiteral(" is not in positive-list (deny-by-default)"));
                }
            } else if (id->name == QLatin1String("Object")
                       && (mname == QLatin1String("assign")
                           || mname == QLatin1String("defineProperty")
                           || mname == QLatin1String("defineProperties")
                           || mname == QLatin1String("setPrototypeOf"))) {
                if (!(mname == QLatin1String("assign") && allowedObjectAssignFields.count(node))) {
                    addViolation(node, QStringLiteral("Object.") + mname + QStringLiteral(" rejected (deny-by-default)"));
                }
            } else if (idTypes.count(id->name.toString()) && idTypes[id->name.toString()] == QLatin1String("StackView")) {
                if (isStackViewSafeMember(mname))
                    allowedStackViewIdentifiers.insert(id);
            }
        }
        if ((mname == QLatin1String("setSource") && !allowedSetSourceFields.count(node)) || mname == QLatin1String("incubateObject")) {
            addViolation(node, QStringLiteral(".") + mname + QStringLiteral(" rejected (deny-by-default)"));
        }
        return true;
    }

    bool visit(ArrayMemberExpression *node) override {
        if (auto *id = cast<IdentifierExpression *>(unwrapExpr(node->base))) {
            if (id->name == QLatin1String("Object") || id->name == QLatin1String("Reflect")) {
                addViolation(node, QStringLiteral("computed member access on ") + id->name.toString() + QStringLiteral(" rejected (deny-by-default)"));
            }
        }
        return true;
    }

    bool visit(WithStatement *node) override {
        addViolation(node, QStringLiteral("'with' statement rejected (deny-by-default)"));
        return true;
    }

    bool visit(IdentifierExpression *node) override {
        QString n = node->name.toString();
        if (n == QLatin1String("Qt")) {
            if (!allowedQtIdentifiers.count(node)) {
                addViolation(node, QStringLiteral("non-member/aliased/value use of 'Qt' rejected (positive-list deny-by-default)"));
            }
        } else if (idTypes.count(n) && idTypes[n] == QLatin1String("StackView") && !isShadowedLocalVar(n)) {
            if (!allowedStackViewIdentifiers.count(node)) {
                addViolation(node, QStringLiteral("aliased/non-allowlisted use of StackView id '") + n + QStringLiteral("' rejected (deny-by-default)"));
            }
        } else if (n == QLatin1String("eval")
                   || n == QLatin1String("Function")
                   || n == QLatin1String("Reflect")
                   || n == QLatin1String("globalThis")
                   || n == QLatin1String("XMLHttpRequest")
                   || n == QLatin1String("setSource")) {
            addViolation(node, QStringLiteral("forbidden identifier '") + n + QStringLiteral("' rejected (deny-by-default)"));
        }
        return true;
    }

    bool visit(StringLiteral *node) override {
        QString val = node->value.toString().trimmed();
        if (!hasQmlAssetSuffix(val)) return true;
        bool hasSpace = false;
        for (QChar c : val) {
            if (c.isSpace()) { hasSpace = true; break; }
        }
        if (hasSpace && !val.toLower().startsWith(QLatin1String("file:")))
            return true;
        if (val.startsWith(QLatin1Char('/'))) {
            quint32 off = node->literalToken.offset;
            QString before = src.left(off).trimmed();
            if (before.endsWith(QLatin1Char('+')))
                return true;
        }
        QString err = checkUrlInModule(filePath, val, cfgDir);
        if (!err.isEmpty())
            addViolation(node, QStringLiteral("asset literal: ") + err);
        return true;
    }
};

static std::set<QString> loadLineSet(const QString &tsvPath) {
    std::set<QString> out;
    if (tsvPath.isEmpty() || tsvPath == QLatin1String("-"))
        return out;
    QFile f(tsvPath);
    if (!f.open(QIODevice::ReadOnly))
        return out;
    const QStringList lines = QString::fromUtf8(f.readAll()).split(QLatin1Char('\n'));
    for (const QString &ln : lines) {
        if (!ln.trimmed().isEmpty())
            out.insert(ln);
    }
    return out;
}

static void loadSinksTsv(const QString &path, std::set<QString> &urlProps, std::set<QString> &nestedProps, std::set<QString> &loaderMethods) {
    QFile f(path);
    if (!f.open(QIODevice::ReadOnly)) return;
    for (const QString &ln : QString::fromUtf8(f.readAll()).split(QLatin1Char('\n'))) {
        QStringList p = ln.split(QLatin1Char('\t'));
        if (p.size() != 2) continue;
        if (p[0] == QLatin1String("URL_PROP")) urlProps.insert(p[1]);
        else if (p[0] == QLatin1String("NESTED_URL_PROP")) nestedProps.insert(p[1]);
        else if (p[0] == QLatin1String("METHOD")) loaderMethods.insert(p[1]);
    }
}

static int runAstMode(int argc, char **argv, bool dumpAllowlist, bool batchMode) {
    if (argc < 7 || (batchMode && argc < 8)) {
        std::fprintf(stderr, "usage: --ast <cfg_dir> <other_name> <repo_root> <sinks_tsv> <allowlist_tsv> <file...>\n");
        return 2;
    }
    QString cfgDir = QString::fromLocal8Bit(argv[2]);
    QString otherName = QString::fromLocal8Bit(argv[3]);
    QString repoRoot = QDir::cleanPath(QString::fromLocal8Bit(argv[4]));
    std::set<QString> urlProps, nestedProps, loaderMethods;
    loadSinksTsv(QString::fromLocal8Bit(argv[5]), urlProps, nestedProps, loaderMethods);
    std::set<QString> allowlist = dumpAllowlist ? std::set<QString>{} : loadLineSet(QString::fromLocal8Bit(argv[6]));
    std::set<QString> ambiguousTypes;
    std::map<QString, QString> localRoots = buildLocalRootTypeMap(cfgDir, ambiguousTypes);
    int totalViolations = 0;
    for (const QString &t : ambiguousTypes) {
        std::printf("VIOLATION\t%s:0: local QML type '%s' resolves to more than one root type (deny-by-default)\n",
                    cfgDir.toUtf8().constData(), t.toUtf8().constData());
        ++totalViolations;
    }

    QStringList filePaths;
    if (batchMode) {
        QFile lf(QString::fromLocal8Bit(argv[7]));
        if (!lf.open(QIODevice::ReadOnly)) {
            std::fprintf(stderr, "cannot open batch list\n");
            return 2;
        }
        for (const QString &ln : QString::fromUtf8(lf.readAll()).split(QLatin1Char('\n'))) {
            QString trimmed = ln.trimmed();
            if (!trimmed.isEmpty()) filePaths.append(trimmed);
        }
    } else {
        for (int i = 7; i < argc; ++i)
            filePaths.append(QString::fromLocal8Bit(argv[i]));
    }

    for (const QString &path : filePaths) {
        int beforeFile = totalViolations;
        QString cleanPath = QDir::cleanPath(path);
        QString rel = cleanPath.startsWith(repoRoot + QLatin1Char('/'))
            ? cleanPath.mid(repoRoot.size() + 1)
            : cleanPath;
        QFile f(path);
        if (!f.open(QIODevice::ReadOnly)) {
            std::printf("VIOLATION\t%s:0: cannot open file\n", path.toUtf8().constData());
            ++totalViolations;
            if (batchMode)
                std::printf("RESULT\t%s\t%d\n", rel.toUtf8().constData(), totalViolations - beforeFile);
            continue;
        }
        QString src = QString::fromUtf8(f.readAll());

        bool isQml = path.endsWith(QLatin1String(".qml"), Qt::CaseInsensitive);
        QString parseSrc = src;
        if (!isQml) {
            QStringList lines = src.split(QLatin1Char('\n'));
            int lineno = 0;
            for (QString &ln : lines) {
                ++lineno;
                QString t = ln.trimmed();
                if (t.startsWith(QLatin1String(".pragma ")) || t.startsWith(QLatin1String(".import "))) {
                    if (t.startsWith(QLatin1String(".import "))) {
                        QString rest = t.mid(8).trimmed();
                        if (!rest.isEmpty() && (rest[0] == QLatin1Char('"') || rest[0] == QLatin1Char('\''))) {
                            QChar q = rest[0];
                            QString decoded;
                            int j = 1;
                            while (j < rest.size() && rest[j] != q) {
                                if (rest[j] == QLatin1Char('\\') && j + 1 < rest.size()) {
                                    decoded.append(rest[j + 1]);
                                    j += 2;
                                } else {
                                    decoded.append(rest[j]);
                                    ++j;
                                }
                            }
                            QString err = checkUrlInModule(path, decoded.trimmed(), cfgDir);
                            if (!err.isEmpty()) {
                                std::printf("VIOLATION\t%s:%d: .import: %s\n", rel.toUtf8().constData(), lineno, err.toUtf8().constData());
                                ++totalViolations;
                            }
                        } else if (rest.contains(otherName)) {
                            std::printf("VIOLATION\t%s:%d: .import references %s\n", rel.toUtf8().constData(), lineno, otherName.toUtf8().constData());
                            ++totalViolations;
                        }
                    }
                    ln = QStringLiteral("// ") + ln;
                }
            }
            parseSrc = lines.join(QLatin1Char('\n'));
        }

        QQmlJS::Engine eng;
        QQmlJS::Lexer lex(&eng);
        lex.setCode(parseSrc, 1, isQml);
        QQmlJS::Parser parser(&eng);
        bool ok = isQml ? parser.parse() : parser.parseProgram();
        if (!ok || !parser.rootNode()) {
            std::printf("VIOLATION\t%s:%d: QQmlJS parse error: %s\n",
                        rel.toUtf8().constData(),
                        parser.errorLineNumber(),
                        parser.errorMessage().toUtf8().constData());
            ++totalViolations;
            if (batchMode)
                std::printf("RESULT\t%s\t%d\n", rel.toUtf8().constData(), totalViolations - beforeFile);
            continue;
        }

        FileMetaCollector meta;
        meta.localRoots = &localRoots;
        meta.src = parseSrc;
        Node::accept(parser.rootNode(), &meta);

        AstAuditor auditor;
        auditor.filePath = path;
        auditor.relPath = rel;
        auditor.cfgDir = cfgDir;
        auditor.otherName = otherName;
        auditor.src = parseSrc;
        auditor.localRoots = &localRoots;
        auditor.urlSinkProps = &urlProps;
        auditor.nestedUrlProps = &nestedProps;
        auditor.loaderMethods = &loaderMethods;
        auditor.allowlist = &allowlist;
        auditor.dumpAllowlist = dumpAllowlist;
        auditor.idTypes = std::move(meta.idTypes);
        auditor.propDecls = std::move(meta.propDecls);
        auditor.propTypes = std::move(meta.propTypes);
        auditor.stackViewProps = std::move(meta.stackViewProps);
        auditor.fileUrlImported = meta.fileUrlImported;
        auditor.fileUrlMethodShadowed = meta.fileUrlMethodShadowed;
        auditor.stringNameMethodShadowed = meta.stringNameMethodShadowed;
        auditor.localFileUrlWrapperSafe = meta.localFileUrlDecls == 1
            && meta.localFileUrlSafeDecls == 1 && !meta.rootHasLocalFileUrlProperty;
        auditor.rootId = meta.rootId;
        ReservedDeclCollector reserved;
        Node::accept(parser.rootNode(), &reserved);
        auditor.reservedDeclared = !reserved.found.empty() || localRoots.count(QStringLiteral("Qt")) > 0;
        for (const auto &d : reserved.found)
            auditor.addViolation(d.second, QStringLiteral("declaration of reserved name '") + d.first + QStringLiteral("' rejected (deny-by-default)"));
        if (localRoots.count(QStringLiteral("Qt")))
            auditor.addViolation(nullptr, QStringLiteral("local QML type named 'Qt' rejected (deny-by-default)"));
        Node::accept(parser.rootNode(), &auditor);

        for (const QString &v : auditor.violations) {
            std::printf("VIOLATION\t%s\n", v.toUtf8().constData());
            ++totalViolations;
        }
        if (batchMode)
            std::printf("RESULT\t%s\t%d\n", rel.toUtf8().constData(), totalViolations - beforeFile);
    }
    return totalViolations > 0 ? 1 : 0;
}

class AuditInterceptor : public QQmlAbstractUrlInterceptor {
public:
    QString currentFile;
    QUrl intercept(const QUrl &url, DataType type) override {
        QByteArray f = currentFile.toUtf8();
        QByteArray u = url.toString().toUtf8();
        std::printf("URL\t%s\t%d\t%s\n", f.constData(), static_cast<int>(type), u.constData());
        std::fflush(stdout);
        return url;
    }
};

static QVariantMap initialPropsForComponent(QQmlEngine &engine, const QString &fileName, bool lockIsPrimary = true) {
    QVariantMap props;
    auto evalObj = [&](const QString &js) -> QVariant {
        return engine.evaluate(QStringLiteral("(") + js + QStringLiteral(")")).toVariant();
    };
    if (fileName == QLatin1String("PlayerArt.qml") || fileName == QLatin1String("PlayerBtn.qml")
        || fileName == QLatin1String("MediaIslandBtn.qml")) {
        props.insert(QStringLiteral("wd"), evalObj(QStringLiteral(
            "{ artSrc: '', playing: false, hasPlayer: false, accent: '#007aff', dark: true, text: '#ffffff', text2: '#aaaaaa' }"
        )));
    } else if (fileName == QLatin1String("SPopUp.qml")) {
        props.insert(QStringLiteral("t"), evalObj(QStringLiteral(
            "{ text: '#ffffff', text2: '#aaaaaa', accent: '#007aff', bg: '#222222', border: '#444444', dark: true, fam: 'sans-serif', hover: '#333333' }"
        )));
    } else if (fileName == QLatin1String("SteamVpnExceptions.qml")) {
        props.insert(QStringLiteral("t"), evalObj(QStringLiteral(
            "{ text: '#ffffff', text2: '#aaaaaa', accent: '#007aff', ctrl: '#333333', card: '#222222', cardBorder: '#444444', "
            "danger: '#ff453a', dark: true, fam: 'sans-serif', win: { visible: false }, frame: null, "
            "dock: { fontForWeight: function(w, f) { return f; } } }"
        )));
    } else if (fileName == QLatin1String("SettingsWindow.qml")) {
        props.insert(QStringLiteral("dock"), evalObj(QStringLiteral(
            "{ darkMode: true, appearanceMode: 'dark', accent: '#007aff', fontFamily: 'sans-serif', "
            "glassOpacity: 0.7, glassRim: 0.2, glassGrain: 0.0, glassLiquid: 0.0, glassBlur: 0.0, "
            "iconSize: 48, maxZoom: 1.5, autoHide: false, windowCapture: true, wallpaperPath: '', "
            "barStyle: 'blur', dockStyle: 'blur', showRecents: true, wpDirList: [], favorites: [], "
            "fileUrl: function(p) { return ''; }, wallpaperFor: function(n) { return ''; }, "
            "iconSrc: function(n) { return ''; }, save: function() {}, setSetting: function() {} }"
        )));
    } else if (fileName == QLatin1String("WeatherHourCol.qml")) {
        props.insert(QStringLiteral("info"), evalObj(QStringLiteral(
            "{ t: '12:00', temp: 20, code: 0, isDay: 1, rain: 0, icon: 'sun' }"
        )));
        props.insert(QStringLiteral("wd"), evalObj(QStringLiteral(
            "{ dark: true, text: '#ffffff', text2: '#aaaaaa', accent: '#007aff', unit: 'C', fam: 'sans-serif' }"
        )));
    } else if (fileName == QLatin1String("WidgetVisual.qml")) {
        props.insert(QStringLiteral("host"), evalObj(QStringLiteral(
            "{ dark: true, darkMode: true, accent: '#007aff', fontFamily: 'sans-serif', "
            "glassOpacity: 0.7, glassRim: 0.2, glassGrain: 0.0, glassLiquid: 0.0, glassBlur: 0.0, "
            "fileUrl: function(p) { return ''; }, wallpaperFor: function(n) { return ''; }, "
            "weather: { temp: 20, code: 0, city: '', hourly: [], daily: [] }, "
            "sysmon: { cpu: 0, mem: 0, gpu: 0, temp: 0 } }"
        )));
    } else if (fileName == QLatin1String("LockScreen.qml")) {
        props.insert(QStringLiteral("st"), evalObj(QStringLiteral(
            "{ aerialRate: 1.0, aerialVideo: '', artBg: false, avatar: '', busy: false, "
            "canvasMode: 'none', capsLock: false, clockCfg: ({}), engaged: false, ethernet: false, "
            "fails: 0, mediaSlot: 'top', message: '', now: new Date(), npMode: 'bubble', pass: '', "
            "unlocking: false, use24h: true, userName: 'user', wallpaper: '', wallpaperVideo: '', wifiLevel: 3, "
            "checkCaps: function() {}, poke: function() {}, setMediaSlot: function(s) {}, submit: function() {} }"
        )));
        props.insert(QStringLiteral("isPrimary"), lockIsPrimary);
    }
    return props;
}

static int runRuntimeMode(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    qmlRegisterUncreatableType<StubWlrLayershell>("Quickshell.Wayland", 1, 0, "WlrLayershell", QStringLiteral("attached only"));
    QQmlEngine engine;
    AuditInterceptor interceptor;
    engine.addUrlInterceptor(&interceptor);
    QStringList files;
    QString stubsDir;
    for (int i = 2; i < argc; ++i) {
        QString a = QString::fromLocal8Bit(argv[i]);
        if (a == QLatin1String("-I") && i + 1 < argc) {
            stubsDir = QString::fromLocal8Bit(argv[++i]);
        } else {
            files.append(a);
        }
    }
    if (!stubsDir.isEmpty()) {
        QStringList paths = engine.importPathList();
        paths.prepend(stubsDir);
        engine.setImportPathList(paths);
    }
    for (const QString &path : files) {
        interceptor.currentFile = path;
        QQmlComponent comp(&engine, QUrl::fromLocalFile(path));
        int created = 0;
        QString fname = QFileInfo(path).fileName();
        if (comp.status() == QQmlComponent::Ready) {
            if (fname == QLatin1String("LockScreen.qml")) {
                std::unique_ptr<QObject> objPrim(comp.createWithInitialProperties(initialPropsForComponent(engine, fname, true)));
                QCoreApplication::processEvents();
                std::unique_ptr<QObject> objSec(comp.createWithInitialProperties(initialPropsForComponent(engine, fname, false)));
                QCoreApplication::processEvents();
                created = (objPrim && objSec) ? 1 : 0;
            } else {
                QVariantMap initProps = initialPropsForComponent(engine, fname);
                std::unique_ptr<QObject> obj(
                    initProps.isEmpty() ? comp.create() : comp.createWithInitialProperties(initProps)
                );
                created = obj ? 1 : 0;
                QCoreApplication::processEvents();
            }
        }
        QString err = comp.errorString().replace(QLatin1Char('\n'), QLatin1Char(' ')).replace(QLatin1Char('\t'), QLatin1Char(' ')).trimmed();
        std::printf("STATUS\t%s\t%d\t%d\t%s\n",
                    path.toUtf8().constData(),
                    static_cast<int>(comp.status()),
                    created,
                    err.toUtf8().constData());
        std::fflush(stdout);
        engine.clearComponentCache();
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc >= 2 && QString::fromLocal8Bit(argv[1]) == QLatin1String("--ast"))
        return runAstMode(argc, argv, false, false);
    if (argc >= 2 && QString::fromLocal8Bit(argv[1]) == QLatin1String("--dump-allowlist"))
        return runAstMode(argc, argv, true, false);
    if (argc >= 2 && QString::fromLocal8Bit(argv[1]) == QLatin1String("--ast-batch"))
        return runAstMode(argc, argv, false, true);
    if (argc >= 2 && QString::fromLocal8Bit(argv[1]) == QLatin1String("--runtime"))
        return runRuntimeMode(argc, argv);
    std::fprintf(stderr, "usage: qml_audit (--ast | --dump-allowlist | --runtime) ...\n");
    return 2;
}
"""


def strip_qml_comments(src: str) -> str:
    return CODE_TOKEN_RE.sub(
        lambda m: "" if m.group(0).startswith(("//", "/*")) else m.group(0),
        src,
    )


def strip_qml_comments_and_strings(src: str) -> str:
    return CODE_TOKEN_RE.sub(
        lambda m: "\n" * m.group(0).count("\n") + " ",
        src,
    )


def _qml_block_top_level(src: str, open_brace: int) -> str | None:
    """Text of the brace block opening at `open_brace` with every nested brace block blanked out (None if unclosed)."""
    depth = 1
    i = open_brace + 1
    while i < len(src) and depth:
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
        i += 1
    if depth:
        return None
    body = src[open_brace + 1 : i - 1]
    flat = list(body)
    inner = 0
    for idx, ch in enumerate(body):
        if ch == "{":
            inner += 1
            flat[idx] = " "
        elif ch == "}":
            inner -= 1
            flat[idx] = " "
        elif inner > 0:
            flat[idx] = " "
    return "".join(flat)


def _declares_loader_source(top: str) -> bool:
    if re.search(r"\bsourceComponent\s*:", top) or re.search(r"\bsource\s*:", top):
        return True
    # setSource( stores the source for the first activation; only a call on this Loader's own id counts
    own = re.search(r"\bid\s*:\s*(\w+)", top)
    return bool(own and re.search(r"(?<![\w.])" + re.escape(own.group(1)) + r"\s*\.\s*setSource\s*\(", top))


def loader_without_source_violations(src: str) -> list[int]:
    """Return 1-based line numbers of `Loader` blocks with `active: false` but
    no `sourceComponent:`/`source:` (or a `<own id>.setSource(` call, which stores the source for the first activation)
    at their own property level.

    An inline `component X: Loader { ... }` without a source of its own is checked per use instead: every `X { ... }`
    in the same file that is inactive (its own `active: false`, or the component's when the use sets no `active:`)
    must declare one.

    `src` must already have comments and string literals stripped (see
    strip_qml_comments_and_strings) so braces inside them cannot confuse the
    block scan. Only the Loader's own body is inspected: nested brace blocks
    are blanked out, so a child's `active`/`source` never counts.
    """
    inactive_re = re.compile(r"\bactive\s*:\s*false\b")
    violations: list[int] = []
    sourceless_components: dict[str, bool] = {}  # inline Loader component without a source -> inactive by default
    for match in re.finditer(r"\bLoader\s*\{", src):
        top = _qml_block_top_level(src, src.index("{", match.start()))
        if top is None or _declares_loader_source(top):
            continue
        comp = re.search(r"\bcomponent\s+(\w+)\s*:\s*$", src[: match.start()])
        if comp:
            sourceless_components[comp.group(1)] = bool(inactive_re.search(top))
        elif inactive_re.search(top):
            violations.append(src.count("\n", 0, match.start()) + 1)
    for name, inactive_by_default in sourceless_components.items():
        for use in re.finditer(r"(?<![\w.:])" + re.escape(name) + r"\s*\{", src):
            top = _qml_block_top_level(src, src.index("{", use.start()))
            if top is None or _declares_loader_source(top):
                continue
            inactive = bool(inactive_re.search(top)) if re.search(r"\bactive\s*:", top) else inactive_by_default
            if inactive:
                violations.append(src.count("\n", 0, use.start()) + 1)
    return sorted(violations)


def _qml_command_text(src: str, at: int) -> str:
    """The string literals of the innermost [...] or (...) around offset `at`, joined: the argv or shell script of one command."""
    masked = CODE_TOKEN_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), src)
    start, depth = at, 0
    while start > 0:
        start -= 1
        if masked[start] in ")]":
            depth += 1
        elif masked[start] in "([":
            if depth == 0:
                break
            depth -= 1
    end, depth = at, 0
    while end < len(masked) and depth >= 0:
        depth += (masked[end] in "([") - (masked[end] in ")]")
        end += 1
    literals = [m.group(0) for m in CODE_TOKEN_RE.finditer(src, start, end) if m.group(0)[0] in "\"'`"]
    return " ".join(re.sub(r"\\(.)", r"\1", lit[1:-1]) for lit in literals)


def _qml_commands(src: str, tool_re: str) -> list[tuple[int, str]]:
    """(line, command text) for every string literal in `src` that names a tool; comments do not count."""
    return [
        (src.count("\n", 0, m.start()) + 1, _qml_command_text(src, m.start()))
        for m in CODE_TOKEN_RE.finditer(src)
        if m.group(0)[0] in "\"'`" and re.search(tool_re, m.group(0))
    ]


PROCESS_PATTERN_CALL_RE = re.compile(
    r"\b(?:pgrep|pkill)\b[^;|&\n]*?\s-(?:[A-Za-z]*f[A-Za-z]*|-full)(?:\s+-[\w-]+)*\s+(?:\"([^\"]*)\"|'([^']*)'|([^\s;|&)]+))"
)


def _process_pattern_matches(text: str) -> bool:
    """Whether a literal `pgrep -f` / `pkill -f` pattern in `text` matches `text`, or is no valid pattern at all."""
    for m in PROCESS_PATTERN_CALL_RE.finditer(text):
        pattern = next(g for g in m.groups() if g is not None)
        if re.search(r"\$[\w{(@*]", pattern):
            continue
        try:
            if re.search(pattern, text):
                return True
        except re.error:
            return True
    return False


def self_matching_process_pattern_violations(src: str) -> list[int]:
    """Lines whose `pgrep -f` / `pkill -f` pattern matches the command it stands in.

    `-f` compares whole command lines, and the text of a `sh -c` script is the command line of its own shell: such a
    pattern always finds (or kills) that shell, and any other process that merely mentions the name. Patterns that come
    from a variable are not checked.
    """
    return sorted({
        line
        for line, text in _qml_commands(src, r"\b(?:pgrep|pkill)\b[^;|&]*\s-(?:\w*f|-full)|^.(?:pgrep|pkill).$")
        if _process_pattern_matches(text)
    })


def self_matching_shell_pattern_violations(src: str) -> list[int]:
    """The same for a shell script: the line of each `sh -c '…'` whose text holds a pattern that matches this text.

    A `pgrep -f` directly in the script is fine: the command line of its shell is `bash script.sh`, not the script text.
    """
    return sorted({
        src.count("\n", 0, m.start()) + 1
        for m in re.finditer(r"\b(?:ba|da|z|k)?sh\s+(?:-\w+\s+)*-\w*c\s+(?:'([^']*)'|\"((?:\\.|[^\"\\])*)\")", src)
        if not re.search(r"(?:^|\s)#", src[src.rfind("\n", 0, m.start()) + 1:m.start()])
        for text in [m.group(1) if m.group(1) is not None else re.sub(r"\\(.)", r"\1", m.group(2))]
        if _process_pattern_matches(text)
    })


def _call_name(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _expression_names(node: ast.AST) -> str:
    parts = []
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            parts.append(child.id)
        elif isinstance(child, ast.Attribute):
            parts.append(child.attr)
        elif isinstance(child, ast.Constant) and isinstance(child.value, str):
            parts.append(child.value)
    return " ".join(parts).lower()


def _socket_exists_call(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "exists"):
        return False
    owner = node.func.value
    if (isinstance(owner, ast.Attribute) and owner.attr == "path"
            and isinstance(owner.value, ast.Name) and owner.value.id == "os"
            and len(node.args) == 1):
        return "sock" in _expression_names(node.args[0])
    if not node.args and not node.keywords:
        return "sock" in _expression_names(owner)
    return False


def _exists_calls(node: ast.AST, negated: bool = False, skip_finally: bool = False) -> list[int]:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _exists_calls(node.operand, not negated, skip_finally)
    if _socket_exists_call(node):
        return [] if negated else [node.lineno]
    if skip_finally and isinstance(node, ast.Try):
        children = [*node.body, *(stmt for handler in node.handlers for stmt in handler.body), *node.orelse]
        return [line for child in children for line in _exists_calls(child, negated, skip_finally)]
    return [
        line for child in ast.iter_child_nodes(node)
        for line in _exists_calls(child, negated, skip_finally)
    ]


def _negated_exists_calls(node: ast.AST, negated: bool = False) -> list[int]:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _negated_exists_calls(node.operand, not negated)
    if _socket_exists_call(node):
        return [node.lineno] if negated else []
    return [line for child in ast.iter_child_nodes(node) for line in _negated_exists_calls(child, negated)]


def _has_polling(nodes: list[ast.AST]) -> bool:
    return any(
        isinstance(n, ast.Call) and _call_name(n.func) in {"sleep", "monotonic", "perf_counter"}
        for body in nodes for n in ast.walk(body)
    )


def socket_exists_wait_violations(src: str) -> list[int]:
    """Lines polling `os.path.exists(<...sock...>)` instead of waiting for a daemon to answer on its socket."""
    lines: set[int] = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.While):
            lines.update(_negated_exists_calls(node.test))
            lines.update(line for stmt in node.body for line in _exists_calls(stmt, skip_finally=True))
        elif isinstance(node, ast.For) and _has_polling(node.body):
            lines.update(line for stmt in node.body for line in _exists_calls(stmt, skip_finally=True))
        elif isinstance(node, ast.Call) and "wait" in _call_name(node.func).lower():
            for arg in [*node.args, *(kw.value for kw in node.keywords)]:
                lines.update(_exists_calls(arg))
    return sorted(lines)


def foreign_player_kill_violations(code: str) -> list[int]:
    """Lines that signal mpvpaper by name only, which also hits players the user started. `code` has no comments."""
    return [
        no
        for no, line in enumerate(code.splitlines(), 1)
        for m in re.finditer(r"\b(?:pkill|killall)\b[^;|&]*\bmpvpaper\b", line)
        if not re.search(r"\s-[gP]\b", m.group(0))
    ]


def unbounded_pw_play_violations(src: str) -> list[int]:
    """Lines that start pw-play without `timeout`: it never exits while the audio device or PipeWire is stuck."""
    return sorted({
        line
        for line, text in _qml_commands(src, r"\bpw-play\b")
        for m in re.finditer(r"\bpw-play\b", text)
        if not re.search(r"\btimeout(?:\s+-k\s+\S+)?\s+\d+\s+$", text[: m.start()])
    })


def dropped_command_violations(src: str) -> list[int]:
    """Lines that set `<id>.command` without looking at `<id>.running`, for a Process started from several functions.

    Quickshell ignores `running = true` on a running Process, so the later command is lost. `src` has comments and
    strings stripped. A Process with a single start is left alone: there a busy flag or a disabled button may guard it.
    """
    functions = [m.start() for m in re.finditer(r"\bfunction\s+\w|\bon[A-Z]\w*\s*:", src)]
    sites: dict[str, list[tuple[int, int]]] = {}
    for m in re.finditer(r"\b(\w+)\.command\s*=(?!=)", src):
        begin = max((f for f in functions if f < m.start()), default=0)
        sites.setdefault(m.group(1), []).append((begin, m.start()))
    lines = []
    for proc, starts in sites.items():
        if len({begin for begin, _ in starts}) < 2:
            continue
        for begin, at in starts:
            if not re.search(rf"\b{proc}\.running\b(?!\s*=\s*true)", src[begin:at]):
                lines.append(src.count("\n", 0, at) + 1)
    return sorted(lines)


_QML_MODULE_EXPORTS_CACHE: dict[str, frozenset[str]] = {}


def qml_module_exports(mod: str, qml_root: Path = QMLTYPES_ROOT) -> frozenset[str]:
    """Return exported uppercase QML type/singleton/enum names owned by `mod`."""
    if mod in _QML_MODULE_EXPORTS_CACHE:
        return _QML_MODULE_EXPORTS_CACHE[mod]
    mod_dir = qml_root / Path(*mod.split("."))
    names: set[str] = set()
    if mod_dir.exists():
        dirs = [mod_dir]
        qmldir = mod_dir / "qmldir"
        if qmldir.exists():
            for line in qmldir.read_text(encoding="utf-8", errors="ignore").splitlines():
                m_imp = re.match(r"^\s*(?:default\s+)?import\s+(\S+)", line)
                if m_imp and (m_imp.group(1).startswith(mod + "._") or m_imp.group(1) == mod + ".Basic"):
                    sub = qml_root / Path(*m_imp.group(1).split("."))
                    if sub.exists() and sub not in dirs:
                        dirs.append(sub)
                m_type = re.match(r"^\s*(?:singleton\s+)?([A-Z]\w*)\s+\d", line)
                if m_type:
                    names.add(m_type.group(1))
        for sd in dirs:
            for qf in sd.glob("*.qml"):
                if qf.stem and qf.stem[0].isupper():
                    names.add(qf.stem)
            for tf in sd.glob("*.qmltypes"):
                txt = tf.read_text(encoding="utf-8", errors="ignore")
                for m_exp in re.finditer(r"exports:\s*\[([^\]]+)\]", txt):
                    for em in re.finditer(r'"[^"/]+/([A-Z]\w*)\s', m_exp.group(1)):
                        names.add(em.group(1))
        if mod == "QtQuick.Controls":
            names -= set(qml_module_exports("QtQuick", qml_root))
    res = frozenset(names)
    _QML_MODULE_EXPORTS_CACHE[mod] = res
    return res


def git_paths(*args: str) -> list[str]:
    key = tuple(args)
    cached = _GIT_PATHS_CACHE.get(key)
    if cached is None:
        out = subprocess.check_output(["git", "-C", str(ROOT), *args])
        cached = tuple(p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p)
        _GIT_PATHS_CACHE[key] = cached
    return list(cached)


def is_archive(rel_path: str) -> bool:
    lower = rel_path.lower()
    return lower.endswith(ARCHIVE_SUFFIXES) or bool(TAR_VARIANT_RE.search(lower))


def is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def resolve_qml_url(source_file: Path, raw: str) -> tuple[str, Path | None]:
    if _QUrl is not None:
        base = _QUrl.fromLocalFile(str(source_file.resolve()))
        resolved = base.resolved(_QUrl(raw))
        if not resolved.isValid():
            return ("invalid", None)
        scheme = resolved.scheme().lower()
        if scheme == "file":
            return ("file", Path(resolved.toLocalFile()).resolve())
        return (scheme, None)

    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme == "file":
        return ("file", Path(unquote(parsed.path)).resolve())
    if scheme:
        return (scheme, None)
    clean_path = unquote(parsed.path)
    if clean_path.startswith("/"):
        return ("file", Path(clean_path).resolve())
    return ("file", (source_file.parent / clean_path).resolve())


def extract_js_function(src: str, name: str) -> str:
    m = re.search(rf"\bfunction\s+{re.escape(name)}\s*\([^)]*\)\s*\{{", src)
    if not m:
        raise AssertionError(f"function {name}() not found")
    brace = src.index("{", m.start())
    depth = 1
    i = brace + 1
    while i < len(src) and depth > 0:
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
        i += 1
    return src[m.start() : i]


def _strip_posix_line_continuations(script: str) -> str:
    out: list[str] = []
    quote: str | None = None
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        if quote == "'":
            out.append(ch)
            if ch == "'":
                quote = None
            i += 1
            continue
        if ch == "\\" and i + 1 < n and script[i + 1] == "\n":
            i += 2
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                out.append(script[i : i + 2])
                i += 2
                continue
            if ch == '"':
                quote = None
            out.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            out.append(script[i : i + 2])
            i += 2
            continue
        if ch == "$" and i + 1 < n and script[i + 1] in ("'", '"'):
            raise ValueError(f"disallowed shell quoting form ${script[i + 1]}... (deny-by-default)")
        if ch in ("'", '"'):
            quote = ch
        out.append(ch)
        i += 1
    if quote is not None:
        raise ValueError(f"unterminated quote {quote!r}")
    return "".join(out)


def _check_shell_expansions_deny_by_default(script: str) -> str | None:
    quote: str | None = None
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        if quote == "'":
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                quote = None
                i += 1
                continue
            if ch == "`":
                return "backtick command substitution in double quotes"
            if ch == "$":
                if i + 1 >= n or not (script[i + 1].isalpha() or script[i + 1] == "_"):
                    nxt = script[i : i + 2]
                    return f"disallowed shell expansion/quoting {nxt!r} in double quotes (deny-by-default)"
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "`":
            return "unquoted backtick command substitution"
        if ch == "$":
            if i + 1 >= n or not (script[i + 1].isalpha() or script[i + 1] == "_"):
                nxt = script[i : i + 2]
                return f"disallowed shell expansion/quoting {nxt!r} (deny-by-default)"
        i += 1
    if quote is not None:
        return f"unterminated quote {quote!r}"
    return None


def _shell_tokenize(script: str) -> list[tuple[str, bool]]:
    script = _strip_posix_line_continuations(script)
    exp_err = _check_shell_expansions_deny_by_default(script)
    if exp_err:
        raise ValueError(exp_err)

    out: list[tuple[str, bool]] = []
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        if ch in (" ", "\t", "\r"):
            i += 1
            continue
        if ch == "\n":
            out.append(("\n", True))
            i += 1
            continue
        if ch == "#":
            while i < n and script[i] != "\n":
                i += 1
            continue
        two = script[i : i + 2]
        if two in ("&&", "||", ";;", ">>", "<<", ">&", "<&", ">|", "<(", ">("):
            out.append((two, True))
            i += 2
            continue
        if ch in (";", "&", "|", "(", ")", "<", ">"):
            out.append((ch, True))
            i += 1
            continue
        buf: list[str] = []
        while i < n:
            c = script[i]
            if c in (" ", "\t", "\r", "\n", ";", "&", "|", "(", ")", "<", ">"):
                break
            if c == "'":
                i += 1
                while i < n and script[i] != "'":
                    buf.append(script[i])
                    i += 1
                if i >= n:
                    raise ValueError("unterminated single quote")
                i += 1
                continue
            if c == '"':
                i += 1
                while i < n and script[i] != '"':
                    if script[i] == "\\" and i + 1 < n and script[i + 1] in ('"', "\\", "$", "`", "\n"):
                        if script[i + 1] != "\n":
                            buf.append(script[i + 1])
                        i += 2
                        continue
                    buf.append(script[i])
                    i += 1
                if i >= n:
                    raise ValueError("unterminated double quote")
                i += 1
                continue
            if c == "\\" and i + 1 < n:
                if script[i + 1] != "\n":
                    buf.append(script[i + 1])
                i += 2
                continue
            buf.append(c)
            i += 1
        out.append(("".join(buf), False))
    return out


def verify_exec_argv(argv: list[str], expected_exec: str) -> str | None:
    if not argv:
        return "empty command"
    i = 0
    while i < len(argv) and argv[i] == "exec":
        i += 1
    argv = argv[i:]
    if not argv:
        return "bare exec without program"
    exe = Path(argv[0]).name
    if exe == "env":
        return f"disallowed env wrapper in Greetd.launch (positive-form requires direct session argv): {argv!r}"
    if exe in SHELL_NAMES:
        return f"disallowed shell invocation in Greetd.launch: {argv!r}"
    if argv[0] != expected_exec:
        return f"unexpected session executable {argv[0]!r} (expected {expected_exec!r}) in {argv!r}"
    return None


def verify_greeter_launch_allowlist(cmd: list[str], expected_exec: str) -> str | None:
    if not cmd or not all(isinstance(a, str) for a in cmd):
        return f"invalid Greetd.launch cmd: {cmd!r}"
    if len(cmd) == 1:
        try:
            outer_toks = _shell_tokenize(cmd[0])
        except ValueError as err:
            return f"unparseable Greetd.launch string {cmd[0]!r}: {err}"
        if any(is_op for _, is_op in outer_toks):
            return f"disallowed unquoted shell operator in outer Greetd.launch command: {cmd[0]!r}"
        outer = [t for t, _ in outer_toks]
    else:
        outer = list(cmd)

    if outer and Path(outer[0]).name not in SHELL_NAMES and Path(outer[0]).name != "env":
        return verify_exec_argv(outer, expected_exec)

    if len(outer) != 3 or Path(outer[0]).name != "sh" or outer[1] != "-c":
        return f"Greetd.launch outer wrapper does not match positive-form ['sh', '-c', '<inner>']: {outer!r}"

    try:
        toks = _shell_tokenize(outer[2])
    except ValueError as err:
        return f"unparseable inner script in Greetd.launch: {err}"

    forbidden_ops = {"\n", "&", "&&", "|", "||", "(", ")", ";;", "<", "<<", "<&", ">|", "<(", ">("}
    for tok, is_op in toks:
        if is_op and tok in forbidden_ops:
            return f"disallowed unquoted shell operator {tok!r} in Greetd.launch script: {outer[2]!r}"

    stmts: list[list[tuple[str, bool]]] = []
    cur: list[tuple[str, bool]] = []
    for item in toks:
        if item == (";", True):
            if cur:
                stmts.append(cur)
                cur = []
        else:
            cur.append(item)
    if cur:
        stmts.append(cur)

    if not stmts:
        return f"empty inner script in Greetd.launch: {outer!r}"

    idx = 0
    expected_mkdir = [
        ("mkdir", False), ("-p", False), ("$HOME/.cache", False),
        ("2", False), (">", True), ("/dev/null", False),
    ]
    if stmts[0] == expected_mkdir:
        idx = 1
    if idx != len(stmts) - 1:
        return f"unexpected statements in Greetd.launch wrapper: {stmts!r}"

    final_toks = stmts[idx]
    expected_redir = [
        (">>", True), ("$HOME/.cache/macshell-session.log", False),
        ("2", False), (">&", True), ("1", False),
    ]
    if (
        len(final_toks) < 2 + len(expected_redir)
        or final_toks[0] != ("exec", False)
        or final_toks[-len(expected_redir) :] != expected_redir
    ):
        return f"Greetd.launch final statement outside allowlist: {final_toks!r}"

    session_toks = final_toks[1 : -len(expected_redir)]
    if any(is_op for _, is_op in session_toks):
        return f"disallowed shell redirection/operator in session command: {session_toks!r}"
    return verify_exec_argv([t for t, _ in session_toks], expected_exec)


def build_qml_stubs(stubs_dir: Path, fake_home: Path) -> None:
    qs = stubs_dir / "Quickshell"
    for rel in (
        "", "Wayland", "Hyprland", "Io", "Widgets", "Networking", "Bluetooth",
        "Services/Mpris", "Services/Notifications", "Services/Pipewire",
        "Services/SystemTray", "Services/UPower", "Services/Pam", "Services/Greetd",
    ):
        (qs / rel).mkdir(parents=True, exist_ok=True)

    (qs / "qmldir").write_text(
        "module Quickshell\n"
        "singleton Quickshell 1.0 Quickshell.qml\n"
        "singleton DesktopEntries 1.0 DesktopEntries.qml\n"
        "singleton ExclusionMode 1.0 ExclusionMode.qml\n"
        "singleton Edges 1.0 Edges.qml\n"
        "singleton PopupAdjustment 1.0 PopupAdjustment.qml\n"
        "singleton QsMenuButtonType 1.0 QsMenuButtonType.qml\n"
        "QsMenuOpener 1.0 QsMenuOpener.qml\n"
        "QsMenuEntry 1.0 QsMenuEntry.qml\n"
        "SystemClock 1.0 SystemClock.qml\n"
        "Scope 1.0 Scope.qml\n"
        "ShellRoot 1.0 ShellRoot.qml\n"
        "ShellSettings 1.0 ShellSettings.qml\n"
        "PanelAnchors 1.0 PanelAnchors.qml\n"
        "PanelMargins 1.0 PanelMargins.qml\n"
        "PopupAnchor 1.0 PopupAnchor.qml\n"
        "PanelWindow 1.0 PanelWindow.qml\n"
        "PopupWindow 1.0 PanelWindow.qml\n"
        "FloatingWindow 1.0 PanelWindow.qml\n"
        "Variants 1.0 Variants.qml\n"
        "LazyLoader 1.0 LazyLoader.qml\n"
        "PersistentProperties 1.0 PersistentProperties.qml\n"
        "Region 1.0 Region.qml\n"
        "Singleton 1.0 Scope.qml\n"
    )
    home_js = json.dumps(str(fake_home.resolve()))
    (qs / "Quickshell.qml").write_text(
        "pragma Singleton\nimport QtQuick\n"
        "QtObject {\n"
        "  property var screens: [{ name: 'DP-1', width: 1920, height: 1080 }, { name: 'DP-2', width: 1920, height: 1080 }]\n"
        "  property string shellDir: ''\n"
        f"  function env(k) {{ return k === 'HOME' ? {home_js} : ''; }}\n"
        "  function execDetached(c) {}\n"
        "  function iconPath(n, f) { return ''; }\n"
        "  function shellPath(p) { return p; }\n"
        "}\n"
    )
    (qs / "ExclusionMode.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Ignore, Normal, Auto } }\n")
    (qs / "Edges.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { None = 0, Top = 1, Bottom = 2, Left = 4, Right = 8 } }\n")
    (qs / "PopupAdjustment.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { None = 0, Flip = 1, Slide = 2, Resize = 4 } }\n")
    (qs / "QsMenuButtonType.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { None = 0, CheckBox = 1, RadioButton = 2 } }\n")
    (qs / "QsMenuOpener.qml").write_text("import QtQuick\nQtObject { property var menu: null; property QtObject children: QtObject { property var values: [] } }\n")
    (qs / "QsMenuEntry.qml").write_text("import QtQuick\nQtObject { property string text: ''; property string icon: ''; property bool enabled: true; property bool isSeparator: false; property bool hasChildren: false; property int buttonType: 0; property int checkState: 0; function triggered() {} }\n")
    (qs / "DesktopEntries.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property QtObject applications: QtObject { property var values: [] }; function byId(id) { return null; } function heuristicLookup(n) { return null; } }\n")
    (qs / "SystemClock.qml").write_text("import QtQuick\nQtObject { enum Precision { Seconds, Minutes, Hours }\n property int precision: 0; property var date: new Date(); property int hours: 0; property int minutes: 0; property int seconds: 0 }\n")
    (qs / "Scope.qml").write_text("import QtQuick\nItem { property var root: null }\n")
    (qs / "ShellSettings.qml").write_text("import QtQuick\nQtObject { property bool watchFiles: false }\n")
    (qs / "ShellRoot.qml").write_text("import QtQuick\nItem { property var root: null; property ShellSettings settings: ShellSettings {} }\n")
    (qs / "PanelAnchors.qml").write_text("import QtQuick\nQtObject { property bool top: false; property bool bottom: false; property bool left: false; property bool right: false }\n")
    (qs / "PanelMargins.qml").write_text("import QtQuick\nQtObject { property int top: 0; property int bottom: 0; property int left: 0; property int right: 0 }\n")
    (qs / "PopupAnchor.qml").write_text("import QtQuick\nQtObject { property var window: null; property var item: null; property rect rect: Qt.rect(0, 0, 0, 0); property int edges: 0; property int gravity: 0; property int adjustment: 0 }\n")
    (qs / "PanelWindow.qml").write_text(
        "import QtQuick\nQtObject {\n"
        "  default property list<QtObject> data\n"
        "  property var screen: null\n"
        "  property color color: 'transparent'\n"
        "  property bool visible: true\n"
        "  property real opacity: 1.0\n"
        "  property real width: 0\n"
        "  property real height: 0\n"
        "  property real implicitWidth: 0\n"
        "  property real implicitHeight: 0\n"
        "  property real minimumWidth: 0\n"
        "  property real minimumHeight: 0\n"
        "  property string title: ''\n"
        "  property int exclusionMode: 0\n"
        "  property int exclusiveZone: 0\n"
        "  property bool aboveWindows: false\n"
        "  property bool focusable: false\n"
        "  property var mask: null\n"
        "  property Item contentItem: Item {}\n"
        "  property PanelAnchors anchors: PanelAnchors {}\n"
        "  property PanelMargins margins: PanelMargins {}\n"
        "  property PopupAnchor anchor: PopupAnchor {}\n"
        "  signal closed()\n"
        "}\n"
    )
    (qs / "Variants.qml").write_text("import QtQuick\nItem { property var model: []; default property Component delegate }\n")
    (qs / "PersistentProperties.qml").write_text("import QtQuick\nItem { signal loaded(); signal reloaded() }\n")
    (qs / "LazyLoader.qml").write_text("import QtQuick\nItem { property bool active: false; property bool loading: false; property Component component; property url source: ''; property var item: null }\n")
    (qs / "Region.qml").write_text("import QtQuick\nQtObject { default property list<QtObject> regions; property var item: null; property int x: 0; property int y: 0; property int width: 0; property int height: 0; property int intersection: 0 }\n")

    (qs / "Io" / "qmldir").write_text("module Quickshell.Io\nProcess 1.0 Process.qml\nFileView 1.0 FileView.qml\nIpcHandler 1.0 IpcHandler.qml\nStdioCollector 1.0 StdioCollector.qml\nSplitParser 1.0 SplitParser.qml\nSocket 1.0 Socket.qml\n")
    (qs / "Io" / "Socket.qml").write_text("import QtQuick\nQtObject { property string path: ''; property bool connected: false; property var parser: null; signal connectionStateChanged(); signal error(int error); function write(s) {} function flush() {} }\n")
    (qs / "Io" / "Process.qml").write_text("import QtQuick\nQtObject { property var command: []; property bool running: false; property var environment: ({}); property var stdout: null; property var stderr: null; property var stdinEnabled: false; signal started(); signal exited(int exitCode, int exitStatus); function exec(c) {} function write(s) {} }\n")
    (qs / "Io" / "FileView.qml").write_text("import QtQuick\nQtObject { property string path: ''; property bool watchChanges: false; property bool atomicWrites: false; property bool blockWrites: false; property bool blockLoading: false; property bool blockAllReads: false; property bool preload: false; property bool printErrors: false; signal loaded(); signal fileChanged(); signal loadFailed(int error); signal saveFailed(int error); signal saved(); function text() { return ''; } function setText(s) {} function reload() {} }\n")
    (qs / "Io" / "IpcHandler.qml").write_text("import QtQuick\nQtObject { property string target: '' }\n")
    (qs / "Io" / "StdioCollector.qml").write_text("import QtQuick\nQtObject { property string text: ''; property bool waitForEnd: true; signal streamFinished() }\n")
    (qs / "Io" / "SplitParser.qml").write_text("import QtQuick\nQtObject { property string splitMarker: '\\n'; signal read(string data) }\n")

    (qs / "Hyprland" / "qmldir").write_text("module Quickshell.Hyprland\nsingleton Hyprland 1.0 Hyprland.qml\nHyprlandFocusGrab 1.0 HyprlandFocusGrab.qml\n")
    (qs / "Hyprland" / "Hyprland.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property QtObject monitors: QtObject { property var values: [{ name: 'DP-1', id: 0 }, { name: 'DP-2', id: 1 }] }; property QtObject workspaces: QtObject { property var values: [] }; property QtObject toplevels: QtObject { property var values: [] }; property var focusedMonitor: ({ name: 'DP-1', id: 0 }); property var focusedWorkspace: null; property var activeToplevel: null; signal rawEvent(var event); function dispatch(cmd) {} function refreshMonitors() {} function refreshWorkspaces() {} function refreshToplevels() {} }\n")
    (qs / "Hyprland" / "HyprlandFocusGrab.qml").write_text("import QtQuick\nQtObject { property bool active: false; property var windows: []; signal cleared() }\n")

    (qs / "Wayland" / "qmldir").write_text("module Quickshell.Wayland\nsingleton WlrLayer 1.0 WlrLayer.qml\nsingleton WlrKeyboardFocus 1.0 WlrKeyboardFocus.qml\nWlSessionLock 1.0 WlSessionLock.qml\nWlSessionLockSurface 1.0 WlSessionLockSurface.qml\nScreencopyView 1.0 ScreencopyView.qml\nsingleton ToplevelManager 1.0 ToplevelManager.qml\n")
    (qs / "Wayland" / "WlrLayer.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Background, Bottom, Top, Overlay } }\n")
    (qs / "Wayland" / "WlrKeyboardFocus.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { None, Exclusive, OnDemand } }\n")
    (qs / "Wayland" / "WlSessionLock.qml").write_text("import QtQuick\nItem { id: lockStub; property bool locked: false; property bool secure: false; default property Component surface; Component.onCompleted: { if (!surface) return; var scrs = [{ name: 'DP-1', width: 1920, height: 1080 }, { name: 'DP-2', width: 1920, height: 1080 }]; for (var i = 0; i < scrs.length; i++) surface.createObject(lockStub, { screen: scrs[i] }); } }\n")
    (qs / "Wayland" / "WlSessionLockSurface.qml").write_text("import QtQuick\nItem { property var screen: ({ name: 'DP-1', width: 1920, height: 1080 }); property color color: 'transparent'; width: 1920; height: 1080 }\n")
    (qs / "Wayland" / "ScreencopyView.qml").write_text("import QtQuick\nItem { property var captureSource: null; property bool live: false; property bool paintCursor: false; property bool hasContent: false; property size sourceSize: Qt.size(0, 0); function captureFrame() {} }\n")
    (qs / "Wayland" / "ToplevelManager.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property QtObject toplevels: QtObject { property var values: [] }; property var activeToplevel: null }\n")

    (qs / "Widgets" / "qmldir").write_text("module Quickshell.Widgets\nIconImage 1.0 IconImage.qml\nClippingRectangle 1.0 ClippingRectangle.qml\nWrapperMouseArea 1.0 WrapperMouseArea.qml\n")
    (qs / "Widgets" / "IconImage.qml").write_text("import QtQuick\nImage { property string icon: ''; property real implicitSize: 16; property bool backer: false }\n")
    (qs / "Widgets" / "ClippingRectangle.qml").write_text("import QtQuick\nRectangle { property real contentUnderBorder: 0 }\n")
    (qs / "Widgets" / "WrapperMouseArea.qml").write_text("import QtQuick\nMouseArea { default property Item child }\n")

    (qs / "Services" / "Mpris" / "qmldir").write_text("module Quickshell.Services.Mpris\nsingleton Mpris 1.0 Mpris.qml\nsingleton MprisLoopState 1.0 MprisLoopState.qml\nsingleton MprisPlaybackState 1.0 MprisPlaybackState.qml\n")
    (qs / "Services" / "Mpris" / "Mpris.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property QtObject players: QtObject { property var values: [] } }\n")
    (qs / "Services" / "Mpris" / "MprisLoopState.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { None, Track, Playlist } }\n")
    (qs / "Services" / "Mpris" / "MprisPlaybackState.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Stopped, Playing, Paused } }\n")

    (qs / "Services" / "Notifications" / "qmldir").write_text("module Quickshell.Services.Notifications\nNotificationServer 1.0 NotificationServer.qml\nsingleton NotificationUrgency 1.0 NotificationUrgency.qml\n")
    (qs / "Services" / "Notifications" / "NotificationServer.qml").write_text("import QtQuick\nQtObject { property bool keepOnReload: false; property bool actionsSupported: true; property bool actionIconsSupported: true; property bool bodySupported: true; property bool bodyMarkupSupported: true; property bool bodyHyperlinksSupported: true; property bool bodyImagesSupported: true; property bool imageSupported: true; property bool inlineReplySupported: true; property bool persistenceSupported: true; property QtObject trackedNotifications: QtObject { property var values: [] }; signal notification(var notification) }\n")
    (qs / "Services" / "Notifications" / "NotificationUrgency.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Low, Normal, Critical } }\n")

    (qs / "Services" / "Pipewire" / "qmldir").write_text("module Quickshell.Services.Pipewire\nsingleton Pipewire 1.0 Pipewire.qml\nPwObjectTracker 1.0 PwObjectTracker.qml\nsingleton PwNodeType 1.0 PwNodeType.qml\nsingleton PwLinkState 1.0 PwLinkState.qml\n")
    (qs / "Services" / "Pipewire" / "Pipewire.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property var defaultAudioSink: null; property var defaultAudioSource: null; property QtObject nodes: QtObject { property var values: [] }; property QtObject links: QtObject { property var values: [] }; property bool ready: false }\n")
    (qs / "Services" / "Pipewire" / "PwObjectTracker.qml").write_text("import QtQuick\nQtObject { property var objects: [] }\n")
    (qs / "Services" / "Pipewire" / "PwNodeType.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { AudioSink = 1, AudioSource = 2, AudioOutStream = 3 } }\n")
    (qs / "Services" / "Pipewire" / "PwLinkState.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Active = 1 } }\n")

    (qs / "Services" / "SystemTray" / "qmldir").write_text("module Quickshell.Services.SystemTray\nsingleton SystemTray 1.0 SystemTray.qml\n")
    (qs / "Services" / "SystemTray" / "SystemTray.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property QtObject items: QtObject { property var values: [] } }\n")

    (qs / "Services" / "UPower" / "qmldir").write_text("module Quickshell.Services.UPower\nsingleton UPower 1.0 UPower.qml\nsingleton UPowerDeviceState 1.0 UPowerDeviceState.qml\n")
    (qs / "Services" / "UPower" / "UPower.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property var displayDevice: null; property QtObject devices: QtObject { property var values: [] }; property bool onBattery: false }\n")
    (qs / "Services" / "UPower" / "UPowerDeviceState.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Charging = 1, Discharging = 2, FullyCharged = 4 } }\n")

    (qs / "Services" / "Pam" / "qmldir").write_text("module Quickshell.Services.Pam\nPamContext 1.0 PamContext.qml\nsingleton PamResult 1.0 PamResult.qml\n")
    (qs / "Services" / "Pam" / "PamContext.qml").write_text("import QtQuick\nQtObject { property string config: ''; property string configDirectory: ''; property string user: ''; property bool active: false; property bool responseRequired: false; property string message: ''; property bool messageIsError: false; signal completed(int result); signal pamMessage(); signal error(int error); function start() {} function respond(r) {} function abort() {} }\n")
    (qs / "Services" / "Pam" / "PamResult.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Success, Error, Failed } }\n")

    (qs / "Services" / "Greetd" / "qmldir").write_text("module Quickshell.Services.Greetd\nsingleton Greetd 1.0 Greetd.qml\n")
    (qs / "Services" / "Greetd" / "Greetd.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { function launch(c, e, u) {} }\n")

    (qs / "Networking" / "qmldir").write_text("module Quickshell.Networking\nsingleton Networking 1.0 Networking.qml\nsingleton DeviceType 1.0 DeviceType.qml\nsingleton NetworkBackendType 1.0 NetworkBackendType.qml\n")
    (qs / "Networking" / "Networking.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool wifiEnabled: false; property bool wifiHardwareEnabled: false; property bool connectivityCheckEnabled: false; property int backend: 0; property QtObject devices: QtObject { property var values: [] } }\n")
    (qs / "Networking" / "DeviceType.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { None, Wifi, Wired } }\n")
    (qs / "Networking" / "NetworkBackendType.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { None, NetworkManager } }\n")

    (qs / "Bluetooth" / "qmldir").write_text("module Quickshell.Bluetooth\nsingleton Bluetooth 1.0 Bluetooth.qml\n")
    (qs / "Bluetooth" / "Bluetooth.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property var defaultAdapter: null; property QtObject adapters: QtObject { property var values: [] }; property QtObject devices: QtObject { property var values: [] } }\n")


def _qt6_private_include_flags() -> list[str]:
    flags: list[str] = []
    for mod in ("QtQml", "QtCore"):
        base = Path("/usr/include/qt6") / mod
        if base.is_dir():
            for child in sorted(base.iterdir()):
                if child.is_dir() and child.name[0].isdigit():
                    flags.extend([f"-I{child}", f"-I{child / mod}"])
                    break
    return flags


_STUB_WLR_H = (
    "#pragma once\n"
    "#include <QObject>\n"
    "#include <QString>\n"
    "#include <QtQml/qqml.h>\n"
    "class StubWlrLayershellAttached : public QObject {\n"
    "    Q_OBJECT\n"
    "    Q_PROPERTY(int layer READ layer WRITE setLayer)\n"
    "    Q_PROPERTY(int keyboardFocus READ keyboardFocus WRITE setKeyboardFocus)\n"
    "    Q_PROPERTY(QString namespace READ ns WRITE setNs)\n"
    "public:\n"
    "    explicit StubWlrLayershellAttached(QObject *parent = nullptr) : QObject(parent) {}\n"
    "    int layer() const { return m_layer; }\n"
    "    void setLayer(int v) { m_layer = v; }\n"
    "    int keyboardFocus() const { return m_kb; }\n"
    "    void setKeyboardFocus(int v) { m_kb = v; }\n"
    "    QString ns() const { return m_ns; }\n"
    "    void setNs(const QString &v) { m_ns = v; }\n"
    "private:\n"
    "    int m_layer = 2;\n"
    "    int m_kb = 0;\n"
    "    QString m_ns;\n"
    "};\n"
    "class StubWlrLayershell : public QObject {\n"
    "    Q_OBJECT\n"
    "public:\n"
    "    static StubWlrLayershellAttached *qmlAttachedProperties(QObject *obj) {\n"
    "        return new StubWlrLayershellAttached(obj);\n"
    "    }\n"
    "};\n"
    "QML_DECLARE_TYPEINFO(StubWlrLayershell, QML_HAS_ATTACHED_PROPERTIES)\n"
)

_QML_AUDIT_BASE_FLAGS = ("-std=c++17", "-fPIC", "-O1")


@functools.lru_cache(maxsize=1)
def _qml_audit_toolchain_meta() -> tuple[tuple[str, ...], str, str, str]:
    pkg = subprocess.run(
        ["pkg-config", "--cflags", "--libs", "Qt6Quick", "Qt6Qml"],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    qt_ver_proc = subprocess.run(
        ["pkg-config", "--modversion", "Qt6Quick", "Qt6Qml"],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    gxx_ver_proc = subprocess.run(
        ["g++", "-dumpfullversion", "-dumpversion"],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    moc_ver_proc = subprocess.run(
        ["/usr/lib/qt6/moc", "-v"],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    flags = tuple(shlex.split(pkg.stdout) + _qt6_private_include_flags())
    return (
        flags,
        gxx_ver_proc.stdout.strip(),
        qt_ver_proc.stdout.strip(),
        (moc_ver_proc.stdout + moc_ver_proc.stderr).strip(),
    )


def _qml_audit_cache_dir() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".cache")
    return base / "macshell-check"


def _qml_audit_cache_key(cpp_src: str = QML_AUDIT_CPP, stub_hdr: str = _STUB_WLR_H) -> str:
    flags, gxx_ver, qt_ver, moc_ver = _qml_audit_toolchain_meta()
    h = hashlib.sha256()
    for part in (
        "qml_audit_v1",
        cpp_src,
        stub_hdr,
        "\0".join(_QML_AUDIT_BASE_FLAGS),
        "\0".join(flags),
        gxx_ver,
        qt_ver,
        moc_ver,
    ):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def _compile_qml_audit(
    td: Path,
    *,
    cache_dir: Path | None = None,
    cpp_src: str | None = None,
) -> Path:
    src = QML_AUDIT_CPP if cpp_src is None else cpp_src
    flags, _, _, _ = _qml_audit_toolchain_meta()
    digest = _qml_audit_cache_key(cpp_src=src, stub_hdr=_STUB_WLR_H)

    cache_root = _qml_audit_cache_dir() if cache_dir is None else Path(cache_dir)
    cached_bin: Path | None = None
    try:
        cache_root.mkdir(parents=True, exist_ok=True)
        candidate = cache_root / f"qml_audit-{digest}.bin"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
        cached_bin = candidate
    except OSError:
        cached_bin = None

    hdr = td / "stub_wlr.h"
    moc_cpp = td / "moc_stub_wlr.cpp"
    cpp = td / "qml_audit.cpp"
    hdr.write_text(_STUB_WLR_H, encoding="utf-8")
    subprocess.run(["/usr/lib/qt6/moc", str(hdr), "-o", str(moc_cpp)], check=True, capture_output=True, text=True, timeout=20)
    cpp.write_text(src, encoding="utf-8")

    out_path = (
        cache_root / f".qml_audit-{digest}.{os.getpid()}.{threading.get_ident()}.tmp"
        if cached_bin is not None
        else td / "qml_audit"
    )
    try:
        comp = subprocess.run(
            ["g++", *_QML_AUDIT_BASE_FLAGS, f"-I{td}", str(cpp), str(moc_cpp), "-o", str(out_path), *flags],
            capture_output=True,
            text=True,
            timeout=60 * TIME_FACTOR,
        )
        if comp.returncode != 0:
            raise AssertionError(f"failed to compile qml_audit.cpp:\n{comp.stderr[:1200]}")
        if cached_bin is not None:
            os.replace(out_path, cached_bin)
            return cached_bin
        return out_path
    except BaseException:
        if cached_bin is not None:
            out_path.unlink(missing_ok=True)
        raise


def _write_sinks_tsv(td: Path, inv: dict) -> Path:
    p = td / "sinks.tsv"
    lines = (
        [f"URL_PROP\t{k}" for k in inv["url_properties"]]
        + [f"NESTED_URL_PROP\t{k}" for k in inv.get("nested_url_properties", [])]
        + [f"METHOD\t{k}" for k in inv["loader_methods"]]
    )
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def load_and_validate_allowlist(allowlist_json: Path | None, check_pinned_integrity: bool = False) -> tuple[list[str], dict[str, int]]:
    """Validate dataflow+scope-hash+target-type+RHS-deps-bound AST allowlist."""
    if allowlist_json is None:
        return [], {}
    if not allowlist_json.is_file():
        raise AssertionError(f"missing allowlist file: {allowlist_json}")
    raw_bytes = allowlist_json.read_bytes()
    entries = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(entries, list):
        raise AssertionError("allowlist JSON must be a list of AST-node entries")
    if check_pinned_integrity and EXPECTED_ALLOWLIST_COUNT > 0:
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if len(entries) != EXPECTED_ALLOWLIST_COUNT or actual_sha != EXPECTED_ALLOWLIST_SHA256:
            raise AssertionError(
                f"tests/qml_ast_allowlist.json changed without updating pinned integrity constants: "
                f"count={len(entries)} (expected {EXPECTED_ALLOWLIST_COUNT}), "
                f"sha256={actual_sha} (expected {EXPECTED_ALLOWLIST_SHA256})"
            )

    required_str = (
        "file", "object_type", "enclosing_scope", "scope_sha256",
        "target_type", "kind", "property", "expr_sha256", "rhs_deps_sha256", "reason",
    )
    lines: list[str] = []
    expected_counts: dict[str, int] = {}
    for idx, e in enumerate(entries):
        if not isinstance(e, dict):
            raise AssertionError(f"allowlist[{idx}] is not an object")
        if "line" in e:
            raise AssertionError(f"allowlist[{idx}] uses forbidden line-based key 'line'")
        for field in required_str:
            val = e.get(field)
            if not isinstance(val, str) or not val.strip():
                raise AssertionError(f"allowlist[{idx}] missing or empty mandatory field {field!r}: {e}")
        cnt = e.get("expected_count")
        if not isinstance(cnt, int) or isinstance(cnt, bool) or cnt < 1:
            raise AssertionError(f"allowlist[{idx}] invalid expected_count: {cnt!r}")
        if not re.fullmatch(r"[0-9a-f]{64}", e["expr_sha256"]):
            raise AssertionError(f"allowlist[{idx}] invalid expr_sha256: {e['expr_sha256']!r}")
        if e["scope_sha256"] != "top" and not re.fullmatch(r"[0-9a-f]{64}", e["scope_sha256"]):
            raise AssertionError(f"allowlist[{idx}] invalid scope_sha256: {e['scope_sha256']!r}")
        if e["rhs_deps_sha256"] != "none" and not re.fullmatch(r"[0-9a-f]{64}", e["rhs_deps_sha256"]):
            raise AssertionError(f"allowlist[{idx}] invalid rhs_deps_sha256: {e['rhs_deps_sha256']!r}")
        if len(e["reason"].strip()) < 5:
            raise AssertionError(f"allowlist[{idx}] reason too short/empty: {e['reason']!r}")
        key = (
            f"{e['file']}\t{e['object_type']}\t{e['enclosing_scope']}\t{e['scope_sha256']}\t"
            f"{e['target_type']}\t{e['kind']}\t{e['property']}\t{e['expr_sha256']}\t{e['rhs_deps_sha256']}"
        )
        if key in expected_counts:
            raise AssertionError(f"duplicate AST allowlist key at index {idx}: {key}")
        expected_counts[key] = cnt
        lines.append(key)
    return lines, expected_counts


def _qml_audit_memo_dir() -> Path:
    return _qml_audit_cache_dir() / "qml-audit-memo-v1"


def _qml_audit_nocache() -> bool:
    return os.environ.get("MACSHELL_CHECK_NOCACHE", "").strip() == "1"


def _atomic_write_json(target: Path, payload: dict) -> None:
    tmp_path: str | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, separators=(",", ":"), sort_keys=True)
        os.replace(tmp_path, target)
        tmp_path = None
    except OSError:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _sha256_file_cached(path: Path, cache: dict[Path, str | None], lock: threading.Lock) -> str | None:
    with lock:
        if path in cache:
            return cache[path]
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    except OSError:
        digest = None
    with lock:
        cache[path] = digest
    return digest


def _stubs_fingerprint(stubs_dir: Path, fake_home: Path) -> str:
    home_js = json.dumps(str(fake_home.resolve()))
    h = hashlib.sha256()
    for p in sorted(stubs_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(stubs_dir).as_posix()
        txt = p.read_text(encoding="utf-8", errors="replace").replace(home_js, '"<FAKE_HOME>"')
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(txt.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def _qml_module_import_ctx_hash(
    cfg_resolved: Path,
    shared_resolved: Path | None,
    sha_cache: dict[Path, str | None],
    sha_lock: threading.Lock,
) -> str:
    """Hash all qmldir files and QML/JS filename inventories in cfg_dir and shared/."""
    h = hashlib.sha256()
    dirs: list[tuple[str, Path, bool]] = [("cfg", cfg_resolved, True)]
    if shared_resolved is not None and shared_resolved.is_dir() and shared_resolved != cfg_resolved:
        dirs.append(("shared", shared_resolved, False))
    for tag, d, skip_shared in dirs:
        h.update(f"DIR:{tag}\0".encode("utf-8"))
        for p in sorted(d.rglob("*")):
            rel_parts = p.relative_to(d).parts
            if skip_shared and "shared" in rel_parts:
                continue
            rel_s = p.relative_to(d).as_posix()
            if p.name == "qmldir" and p.is_file():
                digest = _sha256_file_cached(p.resolve(), sha_cache, sha_lock) or ""
                h.update(f"QMLDIR:{rel_s}={digest}\0".encode("utf-8"))
            elif p.is_file() and not p.is_symlink() and p.suffix in (".qml", ".js"):
                h.update(f"FILE:{rel_s}\0".encode("utf-8"))
    return h.hexdigest()


_QML_ROOT_TYPE_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_.]*)\s*\{")
_QML_INLINE_COMP_RE = re.compile(r"\bcomponent\s+[A-Za-z_][A-Za-z0-9_]*\s*:\s*[A-Za-z_][A-Za-z0-9_.]*")


def _qml_ast_module_types_hash(
    cfg_resolved: Path,
    sha_cache: dict[Path, str | None],
    sha_lock: threading.Lock,
    memo_root: Path | None = None,
) -> str:
    """Sound fingerprint of everything buildLocalRootTypeMap(cfgDir) reads (qmldir + root/inline component types)."""
    import time as _time
    h = hashlib.sha256()
    cfg_tag = re.sub(r"[^A-Za-z0-9._-]", "_", str(cfg_resolved.name))
    code_sha = _self_source_sha256()
    cache_path = (memo_root / f"ast-types-stat-v2-{cfg_tag}.json") if memo_root is not None else None
    stat_entries: dict[str, list] = {}
    dirty = False
    now_ns = _time.time_ns()
    if cache_path is not None and cache_path.is_file():
        try:
            raw_c = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(raw_c, dict)
                and raw_c.get("v") == 2
                and raw_c.get("code_sha") == code_sha
                and isinstance(raw_c.get("entries"), dict)
            ):
                stat_entries = raw_c["entries"]
        except (OSError, ValueError):
            stat_entries = {}
    for p in sorted(cfg_resolved.rglob("*")):
        rel_parts = p.relative_to(cfg_resolved).parts
        if "shared" in rel_parts:
            continue
        rel_s = p.relative_to(cfg_resolved).as_posix()
        if p.name == "qmldir" and p.is_file():
            digest = _sha256_file_cached(p.resolve(), sha_cache, sha_lock) or ""
            h.update(f"QMLDIR:{rel_s}={digest}\0".encode("utf-8"))
        elif p.is_file() and not p.is_symlink() and p.suffix == ".qml":
            p_key = str(p.resolve())
            st = None
            try:
                st = p.stat()
            except OSError:
                pass
            is_stable = (
                st is not None
                and cache_path is not None
                and (now_ns - st.st_mtime_ns) >= _QML_SINKS_CACHE_RACY_NS
                and (now_ns - st.st_ctime_ns) >= _QML_SINKS_CACHE_RACY_NS
            )
            if is_stable:
                rec = stat_entries.get(p_key)
                if (
                    isinstance(rec, list)
                    and len(rec) == 6
                    and rec[0] == st.st_mtime_ns
                    and rec[1] == st.st_size
                    and rec[2] == st.st_ino
                    and rec[3] == st.st_ctime_ns
                    and isinstance(rec[4], str)
                    and isinstance(rec[5], str)
                ):
                    h.update(f"QML:{rel_s}:{rec[4]}:{rec[5]}\0".encode("utf-8"))
                    continue
            try:
                raw = _read_repo_text(p, "replace")
            except OSError:
                raw = ""
            # Root type is the first `<Type> {` after header pragmas/imports; inline components always contain "component".
            if "component" in raw:
                stripped = strip_qml_comments_and_strings(raw)
                inline_comps = _QML_INLINE_COMP_RE.findall(stripped)
                header = stripped
            else:
                inline_comps = []
                # Strip only enough prefix to reach the root `{` (avoids full-file regex on 10k-line files like MacBar.qml).
                cut = min(len(raw), 4096)
                header = strip_qml_comments_and_strings(raw[:cut])
                while "{" not in header and cut < len(raw):
                    cut = min(len(raw), cut * 2)
                    header = strip_qml_comments_and_strings(raw[:cut])
            root_ty = ""
            for ln in header.splitlines():
                if re.match(r"^\s*(?:import|pragma)\b", ln):
                    continue
                m_root = _QML_ROOT_TYPE_RE.search(ln)
                if m_root:
                    root_ty = m_root.group(1)
                    break
            ic_s = "|".join(inline_comps)
            h.update(f"QML:{rel_s}:{root_ty}:{ic_s}\0".encode("utf-8"))
            if is_stable:
                new_rec = [st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns, root_ty, ic_s]
                if stat_entries.get(p_key) != new_rec:
                    stat_entries[p_key] = new_rec
                    dirty = True
    if dirty and cache_path is not None:
        _atomic_write_json(cache_path, {"v": 2, "code_sha": code_sha, "entries": stat_entries})
    return h.hexdigest()


def run_qt_two_stage_audit(
    configs: list[tuple[Path, str, list[Path], list[Path]]],
    repo_root: Path = ROOT,
    allowlist_json: Path | None = ALLOWLIST_PATH,
    check_pinned_integrity: bool = True,
    memo_dir: Path | None = None,
) -> tuple[list[tuple[Path, Path, int, str]], dict[str, tuple[int, int, str]], list[str], list[str]]:
    allow_lines, expected_counts = load_and_validate_allowlist(allowlist_json, check_pinned_integrity=check_pinned_integrity)
    sinks_inv = derive_qml_sinks_inventory()
    use_memo = not _qml_audit_nocache()
    memo_root: Path | None = None
    if use_memo:
        memo_root = _qml_audit_memo_dir() if memo_dir is None else Path(memo_dir)
        try:
            memo_root.mkdir(parents=True, exist_ok=True)
        except OSError:
            use_memo = False
            memo_root = None

    with tempfile.TemporaryDirectory(prefix="qml-audit-") as td_str:
        td = Path(td_str)
        cached_bin = _compile_qml_audit(td)
        bin_path = td / "qml_audit"
        if cached_bin.resolve() != bin_path.resolve():
            try:
                os.link(cached_bin, bin_path)
            except OSError:
                shutil.copy2(cached_bin, bin_path)
        sinks_tsv = _write_sinks_tsv(td, sinks_inv)
        allow_tsv = td / "allowlist.tsv"
        allow_tsv.write_text("\n".join(allow_lines) + ("\n" if allow_lines else ""), encoding="utf-8")
        stubs = td / "stubs"
        stable_stubs_resolved: Path | None = None
        if use_memo and memo_root is not None:
            fake_home = memo_root / "fake-home"
            try:
                fake_home.mkdir(parents=True, exist_ok=True)
                build_qml_stubs(stubs, fake_home)
                stubs_hash = _stubs_fingerprint(stubs, fake_home)
                cand_stubs = memo_root / f"stubs-{stubs_hash[:16]}"
                if not (cand_stubs / "Quickshell" / "qmldir").is_file():
                    tmp_stubs = memo_root / f".stubs-{stubs_hash[:16]}.{os.getpid()}.{threading.get_ident()}.tmp"
                    try:
                        shutil.copytree(stubs, tmp_stubs)
                        os.replace(tmp_stubs, cand_stubs)
                    except OSError:
                        shutil.rmtree(tmp_stubs, ignore_errors=True)
                if (cand_stubs / "Quickshell" / "qmldir").is_file():
                    stubs = cand_stubs
                    stable_stubs_resolved = cand_stubs.resolve()
            except OSError:
                build_qml_stubs(stubs, td)
                stubs_hash = _stubs_fingerprint(stubs, td)
        else:
            build_qml_stubs(stubs, td)
            stubs_hash = ""
        td_resolved = td.resolve()
        root_resolved = repo_root.resolve()
        env = {
            "PATH": "/usr/lib/qt6/bin:/usr/bin:/bin",
            "HOME": str(td),
            "XDG_RUNTIME_DIR": str(td),
            "QT_QPA_PLATFORM": "offscreen",
            "QT_QUICK_BACKEND": "software",
            "QML_DISABLE_DISK_CACHE": "1",
        }

        auditor_bin_hash = ""
        sinks_hash = ""
        allow_by_file: dict[str, list[str]] = {}
        sha_cache: dict[Path, str | None] = {}
        sha_lock = threading.Lock()
        if use_memo:
            auditor_bin_hash = hashlib.sha256(
                _qml_audit_cache_key().encode("utf-8") + b"\0" + cached_bin.read_bytes()
            ).hexdigest()
            sinks_hash = hashlib.sha256(sinks_tsv.read_bytes()).hexdigest()
            for ln in allow_lines:
                rel_k = ln.split("\t", 1)[0]
                allow_by_file.setdefault(rel_k, []).append(ln)

        runtime_violations: list[tuple[Path, Path, int, str]] = []
        runtime_statuses: dict[str, tuple[int, int, str]] = {}
        ast_violations: list[str] = []
        hit_counts: Counter[str] = Counter()

        def _run_runtime(
            idx: int,
            cfg_resolved: Path,
            other_name: str,
            qml_files: list[Path],
        ) -> tuple[dict[str, tuple[int, int, str]], list[tuple[Path, Path, int, str]]]:
            statuses: dict[str, tuple[int, int, str]] = {}
            violations: list[tuple[Path, Path, int, str]] = []
            shared_resolved = (cfg_resolved.parent / "shared").resolve()
            cfg_rel = (
                cfg_resolved.relative_to(root_resolved).as_posix()
                if is_within(cfg_resolved, root_resolved)
                else cfg_resolved.name
            )
            import_ctx_hash = (
                _qml_module_import_ctx_hash(cfg_resolved, shared_resolved, sha_cache, sha_lock)
                if use_memo
                else ""
            )

            missed: list[tuple[Path, str, str]] = []
            for p in qml_files:
                p_res = p.resolve()
                rel = p_res.relative_to(root_resolved).as_posix()
                if not use_memo or memo_root is None:
                    missed.append((p_res, rel, ""))
                    continue
                f_sha = _sha256_file_cached(p_res, sha_cache, sha_lock)
                if f_sha is None:
                    missed.append((p_res, rel, ""))
                    continue
                key = hashlib.sha256(
                    "\0".join((
                        "runtime-v1",
                        auditor_bin_hash,
                        stubs_hash,
                        cfg_rel,
                        other_name,
                        import_ctx_hash,
                        rel,
                        f_sha,
                    )).encode("utf-8")
                ).hexdigest()
                memo_path = memo_root / f"rt-{key}.json"
                hit = False
                if memo_path.is_file():
                    try:
                        data = json.loads(memo_path.read_text(encoding="utf-8"))
                        if (
                            isinstance(data, dict)
                            and data.get("version") == 1
                            and data.get("mode") == "runtime"
                            and data.get("rel") == rel
                            and data.get("status") == 1
                            and data.get("created") == 1
                            and data.get("err") == ""
                            and isinstance(data.get("deps"), list)
                        ):
                            deps_ok = True
                            for pair in data["deps"]:
                                if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
                                    deps_ok = False
                                    break
                                dep_rel, exp_sha = pair
                                dep_path = (root_resolved / dep_rel).resolve()
                                if not is_within(dep_path, root_resolved):
                                    deps_ok = False
                                    break
                                if _sha256_file_cached(dep_path, sha_cache, sha_lock) != exp_sha:
                                    deps_ok = False
                                    break
                            if deps_ok:
                                statuses[rel] = (1, 1, "")
                                hit = True
                    except (OSError, ValueError):
                        hit = False
                if not hit:
                    missed.append((p_res, rel, key))

            if not missed:
                return statuses, violations

            rt_dir = td / f"rt-{idx}"
            rt_dir.mkdir(parents=True, exist_ok=True)
            rt_env = dict(env, HOME=str(rt_dir), XDG_RUNTIME_DIR=str(rt_dir))
            if use_memo and memo_root is not None:
                # Reuse Qt's content-checksummed .qmlc cache across runs so re-auditing shell.qml after a
                # 1-file edit only recompiles the edited file's bytecode.
                qmlcache_dir = memo_root / "qmlcache" / re.sub(r"[^A-Za-z0-9._-]", "_", cfg_rel)
                try:
                    qmlcache_dir.mkdir(parents=True, exist_ok=True)
                    rt_env.pop("QML_DISABLE_DISK_CACHE", None)
                    rt_env["XDG_CACHE_HOME"] = str(qmlcache_dir)
                except OSError:
                    pass
            r = subprocess.run(
                [str(bin_path), "--runtime", "-I", str(stubs), *[str(p) for p, _, _ in missed]],
                env=rt_env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if r.returncode != 0:
                raise AssertionError(f"qml_audit --runtime failed (rc={r.returncode}): {r.stderr[:400]}")

            obs_deps: dict[str, dict[str, str | None]] = {}
            bad_rels: set[str] = set()
            for line in r.stdout.splitlines():
                if line.startswith("STATUS\t"):
                    parts = line.split("\t", 4)
                    if len(parts) == 5:
                        _, src_s, st_s, cr_s, err_s = parts
                        rel = Path(src_s).resolve().relative_to(root_resolved).as_posix()
                        statuses[rel] = (int(st_s), int(cr_s), err_s)
                elif line.startswith("URL\t"):
                    parts = line.split("\t", 3)
                    if len(parts) != 4:
                        continue
                    _, src_s, dtype_s, url_s = parts
                    dtype = int(dtype_s)
                    parsed = urlparse(url_s)
                    if parsed.scheme.lower() != "file":
                        continue
                    target = Path(unquote(parsed.path)).resolve()
                    src_rel = Path(src_s).resolve().relative_to(root_resolved).as_posix()
                    if is_within(target, root_resolved):
                        dep_rel = target.relative_to(root_resolved).as_posix()
                        dmap = obs_deps.setdefault(src_rel, {})
                        if dep_rel not in dmap:
                            dmap[dep_rel] = _sha256_file_cached(target, sha_cache, sha_lock)
                    allowed_roots = (cfg_resolved, shared_resolved, td_resolved, Path("/usr"), Path("/lib"), Path("/lib64"))
                    if stable_stubs_resolved is not None:
                        allowed_roots = (*allowed_roots, stable_stubs_resolved)
                    if any(is_within(target, allowed) for allowed in allowed_roots):
                        continue
                    bad_rels.add(src_rel)
                    violations.append((Path(src_s), target, dtype, url_s))

            if use_memo and memo_root is not None:
                for _, rel, key in missed:
                    if not key or rel in bad_rels:
                        continue
                    if statuses.get(rel) != (1, 1, ""):
                        continue
                    deps_list = sorted([k, v] for k, v in obs_deps.get(rel, {}).items())
                    _atomic_write_json(
                        memo_root / f"rt-{key}.json",
                        {
                            "version": 1,
                            "mode": "runtime",
                            "rel": rel,
                            "status": 1,
                            "created": 1,
                            "err": "",
                            "deps": deps_list,
                        },
                    )
            return statuses, violations

        def _run_ast(cfg_resolved: Path, other_name: str, code_files: list[Path]) -> tuple[list[str], Counter[str]]:
            violations: list[str] = []
            counts: Counter[str] = Counter()
            cfg_rel = (
                cfg_resolved.relative_to(root_resolved).as_posix()
                if is_within(cfg_resolved, root_resolved)
                else cfg_resolved.name
            )
            mod_types_hash = (
                _qml_ast_module_types_hash(cfg_resolved, sha_cache, sha_lock, memo_root=memo_root)
                if use_memo
                else ""
            )

            missed: list[tuple[Path, str, str]] = []
            for p in code_files:
                p_res = p.resolve()
                rel = p_res.relative_to(root_resolved).as_posix()
                if not use_memo or memo_root is None:
                    missed.append((p_res, rel, ""))
                    continue
                f_sha = _sha256_file_cached(p_res, sha_cache, sha_lock)
                if f_sha is None:
                    missed.append((p_res, rel, ""))
                    continue
                file_allow = sorted(allow_by_file.get(rel, []))
                file_allow_hash = hashlib.sha256("\n".join(file_allow).encode("utf-8")).hexdigest()
                key = hashlib.sha256(
                    "\0".join((
                        "ast-v1",
                        auditor_bin_hash,
                        sinks_hash,
                        cfg_rel,
                        other_name,
                        mod_types_hash,
                        file_allow_hash,
                        rel,
                        f_sha,
                    )).encode("utf-8")
                ).hexdigest()
                memo_path = memo_root / f"ast-{key}.json"
                hit = False
                if memo_path.is_file():
                    try:
                        data = json.loads(memo_path.read_text(encoding="utf-8"))
                        if (
                            isinstance(data, dict)
                            and data.get("version") == 1
                            and data.get("mode") == "ast"
                            and data.get("rel") == rel
                            and isinstance(data.get("allow_hits"), dict)
                        ):
                            for ak, ac in data["allow_hits"].items():
                                if isinstance(ak, str) and isinstance(ac, int) and ac > 0:
                                    counts[ak] += ac
                            hit = True
                    except (OSError, ValueError):
                        hit = False
                if not hit:
                    missed.append((p_res, rel, key))

            if not missed:
                return violations, counts

            ra = subprocess.run(
                [
                    str(bin_path),
                    "--ast",
                    str(cfg_resolved),
                    other_name,
                    str(root_resolved),
                    str(sinks_tsv),
                    str(allow_tsv),
                    *[str(p) for p, _, _ in missed],
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            if ra.returncode not in (0, 1):
                raise AssertionError(f"qml_audit --ast crashed (rc={ra.returncode}): {ra.stderr[:400]}")

            missed_rels = {rel for _, rel, _ in missed}
            violated_rels: set[str] = set()
            module_level_violation = False
            hits_by_rel: dict[str, Counter[str]] = {}
            for line in ra.stdout.splitlines():
                if line.startswith("VIOLATION\t"):
                    v = line.split("\t", 1)[1]
                    violations.append(v)
                    v_rel = v.split(":", 1)[0]
                    if v_rel in missed_rels:
                        violated_rels.add(v_rel)
                    else:
                        module_level_violation = True
                elif line.startswith("ALLOW_HIT\t"):
                    hk = line.split("\t", 1)[1]
                    counts[hk] += 1
                    h_rel = hk.split("\t", 1)[0]
                    hits_by_rel.setdefault(h_rel, Counter())[hk] += 1

            if use_memo and memo_root is not None and not module_level_violation:
                for _, rel, key in missed:
                    if not key or rel in violated_rels:
                        continue
                    _atomic_write_json(
                        memo_root / f"ast-{key}.json",
                        {
                            "version": 1,
                            "mode": "ast",
                            "rel": rel,
                            "allow_hits": dict(hits_by_rel.get(rel, {})),
                        },
                    )
            return violations, counts

        rt_futs = []
        ast_futs = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            for idx, (cfg_dir, other_name, qml_files, code_files) in enumerate(configs):
                cfg_resolved = cfg_dir.resolve()
                if qml_files:
                    rt_futs.append(pool.submit(_run_runtime, idx, cfg_resolved, other_name, qml_files))
                if code_files:
                    ast_futs.append(pool.submit(_run_ast, cfg_resolved, other_name, code_files))
            for fut in rt_futs:
                st_map, rt_v = fut.result()
                runtime_statuses.update(st_map)
                runtime_violations.extend(rt_v)
            for fut in ast_futs:
                ast_v, cnts = fut.result()
                ast_violations.extend(ast_v)
                hit_counts.update(cnts)

        count_mismatches: list[str] = []
        for k, exp in sorted(expected_counts.items()):
            got = hit_counts.get(k, 0)
            if got != exp:
                count_mismatches.append(f"expected {exp}, got {got}: {k}")
        return runtime_violations, runtime_statuses, ast_violations, count_mismatches


def check_qmldir_file(qmldir_path: Path, cfg_resolved: Path) -> list[str]:
    errs: list[str] = []
    for lineno, raw_line in enumerate(qmldir_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        toks = line.split()
        if toks[0] in (
            "module", "classname", "plugin", "optional", "typeinfo",
            "depends", "import", "prefer", "designersupported",
        ):
            continue
        raw = toks[-1]
        scheme, target = resolve_qml_url(qmldir_path, raw)
        if scheme == "qrc":
            continue
        if scheme == "file" and target is not None and is_within(target, cfg_resolved):
            continue
        errs.append(f"{qmldir_path.name}:{lineno} escapes module: {raw!r} -> {target}")
    return errs


class RepoInvariantsTest(unittest.TestCase):
    def test_qml_sinks_inventory_up_to_date(self):
        """Machine-derived URL/nested/component sink inventory from /usr/lib/qt6/qml/**/*.qmltypes must match checked-in file."""
        if not QMLTYPES_ROOT.is_dir():
            self.skipTest(f"Qt6 QML types tree not installed at {QMLTYPES_ROOT}; cannot derive sink inventory")
        self.assertTrue(SINKS_INVENTORY_PATH.is_file(), f"missing {SINKS_INVENTORY_PATH}")
        checked_in = json.loads(SINKS_INVENTORY_PATH.read_text(encoding="utf-8"))
        live = derive_qml_sinks_inventory()
        self.assertIn("textDocument.source", live["nested_url_properties"])
        self.assertEqual(
            live,
            checked_in,
            "Machine-derived QML sink inventory differs from tests/qml_sinks_inventory.json",
        )

    def test_version_files_match(self):
        version = _read_repo_text(ROOT / "MacShell" / "VERSION").strip()
        self.assertRegex(version, SEMVER_RE, f"invalid MacShell/VERSION: {version!r}")

        about_raw = _read_repo_text(ROOT / "MacShell" / "AboutApp.qml")
        about_code = strip_qml_comments(about_raw)
        code_labels = re.findall(r"MacShell (\d+(?:\.\d+)+)", about_code)
        self.assertTrue(code_labels, "MacShell/AboutApp.qml missing 'MacShell <version>' display string")
        for found in code_labels:
            self.assertEqual(found, version, f"MacShell/AboutApp.qml display label ({found}) != MacShell/VERSION ({version})")

        first_raw = re.search(r"MacShell (\d+(?:\.\d+)+)", about_raw)
        self.assertIsNotNone(first_raw, "install.sh qml_ver pattern matched nothing in MacShell/AboutApp.qml")
        self.assertEqual(first_raw.group(1), version, f"first raw 'MacShell <ver>' in AboutApp.qml ({first_raw.group(1)}) != MacShell/VERSION ({version})")

    def test_assets_contain_no_code_files(self):
        code_suffixes = {".qml", ".js", ".mjs", ".frag", ".qsb"}
        for cfg_dir in (ROOT / "MacShell", ROOT / "MacLock"):
            assets_dir = cfg_dir / "assets"
            if not assets_dir.is_dir():
                continue
            asset_code = []
            for dirpath, _dirnames, filenames in os.walk(assets_dir):
                for name in filenames:
                    p = Path(dirpath) / name
                    if Path(name.lower()).suffix in code_suffixes or name.lower() == "qmldir":
                        asset_code.append(p.relative_to(cfg_dir).as_posix())
            self.assertEqual(asset_code, [], f"{cfg_dir.name}/assets must contain no code files: {asset_code}")

    def test_macshell_and_maclock_configs_isolated(self):
        shell_dir = ROOT / "MacShell"
        lock_dir = ROOT / "MacLock"
        for cfg in (shell_dir, lock_dir):
            entry = cfg / "shell.qml"
            self.assertTrue(entry.is_file() and not entry.is_symlink(), f"{entry} must be a regular file")

        def cfg_sources(cfg_dir, suffixes):
            out = []
            for dirpath, dirnames, filenames in os.walk(cfg_dir):
                at_top = Path(dirpath) == cfg_dir
                dirnames[:] = [d for d in dirnames if d != "shared" and not (at_top and d == "assets")]
                for name in filenames:
                    p = Path(dirpath) / name
                    if p.is_file() and not p.is_symlink() and p.suffix in suffixes:
                        out.append(p)
            return sorted(out)

        audit_configs = [
            (
                cfg_dir,
                other_name,
                cfg_sources(cfg_dir, (".qml",)),
                cfg_sources(cfg_dir, (".qml", ".js")),
            )
            for cfg_dir, other_name in ((shell_dir, "MacLock"), (lock_dir, "MacShell"))
        ]
        # The shared module is no longer under either config folder; audit it once so its sinks stay covered.
        shared_dir = ROOT / "shared"
        if shared_dir.is_dir():
            audit_configs.append((
                shared_dir,
                "MacShell",
                sorted(p for p in shared_dir.rglob("*.qml") if not p.is_symlink()),
                sorted(p for p in shared_dir.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix in (".qml", ".js")),
            ))
        runtime_violations, runtime_statuses, ast_violations, count_mismatches = run_qt_two_stage_audit(audit_configs)

        summary_parts: list[str] = []
        not_instantiated: list[str] = []
        for cfg_name in ("MacShell", "MacLock"):
            items = [(rel, st) for rel, st in sorted(runtime_statuses.items()) if rel.startswith(cfg_name + "/")]
            inst = [rel for rel, (st, cr, _) in items if (st, cr) == (1, 1)]
            resolved_only = [f"{rel} (status={st}, created={cr}): {err}" for rel, (st, cr, err) in items if (st, cr) != (1, 1)]
            summary_parts.append(f"{cfg_name}: {len(inst)}/{len(items)} instantiated ({len(resolved_only)} resolved-only)")
            not_instantiated.extend(resolved_only)
        print(
            f"\n[qml-runtime (supplement; isolation guarantee carried by qmltypes-derived positive-list AST)] "
            f"{'; '.join(summary_parts)} (LockScreen: primary+secondary)",
            file=sys.stderr,
            flush=True,
        )

        self.assertEqual(
            ast_violations,
            [],
            "Qt QQmlJS positive-list AST audit found violation(s):\n"
            + "\n".join(f"  {v}" for v in ast_violations),
        )
        self.assertEqual(
            count_mismatches,
            [],
            "Allowlist hit-count mismatch(es):\n"
            + "\n".join(f"  {m}" for m in count_mismatches),
        )

        for entry_rel in ("MacShell/shell.qml", "MacShell/ShellMain.qml", "MacLock/shell.qml"):
            self.assertIn(entry_rel, runtime_statuses, f"runtime audit missing entrypoint {entry_rel}")
            st, created, err = runtime_statuses[entry_rel]
            self.assertEqual((st, created), (1, 1), f"entrypoint {entry_rel} failed runtime instantiation (status={st}, created={created}): {err}")
        self.assertEqual(not_instantiated, [], "QML component(s) not instantiated:\n" + "\n".join(f"  {e}" for e in not_instantiated))
        self.assertEqual(
            runtime_violations,
            [],
            "QQmlEngine URL interceptor observed external local URL(s):\n"
            + "\n".join(f"  {src} -> {url} (resolved {tgt}, dtype={dt})" for src, tgt, dt, url in runtime_violations),
        )

    def test_macshell_and_maclock_filesystem_isolation(self):
        shell_dir = ROOT / "MacShell"
        lock_dir = ROOT / "MacLock"
        seen_inodes: dict[tuple[int, int], tuple[str, Path]] = {}
        pairs = ((shell_dir, lock_dir, "MacLock"), (lock_dir, shell_dir, "MacShell"))
        for src_dir, other_dir, other_name in pairs:
            src_resolved = src_dir.resolve()
            other_resolved = other_dir.resolve()
            for path in sorted(src_dir.rglob("*")):
                rel = path.relative_to(ROOT)
                if "shared" in path.relative_to(src_dir).parts:
                    continue
                if path.is_symlink():
                    target = path.readlink()
                    resolved = (path.parent / target).resolve()
                    if is_within(resolved, (ROOT / "shared").resolve()):
                        continue  # intentional shared-module symlink
                    self.assertNotIn(other_name, target.parts, f"symlink crosses configs: {rel} -> {target}")
                    self.assertFalse(is_within(resolved, other_resolved), f"symlink resolves into {other_name}: {rel} -> {target}")
                    self.assertTrue(is_within(resolved, src_resolved), f"symlink escapes {src_dir.name}: {rel} -> {target}")
                    continue
                if path.is_file():
                    st = path.stat()
                    key = (st.st_dev, st.st_ino)
                    prev = seen_inodes.get(key)
                    if prev is not None and prev[0] != src_dir.name:
                        self.fail(f"hardlinked file shared across configs: {prev[1]} and {rel}")
                    seen_inodes[key] = (src_dir.name, rel)

                if path.name == "qmldir" and path.is_file():
                    self.assertEqual(check_qmldir_file(path, src_resolved), [])
                    continue

                if path.suffix in (".qml", ".js"):
                    code = strip_qml_comments(_read_repo_text(path))
                    if other_name == "MacShell":
                        self.assertNotRegex(code, r"\bMacShell/", f"{rel} references MacShell/ path")
                    else:
                        self.assertNotRegex(
                            code,
                            r"\bMacLock/[^\s\"']+\.(?:qml|js|frag|qsb)\b",
                            f"{rel} references MacLock QML/JS/shader path",
                        )

    def test_qml_isolation_counterexample_corpus_and_positive_rule(self):
        R10_EXPECTED = {  # fixture -> violation message substring it must produce
            "r10_probe_a_computed_call.qml": "computed method call rejected",
            "r10_probe_a2_literal_bracket_call.qml": "setSource() rejected",
            "r10_probe_b_block_shadow.qml": "computed member assignment rejected",
            "r10_probe_c_for_of_rebind.qml": "computed member assignment rejected",
            # line of the alias, not the `id:` declaration (R11 Info 2)
            "r10_probe_d_wrapper/UseR10Stack.qml": "UseR10Stack.qml:4: aliased/non-allowlisted use of StackView id 'r10st'",
            "r10_probe_d2_inline_component.qml": "r10_probe_d2_inline_component.qml:6: aliased/non-allowlisted use of StackView id 'r10ist'",
            "r10_probe_d3_qmldir_alias/UseAliasStack.qml": "UseAliasStack.qml:4: aliased/non-allowlisted use of StackView id 'r10as'",
            "r10_probe_d4_multiarg_push.qml": "StackView.push(): non-literal expression rejected",
            "r10_probe_d5_regex_replace.qml": "StackView.replace(): non-literal expression rejected",
            "r10_p3_textdocument_source.qml": "textDocument.source",
            # R11 loosening (ternary args, plain locals in property blocks/callbacks) keeps these red
            "r11_probe_ternary_push.qml": "r11_probe_ternary_push.qml:7: StackView.push(): non-literal expression rejected (deny-by-default): r11u",
            "r11_probe_callback_rebind.qml": "r11_probe_callback_rebind.qml:9: StackView.push(): non-literal expression rejected (deny-by-default): r11u",
            "r11_probe_callback_shadow.qml": "r11_probe_callback_shadow.qml:8: StackView.push(): non-literal expression rejected (deny-by-default): r11u",
            # R12: the sink is bound to the receiver; page files without their own StackView are checked too
            "r12_probe_attached_view.qml": "r12_probe_attached_view.qml:12: StackView.push(): non-literal expression rejected (deny-by-default): page",
            "r12_probe_typed_property.qml": "r12_probe_typed_property.qml:5: StackView.push(): non-literal expression rejected (deny-by-default): page",
            "r12_probe_parent_push.qml": "r12_probe_parent_push.qml:4: StackView.push(): non-literal expression rejected (deny-by-default): page",
            "r12_probe_unqualified_push.qml": "r12_probe_unqualified_push.qml:4: StackView.push(): non-literal expression rejected (deny-by-default): page",
            "r12_probe_view_alias.qml": "r12_probe_view_alias.qml:4: aliased/non-allowlisted use of StackView.view rejected",
            # setSource is accepted only as `<Loader id>.setSource(Qt.resolvedUrl("<in-config literal>")[, { key: ... }])`
            "dx1_setsource_variable_url.qml": "setSource() rejected (deny-by-default): dxl.setSource(Qt.resolvedUrl(u), {})",
            "dx1_setsource_cross_config.qml": "dx1_setsource_cross_config.qml:2: setSource(): ",
            "dx1_setsource_plain_string.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_three_args.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_props_variable.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_props_method.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_props_computed_key.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_props_getter.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_props_url_sink.qml": "setSource() { source: ... }: non-literal expression rejected",
            "dx1_setsource_non_loader.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_shadowed_id.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_bare.qml": "forbidden identifier 'setSource' rejected",
            "dx1_setsource_bracket.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_two_url_args.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_outer_receiver.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_shadowed_qt_var.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_shadowed_qt_param.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_property_shadow.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_dup_id_component.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_subclass_override.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_props_nested.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_props_nested_cond.qml": "setSource() rejected (deny-by-default)",
            "dx1_setsource_props_dotted_key.qml": "setSource() rejected (deny-by-default)",
            "dx1_qt_shadow_source_assign.qml": "declaration of reserved name 'Qt' rejected",
        }
        """Regression corpus of every R3-R10 counterexample fixture + positive-list proof on generated unknown forms."""
        self.assertTrue(FIXTURES_DIR.is_dir(), f"missing fixture corpus dir {FIXTURES_DIR}")
        negative_ast_fixtures = [
            "r3_file_url.qml",
            "r3_abs_path.qml",
            "r4_mixed_case_file.qml",
            "r4_percent_escape.qml",
            "r4_concat_source.qml",
            "r5_unicode_escape.qml",
            "r5_binding_property_source.qml",
            "r5_imperative_resolved_url.qml",
            "r5_derived_inline_loader.qml",
            "r5_loader_setsource.qml",
            "r6_delayed_bracket_resolved.qml",
            "r6_state_propertychanges.qml",
            "r6_qt_bracket_create.qml",
            "r6_xhr_read.qml",
            "r6_fileview_dynamic.qml",
            "r6_shadowed_root_setsource.qml",
            "r7_qualified_binding.qml",
            "r7_generic_bracket_write.qml",
            "r7_alias_create_component.qml",
            "r7_owned_loader/UseOwnedLoader.qml",
            "r7_js_include/Helper.js",
            "r7_single_quote_import/ExtImport.js",
            "r7_lockscreen_alias_snippet.qml",
            "r8_v01_qt_alias.qml",
            "r8_v02_property_alias.qml",
            "r8_v03_object_assign.qml",
            "r8_v04_reflect_set.qml",
            "r8_v06_create_qml_object.qml",
            "r8_v08_inplace_add.qml",
            "r8_v09_destructuring.qml",
            "r8_v10_binding_on.qml",
            "r8_v11_property_action.qml",
            "r8_v13_eval_qt.qml",
            "r8_m1_same_line_allowlist.qml",
            "r8_m5_secondary_screen.qml",
            "r9_p1_assign_reuse.qml",
            "r9_p2_create_object_props.qml",
            "r9_p3_stackview_push.qml",
            "r9_p4_comp_assign_reuse.qml",
            # All R10 counterexamples (Probes A-D, their variants, P3 nested sink) and R11 probes
            *R10_EXPECTED,
        ]
        positive_controls = [
            "ctrl_local_relative.qml",
            "ctrl_qrc.qml",
            "r11_ctrl_stackview_nav.qml",  # normal StackView navigation (R11)
            "r12_ctrl_local_receivers.qml",  # local arrays/strings next to a StackView are no sink (R12)
            "dx1_ctrl_setsource_literal.qml",  # Loader / derived Loader setSource with a literal in-config URL
        ]

        generated_unknown_exprs = [
            'cond ? "../Glass.qml" : "../Glass.qml"',
            '(() => "../Glass.qml")()',
            '(0, "../Glass.qml")',
            'String("../Glass.qml")',
            'String.fromCharCode(46, 46, 47, 71, 46, 113, 109, 108)',
            'JSON.parse("\\"../Glass.qml\\"")',
            '`../${"Glass"}.qml`',
            '(["../Glass.qml"])[0]',
            '({ p: "../Glass.qml" }).p',
            'unknownHelper() || "../Glass.qml"',
            'unknownHelper() ?? "../Glass.qml"',
            'new String("../Glass.qml").valueOf()',
            'encodeURI("../Glass.qml")',
            '"../Glass.qml".trim()',
            '(function() { return "../Glass.qml"; })()',
        ]

        sinks_inv = derive_qml_sinks_inventory()
        with tempfile.TemporaryDirectory(prefix="qml-corpus-") as td_s:
            td = Path(td_s)
            bin_path = _compile_qml_audit(td)
            sinks_tsv = _write_sinks_tsv(td, sinks_inv)
            empty_tsv = td / "empty_allow.tsv"
            empty_tsv.write_text("", encoding="utf-8")
            stubs = td / "stubs"
            build_qml_stubs(stubs, td)
            shutil.copytree(FIXTURES_DIR / "contrib", td / "contrib")

            def make_mod(name: str) -> tuple[Path, Path]:
                root = td / name
                widgets = root / "widgets"
                widgets.mkdir(parents=True)
                (root / "Glass.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
                return root, widgets

            neg_root, neg_widgets = make_mod("NegMod")
            gen_root, gen_widgets = make_mod("GenMod")
            pos_root, pos_widgets = make_mod("PosMod")

            def run_cmd(cmd: list[str], run_env: dict[str, str] | None = None, timeout: int = 120) -> subprocess.CompletedProcess[str]:
                return subprocess.run(cmd, env=run_env, capture_output=True, text=True, timeout=timeout)

            def run_ast_batch(
                files: list[Path],
                *,
                cfg_dir: Path,
                other_name: str = "MacShell",
                repo_root: Path = td,
                allow_tsv: Path = empty_tsv,
            ) -> tuple[subprocess.CompletedProcess[str], dict[str, int], dict[str, list[str]]]:
                list_file = td / f"batch_{cfg_dir.name}.txt"
                list_file.write_text("\n".join(str(p.resolve()) for p in files) + "\n", encoding="utf-8")
                r = subprocess.run(
                    [
                        str(bin_path), "--ast-batch", str(cfg_dir.resolve()), other_name,
                        str(repo_root.resolve()), str(sinks_tsv), str(allow_tsv), str(list_file.resolve()),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                self.assertIn(r.returncode, (0, 1), f"qml_audit --ast-batch crashed (rc={r.returncode}): {r.stderr[:400]}")
                counts: dict[str, int] = {}
                viols: dict[str, list[str]] = {}
                for line in r.stdout.splitlines():
                    if line.startswith("RESULT\t"):
                        _, rel, cnt = line.split("\t", 2)
                        counts[rel] = int(cnt)
                    elif line.startswith("VIOLATION\t"):
                        v = line.split("\t", 1)[1]
                        viols.setdefault(v.split(":", 1)[0], []).append(v)
                return r, counts, viols

            # 1. All R3-R10 negative fixtures must fail RED
            neg_paths: list[Path] = []
            for rel in negative_ast_fixtures:
                src = FIXTURES_DIR / rel
                self.assertTrue(src.is_file(), f"missing fixture {rel}")
                dst = neg_widgets / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                if rel == "r7_owned_loader/UseOwnedLoader.qml":
                    shutil.copy2(FIXTURES_DIR / "r7_owned_loader/OwnedLoader.qml", dst.parent / "OwnedLoader.qml")
                if rel in ("r10_probe_d_wrapper/UseR10Stack.qml", "r10_probe_d3_qmldir_alias/UseAliasStack.qml"):
                    shutil.copy2(FIXTURES_DIR / "r10_probe_d_wrapper/R10Stack.qml", dst.parent / "R10Stack.qml")
                if rel == "r10_probe_d3_qmldir_alias/UseAliasStack.qml":
                    shutil.copy2(FIXTURES_DIR / "r10_probe_d3_qmldir_alias/qmldir", dst.parent / "qmldir")
                neg_paths.append(dst)

            # 1b. R10 ambiguous local type (file root Item vs inline StackView) is red in its own module root
            amb_root = td / "AmbMod"
            shutil.copytree(FIXTURES_DIR / "r10_probe_d6_ambiguous", amb_root)
            amb_cmd = [str(bin_path), "--ast", str(amb_root.resolve()), "MacShell", str(td.resolve()), str(sinks_tsv), str(empty_tsv), str((amb_root / "UseAmbType.qml").resolve())]

            # 1c. R10 Probe E: product LockScreen with an extra coverUrl source + Loader target must not match the real allowlist
            e_repo = td / "ProbeE"
            _copy_module_tree(ROOT / "MacLock", e_repo / "MacLock", (".qml", ".js", ".frag", ".qsb"))
            e_ls = e_repo / "MacLock" / "LockScreen.qml"
            e_src = e_ls.read_text(encoding="utf-8")
            old_cover = "    readonly property string coverUrl: localCoverUrl || trackArtUrl\n"
            old_cur = "        var cur = coverIdx === 0 ? coverA : coverB;\n"
            self.assertEqual((e_src.count(old_cover), e_src.count(old_cur)), (1, 1), "Probe E anchors moved in LockScreen.qml")
            e_src = e_src.replace(old_cover, old_cover.replace("trackArtUrl", "trackArtUrl || r10u") + '    property string r10u: ""\n')
            e_src = e_src.replace(old_cur, "        var cur = coverIdx === 0 ? r10ldE : coverB;\n")
            idx_e = e_src.rfind("}")
            e_ls.write_text(e_src[:idx_e] + '    Loader { id: r10ldE }\n}\n', encoding="utf-8")
            allow_lines, _ = load_and_validate_allowlist(ALLOWLIST_PATH)
            real_tsv = td / "real_allow.tsv"
            real_tsv.write_text("\n".join(allow_lines) + "\n", encoding="utf-8")
            probe_cmd = [str(bin_path), "--ast", str((e_repo / "MacLock").resolve()), "MacShell", str(e_repo.resolve()), str(sinks_tsv), str(real_tsv), str(e_ls.resolve())]

            # 2. Generated unseen expression forms at sensitive sinks + Qt value uses must ALL fail RED
            gen_paths: list[tuple[str, Path]] = []
            for idx, expr in enumerate(generated_unknown_exprs):
                gen_qml = gen_widgets / f"gen_unknown_{idx}.qml"
                gen_qml.write_text(f"import QtQuick\nItem {{ property bool cond: true; function unknownHelper() {{ return ''; }} Loader {{ source: {expr} }} }}\n", encoding="utf-8")
                gen_paths.append((f"generated unknown expr {expr!r}", gen_qml))
            for idx, snippet in enumerate([
                "function f() { return Qt; }",
                "function f(g) { g(Qt); }",
                "property var x: [Qt]",
                "property var x: ({ a: Qt })",
                "property var x: true ? Qt : null",
            ]):
                gen_qml = gen_widgets / f"gen_qt_use_{idx}.qml"
                gen_qml.write_text(f"import QtQuick\nItem {{ {snippet} }}\n", encoding="utf-8")
                gen_paths.append((f"generated Qt value use {snippet!r}", gen_qml))

            # 3. Allowlist schema + integrity checks
            bad_allow = td / "bad_allow.json"
            bad_allow.write_text(json.dumps([{"file": "MacLock/LockScreen.qml", "object_type": "Loader", "enclosing_scope": "<top>", "scope_sha256": "top", "target_type": "Loader", "kind": "BIND", "property": "source", "expr_sha256": "0" * 64, "rhs_deps_sha256": "none", "expected_count": 1}]))
            with self.assertRaises(AssertionError):
                load_and_validate_allowlist(bad_allow)
            if EXPECTED_ALLOWLIST_COUNT > 0:
                tampered = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))
                tampered.append({"file": "MacLock/LockScreen.qml", "object_type": "Loader", "enclosing_scope": "<top>", "scope_sha256": "top", "target_type": "Loader", "kind": "BIND", "property": "source", "expr_sha256": "0" * 64, "rhs_deps_sha256": "none", "expected_count": 1, "reason": "unpinned entry"})
                bad_allow.write_text(json.dumps(tampered, indent=2) + "\n")
                with self.assertRaises(AssertionError):
                    load_and_validate_allowlist(bad_allow, check_pinned_integrity=True)

            # 4. qmldir external redirect fixture must fail RED
            qmldir_dst = neg_widgets / "r5_qmldir" / "qmldir"
            qmldir_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(FIXTURES_DIR / "r5_qmldir" / "qmldir", qmldir_dst)
            self.assertTrue(check_qmldir_file(qmldir_dst, neg_root.resolve()), "r5_qmldir/qmldir was falsely GREEN")

            # 5. Positive controls must stay GREEN
            pos_paths: list[tuple[str, Path]] = []
            for rel in positive_controls:
                dst = pos_widgets / rel
                shutil.copy2(FIXTURES_DIR / rel, dst)
                pos_paths.append((f"positive control {rel}", dst))
            concat_ok = pos_widgets / "ctrl_pure_concat_local.qml"
            concat_ok.write_text('import QtQuick\nLoader { source: "../" + "Glass.qml" }\n', encoding="utf-8")
            pos_paths.append(("pure local literal concat", concat_ok))

            early_pool = ThreadPoolExecutor(max_workers=5)
            f_neg = early_pool.submit(run_ast_batch, neg_paths, cfg_dir=neg_root)
            f_amb = early_pool.submit(run_cmd, amb_cmd, None, 30)
            f_probe = early_pool.submit(run_cmd, probe_cmd, None, 30)
            f_gen = early_pool.submit(run_ast_batch, [p for _, p in gen_paths], cfg_dir=gen_root)
            f_pos = early_pool.submit(run_ast_batch, [p for _, p in pos_paths], cfg_dir=pos_root)
            # 5b. Real SettingsWindow.qml plus a StackView stays GREEN against the real allowlist (R11)
            sw_cmds: list[list[str]] = []
            for tag, extra in (("Ok", ""), ("Bad", "    function r11leak(u) { paneStack.push(u); }\n")):
                sw_repo = td / f"SwCtl{tag}"
                _copy_module_tree(ROOT / "MacShell", sw_repo / "MacShell", (".qml", ".js", ".frag", ".qsb"))
                sw = sw_repo / "MacShell" / "SettingsWindow.qml"
                sw_src = sw.read_text(encoding="utf-8").rstrip()
                self.assertTrue(sw_src.endswith("}"))
                sw.write_text(
                    sw_src[:-1] + "    StackView { id: paneStack; visible: false }\n" + extra + "}\n",
                    encoding="utf-8",
                )
                sw_cmds.append([
                    str(bin_path), "--ast", str((sw_repo / "MacShell").resolve()), "MacLock",
                    str(sw_repo.resolve()), str(sinks_tsv), str(real_tsv), str(sw.resolve()),
                ])

            # 5c. R12 sweep: a StackView in every product QML file adds no violation, since local arrays and strings are no sink
            sweep_repo = td / "Sweep"
            swept = 0
            for mod in ("MacShell", "MacLock"):
                _copy_module_tree(ROOT / mod, sweep_repo / mod, (".qml", ".js"), ignore_shared=True)
                if mod == "MacShell":  # R13: one-line root object and a comment after the last `}` must not break the sweep
                    for rel in ("r13_sweep_one_line.qml", "r13_sweep_trailing_comment.qml"):
                        shutil.copy2(FIXTURES_DIR / rel, sweep_repo / mod / rel)
                for qml in sorted((sweep_repo / mod).rglob("*.qml")):
                    if "shared" in qml.relative_to(sweep_repo / mod).parts:
                        continue
                    q_src = qml.read_text(encoding="utf-8")
                    end_brace = q_src.rfind("}")
                    self.assertGreater(end_brace, 0, qml)
                    qml.write_text(q_src[:end_brace] + "\n    StackView { id: r12nav; visible: false }\n" + q_src[end_brace:], encoding="utf-8")
                    swept += 1
            self.assertGreaterEqual(swept, 76)
            sweep_cmds: list[tuple[str, list[str]]] = []
            for mod, other in (("MacShell", "MacLock"), ("MacLock", "MacShell")):
                files = sorted(str(f.resolve()) for f in (sweep_repo / mod).rglob("*") if f.suffix in (".qml", ".js") and "shared" not in f.relative_to(sweep_repo / mod).parts)
                chunks: list[list[str]] = [files]
                if len(files) >= 20:
                    chunks = [[], []]
                    loads = [0, 0]
                    for f in sorted(files, key=lambda x: Path(x).stat().st_size, reverse=True):
                        idx = 0 if loads[0] <= loads[1] else 1
                        chunks[idx].append(f)
                        loads[idx] += Path(f).stat().st_size
                    chunks = [sorted(c) for c in chunks if c]
                for chunk in chunks:
                    sweep_cmds.append((
                        mod,
                        [str(bin_path), "--ast", str((sweep_repo / mod).resolve()), other, str(sweep_repo.resolve()), str(sinks_tsv), str(real_tsv), *chunk],
                    ))

            # 6. Runtime counterprobe (R8 #5): secondary-screen (!ls.isPrimary) alias-load inside LockScreen.qml
            lock_copy = td / "MacLockRun"
            _copy_module_tree(ROOT / "MacLock", lock_copy, (".qml", ".js", ".frag", ".qsb", ".py", ".sh", ".lua", ".otf", ".ttf"))
            ls_file = lock_copy / "LockScreen.qml"
            ls_orig = ls_file.read_text(encoding="utf-8")
            idx = ls_orig.rfind("}")
            inject = (
                '\n    QtObject { Component.onCompleted: if (!ls.isPrimary) { const q = Qt; '
                'var c = q.createComponent(["../contrib/r8fixture/", "Shared", ".qml"].join("")); if (c) c.createObject(ls); } }\n}\n'
            )
            ls_file.write_text(ls_orig[:idx] + inject, encoding="utf-8")
            env = {
                "PATH": "/usr/lib/qt6/bin:/usr/bin:/bin",
                "HOME": str(td),
                "XDG_RUNTIME_DIR": str(td),
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QUICK_BACKEND": "software",
                "QML_DISABLE_DISK_CACHE": "1",
            }
            runtime_cmd = [str(bin_path), "--runtime", "-I", str(stubs), str((lock_copy / "shell.qml").resolve())]

            neg_r, neg_counts, neg_viols = f_neg.result()
            amb_r = f_amb.result()
            probe_r = f_probe.result()
            gen_r, gen_counts, _ = f_gen.result()
            pos_r, pos_counts, _ = f_pos.result()
            early_pool.shutdown()

            for rel in negative_ast_fixtures:
                rel_path = (neg_widgets / rel).relative_to(td).as_posix()
                self.assertGreater(neg_counts.get(rel_path, 0), 0, f"counterexample fixture {rel} was falsely GREEN! stdout={neg_r.stdout}")
                self.assertIn("VIOLATION\t", neg_r.stdout)
                if rel in R10_EXPECTED:
                    self.assertTrue(
                        any(R10_EXPECTED[rel] in v for v in neg_viols.get(rel_path, [])),
                        f"{rel} red for the wrong reason: {neg_viols.get(rel_path, [])}",
                    )
            self.assertEqual(amb_r.returncode, 1, f"ambiguous local type was falsely GREEN! stdout={amb_r.stdout}")
            self.assertIn("'AmbType' resolves to more than one root type", amb_r.stdout)
            self.assertEqual(probe_r.returncode, 1, f"Probe E was falsely GREEN! stdout={probe_r.stdout}")
            self.assertIn("cur.source =: non-literal assignment rejected", probe_r.stdout)
            for label, gen_qml in gen_paths:
                rel_path = gen_qml.relative_to(td).as_posix()
                self.assertGreater(gen_counts.get(rel_path, 0), 0, f"{label} was falsely GREEN! stdout={gen_r.stdout}")
            self.assertEqual(pos_r.returncode, 0, f"positive controls failed! stdout={pos_r.stdout}\nstderr={pos_r.stderr}")
            for label, p in pos_paths:
                rel_path = p.relative_to(td).as_posix()
                self.assertIn(rel_path, pos_counts, f"{label} missing from batch result! stdout={pos_r.stdout}")
                self.assertEqual(pos_counts.get(rel_path, 0), 0, f"{label} failed! stdout={pos_r.stdout}\nstderr={pos_r.stderr}")
            self.assertNotIn("VIOLATION\t", pos_r.stdout)

            with ThreadPoolExecutor(max_workers=8) as pool:
                f_sws = [pool.submit(run_cmd, cmd) for cmd in sw_cmds]
                f_sweeps = [(mod, pool.submit(run_cmd, cmd)) for mod, cmd in sweep_cmds]
                f_rt = pool.submit(run_cmd, runtime_cmd, env, 60)
                sw_ok, sw_bad = [f.result() for f in f_sws]
                sweep_results = [(mod, f.result()) for mod, f in f_sweeps]
                rr = f_rt.result()

            self.assertEqual(sw_ok.returncode, 0, f"SettingsWindow + StackView control failed! stdout={sw_ok.stdout}")
            self.assertEqual(sw_bad.returncode, 1, f"SettingsWindow twin with dynamic push was falsely GREEN! stdout={sw_bad.stdout}")
            self.assertEqual(sw_bad.stdout.count("VIOLATION\t"), 1, sw_bad.stdout)
            self.assertIn("StackView.push(): non-literal expression rejected (deny-by-default): u", sw_bad.stdout)
            for mod, r_sweep in sweep_results:
                self.assertEqual(r_sweep.returncode, 0, f"R12 sweep ({mod}) is red! stdout={r_sweep.stdout}")
                self.assertNotIn("VIOLATION\t", r_sweep.stdout)
            self.assertEqual(rr.returncode, 0, f"runtime counterprobe crashed: {rr.stderr[:400]}")
            self.assertIn("contrib/r8fixture/Shared.qml", rr.stdout)

    def test_maclock_does_not_hot_reload(self):
        """MacLock holds the session lock, so a half-edited config must never be reloaded under it.

        This used to be a prose comment next to `settings.watchFiles: false`; the check makes the
        constraint impossible to drop silently (Phase 3: a constraint comment becomes a test).
        """
        code = strip_qml_comments(_read_repo_text(ROOT / "MacLock" / "shell.qml"))
        self.assertRegex(code, r"\bsettings\.watchFiles:\s*false\b",
                         "MacLock/shell.qml must set settings.watchFiles: false (no hot reload under the lock)")

    def test_self_fading_overlays_skip_hyprland_layer_fade(self):
        """M27-B4: an overlay that stays mapped until its own QML fade ends gets no_anim (Hyprland's fade would multiply
        with it); an overlay without its own animation keeps Hyprland's fade, its only one."""
        shell = strip_qml_comments(_read_repo_text(ROOT / "MacShell" / "ShellMain.qml"))
        m = re.search(r"name = \"macshell-overlay-noanim\", match = \{ namespace = \"([^\"]+)\" \}, no_anim = true", shell)
        self.assertIsNotNone(m, "shell.qml must register the macshell-overlay-noanim layer rule")
        rule = re.compile(m.group(1))
        self.assertIn("macshell_overlay_rule = macshell_overlay_rule or ", shell, "the start-up registration must be idempotent")
        self.assertRegex(shell, r'"configreloaded"\) overlayRuleReload\.restart\(\)', "the rule must come back after a Hyprland reload")
        # windows whose `visible` (or `readonly property bool shown` feeding `visible`) waits for their own fade-out (`... || panel.opacity > 0`)
        self_fading = set()
        for f in sorted((ROOT / "MacShell").glob("*.qml")):
            for chunk in strip_qml_comments(_read_repo_text(f)).split("PanelWindow {")[1:]:
                ns = re.search(r'WlrLayershell\.namespace:\s*"([^"]+)"', chunk)
                vis = re.search(r"^\s*(?:readonly\s+property\s+bool\s+shown|visible):(.*)$", chunk, re.M)
                if ns and vis and re.search(r"\.opacity\s*>", vis.group(1)):
                    self_fading.add(ns.group(1))
        self.assertGreaterEqual(self_fading, {"macosd", "macswitch", "macwall", "macshell-clock-alert"})
        for ns in sorted(self_fading):
            self.assertTrue(rule.fullmatch(ns), f"{ns} fades itself and needs no_anim")
        for ns in ("macforcequit", "macactivity", "macquicklook", "macpolkit", "macquicknote", "maccapturebar", "macthumb",
                   "macdock", "macbar", "macmc", "macshell-minimize"):
            self.assertFalse(rule.search(ns), f"{ns} must keep Hyprland's layer fade (or has its own rule)")

    def test_greeter_launch_no_login_shell(self):
        greeter = strip_qml_comments(_read_repo_text(ROOT / "MacGreeter" / "shell.qml"))
        fn_src = extract_js_function(greeter, "launchSession")
        harness = (
            "const calls = [];\n"
            "const Quickshell = { execDetached() {} };\n"
            "const Greetd = { launch(cmd, env) { calls.push({ cmd, env }); } };\n"
            "const stateRoot = '/tmp/greeter-state', loginUser = 'alice';\n"
            "const sessions = [{ name: 'Hyprland', exec: 'Hyprland' }, { name: 'Sway', exec: '/usr/bin/sway %u' }];\n"
            "let sessionIdx = 0;\n"
            f"{fn_src}\n"
            "launchSession();\n"
            "sessionIdx = 1;\n"
            "launchSession();\n"
            "console.log(JSON.stringify(calls));\n"
        )
        r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, check=True, timeout=20)
        calls = json.loads(r.stdout)
        self.assertEqual(len(calls), 2)
        for entry, expected in zip(calls, ("start-hyprland", "/usr/bin/sway")):
            err = verify_greeter_launch_allowlist(entry["cmd"], expected)
            self.assertIsNone(err, f"Greetd.launch rejected: {err}")
        self.assertNotIn("%u", " ".join(calls[1]["cmd"]))

        self.assertIsNotNone(verify_greeter_launch_allowlist(["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland &\n /bin/bash -lc \"shopt -q login_shell\" >>\"$HOME/.cache/macshell-session.log\" 2>&1'"], "start-hyprland"))
        self.assertIsNotNone(verify_greeter_launch_allowlist(["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland \"$\\\n(printf r7Marker)\" >>\"$HOME/.cache/macshell-session.log\" 2>&1'"], "start-hyprland"))
        m3_inner = "mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland $'\\'' & touch \"$HOME/r8GreetMarker\" ; : \\' >>\"$HOME/.cache/macshell-session.log\" 2>&1"
        self.assertIsNotNone(verify_greeter_launch_allowlist(["sh -c '" + m3_inner.replace("'", "'\\''") + "'"], "start-hyprland"))
        self.assertIsNotNone(verify_greeter_launch_allowlist(["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland $\"foo\" >>\"$HOME/.cache/macshell-session.log\" 2>&1'"], "start-hyprland"))
        self.assertIsNotNone(verify_greeter_launch_allowlist(["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec env -iu start-hyprland touch \"$HOME/r9GreetMarker\" >>\"$HOME/.cache/macshell-session.log\" 2>&1'"], "start-hyprland"))
        self.assertIsNotNone(verify_greeter_launch_allowlist(["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec env FOO=1 start-hyprland >>\"$HOME/.cache/macshell-session.log\" 2>&1'"], "start-hyprland"))
        self.assertIsNone(verify_greeter_launch_allowlist(["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland \"arg|pipe\" >>\"$HOME/.cache/macshell-session.log\" 2>&1'"], "start-hyprland"))

    def test_no_stale_config_name_in_shipped_sources(self):
        """Shipped QML/installer must not tell users to run the old `macbar`/`macdock` config or install into its dir.

        The concrete config is MacShell (install.sh NAME/DEST); `macbar`/`macdock` survive only as layer namespaces.
        Commit 926af85 fixed the help texts but left the file header blocks at `qs -c macbar`.
        """
        stale = re.compile(r"(?:qs\s+-c\s+mac(?:bar|dock)\b)|(?:quickshell/mac(?:bar|dock)/)")
        offenders: list[str] = []
        for rel in git_paths("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "MacShell", "MacLock", "MacGreeter", "MacInstaller", "compat"):
            if not rel.endswith(".qml"):
                continue
            path = ROOT / rel
            if path.is_symlink():
                continue
            for no, line in enumerate(_read_repo_text(path).splitlines(), 1):
                if not stale.search(line):
                    continue
                # `remove your separate qs -c macdock autostart` is a historical note, not an instruction
                if "remove your separate" in line or "autostart" in line:
                    continue
                offenders.append(f"{rel}:{no}: {line.strip()}")
        self.assertEqual(offenders, [], "stale macbar/macdock config name (the config is MacShell):\n" + "\n".join(offenders))

    def test_i18n_key_parity_and_version_labels(self):
        """es/ru must cover the same keys, no duplicate JSON keys, and every visible version label matches VERSION.

        Fix c8f6287 removed duplicates and back-filled ru keys; 9c742a9 bumped a stale translated version string.
        Both drifts reappeared until now (es had 18 keys ru lacked, MacInstaller/lang/es carried 0.4.3 at VERSION 0.5.3).
        """
        version = _read_repo_text(ROOT / "MacShell" / "VERSION").strip()

        def js_object_keys(src: str) -> list[str]:
            # keys of the single `var strings = {...}` object, in file order
            body = re.search(r"var\s+strings\s*=\s*\{(.*?)\n\};", src, re.S)
            self.assertIsNotNone(body, "lang file missing `var strings = { ... };`")
            return [json.loads('"' + m.group(1) + '"') for m in re.finditer(r'"((?:\\.|[^"\\])*)"\s*:', body.group(1))]

        dup_reports: list[str] = []
        parity_reports: list[str] = []
        version_reports: list[str] = []
        for base in ("shared/lang",):
            es = js_object_keys(_read_repo_text(ROOT / base / "es.js"))
            ru = js_object_keys(_read_repo_text(ROOT / base / "ru.js"))
            for lang, keys in (("es", es), ("ru", ru)):
                dups = sorted({k for k in keys if keys.count(k) > 1})
                if dups:
                    dup_reports.append(f"{base}/{lang}.js duplicate keys: {dups}")
            only_es = [k for k in es if k not in set(ru)]
            only_ru = [k for k in ru if k not in set(es)]
            if only_es or only_ru:
                parity_reports.append(f"{base}: es-only={only_es} ru-only={only_ru}")
            for lang, keys in (("es", es), ("ru", ru)):
                for k in keys:
                    m = re.fullmatch(r"Version (\d+\.\d+\.\d+) • Hyprland • Quickshell", k)
                    if m and m.group(1) != version:
                        version_reports.append(f"{base}/{lang}.js version key {m.group(1)} != VERSION {version}")

        # the Settings window shows a translated literal whose key must also match VERSION
        sw = _read_repo_text(ROOT / "MacShell" / "SettingsWindow.qml")
        for m in re.finditer(r'I18n\.tr\("Version (\d+\.\d+\.\d+)', sw):
            if m.group(1) != version:
                version_reports.append(f"MacShell/SettingsWindow.qml version label {m.group(1)} != VERSION {version}")
        about = _read_repo_text(ROOT / "MacShell" / "AboutApp.qml")
        for m in re.finditer(r"MacShell (\d+\.\d+\.\d+)", about):
            if m.group(1) != version:
                version_reports.append(f"MacShell/AboutApp.qml version label {m.group(1)} != VERSION {version}")

        self.assertEqual(dup_reports, [], "duplicate translation keys:\n" + "\n".join(dup_reports))
        self.assertEqual(parity_reports, [], "es/ru key drift:\n" + "\n".join(parity_reports))
        self.assertEqual(version_reports, [], "stale version label:\n" + "\n".join(version_reports))

    def test_no_bash_read_p_in_sh_commands(self):
        """Generated `sh -c` prompts must not use `read -p` (a Bash extension; dash rejects it).

        Commit e6ce4a1 fixed MacBar/MacDock and added a test for them, but MacInstaller/shell.qml kept a `read -r -p`.
        """
        offenders: list[str] = []
        pattern = re.compile(r"read\s+(?:-[A-Za-z]+\s+)*-p\b")
        top_dirs: list[str] = []
        top_qml_files: list[str] = []
        for entry in sorted(os.scandir(ROOT), key=lambda e: e.name):
            if entry.name.startswith(".") or entry.name in (".git", ".cache", "__pycache__", "node_modules"):
                continue
            if entry.is_dir(follow_symlinks=False):
                top_dirs.append(entry.name)
            elif entry.is_file(follow_symlinks=False) and entry.name.endswith(".qml"):
                top_qml_files.append(entry.name)
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", *top_dirs, *top_qml_files,
        ):
            if not rel.endswith(".qml"):
                continue
            path = ROOT / rel
            if path.is_symlink():
                continue
            for no, line in enumerate(_read_repo_text(path).splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{rel}:{no}: {line.strip()}")
        self.assertEqual(offenders, [], "`read -p` is Bash-only and fails under `sh` (dash):\n" + "\n".join(offenders))

    def test_hyprland_fullscreen_uses_bitmask(self):
        """Hyprland client `fullscreen` is a bitmask (1=maximized, 2=fullscreen, 3=both), never exact == 1 or == 2.

        Item 418 fixed WindowDecor.qml and WindowMgmt.qml from `fullscreen === 2` to `(fullscreen & 2) !== 0`,
        while MacBar.qml (`fsMode === 2` / `fsMode === 1`) and screenshot-search.py (`== 2`) kept exact checks.
        """
        pat = re.compile(
            r"(?:(?:\.fullscreen|\bfsMode)\s*[!=]==?\s*[12]\b|"
            r"fullscreen[\"'][^\n]*\)\s*[!=]=\s*[12]\b)"
        )
        offenders: list[str] = []
        for rel in git_paths("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "MacShell", "MacLock", "MacGreeter", "MacInstaller", "contrib"):
            if not rel.endswith((".qml", ".js", ".py")):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            text = _read_repo_text(path)
            if rel.endswith((".qml", ".js")):
                text = strip_qml_comments(text)
            for no, line in enumerate(text.splitlines(), 1):
                if pat.search(line):
                    offenders.append(f"{rel}:{no}: {line.strip()}")
        self.assertEqual(
            offenders,
            [],
            "Hyprland `fullscreen` is a bitmask (1=maximized, 2=fullscreen, 3=both); "
            "use `(v & 2) !== 0` / `(v & 1) !== 0` (Python: `(v & 2) != 0`) instead of exact == 1 or == 2:\n"
            + "\n".join(offenders),
        )

    def test_no_unused_qml_imports(self):
        """Shipped QML files must not carry unused JS, directory, or QML module imports.

        Extracted MacBar panels (b78672b, Item 460) copied all 24-25 MacBar imports verbatim, leaving
        hundreds of dead imports across the codebase.
        """
        offenders: list[str] = []
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell", "shared", "MacLock", "MacGreeter", "MacInstaller",
        ):
            if not rel.endswith(".qml"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            lines = _read_repo_text(path).splitlines()
            imports: list[tuple[int, str]] = []
            body_lines: list[str] = []
            in_header = True
            in_block_comment = False
            for no, line in enumerate(lines, 1):
                s = line.strip()
                if in_header:
                    if in_block_comment:
                        if "*/" in s:
                            in_block_comment = False
                        body_lines.append("")
                        continue
                    if not s or s.startswith("//") or s.startswith("pragma "):
                        body_lines.append("")
                        continue
                    if s.startswith("/*"):
                        if "*/" not in s:
                            in_block_comment = True
                        body_lines.append("")
                        continue
                    m_imp = re.match(r"^import\s+(.+?)(?:\s*//.*)?$", s)
                    if m_imp:
                        imports.append((no, m_imp.group(1).strip()))
                        body_lines.append("")
                        continue
                    in_header = False
                body_lines.append(line)
            body = strip_qml_comments_and_strings("\n".join(body_lines))
            idents = set(re.findall(r"(?<![.\w$])([A-Za-z_]\w*)\b", body))
            for no, imp in imports:
                m_as = re.search(r"\bas\s+([A-Za-z_]\w*)$", imp)
                if m_as:
                    if m_as.group(1) not in idents:
                        offenders.append(f"{rel}:{no}: unused import: import {imp}")
                    continue
                m_dir = re.match(r'^"([^"]+)"$', imp)
                if m_dir:
                    rel_dir = (path.parent / m_dir.group(1)).resolve()
                    if rel_dir.is_dir():
                        comps = {p.stem for p in rel_dir.glob("*.qml")}
                        if not (comps & idents):
                            offenders.append(f"{rel}:{no}: unused import: import {imp}")
                    continue
                mod = imp.split()[0]
                if mod == "QtQuick":
                    continue
                exports = qml_module_exports(mod)
                if exports and not (exports & idents):
                    offenders.append(f"{rel}:{no}: unused import: import {imp}")
        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} unused QML import(s):\n" + "\n".join(offenders),
        )

    def test_no_raw_file_url_or_bare_encode_uri(self):
        """Local paths must become file:// URLs through shared/FileUrl.js, never raw `"file://" +` or bare `encodeURI(...)`.

        Raw `"file://" + path` breaks on spaces, `#`, `%`, `?`; bare `encodeURI(path)` leaves `#` and `?`
        unencoded (truncating filenames as URL fragments/queries). Consolidating onto shared/FileUrl.js also
        eliminates the 8+ duplicated fileUrl helpers across MacShell, MacLock, MacGreeter, and MacInstaller.
        """
        file_url_js = ROOT / "shared" / "FileUrl.js"
        self.assertTrue(file_url_js.is_file(), "canonical shared/FileUrl.js must exist")

        raw_file_re = re.compile(r"""["']file://["']\s*\+""")
        bare_encode_re = re.compile(r"\bencodeURI\s*\(")
        offenders: list[str] = []
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell", "shared", "MacLock", "MacGreeter", "MacInstaller",
        ):
            if not rel.endswith((".qml", ".js")) or rel == "shared/FileUrl.js":
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            cleaned = strip_qml_comments(_read_repo_text(path))
            for no, line in enumerate(cleaned.splitlines(), 1):
                if raw_file_re.search(line):
                    offenders.append(f"{rel}:{no}: raw file:// concatenation (use shared/FileUrl.js): {line.strip()}")
                elif bare_encode_re.search(line):
                    offenders.append(f"{rel}:{no}: direct encodeURI() (use shared/FileUrl.js): {line.strip()}")
        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} raw file:// or bare encodeURI() site(s):\n" + "\n".join(offenders),
        )

        # Behavioral check on shared/FileUrl.js
        src = re.sub(r"^\s*\.(?:pragma|import)\b.*$", "", _read_repo_text(file_url_js), flags=re.M)
        harness = (
            src
            + "\nconst assert = require('node:assert/strict');\n"
            + "assert.equal(fromPath(''), '');\n"
            + "assert.equal(fromPath(undefined), '');\n"
            + "assert.equal(fromPath('relative/img.png'), '');\n"
            + "assert.equal(fromPath('file:///already/encoded%20path.png'), 'file:///already/encoded%20path.png');\n"
            + "assert.equal(fromPath('/home/leon/My Wallpapers/50% #1?v=2.jpg'), 'file:///home/leon/My%20Wallpapers/50%25%20%231%3Fv=2.jpg');\n"
            + "for (const p of ['/tmp/a.qml', '/tmp/a.js', '/tmp/a.mjs', '/tmp/a.frag', '/tmp/a.qsb', '/tmp/A.QML', '/tmp/a.qml?v=1', '/tmp/a.js#x', '/tmp/a.qml/', 'file:///tmp/a.qml/', 'file:///tmp/evil.%71ml', 'file:///tmp/evil%2eqml', 'file:///tmp/evil.qml%3Fv=1', 'file:///tmp/evil.qml%23x', 'file:///tmp/evil%252eqml', 'file:///tmp/evil%GG.qml']) assert.equal(fromPath(p), '', p);\n"
            + "for (const p of ['file:///tmp/evil%00.qml', 'file:///tmp/a%00.png', '/tmp/a%00.png', 'file:///tmp/a%2500.png']) assert.equal(fromPath(p), '', p);\n"
            + "assert.equal(fromPath('file:///tmp/a' + String.fromCharCode(0) + '.png'), '');\n"
            + "assert.equal(fromPath('/tmp/a' + String.fromCharCode(0) + '.png'), '');\n"
            + "assert.equal(fromPath('file:///tmp/100%25.png'), 'file:///tmp/100%25.png');\n"
            + "assert.equal(fromPath('/tmp/a.qml.png'), 'file:///tmp/a.qml.png');\n"
            + "assert.equal(fromPathOrUrl(''), '');\n"
            + "assert.equal(fromPathOrUrl('https://example.com/art.jpg'), 'https://example.com/art.jpg');\n"
            + "assert.equal(fromPathOrUrl('/tmp/a #b?c.png'), 'file:///tmp/a%20%23b%3Fc.png');\n"
        )
        r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, f"shared/FileUrl.js behavioral check failed:\n{r.stderr}")

    def test_liquidglass_shader_pad_and_src_offset(self):
        """Every liquidglass.frag consumer must use shared/LiquidGlass.js SHADER_PAD and srcOffsetX/Y.

        Prevents duplicating the 10px shader pad constant across GGlass/WidgetGlass/GlassSlab/LGlass/MacDock/MacLock
        and prevents forgetting the `- pad` shift on `srcOffset` (the regression commit 6a322fc had to patch).
        """
        lg_js = ROOT / "shared" / "LiquidGlass.js"
        self.assertTrue(lg_js.is_file(), "canonical shared/LiquidGlass.js must exist")

        # Behavioral check on shared/LiquidGlass.js
        src = re.sub(r"^\s*\.(?:pragma|import)\b.*$", "", _read_repo_text(lg_js), flags=re.M)
        harness = (
            src
            + "\nconst assert = require('node:assert/strict');\n"
            + "assert.equal(SHADER_PAD, 10);\n"
            + "assert.equal(srcOffsetX(100, 0), 90);\n"
            + "assert.equal(srcOffsetY(200, 0), 190);\n"
            + "assert.equal(srcOffsetX(100, 40), 50);\n"
            + "assert.equal(srcOffsetY(200, 50), 140);\n"
            + "assert.equal(srcOffsetX(100, 20, 30), 50);\n"
            + "assert.equal(srcOffsetY(200, 20, 30), 150);\n"
            + "assert.equal(srcOffsetX(SHADER_PAD + 72, 0, SHADER_PAD), 72);\n"
        )
        r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, f"shared/LiquidGlass.js behavioral check failed:\n{r.stderr}")

        consumers: set[str] = set()
        offenders: list[str] = []
        hardcoded_pad_re = re.compile(r"\b(?:pad|padPx|p)\s*:\s*(?:[^;\n]*:\s*)?10\b")
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell", "shared", "MacLock", "MacGreeter", "MacInstaller",
        ):
            if not rel.endswith(".qml"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            cleaned = strip_qml_comments(_read_repo_text(path))
            if not (re.search(r"\bproperty\s+real\s+pad\s*:", cleaned) and re.search(r"\bproperty\s+vector2d\s+srcOffset\s*:", cleaned)):
                continue
            consumers.add(rel)
            expected_imp = 'import "LiquidGlass.js" as LiquidGlass' if rel.startswith("shared/") else 'import "shared/LiquidGlass.js" as LiquidGlass'
            if expected_imp not in cleaned:
                offenders.append(f"{rel}: missing `{expected_imp}`")
            if "LiquidGlass.SHADER_PAD" not in cleaned:
                offenders.append(f"{rel}: must derive shader pad from `LiquidGlass.SHADER_PAD`")
            for no, line in enumerate(cleaned.splitlines(), 1):
                if hardcoded_pad_re.search(line):
                    offenders.append(f"{rel}:{no}: hardcoded 10px shader pad (use LiquidGlass.SHADER_PAD): {line.strip()}")
            if "LiquidGlass.srcOffsetX(" not in cleaned or "LiquidGlass.srcOffsetY(" not in cleaned:
                offenders.append(f"{rel}: `srcOffset` must use `LiquidGlass.srcOffsetX(...)` and `LiquidGlass.srcOffsetY(...)` so `- pad` cannot be dropped")

        expected_consumers = {
            "MacShell/GGlass.qml",
            "MacShell/WidgetGlass.qml",
            "MacShell/LGlass.qml",
            "MacShell/DockGlass.qml",
            "shared/GlassSlab.qml",
            "MacLock/Glass.qml",
        }
        self.assertGreaterEqual(consumers, expected_consumers, f"missing expected liquidglass consumers: {expected_consumers - consumers}")
        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} liquidglass shader pad / srcOffset violation(s):\n" + "\n".join(offenders),
        )

    def test_hyprctl_batch_uses_shared_splitter(self):
        """Every shipped QML/JS consumer of `hyprctl --batch` must parse via shared/BatchSplit.js (`BatchSplit.split(...)`).

        hyprctl's separator between batched JSON arrays varies across versions (e.g. `]\\n[` vs `]\\n\\n\\n[` on 0.57.0)
        and window titles can contain literal brackets; manual `indexOf("\\n\\n\\n[")` / `indexOf("]\\n[")` splitters
        are brittle and forbidden.
        """
        batch_js = ROOT / "shared" / "BatchSplit.js"
        self.assertTrue(batch_js.is_file(), "canonical shared/BatchSplit.js must exist")

        batch_call_re = re.compile(r"""["']hyprctl["']\s*,\s*["']--batch["']|\bhyprctl\s+--batch\b""")
        manual_split_re = re.compile(r"""\.indexOf\s*\(\s*["']\]?(?:\\n)+\[""")
        consumers: set[str] = set()
        offenders: list[str] = []

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell", "shared", "MacLock", "MacGreeter", "MacInstaller",
        ):
            if not rel.endswith((".qml", ".js")) or rel == "shared/BatchSplit.js":
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            cleaned = strip_qml_comments(_read_repo_text(path))
            for no, line in enumerate(cleaned.splitlines(), 1):
                if manual_split_re.search(line):
                    offenders.append(
                        f"{rel}:{no}: manual hyprctl --batch splitter forbidden (use shared/BatchSplit.js BatchSplit.split(...)): {line.strip()}"
                    )
            if not batch_call_re.search(cleaned):
                continue
            consumers.add(rel)
            prefix = ".import" if rel.endswith(".js") else "import"
            imp_path = "BatchSplit.js" if rel.startswith("shared/") else "shared/BatchSplit.js"
            expected_imp = f'{prefix} "{imp_path}" as BatchSplit'
            if expected_imp not in cleaned:
                offenders.append(f"{rel}: missing `{expected_imp}` (use shared/BatchSplit.js)")
            if "BatchSplit.split(" not in cleaned:
                offenders.append(f"{rel}: hyprctl --batch consumer must parse output via `BatchSplit.split(...)` from shared/BatchSplit.js")

        expected_consumers = {
            "MacShell/MacBar.qml",
            "MacShell/MissionControl.qml",
            "MacShell/ShellMain.qml",
        }
        self.assertGreaterEqual(
            consumers,
            expected_consumers,
            f"missing expected hyprctl --batch consumers: {expected_consumers - consumers}",
        )
        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} hyprctl --batch splitter violation(s) (must use shared/BatchSplit.js):\n"
            + "\n".join(offenders),
        )

    def test_lazy_loaders_declare_a_source(self):
        """Every `Loader` with `active: false` must define sourceComponent:/source:,
        otherwise `.item` stays null forever and the lazy popover never opens."""
        offenders: list[str] = []
        for path in sorted((ROOT / "MacShell").rglob("*.qml")):
            if path.is_symlink() or "shared" in path.relative_to(ROOT / "MacShell").parts:
                continue
            code = strip_qml_comments_and_strings(_read_repo_text(path))
            for line in loader_without_source_violations(code):
                rel = path.relative_to(ROOT)
                offenders.append(f"{rel}:{line}")
        self.assertEqual(
            offenders,
            [],
            "Loader with `active: false` but no sourceComponent:/source: "
            "(its .item would always be null):\n" + "\n".join(offenders),
        )

    def test_lazy_loader_source_check_counterexamples(self):
        def lines(qml: str) -> list[int]:
            return loader_without_source_violations(strip_qml_comments_and_strings(qml))

        self.assertEqual(lines("Item {\nLoader { id: a; active: false; Component.onCompleted: a.setSource(\"A.qml\", {}) }\n}"), [])
        self.assertEqual(lines("Item {\nLoader { id: a; active: false }\nLoader { id: b; active: false; Component.onCompleted: a.setSource(\"A.qml\") }\n}"), [2, 3])
        self.assertEqual(lines("Item {\nLoader { active: false; Component.onCompleted: setSource(\"A.qml\") }\n}"), [2])
        # inline Loader components are checked at each inactive use
        self.assertEqual(lines("Item {\ncomponent M: Loader { active: false }\nM { id: m; Component.onCompleted: m.setSource(\"A.qml\") }\nM { id: n }\n}"), [4])
        self.assertEqual(lines("Item {\ncomponent A: Loader { active: true }\nA { id: x; active: false }\nA { id: y }\n}"), [3])
        self.assertEqual(lines("Item {\ncomponent A: Loader { active: false }\nA { id: x; active: true }\n}"), [])
        self.assertEqual(lines("Item {\ncomponent A: Loader { id: a; Component.onCompleted: a.setSource(\"A.qml\") }\nA { active: false }\n}"), [])

    def _recurring_mistake_offenders(self, check, suffixes: tuple[str, ...] = (".qml",)) -> list[str]:
        return [
            f"{rel}:{line}"
            for rel in git_paths("ls-files", "-z", "--cached", "--others", "--exclude-standard")
            if rel.endswith(suffixes) and not rel.startswith("tests/")
            and (ROOT / rel).is_file() and not (ROOT / rel).is_symlink()
            for line in check(_read_repo_text(ROOT / rel))
        ]

    def test_process_patterns_do_not_match_their_own_command(self):
        """MISTAKES.md M1."""
        self.assertEqual(self._recurring_mistake_offenders(self_matching_process_pattern_violations), [])
        self.assertEqual(self._recurring_mistake_offenders(self_matching_shell_pattern_violations, (".sh",)), [])

    def test_only_own_mpvpaper_is_signalled(self):
        """MISTAKES.md M2."""
        def check(src: str) -> list[int]:
            return foreign_player_kill_violations(re.sub(r"(?m)(?:^|(?<=\s))(?://|#).*$", "", src))

        self.assertEqual(self._recurring_mistake_offenders(check, (".qml", ".sh")), [])

    def test_sounds_are_time_limited(self):
        """MISTAKES.md M3."""
        self.assertEqual(self._recurring_mistake_offenders(unbounded_pw_play_violations), [])

    def test_shared_process_does_not_drop_commands(self):
        """MISTAKES.md M4."""
        self.assertEqual(
            self._recurring_mistake_offenders(lambda src: dropped_command_violations(strip_qml_comments_and_strings(src))), []
        )

    def test_recurring_mistake_check_counterexamples(self):
        own = self_matching_process_pattern_violations
        self.assertEqual(own('x(["pkill", "-f", "warpinator"])'), [1])
        self.assertEqual(own('x(["sh", "-c", "a; "\n + "pgrep -f -- \\"-c [M]acLock\\" || qs -c MacLock"])'), [2])
        self.assertEqual(own("x(\"pkill -f '[m]acshell-start'\") // pkill -f macshell-start"), [])
        self.assertEqual(own('x(["pkill", "-x", "localsend"]); y(["sh", "-c", "pgrep -f \\"$1\\"", "sh", re])'), [])
        self.assertEqual(own('x(["sh", "-c", "pkill --full warpinator"])'), [1])
        self.assertEqual(own("x([\"sh\", \"-c\", \"pkill -f '[unclosed'\"])"), [1])
        self.assertEqual(own("x([\"sh\", \"-c\", \"pkill -f '*warpinator'\"])"), [1])
        shell = self_matching_shell_pattern_violations
        self.assertEqual(shell("true\nsh -c 'pgrep -f \"qs .*-c MacLock\" || qs -c MacLock'"), [2])
        self.assertEqual(shell('setsid bash -euc "\n  pkill -f \\"macshell-start\\"; true"'), [1])
        self.assertEqual(shell("pgrep -f 'qs .*-c MacShell' | head -n1\npkill -f macshell-start"), [])
        self.assertEqual(shell("# sh -c 'pkill -f macshell-start; true'\nsh -c 'pkill -f \"[m]acshell-start\"; true'"), [])
        self.assertEqual(shell("sh -c 'pgrep -f \"$1\"; true' sh macshell-start"), [])
        self.assertEqual(foreign_player_kill_violations("pkill -TERM -x mpvpaper"), [1])
        self.assertEqual(foreign_player_kill_violations('pkill -g "$g" -x mpvpaper\npgrep -x mpvpaper; pkill -P 1'), [])
        play = unbounded_pw_play_violations
        self.assertEqual(play('x(["pw-play", f])\ny(["sh", "-c", "timeout 5 true; pw-play a"])'), [1, 2])
        self.assertEqual(play('x(["timeout", "-k", "2", "10", "pw-play", f])\ny(["sh", "-c", "timeout 10 pw-play a"])'), [])
        drop = dropped_command_violations
        self.assertEqual(drop("function a() { p.command = x; p.running = true; }\nfunction b() { p.command = y; p.running = true; }"), [1, 2])
        self.assertEqual(drop("function a() { if (p.running) return; p.command = x; }\nfunction b() { p.running = false; p.command = y; }"), [])
        self.assertEqual(drop("function a() { if (c) p.command = x; else p.command = y; p.running = true; }"), [])

    def test_daemon_start_waits_use_daemon_ready(self):
        seen: dict[str, Counter[str]] = {}
        for path in sorted((ROOT / "tests").glob("*.py")):
            src = _read_repo_text(path)
            violations = socket_exists_wait_violations(src)
            if violations:
                rel = path.relative_to(ROOT).as_posix()
                lines = src.splitlines()
                seen[rel] = Counter(lines[no - 1].strip() for no in violations)
        expected = {
            rel: Counter({line: count for line, count in entries.items()})
            for rel, entries in SOCKET_EXISTS_WAIT_ALLOWLIST.items()
        }
        self.assertEqual(
            seen,
            expected,
            "hand-rolled os.path.exists(sock) wait loops must use daemon_ready.wait_ready "
            "(only listed legacy protocol/thread/bind-race exceptions may remain)",
        )

    def test_socket_exists_wait_check_counterexamples(self):
        check = socket_exists_wait_violations
        self.assertEqual(check("def f():\n    while not os.path.exists(sock):\n        time.sleep(0.01)\n"), [2])
        self.assertEqual(check("def f():\n    wait_for(lambda: os.path.exists(self.sock_path), timeout=3.0)\n"), [2])
        self.assertEqual(check("def f():\n    while not sock.exists():\n        time.sleep(0.01)\n"), [2])
        self.assertEqual(check("def f():\n    wait_for(lambda: Path(sock).exists(), timeout=3.0)\n"), [2])
        self.assertEqual(check("def f():\n    while time.monotonic() < end:\n        if os.path.exists(sock):\n            connect(sock)\n        time.sleep(0.01)\n"), [3])
        self.assertEqual(check("def f():\n    while os.path.exists(sock):\n        time.sleep(0.01)\n"), [])
        self.assertEqual(check("def f():\n    assert os.path.exists(sock_path)\n"), [])
        self.assertEqual(check("def f():\n    wait_ready(proc, sock_path)\n"), [])

    def test_single_canonical_inotify_ctypes_wrapper(self):
        """Linux ctypes inotify bindings must live exclusively in MacShell/assets/inotify_core.py.

        Five daemons previously maintained separate ctypes inotify_init1/inotify_add_watch wrappers,
        causing repeated FD-ownership and watcher bugs across daemons (1531fa8, e9b81bb, c4b08bc, 5422715).
        """
        canonical_rel = "MacShell/assets/inotify_core.py"
        canonical_path = ROOT / canonical_rel
        self.assertTrue(
            canonical_path.is_file(),
            f"canonical inotify helper {canonical_rel} must exist",
        )
        canonical_tree = ast.parse(_read_repo_text(canonical_path), filename=canonical_rel)
        canonical_defs = {
            node.name
            for node in ast.walk(canonical_tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        required_api = {"init", "add_watch", "watch_dir", "drain", "read_events"}
        self.assertGreaterEqual(
            canonical_defs,
            required_api,
            f"{canonical_rel} missing required API: {sorted(required_api - canonical_defs)}",
        )

        banned_syscalls = frozenset({"inotify_init1", "inotify_add_watch", "inotify_rm_watch"})
        banned_helpers = frozenset({"_inotify_libc", "_get_inotify_libc"})
        offenders: list[str] = []
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py") or rel == canonical_rel:
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in banned_syscalls:
                    offenders.append(f"{rel}:{node.lineno}: duplicate ctypes {node.attr} wrapper (use {canonical_rel})")
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in banned_syscalls:
                    offenders.append(f"{rel}:{node.lineno}: dynamic ctypes {node.value!r} lookup (use {canonical_rel})")
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in banned_helpers:
                    offenders.append(f"{rel}:{node.lineno}: duplicate inotify libc loader {node.name}() (use {canonical_rel})")
        self.assertEqual(
            offenders,
            [],
            f"Duplicate ctypes inotify wrappers outside {canonical_rel}:\n" + "\n".join(offenders),
        )

        # Behavioral check on canonical MacShell/assets/inotify_core.py (FD ownership & event parsing)
        import importlib.util
        spec = importlib.util.spec_from_file_location("test_canonical_inotify_core", canonical_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        ino = importlib.util.module_from_spec(spec)
        old_dbc = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(ino)
        finally:
            sys.dont_write_bytecode = old_dbc
        self.assertIsNone(ino.read_events(-1))
        self.assertEqual(ino.add_watch(-1, "/tmp"), -1)
        ino.drain(-1)
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "does-not-exist"
            before_fds = len(os.listdir("/proc/self/fd"))
            self.assertEqual(ino.watch_dir(str(missing)), -1)
            self.assertEqual(len(os.listdir("/proc/self/fd")), before_fds, "failed watch_dir must close its fd")
            fd = ino.watch_dir(td, ino.IN_WATCH_MASK)
            self.assertGreaterEqual(fd, 0)
            try:
                (Path(td) / "probe.txt").write_text("ok", encoding="utf-8")
                events = ino.read_events(fd)
                self.assertIsNotNone(events)
                self.assertTrue(any(name == b"probe.txt" for _wd, _mask, name in events), events)
                self.assertEqual(ino.read_events(fd), [])
                (Path(td) / "probe2.txt").write_text("ok", encoding="utf-8")
                ino.drain(fd)
                self.assertEqual(ino.read_events(fd), [])
            finally:
                os.close(fd)

    def test_single_canonical_parse_sse_line(self):
        """SSE line parsing must have one canonical `def parse_sse_line` in MacShell/assets/ai_core.py.

        shell_ai_core.py and writing_tools_core.py previously maintained separate copies amid recurring
        SSE fixes (77ee7f0, c908054); both must delegate to ai_core.parse_sse_line.
        """
        canonical_rel = "MacShell/assets/ai_core.py"
        canonical_path = ROOT / canonical_rel
        self.assertTrue(canonical_path.is_file(), f"canonical module {canonical_rel} must exist")

        canonical_lines: list[int] = []
        offenders: list[str] = []
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "parse_sse_line":
                    if rel == canonical_rel:
                        canonical_lines.append(node.lineno)
                    else:
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate `def parse_sse_line` (use {canonical_rel})"
                        )
        self.assertEqual(
            offenders,
            [],
            f"Duplicate `def parse_sse_line` definitions outside {canonical_rel}:\n" + "\n".join(offenders),
        )
        self.assertEqual(
            len(canonical_lines),
            1,
            f"expected exactly 1 `def parse_sse_line` in {canonical_rel}, found {canonical_lines}",
        )

        # Behavioral check on canonical ai_core.parse_sse_line
        import importlib.util
        spec = importlib.util.spec_from_file_location("test_canonical_ai_core_sse", canonical_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        ai_core = importlib.util.module_from_spec(spec)
        old_dbc = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(ai_core)
        finally:
            sys.dont_write_bytecode = old_dbc
        self.assertEqual(ai_core.parse_sse_line(""), ("skip", None))
        self.assertEqual(ai_core.parse_sse_line(": keepalive"), ("skip", None))
        self.assertEqual(ai_core.parse_sse_line("event: message"), ("skip", None))
        self.assertEqual(ai_core.parse_sse_line("data: [DONE]"), ("done", None))
        self.assertEqual(ai_core.parse_sse_line('data: {"a": 1}'), ("data", {"a": 1}))
        self.assertEqual(ai_core.parse_sse_line('  data:  {"ok": true}  \n'), ("data", {"ok": True}))
        self.assertEqual(ai_core.parse_sse_line("data: [1, 2]"), ("skip", None))
        self.assertEqual(ai_core.parse_sse_line("data: {broken"), ("skip", None))

    def test_single_canonical_keepalive_and_response_drained(self):
        """HTTP keep-alive and response-drain helpers must live exclusively in MacShell/assets/ai_core.py.

        shell_ai_core.py and writing_tools_core.py previously duplicated _KeepAlive, _response_drained
        (with bare `except Exception:`), and _chat_stream_call alongside ai_core.stream_guard/parse_sse_line.
        """
        canonical_rel = "MacShell/assets/ai_core.py"
        canonical_path = ROOT / canonical_rel
        self.assertTrue(canonical_path.is_file(), f"canonical module {canonical_rel} must exist")

        banned_classes = frozenset({"KeepAlive", "_KeepAlive"})
        banned_funcs = frozenset({"response_drained", "_response_drained", "_chat_stream_call"})
        canonical_ka_lines: list[int] = []
        canonical_rd_nodes: list[ast.FunctionDef] = []
        offenders: list[str] = []

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name in banned_classes:
                    if rel == canonical_rel and node.name == "KeepAlive":
                        canonical_ka_lines.append(node.lineno)
                    else:
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate `class {node.name}` (use {canonical_rel}:KeepAlive)"
                        )
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in banned_funcs:
                    if rel == canonical_rel and node.name == "response_drained":
                        canonical_rd_nodes.append(node)
                    else:
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate `def {node.name}` (use {canonical_rel})"
                        )

        self.assertEqual(
            offenders,
            [],
            f"Duplicate KeepAlive/response_drained helpers outside {canonical_rel}:\n" + "\n".join(offenders),
        )
        self.assertEqual(
            len(canonical_ka_lines),
            1,
            f"expected exactly 1 `class KeepAlive` in {canonical_rel}, found {canonical_ka_lines}",
        )
        self.assertEqual(
            len(canonical_rd_nodes),
            1,
            f"expected exactly 1 `def response_drained` in {canonical_rel}, found {len(canonical_rd_nodes)}",
        )
        # Ensure canonical response_drained uses specific exceptions, never bare `except:` or `except Exception:`.
        for handler in ast.walk(canonical_rd_nodes[0]):
            if isinstance(handler, ast.ExceptHandler):
                self.assertIsNotNone(handler.type, "response_drained must not use bare `except:`")
                if isinstance(handler.type, ast.Name):
                    self.assertNotIn(
                        handler.type.id,
                        ("Exception", "BaseException"),
                        "response_drained must catch specific exceptions, not bare `Exception`",
                    )

        # Behavioral checks on canonical ai_core helpers
        import importlib.util
        import queue as queue_mod
        import types

        spec = importlib.util.spec_from_file_location("test_canonical_ai_core_ka", canonical_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        ai_core = importlib.util.module_from_spec(spec)
        old_dbc = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(ai_core)
        finally:
            sys.dont_write_bytecode = old_dbc

        created: list[tuple] = []

        class _FakeSock:
            def __init__(self) -> None:
                self.timeout = None

            def settimeout(self, t) -> None:
                self.timeout = t

        class _FakeConn:
            def __init__(self, host, port, timeout=None) -> None:
                self.host = host
                self.port = port
                self.timeout = timeout
                self.sock = _FakeSock()
                self.closed = False
                created.append((host, port, timeout))

            def close(self) -> None:
                self.closed = True

        fake_http = types.SimpleNamespace(HTTPConnection=_FakeConn)
        ka = ai_core.KeepAlive(http_factory=lambda: fake_http)
        with ka._lock:
            c1, reused1 = ka._acquire_locked("127.0.0.1", 8080, 5.0)
            self.assertFalse(reused1)
            c2, reused2 = ka._acquire_locked("127.0.0.1", 8080, 9.0)
            self.assertTrue(reused2)
            self.assertIs(c1, c2)
            self.assertEqual(c2.sock.timeout, 9.0)
            c3, reused3 = ka._acquire_locked("127.0.0.1", 8081, 4.0)
            self.assertFalse(reused3)
            self.assertTrue(c1.closed)
            self.assertIsNot(c1, c3)
        ka.drop()
        self.assertTrue(c3.closed)
        self.assertEqual(len(created), 2)

        self.assertFalse(ai_core.response_drained(types.SimpleNamespace(will_close=True, isclosed=lambda: True)))
        self.assertTrue(ai_core.response_drained(types.SimpleNamespace(will_close=False, isclosed=lambda: True)))
        self.assertTrue(ai_core.response_drained(types.SimpleNamespace(will_close=False, isclosed=lambda: False, length=0)))
        self.assertFalse(ai_core.response_drained(types.SimpleNamespace(will_close=False, isclosed=lambda: False, length=42)))

        def _boom():
            raise OSError("closed")

        self.assertFalse(ai_core.response_drained(types.SimpleNamespace(will_close=False, isclosed=_boom)))

        seen_kw: dict = {}

        def _same_mod(a, keepalive=None):
            seen_kw["same"] = (a, keepalive)
            return "same"

        def _other_mod(a):
            seen_kw["other"] = a
            return "other"

        self.assertEqual(ai_core.call_with_keepalive(_same_mod, _same_mod.__module__, 1, keepalive="ka"), "same")
        self.assertEqual(seen_kw["same"], (1, "ka"))
        self.assertEqual(ai_core.call_with_keepalive(_other_mod, "different_module", 2, keepalive="ka"), "other")
        self.assertEqual(seen_kw["other"], 2)

        holder = types.SimpleNamespace()
        l1 = ai_core.ensure_rlock(holder, "_conns_lock")
        self.assertIs(l1, ai_core.ensure_rlock(holder, "_conns_lock"))

        q = queue_mod.Queue(maxsize=1)
        self.assertTrue(ai_core.enqueue_job(q, "a"))
        self.assertFalse(ai_core.enqueue_job(q, "b"))

    def test_single_canonical_drain_nonblocking_and_no_eof_spin(self):
        """Wake-pipe / non-blocking fd draining must use canonical drain_nonblocking (no EOF-spin or inline loops).

        Commit 10577dd fixed an EOF-spin bug in live_transcribe_core.py via a local helper while 6 other
        daemons kept 7 inline while-os.read wake-pipe drain loops. The canonical implementation lives in
        MacShell/assets/inotify_core.py and is re-exported by MacShell/assets/ai_core.py.
        """
        canonical_rel = "MacShell/assets/inotify_core.py"
        reexport_rel = "MacShell/assets/ai_core.py"
        canonical_path = ROOT / canonical_rel
        reexport_path = ROOT / reexport_rel
        self.assertTrue(canonical_path.is_file(), f"canonical module {canonical_rel} must exist")
        self.assertTrue(reexport_path.is_file(), f"re-export module {reexport_rel} must exist")

        def is_os_read_call(node: ast.AST) -> bool:
            return (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "read"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "os"
            )

        def is_wake_fd_expr(node: ast.AST) -> bool:
            if isinstance(node, ast.Name):
                return "wake" in node.id or node.id == "ev_r"
            if isinstance(node, ast.Attribute):
                return "wake" in node.attr or node.attr == "ev_r"
            return False

        def find_os_read_loop_violations(tree: ast.AST, rel: str) -> list[str]:
            found: list[str] = []
            for wnode in ast.walk(tree):
                if not isinstance(wnode, ast.While):
                    continue
                if rel != canonical_rel:
                    for sub in ast.walk(wnode.test):
                        if is_os_read_call(sub):
                            found.append(
                                f"{rel}:{sub.lineno}: inline `while os.read(...)` drain loop (use drain_nonblocking)"
                            )
                for sub in ast.walk(wnode):
                    if isinstance(sub, ast.Expr) and is_os_read_call(sub.value):
                        found.append(
                            f"{rel}:{sub.lineno}: discarded os.read(...) inside while loop (EOF-spin bug)"
                        )
                    elif rel != canonical_rel and isinstance(sub, ast.If):
                        for tnode in ast.walk(sub.test):
                            if is_os_read_call(tnode):
                                found.append(
                                    f"{rel}:{tnode.lineno}: inline `if [not] os.read(...)` drain loop (use drain_nonblocking)"
                                )
                    elif rel != canonical_rel and is_os_read_call(sub) and sub.args and is_wake_fd_expr(sub.args[0]):
                        found.append(
                            f"{rel}:{sub.lineno}: inline wake-pipe os.read(...) inside while loop (use drain_nonblocking)"
                        )
            return list(dict.fromkeys(found))

        # Self-check the EOF-spin detector on a synthetic buggy snippet.
        spin_tree = ast.parse("while True:\n    os.read(fd, 4096)\n", filename="<synthetic>")
        self.assertTrue(
            find_os_read_loop_violations(spin_tree, "MacShell/assets/synthetic.py"),
            "EOF-spin detector failed to catch discarded os.read() in while loop",
        )

        canonical_defs: list[int] = []
        reexport_defs: list[ast.FunctionDef] = []
        offenders: list[str] = []

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in (
                    "drain_nonblocking",
                    "_drain_nonblocking",
                ):
                    if rel == canonical_rel and node.name == "drain_nonblocking":
                        canonical_defs.append(node.lineno)
                    elif rel == reexport_rel and node.name == "drain_nonblocking":
                        reexport_defs.append(node)
                    else:
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate `def {node.name}` (use {canonical_rel}/{reexport_rel})"
                        )
            offenders.extend(find_os_read_loop_violations(tree, rel))

        self.assertEqual(
            offenders,
            [],
            "Duplicate/inline wake-pipe drain loops or unchecked os.read while-loops:\n" + "\n".join(offenders),
        )
        self.assertEqual(
            len(canonical_defs),
            1,
            f"expected exactly 1 `def drain_nonblocking` in {canonical_rel}, found {canonical_defs}",
        )
        self.assertEqual(
            len(reexport_defs),
            1,
            f"expected exactly 1 `def drain_nonblocking` delegator in {reexport_rel}, found {len(reexport_defs)}",
        )
        for sub in ast.walk(reexport_defs[0]):
            self.assertFalse(
                is_os_read_call(sub),
                f"{reexport_rel}:drain_nonblocking must delegate to {canonical_rel}, not duplicate os.read",
            )

        # Behavioral checks on canonical drain_nonblocking (both inotify_core and ai_core)
        import importlib.util
        from unittest import mock

        def load_mod(mod_name: str, path: Path):
            spec = importlib.util.spec_from_file_location(mod_name, path)
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.loader)
            mod = importlib.util.module_from_spec(spec)
            old_dbc = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = old_dbc
            return mod

        ino = load_mod("test_canonical_inotify_drain_nb", canonical_path)
        ai_core = load_mod("test_canonical_ai_core_drain_nb", reexport_path)

        for label, fn in (("inotify_core", ino.drain_nonblocking), ("ai_core", ai_core.drain_nonblocking)):
            fn(-1)  # negative fd is a safe no-op

            # 1) Open non-blocking pipe: drains queued data and exits on EAGAIN
            r_fd, w_fd = os.pipe()
            try:
                os.set_blocking(r_fd, False)
                os.write(w_fd, b"wake")
                fn(r_fd)
                with self.assertRaises(BlockingIOError):
                    os.read(r_fd, 16)
            finally:
                os.close(r_fd)
                os.close(w_fd)

            # 2) Closed write end: drains data then exits on EOF without spinning
            r_fd, w_fd = os.pipe()
            try:
                os.set_blocking(r_fd, False)
                os.write(w_fd, b"x" * 64)
                os.close(w_fd)
                w_fd = -1
                reads: list[int] = []
                orig_read = os.read

                def spy(fd, n):
                    if fd == r_fd:
                        reads.append(n)
                    return orig_read(fd, n)

                th = threading.Thread(target=fn, args=(r_fd,), daemon=True)
                with mock.patch.object(os, "read", spy):
                    th.start()
                    th.join(timeout=1.0)
                self.assertFalse(th.is_alive(), f"{label}: drain_nonblocking spun on EOF")
                self.assertEqual(len(reads), 2, f"{label}: expected data + EOF read, got {reads}")
            finally:
                os.close(r_fd)
                if w_fd >= 0:
                    os.close(w_fd)

            # 3) InterruptedError (EINTR) is retried until drained
            r_fd, w_fd = os.pipe()
            try:
                os.set_blocking(r_fd, False)
                os.write(w_fd, b"hello")
                orig_read = os.read
                eintr_once = [True]

                def flaky_read(fd, n):
                    if fd == r_fd and eintr_once[0]:
                        eintr_once[0] = False
                        raise InterruptedError("simulated EINTR")
                    return orig_read(fd, n)

                with mock.patch.object(os, "read", flaky_read):
                    fn(r_fd)
                with self.assertRaises(BlockingIOError):
                    os.read(r_fd, 16)
            finally:
                os.close(r_fd)
                os.close(w_fd)

    def test_single_canonical_wakeup_signal_guard(self):
        """Lock-free signal/wakeup-fd setup and SIG_IGN teardown must live in inotify_core.py (re-exported by ai_core.py).

        Previously 5 daemon loops copied set_wakeup_fd + signalled=[False] + SIG_IGN teardown with drift
        (missing is_main guard, missing OSError/ValueError handling, or signal.signal registered before
        set_wakeup_fd leaving a wake-byte race window), and 3 LLM daemons duplicated SIG_IGN teardown loops.
        """
        canonical_rel = "MacShell/assets/inotify_core.py"
        reexport_rel = "MacShell/assets/ai_core.py"
        canonical_path = ROOT / canonical_rel
        reexport_path = ROOT / reexport_rel
        self.assertTrue(canonical_path.is_file(), f"canonical module {canonical_rel} must exist")
        self.assertTrue(reexport_path.is_file(), f"re-export module {reexport_rel} must exist")

        ai_core_daemons = frozenset({
            "MacShell/assets/live_transcribe_core.py",
            "MacShell/assets/notif_ai_core.py",
            "MacShell/assets/screenshot_search_core.py",
            "MacShell/assets/semantic_search_core.py",
            "MacShell/assets/shell_ai_core.py",
            "MacShell/assets/spotlight_providers_core.py",
            "MacShell/assets/writing_tools_core.py",
        })

        offenders: list[str] = []
        canonical_guard_nodes: list[ast.ClassDef] = []
        canonical_ign_nodes: list[ast.FunctionDef] = []

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name == "WakeupSignalGuard":
                    if rel == canonical_rel:
                        canonical_guard_nodes.append(node)
                    else:
                        offenders.append(f"{rel}:{node.lineno}: duplicate `class WakeupSignalGuard` (use {canonical_rel})")
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "ignore_termination_signals":
                    if rel == canonical_rel:
                        canonical_ign_nodes.append(node)
                    elif rel != reexport_rel:
                        offenders.append(f"{rel}:{node.lineno}: duplicate `def ignore_termination_signals` (use {canonical_rel})")
                elif rel != canonical_rel and isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Attribute) and node.func.attr == "set_wakeup_fd":
                        offenders.append(
                            f"{rel}:{node.lineno}: raw `set_wakeup_fd()` call (use {canonical_rel}:WakeupSignalGuard)"
                        )
                elif rel in ai_core_daemons:
                    if isinstance(node, ast.Attribute) and node.attr == "SIG_IGN":
                        offenders.append(
                            f"{rel}:{node.lineno}: inline `SIG_IGN` teardown (use WakeupSignalGuard or ignore_termination_signals)"
                        )
                    elif isinstance(node, ast.Constant) and node.value == "SIG_IGN":
                        offenders.append(
                            f"{rel}:{node.lineno}: inline `'SIG_IGN'` teardown (use WakeupSignalGuard or ignore_termination_signals)"
                        )

        self.assertEqual(
            offenders,
            [],
            f"Duplicate signal/wakeup-fd or inline SIG_IGN teardown outside {canonical_rel}:\n" + "\n".join(offenders),
        )
        self.assertEqual(len(canonical_guard_nodes), 1, f"expected 1 WakeupSignalGuard in {canonical_rel}")
        self.assertEqual(len(canonical_ign_nodes), 1, f"expected 1 ignore_termination_signals in {canonical_rel}")

        # Ordering check inside WakeupSignalGuard: set_wakeup_fd before signal(), SIG_IGN before restore.
        methods = {
            m.name: m for m in canonical_guard_nodes[0].body
            if isinstance(m, ast.FunctionDef)
        }
        self.assertIn("__init__", methods)
        self.assertIn("teardown", methods)
        init_wakeup_lines = [
            n.lineno for n in ast.walk(methods["__init__"])
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "set_wakeup_fd"
        ]
        init_sig_lines = [
            n.lineno for n in ast.walk(methods["__init__"])
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "signal"
        ]
        self.assertTrue(init_wakeup_lines and init_sig_lines)
        self.assertLess(
            min(init_wakeup_lines),
            min(init_sig_lines),
            "WakeupSignalGuard.__init__ must call set_wakeup_fd BEFORE signal.signal (race window)",
        )
        td_ign_lines = [
            n.lineno for n in ast.walk(methods["teardown"])
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "ignore_termination_signals"
        ]
        td_wakeup_lines = [
            n.lineno for n in ast.walk(methods["teardown"])
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "set_wakeup_fd"
        ]
        self.assertTrue(td_ign_lines and td_wakeup_lines)
        self.assertLess(
            min(td_ign_lines),
            min(td_wakeup_lines),
            "WakeupSignalGuard.teardown must ignore signals BEFORE restoring old wakeup fd",
        )

        # Behavioral checks on canonical inotify_core & ai_core re-exports
        import importlib.util
        import types

        def load_mod(mod_name: str, path: Path):
            spec = importlib.util.spec_from_file_location(mod_name, path)
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.loader)
            mod = importlib.util.module_from_spec(spec)
            old_dbc = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = old_dbc
            return mod

        ino = load_mod("test_canonical_ino_sig", canonical_path)
        ai_core = load_mod("test_canonical_ai_sig", reexport_path)
        self.assertTrue(callable(ai_core.install_wakeup_signals))
        self.assertTrue(callable(ai_core.ignore_termination_signals))

        events: list[tuple] = []
        handlers: dict[int, object] = {}

        def fake_set_wakeup_fd(fd, **kw):
            events.append(("wakeup", fd, kw))
            return 99

        def fake_signal(sig, fn):
            events.append(("signal", sig, fn))
            handlers[sig] = fn

        fake_sig = types.SimpleNamespace(
            SIGTERM=15, SIGINT=2, SIG_IGN=1,
            set_wakeup_fd=fake_set_wakeup_fd, signal=fake_signal,
        )
        guard = ino.WakeupSignalGuard(7, sig_mod=fake_sig)
        self.assertEqual(events[0], ("wakeup", 7, {"warn_on_full_buffer": False}))
        self.assertEqual([e[:2] for e in events[1:3]], [("signal", 15), ("signal", 2)])
        self.assertFalse(guard.signalled)
        handlers[15](15, None)
        self.assertTrue(guard.signalled)
        events.clear()
        guard.teardown()
        self.assertEqual(events, [("signal", 15, 1), ("signal", 2, 1), ("wakeup", 99, {})])
        # Second teardown is idempotent for set_wakeup_fd restore
        events.clear()
        guard.teardown()
        self.assertEqual(events, [("signal", 15, 1), ("signal", 2, 1)])

        # Off main thread: WakeupSignalGuard must never touch signal module
        bg_events: list[tuple] = []
        bg_sig = types.SimpleNamespace(
            SIGTERM=15, SIGINT=2, SIG_IGN=1,
            set_wakeup_fd=lambda *a, **kw: bg_events.append(("wakeup", a)),
            signal=lambda *a, **kw: bg_events.append(("signal", a)),
        )
        bg_err: list[BaseException] = []

        def run_bg():
            try:
                g = ino.WakeupSignalGuard(7, sig_mod=bg_sig)
                self.assertFalse(g.signalled)
                g.teardown()
            except BaseException as exc:
                bg_err.append(exc)

        th = threading.Thread(target=run_bg, daemon=True)
        th.start()
        th.join(timeout=2.0)
        self.assertEqual(bg_err, [])
        self.assertEqual(bg_events, [])

        # ignore_termination_signals handles missing SIG_IGN / OSError / ValueError cleanly
        ino.ignore_termination_signals(sig_mod=types.SimpleNamespace(SIGTERM=15))

        def raising_signal(_s, _h):
            raise ValueError("not main thread")

        ino.ignore_termination_signals(
            sig_mod=types.SimpleNamespace(SIGTERM=15, SIGINT=2, SIG_IGN=1, signal=raising_signal)
        )

    def test_single_canonical_shared_lease_cache(self):
        """Shared-lease caching must live exclusively in MacShell/assets/ai_core.py:SharedLeaseCache.

        notif_ai_core.py and writing_tools_core.py previously duplicated LEASE_CACHE_TTL, _lease_key,
        _cached_lease, and _drop_lease_cache 1:1. Thin single-statement delegators on daemon classes
        are allowed for test/caller compatibility, but no duplicate cache/TTL/stat implementation.
        """
        canonical_rel = "MacShell/assets/ai_core.py"
        canonical_path = ROOT / canonical_rel
        self.assertTrue(canonical_path.is_file(), f"canonical module {canonical_rel} must exist")

        canonical_cls: list[int] = []
        offenders: list[str] = []

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name == "SharedLeaseCache":
                    if rel == canonical_rel:
                        canonical_cls.append(node.lineno)
                    else:
                        offenders.append(f"{rel}:{node.lineno}: duplicate `class SharedLeaseCache` (use {canonical_rel})")
                elif rel != canonical_rel and isinstance(node, ast.Assign):
                    for tgt in node.targets:
                        if isinstance(tgt, ast.Name) and tgt.id == "LEASE_CACHE_TTL":
                            if isinstance(node.value, ast.Constant):
                                offenders.append(
                                    f"{rel}:{node.lineno}: duplicate literal `LEASE_CACHE_TTL` (re-export from {canonical_rel})"
                                )
                elif rel != canonical_rel and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if node.name in ("_lease_key", "_cached_lease", "_drop_lease_cache"):
                        body = [
                            st for st in node.body
                            if not (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str))
                        ]
                        is_thin = len(body) == 1 and isinstance(body[0], (ast.Return, ast.Expr))
                        has_dup_logic = any(
                            isinstance(sub, ast.Attribute) and sub.attr in ("stat", "monotonic")
                            for sub in ast.walk(node)
                        )
                        if not is_thin or has_dup_logic:
                            offenders.append(
                                f"{rel}:{node.lineno}: duplicate `{node.name}()` implementation (delegate to {canonical_rel}:SharedLeaseCache)"
                            )

        self.assertEqual(
            offenders,
            [],
            f"Duplicate shared lease cache code outside {canonical_rel}:\n" + "\n".join(offenders),
        )
        self.assertEqual(len(canonical_cls), 1, f"expected 1 SharedLeaseCache in {canonical_rel}")

        # Behavioral checks on canonical ai_core.SharedLeaseCache
        import importlib.util
        import time as time_mod
        from unittest import mock

        spec = importlib.util.spec_from_file_location("test_canonical_ai_lease_cache", canonical_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        ai_core = importlib.util.module_from_spec(spec)
        old_dbc = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(ai_core)
        finally:
            sys.dont_write_bytecode = old_dbc

        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "spotlight-content.json"
            cfg.write_text('{"a":1}', encoding="utf-8")
            cache = ai_core.SharedLeaseCache(config_path_fn=lambda: str(cfg))
            calls = []
            clock = [100.0]

            def fetch():
                calls.append(len(calls) + 1)
                return ("127.0.0.1", 8080, "k", len(calls))

            with mock.patch.object(time_mod, "monotonic", lambda: clock[0]):
                v1 = cache.get_or_fetch("m.gguf", fetch)
                v2 = cache.get_or_fetch("m.gguf", fetch)
                self.assertEqual(v1, v2)
                self.assertEqual(len(calls), 1)
                clock[0] += ai_core.LEASE_CACHE_TTL + 0.5
                v3 = cache.get_or_fetch("m.gguf", fetch)
                self.assertEqual(len(calls), 2)
                self.assertNotEqual(v1, v3)
                cfg.write_text('{"a":123456}', encoding="utf-8")
                cache.get_or_fetch("m.gguf", fetch)
                self.assertEqual(len(calls), 3)
                cache.drop()
                self.assertIsNone(cache.entry)
                cache.get_or_fetch("m.gguf", fetch)
                self.assertEqual(len(calls), 4)

    def test_single_canonical_process_reaper(self):
        """Process reaping and detached spawning must use canonical helpers in inotify_core.py (re-exported by ai_core.py).

        Previously 4 AI daemon cores duplicated _reap_spawned_daemons() (semantic_search_core without a lock)
        and mac-discord-ctl / mac-earbuds-ctl duplicated _reap_detached() / _spawn_detached() without close_fds=True.
        Thin single-statement delegators are allowed for test/caller compatibility, never duplicate poll loops.
        """
        canonical_rel = "MacShell/assets/inotify_core.py"
        reexport_rel = "MacShell/assets/ai_core.py"
        canonical_path = ROOT / canonical_rel
        reexport_path = ROOT / reexport_rel
        self.assertTrue(canonical_path.is_file(), f"canonical module {canonical_rel} must exist")
        self.assertTrue(reexport_path.is_file(), f"re-export module {reexport_rel} must exist")

        canonical_reap: list[int] = []
        canonical_spawn: list[int] = []
        offenders: list[str] = []

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            if not rel.endswith(".py"):
                raw = _read_repo_bytes(path)
                if not raw.startswith(b"#!") or b"python" not in raw.split(b"\n", 1)[0]:
                    continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if node.name == "reap_processes":
                    if rel == canonical_rel:
                        canonical_reap.append(node.lineno)
                    elif rel != reexport_rel:
                        offenders.append(f"{rel}:{node.lineno}: duplicate `def reap_processes` (use {canonical_rel})")
                elif node.name == "spawn_detached":
                    if rel == canonical_rel:
                        canonical_spawn.append(node.lineno)
                    elif rel != reexport_rel:
                        offenders.append(f"{rel}:{node.lineno}: duplicate `def spawn_detached` (use {canonical_rel})")
                elif rel != canonical_rel and node.name in ("_reap_spawned_daemons", "_reap_detached", "_spawn_detached"):
                    body = [
                        st for st in node.body
                        if not (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str))
                    ]
                    is_thin = len(body) == 1 and isinstance(body[0], (ast.Return, ast.Expr))
                    has_inline_poll_or_popen = any(
                        isinstance(sub, ast.Attribute) and sub.attr in ("poll", "Popen")
                        and not (
                            node.name == "_spawn_detached"
                            and sub.attr == "Popen"
                            and isinstance(sub.value, ast.Name)
                            and sub.value.id == "subprocess"
                        )
                        for sub in ast.walk(node)
                    )
                    if not is_thin or has_inline_poll_or_popen:
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate `{node.name}()` implementation (delegate to {canonical_rel})"
                        )

        self.assertEqual(
            offenders,
            [],
            f"Duplicate daemon/detached reaper code outside {canonical_rel}:\n" + "\n".join(offenders),
        )
        self.assertEqual(len(canonical_reap), 1, f"expected 1 reap_processes in {canonical_rel}")
        self.assertEqual(len(canonical_spawn), 1, f"expected 1 spawn_detached in {canonical_rel}")

        # Behavioral checks on canonical inotify_core & ai_core re-exports
        import importlib.util

        def load_mod(mod_name: str, path: Path):
            spec = importlib.util.spec_from_file_location(mod_name, path)
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.loader)
            mod = importlib.util.module_from_spec(spec)
            old_dbc = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = old_dbc
            return mod

        ino = load_mod("test_canonical_ino_reap", canonical_path)
        ai_core = load_mod("test_canonical_ai_reap", reexport_path)
        self.assertTrue(callable(ai_core.reap_processes))
        self.assertTrue(callable(ai_core.track_process))
        self.assertTrue(callable(ai_core.spawn_detached))

        class _Proc:
            def __init__(self, rc=None, fail=False):
                self.rc = rc
                self.fail = fail

            def poll(self):
                if self.fail:
                    raise OSError("gone")
                return self.rc

        alive = _Proc(None)
        dead = _Proc(0)
        broken = _Proc(fail=True)
        procs = [dead, alive, broken]
        lock = threading.Lock()
        ino.reap_processes(procs, lock)
        self.assertEqual(procs, [alive])
        alive.rc = 0
        ai_core.reap_processes(procs, lock)
        self.assertEqual(procs, [])

        seen_kwargs: list[dict] = []

        def fake_popen(args, **kwargs):
            seen_kwargs.append(kwargs)
            return _Proc(None)

        err = ino.spawn_detached(["true"], procs, lock, popen=fake_popen)
        self.assertIsNone(err)
        self.assertEqual(len(procs), 1)
        self.assertTrue(seen_kwargs[0].get("start_new_session"))
        self.assertTrue(seen_kwargs[0].get("close_fds"))

        def failing_popen(_args, **_kwargs):
            raise FileNotFoundError("missing")

        err2 = ino.spawn_detached(["missing"], procs, lock, popen=failing_popen)
        self.assertIsInstance(err2, FileNotFoundError)

    def test_symlink_safe_lock_opening(self):
        """Item 588 #6: every .lock open must be symlink-safe (O_NOFOLLOW + O_CLOEXEC + 0600) or shell -L guarded.

        `ai_core.open_secure_file` and `inotify_core.open_lock_fd`/`open_lock_file` are the canonical
        Python lock openers. Standalone zero-dep scripts (`screenshot-index-check.py`,
        `contrib/genie/macshell-genie`) may call `os.open` directly only with O_NOFOLLOW, O_CLOEXEC,
        0o600, and fstat S_ISREG + uid verification. Shell scripts opening a lock fd must reject
        symlinks (`-L`) first.
        """
        import errno
        import fcntl
        import importlib.util
        import stat
        import tempfile

        def _expr_has_lock(node: ast.AST) -> bool:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and ".lock" in sub.value:
                    return True
                if isinstance(sub, ast.Name) and "lock" in sub.id.lower():
                    return True
            return False

        offenders: list[str] = []

        # 1. ai_core.open_secure_file must include both O_NOFOLLOW and O_CLOEXEC.
        ai_core_path = ROOT / "MacShell" / "assets" / "ai_core.py"
        ai_core_src = _read_repo_text(ai_core_path)
        ai_tree = ast.parse(ai_core_src, filename=str(ai_core_path))
        osf_fn = next(
            (n for n in ai_tree.body if isinstance(n, ast.FunctionDef) and n.name == "open_secure_file"),
            None,
        )
        self.assertIsNotNone(osf_fn, "ai_core.py must define open_secure_file")
        osf_src = ast.get_source_segment(ai_core_src, osf_fn) or ""
        if "O_NOFOLLOW" not in osf_src or "O_CLOEXEC" not in osf_src:
            offenders.append("MacShell/assets/ai_core.py: open_secure_file must pass both O_NOFOLLOW and O_CLOEXEC")

        # 2. Scan Python files in MacShell/assets and contrib for unprotected open() or duplicate os.open() on locks.
        py_canon = {"MacShell/assets/inotify_core.py", "MacShell/assets/ai_core.py"}
        py_standalone_ok = {
            "MacShell/assets/screenshot-index-check.py",
            "contrib/genie/macshell-genie",
        }
        py_files = [
            rel
            for rel in git_paths(
                "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                "--", "MacShell/assets", "contrib",
            )
            if (ROOT / rel).is_file()
            and not (ROOT / rel).is_symlink()
            and (rel.endswith(".py") or _read_repo_bytes(ROOT / rel).startswith(b"#!/usr/bin/env python"))
        ]
        for rel in py_files:
            src = _read_repo_text(ROOT / rel)
            try:
                tree = ast.parse(src, filename=rel)
            except SyntaxError:
                continue
            for fn_node in [tree, *[n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]]:
                fn_is_lock = isinstance(fn_node, ast.FunctionDef) and "lock" in fn_node.name.lower()
                stmts = fn_node.body if hasattr(fn_node, "body") else []
                for stmt in stmts:
                    for node in ast.walk(stmt):
                        if not isinstance(node, ast.Call):
                            continue
                        if isinstance(node.func, ast.Name) and node.func.id == "open" and node.args:
                            if _expr_has_lock(node.args[0]) or fn_is_lock:
                                msg = f"{rel}:{node.lineno}: unprotected open() on lock path"
                                if msg not in offenders:
                                    offenders.append(msg)
                        elif (
                            isinstance(node.func, ast.Attribute)
                            and node.func.attr == "open"
                            and isinstance(node.func.value, ast.Name)
                            and node.func.value.id == "os"
                            and node.args
                            and (_expr_has_lock(node.args[0]) or fn_is_lock)
                        ):
                            if rel in py_canon:
                                continue
                            if rel in py_standalone_ok:
                                for req in ("O_NOFOLLOW", "O_CLOEXEC", "0o600", "S_ISREG", "st_uid"):
                                    if req not in src:
                                        msg = f"{rel}:{node.lineno}: standalone lock open missing {req}"
                                        if msg not in offenders:
                                            offenders.append(msg)
                            else:
                                msg = (
                                    f"{rel}:{node.lineno}: raw os.open() on lock path "
                                    "(use inotify_core.open_lock_fd / open_lock_file or ai_core.open_secure_file)"
                                )
                                if msg not in offenders:
                                    offenders.append(msg)

        # 3. Shell scripts opening a lock file on an fd must check -L before opening it.
        shell_shebang_re = re.compile(rb"^#!\s*/(?:usr/)?bin/(?:env\s+)?(?:ba)?sh\b")
        lock_redir_re = re.compile(r"(?i)(?:exec\s+)?\d+>\s*[\"']?([^\"'\s;&|]*lock[^\"'\s;&|]*)[\"']?")
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "scripts", "contrib", "hypr-macshell/scripts", "MacShell/assets",
        ):
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            raw = _read_repo_bytes(path)
            if not (rel.endswith(".sh") or shell_shebang_re.match(raw[:80])):
                continue
            lines = raw.decode("utf-8", errors="replace").splitlines()
            for idx, line in enumerate(lines, 1):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                m = lock_redir_re.search(line)
                if not m:
                    continue
                window = "\n".join(lines[max(0, idx - 18):idx])
                if "-L " not in window and "prepare_dir" not in window:
                    offenders.append(
                        f"{rel}:{idx}: shell lock redirect {m.group(0)!r} has no preceding -L symlink check"
                    )

        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} lock-opening security/duplication issue(s):\n" + "\n".join(offenders),
        )

        # 4. Behavioral checks: FD_CLOEXEC, 0o600, and symlink refusal.
        def _load_mod(name: str, path: Path):
            spec = importlib.util.spec_from_file_location(name, str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        ino = _load_mod("_inv_ino_lock", ROOT / "MacShell" / "assets" / "inotify_core.py")
        ai = _load_mod("_inv_ai_lock", ROOT / "MacShell" / "assets" / "ai_core.py")
        self.assertTrue(hasattr(ino, "open_lock_fd"), "inotify_core must export open_lock_fd")
        self.assertTrue(hasattr(ino, "open_lock_file"), "inotify_core must export open_lock_file")
        self.assertTrue(hasattr(ai, "open_lock_fd"), "ai_core must re-export open_lock_fd")
        self.assertTrue(hasattr(ai, "open_lock_file"), "ai_core must re-export open_lock_file")

        with tempfile.TemporaryDirectory(prefix="inv-lock-") as td:
            tdp = Path(td)
            f1 = tdp / "a.lock"
            fd1 = ino.open_lock_fd(str(f1))
            try:
                self.assertTrue(bool(fcntl.fcntl(fd1, fcntl.F_GETFD) & fcntl.FD_CLOEXEC))
                st = os.fstat(fd1)
                self.assertTrue(stat.S_ISREG(st.st_mode))
                self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
            finally:
                os.close(fd1)

            f2 = tdp / "b.lock"
            fd2 = ai.open_secure_file(str(f2), os.O_CREAT | os.O_RDWR, 0o600)
            try:
                self.assertTrue(bool(fcntl.fcntl(fd2, fcntl.F_GETFD) & fcntl.FD_CLOEXEC))
            finally:
                os.close(fd2)

            victim = tdp / "victim.txt"
            victim.write_text("untouched", encoding="utf-8")
            link = tdp / "sym.lock"
            os.symlink(victim, link)
            with self.assertRaises(OSError) as cm:
                ino.open_lock_fd(str(link))
            self.assertEqual(cm.exception.errno, errno.ELOOP)
            self.assertEqual(victim.read_text(encoding="utf-8"), "untouched")

            # Verify screenshot-index-check.py refuses symlinked index.lock without touching target.
            home = tdp / "home"
            (home / "Pictures" / "Screenshots").mkdir(parents=True)
            (home / "Desktop").mkdir(parents=True)
            cache = tdp / "cache"
            lock_dir = cache / "macbar" / "screenshot-search"
            lock_dir.mkdir(parents=True)
            gate_victim = tdp / "gate-victim.txt"
            gate_victim.write_text("keep-gate", encoding="utf-8")
            os.symlink(gate_victim, lock_dir / "index.lock")
            env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), XDG_CACHE_HOME=str(cache))
            res = subprocess.run(
                [sys.executable, "-S", "-I", "-B", str(ROOT / "MacShell" / "assets" / "screenshot-index-check.py"), "index"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res.returncode, 0, "screenshot-index-check.py must refuse symlinked index.lock")
            self.assertEqual(gate_victim.read_text(encoding="utf-8"), "keep-gate")

    def test_single_canonical_vec_accel_candidates(self):
        """libvec_accel.so path discovery (MACSHELL_VEC_ACCEL_LIB + candidate list) must live in ai_core.py.

        live_transcribe_core.py previously duplicated path discovery alongside semantic_search_core.py
        (omitting expanduser on MACSHELL_VEC_ACCEL_LIB and the XDG/libvec_dot candidates).
        """
        canonical_rel = "MacShell/assets/ai_core.py"
        canonical_path = ROOT / canonical_rel
        self.assertTrue(canonical_path.is_file(), f"canonical module {canonical_rel} must exist")

        canonical_defs: list[int] = []
        offenders: list[str] = []

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "vec_accel_candidates":
                    if rel == canonical_rel:
                        canonical_defs.append(node.lineno)
                    else:
                        # Allow a thin single-return delegator (e.g. semantic_search_core.vec_accel_candidates),
                        # never a duplicate implementation that touches os.environ or path literals.
                        body = [
                            st for st in node.body
                            if not (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str))
                        ]
                        if len(body) != 1 or not isinstance(body[0], ast.Return):
                            offenders.append(
                                f"{rel}:{node.lineno}: duplicate `def vec_accel_candidates` implementation (use {canonical_rel})"
                            )
                elif rel != canonical_rel and isinstance(node, ast.Constant) and isinstance(node.value, str):
                    val = node.value
                    if val == "MACSHELL_VEC_ACCEL_LIB":
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate MACSHELL_VEC_ACCEL_LIB lookup (use {canonical_rel}.vec_accel_candidates)"
                        )
                    elif val in ("libvec_accel.so", "libvec_dot.so") or val.endswith(("/libvec_accel.so", "/libvec_dot.so")):
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate vec_accel path literal {val!r} (use {canonical_rel}.vec_accel_candidates)"
                        )

        self.assertEqual(
            offenders,
            [],
            f"Duplicate libvec_accel.so discovery outside {canonical_rel}:\n" + "\n".join(offenders),
        )
        self.assertEqual(
            len(canonical_defs),
            1,
            f"expected exactly 1 `def vec_accel_candidates` in {canonical_rel}, found {canonical_defs}",
        )

        # Behavioral checks on canonical ai_core.vec_accel_candidates
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("test_canonical_ai_core_vec", canonical_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        ai_core = importlib.util.module_from_spec(spec)
        old_dbc = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(ai_core)
        finally:
            sys.dont_write_bytecode = old_dbc

        with mock.patch.dict(os.environ, {"MACSHELL_VEC_ACCEL_LIB": "  ~/custom/libvec_accel.so  ", "XDG_DATA_HOME": "/tmp/xdg-data"}, clear=False):
            cands = ai_core.vec_accel_candidates(here="/opt/assets")
        self.assertEqual(cands[0], os.path.expanduser("~/custom/libvec_accel.so"))
        self.assertEqual(cands[1], os.path.expanduser("~/.local/lib/macshell-ai/libvec_accel.so"))
        self.assertEqual(cands[2], os.path.expanduser("~/.local/lib/macshell-ai/libvec_dot.so"))
        self.assertEqual(cands[3], "/tmp/xdg-data/macshell/lib/libvec_accel.so")
        self.assertEqual(cands[4], "/tmp/xdg-data/macshell/lib/libvec_dot.so")
        self.assertEqual(cands[5], "/opt/assets/libvec_accel.so")
        self.assertEqual(cands[6], "/opt/assets/libvec_dot.so")
        self.assertEqual(len(cands), len(set(cands)))

    def test_single_canonical_spotlight_index_helpers(self):
        """Item 588 #2, #7, #10: Spotlight snapshot-delta, sorted intersection, and trigram helpers live in spotlight_index_core.py.

        `spotlight_providers_core.py` and `spotlight_search_core.py` previously duplicated ~400 lines
        of snapshot dir encoding/decoding/dirty checks, `_intersect_sorted_arrays`, `_ascii_trigram_keys`,
        `_posting_add`, `_snapshot_cache_dir`, `_snapshot_path`, `_discard_corrupt_snapshot`, and
        an unused `bigram_tokens_ascii` binding. Thin 1-statement delegators remain allowed for test compatibility.
        """
        from array import array
        import importlib.util
        import struct
        import tempfile

        canon_rel = "MacShell/assets/spotlight_index_core.py"
        canon_path = ROOT / canon_rel
        offenders: list[str] = []
        if not canon_path.is_file():
            offenders.append(f"missing canonical module: {canon_rel}")

        shared_names = {
            "_encode_snapshot_dirs",
            "_decode_snapshot_dirs",
            "_snapshot_dirty_dirs",
            "_intersect_sorted_arrays",
            "_ascii_trigram_keys",
            "_posting_add",
            "_snapshot_cache_dir",
            "_snapshot_path",
            "_discard_corrupt_snapshot",
            "_trim_heap",
            "_snapshot_marshal_head_paths",
            "_decode_snapshot_head",
            "_snapshot_gc",
        }

        def _is_thin_index_delegator(fn: ast.FunctionDef) -> bool:
            body = [
                s for s in fn.body
                if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str))
            ]
            if len(body) != 1 or not isinstance(body[0], (ast.Return, ast.Expr)):
                return False
            src_seg = ast.unparse(body[0])
            return "_index_core()" in src_seg

        for rel in (
            "MacShell/assets/spotlight_providers_core.py",
            "MacShell/assets/spotlight_search_core.py",
        ):
            src = _read_repo_text(ROOT / rel)
            if "bigram_tokens_ascii" in src:
                offenders.append(f"{rel}: unused bigram_tokens_ascii binding must be removed from Spotlight")
            tree = ast.parse(src, filename=rel)
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and node.name in shared_names:
                    if not _is_thin_index_delegator(node):
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate implementation of {node.name} (delegate to {canon_rel})"
                        )
                if isinstance(node, ast.FunctionDef) and node.name in ("_ai_core", "_vec_accel", "_vec_accel_reset"):
                    if not _is_thin_index_delegator(node):
                        offenders.append(
                            f"{rel}:{node.lineno}: duplicate implementation of {node.name} (delegate to {canon_rel})"
                        )

        if canon_path.is_file():
            canon_src = _read_repo_text(canon_path)
            if "bigram_tokens_ascii" in canon_src:
                offenders.append(f"{canon_rel}: unused bigram_tokens_ascii binding must not exist in Spotlight")

        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} duplicated Spotlight index helper(s):\n" + "\n".join(offenders),
        )

        spec = importlib.util.spec_from_file_location("_inv_spotlight_index_core", str(canon_path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for attr in (
            "ai_core",
            "vec_accel",
            "vec_accel_reset",
            "ascii_trigram_keys",
            "intersect_sorted_arrays",
            "posting_add",
            "snapshot_cache_dir",
            "snapshot_path",
            "discard_corrupt_snapshot",
            "encode_snapshot_dirs",
            "decode_snapshot_dirs",
            "snapshot_dirty_dirs",
            "trim_heap",
            "snapshot_marshal_head_paths",
            "decode_snapshot_head",
            "snapshot_gc",
        ):
            self.assertTrue(hasattr(mod, attr), f"{canon_rel} must export {attr}")
        for rel in (
            "MacShell/assets/spotlight_providers_core.py",
            "MacShell/assets/spotlight_search_core.py",
        ):
            src = _read_repo_text(ROOT / rel)
            for const in ("_SNAP_MAX_AGE_S", "_SNAP_CACHE_CAP_BYTES", "_SNAP_HEAD_READ"):
                self.assertNotRegex(
                    src, rf"(?m)^{const}\s*=", f"{rel}: {const} belongs in {canon_rel}"
                )
            header = re.search(r'(?m)^_SNAP_HEADER = struct\.Struct\("([^"]+)"\)', src)
            magic = re.search(r'(?m)^_SNAP_MAGIC = (b"[^"]+")', src)
            self.assertIsNotNone(header, f"{rel}: _SNAP_HEADER layout not found")
            self.assertIsNotNone(magic, f"{rel}: _SNAP_MAGIC not found")
            self.assertEqual(struct.calcsize(header.group(1)), mod.SNAP_HEADER_SIZE, f"{rel}: header size drifted from snapshot GC decoder")
            self.assertIn(ast.literal_eval(magic.group(1)), mod.SNAP_MAGICS, f"{rel}: snapshot magic unknown to snapshot GC decoder")

        # Behavioral roundtrip + edge cases
        sample = {"/tmp/a": 123456789, "/tmp/b/c": 987654321}
        self.assertEqual(mod.decode_snapshot_dirs(mod.encode_snapshot_dirs(sample)), sample)
        with self.assertRaises(ValueError):
            mod.decode_snapshot_dirs(b"\x01\x00")
        self.assertEqual(list(mod.intersect_sorted_arrays([])), [])
        self.assertEqual(
            list(mod.intersect_sorted_arrays([array("I", [1, 3, 5, 7]), array("I", [2, 3, 7, 9])])),
            [3, 7],
        )
        self.assertEqual(mod.ascii_trigram_keys("ab"), set())
        self.assertEqual(mod.ascii_trigram_keys("abcd"), {"abc", "bcd"})
        with tempfile.TemporaryDirectory(prefix="inv-snap-dir-") as td:
            st_ns = os.stat(td).st_mtime_ns
            dirty, count = mod.snapshot_dirty_dirs({td: st_ns, os.path.join(td, "missing"): 1})
            self.assertEqual(count, 1)
            self.assertEqual(dirty, [os.path.join(td, "missing")])

    def test_single_canonical_vec_accel_loader(self):
        """Item 588 #10: libvec_accel.so CDLL loading and ABI symbol binding must go through ai_core.py.

        Bans local `ctypes.CDLL` loaders for `vec_accel` across Spotlight, semantic search, and
        live transcribe cores, and bans redundant consecutive `return None` except blocks in
        `semantic_search_core._bigram_tokens_c`.
        """
        import importlib.util
        import tempfile
        import types

        canon_rel = "MacShell/assets/ai_core.py"
        offenders: list[str] = []

        vec_markers = (
            "vec_accel",
            "dot_f32_batch",
            "intersect_u32_sorted",
            "extract_ascii_trigrams_u32",
            "build_trigram_csr_ascii",
            "s16le_to_f32",
            "frames_rms_s16le",
        )
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py") or rel == canon_rel:
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            src = _read_repo_text(path)
            if "CDLL" not in src:
                continue
            tree = ast.parse(src, filename=rel)
            for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
                fn_src = ast.get_source_segment(src, fn) or ""
                if "CDLL(" not in fn_src:
                    continue
                if any(marker in fn_src or marker in fn.name for marker in vec_markers):
                    offenders.append(
                        f"{rel}:{fn.lineno}: local CDLL loader for vec_accel in {fn.name} (use {canon_rel}.load_vec_accel_cdll / load_vec_accel_symbol)"
                    )

        # Verify no redundant consecutive `except ...: return None` + `except Exception: return None`
        sem_path = ROOT / "MacShell" / "assets" / "semantic_search_core.py"
        sem_src = _read_repo_text(sem_path)
        sem_tree = ast.parse(sem_src, filename=str(sem_path))
        for node in ast.walk(sem_tree):
            if isinstance(node, ast.Try) and len(node.handlers) >= 2:
                for h1, h2 in zip(node.handlers, node.handlers[1:]):
                    if (
                        isinstance(h2.type, ast.Name)
                        and h2.type.id == "Exception"
                        and ast.dump(ast.Module(body=h1.body, type_ignores=[]))
                        == ast.dump(ast.Module(body=h2.body, type_ignores=[]))
                    ):
                        offenders.append(
                            f"MacShell/assets/semantic_search_core.py:{h2.lineno}: redundant catch-all except Exception with identical body"
                        )

        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} fragmented vec_accel loader / redundant-except issue(s):\n" + "\n".join(offenders),
        )

        spec = importlib.util.spec_from_file_location("_inv_ai_vec_loader", str(ROOT / canon_rel))
        ai_core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ai_core)
        for attr in ("load_vec_accel_cdll", "bind_vec_accel_symbols", "load_vec_accel_symbol"):
            self.assertTrue(hasattr(ai_core, attr), f"{canon_rel} must export {attr}")

        # Behavioral checks: missing file, corrupt ELF error reporting, and ABI version gating.
        lib, path, abi, isa, err = ai_core.load_vec_accel_cdll(candidates=["/nonexistent/libvec_accel.so"])
        self.assertIsNone(lib)
        self.assertEqual((path, abi, isa, err), ("", 0, 0, ""))

        with tempfile.TemporaryDirectory(prefix="inv-vec-corrupt-") as td:
            bad = Path(td) / "corrupt.so"
            bad.write_bytes(b"not-an-elf")
            lib, path, abi, isa, err = ai_core.load_vec_accel_cdll(candidates=[str(bad)])
            self.assertIsNone(lib)
            self.assertIn(str(bad), err)

        fake_fn = types.SimpleNamespace(argtypes=None, restype=None)
        fake_v3 = types.SimpleNamespace(argtypes=None, restype=None)
        fake_lib = types.SimpleNamespace(fn_v1=fake_fn, fn_v3=fake_v3)
        bound_v1 = ai_core.bind_vec_accel_symbols(
            fake_lib,
            {"fn_v1": ([], None, 1), "fn_v3": ([], None, 3), "missing": ([], None, 1)},
            abi_version=1,
        )
        self.assertIs(bound_v1["fn_v1"], fake_fn)
        self.assertIsNone(bound_v1["fn_v3"])
        self.assertIsNone(bound_v1["missing"])
        bound_v3 = ai_core.bind_vec_accel_symbols(
            fake_lib,
            {"fn_v1": ([], None, 1), "fn_v3": ([], None, 3)},
            abi_version=3,
        )
        self.assertIs(bound_v3["fn_v3"], fake_v3)

    def test_single_canonical_launcher_bootstrap(self):
        """Item 588 #8: `_runtime_dir()` and `_stdin_waiting()` must live in `_launcher_boot.py`.

        Bans local re-implementations of XDG_RUNTIME_DIR/run-user resolution or FIONREAD (`0x541B`)
        checks in `MacShell/assets/*.py` outside `_launcher_boot.py` (thin delegators allowed), and
        verifies `_launcher_boot.py` has zero heavy top-level imports so launcher cold-start stays flat.
        """
        import importlib.util
        import tempfile

        canon_rel = "MacShell/assets/_launcher_boot.py"
        canon_path = ROOT / canon_rel
        offenders: list[str] = []

        heavy_top = {
            "os", "subprocess", "json", "ctypes", "sqlite3", "threading", "importlib",
            "re", "shutil", "pathlib", "urllib", "socket", "http", "ai_core", "ai_runtime",
        }
        if not canon_path.is_file():
            offenders.append(f"{canon_rel}: canonical zero-dep launcher bootstrap module missing")
        else:
            canon_tree = ast.parse(_read_repo_text(canon_path), filename=canon_rel)
            for node in canon_tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        if top in heavy_top:
                            offenders.append(f"{canon_rel}:{node.lineno}: heavy top-level import {alias.name!r}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".", 1)[0]
                    if top in heavy_top:
                        offenders.append(f"{canon_rel}:{node.lineno}: heavy top-level import from {node.module!r}")

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py") or rel == canon_rel:
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            src = _read_repo_text(path)
            tree = ast.parse(src, filename=rel)
            for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
                if fn.name not in ("_runtime_dir", "runtime_dir", "_stdin_waiting", "stdin_waiting"):
                    continue
                fn_src = ast.get_source_segment(src, fn) or ""
                if (
                    "/run/user/" in fn_src
                    or "0x541B" in fn_src
                    or "0x541b" in fn_src
                    or "ioctl(" in fn_src
                    or ("XDG_RUNTIME_DIR" in fn_src and "XDG_STATE_HOME" in fn_src)
                ):
                    offenders.append(
                        f"{rel}:{fn.lineno}: duplicate {fn.name}() implementation (delegate to {canon_rel})"
                    )

        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} duplicate launcher bootstrap helper(s):\n" + "\n".join(offenders),
        )

        spec = importlib.util.spec_from_file_location("_inv_launcher_boot", str(canon_path))
        boot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot)
        self.assertTrue(callable(getattr(boot, "runtime_dir", None)))
        self.assertTrue(callable(getattr(boot, "stdin_waiting", None)))

        # Behavioral checks: runtime_dir respects XDG_RUNTIME_DIR and never falls back to /tmp.
        with tempfile.TemporaryDirectory(prefix="inv-boot-rt-") as td:
            old_env = dict(os.environ)
            try:
                os.environ["XDG_RUNTIME_DIR"] = td
                self.assertEqual(boot.runtime_dir(), td)
                os.environ.pop("XDG_RUNTIME_DIR", None)
                os.environ["XDG_STATE_HOME"] = td
                rd = boot.runtime_dir()
                self.assertFalse(rd.startswith("/tmp/"), f"runtime_dir fell back to /tmp: {rd}")
                self.assertTrue(rd.startswith("/run/user/") or rd == os.path.join(td, "macshell", "run"))
            finally:
                os.environ.clear()
                os.environ.update(old_env)

        # stdin_waiting: pipe with queued byte -> True, closed write-end (EOF) -> False.
        r_fd, w_fd = os.pipe()
        try:
            self.assertFalse(boot.stdin_waiting(r_fd))
            os.write(w_fd, b"x")
            self.assertTrue(boot.stdin_waiting(r_fd))
            os.read(r_fd, 1)
            os.close(w_fd)
            w_fd = -1
            self.assertFalse(boot.stdin_waiting(r_fd))
        finally:
            os.close(r_fd)
            if w_fd >= 0:
                os.close(w_fd)

    def test_launcher_fast_path_single_source_of_truth(self):
        """Item 588 #9: launcher fast paths must share canonical lightweight helpers with their cores.

        - `live-transcribe.py` and `live_transcribe_core.py` share `_transcribe_paths.py` + `ai_runtime.py`
          (no mirrored `DEFAULT_MODELS`, `_stt_profile`, or binary candidate path lists in the launcher).
        - `screenshot-search.py` and `screenshot_search_core.py` share `_screenshot_tag.py`
          (no mirrored `_ATTRS`, `_GEOM`, `_hyprctl`, `_hit`, `_pick`, `_resolve`, or xattr loop).
        """
        import importlib.util

        tp_rel = "MacShell/assets/_transcribe_paths.py"
        st_rel = "MacShell/assets/_screenshot_tag.py"
        tp_path = ROOT / tp_rel
        st_path = ROOT / st_rel
        offenders: list[str] = []

        heavy_top = {
            "subprocess", "json", "ctypes", "sqlite3", "threading", "importlib",
            "re", "shutil", "pathlib", "urllib", "socket", "http", "ai_core", "ai_runtime",
        }
        for rel, path, ban_os in ((tp_rel, tp_path, True), (st_rel, st_path, True)):
            if not path.is_file():
                offenders.append(f"{rel}: canonical shared fast-path helper module missing")
                continue
            tree = ast.parse(_read_repo_text(path), filename=rel)
            banned = heavy_top | ({"os"} if ban_os else set())
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        if top in banned:
                            offenders.append(f"{rel}:{node.lineno}: heavy top-level import {alias.name!r}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".", 1)[0]
                    if top in banned:
                        offenders.append(f"{rel}:{node.lineno}: heavy top-level import from {node.module!r}")

        # 9A: live-transcribe.py & live_transcribe_core.py must not mirror each other or ai_runtime.py.
        lt_rel = "MacShell/assets/live-transcribe.py"
        lt_src = _read_repo_text(ROOT / lt_rel)
        lt_tree = ast.parse(lt_src, filename=lt_rel)
        for node in lt_tree.body:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "DEFAULT_MODELS":
                        offenders.append(f"{lt_rel}:{node.lineno}: mirrored DEFAULT_MODELS dict (use ai_runtime.DEFAULT_MODELS)")
            elif isinstance(node, ast.FunctionDef) and node.name in (
                "_config_settings", "_stt_profile", "_which", "_first_existing", "_model_path",
            ):
                offenders.append(f"{lt_rel}:{node.lineno}: mirrored helper {node.name}() (use _transcribe_paths / ai_runtime)")
        for marker in ("transcribe-cli", "llama-b12977", "llama-completion", "cohere-transcribe-2.0"):
            if marker in lt_src:
                offenders.append(f"{lt_rel}: duplicated binary/model path literal {marker!r} (use _transcribe_paths)")

        lt_core_rel = "MacShell/assets/live_transcribe_core.py"
        lt_core_src = _read_repo_text(ROOT / lt_core_rel)
        for marker in ("llama-b12977", '"transcribe-fast", "bin"'):
            if marker in lt_core_src:
                offenders.append(
                    f"{lt_core_rel}: duplicated binary candidate literal {marker!r} (delegate to {tp_rel})"
                )

        # 9B: screenshot-search.py & screenshot_search_core.py must share _screenshot_tag.py.
        ss_rel = "MacShell/assets/screenshot-search.py"
        ss_src = _read_repo_text(ROOT / ss_rel)
        ss_tree = ast.parse(ss_src, filename=ss_rel)
        for node in ss_tree.body:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id in ("_ATTRS", "_GEOM"):
                        offenders.append(f"{ss_rel}:{node.lineno}: mirrored constant {tgt.id} (use {st_rel})")
            elif isinstance(node, ast.FunctionDef) and node.name in (
                "_hyprctl", "_hit", "_pick", "_resolve", "_child_env", "_clean",
            ):
                offenders.append(f"{ss_rel}:{node.lineno}: mirrored tagging helper {node.name}() (use {st_rel})")
        for marker in ("user.macshell.window_class", "posix_spawnp", "setxattr"):
            if marker in ss_src:
                offenders.append(f"{ss_rel}: duplicated tagging logic {marker!r} (use {st_rel})")

        ss_core_rel = "MacShell/assets/screenshot_search_core.py"
        ss_core_src = _read_repo_text(ROOT / ss_core_rel)
        ss_core_tree = ast.parse(ss_core_src, filename=ss_core_rel)
        for node in ss_core_tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in (
                "monitor_contains", "pick_window_at", "resolve_hyprland_window", "write_window_xattrs",
            ):
                non_doc = [
                    s for s in node.body
                    if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str))
                ]
                fn_src = ast.get_source_segment(ss_core_src, node) or ""
                if len(non_doc) > 2 or "_tag_mod" not in fn_src:
                    offenders.append(
                        f"{ss_core_rel}:{node.lineno}: duplicate implementation of {node.name}() (delegate to {st_rel})"
                    )

        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} launcher fast-path duplication issue(s):\n" + "\n".join(offenders),
        )

        # Behavioral parity checks on canonical modules.
        spec_st = importlib.util.spec_from_file_location("_inv_screenshot_tag", str(st_path))
        st_mod = importlib.util.module_from_spec(spec_st)
        spec_st.loader.exec_module(st_mod)
        monitors = [
            {"name": "DP-1", "x": 0, "y": 0, "width": 2560, "height": 1440, "scale": 1,
             "activeWorkspace": {"id": 1}, "specialWorkspace": {"id": 0}},
        ]
        clients = [
            {"address": "0x1", "mapped": True, "hidden": False, "visible": True, "floating": False,
             "focusHistoryID": 2, "workspace": {"id": 1}, "at": [0, 0], "size": [2560, 1440],
             "class": "kitty", "title": "shell"},
            {"address": "0x2", "mapped": True, "hidden": False, "visible": True, "floating": True,
             "focusHistoryID": 1, "workspace": {"id": 1}, "at": [100, 100], "size": [800, 600],
             "class": "helium", "title": "GitHub"},
        ]
        self.assertTrue(st_mod.monitor_contains(monitors[0], 500, 500))
        self.assertFalse(st_mod.monitor_contains(monitors[0], 3000, 500))
        self.assertEqual(st_mod.pick_window_at(200, 200, monitors, clients, monitor_name="DP-1"), ("helium", "GitHub"))
        self.assertEqual(st_mod.pick_window_at(2000, 1000, monitors, clients, monitor_name="DP-1"), ("kitty", "shell"))

        spec_tp = importlib.util.spec_from_file_location("_inv_transcribe_paths", str(tp_path))
        tp_mod = importlib.util.module_from_spec(spec_tp)
        spec_tp.loader.exec_module(tp_mod)
        spec_rt = importlib.util.spec_from_file_location(
            "_inv_ai_runtime", str(ROOT / "MacShell" / "assets" / "ai_runtime.py")
        )
        rt_mod = importlib.util.module_from_spec(spec_rt)
        spec_rt.loader.exec_module(rt_mod)
        fast = tp_mod.idle_status_fast()
        self.assertEqual(rt_mod.DEFAULT_MODELS, tp_mod.DEFAULT_MODELS)
        self.assertEqual(fast["state"], "idle")
        self.assertFalse(fast["running"])
        self.assertIn("sttProfile", fast)
        self.assertIn("summaryModel", fast)

    def test_no_unmotivated_noqa_or_posix_bashism_suppression(self):
        """Every `# noqa` in shipped MacShell/assets/*.py and every `# shellcheck disable=` in shell scripts
        must state why; file-wide `# shellcheck disable=` headers and `#!/bin/sh` SC3xxx suppressions are banned.

        Unexplained `# noqa: BLE001` hides overly broad exception catches, file-wide or unexplained
        `# shellcheck disable=` directives hide real shell defects, and `# shellcheck disable=SC3067`
        inside a `#!/bin/sh` script breaks on non-bash POSIX shells (e.g. dash).
        """
        import io
        import tokenize

        noqa_re = re.compile(r"(?i)#\s*noqa\b")
        noqa_e402_re = re.compile(r"(?i)#\s*noqa:\s*[^\n]*\bE402\b")
        explained_noqa_re = re.compile(
            r"(?i)^#\s*noqa:\s*[A-Z0-9]+(?:\s*,\s*[A-Z0-9]+)*\s*(?:-|—|:|\(|#)\s*\S"
        )
        sc_disable_re = re.compile(r"#\s*shellcheck\s+disable=")
        explained_sc_disable_re = re.compile(
            r"^#\s*shellcheck\s+disable=SC\d{4}(?:\s*,\s*SC\d{4})*\s+#\s*\S"
        )
        sc3_re = re.compile(r"#\s*shellcheck\s+disable=[^\n]*\bSC3\d{3}\b")
        sc2012_re = re.compile(r"#\s*shellcheck\s+disable=[^\n]*\bSC2012\b")
        shell_shebang_re = re.compile(rb"^#!\s*/(?:usr/)?bin/(?:env\s+)?(?:ba)?sh\b")

        offenders: list[str] = []
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell/assets",
        ):
            if not rel.endswith(".py"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            src = _read_repo_text(path)
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type != tokenize.COMMENT:
                    continue
                if noqa_re.search(tok.string) and not explained_noqa_re.match(tok.string.strip()):
                    offenders.append(
                        f"{rel}:{tok.start[0]}: unexplained noqa suppression (tighten or add `- <why>`): {tok.string.strip()}"
                    )

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "tests",
        ):
            if not Path(rel).name.startswith("test_") or not rel.endswith(".py"):
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            src = _read_repo_text(path)
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type != tokenize.COMMENT:
                    continue
                if noqa_e402_re.search(tok.string):
                    offenders.append(
                        f"{rel}:{tok.start[0]}: E402 suppression in test (use py_helpers.import_from or top-level import): {tok.string.strip()}"
                    )

        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "install.sh", "hypr-macshell/scripts", "MacShell", "MacLock", "MacGreeter", "scripts", "contrib", "tests",
        ):
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            try:
                raw = _read_repo_bytes(path)
            except OSError:
                continue
            is_posix_sh = raw.startswith(b"#!/bin/sh")
            is_shell = rel.endswith(".sh") or bool(shell_shebang_re.match(raw[:80]))
            if not is_shell:
                continue
            seen_code = False
            for no, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
                stripped = line.strip()
                if is_posix_sh and sc3_re.search(line):
                    offenders.append(
                        f"{rel}:{no}: #!/bin/sh script suppresses POSIX bashism warning (use POSIX sh instead): {stripped}"
                    )
                if sc2012_re.search(line):
                    offenders.append(
                        f"{rel}:{no}: SC2012 suppression (use find/stat/globs instead of parsing ls): {stripped}"
                    )
                if sc_disable_re.search(stripped):
                    if not seen_code:
                        offenders.append(
                            f"{rel}:{no}: file-wide shellcheck disable header (fix warnings or scope inline with `# <why>`): {stripped}"
                        )
                    elif not explained_sc_disable_re.match(stripped):
                        offenders.append(
                            f"{rel}:{no}: unexplained shellcheck disable (add `# <why>`): {stripped}"
                        )
                if stripped and not stripped.startswith("#"):
                    seen_code = True

        self.assertEqual(
            offenders,
            [],
            f"Found {len(offenders)} crept lint suppression(s):\n" + "\n".join(offenders),
        )

    def test_no_bytecode_or_archives(self):
        top_dirs = (
            "MacShell", "MacLock", "MacGreeter", "MacInstaller", "shared", "compat",
            "tests", "scripts", "contrib", "docs", "hypr-macshell", "tools",
        )
        tracked = git_paths("ls-files", "-z", "--", *top_dirs)
        untracked = git_paths("ls-files", "--others", "--exclude-standard", "-z", "--", *top_dirs)
        bad: list[str] = []
        for rel in sorted(set(tracked) | set(untracked)):
            lower = rel.lower()
            parts = Path(rel).parts
            if "__pycache__" in parts or lower.endswith(BYTECODE_SUFFIXES):
                bad.append(f"bytecode: {rel}")
            elif is_archive(rel):
                bad.append(f"archive: {rel}")

        # Non-recursive top-level entry sweep: covers top-level files and catches unexpected
        # new top-level directories (which are still walked below so artifacts are never missed).
        seen_top_dirs: set[str] = set()
        for entry in sorted(os.scandir(ROOT), key=lambda e: e.name):
            if entry.name == ".git":
                continue
            if entry.is_dir(follow_symlinks=False):
                seen_top_dirs.add(entry.name)
                if entry.name == "__pycache__":
                    bad.append(f"bytecode dir: {entry.name}")
                for root_s, dirs, files in os.walk(entry.path, followlinks=False):
                    for d in dirs:
                        if d == "__pycache__":
                            bad.append(f"bytecode dir: {Path(root_s, d).relative_to(ROOT)}")
                    for f in files:
                        frel = str(Path(root_s, f).relative_to(ROOT))
                        lower = frel.lower()
                        if lower.endswith(BYTECODE_SUFFIXES):
                            bad.append(f"bytecode: {frel}")
                        elif is_archive(frel):
                            bad.append(f"archive: {frel}")
            else:
                lower = entry.name.lower()
                if lower.endswith(BYTECODE_SUFFIXES):
                    bad.append(f"bytecode: {entry.name}")
                elif is_archive(entry.name):
                    bad.append(f"archive: {entry.name}")
        missing_top_dirs = sorted(set(top_dirs) - seen_top_dirs)
        self.assertEqual(
            missing_top_dirs,
            [],
            f"explicit top-level directory list out of sync with repo: missing {missing_top_dirs}",
        )
        self.assertEqual(bad, [], "disallowed bytecode/archive artifacts:\n" + "\n".join(bad))

    def test_single_canonical_llama_warmup(self):
        """Llama background warm-up dedup + lock-guarded thread must live canonically in ai_core.py."""
        ai_core_rel = "MacShell/assets/ai_core.py"
        ai_core_tree = ast.parse(_read_repo_text(ROOT / ai_core_rel), filename=ai_core_rel)
        canonical_fn = next(
            (
                node
                for node in ai_core_tree.body
                if isinstance(node, ast.FunctionDef) and node.name == "start_llama_warmup"
            ),
            None,
        )
        self.assertIsNotNone(
            canonical_fn,
            f"{ai_core_rel} must define canonical top-level start_llama_warmup()",
        )
        outer_with = any(isinstance(n, ast.With) for n in canonical_fn.body)
        nested_fns = [n for n in canonical_fn.body if isinstance(n, ast.FunctionDef)]
        self.assertTrue(outer_with, f"{ai_core_rel}:start_llama_warmup must guard state under a with-lock")
        self.assertTrue(nested_fns, f"{ai_core_rel}:start_llama_warmup must define its background worker function")
        self.assertTrue(
            any(isinstance(n, ast.With) for fn in nested_fns for n in ast.walk(fn)),
            f"{ai_core_rel}:start_llama_warmup background worker must also re-check proc/_stopping under lock",
        )

        offenders: list[str] = []
        consumers_seen: set[str] = set()
        expected_consumers = {
            "MacShell/assets/notif_ai_core.py",
            "MacShell/assets/writing_tools_core.py",
        }
        for rel in sorted(git_paths("ls-files", "-z", "--", "MacShell/assets/*.py")):
            if rel == ai_core_rel:
                continue
            tree = ast.parse(_read_repo_text(ROOT / rel), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "_warm_up":
                    calls_canonical = False
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Call):
                            fn = sub.func
                            if (isinstance(fn, ast.Attribute) and fn.attr == "start_llama_warmup") or (
                                isinstance(fn, ast.Name) and fn.id == "start_llama_warmup"
                            ):
                                calls_canonical = True
                            if isinstance(fn, ast.Attribute) and fn.attr == "Thread":
                                offenders.append(
                                    f"{rel}:{sub.lineno}: _warm_up spawns Thread directly instead of ai_core.start_llama_warmup"
                                )
                            if isinstance(fn, ast.Attribute) and fn.attr == "http_json":
                                offenders.append(
                                    f"{rel}:{sub.lineno}: _warm_up calls http_json directly instead of ai_core.start_llama_warmup"
                                )
                        if isinstance(sub, ast.Constant) and sub.value == "_warm_key":
                            offenders.append(
                                f"{rel}:{sub.lineno}: _warm_up manages _warm_key locally instead of ai_core.start_llama_warmup"
                            )
                        if isinstance(sub, ast.Attribute) and sub.attr == "_warm_key":
                            offenders.append(
                                f"{rel}:{sub.lineno}: _warm_up manages _warm_key locally instead of ai_core.start_llama_warmup"
                            )
                    if calls_canonical:
                        consumers_seen.add(rel)
                    else:
                        offenders.append(
                            f"{rel}:{node.lineno}: _warm_up must delegate to ai_core.start_llama_warmup"
                        )
                elif isinstance(node, ast.Assign):
                    for tgt in node.targets:
                        if isinstance(tgt, ast.Attribute) and tgt.attr == "_warm_key":
                            if not (isinstance(node.value, ast.Constant) and node.value.value is None):
                                offenders.append(
                                    f"{rel}:{node.lineno}: non-None _warm_key assignment outside ai_core.py"
                                )

        self.assertEqual(offenders, [], "Duplicated llama warm-up logic:\n" + "\n".join(offenders))
        self.assertEqual(
            consumers_seen,
            expected_consumers,
            f"Expected {sorted(expected_consumers)} to delegate _warm_up to ai_core.start_llama_warmup, got {sorted(consumers_seen)}",
        )

        # Behavioral lock-discipline & dedup test on ai_core.start_llama_warmup
        import importlib.util

        spec = importlib.util.spec_from_file_location("ai_core_warmup_inv", ROOT / ai_core_rel)
        ai_core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ai_core)

        class RecordingLock:
            def __init__(self):
                self._lock = threading.RLock()
                self._tls = threading.local()
                self.acquires = 0

            def __enter__(self):
                self._lock.acquire()
                self._tls.depth = getattr(self._tls, "depth", 0) + 1
                self.acquires += 1
                return self

            def __exit__(self, exc_type, exc, tb):
                self._tls.depth -= 1
                self._lock.release()

            @property
            def held(self) -> bool:
                return getattr(self._tls, "depth", 0) > 0

        class GuardedOwner:
            def __init__(self, lock):
                self._lock = lock
                self._proc = object()
                self._stop = False
                self.port = 12345
                self.key = "secret"
                self._warm_key = None
                self.unlocked_reads: list[str] = []

            @property
            def proc(self):
                if not self._lock.held:
                    self.unlocked_reads.append("proc")
                return self._proc

            @property
            def _stopping(self):
                if not self._lock.held:
                    self.unlocked_reads.append("_stopping")
                return self._stop

        lock = RecordingLock()
        owner = GuardedOwner(lock)
        posted: list[tuple] = []
        done = threading.Event()

        def fake_http(host, port, method, path, body, key, timeout):
            posted.append((host, port, method, path, body, key, timeout))
            done.set()
            return 200, {}

        self.assertTrue(
            ai_core.start_llama_warmup(owner, lock, {"max_tokens": 1}, thread_name="inv-warmup", http_fn=fake_http)
        )
        self.assertTrue(done.wait(3.0), "warm-up worker thread did not run")
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][2:4], ("POST", "/v1/chat/completions"))
        self.assertEqual(owner.unlocked_reads, [], f"unlocked proc/_stopping reads: {owner.unlocked_reads}")
        self.assertGreaterEqual(lock.acquires, 2, "lock must be acquired in both caller and worker thread")

        # Dedup for same (proc, port)
        self.assertFalse(
            ai_core.start_llama_warmup(owner, lock, {"max_tokens": 1}, thread_name="inv-warmup", http_fn=fake_http)
        )

        # Worker skips POST if _stopping flips before worker acquires lock
        lock2 = RecordingLock()
        owner2 = GuardedOwner(lock2)
        posted2: list[tuple] = []
        with lock2:
            started = ai_core.start_llama_warmup(
                owner2, lock2, {"max_tokens": 1}, thread_name="inv-warmup-stop", http_fn=lambda *a: posted2.append(a)
            )
            self.assertTrue(started)
            owner2._stop = True
        # Give worker thread a moment to run and exit cleanly
        deadline = threading.Event()
        deadline.wait(0.15)
        self.assertEqual(posted2, [], "worker must skip POST when _stopping flipped before lock re-check")
        self.assertEqual(owner2.unlocked_reads, [])

    def test_single_canonical_path_lookup(self):
        """PATH executable lookup must live canonically in `_launcher_boot.py` without `shutil`."""
        import importlib.util

        canon_rel = "MacShell/assets/_launcher_boot.py"
        standalone_rel = "MacShell/assets/screenshot-index-check.py"
        canon_path = ROOT / canon_rel
        canon_tree = ast.parse(_read_repo_text(canon_path), filename=canon_rel)
        canon_fns = {n.name for n in canon_tree.body if isinstance(n, ast.FunctionDef)}
        self.assertIn("which", canon_fns, f"{canon_rel} must define canonical which()")
        self.assertIn("clear_which_cache", canon_fns, f"{canon_rel} must define clear_which_cache()")

        offenders: list[str] = []
        for rel in sorted(git_paths("ls-files", "-z", "--", "MacShell/assets/*.py")):
            if rel == canon_rel:
                continue
            src = _read_repo_text(ROOT / rel)
            tree = ast.parse(src, filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get_exec_path":
                    offenders.append(f"{rel}:{node.lineno}: local os.get_exec_path() scan (delegate to {canon_rel})")
                if isinstance(node, (ast.Assign, ast.AnnAssign)):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for tgt in targets:
                        if isinstance(tgt, ast.Name) and tgt.id in ("_WHICH_CACHE", "_WHICH_LOCK"):
                            offenders.append(
                                f"{rel}:{node.lineno}: local {tgt.id} (use canonical cache in {canon_rel})"
                            )
                if isinstance(node, ast.FunctionDef) and node.name in ("which", "_which", "find_program"):
                    if rel == standalone_rel:
                        continue
                    has_scan = any(
                        isinstance(sub, ast.For)
                        or (
                            isinstance(sub, ast.Call)
                            and isinstance(sub.func, ast.Attribute)
                            and sub.func.attr in ("access", "get_exec_path", "split")
                        )
                        for sub in ast.walk(node)
                    )
                    if has_scan:
                        offenders.append(
                            f"{rel}:{node.lineno}: hand-written PATH lookup in {node.name}() (delegate to {canon_rel})"
                        )
                if isinstance(node, ast.For):
                    for_src = ast.get_source_segment(src, node) or ""
                    if (
                        "PATH" in for_src
                        and ".split(" in for_src
                        and "access(" in for_src
                    ):
                        if rel == standalone_rel:
                            if "_launcher_boot.py" not in src:
                                offenders.append(
                                    f"{rel}:{node.lineno}: must prefer sibling _launcher_boot.py when present"
                                )
                            if "isfile(" not in for_src or "continue" not in for_src:
                                offenders.append(
                                    f"{rel}:{node.lineno}: standalone PATH fallback must skip empty segments and require isfile()"
                                )
                        else:
                            offenders.append(
                                f"{rel}:{node.lineno}: inline PATH scan loop (delegate to {canon_rel})"
                            )

        self.assertEqual(offenders, [], "Duplicated/unsafe PATH lookup(s):\n" + "\n".join(offenders))

        # Behavioral checks on canonical _launcher_boot.which()
        spec = importlib.util.spec_from_file_location("_inv_launcher_boot_which", str(canon_path))
        boot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot)
        boot.clear_which_cache()
        self.addCleanup(boot.clear_which_cache)

        self.assertEqual(boot.which("sh"), shutil.which("sh") or "")
        self.assertEqual(boot.which("macshell-no-such-tool-595"), "")
        self.assertEqual(boot.which(""), "")
        self.assertEqual(boot.which("sh", env={}), shutil.which("sh", path="/bin:/usr/bin") or "")
        self.assertEqual(boot.which("sh", env={"PATH": ""}), "")

        with tempfile.TemporaryDirectory(prefix="inv-which-") as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            # Executable directory with same name must be rejected
            exec_dir = bin_dir / "tool_dir"
            exec_dir.mkdir()
            exec_dir.chmod(0o755)
            # Non-executable regular file must be rejected
            noexec = bin_dir / "tool_noexec"
            noexec.write_text("#!/bin/sh\n", encoding="utf-8")
            noexec.chmod(0o644)
            # Real executable file + symlink
            real_exe = bin_dir / "tool_ok"
            real_exe.write_text("#!/bin/sh\n", encoding="utf-8")
            real_exe.chmod(0o755)
            link_exe = bin_dir / "tool_link"
            link_exe.symlink_to(real_exe)

            self.assertEqual(boot.which("tool_dir", env={"PATH": str(bin_dir)}), "")
            self.assertEqual(boot.which("tool_noexec", env={"PATH": str(bin_dir)}), "")
            self.assertEqual(boot.which("tool_ok", env={"PATH": str(bin_dir)}), str(real_exe))
            self.assertEqual(boot.which("tool_link", env={"PATH": str(bin_dir)}), str(link_exe))
            self.assertEqual(boot.which(str(real_exe), env={"PATH": ""}), str(real_exe))
            self.assertEqual(boot.which(str(exec_dir), env={"PATH": ""}), "")

            # CWD safety on empty PATH segments
            cwd_prog = root / "cwd_only_tool"
            cwd_prog.write_text("#!/bin/sh\n", encoding="utf-8")
            cwd_prog.chmod(0o755)
            old_cwd = os.getcwd()
            os.chdir(root)
            self.addCleanup(os.chdir, old_cwd)
            for path_val in ("", ":", f"/nonexistent{os.pathsep}", f"{os.pathsep}/nonexistent"):
                self.assertEqual(boot.which(cwd_prog.name, env={"PATH": path_val}), "")

            # Cached mode: hits cache without touching disk, bounded to <= 64 entries, clearable
            ephemeral = bin_dir / "tool_cached"
            ephemeral.write_text("#!/bin/sh\n", encoding="utf-8")
            ephemeral.chmod(0o755)
            env_c = {"PATH": str(bin_dir)}
            self.assertEqual(boot.which("tool_cached", env=env_c, cached=True), str(ephemeral))
            ephemeral.unlink()
            self.assertEqual(
                boot.which("tool_cached", env=env_c, cached=True),
                str(ephemeral),
                "cached=True must serve warm hit from RAM cache",
            )
            boot.clear_which_cache()
            self.assertEqual(boot.which("tool_cached", env=env_c, cached=True), "")

            for idx in range(80):
                boot.which(f"missing_tool_{idx}", env=env_c, cached=True)
            self.assertLessEqual(len(boot._WHICH_STATE["cache"]), 64)

            # Concurrency sanity under cached=True
            errors: list[Exception] = []

            def worker(tid: int) -> None:
                try:
                    for j in range(30):
                        res = boot.which("tool_ok" if j % 2 == 0 else f"miss_{tid}_{j}", env=env_c, cached=True)
                        if j % 2 == 0 and res != str(real_exe):
                            raise AssertionError(f"unexpected result: {res!r}")
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(t,)) for t in range(6)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(5.0)
            self.assertEqual(errors, [])

        # Zero-dep subprocess check: _launcher_boot.which must not pull in os/shutil/bz2/lzma/threading
        probe = (
            "import sys; "
            f"ns={{'__file__': {str(canon_path)!r}}}; "
            f"exec(compile(open({str(canon_path)!r}).read(), {str(canon_path)!r}, 'exec'), ns); "
            "assert ns['which']('sh', cached=True); "
            "bad = sorted(m for m in ('os','shutil','bz2','lzma','threading') if m in sys.modules); "
            "print(','.join(bad))"
        )
        res = subprocess.run(
            [sys.executable, "-S", "-I", "-B", "-c", probe],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "", f"unexpected stdlib imports pulled in by which(): {res.stdout.strip()}")

    def test_shared_module_manifest_and_contrast_single_source(self):
        """Every tracked file in shared/ must be registered in scripts/sync-shared.sh (including stale-import checks),
        and luminance/contrast helpers must live canonically in shared/Contrast.js without QML/JS copies.
        """
        sync_sh = _read_repo_text(ROOT / "scripts" / "sync-shared.sh")
        m_files = re.search(r"shared_files=\((.*?)\)", sync_sh, re.S)
        self.assertIsNotNone(m_files, "scripts/sync-shared.sh must declare shared_files=(...)")
        listed = set(m_files.group(1).split())
        tracked = {
            rel[len("shared/"):]
            for rel in git_paths("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "shared")
            if rel.startswith("shared/")
        }
        self.assertEqual(
            sorted(tracked - listed),
            [],
            f"files in shared/ missing from scripts/sync-shared.sh shared_files: {sorted(tracked - listed)}",
        )
        self.assertEqual(
            sorted(listed - tracked),
            [],
            f"entries in scripts/sync-shared.sh shared_files missing on disk: {sorted(listed - tracked)}",
        )

        # Every top-level shared/*.js module must be covered by sync-shared.sh's stale local-import check.
        m_stale = re.search(r'import "\(([^"]+)\)\\\.js"', sync_sh)
        self.assertIsNotNone(m_stale, "scripts/sync-shared.sh must check stale local imports of shared/*.js")
        stale_covered = set(m_stale.group(1).split("|"))
        top_shared_js = {f[:-3] for f in tracked if f.endswith(".js") and "/" not in f}
        self.assertEqual(
            sorted(top_shared_js - stale_covered),
            [],
            f"shared/*.js modules missing from sync-shared.sh stale-import check: {sorted(top_shared_js - stale_covered)}",
        )

        # Canonical shared/Contrast.js must exist and no other QML/JS file may duplicate luminance/contrast helpers.
        contrast_js = ROOT / "shared" / "Contrast.js"
        self.assertTrue(contrast_js.is_file(), "canonical shared/Contrast.js must exist")
        dup_re = re.compile(r"\bfunction\s+(?:_lin|_lum|_ratio|contrastOn|accentText)\s*\(")
        lum_formula_re = re.compile(r"0\.2126\s*\*\s*\w+\([^)]*\.r\)\s*\+\s*0\.7152\s*\*\s*\w+\([^)]*\.g\)")
        offenders: list[str] = []
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell", "MacLock", "MacInstaller", "shared",
        ):
            if not rel.endswith((".qml", ".js")) or rel == "shared/Contrast.js":
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            for no, line in enumerate(_read_repo_text(path).splitlines(), 1):
                if dup_re.search(line) or lum_formula_re.search(line):
                    offenders.append(f"{rel}:{no}: duplicated contrast/luminance helper (use shared/Contrast.js): {line.strip()}")
        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_check_sh_covers_all_shell_scripts(self):
        """scripts/check.sh must discover *.sh dynamically via git ls-files and cover every tracked shell script."""
        check_src = _read_repo_text(ROOT / "scripts" / "check.sh")
        self.assertTrue(
            re.search(r"git ls-files[^\n]*'\*\.sh'", check_src),
            "scripts/check.sh must discover *.sh dynamically via git ls-files '*.sh'",
        )

        # Extract the sh_files_arr definition block between `# Shell scripts,` and `bg_syntax()`
        start = check_src.index("# Shell scripts,")
        end = check_src.index("\nbg_syntax()", start)
        block = check_src[start:end]

        with tempfile.TemporaryDirectory(prefix="inv-shfiles-") as td:
            res = subprocess.run(
                [
                    "bash",
                    "-c",
                    f'work={shlex.quote(td)}; fail=0\n{block}\n'
                    'for f in "${sh_files_arr[@]}"; do printf "%s\\0" "$f"; done',
                ],
                cwd=str(ROOT),
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace"))
            covered = {p for p in res.stdout.decode("utf-8").split("\0") if p}

        shell_shebang_re = re.compile(rb"^#!\s*/(?:usr/)?bin/(?:env\s+)?(?:ba)?sh\b")
        expected: set[str] = set()
        for rel in git_paths("ls-files", "-z"):
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            if rel.endswith(".sh") or shell_shebang_re.match(_read_repo_bytes(path)[:80]):
                expected.add(rel)

        missing = sorted(expected - covered)
        self.assertEqual(missing, [], f"shell scripts missed by scripts/check.sh sh_files_arr: {missing}")

        # Regression: filenames containing spaces must survive discovery and shell_syntax_check intact.
        sh_syn_start = check_src.index("shell_syntax_check() {")
        sh_syn_end = check_src.index("\nsyntax_checks() {", sh_syn_start)
        sh_syn_fn = check_src[sh_syn_start:sh_syn_end]
        with tempfile.TemporaryDirectory(prefix="inv-shspace-") as td:
            repo = Path(td) / "repo"
            work = Path(td) / "work"
            cache = Path(td) / "cache"
            repo.mkdir()
            work.mkdir()
            spaced = repo / "has space.sh"
            spaced.write_text("#!/bin/sh\nx=1\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True, timeout=15)
            subprocess.run(["git", "add", "has space.sh"], cwd=str(repo), check=True, timeout=15)
            harness = (
                f"work={shlex.quote(str(work))}\n"
                f"cache_base={shlex.quote(str(cache))}\n"
                "fail=0\n"
                'run() { "$@" || fail=1; }\n'
                f"{block}\n"
                'sh_files_arr=("has space.sh")\n'
                f"{sh_syn_fn}\n"
                "shell_syntax_check\n"
                'exit "$fail"\n'
            )
            # First verify discovery itself preserves "has space.sh" as a single array element.
            disc = subprocess.run(
                [
                    "bash",
                    "-c",
                    f"work={shlex.quote(str(work))}; fail=0\n{block}\n"
                    'for f in "${sh_files_arr[@]}"; do printf "%s\\0" "$f"; done',
                ],
                cwd=str(repo),
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(disc.returncode, 0, disc.stderr.decode("utf-8", "replace"))
            disc_items = [p for p in disc.stdout.decode("utf-8").split("\0") if p]
            self.assertIn("has space.sh", disc_items, f"spaced filename was split during discovery: {disc_items!r}")

            syn = subprocess.run(
                ["bash", "-c", harness],
                cwd=str(repo),
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(syn.returncode, 0, syn.stdout + syn.stderr)
            self.assertIn("shell syntax: 1 ran, 0 cached", syn.stdout)

    def test_single_canonical_own_key_helper(self):
        """Own-property prototype-key checks must live canonically in shared/OwnKey.js; no duplicate ownKey() helpers
        or unsafe obj.hasOwnProperty(...) direct method calls in QML/JS.
        """
        own_key_js = ROOT / "shared" / "OwnKey.js"
        self.assertTrue(own_key_js.is_file(), "canonical shared/OwnKey.js must exist")
        src_canon = _read_repo_text(own_key_js)
        self.assertRegex(src_canon, r"\bfunction\s+has\s*\(", "shared/OwnKey.js must export has(obj, key)")

        dup_re = re.compile(r"\bfunction\s+ownKey\s*\(")
        unsafe_has_own_re = re.compile(r"(?<!Object\.prototype)\.\s*hasOwnProperty\s*\(")
        offenders: list[str] = []
        for rel in git_paths(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", "MacShell", "MacLock", "MacInstaller", "shared",
        ):
            if not rel.endswith((".qml", ".js")) or rel == "shared/OwnKey.js":
                continue
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            for no, line in enumerate(_read_repo_text(path).splitlines(), 1):
                if dup_re.search(line):
                    offenders.append(f"{rel}:{no}: duplicated ownKey() helper (use shared/OwnKey.js): {line.strip()}")
                if unsafe_has_own_re.search(line):
                    offenders.append(
                        f"{rel}:{no}: unsafe direct .hasOwnProperty() call (use shared/OwnKey.js): {line.strip()}"
                    )
        self.assertEqual(offenders, [], "\n".join(offenders))

        # Behavioral verification of shared/OwnKey.js on prototype keys, null-prototype objects, and nullish values.
        node_script = (
            "const fs = require('node:fs');\n"
            f"const src = fs.readFileSync({str(own_key_js)!r}, 'utf8').replace(/^\\s*\\.pragma\\s+library\\s*/m, '');\n"
            "const OwnKey = new Function(src + '\\nreturn { has };')();\n"
            "const assert = require('node:assert/strict');\n"
            "assert.equal(OwnKey.has(null, 'a'), false);\n"
            "assert.equal(OwnKey.has(undefined, 'a'), false);\n"
            "assert.equal(OwnKey.has({}, 'constructor'), false);\n"
            "assert.equal(OwnKey.has({}, 'toString'), false);\n"
            "assert.equal(OwnKey.has({}, '__proto__'), false);\n"
            "assert.equal(OwnKey.has(Object.create({ inherited: 1 }), 'inherited'), false);\n"
            "const np = Object.create(null); np.x = 1;\n"
            "assert.equal(OwnKey.has(np, 'x'), true);\n"
            "assert.equal(OwnKey.has(np, 'y'), false);\n"
            "const wp = JSON.parse('{\"__proto__\":[1],\"hasOwnProperty\":2}');\n"
            "assert.equal(OwnKey.has(wp, '__proto__'), true);\n"
            "assert.equal(OwnKey.has(wp, 'hasOwnProperty'), true);\n"
        )
        res = subprocess.run(["node", "-e", node_script], capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(res.returncode, 0, f"shared/OwnKey.js behavioral check failed:\n{res.stderr}")

    def test_strict_timing_single_source(self):
        """Unit tests must import STRICT_TIMING from tests/strict_timing.py or tests/strict_timing.mjs rather than
        re-parsing MACSHELL_STRICT_TIMING inline.
        """
        py_mod = ROOT / "tests" / "strict_timing.py"
        mjs_mod = ROOT / "tests" / "strict_timing.mjs"
        self.assertTrue(py_mod.is_file(), "tests/strict_timing.py must exist")
        self.assertTrue(mjs_mod.is_file(), "tests/strict_timing.mjs must exist")

        offenders: list[str] = []
        for rel in git_paths("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "tests"):
            name = os.path.basename(rel)
            path = ROOT / rel
            if path.is_symlink() or not path.is_file():
                continue
            if name.startswith("test_") and name.endswith(".mjs"):
                for no, line in enumerate(_read_repo_text(path).splitlines(), 1):
                    if "MACSHELL_STRICT_TIMING" in line:
                        offenders.append(f"{rel}:{no}: import STRICT_TIMING from ./strict_timing.mjs: {line.strip()}")
            elif name.startswith("test_") and name.endswith(".py") and name != "test_repo_invariants.py":
                for no, line in enumerate(_read_repo_text(path).splitlines(), 1):
                    if re.search(r'os\.environ(?:\.get)?\s*[\[\(]\s*["\']MACSHELL_STRICT_TIMING["\']', line):
                        offenders.append(f"{rel}:{no}: import STRICT_TIMING from strict_timing: {line.strip()}")
        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_tab_mixer_extension_and_ladybird_helper_parity(self):
        """Chromium MV3 and Ladybird tab-mixer extensions ship standalone background.js files for packaging;
        guard their shared volume/injection/listing helpers against silent drift.
        """
        ext_src = _read_repo_text(ROOT / "contrib" / "helium-tab-mixer" / "extension" / "background.js")
        lb_src = _read_repo_text(ROOT / "contrib" / "helium-tab-mixer" / "ladybird" / "background.js")

        # Exact match for the regex constant (compared raw so // inside the regex literal is preserved verbatim).
        const_re = re.compile(r"^const\s+PERMANENT_INJECT_ERROR\s*=.*;$", re.M)
        ext_const = const_re.search(ext_src)
        lb_const = const_re.search(lb_src)
        self.assertIsNotNone(ext_const, "PERMANENT_INJECT_ERROR missing in extension/background.js")
        self.assertIsNotNone(lb_const, "PERMANENT_INJECT_ERROR missing in ladybird/background.js")
        self.assertEqual(
            ext_const.group(0).strip(),
            lb_const.group(0).strip(),
            "PERMANENT_INJECT_ERROR drifted between extension/background.js and ladybird/background.js",
        )

        def extract_fn(src: str, name: str) -> str:
            m = re.search(rf"(?:async\s+)?function\s+{re.escape(name)}\s*\(", src)
            self.assertIsNotNone(m, f"function {name} missing")
            open_idx = src.index("{", m.start())
            depth = 0
            for idx in range(open_idx, len(src)):
                ch = src[idx]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return src[m.start() : idx + 1]
            self.fail(f"unclosed function {name}")

        def normalize_fn(body: str) -> str:
            body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
            body = re.sub(r"(?<!:)//[^\n]*", "", body)
            body = re.sub(r"\bext\.", "chrome.", body)
            return re.sub(r"\s+", " ", body).strip()

        shared_fns = (
            "clampVolume",
            "volumeOf",
            "shouldList",
            "domainOf",
            "isPermanentInjectError",
            "ensureInjected",
            "sendVolume",
            "onHostMessage",
        )
        for fn_name in shared_fns:
            ext_norm = normalize_fn(extract_fn(ext_src, fn_name))
            lb_norm = normalize_fn(extract_fn(lb_src, fn_name))
            self.assertEqual(
                ext_norm,
                lb_norm,
                f"tab-mixer helper {fn_name}() drifted between extension/background.js and ladybird/background.js",
            )

        # Sanity-check that a real behavioral mutation is caught by the normalizer.
        self.assertNotEqual(
            normalize_fn(extract_fn(ext_src, "clampVolume")),
            normalize_fn(extract_fn(lb_src.replace("Math.min(100, v)", "Math.min(99, v)", 1), "clampVolume")),
        )


if __name__ == "__main__":
    unittest.main()
