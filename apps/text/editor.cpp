#include "editor.h"

#include <cmath>

using namespace ui;

// Thin scroll bar above the text: appears while scrolling, grows under the pointer.
class Scroller : public QWidget, public Animated {
public:
    Scroller(Pane *pane, Window *win) : QWidget(pane), pane_(pane), win_(win) {
        win->add(this);
        hide_.setSingleShot(true);
        connect(&hide_, &QTimer::timeout, this, [this] { if (!grabbed_ && !underMouse()) { shown_.to = 0; win_->animate(); } });
    }
    void wake() { shown_.to = 1; hide_.start(900); win_->animate(); update(); }
    bool tick(double dt) override {
        const bool more = shown_.step(dt, 0.2) | wide_.step(dt, 0.2);
        if (more) update();
        return more;
    }

protected:
    QRectF thumb() const {
        const double max = pane_->maxPosition(), track = height() - 8, view = height();
        if (max <= 0) return {};
        const double h = std::max(32.0, track * view / (view + max)), w = 6 + 3 * wide_.x;
        return {width() - w - 3, 4 + (track - h) * std::clamp(pane_->position() / max, 0.0, 1.0), w, h};
    }
    void paintEvent(QPaintEvent *) override {
        const QRectF t = thumb();
        if (t.isEmpty() || shown_.x <= 0) return;
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        QColor c = theme().text;
        c.setAlphaF(0.34 * shown_.x + 0.14 * wide_.x * shown_.x);
        p.setPen(Qt::NoPen);
        p.setBrush(c);
        p.drawRoundedRect(t, t.width() / 2, t.width() / 2);
    }
    void enterEvent(QEnterEvent *) override { setCursor(Qt::ArrowCursor); wide_.to = 1; wake(); }
    void leaveEvent(QEvent *) override { wide_.to = grabbed_; wake(); }
    void mousePressEvent(QMouseEvent *e) override {
        const QRectF t = thumb();
        grabbed_ = !t.isEmpty();
        at_ = t.contains(QPointF(t.center().x(), e->position().y())) ? e->position().y() - t.y() : t.height() / 2;
        mouseMoveEvent(e);
    }
    void mouseMoveEvent(QMouseEvent *e) override {
        if (!grabbed_) return;
        const double free = height() - 8 - thumb().height();
        if (free > 0) pane_->scrollTo((e->position().y() - at_ - 4) / free * pane_->maxPosition(), false);
    }
    void mouseReleaseEvent(QMouseEvent *) override { grabbed_ = false; wide_.to = underMouse(); wake(); }
    void wheelEvent(QWheelEvent *e) override { pane_->wheel(e); }

private:
    Pane *pane_;
    Window *win_;
    Spring shown_, wide_;
    QTimer hide_;
    bool grabbed_ = false;
    double at_ = 0;
};

// ---- CodeEdit ---------------------------------------------------------------------------------------------------

class Gutter : public QWidget {
public:
    Gutter(CodeEdit *e, std::function<void(QPaintEvent *)> paint) : QWidget(e), paint_(std::move(paint)) { setAttribute(Qt::WA_TransparentForMouseEvents); }

protected:
    void paintEvent(QPaintEvent *e) override { paint_(e); }

private:
    std::function<void(QPaintEvent *)> paint_;
};

CodeEdit::CodeEdit(Pane *pane) : QPlainTextEdit(pane), pane_(pane) {
    setFrameShape(QFrame::NoFrame);
    setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    document()->setDocumentMargin(0);
    setCursorWidth(0);  // the caret is drawn below
    viewport()->setAutoFillBackground(false);
    setAutoFillBackground(false);
    gutter_ = new Gutter(this, [this](QPaintEvent *e) { paintGutter(e); });
    connect(this, &QPlainTextEdit::blockCountChanged, this, [this] { layoutGutter(); });
    connect(this, &QPlainTextEdit::updateRequest, this, [this] { gutter_->update(); });
    connect(this, &QPlainTextEdit::cursorPositionChanged, this, [this] { wake(); viewport()->update(); gutter_->update(); });
    connect(&blink_, &QTimer::timeout, this, [this] { caretOn_ = !caretOn_; viewport()->update(cursorRect().adjusted(-3, -1, 4, 1)); });
}

