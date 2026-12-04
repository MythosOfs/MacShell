import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote, urlparse

try:
    from PyQt6.QtCore import QUrl as _QUrl
except Exception:
    _QUrl = None


ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST_PATH = ROOT / "tests" / "qml_ast_allowlist.json"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "qml_isolation"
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

# Unified Qt6 C++ audit tool:
#   --ast <cfg_dir> <other_name> <repo_root> <allowlist_tsv> <file...>
#       Category-based deny-by-default audit using Qt6's own QQmlJS::Lexer + Parser + AST::Visitor:
#       (1) Any binding or assignment to a property named source/url/path (qualified or unqualified,
#           on any type incl. Binding, PropertyChanges, custom Loader subclasses, etc.) must be a
#           repo-internal string literal unless explicitly allowlisted by file:line.
#       (2) Any computed member assignment `x[expr] = ...` with non-literal key is rejected unless
#           explicitly allowlisted by file:line; literal key "source"/"url"/"path" enforces (1).
#       (3) Any reference (alias, value, destructuring, or call) to Qt.createComponent /
#           Qt.createQmlObject / Qt.include / XMLHttpRequest / Qt[...] / incubateObject / setSource /
#           Qt.resolvedUrl is rejected unless it is a direct call with a repo-internal string literal
#           (or explicitly allowlisted).
#       (4) Any .import (single- or double-quoted) or QML import must resolve inside cfg_dir.
#   --runtime <stubs_dir> <file...>
#       Instantiates QML files offscreen (including simulated initial properties for standalone
#       required-property components) with QQmlEngine::addUrlInterceptor and reports every
#       intercepted URL plus QQmlComponent::status() and create() success per file.
QML_AUDIT_CPP = r"""
#include <QCoreApplication>
#include <QDir>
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
        if (!isWithinDir(local, cfgDir))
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

static ExpressionNode *unwrapExpr(ExpressionNode *e) {
    while (auto *ne = cast<NestedExpression *>(e))
        e = ne->expression;
    return e;
}

static bool extractLiteralSource(ExpressionNode *e, QString &outLit) {
    e = unwrapExpr(e);
    if (!e) return false;
    if (auto *sl = cast<StringLiteral *>(e)) {
        outLit = sl->value.toString();
        return true;
    }
    if (auto *ce = cast<CallExpression *>(e)) {
        if (auto *fm = cast<FieldMemberExpression *>(unwrapExpr(ce->base))) {
            if (auto *id = cast<IdentifierExpression *>(unwrapExpr(fm->base))) {
                if (id->name == QLatin1String("Qt") && fm->name == QLatin1String("resolvedUrl")) {
                    if (ce->arguments && !ce->arguments->next) {
                        if (auto *arg = cast<StringLiteral *>(unwrapExpr(ce->arguments->expression))) {
                            outLit = arg->value.toString();
                            return true;
                        }
                    }
                }
            }
        }
    }
    return false;
}

static bool isSensitiveProp(const QString &prop) {
    return prop == QLatin1String("source")
        || prop == QLatin1String("url")
        || prop == QLatin1String("path");
}

static bool isSafeNonUrlPathLiteral(const QString &typeName, const QString &propLast, const QString &lit) {
    if (propLast != QLatin1String("path")) return false;
    if (typeName == QLatin1String("PathSvg")) return true;
    if (lit.startsWith(QLatin1String("/proc/")) || lit.endsWith(QLatin1String(".json")) || lit.endsWith(QLatin1String(".md")))
        return true;
    return false;
}

class AstAuditor : public Visitor {
public:
    QString filePath;
    QString relPath;
    QString cfgDir;
    QString otherName;
    QString src;
    const std::set<QString> *allowlist = nullptr;
    std::vector<QString> typeStack;
    std::set<Node *> allowedDirectQtCallees;
    std::set<Node *> allowedDirectSetSourceCallees;
    std::vector<QString> violations;

    bool isAllowlisted(const QString &kind, quint32 line, const QString &target) const {
        if (!allowlist) return false;
        QString key = relPath + QLatin1Char('\t') + QString::number(line)
            + QLatin1Char('\t') + kind + QLatin1Char('\t') + target;
        return allowlist->count(key) > 0;
    }

    void addViolation(Node *n, const QString &msg) {
        quint32 line = n ? n->firstSourceLocation().startLine : 0;
        violations.push_back(QStringLiteral("%1:%2: %3").arg(relPath).arg(line).arg(msg));
    }

    void checkComponentSourceExpr(Node *n, ExpressionNode *expr, const QString &ctx) {
        QString lit;
        if (!extractLiteralSource(expr, lit)) {
            addViolation(n, ctx + QStringLiteral(": non-literal source rejected (deny-by-default): ") + sliceSrc(src, expr));
            return;
        }
        QString err = checkUrlInModule(filePath, lit, cfgDir);
        if (!err.isEmpty())
            addViolation(n, ctx + QStringLiteral(": ") + err);
    }

    void inspectBindingObject(UiObjectInitializer *init) {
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
            auto *psl = cast<StringLiteral *>(unwrapExpr(propExpr));
            bool targetsSensitive = !psl || isSensitiveProp(psl->value.toString());
            if (targetsSensitive) {
                if (!valExpr)
                    addViolation(init, QStringLiteral("Binding targeting source/url/path (or dynamic property) missing literal value"));
                else
                    checkComponentSourceExpr(valNode, valExpr, QStringLiteral("Binding(property)"));
            }
        }
    }

    void throwRecursionDepthError() override {}

    // Category (4): QML imports (both quoted local paths and module URIs)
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

    bool visit(UiObjectDefinition *node) override {
        QString tname = qualifiedName(node->qualifiedTypeNameId);
        int dot = tname.lastIndexOf(QLatin1Char('.'));
        QString shortName = dot >= 0 ? tname.mid(dot + 1) : tname;
        typeStack.push_back(shortName);
        if (shortName == QLatin1String("Binding"))
            inspectBindingObject(node->initializer);
        return true;
    }
    void endVisit(UiObjectDefinition *) override {
        if (!typeStack.empty()) typeStack.pop_back();
    }

    bool visit(UiObjectBinding *node) override {
        QString tname = qualifiedName(node->qualifiedTypeNameId);
        int dot = tname.lastIndexOf(QLatin1Char('.'));
        QString shortName = dot >= 0 ? tname.mid(dot + 1) : tname;
        typeStack.push_back(shortName);
        if (shortName == QLatin1String("Binding"))
            inspectBindingObject(node->initializer);
        return true;
    }
    void endVisit(UiObjectBinding *) override {
        if (!typeStack.empty()) typeStack.pop_back();
    }

    // Category (1a): ANY UiScriptBinding whose final property segment is source / url / path
    // Covers unqualified `source:` on Loader, OwnedLoader, PropertyChanges, FileView, Image,
    // AND qualified `sourceLoader.source:` inside Binding {} or anywhere else!
    bool visit(UiScriptBinding *node) override {
        QString prop = qualifiedName(node->qualifiedId);
        QString last = prop.contains(QLatin1Char('.')) ? prop.section(QLatin1Char('.'), -1) : prop;
        if (!isSensitiveProp(last)) return true;

        QString curType = typeStack.empty() ? QString() : typeStack.back();
        auto *es = cast<ExpressionStatement *>(node->statement);
        ExpressionNode *rhs = es ? es->expression : nullptr;
        QString lit;
        if (extractLiteralSource(rhs, lit)) {
            if (isSafeNonUrlPathLiteral(curType, last, lit))
                return true;
            QString err = checkUrlInModule(filePath, lit, cfgDir);
            if (!err.isEmpty())
                addViolation(node, prop + QStringLiteral(": ") + err);
            return true;
        }
        quint32 line = node->firstSourceLocation().startLine;
        if (isAllowlisted(QStringLiteral("BIND"), line, prop))
            return true;
        addViolation(node, prop + QStringLiteral(": non-literal source/url/path binding rejected (deny-by-default): ") + sliceSrc(src, node->statement));
        return true;
    }

    // Category (1b) & Category (2): Imperative assignments to .source/.url/.path AND computed x[expr] = ...
    bool visit(BinaryExpression *node) override {
        if (node->op != QSOperator::Assign) return true;
        ExpressionNode *lhs = unwrapExpr(node->left);
        ExpressionNode *rhs = unwrapExpr(node->right);
        quint32 line = node->firstSourceLocation().startLine;

        if (auto *fm = cast<FieldMemberExpression *>(lhs)) {
            QString prop = fm->name.toString();
            if (isSensitiveProp(prop)) {
                QString lit;
                if (extractLiteralSource(rhs, lit)) {
                    if (lit.isEmpty()) return true;
                    QString err = checkUrlInModule(filePath, lit, cfgDir);
                    if (!err.isEmpty())
                        addViolation(node, sliceSrc(src, lhs) + QStringLiteral(" =: ") + err);
                    return true;
                }
                QString lhsText = sliceSrc(src, lhs);
                if (isAllowlisted(QStringLiteral("ASSIGN"), line, lhsText))
                    return true;
                addViolation(node, lhsText + QStringLiteral(" =: non-literal source/url/path assignment rejected (deny-by-default): ") + sliceSrc(src, rhs));
            }
            return true;
        }

        if (auto *am = cast<ArrayMemberExpression *>(lhs)) {
            if (auto *ksl = cast<StringLiteral *>(unwrapExpr(am->expression))) {
                QString key = ksl->value.toString();
                if (isSensitiveProp(key)) {
                    QString lit;
                    if (extractLiteralSource(rhs, lit)) {
                        if (lit.isEmpty()) return true;
                        QString err = checkUrlInModule(filePath, lit, cfgDir);
                        if (!err.isEmpty())
                            addViolation(node, sliceSrc(src, lhs) + QStringLiteral(" =: ") + err);
                        return true;
                    }
                    addViolation(node, sliceSrc(src, lhs) + QStringLiteral(" =: non-literal source/url/path bracket assignment rejected (deny-by-default): ") + sliceSrc(src, rhs));
                }
                return true;
            }
            // Non-literal computed member assignment `x[expr] = ...` (deny-by-default unless allowlisted!)
            QString lhsText = sliceSrc(src, lhs);
            if (isAllowlisted(QStringLiteral("COMP_ASSIGN"), line, lhsText))
                return true;
            addViolation(node, QStringLiteral("computed member assignment rejected (deny-by-default): ") + lhsText + QStringLiteral(" = ") + sliceSrc(src, rhs));
        }
        return true;
    }

    // Category (3): Direct call validation (marks valid direct literal callees BEFORE child visit!)
    bool visit(CallExpression *node) override {
        ExpressionNode *base = unwrapExpr(node->base);
        ExpressionNode *arg0 = node->arguments ? node->arguments->expression : nullptr;
        quint32 line = node->firstSourceLocation().startLine;

        if (auto *fm = cast<FieldMemberExpression *>(base)) {
            QString mname = fm->name.toString();
            if (auto *id = cast<IdentifierExpression *>(unwrapExpr(fm->base))) {
                if (id->name == QLatin1String("Qt")) {
                    if (mname == QLatin1String("createComponent")
                        || mname == QLatin1String("createQmlObject")
                        || mname == QLatin1String("include")) {
                        QString lit;
                        if (extractLiteralSource(arg0, lit) && checkUrlInModule(filePath, lit, cfgDir).isEmpty()) {
                            allowedDirectQtCallees.insert(fm);
                        } else {
                            allowedDirectQtCallees.insert(fm); // emit specific diagnostic here once
                            checkComponentSourceExpr(node, arg0, QStringLiteral("Qt.") + mname + QStringLiteral("()"));
                        }
                    } else if (mname == QLatin1String("resolvedUrl")) {
                        QString lit;
                        QString argSlice = sliceSrc(src, arg0);
                        if ((extractLiteralSource(arg0, lit) && checkUrlInModule(filePath, lit, cfgDir).isEmpty())
                            || isAllowlisted(QStringLiteral("RESOLVED_URL"), line, argSlice)) {
                            allowedDirectQtCallees.insert(fm);
                        } else {
                            allowedDirectQtCallees.insert(fm);
                            checkComponentSourceExpr(node, arg0, QStringLiteral("Qt.resolvedUrl()"));
                        }
                    }
                }
            }
            if (mname == QLatin1String("setSource")) {
                allowedDirectSetSourceCallees.insert(fm);
                checkComponentSourceExpr(node, arg0, sliceSrc(src, base) + QStringLiteral("()"));
            } else if (mname == QLatin1String("incubateObject")) {
                addViolation(node, QStringLiteral("incubateObject() rejected (deny-by-default): ") + sliceSrc(src, node));
            }
        } else if (auto *id = cast<IdentifierExpression *>(base)) {
            if (id->name == QLatin1String("setSource"))
                checkComponentSourceExpr(node, arg0, QStringLiteral("setSource()"));
        } else if (auto *am = cast<ArrayMemberExpression *>(base)) {
            if (auto *ksl = cast<StringLiteral *>(unwrapExpr(am->expression))) {
                QString k = ksl->value.toString();
                if (k == QLatin1String("setSource") || k == QLatin1String("createComponent")
                    || k == QLatin1String("createQmlObject") || k == QLatin1String("include")
                    || k == QLatin1String("incubateObject") || k == QLatin1String("resolvedUrl")) {
                    addViolation(node, QStringLiteral("computed call [\"") + k + QStringLiteral("\"]() rejected (deny-by-default): ") + sliceSrc(src, node));
                }
            }
        }
        return true;
    }

    // Category (3): ANY reference to Qt.createComponent / createQmlObject / include / resolvedUrl
    // or .setSource / .incubateObject that is NOT an approved direct call (catches aliases & value passing!)
    bool visit(FieldMemberExpression *node) override {
        QString mname = node->name.toString();
        if (auto *id = cast<IdentifierExpression *>(unwrapExpr(node->base))) {
            if (id->name == QLatin1String("Qt")
                && (mname == QLatin1String("createComponent")
                    || mname == QLatin1String("createQmlObject")
                    || mname == QLatin1String("include")
                    || mname == QLatin1String("resolvedUrl"))) {
                if (!allowedDirectQtCallees.count(node)) {
                    addViolation(node, QStringLiteral("non-direct reference/alias to Qt.") + mname + QStringLiteral(" rejected (deny-by-default)"));
                }
            }
        }
        if (mname == QLatin1String("setSource") && !allowedDirectSetSourceCallees.count(node)) {
            addViolation(node, QStringLiteral("non-direct reference/alias to .setSource rejected (deny-by-default)"));
        }
        if (mname == QLatin1String("incubateObject")) {
            addViolation(node, QStringLiteral("reference to .incubateObject rejected (deny-by-default)"));
        }
        return true;
    }

    // Category (3): Destructuring from Qt (`const { createComponent } = Qt`)
    bool visit(PatternElement *node) override {
        if (node->bindingTarget && cast<ObjectPattern *>(node->bindingTarget) && node->initializer) {
            if (auto *id = cast<IdentifierExpression *>(unwrapExpr(node->initializer))) {
                if (id->name == QLatin1String("Qt")) {
                    addViolation(node, QStringLiteral("destructuring Qt object rejected (deny-by-default)"));
                }
            }
        }
        return true;
    }

    bool visit(ArrayMemberExpression *node) override {
        if (auto *id = cast<IdentifierExpression *>(unwrapExpr(node->base))) {
            if (id->name == QLatin1String("Qt")) {
                addViolation(node, QStringLiteral("computed access on Qt rejected (deny-by-default): ") + sliceSrc(src, node));
            }
        }
        return true;
    }

    bool visit(IdentifierExpression *node) override {
        if (node->name == QLatin1String("XMLHttpRequest")) {
            addViolation(node, QStringLiteral("XMLHttpRequest rejected (deny-by-default)"));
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

static std::set<QString> loadAllowlist(const QString &tsvPath) {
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

static int runAstMode(int argc, char **argv) {
    if (argc < 6) {
        std::fprintf(stderr, "usage: --ast <cfg_dir> <other_name> <repo_root> <allowlist_tsv> <file...>\n");
        return 2;
    }
    QString cfgDir = QString::fromLocal8Bit(argv[2]);
    QString otherName = QString::fromLocal8Bit(argv[3]);
    QString repoRoot = QDir::cleanPath(QString::fromLocal8Bit(argv[4]));
    std::set<QString> allowlist = loadAllowlist(QString::fromLocal8Bit(argv[5]));
    int totalViolations = 0;

    for (int i = 6; i < argc; ++i) {
        QString path = QString::fromLocal8Bit(argv[i]);
        QFile f(path);
        if (!f.open(QIODevice::ReadOnly)) {
            std::printf("VIOLATION\t%s:0: cannot open file\n", path.toUtf8().constData());
            ++totalViolations;
            continue;
        }
        QString src = QString::fromUtf8(f.readAll());
        QString cleanPath = QDir::cleanPath(path);
        QString rel = cleanPath.startsWith(repoRoot + QLatin1Char('/'))
            ? cleanPath.mid(repoRoot.size() + 1)
            : cleanPath;

        bool isQml = path.endsWith(QLatin1String(".qml"), Qt::CaseInsensitive);
        QString parseSrc = src;
        if (!isQml) {
            // Category (4): check JS `.import` with EITHER double OR single quotes!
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
            continue;
        }

        AstAuditor auditor;
        auditor.filePath = path;
        auditor.relPath = rel;
        auditor.cfgDir = cfgDir;
        auditor.otherName = otherName;
        auditor.src = parseSrc;
        auditor.allowlist = &allowlist;
        Node::accept(parser.rootNode(), &auditor);

        for (const QString &v : auditor.violations) {
            std::printf("VIOLATION\t%s\n", v.toUtf8().constData());
            ++totalViolations;
        }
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

static QVariantMap initialPropsForComponent(QQmlEngine &engine, const QString &fileName) {
    QVariantMap props;
    auto evalObj = [&](const QString &js) -> QVariant {
        return engine.evaluate(QStringLiteral("(") + js + QStringLiteral(")")).toVariant();
    };
    if (fileName == QLatin1String("PlayerArt.qml") || fileName == QLatin1String("PlayerBtn.qml")) {
        props.insert(QStringLiteral("wd"), evalObj(QStringLiteral(
            "{ artSrc: '', playing: false, hasPlayer: false, accent: '#007aff', dark: true, text: '#ffffff', text2: '#aaaaaa' }"
        )));
    } else if (fileName == QLatin1String("SPopUp.qml")) {
        props.insert(QStringLiteral("t"), evalObj(QStringLiteral(
            "{ text: '#ffffff', text2: '#aaaaaa', accent: '#007aff', bg: '#222222', border: '#444444', dark: true, fam: 'sans-serif', hover: '#333333' }"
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
            "{ unlocking: false, failed: false, authenticating: false, password: '', user: 'user', "
            "wallpaper: '', avatar: '', mediaSlot: 'top', canvasMode: 'none', aerialVideo: '', "
            "darkMode: true, accent: '#007aff', fontFamily: 'sans-serif', "
            "submit: function() {}, unlock: function() {} }"
        )));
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
        if (comp.status() == QQmlComponent::Ready) {
            QVariantMap initProps = initialPropsForComponent(engine, QFileInfo(path).fileName());
            std::unique_ptr<QObject> obj(
                initProps.isEmpty() ? comp.create() : comp.createWithInitialProperties(initProps)
            );
            created = obj ? 1 : 0;
            QCoreApplication::processEvents();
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
        return runAstMode(argc, argv);
    if (argc >= 2 && QString::fromLocal8Bit(argv[1]) == QLatin1String("--runtime"))
        return runRuntimeMode(argc, argv);
    std::fprintf(stderr, "usage: qml_audit (--ast | --runtime) ...\n");
    return 2;
}
"""


