// mac-preview: image viewer. The picture has the whole window; name and controls float above it only while they are needed.
#include "image.h"
#include "ui.h"

#include <atomic>
#include <cmath>

using namespace ui;

namespace {

class InfoPanel : public Glass {
public:
    explicit InfoPanel(Window *w) : Glass(w, 18) { origin = {0.85, 1}; }
    void setRows(QList<QPair<QString, QString>> rows) {
        rows_ = std::move(rows);
        QStringList all;
        for (const auto &r : rows_) all << r.first + ": " + r.second;
        setAccessibleName(all.join(", "));
        update();
    }
    void place(QSize win) {
        const int w = std::min(320, win.width() - 24), h = std::min(int(rows_.size()) * 24 + 26, win.height() - 140);
        setBody(QRect(win.width() - w - 12, win.height() - 76 - h, w, h));
    }

protected:
    void paintBody(QPainter &p, QRectF r) override {
        double y = r.y() + 13, label = 0;
        const QFontMetrics fm(uiFont(12.5));
        for (const auto &row : rows_) label = std::max<double>(label, fm.horizontalAdvance(row.first));
        p.setClipRect(r);
        p.setFont(uiFont(12.5));
        for (const auto &[k, v] : rows_) {
            p.setPen(theme().text2);
            p.drawText(QRectF(r.x() + 18, y, label, 24), Qt::AlignVCenter | Qt::AlignRight, k);
            p.setPen(theme().text);
            const QRectF vr(r.x() + 30 + label, y, r.width() - label - 48, 24);
            p.drawText(vr, Qt::AlignVCenter | Qt::AlignLeft, fm.elidedText(v, Qt::ElideMiddle, int(vr.width())));
            y += 24;
        }
    }

private:
    QList<QPair<QString, QString>> rows_;
};

// File name and place in the folder.
class NameLabel : public Glass {
public:
    explicit NameLabel(Window *w) : Glass(w, 14) {}
    void set(const QString &name, const QString &place) { name_ = name; place_ = place; setAccessibleName(place.isEmpty() ? name : name + ", " + place); }
    void show(bool on, bool animated = true) { reveal(on, animated); setAttribute(Qt::WA_TransparentForMouseEvents); }
    void place(QSize win) {
        const QFontMetrics nm(uiFont(12.5, true)), pm(uiFont(12.5));
        placeWidth_ = place_.isEmpty() ? 0 : pm.horizontalAdvance(place_) + 10;
        const int w = std::min(nm.horizontalAdvance(name_) + placeWidth_ + 29, win.width() - 24);
        setBody(QRect((win.width() - w) / 2, 12, w, 28));
        update();
    }

protected:
    void paintBody(QPainter &p, QRectF r) override {
        const QRectF in = r.adjusted(14, 0, -14, 0);
        p.setFont(uiFont(12.5, true));
        p.setPen(theme().text);
        p.drawText(in, Qt::AlignVCenter | Qt::AlignLeft, QFontMetrics(p.font()).elidedText(name_, Qt::ElideMiddle, int(in.width()) - placeWidth_ + 1));
        p.setFont(uiFont(12.5));
        p.setPen(theme().text2);
        p.drawText(in, Qt::AlignVCenter | Qt::AlignRight, place_);
    }

private:
    QString name_, place_;
    int placeWidth_ = 0;
};

class Bar : public Glass {
public:
    using Glass::Glass;
    std::function<void()> left;
    QList<int> separators;

protected:
    void leaveEvent(QEvent *) override { left(); }
    void paintBody(QPainter &p, QRectF r) override {
        for (int x : separators) p.fillRect(QRectF(x, r.center().y() - 9, 1, 18), theme().hairline);
    }
};

class Preview : public Window {
public:
    explicit Preview(const QStringList &files) : Window("macshell-preview") {
        setWindowTitle("Preview");  // the window rule matches this title
        setAcceptDrops(true);
        setMinimumSize(240, 200);
        toastBottom = 76;
        makeBar();
        info_ = new InfoPanel(this);
        name_ = new NameLabel(this);
        open_ = new Button(this, this, i18n("Open Image"), {}, [this] { openDialog(); });
        open_->setFilled(true);
        open_->hide();
        setFocus();             // else the first button starts with a focus ring
        const auto key = [this](const QList<QKeySequence> &keys, auto fn) {
            auto *s = new QShortcut(this);
            s->setKeys(keys);
            connect(s, &QShortcut::activated, this, fn);
        };
        key({Qt::Key_Escape, Qt::Key_Q, QKeySequence("Ctrl+W"), QKeySequence("Ctrl+Q")}, [this] { close(); });
        key({Qt::Key_Left}, [this] { step(-1); });
        key({Qt::Key_Right}, [this] { step(1); });
        key({Qt::Key_Home}, [this] { pruneMissing(); if (!files_.isEmpty()) go(0); });
        key({Qt::Key_End}, [this] { pruneMissing(); if (!files_.isEmpty()) go(int(files_.size()) - 1); });
        key({Qt::Key_Plus, Qt::Key_Equal, QKeySequence("Ctrl++"), QKeySequence("Ctrl+=")}, [this] { zoomBy(1.25, center()); });
        key({Qt::Key_Minus, QKeySequence("Ctrl+-")}, [this] { zoomBy(0.8, center()); });
        key({Qt::Key_0, QKeySequence("Ctrl+0")}, [this] { zoomTo(fitZoom(), center(), true); });
        key({Qt::Key_1}, [this] { zoomTo(1, center()); });
        key({Qt::Key_2}, [this] { zoomTo(2, center()); });
        key({Qt::Key_R}, [this] { turn(1); });
        key({QKeySequence("Shift+R")}, [this] { turn(-1); });
        key({Qt::Key_M, Qt::Key_H}, [this] { mirror(); });
        key({Qt::Key_I}, [this] { toggleInfo(); });
        key({Qt::Key_F, Qt::Key_F11}, [this] { toggleFullscreen(); });
        key({Qt::Key_Space}, [this] { if (auto *b = qobject_cast<QAbstractButton *>(focusWidget())) b->click(); else playPause(); });
        auto *del = new QShortcut(Qt::Key_Delete, this, [this] { trash(); });
        del->setAutoRepeat(false);  // holding the key must not empty the folder
        key({QKeySequence::Copy}, [this] { copy(); });
        key({QKeySequence::Open}, [this] { openDialog(); });
        idle_.setSingleShot(true);
        connect(&idle_, &QTimer::timeout, this, [this] { hideBar(); });
        settle_.setSingleShot(true);
        connect(&settle_, &QTimer::timeout, this, [this] { sharpen(); });
        dropFull_.setSingleShot(true);
        connect(&dropFull_, &QTimer::timeout, this, [this] { if (fitted_) full_ = {}; });
        show_ring_.setSingleShot(true);
        connect(&show_ring_, &QTimer::timeout, this, [this] { ring_ = loading_; animate(); });
        openFiles(files);
        resize(startSize());
    }
    ~Preview() override { QThreadPool::globalInstance()->waitForDone(); }

private:
    // ---- opening ----
    void openFiles(const QStringList &args) {
        if (args.isEmpty()) return;
        QStringList found;
        bool single = args.size() == 1;
        for (const QString &a : args) {
            const QFileInfo f(a);
            if (f.isDir()) { found << imagesIn(f.absoluteFilePath()); single = false; }
            else found << f.absoluteFilePath();
        }
        files_ = found;
        index_ = 0;
        if (files_.isEmpty()) return clear("There are no images in this folder.");
        load();
        if (single) QTimer::singleShot(0, this, [this, path = files_[0]] {  // the neighbours are not needed for the first frame
            if (files_ != QStringList{path}) return;
            QStringList all = imagesIn(QFileInfo(path).path());
            index_ = int(all.indexOf(path));
            if (index_ < 0) { all.prepend(path); index_ = 0; }
            files_ = all;
            updateBar();
            update();
            prefetch();
        });
    }

