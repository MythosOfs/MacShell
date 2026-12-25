#include "document.h"

#include <QStringConverter>
#include <sys/stat.h>

static constexpr qint64 ReadOnlyLimit = 20 << 20, RejectLimit = 200 << 20, PreviewLimit = 256 << 10;

qint64 fileStamp(const QString &path) {
    struct stat st;
    return ::stat(QFile::encodeName(path).constData(), &st) ? 0 : st.st_mtim.tv_sec * 1000000000LL + st.st_mtim.tv_nsec;
}

static bool decodeWith(QStringConverter::Encoding e, QByteArrayView raw, QString &out) {
    QStringDecoder d(e, QStringConverter::Flag::Stateless | QStringConverter::Flag::ConvertInitialBom);
    out = d.decode(raw);
    return !d.hasError();
}

FileData decodeText(const QByteArray &raw) {
    FileData f;
    if (raw.startsWith("\xEF\xBB\xBF") && decodeWith(QStringConverter::Utf8, QByteArrayView(raw).sliced(3), f.text)) f.encoding = "UTF-8 BOM";
    else if (raw.startsWith("\xFF\xFE") && raw.size() % 2 == 0 && decodeWith(QStringConverter::Utf16LE, QByteArrayView(raw).sliced(2), f.text)) f.encoding = "UTF-16LE";
    else if (raw.startsWith("\xFE\xFF") && raw.size() % 2 == 0 && decodeWith(QStringConverter::Utf16BE, QByteArrayView(raw).sliced(2), f.text)) f.encoding = "UTF-16BE";
    else if (!decodeWith(QStringConverter::Utf8, raw, f.text)) { f.text = QString::fromLatin1(raw); f.encoding = "Latin-1"; }
    const qsizetype pairs = f.text.count("\r\n");
    f.crlf = pairs > f.text.count('\n') - pairs;
    f.text.replace("\r\n", "\n").replace('\r', '\n');
    // QTextDocument uses these characters itself, saving would change them
    if (f.text.contains(QChar(0x2029)) || f.text.contains(QChar(0xFDD0)) || f.text.contains(QChar(0xFDD1))) f.readOnly = "Read-only";
    return f;
}

FileData readFile(const QString &path) {
    FileData f;
    const QFileInfo info(path);
    const auto fail = [&](const char *why) { f.path = info.absoluteFilePath(); f.error = why; return f; };
    f.path = info.absoluteFilePath();
    f.exists = info.exists();
    if (!f.exists) return f;  // a new file
    if (!info.isFile()) return fail("This is not a regular file.");
    if (info.size() > RejectLimit) return fail("File is larger than 200 MiB.");
    const qint64 stamp = fileStamp(path);
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) return fail("Couldn't read the file.");
    const bool large = info.size() > ReadOnlyLimit;
    QByteArray raw = large ? file.read(PreviewLimit) : file.readAll();
    if (file.error() != QFile::NoError) return fail("Couldn't read the file.");
    if (!raw.startsWith("\xFF\xFE") && !raw.startsWith("\xFE\xFF") && QByteArrayView(raw).first(std::min<qsizetype>(raw.size(), 8192)).contains('\0')) return fail("Binary file – can't be shown as text.");
    if (large) raw.truncate(raw.lastIndexOf('\n') + 1 > 0 ? raw.lastIndexOf('\n') + 1 : raw.size());  // no half character at the end
    f = decodeText(raw);
    f.path = info.absoluteFilePath();
    f.exists = true;
    f.stamp = stamp;
    if (large) f.readOnly = "Large file – first 256 KiB, read-only";
    else if (!info.isWritable()) f.readOnly = "Read-only";
    return f;
}

QString writeFile(const QString &path, const QString &text, const QString &encoding, bool crlf) {
    QString t = text;
    if (crlf) t.replace('\n', "\r\n");
    QByteArray raw;
    if (encoding == "Latin-1") {
        for (QChar c : std::as_const(t)) if (c.unicode() > 0xFF) return "encoding";
        raw = t.toLatin1();
    } else {
        const auto e = encoding == "UTF-16LE" ? QStringConverter::Utf16LE : encoding == "UTF-16BE" ? QStringConverter::Utf16BE : QStringConverter::Utf8;
        QStringEncoder enc(e, encoding == "UTF-8" ? QStringConverter::Flag::Default : QStringConverter::Flag::WriteBom);
        raw = enc.encode(t);
        if (enc.hasError()) return "encoding";
    }
    // QSaveFile writes a temporary file next to the target (through symlinks), syncs it and renames it; the mode is kept
    QSaveFile f(path);
    if (!f.open(QIODevice::WriteOnly) || f.write(raw) != raw.size() || !f.commit()) return f.errorString();
    return {};
}
