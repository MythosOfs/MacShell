// Reading and writing text files without losing encoding, line endings or data.
#pragma once
#include <QtCore>

struct FileData {
    QString path, error, text, encoding = "UTF-8", readOnly;  // readOnly: the reason, empty = editable
    bool crlf = false, cr = false, exists = false;
    qint64 stamp = 0;  // modification time in ns
};
FileData readFile(const QString &path);
FileData decodeText(const QByteArray &raw);
// Replaces the file in one step. Returns an empty string, "encoding", or the system's error text.
QString writeFile(const QString &path, const QString &text, const QString &encoding, bool crlf, bool cr);
qint64 fileStamp(const QString &path);