void CodeEdit::wake() {
    caretOn_ = true;
    const int t = QGuiApplication::styleHints()->cursorFlashTime();
    if (t > 0 && hasFocus()) blink_.start(t / 2); else blink_.stop();
    viewport()->update(cursorRect().adjusted(-3, -1, 4, 1));
}

double CodeEdit::lineHeight() const {
    const QTextLayout *l = document()->firstBlock().layout();
    return l && l->lineCount() ? l->lineAt(0).height() : QFontMetricsF(font()).height();
}

int CodeEdit::gutterWidth() const {
    if (!numbers) return 0;
    const int digits = std::max(2, int(QString::number(blockCount()).size()));
    return 18 + 14 + digits * QFontMetrics(uiFont(font().pixelSize() * 0.86)).horizontalAdvance('8');
}
void CodeEdit::layoutGutter() {
    const int g = gutterWidth();
    setViewportMargins(g ? g : 20, 0, 18, 0);
    gutter_->setVisible(numbers);
    gutter_->setGeometry(0, 0, g, height());
}
void CodeEdit::resizeEvent(QResizeEvent *e) { QPlainTextEdit::resizeEvent(e); layoutGutter(); }

void CodeEdit::paintGutter(QPaintEvent *e) {
    QPainter p(gutter_);
    p.setFont(uiFont(font().pixelSize() * 0.86));
    const int current = textCursor().blockNumber();
    for (QTextBlock b = firstVisibleBlock(); b.isValid(); b = b.next()) {
        const QRectF r = blockBoundingGeometry(b).translated(contentOffset());
        if (r.top() > e->rect().bottom()) break;
        if (r.bottom() < e->rect().top()) continue;
        p.setPen(b.blockNumber() == current ? theme().text2 : theme().text3);
        p.drawText(QRectF(0, r.top(), gutter_->width() - 16, lineHeight()), Qt::AlignRight | Qt::AlignVCenter, QString::number(b.blockNumber() + 1));
    }
}

void CodeEdit::paintText(QPainter &p, const QRect &clip) {
    p.setPen(theme().text);
    for (QTextBlock b = firstVisibleBlock(); b.isValid(); b = b.next()) {
        const QRectF r = blockBoundingGeometry(b).translated(contentOffset());
        if (r.top() > clip.bottom()) break;
        if (r.bottom() >= clip.top()) b.layout()->draw(&p, r.topLeft(), {}, QRectF(clip));
    }
}

