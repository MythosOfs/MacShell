#include "ui.h"

#include <cmath>

namespace ui {

// ---- theme and translations -------------------------------------------------------------------------------------

static Theme g_theme;
static QByteArray g_lang;       // shared/lang/<code>.js
static QHash<QByteArray, QString> g_tr;
static QList<Window *> g_windows;

const Theme &theme() { return g_theme; }

// Only strings that shared/lang/de.js does not have.
static const QHash<QByteArray, QString> &german() {
    static const QHash<QByteArray, QString> de = {
        {"Save", "Speichern"}, {"Save As", "Speichern unter"}, {"Cancel", "Abbrechen"}, {"Don't Save", "Nicht speichern"}, {"Undo", "Widerrufen"},
        {"Close", "Schließen"}, {"Minimize", "Im Dock ablegen"}, {"Full Screen", "Vollbild"}, {"Copy", "Kopieren"},
        {"Open Image", "Bild öffnen"}, {"Open File", "Datei öffnen"}, {"Drop an image here", "Bild hierher ziehen"}, {"or press Ctrl+O", "oder Ctrl+O drücken"},
        {"Previous", "Vorheriges"}, {"Next", "Nächstes"}, {"Zoom Out", "Verkleinern"}, {"Zoom In", "Vergrößern"}, {"Fit / Actual Size", "Einpassen / Originalgröße"},
        {"Rotate Left", "Links drehen"}, {"Rotate Right", "Rechts drehen"}, {"Mirror", "Spiegeln"}, {"Info", "Informationen"}, {"Play / Pause", "Abspielen / Anhalten"},
        {"Copied", "Kopiert"}, {"Moved to Trash", "In den Papierkorb gelegt"}, {"Delete failed", "Löschen fehlgeschlagen"}, {"Restored", "Wiederhergestellt"},
        {"Restore failed", "Wiederherstellen fehlgeschlagen"},
        {"Could not open image", "Bild kann nicht geöffnet werden"}, {"This image is damaged or in an unknown format.", "Das Bild ist beschädigt oder das Format unbekannt."},
        {"The file does not exist.", "Die Datei gibt es nicht."}, {"There are no images in this folder.", "In diesem Ordner sind keine Bilder."},
        {"The image is too large.", "Das Bild ist zu groß."},
        {"Dimensions", "Abmessungen"}, {"File size", "Dateigröße"}, {"Format", "Format"}, {"Color space", "Farbraum"}, {"Frames", "Einzelbilder"}, {"Camera", "Kamera"},
        {"Lens", "Objektiv"}, {"Exposure", "Belichtung"}, {"Date", "Datum"}, {"Location", "Ort"}, {"Modified", "Geändert"}, {"Folder", "Ordner"}, {"with alpha", "mit Alpha"},
        {"“%1” has unsaved changes.", "„%1“ hat ungesicherte Änderungen."}, {"Save changes?", "Änderungen sichern?"},
        {"Your changes are lost if you don't save them.", "Ohne Sichern gehen deine Änderungen verloren."},
        {"Edited", "Bearbeitet"}, {"Untitled", "Unbenannt"}, {"Reload", "Neu laden"}, {"Keep", "Behalten"}, {"File changed on disk", "Datei wurde außerhalb geändert"}, {"“%1” changed on disk", "„%1“ wurde außerhalb geändert"},
        {"Binary file – can't be shown as text.", "Binärdatei – nicht als Text darstellbar."}, {"File is larger than 200 MiB.", "Datei ist größer als 200 MiB."},
        {"Can't open file", "Datei kann nicht geöffnet werden"}, {"Couldn't read the file.", "Datei konnte nicht gelesen werden."}, {"This is not a regular file.", "Das ist keine normale Datei."},
        {"Large file – first 256 KiB, read-only", "Große Datei – erste 256 KiB, schreibgeschützt"}, {"Read-only", "Schreibgeschützt"},
        {"Saving failed", "Speichern fehlgeschlagen"}, {"Some characters don't exist in %1. Save as UTF-8?", "Einige Zeichen gibt es in %1 nicht. Als UTF-8 speichern?"},
        {"Find", "Suchen"}, {"Replace with", "Ersetzen durch"}, {"Replace", "Ersetzen"}, {"Replace All", "Alle ersetzen"}, {"Not found", "Nicht gefunden"},
        {"Invalid", "Ungültig"}, {"%1 of %2", "%1 von %2"}, {"%1 replaced", "%1 ersetzt"}, {"Match Case", "Groß-/Kleinschreibung"}, {"Whole Words", "Ganze Wörter"},
        {"Regular Expression", "Regulärer Ausdruck"}, {"Previous Match", "Vorheriger Treffer"}, {"Next Match", "Nächster Treffer"},
        {"Line Numbers", "Zeilennummern"}, {"Wrap Lines", "Zeilenumbruch"}, {"Monospace / Proportional", "Feste / proportionale Schrift"}, {"New Tab", "Neuer Tab"},
        {"Cut", "Ausschneiden"}, {"Paste", "Einsetzen"}, {"Select All", "Alles auswählen"}, {"Redo", "Wiederholen"},
        {"Overwrite", "Überschreiben"}, {"Another program changed “%1” since you opened it.", "Ein anderes Programm hat „%1“ seit dem Öffnen geändert."},
        {"Close Tab", "Tab schließen"},
        {"Ln %1, Col %2", "Z %1, Sp %2"}, {"%1 selected", "%1 ausgewählt"}, {"%1 words", "%1 Wörter"}, {"%1 characters", "%1 Zeichen"}, {"Plain Text", "Text"},
    };
    return de;
}

QString i18n(const char *english) {
    const QString &code = g_theme.language;
    if (code == "en") return QString::fromUtf8(english);
    auto it = g_tr.constFind(english);
    if (it != g_tr.constEnd()) return *it;
    QString out = QString::fromUtf8(english);
    if (code == "de" && german().contains(english)) {
        out = german().value(english);
    } else {
        const QByteArray key = "\"" + QByteArray(english) + "\": \"";
        const qsizetype at = g_lang.indexOf(key), from = at + key.size();
        if (at >= 0) {
            qsizetype end = from;
            while (end < g_lang.size() && g_lang[end] != '"') end += g_lang[end] == '\\' ? 2 : 1;
            out = QString::fromUtf8(g_lang.mid(from, end - from)).replace("\\\"", "\"");
        }
    }
    g_tr.insert(english, out);
    return out;
}

static QString settingsPath() { return QStandardPaths::writableLocation(QStandardPaths::GenericConfigLocation) + "/macbar/settings.json"; }

static bool loadTheme() {
    QFile f(settingsPath());
    static QByteArray last = "\1";
    const QByteArray raw = f.open(QIODevice::ReadOnly) ? f.readAll() : QByteArray();
    if (raw == last) return false;
    const QJsonObject o = QJsonDocument::fromJson(raw).object();
    if (o.isEmpty() && !raw.isEmpty()) return false;  // caught in the middle of a write
    last = raw;
    Theme t;
    t.dark = o["darkMode"].toBool(true);
    t.reduceMotion = o["reduceMotion"].toBool();
    t.reduceTransparency = o["reduceTransparency"].toBool();
    t.contrast = o["increaseContrast"].toBool();
    t.accent = QColor::fromString(o["accent"].toString("#0a84ff"));
    if (!t.accent.isValid()) t.accent = QColor("#0a84ff");
    t.font = o["fontFamily"].toString("Open Runde");
    if (t.font.isEmpty()) t.font = "Open Runde";
    QString lang = o["language"].toString("auto");
    if (lang.isEmpty() || lang == "auto") lang = QLocale::system().name();
    t.language = lang.section(QRegularExpression("[_-]"), 0, 0);
    const auto c = [](const char *hex, double a) { QColor q(hex); q.setAlphaF(a); return q; };
    const bool d = t.dark;
    t.text = d ? c("#F5F5F7", 1) : c("#1D1D1F", 1);
    t.text2 = d ? c("#EBEBF5", t.contrast ? 0.9 : 0.64) : c("#1D1D1F", t.contrast ? 0.9 : 0.66);
    t.text3 = d ? c("#EBEBF5", t.contrast ? 0.7 : 0.34) : c("#1D1D1F", t.contrast ? 0.7 : 0.38);
    t.window = d ? c("#1C1C1E", 1) : c("#F7F7F9", 1);
    t.glass = d ? c("#2A2A2D", t.reduceTransparency ? 1 : 0.70) : c("#FFFFFF", t.reduceTransparency ? 1 : 0.74);
    t.rim = d ? c("#FFFFFF", t.contrast ? 0.5 : 0.16) : c("#FFFFFF", 0.9);
    t.hairline = d ? c("#FFFFFF", t.contrast ? 0.4 : 0.09) : c("#000000", t.contrast ? 0.4 : 0.09);
    t.hover = d ? c("#FFFFFF", 0.11) : c("#000000", 0.065);
    t.danger = d ? c("#FF453A", 1) : c("#D70015", 1);
    if (t.language != g_theme.language) {
        g_tr.clear();
        QFile l(":/lang/" + t.language + ".js");
        g_lang = l.open(QIODevice::ReadOnly) ? l.readAll() : QByteArray();
    }
    g_theme = t;
    return true;
}

QFont uiFont(double px, bool semibold) {
    static QHash<int, QFont> cache;
    static QString family;
    if (family != g_theme.font) { cache.clear(); family = g_theme.font; }
    const int key = int(px * 8) * 2 + semibold;
    auto it = cache.find(key);
    if (it != cache.end()) return *it;
    QFont f;
    f.setFamilies({g_theme.font, "Open Runde", "Inter", "sans-serif"});
    f.setPixelSize(std::max(1, qRound(px)));
    f.setWeight(semibold ? QFont::DemiBold : QFont::Normal);
    f.setHintingPreference(QFont::PreferNoHinting);
    f.setFeature("tnum", 1);
    cache.insert(key, f);
    return f;
}

QString number(qint64 n) { return QLocale(g_theme.language).toString(n); }

// ---- icons ------------------------------------------------------------------------------------------------------

void drawIcon(QPainter &p, Icon icon, QPointF c, QColor color, double size) {
    if (icon == Icon::None) return;
    p.save();
    p.setRenderHint(QPainter::Antialiasing);
    p.translate(c);
    p.scale(size / 16, size / 16);
    p.setPen(QPen(color, 1.5, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    p.setBrush(Qt::NoBrush);
    const auto poly = [&](std::initializer_list<QPointF> pts) { p.drawPolyline(QPolygonF(QList<QPointF>(pts))); };
    const auto line = [&](double a, double b, double x, double y) { p.drawLine(QPointF(a, b), QPointF(x, y)); };
    switch (icon) {
    case Icon::Left: poly({{2.5, -5}, {-2.5, 0}, {2.5, 5}}); break;
    case Icon::Right: poly({{-2.5, -5}, {2.5, 0}, {-2.5, 5}}); break;
    case Icon::Up: poly({{-4.5, 2.25}, {0, -2.25}, {4.5, 2.25}}); break;
    case Icon::Down: poly({{-4.5, -2.25}, {0, 2.25}, {4.5, -2.25}}); break;
    case Icon::Minus: line(-5, 0, 5, 0); break;
    case Icon::Plus: line(-5, 0, 5, 0); line(0, -5, 0, 5); break;
    case Icon::Close: line(-3.5, -3.5, 3.5, 3.5); line(3.5, -3.5, -3.5, 3.5); break;
    case Icon::RotateLeft: p.scale(-1, 1); [[fallthrough]];
    case Icon::RotateRight:
        p.drawArc(QRectF(-5.5, -5, 11, 11), 40 * 16, 290 * 16);
        poly({{4.9, -6.4}, {4.6, -2.6}, {0.9, -3.1}});
        break;
    case Icon::Mirror:
        line(0, -6.5, 0, 6.5);
        p.drawPolygon(QPolygonF({{-2.75, -4.5}, {-2.75, 4.5}, {-7, 4.5}}));
        p.setBrush(color);
        p.drawPolygon(QPolygonF({{2.75, -4.5}, {2.75, 4.5}, {7, 4.5}}));
        break;
    case Icon::Copy: {
        p.drawRoundedRect(QRectF(-2.5, -2.5, 8.5, 8.5), 2.2, 2.2);
        QPainterPath back;
        back.moveTo(-4.4, 2.6); back.arcTo(QRectF(-6, -1.6, 4.2, 4.2), 260, -80);
        back.lineTo(-6, -3.8); back.arcTo(QRectF(-6, -6, 4.4, 4.4), 180, -90);
        back.lineTo(0.4, -6); back.arcTo(QRectF(-1.6, -6, 4.2, 4.2), 90, -80);
        p.drawPath(back);
        break;
    }
    case Icon::Info:
        p.drawEllipse(QPointF(0, 0), 6.5, 6.5);
        line(0, -0.4, 0, 3.2);
        p.setBrush(color); p.setPen(Qt::NoPen); p.drawEllipse(QPointF(0, -3.1), 1, 1);
        break;
    case Icon::Search: p.drawEllipse(QPointF(-1.2, -1.2), 4.6, 4.6); line(2.3, 2.3, 6, 6); break;
    case Icon::Wrap:
        line(-6.5, -5, 6.5, -5); line(-6.5, 5, -3.5, 5);
        p.drawLine(QPointF(-6.5, 0), QPointF(3.9, 0));
        p.drawArc(QRectF(1.4, 0, 5, 5), 90 * 16, -180 * 16);
        line(3.9, 5, 0, 5); poly({{1.8, 3.1}, {-0.1, 5}, {1.8, 6.9}});
        break;
    case Icon::Lines:
        for (int i = -1; i <= 1; i++) { line(-1.8, i * 4.6, 6.5, i * 4.6); line(-6, i * 4.6, -5.4, i * 4.6); }
        break;
    case Icon::Document: {
        QPainterPath d;
        d.moveTo(1, -6.8); d.lineTo(-3, -6.8); d.quadTo(-5, -6.8, -5, -4.8); d.lineTo(-5, 4.8); d.quadTo(-5, 6.8, -3, 6.8);
        d.lineTo(3, 6.8); d.quadTo(5, 6.8, 5, 4.8); d.lineTo(5, -2.8); d.lineTo(1, -6.8); d.lineTo(1, -2.8); d.lineTo(5, -2.8);
        p.drawPath(d);
        break;
    }
    case Icon::Play: p.setBrush(color); p.drawPolygon(QPolygonF({{-3, -4.6}, {-3, 4.6}, {4.8, 0}})); break;
    case Icon::Pause: p.setPen(QPen(color, 2.6, Qt::SolidLine, Qt::RoundCap)); line(-2.7, -4, -2.7, 4); line(2.7, -4, 2.7, 4); break;
    case Icon::Picture:
        p.drawRoundedRect(QRectF(-7, -5.5, 14, 11), 2.6, 2.6);
        poly({{-6, 3.6}, {-2.4, -0.4}, {0.6, 2.6}, {2.8, 0.6}, {6, 3.6}});
        p.setBrush(color); p.setPen(Qt::NoPen); p.drawEllipse(QPointF(2.7, -2.2), 1.2, 1.2);
        break;
    case Icon::Trash:
        line(-5.6, -4.2, 5.6, -4.2); poly({{-2, -4.4}, {-2, -6.4}, {2, -6.4}, {2, -4.4}});
        poly({{-4.4, -4}, {-3.7, 6.2}, {3.7, 6.2}, {4.4, -4}});
        break;
    case Icon::Fit: poly({{-6, -2}, {-6, -6}, {-2, -6}}); poly({{6, 2}, {6, 6}, {2, 6}}); poly({{2, -6}, {6, -6}, {6, -2}}); poly({{-2, 6}, {-6, 6}, {-6, 2}}); break;
    case Icon::None: break;
    }
    p.restore();
}

// ---- motion and blur --------------------------------------------------------------------------------------------

bool Spring::step(double dt, double response, double eps) {
    if (x == to && v == 0) return false;
    if (g_theme.reduceMotion) { set(to); return false; }
    const double w = 2 * M_PI / response, d = x - to, e = std::exp(-w * dt), a = (v + w * d) * dt;
    x = to + (d + a) * e;
    v = (v - w * a) * e;
    if (std::abs(x - to) < eps && std::abs(v) < eps * 60) { set(to); return false; }
    return true;
}

// Three box passes in each direction, close to a Gaussian. Meant for small (already scaled down) images.
QImage blurred(QImage image, int radius) {
    image = image.convertToFormat(QImage::Format_ARGB32_Premultiplied);
    const int w = image.width(), h = image.height();
    if (radius < 1 || w < 2 || h < 2) return image;
    std::vector<quint32> tmp(std::max(w, h));
    const auto pass = [&](quint32 *px, int n, int stride) {
        const int size = 2 * radius + 1;
        int sum[4] = {};
        const auto at = [&](int i) { return tmp[std::clamp(i, 0, n - 1)]; };
        const auto add = [&](quint32 c, int s) { for (int k = 0; k < 4; k++) sum[k] += s * int(c >> (8 * k) & 255); };
        for (int i = 0; i < n; i++) tmp[i] = px[i * stride];
        for (int i = -radius; i <= radius; i++) add(at(i), 1);
        for (int i = 0; i < n; i++) {
            quint32 out = 0;
            for (int k = 0; k < 4; k++) out |= quint32(sum[k] / size) << (8 * k);
            px[i * stride] = out;
            add(at(i - radius), -1);
            add(at(i + radius + 1), 1);
        }
    };
    auto *bits = reinterpret_cast<quint32 *>(image.bits());
    const int stride = int(image.bytesPerLine() / 4);
    for (int n = 0; n < 3; n++) {
        for (int y = 0; y < h; y++) pass(bits + y * stride, w, 1);
        for (int x = 0; x < w; x++) pass(bits + x, h, stride);
    }
    return image;
}

// ---- glass ------------------------------------------------------------------------------------------------------

Glass::Glass(Window *window, double radius) : QWidget(window), win_(window), radius_(radius) {
    window->add(this);
    hide();
}

void Glass::reveal(bool on, bool animated) {
    if (on == revealed() && shown_.x == shown_.to) return;
    shown_.to = on;
    if (!animated || g_theme.reduceMotion) shown_.set(on);
    if (on) { show(); raise(); }
    else if (shown_.x == 0) hide();
    setAttribute(Qt::WA_TransparentForMouseEvents, !on);
    update();
    win_->animate();
}

bool Glass::tick(double dt) {
    if (shown_.x == shown_.to) return false;
    const bool more = shown_.step(dt, revealed() ? 0.24 : 0.17);
    if (!more && !revealed()) hide();
    update();
    return more;
}

void Glass::paintEvent(QPaintEvent *) {
    QPainter p(this);
    p.setRenderHints(QPainter::Antialiasing | QPainter::SmoothPixmapTransform);
    const Theme &t = g_theme;
    const QRectF r = QRectF(rect()).adjusted(Shadow, Shadow, -Shadow, -Shadow);
    const double o = shown_.x, s = 0.965 + 0.035 * o;
    const QPointF pivot(r.x() + r.width() * origin.x(), r.y() + r.height() * origin.y());
    p.translate(pivot); p.scale(s, s); p.translate(-pivot);
    p.setPen(Qt::NoPen);
    for (int i = Shadow - 1; i > 0; i -= 2) {  // soft shadow, a little lower than the shape
        p.setBrush(QColor(0, 0, 0, int((t.dark ? 13 : 7) * o)));
        p.drawRoundedRect(r.adjusted(-i, -i + 2, i, i).intersected(rect()), radius_ + i, radius_ + i);
    }
    p.setOpacity(o);
    if (!t.reduceTransparency) {
        const double k = 6;
        const QImage back = blurred(win_->backdrop(geometry(), k), 3);
        QBrush b(back);
        b.setTransform(QTransform::fromScale(double(width()) / back.width(), double(height()) / back.height()));
        p.setCompositionMode(QPainter::CompositionMode_Source);  // replaces the sharp picture below
        p.setBrush(b);
        p.drawRoundedRect(r, radius_, radius_);
        p.setCompositionMode(QPainter::CompositionMode_SourceOver);
    }
    p.setBrush(t.glass);
    p.drawRoundedRect(r, radius_, radius_);
    // light catches the upper edge, a hairline separates the shape from bright pictures
    QLinearGradient rim(r.topLeft(), r.bottomLeft());
    QColor low = t.rim; low.setAlphaF(low.alphaF() * 0.35f);
    rim.setColorAt(0, t.rim); rim.setColorAt(0.5, low); rim.setColorAt(1, low);
    p.setBrush(Qt::NoBrush);
    p.setPen(QPen(rim, 1));
    p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius_ - 0.5, radius_ - 0.5);
    p.setPen(QPen(QColor(0, 0, 0, t.dark ? 90 : 26), 1));
    p.drawRoundedRect(r.adjusted(-0.5, -0.5, 0.5, 0.5), radius_ + 0.5, radius_ + 0.5);
    paintBody(p, r);
}

// ---- buttons ----------------------------------------------------------------------------------------------------

Button::Button(QWidget *parent, Window *window, Icon icon, const QString &name, std::function<void()> action) : QAbstractButton(parent), win_(window), icon_(icon) {
    setName(name);
    setFocusPolicy(Qt::TabFocus);
    window->add(this);
    connect(this, &QAbstractButton::clicked, this, [action = std::move(action)] { action(); });
}
Button::Button(QWidget *parent, Window *window, const QString &label, const QString &name, std::function<void()> action) : Button(parent, window, Icon::None, name, std::move(action)) { setText(label); }

void Button::setName(const QString &name) {
    setAccessibleName(name.section(" (", 0, 0));
    setProperty("tip", name);
}

QSize Button::sizeHint() const {
    if (text().isEmpty()) return {34, 32};
    return {QFontMetrics(uiFont(13, primary_ || filled_)).horizontalAdvance(text()) + (filled_ || primary_ ? 30 : 20), 32};
}

bool Button::event(QEvent *e) {
    if (e->type() == QEvent::Enter) { win_->showTip(this, property("tip").toString()); hover_.to = 1; win_->animate(); }
    if (e->type() == QEvent::Leave || e->type() == QEvent::Hide) { win_->hideTip(); hover_.to = 0; win_->animate(); }
    if (e->type() == QEvent::MouseButtonPress) win_->hideTip();
    return QAbstractButton::event(e);
}

bool Button::tick(double dt) {
    press_.to = isDown();
    const bool more = hover_.step(dt, 0.14) | press_.step(dt, 0.14);
    if (more || hover_.v != 0) update();
    if (!more && isVisible()) update();
    return more;
}

void Button::paintEvent(QPaintEvent *) {
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing);
    const auto *glass = dynamic_cast<Glass *>(parentWidget());
    const Theme &t = g_theme;
    p.setOpacity(glass ? glass->opacity() : 1);
    if (isDown() && press_.to == 0) { press_.to = 1; win_->animate(); }
    const QRectF r = QRectF(rect()).adjusted(1, 1, -1, -1);
    const double s = 1 - 0.04 * press_.x, radius = std::min(r.height() / 2, 10.0);
    p.translate(r.center()); p.scale(s, s); p.translate(-r.center());
    p.setPen(Qt::NoPen);
    if (primary_) {
        p.setBrush(isDown() ? t.accent.darker(112) : t.accent);
        p.drawRoundedRect(r, radius, radius);
    } else {
        QColor bg = t.hover;
        const double base = filled_ ? 1 : 0;
        bg.setAlphaF(std::min(1.0, bg.alphaF() * (base + 0.9 * hover_.x * isEnabled() + 0.6 * press_.x)));
        p.setBrush(bg);
        p.drawRoundedRect(r, radius, radius);
        if (on_) { QColor a = t.accent; a.setAlphaF(t.dark ? 0.26 : 0.16); p.setBrush(a); p.drawRoundedRect(r, radius, radius); }
    }
    if (hasFocus()) {
        p.setBrush(Qt::NoBrush);
        p.setPen(QPen(primary_ ? t.text : t.accent, 2));
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), radius - 1, radius - 1);
    }
    QColor fg = primary_ ? (qGray(t.accent.rgb()) > 170 ? QColor("#1D1D1F") : QColor(Qt::white)) : danger_ ? t.danger : on_ ? (t.dark ? t.accent.lighter(135) : t.accent.darker(125)) : t.text;
    if (!isEnabled()) fg = t.text3;
    if (icon_ != Icon::None) drawIcon(p, icon_, r.center(), fg);
    if (!text().isEmpty()) {
        p.setPen(fg);
        p.setFont(uiFont(13, primary_ || filled_));
        p.drawText(r, Qt::AlignCenter, text());
    }
}