def strip_qml_comments(src: str) -> str:
    return CODE_TOKEN_RE.sub(
        lambda m: "" if m.group(0).startswith(("//", "/*")) else m.group(0),
        src,
    )


def git_paths(*args: str) -> list[str]:
    out = subprocess.check_output(["git", "-C", str(ROOT), *args])
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def is_archive(rel_path: str) -> bool:
    lower = rel_path.lower()
    return lower.endswith(ARCHIVE_SUFFIXES) or bool(TAR_VARIANT_RE.search(lower))


def is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def resolve_qml_url(source_file: Path, raw: str) -> tuple[str, Path | None]:
    """Resolve a decoded QML URL/path relative to source_file using Qt's QUrl::resolved semantics."""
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
    """Remove POSIX backslash-newline continuations outside single quotes (unquoted & double-quoted)."""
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
            # POSIX line continuation: discard both '\\' and '\n'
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
        if ch in ("'", '"'):
            quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _has_unquoted_subst_or_subshell(script: str) -> str | None:
    """Detect command substitution (`...` or $(...)) outside single quotes (after POSIX line continuations)."""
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
            if ch == "$" and i + 1 < n and script[i + 1] == "(":
                return "$(...) command substitution in double quotes"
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
        if ch == "$" and i + 1 < n and script[i + 1] == "(":
            return "unquoted $(...) command substitution"
        i += 1
    if quote is not None:
        return f"unterminated quote {quote!r}"
    return None


