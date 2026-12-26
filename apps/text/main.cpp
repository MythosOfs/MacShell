// mac-text: text editor. One Pane per open file, tabs from two files on, one status line; the search floats above the text.
#include "editor.h"

#include <sys/stat.h>
#include <unistd.h>

using namespace ui;

namespace {

// One quiet line of text on the window itself.
class Status : public QWidget {
public:
    Status(QWidget *parent, std::function<void(QPainter &)> paint) : QWidget(parent), paint_(std::move(paint)) {}

protected:
    void paintEvent(QPaintEvent *) override { QPainter p(this); p.setRenderHint(QPainter::Antialiasing); paint_(p); }

private:
    std::function<void(QPainter &)> paint_;
};

struct Tab { QString name, tip; bool modified; };

class Tabs : public QWidget {
public:
    static constexpr int Height = 32;
    explicit Tabs(Window *w) : QWidget(w), win_(w) { setMouseTracking(true); }
    std::function<void(int)> choose, close;
    void set(QList<Tab> tabs, int current) {
        tabs_ = std::move(tabs);
        current_ = current;
        setAccessibleName(tabs_.value(current).name);
        update();
    }

protected:
    double tabWidth() const { return std::min(220.0, double(width()) / std::max<qsizetype>(1, tabs_.size())); }
    int at(QPointF pos) const {
        const int i = int(std::floor(pos.x() / tabWidth()));
        return i >= 0 && i < tabs_.size() ? i : -1;
    }
    QRectF tab(int i) const { return {i * tabWidth(), 0, tabWidth(), double(height())}; }
    QRectF cross(int i) const { const QRectF r = tab(i); return {r.x() + 6, r.center().y() - 9, 18, 18}; }
    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        const Theme &t = theme();
        for (int i = 0; i < tabs_.size(); i++) {
            const QRectF r = tab(i);
            p.setPen(Qt::NoPen);
            if (i == current_ || i == hover_) {
                QColor bg = t.hover;
                if (i != current_) bg.setAlphaF(bg.alphaF() * 0.5f);
                p.fillRect(r, bg);
            }
            const bool narrow = r.width() < 64;
            if (i == hover_ && (!narrow || i == current_)) {
                if (cross(i).contains(mouse_)) { p.setBrush(t.hover); p.drawEllipse(cross(i)); }
                drawIcon(p, Icon::Close, cross(i).center(), t.text2, 11);
            } else if (tabs_[i].modified) {
                p.setBrush(t.accent);
                p.drawEllipse(cross(i).center(), 3.5, 3.5);
            }
            p.setFont(uiFont(12.5, i == current_));
            p.setPen(i == current_ ? t.text : t.text2);
            const QRectF text = r.adjusted(26, 0, narrow ? -4 : -26, 0);
            const QString s = QFontMetrics(p.font()).elidedText(tabs_[i].name, Qt::ElideMiddle, int(text.width()) + 1);
            p.drawText(text, Qt::AlignCenter, s);
        }
    }
    void mouseMoveEvent(QMouseEvent *e) override {
        mouse_ = e->position();
        if (const int h = at(mouse_); h != hover_) {
            hover_ = h;
            win_->hideTip();
            if (h >= 0) win_->showTip(this, tabs_[h].tip, tab(h).toRect());
        }
        update();
    }
    void leaveEvent(QEvent *) override { hover_ = -1; win_->hideTip(); update(); }
    void mousePressEvent(QMouseEvent *e) override {
        win_->hideTip();
        const int i = at(e->position());
        if (i < 0) return;
        if (e->button() == Qt::MiddleButton || (e->button() == Qt::LeftButton && hover_ == i && cross(i).contains(e->position()))) close(i);
        else if (e->button() == Qt::LeftButton) choose(i);
    }
    void wheelEvent(QWheelEvent *e) override {
        turn_ += e->angleDelta().y() + e->angleDelta().x();
        if (std::abs(turn_) < 120) return;
        choose(std::clamp<int>(current_ + (turn_ > 0 ? -1 : 1), 0, int(tabs_.size()) - 1));
        turn_ = 0;
    }

private:
    Window *win_;
    QList<Tab> tabs_;
    int current_ = 0, hover_ = -1, turn_ = 0;
    QPointF mouse_;
};

class FindPanel : public Glass {
public:
    explicit FindPanel(Window *w) : Glass(w, 14) {
        origin = {1, 0};
        for (auto [field, hint] : {std::pair{&find, i18n("Find")}, std::pair{&with, i18n("Replace with")}}) {
            *field = new QLineEdit(this);
            (*field)->setFrame(false);
            (*field)->setPlaceholderText(hint);
            (*field)->setAccessibleName(hint);
            (*field)->installEventFilter(this);
        }
        const auto button = [&](auto what, const char *name, const char *keys, std::function<void()> act) { return new Button(this, w, what, i18n(name) + (*keys ? QString(" (%1)").arg(keys) : QString()), std::move(act)); };
        case_ = button(QString("Aa"), "Match Case", "Alt+C", [this] { toggle(matchCase, case_); });
        words_ = button(QString("W"), "Whole Words", "Alt+W", [this] { toggle(words, words_); });
        regex_ = button(QString(".*"), "Regular Expression", "Alt+R", [this] { toggle(regex, regex_); });
        up_ = button(Icon::Up, "Previous Match", "Shift+F3", [this] { step(-1); });
        down_ = button(Icon::Down, "Next Match", "F3", [this] { step(1); });
        close_ = button(Icon::Close, "Close", "Esc", [this] { closed(); });
        one_ = new Button(this, w, i18n("Replace"), {}, [this] { replace(false); });
        all_ = new Button(this, w, i18n("Replace All"), {}, [this] { replace(true); });
        for (Button *b : {one_, all_}) b->setFilled(true);
        connect(find, &QLineEdit::textChanged, this, [this] { changed(); });
        restyle();
    }
    std::function<void()> changed, closed;
    std::function<void(int)> step;
    std::function<void(bool)> replace;
    QLineEdit *find, *with;
    bool matchCase = false, words = false, regex = false, replacing = false;