void CodeEdit::paintEvent(QPaintEvent *e) {
    {
        QPainter p(viewport());
        p.setRenderHint(QPainter::Antialiasing);
        const QTextCursor c = textCursor();
        if (!c.hasSelection() && hasFocus()) {  // current line
            const QRect r = cursorRect();
            QColor bg = theme().hover;
            bg.setAlphaF(bg.alphaF() * 0.55f);
            p.setPen(Qt::NoPen);
            p.setBrush(bg);
            p.drawRoundedRect(QRectF(-6, r.top(), viewport()->width() + 12, r.height()), 5, 5);
        }
        const auto &m = pane_->matches_;
        if (!m.isEmpty()) {
            for (QTextBlock b = firstVisibleBlock(); b.isValid(); b = b.next()) {
                const QRectF r = blockBoundingGeometry(b).translated(contentOffset());
                if (r.top() > e->rect().bottom()) break;
                const int from = b.position(), to = from + b.length();
                for (int l = 0; l < b.layout()->lineCount(); l++) {  // only what is on screen: one line of the file can have thousands of both
                    const QTextLine line = b.layout()->lineAt(l);
                    if (r.y() + line.y() > e->rect().bottom()) break;
                    if (r.y() + line.y() + line.height() < e->rect().top()) continue;
                    const int start = from + line.textStart(), stop = std::min(to, start + line.textLength());
                    auto it = std::lower_bound(m.begin(), m.end(), qMakePair(start, 0));
                    if (it != m.begin() && (it - 1)->first + (it - 1)->second > start) --it;  // goes on from the line above
                    for (; it != m.end() && it->first < stop; ++it) {
                        const bool now = it - m.begin() == pane_->current_;
                        p.setPen(Qt::NoPen);
                        p.setBrush(now ? QColor(255, 204, 0, theme().dark ? 150 : 200) : QColor(255, 204, 0, theme().dark ? 54 : 84));
                        const int a = std::max(it->first - from, line.textStart()), z = std::min(it->first + it->second - from, line.textStart() + line.textLength());
                        if (a >= z) continue;
                        const double x1 = line.cursorToX(a), x2 = line.cursorToX(z);
                        p.drawRoundedRect(QRectF(r.x() + std::min(x1, x2) - 1, r.y() + line.y() + 0.5, std::abs(x2 - x1) + 2, line.height() - 1), 3.5, 3.5);
                    }
                }
            }
        }
    }
    QPlainTextEdit::paintEvent(e);
    if (hasFocus() && caretOn_ && cursorWidth() == 0) {
        QPainter p(viewport());
        p.setRenderHint(QPainter::Antialiasing);
        p.setPen(Qt::NoPen);
        p.setBrush(theme().accent);
        const QRectF r = cursorRect();
        p.drawRoundedRect(QRectF(std::min(r.x() - 0.5, viewport()->width() - 2.0), r.y() + 1, 2, r.height() - 2), 1, 1);
    }
}

void CodeEdit::inputMethodEvent(QInputMethodEvent *e) {
    setCursorWidth(e->preeditString().isEmpty() ? 0 : 2);  // while composing Qt knows best where the caret is
    QPlainTextEdit::inputMethodEvent(e);
}

void CodeEdit::insertFromMimeData(const QMimeData *m) {
    if (!isReadOnly()) { textCursor().insertText(m->text().remove(QChar(0))); ensureCursorVisible(); }
}

void CodeEdit::eachSelectedLine(const std::function<void(QTextCursor &, const QString &)> &fn) {
    QTextCursor c = textCursor();
    const QTextDocument *d = document();
    const int first = d->findBlock(c.selectionStart()).blockNumber();
    int last = d->findBlock(c.selectionEnd()).blockNumber();
    if (last > first && d->findBlockByNumber(last).position() == c.selectionEnd()) last--;
    c.beginEditBlock();
    for (int i = first; i <= last; i++) {
        QTextCursor line(d->findBlockByNumber(i));
        fn(line, line.block().text());
    }
    c.endEditBlock();
}

void CodeEdit::indent(bool out) {
    if (!out && !textCursor().hasSelection()) {
        QTextCursor c = textCursor();
        c.insertText(unit == "\t" ? unit : QString(unit.size() - c.positionInBlock() % unit.size(), ' '));
        setTextCursor(c);
        return;
    }
    eachSelectedLine([&](QTextCursor &line, const QString &s) {
        if (!out) { if (!s.isEmpty()) line.insertText(unit); return; }
        int n = s.startsWith('\t') ? 1 : 0;
        if (!n) while (n < s.size() && n < std::max<qsizetype>(unit.size(), 1) && s[n] == ' ') n++;
        line.movePosition(QTextCursor::Right, QTextCursor::KeepAnchor, n);
        line.removeSelectedText();
    });
}

