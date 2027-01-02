.pragma library

// Deterministic <1 ms fast-path parser for unambiguous Shell AI desktop commands.
// Conservative by design: returns { tool, args } only on exact, unmistakable single commands;
// anything ambiguous, multi-clause, or question-like returns null so it goes to the LLM.

var QUESTION_HEAD = /^(?:was|wie|warum|wieso|weshalb|wann|wer|wo|wohin|woher|welch\w*|what|how|why|when|who|where|which|erkl[äa]r\w*|explain|tell\s+me|sag\s+mir|ist|sind|kann|kannst|k[öo]nntest|darf|gibt\s+es|is|are|can|could|does|do\s+you|should)\b/i;
var MULTI_CLAUSE = /(?:;\s*\S|\s+(?:dann|then|oder|or|aber|but)\s+)/i;
// Hoisted module-scope regexes: avoid re-compiling on every parse call.
var SLOT_ARTICLES = /^(?:the|my|a|an|den|das|die|dem|ein|eine|einen|einem|einer|meinen|meine|mein)\s+/i;
var SLOT_BAD_START = /^(?:on|about|of|at|to|for|with|in|von|\u00fcber|nach|auf|an|mit|f\u00fcr|und|or)\b/i;
var QUESTION_WORDS = /\b(?:was|wie|warum|wieso|weshalb|wann|wer|wo|wohin|woher|welch\w*|ob|what|how|why|when|who|where|which)\b/i;
var BLOCKED_APP = /^(?:it|this|that|them|these|those|something|anything|everything|nothing|me|mich|dich|uns|etwas|irgendwas|alles|nichts|ein|eine|einen|einem|einer|irgendein\w*|das|den|die|der|dem|the|my|a|an|neu|new)$/i;
var BLOCKED_WORD = /\b(?:licht|light|ton|sound|musik|music|radio|tv|fernseher|computer|rechner|bildschirm|screen|fenster|window|door|t\u00fcr|book|buch|box|kiste|link|url|website|mail|brief|menu|men\u00fc|download|downloads|screensaver|passwort|password|abo|email|e-mail|nachricht|message|anruf|call|wetter|weather|uhrzeit|zeit|datum|date|fehler|error|erkl\u00e4rung|erklaerung|lampe|lamp|source|pizzeria|restaurant|frage|question|diskussion|discussion|geschichte|story|conversation|recherche|suche|search|reminder|reminders|erinnerung|erinnerungen|installier\w*)\b/i;
var FILLER_TOKEN = /^(?:bitte|please|mal|kurz|eben|gerne|gern)$/i;
var FILLER_HINT = /\b(?:bitte|please|mal|kurz|eben|gerne|gern)\b/i;
var TIMER_HINT = /timer/i;
var FOLDER_HINT = /downloads?|dokumente?|dokumenten?|documents?|bilder|fotos?|pictures?|photos?|desktop|schreibtisch|musik|music|videos?|home|benutzerordner|ordner|folder/i;
var FOLDER_CONTEXT = /\b(?:mein\w*|ordner|folder)\b/i;
var BILDER_FOLDER_RE = /^(?:öffne|oeffne|open|zeig(?:e)?\s+mir|mach(?:e)?)\s+(?:mal\s+)?(?:(?:meinen|meine|meinem|mein|meiner|den|das|die|my|the)\s+)?bilder(?:\s*ordner|\s*folder)?(?:\s+auf)?$/i;
var TRASH_RE = /^(?:\u00f6ffne|oeffne|open|zeig(?:e)?\s+mir|mach(?:e)?)\s+(?:mal\s+)?(?:(?:meinen|meine|meinem|mein|meiner|den|das|die|my|the)\s+)?(?:papierkorb|m\u00fclleimer|muell(?:eimer)?|trash)(?:\s+auf)?$/i;
var SLOT_BLOCKED_WORDS = /\b(?:bitte|please|mal|kurz|eben|gerne|gern|nicht\s+st\u00f6ren|dnd|dunkelmodus|hellmodus|dark\s*mode|light\s*mode|bluetooth|wlan|wi-?fi|lautst\u00e4rke|helligkeit|timer|pause|ordner|folder)\b/i;
var OPEN_FOLDER_RE = /^(?:(?:\u00f6ffne|oeffne|open|zeig(?:e)?\s+mir|mach(?:e)?\s+(?:mir\s+)?))?\s*(?:(?:meinen|meine|meinem|mein|meiner|den|das|die|my|the)\s+)?(downloads?|dokumente?|dokumenten?|documents?|bilder|fotos?|pictures?|photos?|desktop|schreibtisch|musik|music|videos?|home|benutzerordner)(?:\s*ordner|\s*folder)?(?:\s+auf)?$/i;
var FOLDER_CANON = ({ downloads: "downloads", download: "downloads", dokumente: "documents", dokumenten: "documents", dokument: "documents", documents: "documents", document: "documents", bilder: "pictures", fotos: "pictures", foto: "pictures", pictures: "pictures", picture: "pictures", photos: "pictures", photo: "pictures", desktop: "desktop", schreibtisch: "desktop", musik: "music", music: "music", videos: "videos", video: "videos", home: "home", benutzerordner: "home" });
var VOLUME_LEISE_RE = /^(?:sei\s+(?:mal\s+)?)?(?:leise|ruhig)(?:\s+sein)?$/i;
var TIMER_MACH_RE = /^(?:mach(?:e)?|stell(?:e)?|setz(?:e)?|start(?:e)?|set)\s+(?:mir\s+)?(?:nen\s+|einen\s+|eine\s+|einem?\s+|a\s+)?(.+?)\s+timer(?:\s+(.*))?$/i;
var NATURAL_FILE_PREFIX = /^(?:file|find)\s+/i;
var NATURAL_URL_START = /^(?:https?:\/\/|www\.)/i;
var NATURAL_SYMBOLS_ONLY = /^[=\-+*/().\d\s,:]+$/;
var NATURAL_LETTER = /[A-Za-z\u00c4\u00d6\u00dc\u00e4\u00f6\u00fc\u00df]/;
// Module-scope regexes: every hot-path pattern is compiled once per QML engine, not per parse.
// None of these carry /g or /y, so no shared lastIndex state can leak between calls.
var WS_SPLIT = /\s+/;
var SLOT_QUOTE_LEAD = /^["'\u201e\u201c]+/;
var SLOT_QUOTE_TRAIL = /["'\u201c\u201d]+$/;
var APPEARANCE_OFF_RE = /^(?:deaktiviere|disable|turn\s+off)\s+(?:den\s+|das\s+|the\s+)?(dark\s*mode|dunkelmodus|light\s*mode|hellmodus)$/i;
var APPEARANCE_RE = /^(?:(?:aktiviere|schalte|wechsle\s+(?:zu|in)|wechsel\s+(?:zu|in)|mach(?:e)?|setz(?:e)?|enable|switch\s+to|turn\s+on|set)\s+)?(?:den\s+|das\s+|the\s+)?(dark\s*mode|dunkelmodus|dunkle[rsn]?\s+(?:modus|design|theme)|light\s*mode|hellmodus|helle[rsn]?\s+(?:modus|design|theme))(?:\s+(an|ein|aktivieren|einschalten|on|aus|deaktivieren|ausschalten|off))?$/i;
var APP_WORD_SUFFIX = /(?:\s*-\s*|\s+)(?:fenster|window|app|anwendung|application)$/i;
var BRIGHTNESS_ABS_RE = /^(?:(?:stell(?:e)?|setz(?:e)?|mach(?:e)?|set)\s+)?(?:die\s+|the\s+)?(?:bildschirm-?|screen\s+)?(?:helligkeit|brightness)\s+(?:auf\s+|to\s+)?(-?\d{1,3})\s*(?:%|prozent|percent)?(?:\s+(?:stellen|setzen))?$/i;
var BRIGHTNESS_DOWN_RE = /^(?:(?:(?:mach(?:e)?|schalte?|stell(?:e)?|dreh(?:e)?)\s+)?(?:den\s+bildschirm\s+|das\s+display\s+|die\s+helligkeit\s+|es\s+)?(?:etwas\s+|ein\s+bisschen\s+)?dunkler(?:\s+machen)?|(?:(?:mach(?:e)?|schalte?|stell(?:e)?|dreh(?:e)?)\s+(?:die\s+|den\s+)?)?(?:bildschirm-?|screen\s+)?(?:helligkeit|brightness)\s+(?:runter|niedriger|dunkler|down|-)|(?:turn\s+)?brightness\s+down|dimmer)$/i;
var BRIGHTNESS_UP_RE = /^(?:(?:(?:mach(?:e)?|schalte?|stell(?:e)?|dreh(?:e)?)\s+)?(?:den\s+bildschirm\s+|das\s+display\s+|die\s+helligkeit\s+|es\s+)?(?:etwas\s+|ein\s+bisschen\s+)?heller(?:\s+machen)?|(?:(?:mach(?:e)?|schalte?|stell(?:e)?|dreh(?:e)?)\s+(?:die\s+|den\s+)?)?(?:bildschirm-?|screen\s+)?(?:helligkeit|brightness)\s+(?:höher|rauf|hoch|heller|up|\+)|(?:turn\s+)?brightness\s+up|brighter)$/i;
var BT_PREFIX_RE = /^(?:(?:schalte|stell(?:e)?|mach(?:e)?|turn)\s+)?(?:das\s+|the\s+)?(?:bluetooth|bt)\s+(an|ein|einschalten|aktivieren|on|aus|ausschalten|deaktivieren|off)$/i;
var BT_VERB_RE = /^(aktiviere|einschalten|enable|turn\s+on|deaktiviere|ausschalten|disable|turn\s+off)\s+(?:das\s+|the\s+)?(?:bluetooth|bt)$/i;
var CLAUSE_BREAK = /(?:,|\s+(?:und|and)\s+)/i;
var DND_PREFIX_RE = /^(?:(?:schalte|stell(?:e)?|mach(?:e)?|turn)\s+)?(?:dnd|do\s+not\s+disturb|nicht\s+stören)\s+(an|ein|einschalten|aktivieren|on|aus|ausschalten|deaktivieren|off)$/i;
var DND_VERB_RE = /^(aktiviere|einschalten|enable|turn\s+on|deaktiviere|ausschalten|disable|turn\s+off)\s+(?:dnd|do\s+not\s+disturb|nicht\s+stören)$/i;
var DUR_CHUNK_RE = /^(\d+(?:[.,]\d+)?)\s*(h|hr|hrs|std\.?|stunde|stunden|hour|hours|m|min\.?|mins|minute|minuten|minutes|s|sec\.?|secs|sek\.?|sekunde|sekunden|second|seconds)(?=$|\s)(?:\s+(?:und|and)\s+(?=\d))?/i;
var FOCUS_RE_1 = /^fokussiere\s+(?:mal\s+)?(?:(?:den|das|die)\s+)?(.+)$/;
var FOCUS_RE_10 = /^zeig(?:e)?\s+mir\s+(?:(?:den|das|die)\s+)?(.+?)(?:\s*-?\s*(?:fenster|window))$/;
var FOCUS_RE_2 = /^(?:wechsle|wechsele|wechsel)\s+(?:zu|in)\s+(?:(?:den|das|die|dem)\s+)?(.+)$/;
var FOCUS_RE_3 = /^switch\s+(?:to|zu)\s+(?:(?:the|das|den|die)\s+)?(.+)$/;
var FOCUS_RE_4 = /^geh(?:e)?\s+(?:zu[mr]|in)\s+(?:(?:den|das|die|dem)\s+)?(.+)$/;
var FOCUS_RE_5 = /^focus\s+(?:mal\s+)?(?:(?:the|my|das|den|die)\s+)?(.+)$/;
var FOCUS_RE_6 = /^jump\s+to\s+(?:(?:the|my)\s+)?(.+)$/;
var FOCUS_RE_7 = /^bring\s+(?:(?:the|my|den|das|die)\s+)?(.+?)\s+(?:to\s+the\s+(?:front|foreground)|nach\s+vorn?e?)$/;
var FOCUS_RE_8 = /^hol\s+(?:(?:the|my|den|das|die)\s+)?(.+?)\s+nach\s+vorn?$/;
var FOCUS_RE_9 = /^mach\s+(?:(?:den|das|die)\s+)?(.+?)(?:\s*-\s*|\s+)fenster\s+aktiv$/;
var HALF_HOUR_RE = /halbe\s+stunde|half\s+an?\s+hour/i;
var HOUR_EXACT_RE = /^(?:stunde|hour)$/i;
var IS_DARK_RE = /^(?:dark|dunkel|dunkle)/i;
var IS_DARK_SHORT_RE = /^(?:dark|dunkel)/i;
var JOIN_UND = /^(?:und|and)\s+(?=\d)/i;
var LABEL_LEAD = /^(?:für|for|namens|mit\s+label|label|called)\s+/i;
var LABEL_NUMERIC_START = /^\d/;
var LABEL_TAIL = /\s+(?:stellen|starten|setzen|bitte|please)$/i;
var LABEL_UND = /\b(?:und|and)\b/i;
var MUTE_PLAIN_RE = /^(?:(?:ton|audio|sound|lautstärke)\s+)?(?:stumm(?:\s*schalten)?|lautlos|mute|ton\s+aus)$/i;
var MUTE_VERB_RE = /^(?:mute\s+(?:audio|sound|volume)|schalte\s+(?:den\s+)?ton\s+(?:stumm|aus)|mach\s+(?:den\s+)?ton\s+aus)$/i;
var OPEN_DE_RE = /^(?:\u00f6ffne|oeffne|starte)(?:\s+mal)?\s+(?:(?:den|das|die)\s+)?(.+)$/;
var OPEN_EN_RE = /^(?:open|launch|start)\s+(?:up\s+)?(?:(?:the|my|a|an)\s+)?(.+)$/;
var OPEN_MACH_RE = /^mach\s+(?:mal\s+)?(?:(?:den|das|die)\s+)?(.+?)\s+(auf|an)$/;
var POLITE_LEAD = /^(?:bitte|please)\s+/i;
var POLITE_TAIL = /\s+(?:bitte|please)$/i;
var SLOT_BAD_CHARS = /[?!:;"<>\\\x00-\x1f\x7f]/;
var SLOT_CLAUSE_BREAK = /(?:,\s*|\s+(?:und|and)\s+)/i;
var TIMER_CMD_RE = /^(?:(?:mach(?:e)?|stell(?:e)?|setz(?:e)?|start(?:e)?|set)\s+(?:mir\s+)?)?(?:einen\s+|eine\s+|a\s+)?timer\s+(?:auf\s+|für\s+|for\s+)?(.+)$/i;
var TIMER_IDIOM_RE = /^(?:(anderthalb|eineinhalb)\s+(?:stunden?|std\.?)|(eine\s+)?halbe\s+stunde|half\s+an?\s+hour|(eine|ein|an?)\s+(stunde|hour|minute|min)|(\d+(?:[.,]\d+)?)\s*(?:h|hr|hrs|std\.?|stunden?|hours?)\s+(?:und|and)\s+(\d+(?:[.,]\d+)?)\s*(?:m|min\.?|mins|minuten?|minutes?))(?:\s+(.*))?$/i;
var TIMER_REV_RE = /^(\d+(?:[.,]\d+)?\s*(?:h|hr|hrs|std\.?|stunde|stunden|hour|hours|m|min\.?|mins|minute|minuten|minutes|s|sec\.?|secs|sek\.?|sekunde|sekunden|second|seconds))\s+timer(?:\s+(.*))?$/i;
var TRAILING_DOT = /\.$/;
var TRAILING_PUNCT = /[.!]+$/;
var UNMUTE_RE = /^(?:unmute(?:\s+(?:audio|sound|volume))?|entstummen|ton\s+an|stumm(?:schaltung)?\s+(?:aus|aufheben)|mach\s+(?:den\s+)?ton\s+an)$/i;
var VERB_ON_RE = /^(?:aktiviere|einschalten|enable|turn\s+on)$/i;
var VOLUME_ABS_RE = /^(?:(?:stell(?:e)?|setz(?:e)?|mach(?:e)?|set)\s+)?(?:die\s+|den\s+|the\s+)?(?:lautstärke|ton|audio|volume|vol)\s+(?:auf\s+|to\s+)?(-?\d{1,3})\s*(?:%|prozent|percent)?(?:\s+(?:stellen|setzen))?$/i;
var VOLUME_DOWN_RE = /^(?:(?:(?:mach(?:e)?|schalte?|stell(?:e)?|dreh(?:e)?)\s+)?(?:es\s+|den\s+ton\s+|die\s+lautstärke\s+)?(?:etwas\s+|ein\s+bisschen\s+|bisschen\s+)?leiser(?:\s+machen)?|(?:(?:mach(?:e)?|schalte?|stell(?:e)?|dreh(?:e)?)\s+(?:die\s+|den\s+)?)?(?:lautstärke|ton|volume|vol)\s+(?:runter|niedriger|leiser|down|-)|(?:turn\s+)?(?:the\s+)?(?:volume|sound)\s+(?:down|quieter|lower|softer)|quieter|volume\s+down)$/i;
var VOLUME_UP_RE = /^(?:(?:(?:mach(?:e)?|schalte?|stell(?:e)?|dreh(?:e)?)\s+)?(?:es\s+|den\s+ton\s+|die\s+lautstärke\s+)?(?:etwas\s+|ein\s+bisschen\s+|bisschen\s+)?lauter(?:\s+machen)?|(?:(?:mach(?:e)?|schalte?|stell(?:e)?|dreh(?:e)?)\s+(?:die\s+|den\s+)?)?(?:lautstärke|ton|volume|vol)\s+(?:höher|rauf|hoch|lauter|up|\+)|(?:turn\s+)?(?:the\s+)?(?:volume|sound)\s+(?:up|louder|higher)|louder|volume\s+up)$/i;
var WIFI_PREFIX_RE = /^(?:(?:schalte|stell(?:e)?|mach(?:e)?|turn)\s+)?(?:das\s+|the\s+)?(?:w-?lan|wi-?fi)\s+(an|ein|einschalten|aktivieren|on|aus|ausschalten|deaktivieren|off)$/i;
var WIFI_VERB_RE = /^(aktiviere|einschalten|enable|turn\s+on|deaktiviere|ausschalten|disable|turn\s+off)\s+(?:das\s+|the\s+)?(?:w-?lan|wi-?fi)$/i;

// ── window, workspace and media commands ──
var WIN = "(?:(?:das|dieses|mein|the|this|my)\\s+)?(?:(?:aktive|aktuelle|active|current)\\s+)?(?:fenster|window)";
var SPACE_NUM = "(?:(?:den|die|the)\\s+)?(?:workspace|arbeitsfl\u00e4che|arbeitsbereich|desktop|schreibtisch)\\s+(?:nummer\\s+|number\\s+)?([a-z\u00fc\u00f6]+|\\d{1,2})";
var TRACK = "(?:lied|song|track|titel|st\u00fcck|video)";
var SOUND = "(?:(?:die|das|den|der|the)\\s+)?(?:musik|music|wiedergabe|playback|media|medien|lied|song|video)";
function rx(src) { return new RegExp("^(?:" + src + ")$", "i"); }
var CLOSE_ACTIVE_RE = rx("(?:schlie(?:\u00df|ss)e?|close)\\s+" + WIN + "|" + WIN + "\\s+(?:schlie(?:\u00df|ss)en|zumachen)|mach(?:e)?\\s+" + WIN + "\\s+zu");
var CLOSE_NAMED_RE = rx("(?:schlie(?:\u00df|ss)e?|close)\\s+(?:(?:den|das|die|the|my)\\s+)?(.+)|mach(?:e)?\\s+(?:(?:den|das|die)\\s+)?(.+?)\\s+zu");
var CLOSE_BLOCKED = /^(?:all\w*|every\w*|jede\w*|both|beide\w*|tabs?|datei\w*|files?|ordner|folders?|programme?|apps?)(?:\s|$)/i;
var SIDE_RE = rx("(?:(?:schieb(?:e)?|setz(?:e)?|pack(?:e)?|mach(?:e)?|tile|snap|move|put)\\s+)?" + WIN
    + "\\s+(?:nach\\s+|to\\s+the\\s+|on\\s+the\\s+|(?:auf|in)\\s+die\\s+)?(links|rechts|oben|unten|left|right|top|bottom|linke|rechte|obere|untere)(?:\\s+(?:h\u00e4lfte|half|seite|side))?(?:\\s+(?:schieben|setzen))?");
var SIDES = ({ links: "left", linke: "left", left: "left", rechts: "right", rechte: "right", right: "right",
               oben: "top", obere: "top", top: "top", unten: "bottom", untere: "bottom", bottom: "bottom" });
var LAYOUT_RES = [
    ["center", rx("(?:zentriere|center)\\s+" + WIN + "|" + WIN + "\\s+zentrieren")],
    ["maximize", rx("(?:maximiere|maximize)(?:\\s+" + WIN + ")?|(?:" + WIN + "\\s+)?maximieren|(?:mach(?:e)?\\s+)?" + WIN + "\\s+(?:gro\\u00df|gross|maximiert)")],
    ["restore", rx("restore\\s+" + WIN + "|" + WIN + "\\s+wiederherstellen")],
    ["fullscreen", rx("vollbild|full\\s?screen|(?:mach(?:e)?\\s+|make\\s+)?" + WIN + "\\s+(?:(?:im|in|als|auf)\\s+)?(?:vollbild|full\\s?screen)")],
    ["float", rx("float\\s+" + WIN + "|toggle\\s+float(?:ing)?|(?:mach(?:e)?\\s+|make\\s+)?" + WIN + "\\s+(?:schwebend|float|floating)")]
];
var SPACE_GO_RE = rx("(?:(?:wechsel[en]?|wechsle|geh(?:e)?|spring(?:e)?|switch|go|jump)\\s+)?(?:(?:zu[mr]?|auf|in|to)\\s+)?" + SPACE_NUM);
var SPACE_MACH_GO_RE = rx("mach(?:e)?\\s+(?:mir\\s+)?" + SPACE_NUM + "\\s+(?:auf|an)");
var SPACE_MOVE_RE = rx("(?:(?:ver)?schieb(?:e)?|beweg(?:e)?|schick(?:e)?|move|send)\\s+" + WIN + "\\s+(?:zu[mr]?|auf|in|to)\\s+" + SPACE_NUM);
var NUMBER_WORDS = ({ eins: 1, one: 1, zwei: 2, two: 2, drei: 3, three: 3, vier: 4, four: 4, "f\u00fcnf": 5, five: 5, sechs: 6, six: 6,
                      sieben: 7, seven: 7, acht: 8, eight: 8, neun: 9, nine: 9, zehn: 10, ten: 10 });
var MEDIA_RES = [
    ["pause", rx("pause|pausieren|(?:mach(?:e)?\\s+)?pause(?:\\s+mit\\s+" + SOUND + ")?|(?:pausiere|pause|stopp?(?:e)?)\\s+" + SOUND + "|(?:mach(?:e)?|schalte?)\\s+" + SOUND + "\\s+(?:aus|ausschalten|stop+en?|anhalten)|" + SOUND + "\\s+(?:pause|pausieren|stopp(?:en)?|anhalten)")],
    ["play", rx("play|resume|weiterspielen|(?:resume|play)\\s+" + SOUND + "|spiel(?:e)?\\s+" + SOUND + "(?:\\s+(?:ab|weiter))?|" + SOUND + "\\s+(?:fortsetzen|abspielen|weiterspielen)|(?:mach(?:e)?|schalte?)\\s+" + SOUND + "\\s+(?:an|ein)")],
    ["next", rx("(?:(?:spiel(?:e)?|play|skip\\s+to|geh(?:e)?|spring(?:e)?|wechsle|wechsele|wechsel(?:n)?|mach(?:e)?|start(?:e)?)\\s+(?:(?:zu[mr]?|auf|in|to)\\s+)?)?(?:(?:das|den|der|the)\\s+)?(?:n\u00e4chste[rsn]?|next)\\s+" + TRACK + "(?:\\s+(?:an|ab|starten|spielen))?|skip(?:\\s+(?:the|this)\\s+" + TRACK + ")?|(?:das\\s+)?" + TRACK + "\\s+\u00fcberspringen")],
    ["previous", rx("(?:(?:spiel(?:e)?|play|go\\s+back\\s+to|geh(?:e)?|spring(?:e)?|wechsle|wechsele|wechsel(?:n)?|mach(?:e)?|start(?:e)?)\\s+(?:(?:zu[mr]?|auf|in|to)\\s+)?)?(?:(?:das|den|der|the)\\s+)?(?:vorherige[rsn]?|previous)\\s+" + TRACK + "(?:\\s+(?:an|ab|starten|spielen))?")]
];

// Every phrase above holds one of these stems: anything else skips the whole block.
var WINDOW_OR_MEDIA_HINT = /schlie|close|fenster|window|\szu$|workspace|arbeits|desktop|schreibtisch|maxim|voll|full|float|paus|play|resume|weiter|stop|skip|spiel|lied|song|track|titel|stück|video|musi|media|medien|wiedergabe/i;

function parseNumber(tok) {
    var t = String(tok || "").toLowerCase(), n = Object.prototype.hasOwnProperty.call(NUMBER_WORDS, t) ? NUMBER_WORDS[t] : Number(t);
    return n >= 1 && n <= 99 ? n : 0;
}

function parseWindowOrMedia(s) {
    if (!WINDOW_OR_MEDIA_HINT.test(s)) return null;
    var m, n, i;
    if (CLOSE_ACTIVE_RE.test(s)) return { tool: "close_window", args: {} };
    m = SPACE_MOVE_RE.exec(s);
    if (m && (n = parseNumber(m[1]))) return { tool: "move_to_workspace", args: { number: n } };
    m = SPACE_GO_RE.exec(s);
    if (m && (n = parseNumber(m[1]))) return { tool: "switch_workspace", args: { number: n } };
    m = SPACE_MACH_GO_RE.exec(s);
    if (m && (n = parseNumber(m[1]))) return { tool: "switch_workspace", args: { number: n } };
    m = SIDE_RE.exec(s);
    if (m) return { tool: "arrange_window", args: { layout: SIDES[m[1].toLowerCase()] } };
    for (i = 0; i < LAYOUT_RES.length; i++)
        if (LAYOUT_RES[i][1].test(s)) return { tool: "arrange_window", args: { layout: LAYOUT_RES[i][0] } };
    for (i = 0; i < MEDIA_RES.length; i++)
        if (MEDIA_RES[i][1].test(s)) return { tool: "media_control", args: { action: MEDIA_RES[i][0] } };
    m = CLOSE_NAMED_RE.exec(s);
    if (m) {
        n = validSlot(stripAppWord(m[1] || m[2]), 4);
        if (n && !CLOSE_BLOCKED.test(n)) return { tool: "close_window", args: { query: n } };
    }
    return null;
}

function norm(q) {
    var s = String(q || "").trim();
    if (!s || s.length > 120) return "";
    if (s.charAt(s.length - 1) === "?") return "";
    s = s.replace(TRAILING_PUNCT, "").trim();
    s = s.split(WS_SPLIT).join(" ");
    if (!s || QUESTION_HEAD.test(s) || MULTI_CLAUSE.test(s)) return "";
    return s;
}

function stripPolite(s) {
    // Strip leading/trailing "bitte" / "please" (exact word)
    return s.replace(POLITE_LEAD, "").replace(POLITE_TAIL, "").trim();
}

function stripFillers(s) {
    // Drop polite/filler particles anywhere ("mach bitte ...", "mach mal leiser", "kurz").
    var parts = String(s || "").split(WS_SPLIT), out = [];
    for (var i = 0; i < parts.length; i++) if (parts[i] && !FILLER_TOKEN.test(parts[i])) out.push(parts[i]);
    return out.join(" ");
}

function parseOnOff(tok) {
    var t = String(tok || "").trim().toLowerCase();
    if (t === "an" || t === "ein" || t === "on" || t === "einschalten" || t === "aktivieren" || t === "enable") return true;
    if (t === "aus" || t === "off" || t === "ausschalten" || t === "deaktivieren" || t === "disable") return false;
    return null;
}

function parseDurationChunks(raw, initialMin) {
    var rest = String(raw || "").trim();
    var totalMin = Number(initialMin) || 0;
    var matched = false;
    // after a leading idiom ("eine stunde und 30 minuten"), consume one joining "und/and"
    rest = rest.replace(JOIN_UND, "").trim();
    while (true) {
        var m = DUR_CHUNK_RE.exec(rest);
        if (!m) break;
        var val = parseFloat(m[1].replace(",", "."));
        if (!isFinite(val) || val <= 0) return null;
        var u = m[2].toLowerCase().replace(TRAILING_DOT, "");
        if (u === "h" || u === "hr" || u === "hrs" || u === "std" || u === "stunde" || u === "stunden" || u === "hour" || u === "hours") {
            totalMin += val * 60;
        } else if (u === "m" || u === "min" || u === "mins" || u === "minute" || u === "minuten" || u === "minutes") {
            totalMin += val;
        } else {
            totalMin += val / 60;
        }
        matched = true;
        rest = rest.slice(m[0].length).trim();
    }
    return { minutes: totalMin, rest: rest, matched: matched };
}

function parseTimerDuration(raw) {
    var s = String(raw || "").trim();
    if (!s) return null;
    // Named German/English idioms at the start
    var idiom = TIMER_IDIOM_RE.exec(s);
    if (idiom) {
        var mins = 0;
        if (idiom[1]) mins = 90;
        else if (HALF_HOUR_RE.test(idiom[0])) mins = 30;
        else if (idiom[4]) mins = HOUR_EXACT_RE.test(idiom[4]) ? 60 : 1;
        else if (idiom[5] && idiom[6]) {
            mins = parseFloat(idiom[5].replace(",", ".")) * 60 + parseFloat(idiom[6].replace(",", "."));
        }
        // duration chunks after the idiom ("eine stunde 30 minuten", "eine stunde und 30 minuten")
        var tail = String(idiom[7] || "").trim();
        var extra = parseDurationChunks(tail, mins);
        if (!extra) return null;
        return { minutes: extra.minutes, rest: extra.rest };
    }

    // One or more numeric duration chunks at the start: e.g. "5 min", "1h 30m", "90 sekunden", "1.5 std"
    var chunks = parseDurationChunks(s, 0);
    if (!chunks || !chunks.matched) return null;
    return { minutes: chunks.minutes, rest: chunks.rest };
}

function cleanTimerLabel(rest) {
    var l = String(rest || "").trim();
    l = l.replace(LABEL_LEAD, "").trim();
    l = l.replace(LABEL_TAIL, "").trim();
    if (!l) return "";
    if (SLOT_BAD_CHARS.test(l)) return null;
    if (LABEL_NUMERIC_START.test(l)) return null; // numeric / duration-looking leftovers belong to the timer, not a label
    if (l.length > 40 || l.split(WS_SPLIT).length > 4) return null; // looks like a complex sentence -> LLM
    if (LABEL_UND.test(l)) return null;
    return l;
}

function cleanSlot(raw) {
    var v = String(raw || "").trim().replace(SLOT_QUOTE_LEAD, "").replace(SLOT_QUOTE_TRAIL, "").split(WS_SPLIT).join(" ");
    return v.replace(TRAILING_PUNCT, "").trim();
}

function stripAppWord(v) {
    return v.replace(APP_WORD_SUFFIX, "").trim();
}

function validSlot(raw, maxWords) {
    var v = cleanSlot(raw);
    if (!v || v.length > 60) return "";
    if (SLOT_BAD_CHARS.test(v)) return "";
    if (v.split(WS_SPLIT).length > maxWords) return "";
    if (SLOT_CLAUSE_BREAK.test(v)) return "";
    if (SLOT_ARTICLES.test(v) || SLOT_BAD_START.test(v) || BLOCKED_APP.test(v) || BLOCKED_WORD.test(v)) return "";
    if (SLOT_BLOCKED_WORDS.test(v)) return "";
    if (QUESTION_WORDS.test(v)) return "";
    return v;
}

function parse(q) {
    var s = norm(q);
    if (!s) return null;
    s = stripPolite(s);
    if (!s) return null;
    if (FILLER_HINT.test(s)) s = stripFillers(s);
    if (!s) return null;

    var m, onOff, n;

    // 1. Timer (checked before general "und"/"and" rejection so "1 stunde und 30 minuten" works)
    if (TIMER_HINT.test(s)) {
        m = TIMER_CMD_RE.exec(s);
        if (!m) {
            // e.g. "5 minuten timer", "10 min timer für tee", "mach nen 10 minuten timer"
            var rev = TIMER_REV_RE.exec(s);
            if (rev) m = [rev[0], rev[1] + (rev[2] ? " " + rev[2] : "")];
            else m = TIMER_MACH_RE.exec(s);
        }
        if (m) {
            var td = parseTimerDuration(m[1]);
            if (td && td.minutes >= 0.1 && td.minutes <= 1440) {
                var lbl = cleanTimerLabel(td.rest);
                if (lbl !== null) {
                    var args = { minutes: Math.round(td.minutes * 1000) / 1000 };
                    if (lbl) args.label = lbl;
                    return { tool: "start_timer", args: args };
                }
            }
            return null;
        }
    }

    // Reject multi-clause "und" / "and" / comma for all non-timer commands
    if (CLAUSE_BREAK.test(s)) return null;

    // 2. Dark / Light mode (checked before relative brightness "dunkler")
    m = APPEARANCE_RE.exec(s);
    if (m) {
        var isDark = IS_DARK_RE.test(m[1]);
        onOff = m[2] ? parseOnOff(m[2]) : true;
        if (onOff !== null) {
            return { tool: "set_appearance", args: { mode: (onOff ? isDark : !isDark) ? "dark" : "light" } };
        }
    }
    m = APPEARANCE_OFF_RE.exec(s);
    if (m) {
        return { tool: "set_appearance", args: { mode: IS_DARK_SHORT_RE.test(m[1]) ? "light" : "dark" } };
    }

    // 3. Mute / Unmute
    if (MUTE_PLAIN_RE.test(s)
        || MUTE_VERB_RE.test(s)) {
        return { tool: "set_mute", args: { muted: true } };
    }
    if (UNMUTE_RE.test(s)) {
        return { tool: "set_mute", args: { muted: false } };
    }

    // 4. Volume absolute (0..100; negative values clamp to 0)
    m = VOLUME_ABS_RE.exec(s);
    if (m) {
        n = parseInt(m[1], 10);
        return { tool: "set_volume", args: { percent: Math.max(0, Math.min(100, n)) } };
    }

    // 5. Volume relative (louder / quieter)
    if (VOLUME_UP_RE.test(s)) {
        return { tool: "adjust_volume", args: { delta: 10 } };
    }
    if (VOLUME_DOWN_RE.test(s)) {
        return { tool: "adjust_volume", args: { delta: -10 } };
    }
    if (VOLUME_LEISE_RE.test(s)) {
        return { tool: "set_volume", args: { percent: 10 } };
    }

    // 6. Brightness absolute (1..100; negative values clamp to 1)
    m = BRIGHTNESS_ABS_RE.exec(s);
    if (m) {
        n = parseInt(m[1], 10);
        return { tool: "set_brightness", args: { percent: Math.max(1, Math.min(100, n)) } };
    }

    // 7. Brightness relative (brighter / dimmer)
    if (BRIGHTNESS_UP_RE.test(s)) {
        return { tool: "adjust_brightness", args: { delta: 10 } };
    }
    if (BRIGHTNESS_DOWN_RE.test(s)) {
        return { tool: "adjust_brightness", args: { delta: -10 } };
    }

    // 8. Do Not Disturb
    m = DND_PREFIX_RE.exec(s);
    if (m) {
        onOff = parseOnOff(m[1]);
        if (onOff !== null) return { tool: "set_dnd", args: { on: onOff } };
    }
    m = DND_VERB_RE.exec(s);
    if (m) {
        onOff = VERB_ON_RE.test(m[1]);
        return { tool: "set_dnd", args: { on: onOff } };
    }

    // 9. Bluetooth
    m = BT_PREFIX_RE.exec(s);
    if (m) {
        onOff = parseOnOff(m[1]);
        if (onOff !== null) return { tool: "set_bluetooth", args: { on: onOff } };
    }
    m = BT_VERB_RE.exec(s);
    if (m) {
        onOff = VERB_ON_RE.test(m[1]);
        return { tool: "set_bluetooth", args: { on: onOff } };
    }

    // 10. Wi-Fi / WLAN
    m = WIFI_PREFIX_RE.exec(s);
    if (m) {
        onOff = parseOnOff(m[1]);
        if (onOff !== null) return { tool: "set_wifi", args: { on: onOff } };
    }
    m = WIFI_VERB_RE.exec(s);
    if (m) {
        onOff = VERB_ON_RE.test(m[1]);
        return { tool: "set_wifi", args: { on: onOff } };
    }

    // Windows, workspaces and media (before open/focus: "wechsle zu Workspace 3" is not a window title)
    m = parseWindowOrMedia(s);
    if (m) return m;

    // 10b. Standard user folders (before open_app so "öffne meine downloads" is not an app name).
    if (BILDER_FOLDER_RE.test(s)) return { tool: "open_folder", args: { name: "pictures" } };
    if (FOLDER_HINT.test(s) && FOLDER_CONTEXT.test(s)) {
        m = OPEN_FOLDER_RE.exec(s);
        if (m && FOLDER_CANON[m[1].toLowerCase()]) {
            return { tool: "open_folder", args: { name: FOLDER_CANON[m[1].toLowerCase()] } };
        }
    }

    if (TRASH_RE.test(s)) return { tool: "open_folder", args: { name: "trash" } };

    // 11. open_app / focus_window. Only actions with a real runAction handler in
    // SpotlightContent.qml are fast-pathed client-side; list_reminders/search_files run server-side.
    // Leading command verbs are case-sensitive: capitalised/question-like input stays with the router.

    // 11a. Open application.
    m = OPEN_DE_RE.exec(s);
    if (m) {
        n = validSlot(stripAppWord(m[1]), 4);
        if (n) return { tool: "open_app", args: { name: n.charAt(0).toUpperCase() + n.slice(1) } };
        return null;
    }
    m = OPEN_MACH_RE.exec(s);
    if (m) {
        n = validSlot(stripAppWord(m[1]), 4);
        if (n) return { tool: "open_app", args: { name: n.charAt(0).toUpperCase() + n.slice(1) } };
        return null;
    }
    m = OPEN_EN_RE.exec(s);
    if (m) {
        n = validSlot(stripAppWord(m[1]), 4);
        if (n) return { tool: "open_app", args: { name: n.charAt(0).toUpperCase() + n.slice(1) } };
        return null;
    }

    // 11b. Focus an open window.
    var focusRaw = null;
    if ((m = FOCUS_RE_1.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_2.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_3.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_4.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_5.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_6.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_7.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_8.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_9.exec(s))) focusRaw = m[1];
    else if ((m = FOCUS_RE_10.exec(s))) focusRaw = m[1];
    if (focusRaw !== null) {
        n = validSlot(stripAppWord(focusRaw), 4);
        if (n) return { tool: "focus_window", args: { query: n } };
        return null;
    }

    return null;
}

// Natural-language sentence trigger used by Spotlight (no "?" / "ask" prefix required).
// Single words stay app/file/calculator search; >=2-word phrases become a Shell AI candidate.
var NATURAL_EXPLICIT_PREFIX = /^(?:ask\s+\S|@(?:screen|sel)\b)/i;
function isNaturalSentence(q) {
    var s = String(q || "").trim();
    if (!s || s.length > 120) return false;
    if (s.charAt(0) === "?" || NATURAL_EXPLICIT_PREFIX.test(s)) return false;
    if (NATURAL_URL_START.test(s) || NATURAL_FILE_PREFIX.test(s)) return false;
    if (s.charAt(0) === "/" || s.indexOf("~/") === 0) return false;
    var words = s.split(WS_SPLIT);
    if (words.length < 2) return parse(s) !== null;
    if (NATURAL_SYMBOLS_ONLY.test(s) || !NATURAL_LETTER.test(s)) return false;
    return true;
}