// Close, minimise, full screen: grey while the window is inactive, glyphs while the pointer is over the group.
class Lights : public QWidget {
public:
    explicit Lights(Window *w) : QWidget(w), win_(w) { setFixedSize(68, 28); setMouseTracking(true); setAccessibleName("Window"); }

protected:
    static QPointF spot(int i) { return {12 + i * 21.0, 14}; }
    int at(QPointF pos) const { for (int i = 0; i < 3; i++) if (QLineF(pos, spot(i)).length() <= 10.5) return i; return -1; }
    void enterEvent(QEnterEvent *) override { over_ = true; update(); }
    void leaveEvent(QEvent *) override { over_ = false; update(); }
    void mousePressEvent(QMouseEvent *e) override { down_ = e->button() == Qt::LeftButton ? at(e->position()) : -1; update(); }
    void mouseReleaseEvent(QMouseEvent *e) override {
        const int d = std::exchange(down_, -1);
        update();
        if (d < 0 || at(e->position()) != d) return;
        if (d == 0) win_->close(); else if (d == 1) win_->minimize(); else win_->toggleFullscreen();
    }
    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        const QColor on[3] = {"#FF5F57", "#FEBC2E", "#28C840"}, off = g_theme.dark ? QColor(255, 255, 255, 60) : QColor(0, 0, 0, 46);
        for (int i = 0; i < 3; i++) {
            const QPointF c = spot(i);
            const bool lit = over_ || win_->isActiveWindow();
            const QColor col = lit ? (down_ == i ? on[i].darker(125) : on[i]) : off;
            p.setPen(QPen(lit ? QColor(0, 0, 0, 34) : QColor(Qt::transparent), 1));
            p.setBrush(col);
            p.drawEllipse(c, 6.5, 6.5);
            if (!over_) continue;
            p.setPen(QPen(QColor(0, 0, 0, 150), 1.4, Qt::SolidLine, Qt::RoundCap));
            if (i == 0) { p.drawLine(c + QPointF(-2.1, -2.1), c + QPointF(2.1, 2.1)); p.drawLine(c + QPointF(2.1, -2.1), c + QPointF(-2.1, 2.1)); }
            if (i == 1) p.drawLine(c + QPointF(-3, 0), c + QPointF(3, 0));
            if (i == 2) {
                p.setPen(Qt::NoPen); p.setBrush(QColor(0, 0, 0, 150));
                p.drawPolygon(QPolygonF({c + QPointF(-2.8, 1.2), c + QPointF(-2.8, -2.8), c + QPointF(1.2, -2.8)}));
                p.drawPolygon(QPolygonF({c + QPointF(2.8, -1.2), c + QPointF(2.8, 2.8), c + QPointF(-1.2, 2.8)}));
            }
        }
    }