    void clear(const QString &error) {
        generation_++;
        movie_.reset();
        fit_ = full_ = sharp_ = frame_ = {};
        pic_ = {};
        pic_.error = error;
        loading_ = ring_ = false;
        info_->reveal(false);
        infoButton_->setOn(false);
        updateBar();
        update();
    }

    void load() {
        generation_++;
        movie_.reset();
        full_ = sharp_ = fit_ = {};
        frame_ = {};
        turns_ = 0; flipped_ = false; angle_.set(0); flip_.set(1);
        fitted_ = true;
        busyFull_ = ring_ = false;
        off_ = vel_ = {};
        decoded_ = {};
        pic_ = probe(files_[index_]);
        loading_ = pic_.error.isEmpty();
        zoom_.set(std::log(fitZoom()));
        if (loading_) {
            if (pic_.animated) startMovie();
            else if (auto it = cache_.constFind(files_[index_]); it != cache_.constEnd() && it->modified == modified(files_[index_])) { arrived(it->d, false); }
            else { show_ring_.start(150); request(false); }
        }
        if (!files_.isEmpty()) prefetch();
        if (info_->revealed()) fillInfo();
        setAccessibleName(QFileInfo(files_[index_]).fileName());
        updateBar();
        update();
    }

    void startMovie() {
        movie_ = std::make_unique<QMovie>(pic_.path);
        connect(movie_.get(), &QMovie::frameChanged, this, [this] {
            frame_ = movie_->currentImage();
            if (!pic_.size.isValid()) { pic_.size = frame_.size(); zoom_.set(std::log(fitZoom())); updateBar(); }
            loading_ = false;
            update();
        });
        movie_->start();
        if (movie_->state() == QMovie::NotRunning && frame_.isNull()) { movie_.reset(); pic_.animated = false; request(false); }
    }