void CodeEdit::toggleComment() {
    const Language *l = pane_->highlighter->language();
    if (!l || isReadOnly()) return;
    const QString mark = l->comment, open = mark.isEmpty() ? l->kind == Language::Markdown ? "<!--" : l->open : mark, close = mark.isEmpty() ? l->kind == Language::Markdown ? "-->" : l->close : "";
    if (open.isEmpty()) return;
    bool all = true;
    int column = 1 << 20;
    eachSelectedLine([&](QTextCursor &, const QString &s) {
        const QString t = s.trimmed();
        if (t.isEmpty()) return;
        all &= t.startsWith(open);
        int i = 0;
        while (s[i].isSpace()) i++;
        column = std::min(column, i);
    });
    eachSelectedLine([&](QTextCursor &line, const QString &s) {
        if (s.trimmed().isEmpty()) return;
        const int base = line.position();
        if (!all) {
            if (!close.isEmpty()) { line.movePosition(QTextCursor::EndOfBlock); line.insertText(" " + close); }
            line.setPosition(base + column);
            line.insertText(open + " ");
            return;
        }
        if (!close.isEmpty() && s.trimmed().endsWith(close)) {
            const qsizetype at = s.lastIndexOf(close), from = at > 0 && s[at - 1] == ' ' ? at - 1 : at;
            line.setPosition(base + int(from));
            line.setPosition(base + int(at + close.size()), QTextCursor::KeepAnchor);
            line.removeSelectedText();
        }
        const QString current = line.block().text();
        const qsizetype at = current.indexOf(open);
        if (at < 0) return;
        const qsizetype n = open.size() + (current.mid(at + open.size(), 1) == " ");
        line.setPosition(base + int(at));
        line.setPosition(base + int(at + n), QTextCursor::KeepAnchor);
        line.removeSelectedText();
    });
}

// Alt+Up / Alt+Down
void CodeEdit::moveLines(int by) {
    if (isReadOnly()) return;
    QTextCursor c = textCursor();
    QTextDocument *d = document();
    const QTextBlock a = d->findBlock(c.selectionStart());
    QTextBlock b = d->findBlock(c.selectionEnd());
    if (b != a && b.position() == c.selectionEnd()) b = b.previous();
    const QTextBlock other = by < 0 ? a.previous() : b.next();
    if (!other.isValid()) return;
    const int anchor = c.anchor(), pos = c.position(), shift = by < 0 ? -other.length() : other.length();
    const QString text = other.text();
    const int start = a.position(), end = b.position() + b.length() - 1;
    c.beginEditBlock();
    if (by < 0) {
        c.setPosition(end); c.insertText("\n" + text);
        c.setPosition(other.position()); c.setPosition(start, QTextCursor::KeepAnchor); c.removeSelectedText();
    } else {
        c.setPosition(end); c.setPosition(end + 1 + int(text.size()), QTextCursor::KeepAnchor); c.removeSelectedText();
        c.setPosition(start); c.insertText(text + "\n");
    }
    c.endEditBlock();
    c.setPosition(anchor + shift);
    c.setPosition(pos + shift, QTextCursor::KeepAnchor);
    setTextCursor(c);
}

