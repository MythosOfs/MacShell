#include "image.h"

#include <cmath>

static constexpr double MaxPixels = 64e6;  // above this the picture is read scaled down

static QImageReader *open(QImageReader &r, const QString &path) {
    r.setFileName(path);
    r.setDecideFormatFromContent(true);
    r.setAutoTransform(true);
    return &r;
}
static bool turned(const QImageReader &r) { return r.transformation() & QImageIOHandler::TransformationRotate90; }

ImageInfo probe(const QString &path) {
    ImageInfo i;
    i.path = path;
    const QFileInfo f(path);
    if (!f.isFile()) { i.error = "The file does not exist."; return i; }
    QImageReader r;
    open(r, path);
    if (!r.canRead()) { i.error = "This image is damaged or in an unknown format."; return i; }
    i.format = QString::fromLatin1(r.format()).toUpper();
    i.size = r.size();
    if (turned(r)) i.size.transpose();
    i.vector = i.format.startsWith("SVG");
    i.animated = r.supportsAnimation() && r.imageCount() != 1;
    return i;
}

Decoded decode(const ImageInfo &info, QSize target) {
    Decoded d;
    QImageReader r;
    open(r, info.path);
    QSize full = info.size;
    if (target.isEmpty()) target = full;
    if (!info.vector && (target.width() > full.width() || target.height() > full.height())) target = full;
    const double pixels = double(target.width()) * target.height();
    if (pixels > MaxPixels) target *= std::sqrt(MaxPixels / pixels);
    if (full.isValid() && target != full) r.setScaledSize(turned(r) ? target.transposed() : target);
    d.image = r.read();
    if (d.image.isNull()) {
        d.error = r.error() == QImageReader::InvalidDataError && double(full.width()) * full.height() > MaxPixels ? "The image is too large." : "This image is damaged or in an unknown format.";
        return d;
    }
    d.alpha = d.image.hasAlphaChannel();
    d.depth = d.image.pixelFormat().redSize() ? d.image.pixelFormat().redSize() : 8;
    const QColorSpace cs = d.image.colorSpace();
    d.colorSpace = cs.isValid() ? cs.description() : QString();
    if (cs.isValid() && cs != QColorSpace(QColorSpace::SRgb)) d.image.convertToColorSpace(QColorSpace(QColorSpace::SRgb));
    d.image.setColorSpace({});
    d.image.convertTo(d.alpha ? QImage::Format_ARGB32_Premultiplied : QImage::Format_RGB32);
    d.image.setDevicePixelRatio(1);
    return d;
}

// ---- EXIF -------------------------------------------------------------------------------------------------------

namespace {
// A TIFF structure inside `d`; every read is bounds-checked because the data comes from strangers.
struct Tiff {
    QByteArrayView d;
    bool le = true;
    quint32 get(qint64 at, int n) const {
        quint32 v = 0;
        if (at < 0 || at + n > d.size()) return 0;
        for (int i = 0; i < n; i++) v |= quint32(quint8(d[at + i])) << 8 * (le ? i : n - 1 - i);
        return v;
    }
    struct Entry { int type = 0; quint32 count = 0; qint64 at = -1; };
    QHash<int, Entry> dir(qint64 at) const {
        QHash<int, Entry> out;
        static const int size[] = {0, 1, 1, 2, 4, 8, 1, 1, 2, 4, 8, 4, 8};
        const int n = at > 0 ? int(get(at, 2)) : 0;
        for (int i = 0; i < n && at + 14 + i * 12 <= d.size(); i++) {
            const qint64 e = at + 2 + i * 12;
            Entry x{int(get(e + 2, 2)), get(e + 4, 4), e + 8};
            if (x.type < 1 || x.type > 12) continue;
            if (qint64(x.count) * size[x.type] > 4) x.at = get(e + 8, 4);
            out.insert(int(get(e, 2)), x);
        }
        return out;
    }
    QString str(const Entry &e) const {
        if (e.type != 2 || e.at < 0 || e.at >= d.size()) return {};
        QByteArray s = d.sliced(e.at, std::min<qint64>({e.count, 200, d.size() - e.at})).toByteArray();
        return QString::fromUtf8(s.constData()).simplified();  // up to the first NUL
    }
    double num(const Entry &e, int i = 0) const {
        if (e.at < 0) return 0;
        if (e.type == 3) return get(e.at + i * 2, 2);
        if (e.type == 4) return get(e.at + i * 4, 4);
        if (e.type != 5 && e.type != 10) return 0;
        const double den = get(e.at + i * 8 + 4, 4);
        return den ? get(e.at + i * 8, 4) / den : 0;
    }
};
}  // namespace

