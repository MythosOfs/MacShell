#include "highlighter.h"

enum Kind { Keyword, String, Number, Comment, Function, Type, Variable, Literal, Added, Removed, Heading, Bold, Italic, KindCount };
static QTextCharFormat g_formats[KindCount];

void Highlighter::setDark(bool dark) {
    static const char *const colors[2][KindCount] = {
        {"#9B2393", "#C41A16", "#1C00CF", "#5D6C79", "#0B4F9C", "#7A5A00", "#B02525", "#0A6E7A", "#1B7A34", "#B02525", "#0B4F9C", "#1D1D1F", "#1D1D1F"},
        {"#D09BF0", "#A3CF87", "#E0A878", "#8590A0", "#74B9F5", "#E8C784", "#F0848D", "#6CC5D0", "#7FD08A", "#F0848D", "#74B9F5", "#F5F5F7", "#F5F5F7"}};
    for (int i = 0; i < KindCount; i++) {
        g_formats[i] = {};
        g_formats[i].setForeground(QColor(colors[dark][i]));
    }
    g_formats[Heading].setFontWeight(QFont::Bold);
    g_formats[Bold].setFontWeight(QFont::Bold);
    g_formats[Italic].setFontItalic(true);
}

static const QList<Language> &languages() {
    static const auto set = [](const char *words) { const QStringList l = QString(words).split(' '); return QSet<QString>(l.begin(), l.end()); };
    static const QSet<QString> js = set("import export from default function var let const if else for while do switch case return break continue try catch finally throw new typeof instanceof in of this class extends super async await yield static get set true false null undefined void delete interface type enum implements");
    static const QList<Language> all = {
        {"Markdown", {"md", "markdown", "mkd"}, {}, "", "", "", "", {}, Language::Markdown},
        {"JSON", {"json", "jsonc", "json5", "webmanifest"}, {}, "//", "/*", "*/", "\"", set("true false null"), Language::Json},
        {"TOML", {"toml"}, {}, "#", "", "", "\"'", set("true false"), Language::Config},
        {"INI", {"ini", "conf", "cfg", "desktop", "service", "timer", "socket", "properties", "editorconfig", "gitconfig"}, {}, "#", "", "", "\"'", set("true false yes no on off"), Language::Config},
        {"YAML", {"yaml", "yml"}, {}, "#", "", "", "\"'", set("true false null yes no on off"), Language::Yaml},
        {"Lua", {"lua"}, {"lua", "luajit"}, "--", "--[[", "]]", "\"'", set("and break do else elseif end false for function goto if in local nil not or repeat return then true until while self")},
        {"Shell", {"sh", "bash", "zsh", "ksh", "bashrc", "zshrc", "profile", "PKGBUILD"}, {"sh", "bash", "zsh", "dash", "ksh"}, "#", "", "", "\"'", set("if then else elif fi for while until do done case esac function in select return exit export local readonly declare unset shift source alias set trap exec eval")},
        {"Python", {"py", "pyi", "pyw"}, {"python", "python3", "uv"}, "#", "", "", "\"'", set("and as assert async await break class continue def del elif else except finally for from global if import in is lambda match case nonlocal not or pass raise return try while with yield True False None self")},
        {"Rust", {"rs"}, {}, "//", "/*", "*/", "\"'", set("as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while union")},
        {"C++", {"c", "h", "cc", "cpp", "cxx", "hh", "hpp", "hxx", "ino", "glsl", "frag", "vert"}, {}, "//", "/*", "*/", "\"'", set("alignas alignof auto bool break case catch char class concept const consteval constexpr constinit const_cast continue co_await co_return co_yield decltype default delete do double dynamic_cast else enum explicit export extern false final float for friend goto if inline int long mutable namespace new noexcept nullptr operator override private protected public register reinterpret_cast requires return short signed sizeof static static_assert static_cast struct switch template this thread_local throw true try typedef typeid typename union unsigned using virtual void volatile while NULL uniform in out")},
        {"QML", {"qml"}, {}, "//", "/*", "*/", "\"'`", QSet<QString>(js) + set("property readonly required signal on alias component pragma library as")},
        {"JavaScript", {"js", "mjs", "cjs", "jsx", "ts", "tsx"}, {"node", "deno", "bun"}, "//", "/*", "*/", "\"'`", js},
        {"CSS", {"css", "scss", "less"}, {}, "", "/*", "*/", "\"'", set("important media import supports keyframes")},
        {"Diff", {"diff", "patch"}, {}, "", "", "", "", {}, Language::Diff},
        {"XML", {"xml", "html", "htm", "svg", "xhtml", "plist", "ui", "qrc"}, {}, "", "<!--", "-->", "\"'", {}, Language::Markup},
        {"Plain Text", {"txt", "log", ""}, {}, "", "", "", "", {}, Language::Plain},
    };
    return all;
}