    // Results for a picture that is no longer shown are dropped, unless `always`.
    template <typename Work, typename Done> void inBackground(Work work, Done done, bool always = false) {
        QThreadPool::globalInstance()->start([this, work, done, always, g = generation_.load()] {
            if (!always && g != generation_) return;
            auto r = work();
            QMetaObject::invokeMethod(this, [this, r = std::move(r), done, always, g] { if (always || g == generation_) done(r); }, Qt::QueuedConnection);
        });
    }

    void request(bool full) {
        if (full) { if (busyFull_) return; busyFull_ = true; }
        const QSize target = full && !pic_.vector ? QSize() : targetSize(std::exp(zoom_.to));
        inBackground([i = pic_, target] { return decode(i, target); }, [this, full](const Decoded &d) { arrived(d, full); });
    }

    void arrived(const Decoded &d, bool full) {
        loading_ = ring_ = false;
        busyFull_ = false;
        if (d.image.isNull()) { if (fit_.isNull()) pic_.error = d.error; update(); return; }
        const bool first = fit_.isNull();
        decoded_ = d;
        decoded_.image = {};
        if (!pic_.size.isValid()) { pic_.size = d.image.size(); zoom_.set(std::log(fitZoom())); }
        if (full && !pic_.vector) full_ = d.image; else fit_ = d.image;
        sharp_ = {};
        if (first && info_->revealed()) fillInfo();
        settle_.start(0);
        updateBar();
        update();
    }

    static qint64 modified(const QString &path) { return QFileInfo(path).lastModified().toMSecsSinceEpoch(); }

    // Keeps the pictures left and right of this one ready, at window size.
    void prefetch() {
        QHash<QString, Cached> keep;
        for (int d : {1, -1}) {
            const int i = index_ + d;
            if (i < 0 || i >= files_.size()) continue;
            const QString path = files_[i];
            if (cache_.contains(path)) { keep.insert(path, cache_[path]); continue; }
            const QSize box = canvasPixels();
            inBackground([path, box] {
                Cached c;
                c.modified = modified(path);
                const ImageInfo info = probe(path);
                if (info.error.isEmpty() && !info.animated && info.size.isValid()) {
                    const double z = std::min({double(box.width()) / info.size.width(), double(box.height()) / info.size.height(), info.vector ? 1e9 : MaxFit});
                    c.d = decode(info, (QSizeF(info.size) * z).toSize().expandedTo({1, 1}));
                }
                return c;
            }, [this, path](const Cached &c) { if (!c.d.image.isNull() && std::abs(files_.indexOf(path) - index_) == 1) cache_.insert(path, c); }, true);
        }
        cache_ = keep;
    }

    void go(int i) { if (i == index_ || i < 0 || i >= files_.size()) return; index_ = i; load(); showName(); }
    void pruneMissing() {
        bool changed = false;
        for (int i = int(files_.size()) - 1; i >= 0; --i) {
            if (i == index_ || QFileInfo::exists(files_[i])) continue;
            cache_.remove(files_[i]);
            files_.removeAt(i);
            if (i < index_) index_--;
            changed = true;
        }
        if (changed) updateBar();
    }
    void step(int d) { pruneMissing(); go(index_ + d); }

    void openDialog() {
        const QString start = files_.isEmpty() ? QStandardPaths::writableLocation(QStandardPaths::PicturesLocation) + "/" : files_[index_];
        pickFiles(this, false, i18n("Open Image"), start, [this](const QStringList &f) { openFiles(f); });
    }

    // ---- geometry: zoom is device pixels per picture pixel, 1 = every pixel sharp ----
    static constexpr double MaxFit = 1;  // a small picture stays sharp at its own size, only the user makes it larger
    QRectF canvas() const { return rect(); }
    QSize canvasPixels() const { return (canvas().size() * devicePixelRatioF()).toSize(); }
    QPointF center() const { return canvas().center(); }
    QSizeF turnedSize() const { return turns_ % 2 ? QSizeF(pic_.size.transposed()) : QSizeF(pic_.size); }
    double fitZoom() const {
        const QSizeF s = turnedSize(), c = canvas().size() * devicePixelRatioF();
        if (s.isEmpty()) return 1;
        return std::max(1e-4, std::min({c.width() / s.width(), c.height() / s.height(), pic_.vector ? 1e9 : MaxFit}));
    }
    QSize targetSize(double zoom) const { return (QSizeF(pic_.size) * zoom).toSize().expandedTo({1, 1}); }
    bool hasPicture() const { return !fit_.isNull() || !frame_.isNull(); }
    // How far the centre may be away from the centre of the canvas.
    QPointF limit() const {
        const QSizeF s = turnedSize() * std::exp(zoom_.x) / devicePixelRatioF(), c = canvas().size();
        return {std::max(0.0, (s.width() - c.width()) / 2), std::max(0.0, (s.height() - c.height()) / 2)};
    }