private:
    Window *win_;
    bool over_ = false;
    int down_ = -1;
};

// ---- toast and tooltip ------------------------------------------------------------------------------------------

class Toast : public Glass {
public:
    Toast(Window *w, const QString &text, const QString &action, std::function<void()> act) : Glass(w, 18), text_(text) {
        origin = {0.5, 1};
        setAccessibleName(text);
        width_ = QFontMetrics(uiFont(13)).horizontalAdvance(text) + 36;
        if (!action.isEmpty()) {
            button_ = new Button(this, w, action, action, [this, act = std::move(act)] { reveal(false); act(); });
            button_->setFilled(true);
            width_ += button_->sizeHint().width() - 8;
        }
        timer_.setSingleShot(true);
        connect(&timer_, &QTimer::timeout, this, [this] { reveal(false); });
        timer_.start(action.isEmpty() ? 1800 : 5000);
    }
    void place(QSize win, int bottom) {
        const int w = std::min(width_, win.width() - 32);
        setBody(QRect((win.width() - w) / 2, win.height() - bottom - 36, w, 36));
        if (button_) button_->setGeometry(Shadow + w - button_->sizeHint().width() - 4, Shadow + 4, button_->sizeHint().width(), 28);
    }

protected:
    void paintBody(QPainter &p, QRectF r) override {
        p.setPen(g_theme.text);
        p.setFont(uiFont(13));
        const QRectF tr = r.adjusted(18, 0, button_ ? -button_->width() - 8 : -18, 0);
        p.drawText(tr, Qt::AlignVCenter | Qt::AlignLeft, QFontMetrics(p.font()).elidedText(text_, Qt::ElideMiddle, int(tr.width()) + 1));
    }

private:
    QString text_;
    int width_;
    Button *button_ = nullptr;
    QTimer timer_;
};