const Language *languageFor(const QString &fileName, const QString &firstLine) {
    const QString suffix = fileName.contains('.') ? fileName.section('.', -1).toLower() : fileName;
    for (const Language &l : languages()) if (!suffix.isEmpty() && l.files.contains(suffix)) return &l;
    if (firstLine.startsWith("#!")) {
        static const QRegularExpression name("(?:/env\\s+(?:-S\\s+)?|/)([a-z]+[0-9]?)[0-9.]*(?:\\s|$)");
        const QString program = name.match(firstLine).captured(1);
        for (const Language &l : languages()) if (l.programs.contains(program)) return &l;
    }
    if (firstLine.startsWith("diff --git ")) return languageFor("x.diff", {});
    if (firstLine.startsWith("<?xml") || firstLine.startsWith("<!DOCTYPE", Qt::CaseInsensitive)) return languageFor("x.xml", {});
    return &languages().last();
}

void Highlighter::put(qsizetype from, qsizetype to, int kind) { if (to > from) setFormat(int(from), int(to - from), g_formats[kind]); }

// What a line leaves open. Bits 0-3: kind, bits 4-9: number of # or =, bits 12-17: language inside a Markdown fence + 1.
enum Open { Nothing, InComment, InTriple1, InTriple2, InBacktick, InLongString, InLongComment, InRawString, InQuote1, InQuote2 };

static qsizetype stringEnd(const QString &s, qsizetype i, QChar quote) {
    for (; i < s.size(); i++) {
        if (s[i] == '\\') i++;
        else if (s[i] == quote) return i + 1;
    }
    return -1;
}
static bool wordChar(QChar c) { return c.isLetterOrNumber() || c == '_'; }