void CodeEdit::keyPressEvent(QKeyEvent *e) {
    const bool plain = !(e->modifiers() & ~(Qt::ShiftModifier | Qt::KeypadModifier));
    QTextCursor c = textCursor();
    if ((e->key() == Qt::Key_PageUp || e->key() == Qt::Key_PageDown) && plain) {
        const int lines = std::max(1, int((pane_->height() - pane_->top - pane_->bottom) / lineHeight()) - 1);
        c.movePosition(e->key() == Qt::Key_PageUp ? QTextCursor::Up : QTextCursor::Down, e->modifiers() & Qt::ShiftModifier ? QTextCursor::KeepAnchor : QTextCursor::MoveAnchor, lines);
        pane_->scrollBy(lines * lineHeight() * (e->key() == Qt::Key_PageUp ? -1 : 1), false);
        setTextCursor(c);
        return;
    }
    if (e->key() == Qt::Key_Home && plain) {  // first to the text, then to the margin
        const QString s = c.block().text();
        int i = 0;
        while (i < s.size() && s[i].isSpace()) i++;
        const QTextLine line = c.block().layout()->lineForTextPosition(c.positionInBlock());
        if (!line.isValid() || line.textStart() == 0) {
            c.setPosition(c.block().position() + (c.positionInBlock() == i ? 0 : i), e->modifiers() & Qt::ShiftModifier ? QTextCursor::KeepAnchor : QTextCursor::MoveAnchor);
            setTextCursor(c);
            return;
        }
    }
    if (!isReadOnly()) {
        if (e->key() == Qt::Key_Backtab || (e->key() == Qt::Key_Tab && e->modifiers() == Qt::ShiftModifier)) return indent(true);
        if (e->key() == Qt::Key_Tab && plain) return indent(false);
        if ((e->key() == Qt::Key_Return || e->key() == Qt::Key_Enter) && plain) {
            const QString s = c.block().text(), left = s.left(document()->findBlock(c.selectionStart()) == c.block() ? c.selectionStart() - c.block().position() : c.positionInBlock());
            QString add;
            for (QChar q : left) { if (q != ' ' && q != '\t') break; add += q; }
            const QString t = left.trimmed();
            const QString lang = pane_->highlighter->language() ? pane_->highlighter->language()->name : QString();
            const QChar last = t.isEmpty() ? QChar() : t.back();
            const bool opens = last == '{' || last == '[' || last == '(' || (last == ':' && (lang == "Python" || lang == "YAML"));
            const QString right = s.mid(c.positionInBlock()).trimmed();
            c.beginEditBlock();
            c.insertText("\n" + add + (opens ? unit : ""));
            if (opens && last != ':' && !right.isEmpty() && QString("}])").contains(right[0])) {  // {|} becomes three lines
                const int at = c.position();
                c.insertText("\n" + add);
                c.setPosition(at);
            }
            c.endEditBlock();
            setTextCursor(c);
            return;
        }
        if (e->key() == Qt::Key_Backspace && e->modifiers() == Qt::NoModifier && !c.hasSelection() && unit != "\t") {  // one indent step
            const QString left = c.block().text().left(c.positionInBlock());
            if (!left.isEmpty() && left.trimmed().isEmpty() && !left.contains('\t')) {
                c.movePosition(QTextCursor::Left, QTextCursor::KeepAnchor, int((left.size() - 1) % unit.size()) + 1);
                c.removeSelectedText();
                return;
            }
        }
    }
    QPlainTextEdit::keyPressEvent(e);
}

void CodeEdit::wheelEvent(QWheelEvent *e) { pane_->wheel(e); }

void CodeEdit::contextMenuEvent(QContextMenuEvent *e) {
    const bool sel = textCursor().hasSelection(), rw = !isReadOnly();
    contextMenu(this, e->globalPos(), {
        {i18n("Undo"), "Ctrl+Z", [this] { undo(); }, rw && document()->isUndoAvailable()},
        {i18n("Redo"), "Ctrl+Shift+Z", [this] { redo(); }, rw && document()->isRedoAvailable()},
        {},
        {i18n("Cut"), "Ctrl+X", [this] { cut(); }, sel && rw},
        {i18n("Copy"), "Ctrl+C", [this] { copy(); }, sel},
        {i18n("Paste"), "Ctrl+V", [this] { paste(); }, rw && canPaste()},
        {},
        {i18n("Select All"), "Ctrl+A", [this] { selectAll(); }, true},
    });
}

// ---- Pane -------------------------------------------------------------------------------------------------------

Pane::Pane(Window *window, const FileData &f) : QWidget(window), win_(window) {
    edit = new CodeEdit(this);
    highlighter = new Highlighter(nullptr);
    highlighter->setParent(this);
    scroller_ = new Scroller(this, window);
    window->add(this);
    load(f);
    connect(edit->verticalScrollBar(), &QScrollBar::valueChanged, this, [this] {
        if (placing_) return;  // Qt scrolled on its own: follow it
        pos_.set(top + edit->verticalScrollBar()->value() * edit->lineHeight() - edit->y());
        place();
    });
    connect(edit, &QPlainTextEdit::cursorPositionChanged, this, [this] { reveal(); });
    connect(edit->document()->documentLayout(), &QAbstractTextDocumentLayout::documentSizeChanged, this, [this] { place(); });
}
Pane::~Pane() { win_->remove(this); win_->remove(scroller_); }

