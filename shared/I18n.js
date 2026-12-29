.pragma library
.import "lang/ru.js" as Ru
.import "lang/es.js" as Es
.import "lang/de.js" as De

// Interface translations. I18n.tr("English text") returns the text in the chosen language, or the English text
// itself when there is no translation. The language is Qt.uiLanguage (System Settings → General → Language,
// set by MacBar), or the system locale (LANG, e.g. ru_RU.UTF-8) when that is empty. Bindings that call tr()
// read Qt.uiLanguage, so they update when the language changes.
// To add a language: copy lang/ru.js to lang/<code>.js, translate the values, and add it to `dicts` below.

var dicts = { ru: Ru.strings, es: Es.strings, de: De.strings };

var codeTag = null, codeValue = "en";     // the last tag and its language: code() runs for every tr()

function code() {
    // Qt.uiLanguage can carry a region ("es_ES") or upper-case tag; the dictionaries are keyed by language only.
    var l = Qt.uiLanguage !== "" ? Qt.uiLanguage : String(Qt.locale().name || "en");
    if (l !== codeTag) {
        codeTag = l;
        codeValue = String(l || "en").split(/[_-]/)[0].toLowerCase();
    }
    return codeValue;
}

function tr(text) {
    if (typeof text !== "string")
        return text;
    var c = code(), d = Object.prototype.hasOwnProperty.call(dicts, c) ? dicts[c] : null;
    if (!d || !Object.prototype.hasOwnProperty.call(d, text))
        return text;
    var t = d[text];
    return typeof t === "string" && t !== "" ? t : text;
}

// The locale for day and month names: the chosen language, or the system locale.
function locale() {
    return Qt.uiLanguage !== "" ? Qt.locale(Qt.uiLanguage) : Qt.locale();
}