    void toggle(bool &what, Button *b) { what = !what; b->setOn(what); changed(); }
    void toggleCase() { toggle(matchCase, case_); }
    void toggleWords() { toggle(words, words_); }
    void toggleRegex() { toggle(regex, regex_); }
    void setCount(const QString &text, bool bad, bool any, bool writable) {
        count_ = text; bad_ = bad;
        up_->setEnabled(any); down_->setEnabled(any);
        one_->setEnabled(any && writable); all_->setEnabled(any && writable);
        update();
    }
    void restyle() {
        QPalette p;
        p.setColor(QPalette::Base, Qt::transparent);
        p.setColor(QPalette::Text, theme().text);
        p.setColor(QPalette::PlaceholderText, theme().text3);
        p.setColor(QPalette::Highlight, theme().accent);
        p.setColor(QPalette::HighlightedText, Qt::white);
        for (QLineEdit *f : {find, with}) { f->setPalette(p); f->setFont(uiFont(13)); }
    }
    int bodyHeight() const { return 10 + 38 * (narrow_ ? replacing ? 4 : 2 : replacing ? 2 : 1); }
    void place(QSize win, int above) {
        const int w = std::min(480, win.width() - 20);
        narrow_ = w < 400;  // options and count, then the replace buttons, get rows of their own
        setBody(QRect(win.width() - w - 8, above + 8, w, bodyHeight()));
        const int x0 = Shadow + 9, y1 = Shadow + 9, y2 = y1 + 38, right = Shadow + w - 9;
        int x = right;
        for (Button *b : {close_, down_, up_}) { x -= 29; b->setGeometry(x, y1, 28, 30); }
        int ox = narrow_ ? x0 + 87 : x;
        for (Button *b : {regex_, words_, case_}) { ox -= 29; b->setGeometry(ox, narrow_ ? y2 : y1, 28, 30); }
        fields_[0] = QRect(x0, y1, (narrow_ ? x : ox) - x0 - 6, 30);
        counter_ = narrow_ ? QRect(x0 + 93, y2, right - x0 - 93, 30) : fields_[0].adjusted(fields_[0].width() - CountWidth, 0, 0, 0);
        find->setGeometry(fields_[0].adjusted(8, 0, narrow_ ? -8 : -CountWidth, 0));
        const int yw = narrow_ ? y2 + 38 : y2;
        int bx = right;
        for (Button *b : {all_, one_}) { const int bw = b->sizeHint().width() - 6; bx -= bw; b->setGeometry(bx, narrow_ ? yw + 38 : yw, bw, 30); b->setVisible(replacing); bx -= 6; }
        fields_[1] = QRect(x0, yw, (narrow_ ? right : bx) - x0, 30);
        with->setGeometry(fields_[1].adjusted(8, 0, -8, 0));
        with->setVisible(replacing);
        update();
    }

protected:
    static constexpr int CountWidth = 104;
    bool eventFilter(QObject *o, QEvent *e) override {
        if (e->type() == QEvent::FocusIn || e->type() == QEvent::FocusOut) update();
        if (e->type() != QEvent::KeyPress) return false;
        const auto *k = static_cast<QKeyEvent *>(e);
        const bool enter = k->key() == Qt::Key_Return || k->key() == Qt::Key_Enter;
        if (enter && o == with && !(k->modifiers() & Qt::ShiftModifier)) { replace(k->modifiers() & Qt::ControlModifier); return true; }
        if (enter || k->key() == Qt::Key_Up || k->key() == Qt::Key_Down) { step(k->key() == Qt::Key_Up || k->modifiers() & Qt::ShiftModifier ? -1 : 1); return true; }
        return false;
    }
    void paintBody(QPainter &p, QRectF) override {
        for (int i = 0; i <= replacing; i++) {
            const QRectF r = fields_[i];
            p.setPen(Qt::NoPen);
            p.setBrush(theme().hover);
            p.drawRoundedRect(r, 7, 7);
            if ((i ? with : find)->hasFocus()) {
                QColor a = theme().accent; a.setAlphaF(0.75);
                p.setPen(QPen(a, 1.5)); p.setBrush(Qt::NoBrush);
                p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 6.5, 6.5);
            }
        }
        p.setPen(bad_ ? theme().danger : theme().text2);
        p.setFont(uiFont(12));
        p.drawText(counter_.adjusted(0, 0, -8, 0), Qt::AlignRight | Qt::AlignVCenter, count_);
    }

private:
    Button *case_, *words_, *regex_, *up_, *down_, *close_, *one_, *all_;
    QRect fields_[2], counter_;
    QString count_;
    bool bad_ = false, narrow_ = false;
};

QString prefsPath() { return QStandardPaths::writableLocation(QStandardPaths::GenericConfigLocation) + "/macshell/mactext.json"; }