    QSize startSize() const {
        const QSizeF screen = QGuiApplication::primaryScreen()->availableSize();
        if (!pic_.size.isValid()) return {720, 480};
        const QSizeF s = QSizeF(pic_.size) / QGuiApplication::primaryScreen()->devicePixelRatio();
        const double k = std::min({1.0, std::min(1200.0, screen.width() * 0.8) / s.width(), std::min(900.0, screen.height() * 0.84) / s.height()});
        return QSize(int(std::ceil(s.width() * k)), int(std::ceil(s.height() * k))).expandedTo({560, 420});
    }

    void zoomTo(double z, QPointF at, bool fit = false) {
        if (!hasPicture() || pic_.size.isEmpty()) return;
        const double f = fitZoom();
        z = std::clamp(z, std::min({f, 1.0, 0.05}), std::max(f, pic_.vector ? 64.0 : 32.0));
        fitted_ = fit || std::abs(z - f) < f * 1e-3;
        zoom_.to = std::log(fitted_ ? f : z);
        anchor_ = at - center();
        if (!dragging_) vel_ = {};
        if (theme().reduceMotion) tick(0.016);
        if (z > f) dropFull_.stop();
        wantPixels();
        updateBar();
        showBar();
        animate();
    }
    void zoomBy(double k, QPointF at) { zoomTo(std::exp(zoom_.to) * k, at); }
    void toggleFit(QPointF at) { if (fitted_ && std::abs(fitZoom() - 1) > 0.01) zoomTo(1, at); else if (fitted_) zoomTo(2, at); else zoomTo(fitZoom(), at, true); }

    // Asks for all pixels as soon as the zoom needs more than there are.
    void wantPixels() {
        if (fit_.isNull() || pic_.vector || !full_.isNull()) return;
        if (targetSize(std::exp(zoom_.to)).width() > fit_.width() && fit_.width() < pic_.size.width()) request(true);
    }

    // At rest the picture is shown with exactly one pixel per device pixel, scaled with an area filter.
    void sharpen() {
        if (fit_.isNull()) return;
        const QSize t = targetSize(std::exp(zoom_.x));
        if (fitted_ && !full_.isNull()) dropFull_.start(15000);
        if (pic_.vector) { if (fit_.size() != t && fit_.width() * double(fit_.height()) < 60e6) request(false); return; }
        wantPixels();
        const QImage &src = !full_.isNull() ? full_ : fit_;
        const QSize c = canvasPixels();
        if (t.width() >= src.width() || sharp_.size() == t || fit_.size() == t || double(t.width()) * t.height() > 3.0 * c.width() * c.height()) return;
        inBackground([src, t] { return src.scaled(t, Qt::IgnoreAspectRatio, Qt::SmoothTransformation); },
                     [this, t](const QImage &i) { if (t == targetSize(std::exp(zoom_.x))) { sharp_ = i; update(); } });
    }

    bool tick(double dt) override {
        bool more = false, moved = false;
        if (zoom_.x != zoom_.to) {
            const double before = zoom_.x;
            more |= zoom_.step(dt, 0.2, 0.0005);
            off_ = anchor_ + (off_ - anchor_) * std::exp(zoom_.x - before);
            moved = true;
        }
        if (angle_.x != angle_.to) { more |= angle_.step(dt, 0.28, 0.05); moved = true; }
        if (flip_.x != flip_.to) { more |= flip_.step(dt, 0.26); moved = true; }
        if (!dragging_) {
            const QPointF l = limit();
            const auto axis = [&](double &x, double &v, double lim) {
                const double edge = std::clamp(x, -lim, lim);
                if (x != edge) {  // springs back, taking the speed along
                    Spring s{x, edge, v};
                    more |= s.step(dt, zoom_.x != zoom_.to ? 0.12 : 0.3, 0.1);
                    x = s.x; v = s.v; moved = true;
                } else if (v != 0) {
                    x += v * dt; v *= std::exp(-dt * 4.2); moved = true;
                    if (std::abs(v) < 6) v = 0; else more = true;
                }
            };
            axis(off_.rx(), vel_.rx(), l.x());
            axis(off_.ry(), vel_.ry(), l.y());
        }
        if (ring_) { spin_ += dt * 400; more = true; moved = true; }
        if (moved) update();
        if (!more && moved) settle_.start(30);
        moving_ = more;
        return more;
    }

