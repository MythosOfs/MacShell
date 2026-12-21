.pragma library
.import "shared/I18n.js" as Base

// shared/lang/de.js has no entries for MacText's strings, so the German ones live here; English is the source text.
var de = {
    "“%1” has unsaved changes.": "„%1“ hat ungespeicherte Änderungen.",
    "Cancel": "Abbrechen",
    "Replace All": "Alle ersetzen",
    "Save a Copy": "Als Kopie speichern",
    "Save changes?": "Änderungen speichern?",
    "Edited": "Bearbeitet",
    "Keep": "Behalten",
    "Binary file – can't be shown as text.": "Binärdatei – nicht als Text darstellbar.",
    "File changed on disk": "Datei hat sich geändert",
    "File is larger than 200 MiB.": "Datei ist größer als 200 MiB.",
    "Can't open file": "Datei kann nicht geöffnet werden",
    "Couldn't read the file.": "Datei konnte nicht gelesen werden.",
    "Couldn't open the file.": "Datei konnte nicht geöffnet werden.",
    "Open File": "Datei öffnen",
    "Replace with": "Ersetzen durch",
    "Replace": "Ersetzen",
    "Large file – opened read-only": "Große Datei – schreibgeschützt geöffnet",
    "Reload": "Neu laden",
    "Don't Save": "Nicht speichern",
    "Close": "Schließen",
    "Read-only – no write permission": "Schreibgeschützt – keine Schreibrechte",
    "Read-only": "Schreibgeschützt",
    "Saving failed.": "Speichern fehlgeschlagen.",
    "Saving failed:": "Speichern fehlgeschlagen:",
    "Save As": "Speichern unter",
    "Save": "Speichern",
    "Find (Ctrl+F)": "Suchen (Ctrl+F)",
    "Find": "Suchen",
    "Edit Anyway": "Trotzdem bearbeiten",
    "Untitled": "Unbenannt",
    "Invalid": "Ungültig",
    "Preview": "Vorschau",
    "characters": "Zeichen",
    "Line Numbers": "Zeilennummern",
    "Wrap Lines (Alt+Z)": "Zeilenumbruch (Alt+Z)",
    "Ln": "Z",
    "Col": "Sp"
};

function tr(text) {
    var t = Base.tr(text);
    if (t !== text || Base.code() !== "de") return t;
    return de[text] !== undefined ? de[text] : text;
}
