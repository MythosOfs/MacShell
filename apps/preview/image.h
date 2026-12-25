// Reading pictures: header, pixels (scaled while decoding), EXIF, and the pictures of a folder.
#pragma once
#include <QtGui>

struct ImageInfo {
    QString path, format, error;
    QSize size;  // upright, full resolution
    bool vector = false, animated = false;
};
ImageInfo probe(const QString &path);

struct Decoded {
    QImage image;
    QString error, colorSpace;
    bool alpha = false;
    int depth = 0;
};
// `target` is the wanted size in pixels; an empty one, or one above the picture's own size, reads all pixels.
Decoded decode(const ImageInfo &info, QSize target);

// Label/value pairs from EXIF, only what is present.
QList<QPair<const char *, QString>> exif(const QString &path);

QStringList imagesIn(const QString &dir);
bool naturalLess(const QString &a, const QString &b);