class Tip : public Glass {
public:
    explicit Tip(Window *w) : Glass(w, 9) { setAttribute(Qt::WA_TransparentForMouseEvents); }
    void open(QWidget *of, const QString &text) {
        text_ = text;
        const int w = QFontMetrics(uiFont(12)).horizontalAdvance(text) + 20;
        const QRect a(of->mapTo(win_, QPoint(0, 0)), of->size());
        const bool above = a.center().y() > win_->height() / 2;
        origin = {0.5, above ? 1.0 : 0.0};
        setBody(QRect(std::clamp(a.center().x() - w / 2, 6, std::max(6, win_->width() - w - 6)), above ? a.top() - 38 : a.bottom() + 12, w, 26));
        reveal(true);
        setAttribute(Qt::WA_TransparentForMouseEvents);
    }

protected:
    void paintBody(QPainter &p, QRectF r) override { p.setPen(g_theme.text); p.setFont(uiFont(12)); p.drawText(r, Qt::AlignCenter, text_); }

private:
    QString text_;
};

// ---- window -----------------------------------------------------------------------------------------------------

Window::Window(const QString &appId) {
    QGuiApplication::setDesktopFileName(appId);
    setWindowFlags(Qt::Window | Qt::FramelessWindowHint);
    setAttribute(Qt::WA_TranslucentBackground);
    setMouseTracking(true);
    lights_ = new Lights(this);
    lights_->move(12, 12);
    g_windows << this;
    qApp->installEventFilter(this);
    tipTimer_.setSingleShot(true);
}

