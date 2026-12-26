// The text area: QPlainTextEdit for editing, plus pixel-precise scrolling, line numbers, own caret and match marks.
#pragma once
#include "document.h"
#include "highlighter.h"
#include "ui.h"

class Pane;

class CodeEdit : public QPlainTextEdit {
public:
    explicit CodeEdit(Pane *pane);
    void paintText(QPainter &p, const QRect &clip);  // without selection and caret, for the glass above it
    int gutterWidth() const;
    void layoutGutter();
    void wake();  // caret visible again
    double lineHeight() const;
    void indent(bool out);
    void toggleComment();
    void moveLines(int by);

    bool numbers = true;
    QString unit = "    ";  // one indent step

protected:
    void paintEvent(QPaintEvent *e) override;
    void keyPressEvent(QKeyEvent *e) override;
    void wheelEvent(QWheelEvent *e) override;
    void resizeEvent(QResizeEvent *e) override;
    void contextMenuEvent(QContextMenuEvent *e) override;
    void inputMethodEvent(QInputMethodEvent *e) override;
    void insertFromMimeData(const QMimeData *m) override;
    bool canInsertFromMimeData(const QMimeData *m) const override { return m->hasText() && !m->hasUrls(); }
    void focusInEvent(QFocusEvent *e) override { QPlainTextEdit::focusInEvent(e); wake(); }
    void focusOutEvent(QFocusEvent *e) override { QPlainTextEdit::focusOutEvent(e); viewport()->update(); }

private:
    friend class Pane;
    void paintGutter(QPaintEvent *e);
    void eachSelectedLine(const std::function<void(QTextCursor &, const QString &)> &fn);
    Pane *pane_;
    QWidget *gutter_;
    QTimer blink_;
    bool caretOn_ = true;
};

// One open document. The editor is moved inside this clipping widget, which gives scrolling by pixels.
class Pane : public QWidget, public ui::Animated {
public:
    Pane(ui::Window *window, const FileData &file);
    ~Pane() override;

    QString name() const;
    bool modified() const { return edit->document()->isModified(); }
    QString plainText() const;
    void load(const FileData &file, bool undoable = false);  // replaces the text, keeps the place
    void applyLook(int fontSize, bool mono, bool wrap, bool numbers);
    void refreshLanguage();

    void setTop(int y);  // text further down stays where it is
    void scrollBy(double dy, bool smooth);
    void scrollTo(double y, bool smooth);
    void reveal(bool center = false);
    double position() const { return pos_.x; }
    double maxPosition() const;
    bool tick(double dt) override;
    void setMatches(const QList<QPair<int, int>> &m, int current);

    CodeEdit *edit;
    Highlighter *highlighter;
    FileData file;
    std::function<void(QWheelEvent *)> zoomWheel;
    std::function<void()> scrolled;
    qint64 seenStamp = 0;  // the outside change the user was already told about
    int top = TopPad, bottom = 6;  // room above the first line (more while the search is open) and below the last one
    static constexpr int TopPad = 12;
    static constexpr int HighlightLimit = 2 << 20;

protected:
    void resizeEvent(QResizeEvent *) override;

private:
    friend class CodeEdit;
    friend class Scroller;
    void place();
    void wheel(QWheelEvent *e);
    ui::Window *win_;
    ui::Spring pos_;
    double speed_ = 0;  // momentum after a touchpad swipe
    QElapsedTimer swipe_;
    bool placing_ = false;
    QList<QPair<int, int>> matches_;
    int current_ = -1;
    class Scroller *scroller_;
};