    // ---- actions ----
    void turn(int d) {
        if (!hasPicture()) return;
        if (!fitted_) off_ = d > 0 ? QPointF(-off_.y(), off_.x()) : QPointF(off_.y(), -off_.x());
        if (flipped_) d = -d;  // the mirror comes after the rotation
        turns_ = (turns_ + d + 4) % 4;
        angle_.to += 90 * d;
        vel_ = {};
        if (fitted_) { zoom_.to = std::log(fitZoom()); anchor_ = {}; }
        wantPixels();
        updateBar();
        animate();
    }
    void mirror() {
        if (!hasPicture()) return;
        flipped_ = !flipped_;
        flip_.to = flipped_ ? -1 : 1;
        off_.rx() *= -1;
        vel_ = {};
        animate();
    }
    void playPause() {
        if (!movie_) return;
        movie_->setPaused(movie_->state() == QMovie::Running);
        play_->setIconKind(movie_->state() == QMovie::Running ? Icon::Pause : Icon::Play);
        showBar();
    }
    void copy() {
        if (!hasPicture()) return;
        const auto put = [this](QImage i) {
            auto *m = new QMimeData;
            if (turns_ || flipped_) i = i.transformed(QTransform().rotate(90 * turns_)).flipped(flipped_ ? Qt::Horizontal : Qt::Orientations());
            else m->setUrls({QUrl::fromLocalFile(pic_.path)});
            m->setImageData(i);
            QGuiApplication::clipboard()->setMimeData(m);
            toast(i18n("Copied"));
        };
        if (!frame_.isNull()) put(frame_);
        else if (!full_.isNull()) put(full_);
        else inBackground([i = pic_] { return decode(i, {}).image; }, [put](const QImage &i) { if (!i.isNull()) put(i); });
    }
    void trash() {
        if (files_.isEmpty() || !QFileInfo::exists(files_[index_])) return;
        const QString path = files_[index_];
        QString there;
        QDir().mkpath(QStandardPaths::writableLocation(QStandardPaths::GenericDataLocation));  // Qt makes only the last folder
        if (!QFile::moveToTrash(path, &there)) { toast(i18n("Delete failed")); return; }
        const int at = index_;
        files_.removeAt(at);
        cache_.remove(path);
        if (files_.isEmpty()) clear({});
        else { index_ = std::min(at, int(files_.size()) - 1); load(); }
        toast(i18n("Moved to Trash"), i18n("Undo"), [this, path, there, at] {
            if (there.isEmpty() || QFileInfo::exists(path) || !QFile::rename(there, path)) { toast(i18n("Restore failed")); return; }
            const QFileInfo t(there);
            QFile::remove(t.path() + "/../info/" + t.fileName() + ".trashinfo");
            index_ = std::min(at, int(files_.size()));
            files_.insert(index_, path);
            load();
            toast(i18n("Restored"));
        });
    }

    void fillInfo() {
        QList<QPair<QString, QString>> rows;
        const QFileInfo f(pic_.path);
        const QLocale loc(theme().language);
        rows << qMakePair(i18n("Dimensions"), number(pic_.size.width()) + " × " + number(pic_.size.height()));
        rows << qMakePair(i18n("File size"), loc.formattedDataSize(f.size(), f.size() < 1024 ? 0 : 1, QLocale::DataSizeSIFormat));
        QString format = pic_.format;
        if (decoded_.depth > 8) format += QString(" · %1 Bit").arg(decoded_.depth);
        if (decoded_.alpha) format += " · " + i18n("with alpha");
        rows << qMakePair(i18n("Format"), format);
        if (movie_ && movie_->frameCount() > 1) rows << qMakePair(i18n("Frames"), number(movie_->frameCount()));
        if (!pic_.vector) rows << qMakePair(i18n("Color space"), decoded_.colorSpace.isEmpty() ? QString("sRGB") : decoded_.colorSpace);
        bool dated = false;
        for (const auto &[k, v] : exif(pic_.path)) {
            const bool date = !qstrcmp(k, "Date");
            rows << qMakePair(i18n(k), date ? loc.toString(QDateTime::fromString(v, Qt::ISODate), QLocale::ShortFormat) : v);
            dated |= date;
        }
        if (!dated) rows << qMakePair(i18n("Modified"), loc.toString(f.lastModified(), QLocale::ShortFormat));
        rows << qMakePair(i18n("Folder"), QDir::toNativeSeparators(f.path()).replace(QDir::homePath(), "~"));
        info_->setRows(rows);
        info_->place(size());
    }
    void toggleInfo() {
        const bool on = !info_->revealed() && hasPicture();
        if (on) { fillInfo(); }
        info_->reveal(on);
        infoButton_->setOn(on);
        showBar();
    }