def _shell_tokenize(script: str) -> list[tuple[str, bool]]:
    """Quoting-aware POSIX shell tokenizer returning (token, is_operator) pairs.
    Strips POSIX line continuations outside single quotes first, preserves quoted characters like '|'
    inside words, and splits unquoted control operators (newline, ;, &, &&, |, ||, (, ), <, >, >>, >&)."""
    script = _strip_posix_line_continuations(script)
    subst_err = _has_unquoted_subst_or_subshell(script)
    if subst_err:
        raise ValueError(subst_err)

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
        if two in ("&&", "||", ";;", ">>", "<<", ">&", "<&", ">|"):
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


def verify_exec_argv(argv: list[str], expected_exec: str, depth: int = 0) -> str | None:
    """Recursively unwrap exec / env (incl. env -S) / nested shells and enforce no login flags & allowed target."""
    if depth > 8:
        return f"excessive command nesting: {argv!r}"
    if not argv:
        return "empty command"

    i = 0
    while i < len(argv) and argv[i] == "exec":
        i += 1
    argv = argv[i:]
    if not argv:
        return "bare exec without program"

    if Path(argv[0]).name == "env":
        j = 1
        while j < len(argv):
            tok = argv[j]
            if tok == "--":
                j += 1
                break
            if tok in ("-S", "--split-string"):
                if j + 1 >= len(argv):
                    return f"env {tok} missing operand"
                try:
                    expanded = shlex.split(argv[j + 1])
                except ValueError as err:
                    return f"unparseable env -S operand: {err}"
                return verify_exec_argv(expanded + argv[j + 2 :], expected_exec, depth + 1)
            if tok.startswith("--split-string="):
                try:
                    expanded = shlex.split(tok.split("=", 1)[1])
                except ValueError as err:
                    return f"unparseable env --split-string operand: {err}"
                return verify_exec_argv(expanded + argv[j + 1 :], expected_exec, depth + 1)
            if tok.startswith("-S") and len(tok) > 2:
                try:
                    expanded = shlex.split(tok[2:])
                except ValueError as err:
                    return f"unparseable env -S operand: {err}"
                return verify_exec_argv(expanded + argv[j + 1 :], expected_exec, depth + 1)
            if tok in ("-u", "--unset", "-C", "--chdir"):
                j += 2
                continue
            if tok.startswith("-") or ("=" in tok and not tok.startswith("/")):
                j += 1
                continue
            break
        return verify_exec_argv(argv[j:], expected_exec, depth + 1)

    exe = Path(argv[0]).name
    if exe in SHELL_NAMES:
        j = 1
        cmd_script: str | None = None
        while j < len(argv):
            tok = argv[j]
            if tok in ("--", "-") or not tok.startswith("-"):
                break
            if tok == "--login":
                return f"login shell option '--login' in {argv!r}"
            if tok.startswith("--"):
                j += 1
                continue
            flags = tok[1:]
            if "l" in flags:
                return f"login shell option '{tok}' in {argv!r}"
            if "o" in flags:
                if j + 1 < len(argv) and argv[j + 1] == "login":
                    return f"login shell option '-o login' in {argv!r}"
                j += 2
                continue
            if "c" in flags:
                if j + 1 >= len(argv):
                    return f"shell -c missing command operand in {argv!r}"
                cmd_script = argv[j + 1]
                break
            j += 1
        if cmd_script is not None:
            try:
                toks = _shell_tokenize(cmd_script)
            except ValueError as err:
                return f"unparseable nested shell command {cmd_script!r}: {err}"
            if any(is_op for _, is_op in toks):
                return f"nested shell script contains shell control operators: {cmd_script!r}"
            err = verify_exec_argv([t for t, _ in toks], expected_exec, depth + 1)
            return err or f"unexpected nested shell wrapper {argv!r} (expected direct exec of {expected_exec!r})"
        return f"unexpected shell invocation {argv!r}"

    if argv[0] != expected_exec:
        return f"unexpected session executable {argv[0]!r} (expected {expected_exec!r}) in {argv!r}"
    return None