Window::~Window() { g_windows.removeAll(this); animated_.clear(); }

void Window::placeLights(bool visible) { lights_->setVisible(visible); lights_->raise(); }

void Window::showEvent(QShowEvent *) { windowHandle()->installEventFilter(this); }

// Frame clock: requestUpdate() is paced by the compositor's frame callbacks.
void Window::animate() {
    if (!running_) { running_ = true; clock_.start(); }
    if (windowHandle()) windowHandle()->requestUpdate();
}

bool Window::eventFilter(QObject *o, QEvent *e) {
    if (e->type() == QEvent::UpdateRequest && o == windowHandle()) {
        if (!running_) return false;
        const double dt = std::clamp(clock_.nsecsElapsed() / 1e9, 0.004, 0.05);
        clock_.start();
        bool more = tick(dt);
        const auto list = animated_;
        for (Animated *a : list) if (animated_.contains(a)) more |= a->tick(dt);
        running_ = more;
        if (more) windowHandle()->requestUpdate();
        return true;
    }
    if (e->type() == QEvent::MouseMove || e->type() == QEvent::MouseButtonPress) {
        auto *w = qobject_cast<QWidget *>(o);
        if (!w || w->window() != this) return false;
        auto *m = static_cast<QMouseEvent *>(e);
        const Qt::Edges edges = m->buttons() && e->type() == QEvent::MouseMove ? Qt::Edges() : edgesAt(m->globalPosition());
        if (e->type() == QEvent::MouseButtonPress && edges && m->button() == Qt::LeftButton) { windowHandle()->startSystemResize(edges); return true; }
        if (edgeCursor_) QGuiApplication::restoreOverrideCursor();
        edgeCursor_ = bool(edges);
        if (edges) {
            const bool h = edges & (Qt::LeftEdge | Qt::RightEdge), v = edges & (Qt::TopEdge | Qt::BottomEdge);
            const bool falling = edges == (Qt::TopEdge | Qt::LeftEdge) || edges == (Qt::BottomEdge | Qt::RightEdge);
            QGuiApplication::setOverrideCursor(h && v ? (falling ? Qt::SizeFDiagCursor : Qt::SizeBDiagCursor) : h ? Qt::SizeHorCursor : Qt::SizeVerCursor);
        }
    }
    if (e->type() == QEvent::Leave && o == this && edgeCursor_) { QGuiApplication::restoreOverrideCursor(); edgeCursor_ = false; }
    if (o == this && (e->type() == QEvent::ActivationChange)) lights_->update();
    return false;
}