// Programming languages, JSON and markup. Returns the state after the line.
int Highlighter::code(const Language &l, const QString &s, int state) {
    const bool lua = l.name == "Lua", python = l.name == "Python", rust = l.name == "Rust", shell = l.name == "Shell", cpp = l.name == "C++", css = l.name == "CSS";
    const bool json = l.kind == Language::Json, markup = l.kind == Language::Markup;
    const qsizetype n = std::min<qsizetype>(s.size(), 5000);
    qsizetype i = 0;
    int open = state & 15, level = state >> 4 & 255;
    QString before;  // the word before this one
    bool inTag = false;
    // continues something from the line above; returns false if it goes on
    const auto resume = [&](const QString &end, int kind, bool escapes) {
        qsizetype e = -1;
        for (qsizetype k = i; k < s.size(); k++) {
            if (escapes && s[k] == '\\') { k++; continue; }
            if (QStringView(s).sliced(k).startsWith(end)) { e = k + end.size(); break; }
        }
        put(i, e < 0 ? s.size() : e, kind);
        i = e < 0 ? n : e;
        return e >= 0;
    };
    const auto longEnd = [&] { return "]" + QString(level, '=') + "]"; };
    switch (open) {
    case InComment:
        if (rust) {  // nested
            while (i < s.size() && level > 0) {
                if (QStringView(s).sliced(i).startsWith(u"*/")) { level--; i += 2; }
                else if (QStringView(s).sliced(i).startsWith(u"/*")) { level++; i += 2; }
                else i++;
            }
            put(0, level ? s.size() : i, Comment);
            if (level) return InComment | std::min(level, 255) << 4;
        } else if (!resume(l.close, Comment, false)) return state;
        break;
    case InTriple1: if (!resume("\"\"\"", String, true)) return state; break;
    case InTriple2: if (!resume("'''", String, true)) return state; break;
    case InBacktick: if (!resume("`", String, true)) return state; break;
    case InQuote1: if (!resume("\"", String, true)) return state; break;
    case InQuote2: if (!resume("'", String, false)) return state; break;
    case InLongString: if (!resume(longEnd(), String, false)) return state; break;
    case InLongComment: if (!resume(longEnd(), Comment, false)) return state; break;
    case InRawString: if (!resume("\"" + QString(level, '#'), String, false)) return state; break;
    default: break;
    }
    if (cpp && open == Nothing) {
        static const QRegularExpression directive("^\\s*#\\s*(\\w+)(\\s*<[^>]*>)?");
        const auto m = directive.match(s);
        if (m.hasMatch()) { put(0, m.capturedEnd(1), Keyword); put(m.capturedStart(2), m.capturedEnd(2), String); i = m.capturedEnd(); }
    }
    while (i < n) {
        const QChar c = s[i], next = i + 1 < n ? s[i + 1] : QChar();
        const QStringView rest = QStringView(s).sliced(i);
        if (lua && ((c == '[' && (next == '[' || next == '=')) || rest.startsWith(u"--["))) {
            const bool comment = c == '-';
            qsizetype k = i + (comment ? 3 : 1);
            level = 0;
            while (k < n && s[k] == '=') { level++; k++; }
            if (k < n && s[k] == '[') {
                const qsizetype from = i, e = s.indexOf(longEnd(), k);
                i = e < 0 ? n : e + level + 2;
                put(from, e < 0 ? s.size() : i, comment ? Comment : String);
                if (e < 0) return (comment ? InLongComment : InLongString) | std::min(level, 255) << 4;
                continue;
            }
        }
        if (!lua && !l.open.isEmpty() && rest.startsWith(l.open)) {
            const qsizetype from = i;
            i += l.open.size();
            if (rust) {
                level = 1;
                while (i < s.size() && level > 0) {
                    if (QStringView(s).sliced(i).startsWith(u"*/")) { level--; i += 2; }
                    else if (QStringView(s).sliced(i).startsWith(u"/*")) { level++; i += 2; }
                    else i++;
                }
                put(from, level ? s.size() : i, Comment);
                if (level) return InComment | std::min(level, 255) << 4;
                continue;
            }
            const qsizetype e = s.indexOf(l.close, i);
            i = e < 0 ? n : e + l.close.size();
            put(from, e < 0 ? s.size() : i, Comment);
            if (e < 0) return InComment;
            continue;
        }
        if (!l.comment.isEmpty() && rest.startsWith(l.comment) && (!shell || i == 0 || s[i - 1].isSpace() || s[i - 1] == ';')) { put(i, s.size(), Comment); return Nothing; }
        if (rust && c == 'r' && (next == '"' || next == '#') && (i == 0 || !wordChar(s[i - 1]))) {
            qsizetype k = i + 1;
            level = 0;
            while (k < n && s[k] == '#') { level++; k++; }
            if (k < n && s[k] == '"') {
                const QString end = "\"" + QString(level, '#');
                const qsizetype e = s.indexOf(end, k + 1), from = i;
                i = e < 0 ? n : e + end.size();
                put(from, e < 0 ? s.size() : i, String);
                if (e < 0) return InRawString | std::min(level, 255) << 4;
                continue;
            }
        }
        if (l.quotes.contains(c) && (!markup || inTag)) {
            if (python && (rest.startsWith(u"\"\"\"") || rest.startsWith(u"'''"))) {
                const qsizetype from = i;
                i += 3;
                const bool closed = resume(QString(3, c), String, true);
                put(from, from + 3, String);
                if (!closed) return c == '"' ? InTriple1 : InTriple2;
                continue;
            }
            if (rust && c == '\'' && !(next == '\\' || (i + 2 < n && s[i + 2] == '\''))) {  // a lifetime, not a character
                qsizetype k = i + 1;
                while (k < n && wordChar(s[k])) k++;
                put(i, k, Type);
                i = k;
                continue;
            }
            const qsizetype from = i;
            if (shell && c == '\'') { const qsizetype e = s.indexOf('\'', i + 1); i = e < 0 ? -1 : e + 1; }
            else i = stringEnd(s, i + 1, c);
            const bool closed = i >= 0;
            if (!closed) i = n;
            int kind = String;
            if (json) { qsizetype k = i; while (k < n && s[k].isSpace()) k++; if (k < n && s[k] == ':') kind = Function; }
            put(from, closed ? i : s.size(), kind);
            if (shell && c == '"') {  // variables stay visible inside strings
                static const QRegularExpression var("\\$(\\{[^}]*\\}|\\w+|[@#?*!$-])");
                for (auto it = var.globalMatch(s, from); it.hasNext();) { const auto m = it.next(); if (m.capturedStart() >= i) break; put(m.capturedStart(), m.capturedEnd(), Variable); }
            }
            if (!closed && c == '`') return InBacktick;
            if (!closed && (shell || (rust && c == '"'))) return c == '"' ? InQuote1 : InQuote2;
            before.clear();
            continue;
        }
        if (markup) {
            if (c == '<') {
                qsizetype k = i + 1;
                while (k < n && (s[k] == '/' || s[k] == '?' || s[k] == '!')) k++;
                while (k < n && (wordChar(s[k]) || s[k] == '-' || s[k] == ':')) k++;
                put(i, k, Keyword);
                i = k; inTag = true;
            } else if (c == '>') { put(i, i + 1, Keyword); i++; inTag = false; }
            else if (inTag && wordChar(c)) { qsizetype k = i; while (k < n && (wordChar(s[k]) || s[k] == '-' || s[k] == ':')) k++; put(i, k, Type); i = k; }
            else if (c == '&') { const qsizetype k = s.indexOf(';', i); if (k > 0 && k - i < 10) { put(i, k + 1, Literal); i = k; } i++; }
            else i++;
            continue;
        }
        if (c.isDigit() || (css && c == '#' && next.isLetterOrNumber())) {
            qsizetype k = i + 1;
            while (k < n && (wordChar(s[k]) || (s[k] == '.' && k + 1 < n && s[k + 1].isDigit()) || ((s[k] == '+' || s[k] == '-') && s[k - 1].toLower() == 'e' && !rest.startsWith(u"0x")))) k++;
            put(i, k, Number);
            i = k; before.clear();
            continue;
        }
        if (shell && c == '$') {
            qsizetype k = i + 1;
            if (next == '{') { k = s.indexOf('}', k); k = k < 0 ? n : k + 1; }
            else if (next == '(') { i++; continue; }
            else { while (k < n && wordChar(s[k])) k++; if (k == i + 1 && k < n) k++; }
            put(i, k, Variable);
            i = k;
            continue;
        }
        if ((python && c == '@') || (rust && c == '#' && (next == '[' || next == '!')) || (css && (c == '@' || c == '.') && next.isLetter())) {
            qsizetype k = rust ? s.indexOf(']', i) + 1 : i + 1;
            if (!rust) while (k < n && (wordChar(s[k]) || s[k] == '.' || s[k] == '-')) k++;
            if (k <= i) k = n;
            put(i, k, Literal);
            i = k;
            continue;
        }
        if (c.isLetter() || c == '_') {
            qsizetype k = i;
            while (k < n && (wordChar(s[k]) || (css && s[k] == '-') || (shell && s[k] == '-'))) k++;
            const QString word = s.mid(i, k - i);
            qsizetype after = k;
            while (after < n && s[after].isSpace()) after++;
            const QChar follow = after < n ? s[after] : QChar();
            const bool member = i > 0 && (s[i - 1] == '.' || (cpp && i > 1 && s[i - 1] == '>' && s[i - 2] == '-'));
            if (l.words.contains(word) && !member) put(i, k, json || word == "true" || word == "false" || word == "null" || word == "None" || word == "True" || word == "False" || word == "nil" || word == "nullptr" || word == "undefined" ? Literal : Keyword);
            else if (before == "def" || before == "fn" || before == "function") put(i, k, Function);
            else if (before == "class" || before == "struct" || before == "enum" || before == "trait" || before == "impl") put(i, k, Type);
            else if (css && follow == ':') put(i, k, Function);
            else if (shell && k < n && s[k] == '=') put(i, k, Variable);
            else if (l.name == "QML" && follow == ':' && !member) put(i, k, Function);
            else if (word[0].isUpper() && !shell) put(i, k, Type);
            else if (k < n && (s[k] == '(' || (rust && s[k] == '!'))) put(i, k, Function);
            before = word;
            i = k;
            continue;
        }
        if (!c.isSpace()) before.clear();
        i++;
    }
    return Nothing;
}