class Editor : public Window {
public:
    explicit Editor(const QStringList &files) : Window("macshell-text") {
        setMinimumSize(240, 260);  // the question before closing fits
        resize(760, 620);
        setAcceptDrops(true);
        QFile f(prefsPath());
        prefs_ = f.open(QIODevice::ReadOnly) ? QJsonDocument::fromJson(f.readAll()).object() : QJsonObject();
        size_ = std::clamp(prefs_.value("fontSize").toInt(13), 8, 48);
        mono_ = prefs_.value("mono").toBool(true);
        wrap_ = prefs_.value("wrap").toBool(true);
        numbers_ = prefs_.value("lineNumbers").toBool(true);
        statusOn_ = prefs_.value("statusLine").toBool(true);

        status_ = new Status(this, [this](QPainter &p) { paintStatus(p); });
        tabs_ = new Tabs(this);
        // Unsaved changes while neither the status line nor a tab can show them: one dot in the corner, above margin and scroll bar.
        dot_ = new Status(this, [this](QPainter &p) { p.setPen(Qt::NoPen); p.setBrush(theme().accent); p.drawEllipse(QRectF(dot_->rect()).adjusted(1, 1, -1, -1)); });
        dot_->setAttribute(Qt::WA_TransparentForMouseEvents);
        dot_->setAccessibleName(i18n("Unsaved changes"));
        tabs_->choose = [this](int i) { select(i); };
        tabs_->close = [this](int i) { closeTab(i); };
        const auto button = [this](const char *label, const char *name, const char *keys, std::function<void()> act) {
            auto *b = new Button(status_, this, i18n(label), i18n(name) + QString(" (%1)").arg(keys), std::move(act));
            b->setFocusPolicy(Qt::NoFocus);
            b->setQuiet(true);
            return buttons_ << b, b;
        };
        sizeButton_ = button("", "Text Size", "Ctrl+0", [this] { zoom(13); });
        wrapButton_ = button("Wrap", "Wrap Lines", "Alt+Z", [this] { setLook(wrap_, !wrap_, "wrap"); });
        numbersButton_ = button("Lines", "Line Numbers", "Alt+L", [this] { setLook(numbers_, !numbers_, "lineNumbers"); });

        shortcuts();
        connect(&count_, &QTimer::timeout, this, [this] { countWords(); });
        connect(&search_, &QTimer::timeout, this, [this] { search(false); });
        connect(&reload_, &QTimer::timeout, this, [this] { checkDisk(); });
        for (QTimer *t : {&count_, &search_, &reload_}) t->setSingleShot(true);
        connect(&watch_, &QFileSystemWatcher::fileChanged, this, [this] { reload_.start(150); });
        connect(qApp, &QGuiApplication::applicationStateChanged, this, [this](Qt::ApplicationState s) { if (s == Qt::ApplicationActive) reload_.start(0); });
        openFiles(files);
        if (panes_.isEmpty()) add(FileData());
        look();
    }
    ~Editor() override { qDeleteAll(panes_); }

    void openFiles(const QStringList &files) {
        QStringList errors;
        for (const QString &path : files) {
            const QString full = QFileInfo(path).absoluteFilePath(), real = QFileInfo(path).canonicalFilePath();
            int open = -1;
            for (int i = 0; i < panes_.size(); i++) {
                const QString &p = panes_[i]->file.path;
                if (!p.isEmpty() && (p == full || (!real.isEmpty() && QFileInfo(p).canonicalFilePath() == real))) open = i;
            }
            if (open >= 0) { select(open); continue; }
            const FileData f = readFile(path);
            if (!f.error.isEmpty()) { errors << QFileInfo(path).fileName() + ": " + i18n(f.error.toUtf8()); continue; }
            add(f);
        }
        if (!errors.isEmpty()) QTimer::singleShot(0, this, [this, errors] { question(i18n("Can't open file"), errors.join('\n'), {i18n("Close")}, [](int) {}); });
    }
    void readStdin() {
        auto *t = QThread::create([this] {
            QFile f;
            if (!f.open(0, QIODevice::ReadOnly)) return;
            const QByteArray raw = f.readAll();
            if (!raw.isEmpty()) QMetaObject::invokeMethod(this, [this, raw] { FileData d = decodeText(raw); add(d); pane()->edit->document()->setModified(true); refresh(); }, Qt::QueuedConnection);
        });
        t->start();  // never joined: the writer may keep the pipe open for ever
    }

protected:
    Pane *pane() const { return panes_.value(current_); }
    CodeEdit *edit() const { return pane()->edit; }