Qt::Edges Window::edgesAt(QPointF global) const {
    if (filled()) return {};
    const QPointF pos = mapFromGlobal(global);
    const int near = 5, corner = 14;
    const bool l = pos.x() < near, r = pos.x() >= width() - near, t = pos.y() < near, b = pos.y() >= height() - near;
    if (!(l || r || t || b)) return {};
    Qt::Edges e;
    if (l || ((t || b) && pos.x() < corner)) e |= Qt::LeftEdge;
    if (r || ((t || b) && pos.x() >= width() - corner)) e |= Qt::RightEdge;
    if (t || ((l || r) && pos.y() < corner)) e |= Qt::TopEdge;
    if (b || ((l || r) && pos.y() >= height() - corner)) e |= Qt::BottomEdge;
    return e;
}

void Window::mousePressEvent(QMouseEvent *e) {
    if (e->button() == Qt::LeftButton && e->position().y() < TitleHeight) windowHandle()->startSystemMove();
}
void Window::mouseDoubleClickEvent(QMouseEvent *e) {
    if (e->button() == Qt::LeftButton && e->position().y() < TitleHeight) { if (isMaximized()) showNormal(); else showMaximized(); }
}

void Window::toggleFullscreen() { if (isFullScreen()) showNormal(); else showFullScreen(); }

void Window::minimize() {
    // Hyprland has no minimised state; MacShell's Dock keeps minimised windows on this special workspace.
    if (qEnvironmentVariableIsSet("HYPRLAND_INSTANCE_SIGNATURE"))
        QProcess::startDetached("hyprctl", {"dispatch", QString("hl.dsp.window.move({ workspace = \"special:minimized\", follow = false, window = \"pid:%1\" })").arg(QCoreApplication::applicationPid())});
    else
        showMinimized();
}

void Window::resizeEvent(QResizeEvent *) { if (toast_) toast_->place(size(), toastBottom); hideTip(); }

void Window::hideToast() {
    if (!toast_) return;
    remove(toast_);
    for (auto *b : toast_->findChildren<QAbstractButton *>()) remove(static_cast<Button *>(b));
    toast_->hide();
    toast_->deleteLater();
    toast_ = nullptr;
}

void Window::toast(const QString &text, const QString &action, std::function<void()> act) {
    hideToast();
    toast_ = new Toast(this, text, action, std::move(act));
    toast_->place(size(), toastBottom);
    toast_->reveal(true);
}

void Window::showTip(QWidget *of, const QString &text) {
    tipTimer_.disconnect();
    if (text.isEmpty()) return;
    connect(&tipTimer_, &QTimer::timeout, of, [this, of, text] {
        if (!of->isVisible() || !of->underMouse()) return;
        if (!tip_) tip_ = new Tip(this);
        tip_->open(of, text);
    });
    tipTimer_.start(tip_ && tip_->opacity() > 0.3 ? 0 : 550);  // the next one comes at once
}
void Window::hideTip() { tipTimer_.stop(); if (tip_) tip_->reveal(false); }

QImage Window::backdrop(QRect r, double scale) {
    QImage img(std::max(2, qRound(r.width() / scale)), std::max(2, qRound(r.height() / scale)), QImage::Format_ARGB32_Premultiplied);
    img.fill(Qt::transparent);
    QPainter p(&img);
    p.setRenderHints(QPainter::SmoothPixmapTransform | QPainter::Antialiasing);
    p.scale(double(img.width()) / r.width(), double(img.height()) / r.height());
    p.translate(-r.topLeft());
    paintBase(p);
    paintBackdrop(p, r);
    return img;
}