// key = value, key: value, [section]
void Highlighter::config(const Language &l, const QString &s) {
    const bool yaml = l.kind == Language::Yaml;
    qsizetype i = 0;
    while (i < s.size() && s[i].isSpace()) i++;
    if (i < s.size() && (s[i] == '#' || (s[i] == ';' && l.name == "INI"))) { put(i, s.size(), Comment); return; }
    if (!yaml && i < s.size() && s[i] == '[' && (l.name != "TOML" || !s.contains('='))) { const qsizetype e = s.lastIndexOf(']') + 1; put(i, e > i ? e : s.size(), Type); return; }
    if (yaml && s.startsWith("---")) { put(0, 3, Keyword); return; }
    static const QRegularExpression yamlKey("^\\s*(?:-\\s+)*([^\\s#:'\"\\-][^#:]*|\"[^\"]*\"|'[^']*')\\s*:(?=\\s|$)"), iniKey("^\\s*([^=#\\[\\]]+?)\\s*=");
    const auto m = (yaml ? yamlKey : iniKey).match(s);
    if (m.hasMatch()) { put(m.capturedStart(1), m.capturedEnd(1), Function); i = m.capturedEnd(); }
    static const QRegularExpression value("\"(?:[^\"\\\\]|\\\\.)*\"?|'[^']*'?|(?<=\\s)#.*$|[&*!][\\w-]+|(?<![\\w./:-])[-+]?\\d[\\d_.:TZ+-]*(?![\\w./])|(?<![\\w./-])(?:true|false|null|yes|no|on|off)(?![\\w./-])");
    for (auto it = value.globalMatch(s, i); it.hasNext();) {
        const auto v = it.next();
        const QChar c = s[v.capturedStart()];
        put(v.capturedStart(), v.capturedEnd(), c == '"' || c == '\'' ? String : c == '#' ? Comment : c == '&' || c == '*' || c == '!' ? (yaml ? Variable : KindCount - 1) : c.isDigit() || c == '-' || c == '+' ? Number : Literal);
    }
}