    // ---- tabs ----
    void add(const FileData &f) {
        Pane *first = pane();
        const bool replace = panes_.size() == 1 && (!f.path.isEmpty() || !f.text.isEmpty()) && first->file.path.isEmpty() && !first->modified() && first->edit->document()->isEmpty();
        auto *p = new Pane(this, f);
        p->zoomWheel = [this](QWheelEvent *e) {
            turn_ += e->angleDelta().y();
            if (std::abs(turn_) >= 60) { zoom(size_ + (turn_ > 0 ? 1 : -1)); turn_ = 0; }
        };
        p->scrolled = [this] { overlays(); };
        p->applyLook(size_, mono_, wrap_, numbers_);
        connect(p->edit->document(), &QTextDocument::modificationChanged, this, [this] { refresh(); });
        connect(p->edit->document(), &QTextDocument::contentsChange, this, [this, p](int, int removed, int added) {
            if (p != pane() || (removed == added && !p->edit->document()->isUndoAvailable())) return;
            count_.start(200);
            if (find_ && find_->revealed()) { p->setMatches({}, -1); matches_.clear(); search_.start(120); }
        });
        connect(p->edit, &QPlainTextEdit::cursorPositionChanged, this, [this] { status_->update(); });
        connect(p->edit, &QPlainTextEdit::selectionChanged, this, [this] { status_->update(); });
        connect(p->edit, &QPlainTextEdit::updateRequest, this, [this, p] { if (p == pane()) overlays(); });
        panes_.insert(panes_.isEmpty() ? 0 : current_ + 1, p);
        watch(p);
        if (replace) { panes_.removeOne(first); first->deleteLater(); first->hide(); current_ = -1; }
        select(int(panes_.indexOf(p)));
    }
    void select(int i) {
        if (i < 0 || i >= panes_.size()) return;
        current_ = i;
        Pane *p = pane();
        layout();
        for (Pane *o : std::as_const(panes_)) o->setVisible(o == p);
        p->lower();
        p->edit->setFocus();
        countWords();
        if (find_ && find_->revealed()) search(false);
        refresh();
        if (shown_ == p) return;
        hideToast();  // its button was meant for the other tab
        if (shown_) shown_->seenStamp = 0;
        shown_ = p;
        checkDisk();
    }
    void closeTab(int i) {
        if (i < 0 || i >= panes_.size()) return;
        Pane *p = panes_[i];
        confirm(p, [this, p] {
            if (panes_.size() == 1) { p->edit->document()->setModified(false); close(); return; }
            const int i = int(panes_.indexOf(p));
            if (!p->file.path.isEmpty()) watch_.removePath(p->file.path);
            panes_.removeAt(i);
            p->hide();
            p->deleteLater();
            select(std::min(current_ > i ? current_ - 1 : current_, int(panes_.size()) - 1));
        });
    }
    // Runs `then` when nothing in this file can get lost.
    void confirm(Pane *p, std::function<void()> then) {
        if (!p->modified()) return then();
        select(int(panes_.indexOf(p)));
        question(i18n("“%1” has unsaved changes.").arg(p->name()), i18n("Your changes are lost if you don't save them."), {i18n("Save"), i18n("Don't Save"), i18n("Cancel")}, [this, p, then](int choice) {
            if (choice == 0) save(p, false, then);
            else if (choice == 1) then();
            else discarded_.clear();
        });
    }
    void question(const QString &title, const QString &text, const QStringList &buttons, std::function<void(int)> done) {
        if (asking_) { discarded_.clear(); return; }
        asking_ = true;
        ask(this, title, text, buttons, [this, done = std::move(done)](int i) { asking_ = false; done(i); });
    }
    void closeEvent(QCloseEvent *e) override {
        for (Pane *p : std::as_const(panes_)) {
            if (!p->modified() || discarded_.value(p, -1) == p->edit->document()->revision()) continue;
            e->ignore();
            if (asking_) return;
            confirm(p, [this, p] { if (p->modified()) discarded_[p] = p->edit->document()->revision(); close(); });
            return;
        }
        e->accept();
    }

    // ---- files ----
    void watch(Pane *p) { if (!p->file.path.isEmpty() && QFileInfo::exists(p->file.path)) watch_.addPath(p->file.path); }
    void openDialog() {
        const QString dir = pane()->file.path.isEmpty() ? QDir::homePath() : QFileInfo(pane()->file.path).path();
        pickFiles(this, false, i18n("Open File"), dir + "/", [this](QStringList f) { openFiles(f); });
    }
    void save(Pane *p, bool as, std::function<void()> then = {}) {
        if (p->file.path.isEmpty() || as || !p->file.readOnly.isEmpty()) {
            if (!p->file.readOnly.isEmpty() && p->file.readOnly.startsWith("Large")) { discarded_.clear(); return toast(i18n(p->file.readOnly.toUtf8())); }
            const QString start = p->file.path.isEmpty() ? QDir::homePath() + "/" + i18n("Untitled") + ".txt" : p->file.path;
            QPointer<Pane> alive = p;
            pickFiles(this, true, i18n("Save As"), start, [this, alive, then](QStringList f) {
                if (!alive || f.isEmpty()) { discarded_.clear(); return; }
                write(alive, QFileInfo(f[0]).absoluteFilePath(), alive->file.encoding, then);
            });
            return;
        }
        if (const qint64 now = fileStamp(p->file.path); now && now != p->file.stamp) {  // also a file that appeared after opening
            question(i18n("File changed on disk"), i18n("Another program changed “%1” since you opened it.").arg(p->name()), {i18n("Overwrite"), i18n("Cancel")}, [this, p, then](int i) {
                if (i == 0) write(p, p->file.path, p->file.encoding, then); else discarded_.clear();
            });
            return;
        }
        write(p, p->file.path, p->file.encoding, then);
    }
    void write(Pane *p, const QString &path, const QString &encoding, std::function<void()> then) {
        const QString error = writeFile(path, p->plainText(), encoding, p->file.crlf, p->file.cr);
        if (error == "encoding") {
            question(i18n("Saving failed"), i18n("Some characters don't exist in %1. Save as UTF-8?").arg(encoding), {i18n("Save"), i18n("Cancel")}, [this, p, path, then](int i) {
                if (i == 0) write(p, path, "UTF-8", then); else discarded_.clear();
            });
            return;
        }
        if (!error.isEmpty()) {
            discarded_.clear();
            question(i18n("Saving failed"), QFileInfo(path).fileName() + ": " + error, {i18n("Close")}, [](int) {});
            return;
        }
        const bool moved = p->file.path != path;
        if (moved && !p->file.path.isEmpty()) watch_.removePath(p->file.path);
        p->file.path = path;
        p->file.encoding = encoding;
        p->file.readOnly.clear();
        p->file.stamp = fileStamp(path);
        p->edit->setReadOnly(false);
        p->edit->document()->setModified(false);
        watch(p);
        if (moved) p->refreshLanguage();
        refresh();
        if (then) then();
    }
    void checkDisk() {
        for (Pane *p : std::as_const(panes_)) {
            if (p->file.path.isEmpty()) continue;
            const qint64 now = fileStamp(p->file.path);
            if (now == p->file.stamp) { watch(p); continue; }
            if (now == 0) {
                orphan(p);
                continue;
            }
            watch(p);
            if (p->modified()) {
                if (p != pane() || p->seenStamp == now) continue;  // a hidden tab is told about when it is shown
                p->seenStamp = now;
                QPointer<Pane> alive = p;
                toast(i18n("“%1” changed on disk").arg(p->name()), i18n("Reload"), [this, alive] { if (alive) reload(alive); });
            } else {
                reload(p);
            }
        }
    }
    // The file is gone: the text here is the only copy left.
    void orphan(Pane *p) { p->file.stamp = 0; p->edit->document()->setModified(true); }
    void reload(Pane *p) {
        const FileData f = readFile(p->file.path);
        if (!f.exists) return orphan(p);
        const QString problem = !f.error.isEmpty() ? f.error : p->modified() ? f.readOnly : QString();  // edits stay where they can be saved
        if (!problem.isEmpty()) return toast(p->name() + ": " + i18n(problem.toUtf8()));
        p->load(f, p->modified());
        if (p == pane()) { countWords(); if (find_ && find_->revealed()) search(false); }
        refresh();
    }