def verify_greeter_launch_allowlist(cmd: list[str], expected_exec: str) -> str | None:
    """Strict quoting-aware allowlist for Greetd.launch:
    Accepts either direct argv [expected_exec, ...] or the exact logging wrapper
    `sh -c 'mkdir -p "$HOME/.cache" 2>/dev/null; exec <session_argv> >>"$HOME/.cache/macshell-session.log" 2>&1'`
    with POSIX line continuations stripped and zero extra unquoted shell control operators."""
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
        err = verify_exec_argv(outer, expected_exec)
        return err or f"Greetd.launch outer wrapper does not match allowlisted ['sh', '-c', '<inner>']: {outer!r}"

    try:
        toks = _shell_tokenize(outer[2])
    except ValueError as err:
        return f"unparseable inner script in Greetd.launch: {err}"

    forbidden_ops = {"\n", "&", "&&", "|", "||", "(", ")", ";;", "<", "<<", "<&", ">|"}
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
    session_argv = [t for t, _ in session_toks]
    return verify_exec_argv(session_argv, expected_exec)


def build_qml_stubs(stubs_dir: Path, fake_home: Path) -> None:
    """Stub Quickshell compositor modules so MacShell/shell.qml and MacLock/shell.qml (incl. WlSessionLock surface)
    instantiate offscreen."""
    qs = stubs_dir / "Quickshell"
    for rel in (
        "", "Wayland", "Hyprland", "Io", "Widgets",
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
        "Region 1.0 Region.qml\n"
        "Singleton 1.0 Scope.qml\n"
    )
    home_js = json.dumps(str(fake_home.resolve()))
    (qs / "Quickshell.qml").write_text(
        "pragma Singleton\nimport QtQuick\n"
        "QtObject {\n"
        "  property var screens: []\n"
        "  property string shellDir: ''\n"
        f"  function env(k) {{ return k === 'HOME' ? {home_js} : ''; }}\n"
        "  function execDetached(c) {}\n"
        "  function iconPath(n, f) { return ''; }\n"
        "  function shellPath(p) { return p; }\n"
        "}\n"
    )
    (qs / "ExclusionMode.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { enum Values { Ignore, Normal, Auto } }\n"
    )
    (qs / "Edges.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { enum Values { None = 0, Top = 1, Bottom = 2, Left = 4, Right = 8 } }\n"
    )
    (qs / "PopupAdjustment.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { enum Values { None = 0, Flip = 1, Slide = 2, Resize = 4 } }\n"
    )
    (qs / "QsMenuButtonType.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { enum Values { None = 0, CheckBox = 1, RadioButton = 2 } }\n"
    )
    (qs / "QsMenuOpener.qml").write_text(
        "import QtQuick\nQtObject { property var menu: null; property QtObject children: QtObject { property var values: [] } }\n"
    )
    (qs / "QsMenuEntry.qml").write_text(
        "import QtQuick\nQtObject { property string text: ''; property string icon: ''; property bool enabled: true; property bool isSeparator: false; property bool hasChildren: false; property int buttonType: 0; property int checkState: 0; function triggered() {} }\n"
    )
    (qs / "DesktopEntries.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { property QtObject applications: QtObject { property var values: [] }; function byId(id) { return null; } function heuristicLookup(n) { return null; } }\n"
    )
    (qs / "SystemClock.qml").write_text(
        "import QtQuick\nQtObject { enum Precision { Seconds, Minutes, Hours }\n property int precision: 0; property var date: new Date(); property int hours: 0; property int minutes: 0; property int seconds: 0 }\n"
    )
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
    (qs / "LazyLoader.qml").write_text("import QtQuick\nItem { property bool active: false; property bool loading: false; property Component component; property url source: ''; property var item: null }\n")
    (qs / "Region.qml").write_text("import QtQuick\nQtObject { default property list<QtObject> regions; property var item: null; property int x: 0; property int y: 0; property int width: 0; property int height: 0; property int intersection: 0 }\n")

    (qs / "Io" / "qmldir").write_text(
        "module Quickshell.Io\n"
        "Process 1.0 Process.qml\n"
        "FileView 1.0 FileView.qml\n"
        "IpcHandler 1.0 IpcHandler.qml\n"
        "StdioCollector 1.0 StdioCollector.qml\n"
        "SplitParser 1.0 SplitParser.qml\n"
        "Socket 1.0 Process.qml\n"
    )
    (qs / "Io" / "Process.qml").write_text(
        "import QtQuick\nQtObject {\n"
        "  property var command: []\n"
        "  property bool running: false\n"
        "  property var environment: ({})\n"
        "  property var stdout: null\n"
        "  property var stderr: null\n"
        "  property var stdinEnabled: false\n"
        "  signal started()\n"
        "  signal exited(int exitCode, int exitStatus)\n"
        "  function exec(c) {}\n"
        "  function write(s) {}\n"
        "}\n"
    )
    (qs / "Io" / "FileView.qml").write_text(
        "import QtQuick\nQtObject {\n"
        "  property string path: ''\n"
        "  property bool watchChanges: false\n"
        "  property bool atomicWrites: false\n"
        "  property bool blockWrites: false\n"
        "  property bool blockLoading: false\n"
        "  property bool blockAllReads: false\n"
        "  property bool preload: false\n"
        "  property bool printErrors: false\n"
        "  signal loaded()\n"
        "  signal fileChanged()\n"
        "  signal loadFailed(int error)\n"
        "  signal saveFailed(int error)\n"
        "  signal saved()\n"
        "  function text() { return ''; }\n"
        "  function setText(s) {}\n"
        "  function reload() {}\n"
        "}\n"
    )
    (qs / "Io" / "IpcHandler.qml").write_text("import QtQuick\nQtObject { property string target: '' }\n")
    (qs / "Io" / "StdioCollector.qml").write_text(
        "import QtQuick\nQtObject { property string text: ''; property bool waitForEnd: true; signal streamFinished() }\n"
    )
    (qs / "Io" / "SplitParser.qml").write_text(
        "import QtQuick\nQtObject { property string splitMarker: '\\n'; signal read(string data) }\n"
    )

    (qs / "Hyprland" / "qmldir").write_text(
        "module Quickshell.Hyprland\n"
        "singleton Hyprland 1.0 Hyprland.qml\n"
        "HyprlandFocusGrab 1.0 HyprlandFocusGrab.qml\n"
    )
    (qs / "Hyprland" / "Hyprland.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  property QtObject monitors: QtObject { property var values: [] }\n"
        "  property QtObject workspaces: QtObject { property var values: [] }\n"
        "  property QtObject toplevels: QtObject { property var values: [] }\n"
        "  property var focusedMonitor: null\n"
        "  property var focusedWorkspace: null\n"
        "  property var activeToplevel: null\n"
        "  signal rawEvent(var event)\n"
        "  function dispatch(cmd) {}\n"
        "  function refreshMonitors() {}\n"
        "  function refreshWorkspaces() {}\n"
        "  function refreshToplevels() {}\n"
        "}\n"
    )
    (qs / "Hyprland" / "HyprlandFocusGrab.qml").write_text(
        "import QtQuick\nQtObject { property bool active: false; property var windows: []; signal cleared() }\n"
    )

    (qs / "Wayland" / "qmldir").write_text(
        "module Quickshell.Wayland\n"
        "singleton WlrLayer 1.0 WlrLayer.qml\n"
        "singleton WlrKeyboardFocus 1.0 WlrKeyboardFocus.qml\n"
        "WlSessionLock 1.0 WlSessionLock.qml\n"
        "WlSessionLockSurface 1.0 WlSessionLockSurface.qml\n"
        "ScreencopyView 1.0 ScreencopyView.qml\n"
        "singleton ToplevelManager 1.0 ToplevelManager.qml\n"
    )
    (qs / "Wayland" / "WlrLayer.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { enum Values { Background, Bottom, Top, Overlay } }\n"
    )
    (qs / "Wayland" / "WlrKeyboardFocus.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { enum Values { None, Exclusive, OnDemand } }\n"
    )
    # Actually instantiate `surface` via Loader so LockScreen.qml initialization executes under the URL interceptor!
    (qs / "Wayland" / "WlSessionLock.qml").write_text(
        "import QtQuick\n"
        "Item {\n"
        "  id: lockStub\n"
        "  property bool locked: false\n"
        "  property bool secure: false\n"
        "  default property Component surface\n"
        "  Loader {\n"
        "    id: surfaceLoader\n"
        "    active: lockStub.surface !== null\n"
        "    sourceComponent: lockStub.surface\n"
        "  }\n"
        "}\n"
    )
    (qs / "Wayland" / "WlSessionLockSurface.qml").write_text(
        "import QtQuick\n"
        "Item {\n"
        "  property var screen: ({ name: 'DP-1', width: 1920, height: 1080 })\n"
        "  property color color: 'transparent'\n"
        "  width: 1920; height: 1080\n"
        "}\n"
    )
    (qs / "Wayland" / "ScreencopyView.qml").write_text(
        "import QtQuick\nItem { property var captureSource: null; property bool live: false; property bool paintCursor: false; property bool hasContent: false; property size sourceSize: Qt.size(0, 0); function captureFrame() {} }\n"
    )
    (qs / "Wayland" / "ToplevelManager.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { property QtObject toplevels: QtObject { property var values: [] }; property var activeToplevel: null }\n"
    )

    (qs / "Widgets" / "qmldir").write_text(
        "module Quickshell.Widgets\n"
        "IconImage 1.0 IconImage.qml\n"
        "ClippingRectangle 1.0 ClippingRectangle.qml\n"
        "WrapperMouseArea 1.0 WrapperMouseArea.qml\n"
    )
    (qs / "Widgets" / "IconImage.qml").write_text("import QtQuick\nImage { property string icon: ''; property real implicitSize: 16; property bool backer: false }\n")
    (qs / "Widgets" / "ClippingRectangle.qml").write_text("import QtQuick\nRectangle { property real contentUnderBorder: 0 }\n")
    (qs / "Widgets" / "WrapperMouseArea.qml").write_text("import QtQuick\nMouseArea { default property Item child }\n")

    (qs / "Services" / "Mpris" / "qmldir").write_text(
        "module Quickshell.Services.Mpris\n"
        "singleton Mpris 1.0 Mpris.qml\n"
        "singleton MprisLoopState 1.0 MprisLoopState.qml\n"
        "singleton MprisPlaybackState 1.0 MprisPlaybackState.qml\n"
    )
    (qs / "Services" / "Mpris" / "Mpris.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property QtObject players: QtObject { property var values: [] } }\n")
    (qs / "Services" / "Mpris" / "MprisLoopState.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { None, Track, Playlist } }\n")
    (qs / "Services" / "Mpris" / "MprisPlaybackState.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Stopped, Playing, Paused } }\n")

    (qs / "Services" / "Notifications" / "qmldir").write_text(
        "module Quickshell.Services.Notifications\n"
        "NotificationServer 1.0 NotificationServer.qml\n"
        "singleton NotificationUrgency 1.0 NotificationUrgency.qml\n"
    )
    (qs / "Services" / "Notifications" / "NotificationServer.qml").write_text(
        "import QtQuick\nQtObject {\n"
        "  property bool keepOnReload: false\n"
        "  property bool actionsSupported: true\n"
        "  property bool actionIconsSupported: true\n"
        "  property bool bodySupported: true\n"
        "  property bool bodyMarkupSupported: true\n"
        "  property bool bodyHyperlinksSupported: true\n"
        "  property bool bodyImagesSupported: true\n"
        "  property bool imageSupported: true\n"
        "  property bool inlineReplySupported: true\n"
        "  property bool persistenceSupported: true\n"
        "  property QtObject trackedNotifications: QtObject { property var values: [] }\n"
        "  signal notification(var notification)\n"
        "}\n"
    )
    (qs / "Services" / "Notifications" / "NotificationUrgency.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Low, Normal, Critical } }\n")

    (qs / "Services" / "Pipewire" / "qmldir").write_text(
        "module Quickshell.Services.Pipewire\n"
        "singleton Pipewire 1.0 Pipewire.qml\n"
        "PwObjectTracker 1.0 PwObjectTracker.qml\n"
        "singleton PwNodeType 1.0 PwNodeType.qml\n"
        "singleton PwLinkState 1.0 PwLinkState.qml\n"
    )
    (qs / "Services" / "Pipewire" / "Pipewire.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { property var defaultAudioSink: null; property var defaultAudioSource: null; property QtObject nodes: QtObject { property var values: [] }; property QtObject links: QtObject { property var values: [] }; property bool ready: false }\n"
    )
    (qs / "Services" / "Pipewire" / "PwObjectTracker.qml").write_text("import QtQuick\nQtObject { property var objects: [] }\n")
    (qs / "Services" / "Pipewire" / "PwNodeType.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { AudioSink = 1, AudioSource = 2, AudioOutStream = 3 } }\n")
    (qs / "Services" / "Pipewire" / "PwLinkState.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Active = 1 } }\n")

    (qs / "Services" / "SystemTray" / "qmldir").write_text(
        "module Quickshell.Services.SystemTray\n"
        "singleton SystemTray 1.0 SystemTray.qml\n"
    )
    (qs / "Services" / "SystemTray" / "SystemTray.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property QtObject items: QtObject { property var values: [] } }\n")

    (qs / "Services" / "UPower" / "qmldir").write_text(
        "module Quickshell.Services.UPower\n"
        "singleton UPower 1.0 UPower.qml\n"
        "singleton UPowerDeviceState 1.0 UPowerDeviceState.qml\n"
    )
    (qs / "Services" / "UPower" / "UPower.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { property var displayDevice: null; property QtObject devices: QtObject { property var values: [] }; property bool onBattery: false }\n"
    )
    (qs / "Services" / "UPower" / "UPowerDeviceState.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Charging = 1, Discharging = 2, FullyCharged = 4 } }\n")

    (qs / "Services" / "Pam" / "qmldir").write_text(
        "module Quickshell.Services.Pam\n"
        "PamContext 1.0 PamContext.qml\n"
        "singleton PamResult 1.0 PamResult.qml\n"
    )
    (qs / "Services" / "Pam" / "PamContext.qml").write_text(
        "import QtQuick\nQtObject {\n"
        "  property string config: ''\n"
        "  property string configDirectory: ''\n"
        "  property string user: ''\n"
        "  property bool active: false\n"
        "  property bool responseRequired: false\n"
        "  property string message: ''\n"
        "  property bool messageIsError: false\n"
        "  signal completed(int result)\n"
        "  signal pamMessage()\n"
        "  signal error(int error)\n"
        "  function start() {}\n"
        "  function respond(r) {}\n"
        "  function abort() {}\n"
        "}\n"
    )
    (qs / "Services" / "Pam" / "PamResult.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { enum Values { Success, Error, Failed } }\n")

    (qs / "Services" / "Greetd" / "qmldir").write_text(
        "module Quickshell.Services.Greetd\n"
        "singleton Greetd 1.0 Greetd.qml\n"
    )
    (qs / "Services" / "Greetd" / "Greetd.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { function launch(c, e, u) {} }\n")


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