QList<QPair<const char *, QString>> exif(const QString &path) {
    QFile f(path);
    if (!f.open(QIODevice::ReadOnly)) return {};
    const QByteArray raw = f.read(4 << 20);
    qsizetype at = -1;
    if (raw.startsWith("II*") || raw.startsWith(QByteArrayView("MM\0*", 4))) at = 0;  // TIFF itself
    for (const QByteArray &mark : {QByteArray("Exif\0\0", 6), QByteArray("eXIf"), QByteArray("EXIF")}) {  // JPEG and HEIF, PNG, WebP
        for (qsizetype i = raw.indexOf(mark); at < 0 && i >= 0; i = raw.indexOf(mark, i + 1)) {
            const qsizetype p = i + mark.size() + (mark == "EXIF" ? 4 : 0);
            if (raw.mid(p, 4) == QByteArray("II*\0", 4) || raw.mid(p, 4) == QByteArray("MM\0*", 4)) at = p;
        }
    }
    if (at < 0) return {};
    Tiff t{QByteArrayView(raw).sliced(at), raw[at] == 'I'};
    const auto main = t.dir(t.get(4, 4));
    const auto sub = t.dir(main.contains(0x8769) ? qint64(t.num(main[0x8769])) : 0);
    const auto gps = t.dir(main.contains(0x8825) ? qint64(t.num(main[0x8825])) : 0);
    QList<QPair<const char *, QString>> out;
    const QString make = t.str(main[0x010F]), model = t.str(main[0x0110]);
    if (!model.isEmpty()) out << qMakePair("Camera", model.startsWith(make.section(' ', 0, 0), Qt::CaseInsensitive) ? model : make + " " + model);
    if (const QString lens = t.str(sub[0xA434]); !lens.isEmpty()) out << qMakePair("Lens", lens);
    QStringList shot;
    const auto fmt = [](double v) { return QString::number(std::round(v * 10) / 10); };
    if (const double v = t.num(sub[0x920A])) shot << fmt(v) + " mm";
    if (const double v = t.num(sub[0x829D])) shot << "ƒ/" + fmt(v);
    if (const double v = t.num(sub[0x829A])) shot << (v < 0.4 ? QString("1/%1 s").arg(qRound64(1 / v)) : fmt(v) + " s");
    if (const double v = t.num(sub[0x8827])) shot << QString("ISO %1").arg(v);
    if (!shot.isEmpty()) out << qMakePair("Exposure", shot.join("  "));
    const QDateTime when = QDateTime::fromString(t.str(sub.contains(0x9003) ? sub[0x9003] : main[0x0132]), "yyyy:MM:dd HH:mm:ss");
    if (when.isValid()) out << qMakePair("Date", when.toString(Qt::ISODate));
    if (gps.contains(2) && gps.contains(4) && gps[2].count == 3 && gps[4].count == 3) {
        const auto deg = [&](int tag, int ref, char neg) {
            const double v = t.num(gps[tag], 0) + t.num(gps[tag], 1) / 60 + t.num(gps[tag], 2) / 3600;
            return QString::number(t.str(gps[ref]).startsWith(QLatin1Char(neg)) ? -v : v, 'f', 5);
        };
        out << qMakePair("Location", deg(2, 1, 'S') + ", " + deg(4, 3, 'W'));
    }
    return out;
}

// ---- folder -----------------------------------------------------------------------------------------------------

bool naturalLess(const QString &a, const QString &b) {
    qsizetype i = 0, j = 0;
    while (i < a.size() && j < b.size()) {
        if (a[i].isDigit() && b[j].isDigit()) {
            while (i < a.size() && a[i] == u'0') i++;
            while (j < b.size() && b[j] == u'0') j++;
            qsizetype x = i, y = j;
            while (x < a.size() && a[x].isDigit()) x++;
            while (y < b.size() && b[y].isDigit()) y++;
            if (x - i != y - j) return x - i < y - j;
            for (; i < x; i++, j++) if (a[i] != b[j]) return a[i] < b[j];
            continue;
        }
        const QChar p = a[i].toLower(), q = b[j].toLower();
        if (p != q) return p < q;
        i++; j++;
    }
    if (a.size() - i != b.size() - j) return a.size() - i < b.size() - j;
    return a < b;
}

QStringList imagesIn(const QString &dir) {
    static const QSet<QString> known = {"png", "jpg", "jpeg", "jfif", "gif", "webp", "bmp", "svg", "svgz", "ico", "tif", "tiff", "tga", "avif", "heic", "heif", "jxl", "psd", "exr", "qoi", "pnm", "ppm", "pgm", "pbm"};
    QStringList names;
    for (const QString &n : QDir(dir).entryList(QDir::Files | QDir::Readable, QDir::Unsorted)) {
        const QString suffix = QFileInfo(n).suffix().toLower();
        if (!suffix.isEmpty() && known.contains(suffix)) names << n;
    }
    std::sort(names.begin(), names.end(), naturalLess);
    for (QString &n : names) n = QDir(dir).filePath(n);
    return names;
}