    // ---- search ----
    void openFind(bool replace) {
        if (!find_) {
            find_ = new FindPanel(this);
            find_->changed = [this] { search(true); };
            find_->closed = [this] { closeFind(); };
            find_->step = [this](int d) { step(d); };
            find_->replace = [this](bool all) { replaceMatches(all); };
        }
        const QTextCursor c = edit()->textCursor();
        from_ = c.selectionStart();
        const QString sel = c.selectedText();
        find_->replacing = replace && !edit()->isReadOnly();
        find_->reveal(true, false);  // the keyboard opens and closes it: no waiting for motion
        layout();
        if (!sel.isEmpty() && sel.size() < 200 && !sel.contains(QChar(0x2029))) find_->find->setText(sel);
        QLineEdit *f = replace && !find_->find->text().isEmpty() && find_->find->hasFocus() ? find_->with : find_->find;
        f->setFocus();
        f->selectAll();
        search(true);
    }
    // Tabs only from two files on; the text gets everything the tabs and the status line leave.
    void layout() {
        const int above = panes_.size() > 1 ? Tabs::Height : 0, below = statusOn_ ? StatusHeight : 0;
        tabs_->setVisible(above);
        tabs_->setGeometry(0, 0, width(), Tabs::Height);
        status_->setVisible(below);
        status_->setGeometry(0, height() - StatusHeight, width(), StatusHeight);
        int x = width() - 12;
        for (Button *b : std::as_const(buttons_)) {
            const int w = b->sizeHint().width();
            x -= w;
            b->setGeometry(x, 3, w, 22);
            b->setVisible(width() >= 600);
        }
        toastBottom = below + 18;
        if (find_) find_->place(size(), above);
        if (!pane()) return;
        pane()->setGeometry(0, above, width(), height() - above - below);
        makeRoom();
        status_->update();
        showDot();
    }
    void showDot() {
        dot_->setGeometry(width() - 13, 5, 8, 8);
        dot_->setVisible(!statusOn_ && panes_.size() == 1 && pane()->modified());
    }
    // The search panel covers no text: the first line starts below it.
    void makeRoom() { pane()->setTop(find_ && find_->revealed() ? find_->bodyHeight() + 16 : Pane::TopPad); }
    void closeFind() {
        find_->reveal(false, false);
        makeRoom();
        pane()->setMatches({}, -1);
        matches_.clear();
        edit()->setFocus();
    }
    QRegularExpression pattern() const {
        QString s = find_->regex ? find_->find->text() : QRegularExpression::escape(find_->find->text());
        if (find_->words) s = "(?<!\\w)(?:" + s + ")(?!\\w)";
        QRegularExpression::PatternOptions o = QRegularExpression::MultilineOption | QRegularExpression::UseUnicodePropertiesOption;
        if (!find_->matchCase) o |= QRegularExpression::CaseInsensitiveOption;
        return QRegularExpression(s, o);
    }
    static constexpr int MaxMatches = 100000;
    void search(bool jump) {
        search_.stop();
        matches_.clear();
        int now = -1;
        const QRegularExpression re = pattern();
        const bool empty = find_->find->text().isEmpty();
        if (!empty && re.isValid()) {
            const QString text = pane()->plainText();
            for (auto it = re.globalMatch(text); it.hasNext() && matches_.size() < MaxMatches;) {
                const auto m = it.next();
                if (m.capturedLength() > 0) matches_ << qMakePair(int(m.capturedStart()), int(m.capturedLength()));
            }
            const QTextCursor c = edit()->textCursor();
            const int start = jump ? from_ : c.selectionStart();
            const auto it = std::lower_bound(matches_.begin(), matches_.end(), qMakePair(start, 0));
            if (jump && !matches_.isEmpty()) now = it == matches_.end() ? 0 : int(it - matches_.begin());
            else if (it != matches_.end() && it->first == start && it->first + it->second == c.selectionEnd()) now = int(it - matches_.begin());
        }
        showMatch(now, jump);
        if (!empty && !re.isValid()) find_->setCount(i18n("Invalid"), true, false, false);
    }
    void showMatch(int now, bool jump) {
        match_ = now;
        pane()->setMatches(matches_, now);
        if (jump && now >= 0) {
            QTextCursor c = edit()->textCursor();
            c.setPosition(matches_[now].first);
            c.setPosition(matches_[now].first + matches_[now].second, QTextCursor::KeepAnchor);
            const double before = pane()->position();
            edit()->setTextCursor(c);
            if (pane()->position() != before) pane()->reveal(true);
        }
        const bool any = !matches_.isEmpty();
        const QString total = number(matches_.size()) + (matches_.size() >= MaxMatches ? "+" : "");
        find_->setCount(find_->find->text().isEmpty() ? QString() : !any ? i18n("Not found") : now < 0 ? total : i18n("%1 of %2").arg(number(now + 1), total), !any, any, !edit()->isReadOnly());
    }
    void step(int d) {
        if (!find_ || !find_->revealed()) { openFind(false); return; }
        if (search_.isActive()) search(false);
        if (matches_.isEmpty()) return;
        const QTextCursor c = edit()->textCursor();
        const int n = int(matches_.size());
        int now = match_;
        if (now >= 0 && matches_[now].first == c.selectionStart()) now = (now + d + n) % n;
        else {
            const int i = int(std::lower_bound(matches_.begin(), matches_.end(), qMakePair(c.selectionStart(), 0)) - matches_.begin());
            now = d > 0 ? i % n : (i - 1 + n) % n;
        }
        showMatch(now, true);
        from_ = matches_[now].first;
    }
    // $1, $& and $$ in regular expressions
    QString expand(const QRegularExpressionMatch &m) const {
        const QString with = find_->with->text();
        if (!find_->regex) return with;
        QString out;
        for (qsizetype i = 0; i < with.size(); i++) {
            const QChar next = i + 1 < with.size() ? with[i + 1] : QChar();
            if (with[i] == '\\' && (next == 'n' || next == 't' || next == '\\')) { out += next == 'n' ? '\n' : next == 't' ? '\t' : '\\'; i++; }
            else if (with[i] == '$' && next == '$') { out += '$'; i++; }
            else if (with[i] == '$' && next == '&') { out += m.captured(0); i++; }
            else if (with[i] == '$' && next.isDigit()) { out += m.captured(next.digitValue()); i++; }
            else out += with[i];
        }
        return out;
    }
    void replaceMatches(bool all) {
        if (edit()->isReadOnly()) return;
        if (search_.isActive()) search(false);
        if (matches_.isEmpty()) return;
        const QTextCursor sel = edit()->textCursor();
        if (!all && (match_ < 0 || matches_[match_].first != sel.selectionStart() || matches_[match_].second != sel.selectionEnd() - sel.selectionStart())) return step(1);
        const QString text = pane()->plainText();
        const QRegularExpression re = pattern();
        const int first = all ? 0 : match_, last = all ? int(matches_.size()) - 1 : match_;
        QString out;
        int at = matches_[first].first;
        const int begin = at, end = matches_[last].first + matches_[last].second;
        for (int i = first; i <= last; i++) {
            const auto [pos, len] = matches_[i];
            out += QStringView(text).sliced(at, pos - at);
            out += expand(re.match(text, pos, QRegularExpression::NormalMatch, QRegularExpression::AnchorAtOffsetMatchOption));
            at = pos + len;
        }
        QTextCursor c = edit()->textCursor();  // one step for undo
        c.setPosition(begin);
        c.setPosition(end, QTextCursor::KeepAnchor);
        c.insertText(out);
        from_ = c.position();
        if (all) { c.setPosition(begin); from_ = begin; }
        edit()->setTextCursor(c);
        search(!all);
        if (all) toast(i18n("%1 replaced").arg(number(last + 1)), i18n("Undo"), [this] { edit()->undo(); });
    }

