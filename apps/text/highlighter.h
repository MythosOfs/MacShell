// Syntax colours for the languages mac-text knows; one line tokenizer, configured per language.
#pragma once
#include <QtGui>

struct Language {
    QString name;
    QStringList files;     // extensions and whole file names
    QStringList programs;  // from the #! line
    QString comment, open, close;
    QString quotes;
    QSet<QString> words;
    enum Kind { Code, Json, Config, Yaml, Markdown, Diff, Markup, Plain } kind = Code;
};
const Language *languageFor(const QString &fileName, const QString &firstLine);

class Highlighter : public QSyntaxHighlighter {
public:
    explicit Highlighter(QTextDocument *doc) : QSyntaxHighlighter(doc) {}
    void setLanguage(const Language *l) { lang_ = l; }
    const Language *language() const { return lang_; }
    static void setDark(bool dark);

protected:
    void highlightBlock(const QString &text) override;

private:
    int code(const Language &l, const QString &s, int state);
    void config(const Language &l, const QString &s);
    void markdown(const QString &s);
    void put(qsizetype from, qsizetype to, int kind);
    const Language *lang_ = nullptr;
};