QString Pane::name() const { return file.path.isEmpty() ? i18n("Untitled") : QFileInfo(file.path).fileName(); }

// toPlainText() would turn no-break spaces into normal ones
QString Pane::plainText() const { return edit->document()->toRawText().replace(QChar(0x2029), '\n'); }

void Pane::load(const FileData &f, bool undoable) {
    const int line = edit->textCursor().blockNumber(), column = edit->textCursor().positionInBlock();
    const double at = pos_.x;
    file = f;
    file.text.clear();
    highlighter->setDocument(nullptr);
    if (undoable) {
        QTextCursor all(edit->document());
        all.select(QTextCursor::Document);
        all.insertText(f.text);
    } else {
        edit->setPlainText(f.text);
    }
    edit->setReadOnly(!f.readOnly.isEmpty());
    edit->document()->setModified(false);
    // the file's own indentation
    static const QRegularExpression first("^(\t| {2,8})\\S", QRegularExpression::MultilineOption);
    const QString step = first.match(QStringView(f.text).left(20000).toString()).captured(1);
    edit->unit = step.isEmpty() || step.size() % 2 ? (step == "\t" ? "\t" : "    ") : step.left(4);
    refreshLanguage();
    const QTextBlock b = edit->document()->findBlockByNumber(std::min(line, edit->blockCount() - 1));
    QTextCursor c(b);
    c.setPosition(b.position() + std::min(column, b.length() - 1));
    edit->setTextCursor(c);
    scrollTo(at, false);
}

void Pane::refreshLanguage() {
    const Language *l = languageFor(QFileInfo(file.path).fileName(), edit->document()->firstBlock().text());
    const bool small = edit->document()->characterCount() <= HighlightLimit;
    highlighter->setLanguage(l);
    if (!small || l->kind == Language::Plain) { highlighter->setDocument(nullptr); return; }
    if (highlighter->document() != edit->document()) highlighter->setDocument(edit->document());
    highlighter->rehighlight();
}

void Pane::applyLook(int size, bool mono, bool wrap, bool numbers) {
    QFont f = uiFont(size);
    if (mono) {
        f.setFamilies({"SF Mono", "JetBrains Mono", "monospace"});
        f.setFeature("calt", 0);
        f.setStyleHint(QFont::Monospace);
    }
    edit->setFont(f);
    edit->setTabStopDistance(QFontMetricsF(f).horizontalAdvance(' ') * 4);
    edit->setLineWrapMode(wrap ? QPlainTextEdit::WidgetWidth : QPlainTextEdit::NoWrap);
    edit->numbers = numbers;
    QPalette p;
    QColor sel = theme().accent;
    sel.setAlphaF(theme().dark ? 0.42 : 0.26);
    p.setColor(QPalette::Text, theme().text);
    p.setColor(QPalette::Base, Qt::transparent);
    p.setColor(QPalette::Window, Qt::transparent);
    p.setColor(QPalette::Highlight, sel);
    p.setColor(QPalette::HighlightedText, theme().text);
    edit->setPalette(p);
    edit->layoutGutter();
    resizeEvent(nullptr);
    reveal();
}

void Pane::resizeEvent(QResizeEvent *) {
    placing_ = true;
    edit->resize(width(), height() + int(std::ceil(edit->lineHeight())) + bottom);
    placing_ = false;
    scroller_->setGeometry(width() - 14, top, 14, std::max(0, height() - top - bottom));
    scrollTo(pos_.to, false);
}

double Pane::maxPosition() const {
    const auto *bar = edit->verticalScrollBar();
    const int lines = std::max(edit->document()->lineCount(), bar->maximum() + 1);
    return std::max(0.0, top + lines * edit->lineHeight() + bottom + 8 - height());
}