    // ---- look ----
    void setLook(bool &what, bool value, const char *key) { what = value; prefs_[key] = value; savePrefs(); look(); }
    void zoom(int size) {
        size_ = std::clamp(size, 8, 48);
        prefs_["fontSize"] = size_;
        savePrefs();
        look();
    }
    void savePrefs() {
        QDir().mkpath(QFileInfo(prefsPath()).path());
        QSaveFile f(prefsPath());
        if (f.open(QIODevice::WriteOnly)) { f.write(QJsonDocument(prefs_).toJson()); f.commit(); }
    }
    void look() {
        for (Pane *p : std::as_const(panes_)) p->applyLook(size_, mono_, wrap_, numbers_);
        wrapButton_->setOn(wrap_);
        numbersButton_->setOn(numbers_);
        sizeButton_->setOn(true);
        sizeButton_->setText(QString("%1 px").arg(size_));
        layout();
        update();
    }
    void themeChanged() override {
        Highlighter::setDark(theme().dark);
        for (Pane *p : std::as_const(panes_)) p->refreshLanguage();
        if (find_) find_->restyle();
        look();
    }
    void overlays() { if (find_ && find_->isVisible()) find_->update(); }
    void refresh() {
        QList<Tab> t;
        for (Pane *p : std::as_const(panes_)) t << Tab{p->name(), p->file.path.isEmpty() ? p->name() : QString(p->file.path).replace(QRegularExpression("^" + QRegularExpression::escape(QDir::homePath()) + "(?=/)"), "~"), p->modified()};
        tabs_->set(t, current_);
        setWindowTitle((pane()->modified() ? "• " : "") + pane()->name() + " — MacText");
        status_->update();
        showDot();
        overlays();
    }
    void countWords() {
        words_ = characters_ = 0;
        for (QTextBlock b = edit()->document()->begin(); b.isValid(); b = b.next()) {
            bool in = false;
            const QString s = b.text();
            for (QChar c : s) {
                const bool w = c.isLetterOrNumber() || c == '_' || (in && (c == '\'' || c == u'’' || c == '-'));
                words_ += w && !in;
                in = w;
                characters_ += !c.isLowSurrogate();
            }
            characters_++;
        }
        characters_--;
        status_->update();
    }

