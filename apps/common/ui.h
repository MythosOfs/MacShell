// Shared look of mac-preview and mac-text: theme, translations, icons, springs, glass and the frameless window.
#pragma once
#include <QtWidgets>
#include <functional>

namespace ui {

struct Theme {
    bool dark = true, reduceMotion = false, reduceTransparency = false, contrast = false;
    QColor accent, text, text2, text3, window, glass, rim, hairline, hover, danger;
    QString font, language;
};
const Theme &theme();
QString i18n(const char *english);
QFont uiFont(double px, bool semibold = false);  // interface font, tabular digits
QString number(qint64 n);                      // with the locale's thousands separator

enum class Icon { None, Left, Right, Up, Down, Minus, Plus, Close, RotateLeft, RotateRight, Mirror, Copy, Info, Search, Wrap, Lines, Document, Play, Pause, Picture, Trash, Fit };
void drawIcon(QPainter &p, Icon icon, QPointF center, QColor color, double size = 16);

// Critically damped spring: never overshoots, can be retargeted at any time without a jump.
struct Spring {
    double x = 0, to = 0, v = 0;
    void set(double value) { x = to = value; v = 0; }
    bool step(double dt, double response = 0.22, double eps = 0.002);  // true while it moves
};

QImage blurred(QImage image, int radius);

class Window;
// A widget that moves with the frame clock of its window; tick() returns true while there is more to do.
struct Animated {
    virtual ~Animated() = default;
    virtual bool tick(double dt) = 0;
};

// Floating glass: blurs what the window paints below it. Children share its opacity.
class Glass : public QWidget, public Animated {
public:
    static constexpr int Shadow = 14;  // room around the visible shape
    explicit Glass(Window *window, double radius);
    void setBody(QRect r) { setGeometry(r.adjusted(-Shadow, -Shadow, Shadow, Shadow)); }
    QRect body() const { return geometry().adjusted(Shadow, Shadow, -Shadow, -Shadow); }
    void reveal(bool on, bool animated = true);
    bool revealed() const { return shown_.to > 0.5; }
    double opacity() const { return shown_.x; }
    bool tick(double dt) override;
    QPointF origin{0.5, 0};  // the point (0..1) it grows from

protected:
    void paintEvent(QPaintEvent *) override;
    void mousePressEvent(QMouseEvent *e) override { e->accept(); }
    void mouseDoubleClickEvent(QMouseEvent *e) override { e->accept(); }
    virtual void paintBody(QPainter &, QRectF) {}
    Window *win_;
    double radius_;
    Spring shown_;
};

class Button : public QAbstractButton, public Animated {
public:
    Button(QWidget *parent, Window *window, Icon icon, const QString &name, std::function<void()> action);
    Button(QWidget *parent, Window *window, const QString &label, const QString &name, std::function<void()> action);
    void setIconKind(Icon icon) { icon_ = icon; update(); }
    void setOn(bool on) { on_ = on; update(); }
    void setPrimary(bool on) { primary_ = on; update(); }
    void setDanger(bool on) { danger_ = on; update(); }
    void setFilled(bool on) { filled_ = on; update(); }
    void setName(const QString &name);
    QSize sizeHint() const override;
    bool tick(double dt) override;

protected:
    void paintEvent(QPaintEvent *) override;
    bool event(QEvent *e) override;

private:
    Window *win_;
    Icon icon_ = Icon::None;
    bool on_ = false, primary_ = false, danger_ = false, filled_ = false;
    Spring hover_, press_;
};

class Window : public QWidget, public Animated {
public:
    static constexpr int TitleHeight = 52;
    explicit Window(const QString &appId);
    ~Window() override;
    void animate();
    void add(Animated *a) { animated_ << a; }
    void remove(Animated *a) { animated_.removeAll(a); }
    void toggleFullscreen();
    void minimize();
    bool filled() const { return isFullScreen() || isMaximized(); }
    double corner() const { return filled() ? 0 : 18; }
    void toast(const QString &text, const QString &action = {}, std::function<void()> act = {});
    void hideToast();
    void showTip(QWidget *of, const QString &text);
    void hideTip();
    // What is below `r` (window coordinates), drawn into an image that is `scale` times smaller.
    virtual void paintBackdrop(QPainter &, QRect) {}
    QImage backdrop(QRect r, double scale);
    void paintStrip(QPainter &p, QRect r);
    virtual void themeChanged() {}
    bool tick(double) override { return false; }

protected:
    void placeLights(bool visible);
    void paintBase(QPainter &p);
    void paintRim(QPainter &p);
    bool eventFilter(QObject *o, QEvent *e) override;
    void resizeEvent(QResizeEvent *) override;
    void showEvent(QShowEvent *) override;
    void mousePressEvent(QMouseEvent *) override;
    void mouseDoubleClickEvent(QMouseEvent *) override;
    int toastBottom = 24;

private:
    Qt::Edges edgesAt(QPointF global) const;
    QList<Animated *> animated_;
    QElapsedTimer clock_;
    bool running_ = false, edgeCursor_ = false;
    class Lights *lights_;
    class Toast *toast_ = nullptr;
    class Tip *tip_ = nullptr;
    QTimer tipTimer_;
};

// Modal question on glass; the callback gets the index of the chosen button, or -1 for Esc.
void ask(Window *window, const QString &title, const QString &text, const QStringList &buttons, std::function<void(int)> done);
struct MenuItem { QString text, keys; std::function<void()> act; bool enabled = true; };  // an empty text is a separator
void contextMenu(QWidget *parent, QPoint global, const QList<MenuItem> &items);
// The desktop's own file dialog (zenity, like the rest of MacShell). Calls back with an empty list on cancel.
void pickFiles(Window *window, bool save, const QString &title, const QString &start, std::function<void(QStringList)> done);

// QApplication without foreign styles and platform themes; also loads the theme and the font.
void prepare();
void setup(QApplication &app);
// Shared handling of -h/--help/--; returns the remaining arguments or exits.
QStringList arguments(int argc, char **argv, const char *usage);

}  // namespace ui