// Splits the position into whole lines for Qt and the rest for the widget's place.
void Pane::place() {
    if (placing_) return;
    placing_ = true;
    auto *bar = edit->verticalScrollBar();
    const double h = edit->lineHeight();
    const int line = std::clamp(int(std::floor((pos_.x - top) / h)), 0, bar->maximum());
    bar->setValue(line);
    edit->move(0, qRound(top - pos_.x + line * h));
    placing_ = false;
    scroller_->update();
    if (scrolled) scrolled();
}

void Pane::setTop(int y) {
    const int by = y - top;
    if (!by) return;
    const double at = pos_.to;
    top = y;
    scroller_->setGeometry(width() - 14, top, 14, std::max(0, height() - top - bottom));
    scrollTo(at > 0 ? at + by : 0, false);
    place();
}

void Pane::scrollTo(double y, bool smooth) {
    y = std::clamp(y, 0.0, maxPosition());
    speed_ = 0;
    if (smooth && !theme().reduceMotion) { pos_.to = y; win_->animate(); }
    else { pos_.set(y); place(); }
    scroller_->wake();
}
void Pane::scrollBy(double dy, bool smooth) { scrollTo((smooth ? pos_.to : pos_.x) + dy, smooth); }

bool Pane::tick(double dt) {
    if (pos_.x == pos_.to && speed_ == 0) return false;
    bool more;
    if (speed_ != 0) {
        const double want = pos_.x + speed_ * dt;
        pos_.set(std::clamp(want, 0.0, maxPosition()));
        speed_ *= std::exp(-dt * 3.6);
        if (std::abs(speed_) < 8 || pos_.x != want) speed_ = 0;
        more = speed_ != 0;
    } else {
        more = pos_.step(dt, 0.17, 0.3);
    }
    place();
    scroller_->wake();
    return more;
}

void Pane::wheel(QWheelEvent *e) {
    e->accept();
    if (e->modifiers() & Qt::ControlModifier) { if (zoomWheel) zoomWheel(e); return; }
    QPointF d = e->angleDelta();
    if (e->modifiers() & Qt::ShiftModifier && d.x() == 0) d = {d.y(), 0};
    auto *h = edit->horizontalScrollBar();
    if (!e->pixelDelta().isNull() || e->phase() != Qt::NoScrollPhase) {  // touchpad: follows the fingers, then glides
        const double dy = -e->pixelDelta().y();
        h->setValue(h->value() - e->pixelDelta().x());
        if (e->phase() == Qt::ScrollEnd) {
            if (swipe_.isValid() && swipe_.elapsed() < 50 && std::abs(speed_) > 60 && !theme().reduceMotion) win_->animate(); else speed_ = 0;
            return;
        }
        const double dt = swipe_.isValid() ? std::clamp(swipe_.nsecsElapsed() / 1e9, 0.002, 0.1) : 0.1, before = speed_;
        swipe_.start();
        pos_.set(std::clamp(pos_.x + dy, 0.0, maxPosition()));
        speed_ = 0;
        place();
        scroller_->wake();
        speed_ = before * 0.6 + dy / dt * 0.4;
        return;
    }
    if (d.x() != 0) h->setValue(h->value() - int(d.x() / 2));
    if (d.y() != 0) scrollBy(-d.y() / 120.0 * 3 * edit->lineHeight(), true);
}

// Keeps the caret between the bars.
void Pane::reveal(bool center) {
    const QRect r = edit->cursorRect().translated(0, edit->y());
    const int lo = top + 4, hi = height() - bottom - 6;
    if (hi <= lo) return;
    if (center) scrollBy(r.center().y() - (lo + hi) / 2.0, false);
    else if (r.top() < lo) scrollBy(r.top() - lo, false);
    else if (r.bottom() > hi) scrollBy(r.bottom() - hi, false);
}

void Pane::setMatches(const QList<QPair<int, int>> &m, int current) {
    matches_ = m;
    current_ = current;
    edit->viewport()->update();
}