    // File on the left, numbers on the right; what does not fit is left out, the name goes last.
    void paintStatus(QPainter &p) {
        const QTextCursor c = edit()->textCursor();
        const FileData &f = pane()->file;
        const QString dot = "   ·   ";
        QStringList left{QString(), i18n((pane()->highlighter->language() ? pane()->highlighter->language()->name : QString("Plain Text")).toUtf8())}, right;
        if (f.encoding != "UTF-8") left << f.encoding;
        left << (f.cr ? "CR" : f.crlf ? "CRLF" : "LF");
        if (!f.readOnly.isEmpty()) left << i18n(f.readOnly.toUtf8());
        if (c.hasSelection()) right << i18n("%1 selected").arg(number(c.selectionEnd() - c.selectionStart()));
        right << i18n("Ln %1, Col %2").arg(number(c.blockNumber() + 1), number(c.positionInBlock() + 1));
        const qsizetype least = right.size();
        right << i18n("%1 words").arg(number(words_)) << i18n("%1 characters").arg(number(characters_));
        const QFontMetricsF fm(uiFont(12)), bold(uiFont(12, true));
        const QRectF r(18, 0, (buttons_.last()->isHidden() ? width() - 18 : buttons_.last()->x() - 8) - 18, status_->height());
        const double want = std::min(bold.horizontalAdvance(pane()->name()), 160.0) + 14;
        const auto over = [&] { return want + fm.horizontalAdvance(left.join(dot)) + 24 + fm.horizontalAdvance(right.join(dot)) > r.width(); };
        while (right.size() > least && over()) right.removeLast();
        while (left.size() > 1 && over()) left.removeLast();
        const double rw = fm.horizontalAdvance(right.join(dot)), lw = fm.horizontalAdvance(left.join(dot));
        const QString name = bold.elidedText(pane()->name(), Qt::ElideMiddle, r.width() - rw - lw - 24 - 14);
        double x = r.x();
        p.setFont(uiFont(12, true));
        p.setPen(theme().text2);
        p.drawText(r, Qt::AlignLeft | Qt::AlignVCenter, name);
        x += bold.horizontalAdvance(name);
        if (pane()->modified()) {
            p.setPen(Qt::NoPen);
            p.setBrush(theme().accent);
            p.drawEllipse(QPointF(x + 9, r.center().y() + 0.5), 3, 3);
            x += 14;
        }
        p.setFont(uiFont(12));
        p.setPen(theme().text2);
        p.drawText(r.adjusted(x - r.x(), 0, 0, 0), Qt::AlignLeft | Qt::AlignVCenter, left.join(dot));
        p.drawText(r, Qt::AlignRight | Qt::AlignVCenter, right.join(dot));
    }
    void paintBackdrop(QPainter &p, QRect r) override {
        const Pane *one = pane();
        if (!one) return;
        const QPoint o = one->edit->viewport()->mapTo(this, QPoint());
        p.save();
        p.translate(o);
        one->edit->paintText(p, r.translated(-o));
        p.restore();
    }
    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        paintBase(p);
        if (dropping_) {
            p.setRenderHint(QPainter::Antialiasing);
            QColor a = theme().accent;
            p.setPen(QPen(a, 3));
            a.setAlphaF(0.10);
            p.setBrush(a);
            p.drawRoundedRect(QRectF(rect()).adjusted(8, 8, -8, -8), 12, 12);
        }
    }
    void resizeEvent(QResizeEvent *e) override {
        layout();
        Window::resizeEvent(e);
    }

    void dragEnterEvent(QDragEnterEvent *e) override { if (e->mimeData()->hasUrls()) { e->acceptProposedAction(); dropping_ = true; update(); } }
    void dragLeaveEvent(QDragLeaveEvent *) override { dropping_ = false; update(); }
    void dropEvent(QDropEvent *e) override {
        dropping_ = false;
        update();
        QStringList f;
        for (const QUrl &u : e->mimeData()->urls()) if (u.isLocalFile()) f << u.toLocalFile();
        if (!f.isEmpty()) { e->acceptProposedAction(); openFiles(f); }
    }

    void shortcuts() {
        const auto on = [this](const QList<QKeySequence> &keys, std::function<void()> act) {
            auto *s = new QShortcut(this);
            s->setKeys(keys);
            connect(s, &QShortcut::activated, this, [this, act] { if (!asking_) act(); });
        };
        const auto inFind = [this] { return find_ && find_->revealed(); };
        on({Qt::CTRL | Qt::Key_N, Qt::CTRL | Qt::Key_T}, [this] { add(FileData()); });
        on({Qt::CTRL | Qt::Key_O}, [this] { openDialog(); });
        on({Qt::CTRL | Qt::Key_S}, [this] { save(pane(), false); });
        on({Qt::CTRL | Qt::SHIFT | Qt::Key_S}, [this] { save(pane(), true); });
        on({Qt::CTRL | Qt::Key_W}, [this] { closeTab(current_); });
        on({Qt::CTRL | Qt::Key_Q}, [this] { discarded_.clear(); close(); });
        on({Qt::CTRL | Qt::Key_F}, [this] { openFind(find_ && find_->revealed() && find_->replacing); });
        on({Qt::CTRL | Qt::Key_H}, [this] { openFind(true); });
        on({Qt::Key_F3, Qt::CTRL | Qt::Key_G}, [this] { step(1); });
        on({Qt::SHIFT | Qt::Key_F3, Qt::CTRL | Qt::SHIFT | Qt::Key_G}, [this] { step(-1); });
        on({Qt::ALT | Qt::Key_C}, [this, inFind] { if (inFind()) find_->toggleCase(); });
        on({Qt::ALT | Qt::Key_W}, [this, inFind] { if (inFind()) find_->toggleWords(); });
        on({Qt::ALT | Qt::Key_R}, [this, inFind] { if (inFind()) find_->toggleRegex(); });
        on({Qt::Key_Escape}, [this, inFind] { if (inFind()) closeFind(); });
        on({Qt::CTRL | Qt::Key_Plus, Qt::CTRL | Qt::Key_Equal}, [this] { zoom(size_ + 1); });
        on({Qt::CTRL | Qt::Key_Minus}, [this] { zoom(size_ - 1); });
        on({Qt::CTRL | Qt::Key_0}, [this] { zoom(13); });
        on({Qt::ALT | Qt::Key_Z}, [this] { setLook(wrap_, !wrap_, "wrap"); });
        on({Qt::ALT | Qt::Key_L}, [this] { setLook(numbers_, !numbers_, "lineNumbers"); });
        on({Qt::ALT | Qt::Key_M}, [this] { setLook(mono_, !mono_, "mono"); });
        on({Qt::ALT | Qt::Key_S}, [this] { setLook(statusOn_, !statusOn_, "statusLine"); });
        on({Qt::CTRL | Qt::Key_Slash, Qt::CTRL | Qt::SHIFT | Qt::Key_7}, [this] { edit()->toggleComment(); });  // the / of a German keyboard
        on({Qt::ALT | Qt::Key_Up}, [this] { edit()->moveLines(-1); });
        on({Qt::ALT | Qt::Key_Down}, [this] { edit()->moveLines(1); });
        on({Qt::CTRL | Qt::Key_Tab, Qt::CTRL | Qt::Key_PageDown}, [this] { select((current_ + 1) % int(panes_.size())); });
        on({Qt::CTRL | Qt::SHIFT | Qt::Key_Backtab, Qt::CTRL | Qt::SHIFT | Qt::Key_Tab, Qt::CTRL | Qt::Key_PageUp}, [this] { select((current_ + int(panes_.size()) - 1) % int(panes_.size())); });
        on({Qt::Key_F11}, [this] { toggleFullscreen(); });
        for (int i = 0; i < 9; i++) on({QKeySequence(Qt::ALT | Qt::Key(Qt::Key_1 + i))}, [this, i] { select(i); });
    }