    // ---- floating bar ----
    void makeBar() {
        bar_ = new Bar(this, 21);
        bar_->origin = {0.5, 1};
        bar_->left = [this] { idle_.start(700); };
        const auto b = [this](Icon i, const char *name, const char *keys, auto fn) { auto *x = new Button(bar_, this, i, i18n(name) + keys, fn); buttons_ << x; return x; };
        prev_ = b(Icon::Left, "Previous", " (←)", [this] { step(-1); });
        next_ = b(Icon::Right, "Next", " (→)", [this] { step(1); });
        buttons_ << nullptr;
        zoomOut_ = b(Icon::Minus, "Zoom Out", " (−)", [this] { zoomBy(0.8, center()); });
        zoomLabel_ = new Button(bar_, this, "100 %", i18n("Fit / Actual Size") + " (0 / 1)", [this] { toggleFit(center()); });
        buttons_ << zoomLabel_;
        zoomIn_ = b(Icon::Plus, "Zoom In", " (+)", [this] { zoomBy(1.25, center()); });
        buttons_ << nullptr;
        play_ = b(Icon::Pause, "Play / Pause", " (Space)", [this] { playPause(); });
        rotateLeft_ = b(Icon::RotateLeft, "Rotate Left", " (Shift+R)", [this] { turn(-1); });
        rotateRight_ = b(Icon::RotateRight, "Rotate Right", " (R)", [this] { turn(1); });
        mirror_ = b(Icon::Mirror, "Mirror", " (M)", [this] { mirror(); });
        buttons_ << nullptr;
        copy_ = b(Icon::Copy, "Copy", " (Ctrl+C)", [this] { copy(); });
        infoButton_ = b(Icon::Info, "Info", " (I)", [this] { toggleInfo(); });
    }
    // What a narrow window goes without, first to last; all of it stays on the keyboard, zoom also on the wheel and info on the right button.
    QSet<Button *> dropped(bool many) const {
        const auto width = [&](const QSet<Button *> &gone) {
            int w = 9;
            bool any = false, gap = false;
            for (Button *b : buttons_) {
                if (!b) { gap = any; continue; }
                if (gone.contains(b)) continue;
                w += (gap ? 9 : 0) + (b == zoomLabel_ ? 62 : 34) + 1;
                any = true; gap = false;
            }
            return w;
        };
        QSet<Button *> gone;
        if (!many) gone << prev_ << next_;
        if (!movie_) gone << play_;
        for (const QList<Button *> &group : {QList{mirror_}, {rotateLeft_}, {copy_}, {infoButton_}, {rotateRight_}, {zoomOut_, zoomIn_}, {zoomLabel_}}) {
            if (width(gone) <= this->width() - 24) break;
            for (Button *b : group) gone << b;
        }
        return gone;
    }
    void updateBar() {
        const bool many = files_.size() > 1;
        const QSet<Button *> gone = dropped(many);
        for (Button *b : std::as_const(buttons_)) {
            if (!b) continue;
            if (gone.contains(b) && b->hasFocus()) setFocus();  // else the focus moves on and keeps the bar open
            b->setVisible(!gone.contains(b));
        }
        prev_->setEnabled(index_ > 0);
        next_->setEnabled(index_ + 1 < files_.size());
        if (movie_) play_->setIconKind(movie_->state() == QMovie::Paused ? Icon::Play : Icon::Pause);
        zoomLabel_->setText(QString("%1 %").arg(qRound(std::exp(zoom_.to) * 100)));
        int x = Glass::Shadow + 5;
        bar_->separators.clear();
        bool any = false, gap = false;
        for (Button *b : buttons_) {
            if (!b) { gap = any; continue; }
            if (gone.contains(b)) continue;
            if (gap) { bar_->separators << x + 4; x += 9; gap = false; }
            const int w = b == zoomLabel_ ? 62 : 34;
            b->setGeometry(x, Glass::Shadow + 5, w, 32);
            x += w + 1;
            any = true;
        }
        const int w = x + 4 - Glass::Shadow;
        bar_->setBody(QRect((width() - w) / 2, height() - 24 - 42, w, 42));
        bar_->update();
        if (files_.isEmpty() || !pic_.error.isEmpty()) bar_->reveal(false);
        if (files_.isEmpty()) name_->show(false);
        else name_->set(QFileInfo(files_[index_]).fileName(), many ? QString("%1 / %2").arg(index_ + 1).arg(files_.size()) : QString());
        name_->place(size());
        const QSize o = open_->sizeHint();
        open_->setGeometry((width() - o.width()) / 2, messageBottom() + 13, o.width(), o.height());
        open_->setVisible(files_.isEmpty());
    }
    void showName(bool animated = false) {
        if (files_.isEmpty()) return;
        name_->show(true, animated);
        idle_.start(2000);
    }
    void showBar() {
        showName(true);
        if (!hasPicture()) return;
        if (cursor().shape() == Qt::BlankCursor) unsetCursor();
        bar_->reveal(true);
        info_->raise();
    }
    void hideBar() {
        if (info_->revealed() || (bar_->underMouse() && bar_->revealed())) return;
        for (Button *b : buttons_) if (b && b->hasFocus()) return;
        bar_->reveal(false);
        name_->show(false);
        if (isFullScreen()) setCursor(Qt::BlankCursor);
    }