static double windowAlpha() { return g_theme.reduceTransparency || g_theme.contrast ? 1 : g_theme.dark ? 0.86 : 0.88; }

void Window::paintBase(QPainter &p) {
    QColor bg = g_theme.window;
    bg.setAlphaF(isFullScreen() ? 1 : windowAlpha());
    p.save();
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(Qt::NoPen);
    p.setBrush(bg);
    if (corner() > 0) p.drawRoundedRect(rect(), corner(), corner()); else p.drawRect(rect());
    p.restore();
}

// Bar at the window edge: what scrolls below it turns into blurred glass.
void Window::paintStrip(QPainter &p, QRect r) {
    QPainterPath shape, strip;
    shape.addRoundedRect(rect(), corner(), corner());
    strip.addRect(r);
    p.save();
    p.setRenderHints(QPainter::Antialiasing | QPainter::SmoothPixmapTransform);
    p.setPen(Qt::NoPen);
    const QPainterPath path = shape.intersected(strip);
    const QRect wide = r.adjusted(-24, -24, 24, 24);
    const QImage back = blurred(backdrop(wide, 6), 3);
    QBrush b(back);
    b.setTransform(QTransform::fromScale(double(wide.width()) / back.width(), double(wide.height()) / back.height()) * QTransform::fromTranslate(wide.x(), wide.y()));
    p.setCompositionMode(QPainter::CompositionMode_Source);
    p.fillPath(path, b);
    p.setCompositionMode(QPainter::CompositionMode_SourceOver);
    QColor tint = g_theme.window;
    tint.setAlphaF(g_theme.reduceTransparency ? 1 : 0.62);
    p.fillPath(path, tint);
    p.fillRect(QRectF(r.x(), r.y() > 0 ? r.y() : r.bottom(), r.width(), 1), g_theme.hairline);
    p.restore();
}

void Window::paintRim(QPainter &p) {
    if (filled()) return;
    p.save();
    p.setRenderHint(QPainter::Antialiasing);
    p.setBrush(Qt::NoBrush);
    QLinearGradient g(0, 0, 0, height());
    QColor low = g_theme.rim; low.setAlphaF(low.alphaF() * 0.4f);
    g.setColorAt(0, g_theme.rim); g.setColorAt(std::min(0.5, 40.0 / height()), low); g.setColorAt(1, low);
    p.setPen(QPen(g, 1));
    p.drawRoundedRect(QRectF(rect()).adjusted(0.5, 0.5, -0.5, -0.5), corner() - 0.5, corner() - 0.5);
    p.restore();
}

// ---- dialogs ----------------------------------------------------------------------------------------------------

namespace {
class Sheet : public Glass {
public:
    Sheet(Window *w, QWidget *shade, const QString &title, const QString &text, const QStringList &labels, std::function<void(int)> done)
        : Glass(w, 22), title_(title), text_(text), shade_(shade), done_(std::move(done)), before_(QApplication::focusWidget()) {
        origin = {0.5, 0.5};
        setFocusPolicy(Qt::StrongFocus);
        setAccessibleName(title + " " + text);
        for (int i = 0; i < labels.size(); i++) {
            auto *b = new Button(this, w, labels[i], {}, [this, i] { finish(i); });
            b->setAccessibleName(labels[i]);
            b->setFilled(true);
            if (i == 0) b->setPrimary(true);
            buttons_ << b;
        }
    }
    void place(QSize win) {
        const int w = std::min(340, win.width() - 32);
        const QFontMetrics tm(uiFont(15, true)), bm(uiFont(13));
        const int inner = w - 44, th = tm.boundingRect(QRect(0, 0, inner, 999), Qt::TextWrapAnywhere | Qt::TextWordWrap, title_).height();
        const int bh = text_.isEmpty() ? 0 : bm.boundingRect(QRect(0, 0, inner, 999), Qt::TextWordWrap, text_).height() + 6;
        titleH_ = th;
        const int h = 22 + th + bh + 18 + int(buttons_.size()) * 40 + 10;
        setBody(QRect((win.width() - w) / 2, std::max(12, (win.height() - h) / 2), w, h));
        int y = Shadow + 22 + th + bh + 18;
        for (auto *b : buttons_) { b->setGeometry(Shadow + 16, y, w - 32, 34); y += 40; }
    }
    void finish(int i) {
        if (!done_) return;
        auto done = std::exchange(done_, nullptr);
        reveal(false);
        if (before_) before_->setFocus();
        shade_->deleteLater();
        QTimer::singleShot(0, win_, [done, i] { done(i); });
        for (auto *b : buttons_) win_->remove(b);
        QTimer::singleShot(400, this, [this] { win_->remove(this); deleteLater(); });
    }

protected:
    void keyPressEvent(QKeyEvent *e) override {
        if (e->key() == Qt::Key_Escape) finish(-1);
        else if (e->key() == Qt::Key_Return || e->key() == Qt::Key_Enter) {
            for (int i = 0; i < buttons_.size(); i++) if (buttons_[i]->hasFocus()) return finish(i);
            finish(0);
        }
        e->accept();
    }
    bool focusNextPrevChild(bool next) override {
        const int n = int(buttons_.size());
        int at = next ? -1 : n;
        for (int i = 0; i < n; i++) if (buttons_[i]->hasFocus()) at = i;
        buttons_[((at + (next ? 1 : -1)) % n + n) % n]->setFocus(Qt::TabFocusReason);
        return true;
    }
    void paintBody(QPainter &p, QRectF r) override {
        const QRectF in = r.adjusted(22, 22, -22, 0);
        p.setPen(g_theme.text);
        p.setFont(uiFont(15, true));
        p.drawText(QRectF(in.topLeft(), QSizeF(in.width(), titleH_)), Qt::AlignHCenter | Qt::TextWordWrap | Qt::TextWrapAnywhere, title_);
        p.setPen(g_theme.text2);
        p.setFont(uiFont(13));
        p.drawText(in.adjusted(0, titleH_ + 6, 0, 0), Qt::AlignHCenter | Qt::AlignTop | Qt::TextWordWrap, text_);
    }

private:
    QString title_, text_;
    QPointer<QWidget> shade_;
    std::function<void(int)> done_;
    QPointer<QWidget> before_;
    QList<Button *> buttons_;
    int titleH_ = 0;
};

// Dims the window and swallows input while a sheet is open; also keeps the sheet centred on resize.
class Shade : public QWidget {
public:
    explicit Shade(Window *w) : QWidget(w) { setGeometry(w->rect()); w->installEventFilter(this); show(); raise(); }
    Sheet *sheet = nullptr;

protected:
    bool eventFilter(QObject *, QEvent *e) override {
        if (e->type() == QEvent::Resize) { setGeometry(parentWidget()->rect()); if (sheet) sheet->place(size()); }
        return false;
    }
    void mousePressEvent(QMouseEvent *e) override { e->accept(); if (sheet) sheet->setFocus(); }
    void wheelEvent(QWheelEvent *e) override { e->accept(); }
    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(0, 0, 0, g_theme.dark ? 90 : 46));
        const double c = static_cast<Window *>(parentWidget())->corner();
        p.drawRoundedRect(rect(), c, c);
    }
};
}  // namespace