private:
    QList<Pane *> panes_;
    int current_ = -1, size_ = 13, turn_ = 0, match_ = -1, from_ = 0;
    qint64 words_ = 0, characters_ = 0;
    bool mono_ = true, wrap_ = true, numbers_ = true, statusOn_ = true, asking_ = false, dropping_ = false;
    QJsonObject prefs_;
    QHash<Pane *, int> discarded_;  // "Don't Save" while the window closes, for exactly this revision of the text
    QPointer<Pane> shown_;
    QList<QPair<int, int>> matches_;
    static constexpr int StatusHeight = 28;
    Status *status_, *dot_;
    Tabs *tabs_;
    FindPanel *find_ = nullptr;
    QList<Button *> buttons_;
    Button *sizeButton_, *wrapButton_, *numbersButton_;
    QTimer count_, search_, reload_;
    QFileSystemWatcher watch_;
};

}  // namespace

int main(int argc, char **argv) {
    QStringList files = arguments(argc, argv, "usage: mac-text [FILE...]\n  opens the files in tabs; without FILE a new document, - or a pipe reads standard input\n");
    struct stat st;
    const bool piped = files.removeAll("-") > 0 || (files.isEmpty() && !fstat(0, &st) && S_ISFIFO(st.st_mode));
    prepare();
    QApplication app(argc, argv);
    setup(app);
    Highlighter::setDark(theme().dark);
    int code;
    {
        Editor w(files);
        w.show();
        if (piped) w.readStdin();
        code = app.exec();
    }
    fflush(nullptr);
    _exit(code);  // the reader of standard input may still wait
}