    // ---- painting ----
    void paintPicture(QPainter &p) {
        const bool rest = !moving_ && zoom_.x == zoom_.to && angle_.x == angle_.to && flip_.x == flip_.to;
        const double dpr = devicePixelRatioF(), z = std::exp(zoom_.x);
        const QSize t = targetSize(z);
        const QImage *src = &fit_;
        if (!frame_.isNull()) src = &frame_;
        else if (rest && sharp_.size() == t) src = &sharp_;
        else if (!full_.isNull() && t.width() > fit_.width()) src = &full_;
        if (src->isNull()) return;
        // the corner sits on a device pixel, so an unscaled picture stays unfiltered
        const QSizeF shown = turns_ % 2 ? QSizeF(t.transposed()) : QSizeF(t);
        QPointF tl = (center() + off_) * dpr - QPointF(shown.width(), shown.height()) / 2;
        if (rest) tl = QPointF(tl.toPoint());
        const QPointF mid = tl + QPointF(shown.width(), shown.height()) / 2;
        p.save();
        p.scale(1 / dpr, 1 / dpr);
        p.translate(mid);
        p.scale(flip_.x, 1);
        p.rotate(angle_.x);
        p.setRenderHint(QPainter::SmoothPixmapTransform, z < 8);
        const QRectF r(-t.width() / 2.0, -t.height() / 2.0, t.width(), t.height());
        p.drawImage(r, *src);
        p.restore();
    }

    void paintBackdrop(QPainter &p, QRect) override { if (hasPicture()) paintPicture(p); }

    QPair<QString, QString> message() const {
        if (pic_.error.isEmpty()) return {i18n("Drop an image here"), i18n("or press Ctrl+O")};
        return {i18n("Could not open image"), i18n(pic_.error.toUtf8())};
    }
    int textHeight(const QString &text, const QFont &font) const { return QFontMetrics(font).boundingRect(QRect(0, 0, width() - 40, 999), Qt::AlignHCenter | Qt::TextWordWrap, text).height(); }
    bool lowWindow() const { return height() < 300; }  // no room for the symbol above the text
    double messageMiddle() const { return center().y() - (lowWindow() ? 58 : 0); }
    int messageBottom() const { return int(messageMiddle()) + 12 + textHeight(message().first, uiFont(16, true)) + textHeight(message().second, uiFont(13)); }
    void paintMessage(QPainter &p, Icon icon) {
        const QPointF c(center().x(), messageMiddle());
        const auto [title, sub] = message();
        const int th = textHeight(title, uiFont(16, true)), sh = textHeight(sub, uiFont(13));
        p.setRenderHint(QPainter::Antialiasing);
        if (!lowWindow()) {
            const QRectF disc(c.x() - 34, c.y() - 78, 68, 68);
            p.setPen(Qt::NoPen);
            QColor bg = theme().hover;
            if (dropping_) { bg = theme().accent; bg.setAlphaF(0.25f); }
            p.setBrush(bg);
            p.drawRoundedRect(disc, 20, 20);
            drawIcon(p, icon, disc.center(), dropping_ ? theme().accent : theme().text2, 30);
        }
        p.setPen(theme().text);
        p.setFont(uiFont(16, true));
        p.drawText(QRectF(20, c.y() + 8, width() - 40, th), Qt::AlignHCenter | Qt::TextWordWrap, title);
        p.setPen(theme().text2);
        p.setFont(uiFont(13));
        p.drawText(QRectF(20, c.y() + 12 + th, width() - 40, sh), Qt::AlignHCenter | Qt::TextWordWrap, sub);
    }

    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        paintBase(p);
        if (files_.isEmpty() || !pic_.error.isEmpty()) paintMessage(p, Icon::Picture);
        else paintPicture(p);
        if (ring_) {
            p.setRenderHint(QPainter::Antialiasing);
            p.setPen(QPen(theme().text2, 2.4, Qt::SolidLine, Qt::RoundCap));
            p.drawArc(QRectF(center().x() - 12, center().y() - 12, 24, 24), -int(spin_ * 16), 270 * 16);
        }
        if (dropping_ && hasPicture()) { p.setRenderHint(QPainter::Antialiasing); p.setBrush(Qt::NoBrush); p.setPen(QPen(theme().accent, 3)); p.drawRoundedRect(QRectF(rect()).adjusted(8, 8, -8, -8), 12, 12); }
    }