def _compile_qml_audit(td: Path) -> Path:
    hdr = td / "stub_wlr.h"
    moc_cpp = td / "moc_stub_wlr.cpp"
    cpp = td / "qml_audit.cpp"
    bin_path = td / "qml_audit"
    hdr.write_text(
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
        "QML_DECLARE_TYPEINFO(StubWlrLayershell, QML_HAS_ATTACHED_PROPERTIES)\n",
        encoding="utf-8",
    )
    subprocess.run(["/usr/lib/qt6/moc", str(hdr), "-o", str(moc_cpp)], check=True, capture_output=True, text=True, timeout=20)
    cpp.write_text(QML_AUDIT_CPP, encoding="utf-8")

    pkg = subprocess.run(
        ["pkg-config", "--cflags", "--libs", "Qt6Quick", "Qt6Qml"],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    flags = shlex.split(pkg.stdout) + _qt6_private_include_flags()
    comp = subprocess.run(
        ["g++", "-std=c++17", "-fPIC", "-O1", f"-I{td}", str(cpp), str(moc_cpp), "-o", str(bin_path), *flags],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if comp.returncode != 0:
        raise AssertionError(f"failed to compile qml_audit.cpp:\n{comp.stderr[:1200]}")
    return bin_path


def _write_allowlist_tsv(td: Path, allowlist_json: Path | None) -> Path:
    tsv = td / "allowlist.tsv"
    if allowlist_json is None or not allowlist_json.is_file():
        tsv.write_text("", encoding="utf-8")
        return tsv
    entries = json.loads(allowlist_json.read_text(encoding="utf-8"))
    lines = [f"{e['file']}\t{e['line']}\t{e['kind']}\t{e['target']}" for e in entries]
    tsv.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tsv


def run_qt_two_stage_audit(
    configs: list[tuple[Path, str, list[Path], list[Path]]],
    repo_root: Path = ROOT,
    allowlist_json: Path | None = ALLOWLIST_PATH,
) -> tuple[list[tuple[Path, Path, int, str]], dict[str, tuple[int, int, str]], list[str]]:
    """Compile and run the unified Qt6 C++ audit tool:
    - Stage A (runtime): QQmlEngine::addUrlInterceptor + real instantiation of all QML components
    - Stage B (static): category-based Qt6 QQmlJS::Parser AST audit (deny-by-default)."""
    with tempfile.TemporaryDirectory(prefix="qml-audit-") as td_str:
        td = Path(td_str)
        bin_path = _compile_qml_audit(td)
        allow_tsv = _write_allowlist_tsv(td, allowlist_json)
        stubs = td / "stubs"
        build_qml_stubs(stubs, td)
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

        runtime_violations: list[tuple[Path, Path, int, str]] = []
        runtime_statuses: dict[str, tuple[int, int, str]] = {}
        ast_violations: list[str] = []

        for cfg_dir, other_name, qml_files, code_files in configs:
            cfg_resolved = cfg_dir.resolve()

            if qml_files:
                r = subprocess.run(
                    [str(bin_path), "--runtime", "-I", str(stubs), *[str(p.resolve()) for p in qml_files]],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                if r.returncode != 0:
                    raise AssertionError(f"qml_audit --runtime failed (rc={r.returncode}): {r.stderr[:400]}")
                for line in r.stdout.splitlines():
                    if line.startswith("STATUS\t"):
                        parts = line.split("\t", 4)
                        if len(parts) == 5:
                            _, src_s, st_s, cr_s, err_s = parts
                            rel = Path(src_s).resolve().relative_to(root_resolved).as_posix()
                            runtime_statuses[rel] = (int(st_s), int(cr_s), err_s)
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
                        if any(
                            is_within(target, allowed)
                            for allowed in (cfg_resolved, td_resolved, Path("/usr"), Path("/lib"), Path("/lib64"))
                        ):
                            continue
                        runtime_violations.append((Path(src_s), target, dtype, url_s))

            if code_files:
                ra = subprocess.run(
                    [
                        str(bin_path),
                        "--ast",
                        str(cfg_resolved),
                        other_name,
                        str(root_resolved),
                        str(allow_tsv),
                        *[str(p.resolve()) for p in code_files],
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                if ra.returncode not in (0, 1):
                    raise AssertionError(f"qml_audit --ast crashed (rc={ra.returncode}): {ra.stderr[:400]}")
                for line in ra.stdout.splitlines():
                    if line.startswith("VIOLATION\t"):
                        ast_violations.append(line.split("\t", 1)[1])

        return runtime_violations, runtime_statuses, ast_violations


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
    def test_version_files_match(self):
        version = (ROOT / "MacShell" / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, SEMVER_RE, f"invalid MacShell/VERSION: {version!r}")

        about_raw = (ROOT / "MacShell" / "AboutApp.qml").read_text(encoding="utf-8")
        about_code = strip_qml_comments(about_raw)
        code_labels = re.findall(r"MacShell (\d+(?:\.\d+)+)", about_code)
        self.assertTrue(code_labels, "MacShell/AboutApp.qml missing 'MacShell <version>' display string")
        for found in code_labels:
            self.assertEqual(
                found,
                version,
                f"MacShell/AboutApp.qml display label ({found}) != MacShell/VERSION ({version})",
            )

        # Match install.sh:1245-1248 qml_ver() & check-update.sh:22 about_ver(): first raw match in AboutApp.qml.
        first_raw = re.search(r"MacShell (\d+(?:\.\d+)+)", about_raw)
        self.assertIsNotNone(first_raw, "install.sh qml_ver pattern matched nothing in MacShell/AboutApp.qml")
        self.assertEqual(
            first_raw.group(1),
            version,
            f"first raw 'MacShell <ver>' in AboutApp.qml ({first_raw.group(1)}) != MacShell/VERSION ({version})",
        )

    def test_macshell_and_maclock_configs_isolated(self):
        shell_dir = ROOT / "MacShell"
        lock_dir = ROOT / "MacLock"
        for cfg in (shell_dir, lock_dir):
            entry = cfg / "shell.qml"
            self.assertTrue(entry.is_file() and not entry.is_symlink(), f"{entry} must be a regular file")

        # --- Stage A (runtime instantiation + URL interceptor) + Stage B (Qt QQmlJS category AST) ---
        audit_configs = [
            (
                cfg_dir,
                other_name,
                sorted(p for p in cfg_dir.rglob("*.qml") if not p.is_symlink()),
                sorted(p for p in cfg_dir.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix in (".qml", ".js")),
            )
            for cfg_dir, other_name in ((shell_dir, "MacLock"), (lock_dir, "MacShell"))
        ]
        runtime_violations, runtime_statuses, ast_violations = run_qt_two_stage_audit(audit_configs)

        # Report runtime instantiation coverage explicitly in gate output (never silently filter STATUS)
        summary_parts: list[str] = []
        not_instantiated: list[str] = []
        for cfg_name in ("MacShell", "MacLock"):
            items = [(rel, st) for rel, st in sorted(runtime_statuses.items()) if rel.startswith(cfg_name + "/")]
            inst = [rel for rel, (st, cr, _) in items if (st, cr) == (1, 1)]
            resolved_only = [f"{rel} (status={st}, created={cr}): {err}" for rel, (st, cr, err) in items if (st, cr) != (1, 1)]
            summary_parts.append(f"{cfg_name}: {len(inst)}/{len(items)} instantiated ({len(resolved_only)} resolved-only)")
            not_instantiated.extend(resolved_only)
        print(f"\n[qml-runtime] {'; '.join(summary_parts)}", file=sys.stderr, flush=True)

        # Contract: both real entrypoints AND all standalone components (with simulated required props)
        # MUST reach (Ready=1, created=1) offscreen!
        for entry_rel in ("MacShell/shell.qml", "MacLock/shell.qml"):
            self.assertIn(entry_rel, runtime_statuses, f"runtime audit missing entrypoint {entry_rel}")
            st, created, err = runtime_statuses[entry_rel]
            self.assertEqual(
                (st, created),
                (1, 1),
                f"entrypoint {entry_rel} failed runtime instantiation (status={st}, created={created}): {err}",
            )
        self.assertEqual(
            not_instantiated,
            [],
            "QML component(s) were not instantiated in runtime audit:\n" + "\n".join(f"  {e}" for e in not_instantiated),
        )

        self.assertEqual(
            runtime_violations,
            [],
            "QQmlEngine URL interceptor observed external local URL(s) on startup paths:\n"
            + "\n".join(f"  {src} -> {url} (resolved {tgt}, dtype={dt})" for src, tgt, dt, url in runtime_violations),
        )
        self.assertEqual(
            ast_violations,
            [],
            "Qt QQmlJS category AST deny-by-default audit found violation(s):\n"
            + "\n".join(f"  {v}" for v in ast_violations),
        )

        # --- Filesystem invariants: symlinks, hardlinks, qmldir, cross-config path tokens ---
        seen_inodes: dict[tuple[int, int], tuple[str, Path]] = {}
        pairs = ((shell_dir, lock_dir, "MacLock"), (lock_dir, shell_dir, "MacShell"))
        for src_dir, other_dir, other_name in pairs:
            src_resolved = src_dir.resolve()
            other_resolved = other_dir.resolve()
            for path in sorted(src_dir.rglob("*")):
                rel = path.relative_to(ROOT)
                if path.is_symlink():
                    target = path.readlink()
                    resolved = (path.parent / target).resolve()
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
                    code = strip_qml_comments(path.read_text(encoding="utf-8"))
                    if other_name == "MacShell":
                        self.assertNotRegex(code, r"\bMacShell/", f"{rel} references MacShell/ path")
                    else:
                        self.assertNotRegex(
                            code,
                            r"\bMacLock/[^\s\"']+\.(?:qml|js|frag|qsb)\b",
                            f"{rel} references MacLock QML/JS/shader path",
                        )

    def test_qml_isolation_counterexample_corpus(self):
        """Regression corpus of every R3-R7 reviewer counterexample fixture (all negative fixtures MUST fail red,
        positive controls MUST pass green, and LockScreen alias-load MUST be caught by runtime interceptor too)."""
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
        ]
        positive_controls = [
            "ctrl_local_relative.qml",
            "ctrl_qrc.qml",
        ]

        with tempfile.TemporaryDirectory(prefix="qml-corpus-") as td_s:
            td = Path(td_s)
            bin_path = _compile_qml_audit(td)
            allow_tsv = _write_allowlist_tsv(td, None)
            stubs = td / "stubs"
            build_qml_stubs(stubs, td)
            shutil.copytree(FIXTURES_DIR / "contrib", td / "contrib")

            mod_root = td / "MacLock"
            widgets_dir = mod_root / "widgets"
            widgets_dir.mkdir(parents=True)
            (mod_root / "Glass.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")

            # 1. All R3-R7 AST negative fixtures must fail RED (rc == 1)
            for rel in negative_ast_fixtures:
                src = FIXTURES_DIR / rel
                self.assertTrue(src.is_file(), f"missing fixture {rel}")
                dst = widgets_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                if rel == "r7_owned_loader/UseOwnedLoader.qml":
                    shutil.copy2(FIXTURES_DIR / "r7_owned_loader/OwnedLoader.qml", dst.parent / "OwnedLoader.qml")
                r = subprocess.run(
                    [str(bin_path), "--ast", str(mod_root.resolve()), "MacShell", str(td.resolve()), str(allow_tsv), str(dst.resolve())],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(r.returncode, 1, f"counterexample fixture {rel} was falsely GREEN! stdout={r.stdout}")
                self.assertIn("VIOLATION\t", r.stdout, f"counterexample fixture {rel} missing VIOLATION output")

            # 2. qmldir external redirect fixture must fail RED
            qmldir_dst = widgets_dir / "r5_qmldir" / "qmldir"
            qmldir_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(FIXTURES_DIR / "r5_qmldir" / "qmldir", qmldir_dst)
            self.assertTrue(check_qmldir_file(qmldir_dst, mod_root.resolve()), "r5_qmldir/qmldir was falsely GREEN")

            # 3. Positive controls must stay GREEN
            for rel in positive_controls:
                dst = widgets_dir / rel
                shutil.copy2(FIXTURES_DIR / rel, dst)
                r = subprocess.run(
                    [str(bin_path), "--ast", str(mod_root.resolve()), "MacShell", str(td.resolve()), str(allow_tsv), str(dst.resolve())],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(r.returncode, 0, f"positive control {rel} failed! stdout={r.stdout}")

            # 4. Runtime counterprobe (R7 #2): LockScreen alias-load executed via WlSessionLock Loader stub
            #    MUST be intercepted by QQmlEngine::addUrlInterceptor when running MacLock/shell.qml!
            lock_copy = td / "MacLockRun"
            shutil.copytree(ROOT / "MacLock", lock_copy)
            ls_file = lock_copy / "LockScreen.qml"
            ls_orig = ls_file.read_text(encoding="utf-8")
            idx = ls_orig.rfind("}")
            inject = (
                '\n    Component.onCompleted: { const mk = Qt.createComponent; '
                'var c = mk(["../contrib/r7fixture/", "Shared", ".qml"].join("")); if (c) c.createObject(null); }\n}\n'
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
            rr = subprocess.run(
                [str(bin_path), "--runtime", "-I", str(stubs), str((lock_copy / "shell.qml").resolve())],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(rr.returncode, 0, f"runtime counterprobe crashed: {rr.stderr[:400]}")
            self.assertIn(
                "contrib/r7fixture/Shared.qml",
                rr.stdout,
                f"WlSessionLock stub did not execute LockScreen.qml alias-load under URL interceptor! stdout={rr.stdout[:500]}",
            )

    def test_greeter_launch_no_login_shell(self):
        greeter = strip_qml_comments((ROOT / "MacGreeter" / "shell.qml").read_text(encoding="utf-8"))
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

        # Parser contract self-checks:
        # 1. R6: unquoted & + newline + second login-shell command -> RED
        self.assertIsNotNone(
            verify_greeter_launch_allowlist(
                ["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland &\n /bin/bash -lc \"shopt -q login_shell\" >>\"$HOME/.cache/macshell-session.log\" 2>&1'"],
                "start-hyprland",
            )
        )
        # 2. R7: POSIX backslash-newline continuation inside $(...) (double-quoted & unquoted) -> RED
        self.assertIsNotNone(
            verify_greeter_launch_allowlist(
                ["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland \"$\\\n(printf r7Marker)\" >>\"$HOME/.cache/macshell-session.log\" 2>&1'"],
                "start-hyprland",
            )
        )
        self.assertIsNotNone(
            verify_greeter_launch_allowlist(
                ["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland $\\\n(printf r7Marker) >>\"$HOME/.cache/macshell-session.log\" 2>&1'"],
                "start-hyprland",
            )
        )
        # 3. Quoted literal '|' -> GREEN
        self.assertIsNone(
            verify_greeter_launch_allowlist(
                ["sh -c 'mkdir -p \"$HOME/.cache\" 2>/dev/null; exec start-hyprland \"arg|pipe\" >>\"$HOME/.cache/macshell-session.log\" 2>&1'"],
                "start-hyprland",
            )
        )

    def test_no_bytecode_or_archives(self):
        tracked = git_paths("ls-files", "-z")
        untracked = git_paths("ls-files", "--others", "--exclude-standard", "-z")
        bad: list[str] = []
        for rel in sorted(set(tracked) | set(untracked)):
            lower = rel.lower()
            parts = Path(rel).parts
            if "__pycache__" in parts or lower.endswith(BYTECODE_SUFFIXES):
                bad.append(f"bytecode: {rel}")
            elif is_archive(rel):
                bad.append(f"archive: {rel}")

        for path in ROOT.rglob("*"):
            if ".git" in path.parts:
                continue
            if path.is_dir() and path.name == "__pycache__":
                bad.append(f"bytecode dir: {path.relative_to(ROOT)}")
        self.assertEqual(bad, [], "disallowed bytecode/archive artifacts:\n" + "\n".join(bad))


if __name__ == "__main__":
    unittest.main()