void Highlighter::markdown(const QString &s) {
    const int state = std::max(0, previousBlockState());
    const int inner = state >> 12 & 63;
    static const QRegularExpression fence("^\\s{0,3}(```+|~~~+)\\s*([\\w+#-]*)");
    const auto f = fence.match(s);
    if (inner) {
        if (f.hasMatch() && f.captured(2).isEmpty()) { put(0, s.size(), Comment); setCurrentBlockState(0); return; }
        const Language &l = languages()[inner - 1];
        int next = 0;
        if (l.kind == Language::Code || l.kind == Language::Json || l.kind == Language::Markup) next = code(l, s, state & 0xFFF);
        else if (l.kind == Language::Config || l.kind == Language::Yaml) config(l, s);
        setCurrentBlockState(next | inner << 12);
        return;
    }
    setCurrentBlockState(0);
    if (f.hasMatch()) {
        put(0, s.size(), Comment);
        put(f.capturedStart(2), f.capturedEnd(2), Type);
        static const QHash<QString, QString> alias = {{"python", "py"}, {"rust", "rs"}, {"shell", "sh"}, {"javascript", "js"}, {"typescript", "ts"}, {"c++", "cpp"}, {"console", "sh"}, {"markdown", "txt"}, {"md", "txt"}};
        const QString tag = f.captured(2).toLower();
        const Language *l = languageFor("x." + alias.value(tag, tag), {});
        setCurrentBlockState(int(l - languages().constData() + 1) << 12);
        return;
    }
    static const QRegularExpression heading("^#{1,6}\\s"), quote("^\\s{0,3}>"), list("^\\s*([-*+]|\\d+[.)])\\s(\\[[ xX]\\])?"), rule("^\\s{0,3}([-*_])(\\s*\\1){2,}\\s*$");
    if (heading.match(s).hasMatch()) { put(0, s.size(), Heading); return; }
    if (rule.match(s).hasMatch()) { put(0, s.size(), Comment); return; }
    if (quote.match(s).hasMatch()) put(0, s.size(), Comment);
    if (const auto m = list.match(s); m.hasMatch()) { put(m.capturedStart(1), m.capturedEnd(1), Keyword); put(m.capturedStart(2), m.capturedEnd(2), Number); }
    static const QRegularExpression inlined("(`+)(?!`).+?(?<!`)\\1(?!`)|!?\\[[^\\]]*\\]\\([^)]*\\)|<https?://[^>]+>|https?://[^\\s)>]+|\\*\\*[^*]+\\*\\*|(?<!\\w)__[^_]+__(?!\\w)|(?<![\\w*])\\*[^*\\s][^*]*\\*|(?<!\\w)_[^_\\s][^_]*_(?!\\w)");
    for (auto it = inlined.globalMatch(s); it.hasNext();) {
        const auto m = it.next();
        const QStringView v = m.capturedView();
        const int kind = v[0] == '`' ? String : v.startsWith(u"**") || v.startsWith(u"__") ? Bold : v[0] == '*' || v[0] == '_' ? Italic : Variable;
        put(m.capturedStart(), m.capturedEnd(), kind);
        if (const qsizetype mid = v.indexOf(u"]("); kind == Variable && mid > 0) { put(m.capturedStart(), m.capturedStart() + mid + 1, Function); put(m.capturedStart() + mid + 1, m.capturedEnd(), Comment); }
    }
}

void Highlighter::highlightBlock(const QString &s) {
    if (!lang_) return;
    switch (lang_->kind) {
    case Language::Markdown: markdown(s); break;
    case Language::Config: case Language::Yaml: config(*lang_, s); break;
    case Language::Diff:
        if (s.startsWith("+++") || s.startsWith("---") || s.startsWith("diff ") || s.startsWith("index ")) put(0, s.size(), Heading);
        else if (s.startsWith("@@")) put(0, s.size(), Type);
        else if (s.startsWith('+')) put(0, s.size(), Added);
        else if (s.startsWith('-')) put(0, s.size(), Removed);
        break;
    case Language::Plain: break;
    default: setCurrentBlockState(code(*lang_, s, std::max(0, previousBlockState())));
    }
}