    // ---- input ----
    void wheelEvent(QWheelEvent *e) override {
        const bool pixels = !e->pixelDelta().isNull() && e->phase() != Qt::NoScrollPhase;
        if (pixels && !(e->modifiers() & Qt::ControlModifier) && !fitted_) {  // two fingers on a touchpad move the picture
            const QPointF l = limit();
            off_ += QPointF(e->pixelDelta());
            off_ = {std::clamp(off_.x(), -l.x(), l.x()), std::clamp(off_.y(), -l.y(), l.y())};
            settle_.start(80);
            update();
            return;
        }
        const double d = e->angleDelta().y() ? e->angleDelta().y() : e->angleDelta().x();
        if (d != 0) zoomBy(std::exp(d / 120.0 * 0.18), e->position());
    }
    bool event(QEvent *e) override {
        if (e->type() == QEvent::NativeGesture) {
            auto *g = static_cast<QNativeGestureEvent *>(e);
            if (g->gestureType() == Qt::ZoomNativeGesture) { zoomBy(1 + g->value(), g->position()); return true; }
        }
        if (e->type() == QEvent::DevicePixelRatioChange) refit();
        if (e->type() == QEvent::Leave && !bar_->underMouse()) idle_.start(500);
        if (e->type() == QEvent::WindowStateChange) { if (!isFullScreen()) unsetCursor(); }
        return Window::event(e);
    }
    void mousePressEvent(QMouseEvent *e) override {
        if (e->button() == Qt::LeftButton && hasPicture()) {
            const QPointF l = limit();
            if (l.isNull()) return;
            dragging_ = true;
            vel_ = {};
            grab_ = e->position() - off_;
            track_.start();
            last_ = e->position();
            setCursor(Qt::ClosedHandCursor);
        }
    }
    void mouseMoveEvent(QMouseEvent *e) override {
        if (dragging_) {
            const QPointF raw = e->position() - grab_, l = limit();
            // past the edge the picture follows less and less
            const auto rubber = [](double v, double lim, double span) {
                const double over = std::abs(v) - lim;
                return over <= 0 ? v : std::copysign(lim + (1 - 1 / (over * 0.55 / span + 1)) * span, v);
            };
            off_ = {rubber(raw.x(), l.x(), width() * 0.5), rubber(raw.y(), l.y(), height() * 0.5)};
            const double dt = std::max(0.001, track_.nsecsElapsed() / 1e9);
            track_.start();
            vel_ = vel_ * 0.6 + (e->position() - last_) / dt * 0.4;
            last_ = e->position();
            moving_ = true;
            update();
        } else if (e->position() != seen_) {
            seen_ = e->position();
            showBar();
        }
    }
    void mouseReleaseEvent(QMouseEvent *) override {
        if (!dragging_) return;
        dragging_ = false;
        unsetCursor();
        if (track_.elapsed() > 60 || theme().reduceMotion) vel_ = {};  // held still before letting go
        const QPointF l = limit();
        if (std::abs(off_.x()) > l.x()) vel_.rx() = 0;
        if (std::abs(off_.y()) > l.y()) vel_.ry() = 0;
        if (vel_.isNull()) settle_.start(0);
        moving_ = false;
        update();
        animate();
    }
    void mouseDoubleClickEvent(QMouseEvent *e) override {
        if (files_.isEmpty()) openDialog();
        else if (e->button() == Qt::LeftButton) toggleFit(e->position());
    }
    void contextMenuEvent(QContextMenuEvent *e) override { e->accept(); toggleInfo(); }

    void refit() {
        if (fitted_) { zoom_.set(std::log(fitZoom())); off_ = {}; }
        settle_.start(60);
        updateBar();
        info_->place(size());
        update();
    }
    void resizeEvent(QResizeEvent *e) override { Window::resizeEvent(e); refit(); }

    void dragEnterEvent(QDragEnterEvent *e) override { if (e->mimeData()->hasUrls()) { e->acceptProposedAction(); dropping_ = true; update(); } }
    void dragLeaveEvent(QDragLeaveEvent *) override { dropping_ = false; update(); }
    void dropEvent(QDropEvent *e) override {
        dropping_ = false;
        update();
        QStringList f;
        for (const QUrl &u : e->mimeData()->urls()) if (u.isLocalFile()) f << u.toLocalFile();
        if (!f.isEmpty()) { e->acceptProposedAction(); openFiles(f); }
    }

    struct Cached { qint64 modified = 0; Decoded d; };
    QStringList files_;
    int index_ = 0;
    std::atomic<quint64> generation_ = 0;
    ImageInfo pic_;
    Decoded decoded_;               // properties only
    QImage fit_, full_, sharp_, frame_;  // at window size, all pixels, exactly at the shown size, current animation frame
    QHash<QString, Cached> cache_;
    std::unique_ptr<QMovie> movie_;
    bool loading_ = false, busyFull_ = false, ring_ = false, moving_ = false;
    double spin_ = 0;
    Spring zoom_, angle_, flip_{1, 1, 0};
    int turns_ = 0;
    bool flipped_ = false, fitted_ = true, dragging_ = false, dropping_ = false;
    QPointF off_, vel_, anchor_, grab_, last_, seen_;
    QElapsedTimer track_;
    QTimer idle_, settle_, dropFull_, show_ring_;
    Bar *bar_;
    InfoPanel *info_;
    NameLabel *name_;
    Button *open_;
    QList<Button *> buttons_;
    Button *prev_, *next_, *play_, *zoomLabel_, *zoomOut_, *zoomIn_, *rotateLeft_, *rotateRight_, *mirror_, *copy_, *infoButton_;
};

}  // namespace

int main(int argc, char **argv) {
    const QStringList files = arguments(argc, argv, "usage: mac-preview [FILE|FOLDER...]\n  shows the pictures; the arrow keys go through the folder of a single FILE\n");
    prepare();
    QApplication app(argc, argv);
    QImageReader::setAllocationLimit(1024);
    setup(app);
    Preview w(files);
    w.show();
    return app.exec();
}