void ask(Window *window, const QString &title, const QString &text, const QStringList &buttons, std::function<void(int)> done) {
    window->hideTip();
    auto *shade = new Shade(window);
    shade->sheet = new Sheet(window, shade, title, text, buttons, std::move(done));
    shade->sheet->place(window->size());
    shade->sheet->reveal(true);
    shade->sheet->setFocus();
}

void contextMenu(QWidget *parent, QPoint global, const QList<MenuItem> &items) {
    auto *m = new QMenu(parent);
    m->setAttribute(Qt::WA_DeleteOnClose);
    m->setAttribute(Qt::WA_TranslucentBackground);
    m->setWindowFlags(m->windowFlags() | Qt::FramelessWindowHint | Qt::NoDropShadowWindowHint);
    const Theme &t = g_theme;
    const auto rgba = [](QColor c, double a) { return QString("rgba(%1,%2,%3,%4)").arg(c.red()).arg(c.green()).arg(c.blue()).arg(int(a * 255)); };
    m->setFont(uiFont(13));
    m->setStyleSheet(QString("QMenu{background:%1;border:1px solid %2;border-radius:12px;padding:5px;color:%3}"
                             "QMenu::item{padding:5px 22px 5px 12px;border-radius:7px}QMenu::item:selected{background:%4;color:white}"
                             "QMenu::item:disabled{color:%5;background:transparent}QMenu::separator{height:1px;background:%2;margin:5px 12px}")
                         .arg(rgba(t.dark ? QColor("#2A2A2D") : QColor("#FFFFFF"), 0.97), rgba(t.dark ? Qt::white : Qt::black, 0.13), t.text.name(), t.accent.name(), rgba(t.text, 0.35)));
    for (const MenuItem &i : items) {
        if (i.text.isEmpty()) { m->addSeparator(); continue; }
        auto *a = m->addAction(i.keys.isEmpty() ? i.text : i.text + "\t" + i.keys, parent, i.act);
        a->setEnabled(i.enabled);
    }
    m->popup(global);
}

void pickFiles(Window *window, bool save, const QString &title, const QString &start, std::function<void(QStringList)> done) {
    if (window->findChild<QProcess *>("picker")) return done({});
    auto *p = new QProcess(window);
    p->setObjectName("picker");
    QStringList args{"--file-selection", "--title", title, "--filename", start};
    if (save) args << "--save" << "--confirm-overwrite";
    else args << "--multiple" << "--separator=\n";
    QObject::connect(p, &QProcess::finished, window, [p, done](int code, QProcess::ExitStatus) {
        const QString out = QString::fromUtf8(p->readAllStandardOutput());
        p->setObjectName({});
        p->deleteLater();
        done(code == 0 ? out.split('\n', Qt::SkipEmptyParts) : QStringList());
    });
    QObject::connect(p, &QProcess::errorOccurred, window, [window, p, done](QProcess::ProcessError e) {
        if (e != QProcess::FailedToStart) return;
        p->setObjectName({});
        p->deleteLater();
        window->toast("zenity: " + p->errorString());
        done({});
    });
    p->start("zenity", args);
}

// ---- application ------------------------------------------------------------------------------------------------

void prepare() {
    // The look is our own: foreign style plugins and platform themes only cost start time and memory.
    qputenv("QT_QPA_PLATFORMTHEME", "none");
    qunsetenv("QT_STYLE_OVERRIDE");
    qputenv("QT_WAYLAND_DISABLE_WINDOWDECORATION", "1");
    QGuiApplication::setHighDpiScaleFactorRoundingPolicy(Qt::HighDpiScaleFactorRoundingPolicy::PassThrough);
}

void setup(QApplication &app) {
    app.setStyle("fusion");
    QFontDatabase::addApplicationFont(":/fonts/OpenRunde-Regular.otf");
    QFontDatabase::addApplicationFont(":/fonts/OpenRunde-Semibold.otf");
    loadTheme();
    // settings.json is replaced on every write, so the folder is watched; it may appear later
    auto *watch = new QFileSystemWatcher(&app);
    const QString dir = QFileInfo(settingsPath()).path();
    if (QFileInfo::exists(dir)) watch->addPath(dir);
    if (QFileInfo::exists(settingsPath())) watch->addPath(settingsPath());
    const auto changed = [watch] {
        if (QFileInfo::exists(settingsPath()) && !watch->files().contains(settingsPath())) watch->addPath(settingsPath());
        if (!loadTheme()) return;
        for (Window *w : std::as_const(g_windows)) {
            w->themeChanged();
            w->update();
            for (QWidget *c : w->findChildren<QWidget *>()) c->update();
        }
    };
    QObject::connect(watch, &QFileSystemWatcher::directoryChanged, &app, changed);
    QObject::connect(watch, &QFileSystemWatcher::fileChanged, &app, changed);
}

QStringList arguments(int argc, char **argv, const char *usage) {
    QStringList out;
    bool options = true;
    for (int i = 1; i < argc; i++) {
        const QByteArray a = argv[i];
        if (options && (a == "-h" || a == "--help")) { fputs(usage, stdout); exit(0); }
        if (options && a == "--") { options = false; continue; }
        out << QFile::decodeName(a);
    }
    return out;
}

}  // namespace ui
