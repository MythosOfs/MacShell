.pragma library

// Deterministic <1 ms fast-path parser for unambiguous Shell AI desktop commands.
// Conservative by design: returns { tool, args } only on exact, unmistakable single commands;
// anything ambiguous, multi-clause, or question-like returns null so it goes to the LLM.

var QUESTION_HEAD = /^(?:was|wie|warum|wieso|weshalb|wann|wer|wo|wohin|woher|welch\w*|what|how|why|when|who|where|which|erkl[äa]r\w*|explain|tell\s+me|sag\s+mir|ist|sind|kann|kannst|k[öo]nntest|darf|gibt\s+es|is|are|can|could|does|do\s+you|should)\b/i;
var MULTI_CLAUSE = /(?:;\s*\S|\s+(?:dann|then|oder|or|aber|but)\s+)/i;
// Exact reminder questions are supported by the router (eval set rem-002/007/009).
var REMINDER_QUESTION = /^(?:was habe ich mir notiert|welche erinnerungen habe ich noch|what are my (?:latest |recent )?reminders)$/;

function norm(q) {
    var s = String(q || "").trim();
    if (!s || s.length > 120) return "";
    if (s.charAt(s.length - 1) === "?") return "";
    s = s.replace(/[.!]+$/, "").trim();
    s = s.replace(/\s+/g, " ");
    if (!s || (QUESTION_HEAD.test(s) && !REMINDER_QUESTION.test(s)) || MULTI_CLAUSE.test(s)) return "";
    return s;
}

function stripPolite(s) {
    // Strip leading/trailing "bitte" / "please" (exact word)
    return s.replace(/^(?:bitte|please)\s+/i, "").replace(/\s+(?:bitte|please)$/i, "").trim();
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
    rest = rest.replace(/^(?:und|and)\s+(?=\d)/i, "").trim();
    var chunkRe = /^(\d+(?:[.,]\d+)?)\s*(h|hr|hrs|std\.?|stunde|stunden|hour|hours|m|min\.?|mins|minute|minuten|minutes|s|sec\.?|secs|sek\.?|sekunde|sekunden|second|seconds)(?=$|\s)(?:\s+(?:und|and)\s+(?=\d))?/i;
    while (true) {
        var m = chunkRe.exec(rest);
        if (!m) break;
        var val = parseFloat(m[1].replace(",", "."));
        if (!isFinite(val) || val <= 0) return null;
        var u = m[2].toLowerCase().replace(/\.$/, "");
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
    var idiom = /^(?:(anderthalb|eineinhalb)\s+(?:stunden?|std\.?)|(eine\s+)?halbe\s+stunde|half\s+an?\s+hour|(eine|ein|an?)\s+(stunde|hour|minute|min)|(\d+(?:[.,]\d+)?)\s*(?:h|hr|hrs|std\.?|stunden?|hours?)\s+(?:und|and)\s+(\d+(?:[.,]\d+)?)\s*(?:m|min\.?|mins|minuten?|minutes?))(?:\s+(.*))?$/i.exec(s);
    if (idiom) {
        var mins = 0;
        if (idiom[1]) mins = 90;
        else if (/halbe\s+stunde|half\s+an?\s+hour/i.test(idiom[0])) mins = 30;
        else if (idiom[4]) mins = /^(?:stunde|hour)$/i.test(idiom[4]) ? 60 : 1;
        else if (idiom[5] && idiom[6]) {
            mins = parseFloat(idiom[5].replace(",", ".")) * 60 + parseFloat(idiom[6].replace(",", "."));
        }
        // BUG-193: duration chunks after the idiom ("eine stunde 30 minuten", "eine stunde und 30 minuten")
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
    l = l.replace(/^(?:für|for|namens|mit\s+label|label|called)\s+/i, "").trim();
    l = l.replace(/\s+(?:stellen|starten|setzen|bitte|please)$/i, "").trim();
    if (!l) return "";
    if (/^\d/.test(l)) return null; // numeric / duration-looking leftovers belong to the timer, not a label
    if (l.length > 40 || l.split(/\s+/).length > 4) return null; // looks like a complex sentence -> LLM
    if (/\b(?:und|and)\b/i.test(l)) return null;
    return l;
}

function parse(q) {
    var s = norm(q);
    if (!s) return null;
    s = stripPolite(s);
    if (!s) return null;

    var m, onOff, n;

    // 1. Timer (checked before general "und"/"and" rejection so "1 stunde und 30 minuten" works)
    m = /^(?:(?:stell(?:e)?\s+(?:mir\s+)?(?:einen\s+)?|setz(?:e)?\s+(?:einen\s+)?|start(?:e)?\s+(?:einen\s+|a\s+)?|set\s+(?:a\s+)?)?timer\s+(?:auf\s+|für\s+|for\s+)?)(.+)$/i.exec(s);
    if (!m) {
        // e.g. "5 minuten timer", "10 min timer für tee"
        var rev = /^(\d+(?:[.,]\d+)?\s*(?:h|hr|hrs|std\.?|stunde|stunden|hour|hours|m|min\.?|mins|minute|minuten|minutes|s|sec\.?|secs|sek\.?|sekunde|sekunden|second|seconds))\s+timer(?:\s+(.*))?$/i.exec(s);
        if (rev) m = [rev[0], rev[1] + (rev[2] ? " " + rev[2] : "")];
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

    // Reject multi-clause "und" / "and" / comma for all non-timer commands
    if (/(?:,|\s+(?:und|and)\s+)/i.test(s)) return null;

    // 2. Dark / Light mode (checked before relative brightness "dunkler")
    m = /^(?:(?:aktiviere|schalte|wechsle\s+(?:zu|in)|wechsel\s+(?:zu|in)|mach(?:e)?|setz(?:e)?|enable|switch\s+to|turn\s+on|set)\s+)?(?:den\s+|das\s+|the\s+)?(dark\s*mode|dunkelmodus|dunkle[rsn]?\s+(?:modus|design|theme)|light\s*mode|hellmodus|helle[rsn]?\s+(?:modus|design|theme))(?:\s+(an|ein|aktivieren|einschalten|on|aus|deaktivieren|ausschalten|off))?$/i.exec(s);
    if (m) {
        var isDark = /^(?:dark|dunkel|dunkle)/i.test(m[1]);
        onOff = m[2] ? parseOnOff(m[2]) : true;
        if (onOff !== null) {
            return { tool: "set_appearance", args: { mode: (onOff ? isDark : !isDark) ? "dark" : "light" } };
        }
    }
    m = /^(?:deaktiviere|disable|turn\s+off)\s+(?:den\s+|das\s+|the\s+)?(dark\s*mode|dunkelmodus|light\s*mode|hellmodus)$/i.exec(s);
    if (m) {
        return { tool: "set_appearance", args: { mode: /^(?:dark|dunkel)/i.test(m[1]) ? "light" : "dark" } };
    }

    // 3. Mute / Unmute
    if (/^(?:(?:ton|audio|sound|lautstärke)\s+)?(?:stumm(?:\s*schalten)?|lautlos|mute|ton\s+aus)$/i.test(s)
        || /^(?:mute\s+(?:audio|sound|volume)|schalte\s+(?:den\s+)?ton\s+(?:stumm|aus)|mach\s+(?:den\s+)?ton\s+aus)$/i.test(s)) {
        return { tool: "set_mute", args: { muted: true } };
    }
    if (/^(?:unmute(?:\s+(?:audio|sound|volume))?|entstummen|ton\s+an|stumm(?:schaltung)?\s+(?:aus|aufheben)|mach\s+(?:den\s+)?ton\s+an)$/i.test(s)) {
        return { tool: "set_mute", args: { muted: false } };
    }

    // 4. Volume absolute (0..100)
    m = /^(?:(?:stell(?:e)?|setz(?:e)?|mach(?:e)?|set)\s+)?(?:die\s+|den\s+|the\s+)?(?:lautstärke|ton|audio|volume|vol)\s+(?:auf\s+|to\s+)?(\d{1,3})\s*(?:%|prozent|percent)?(?:\s+(?:stellen|setzen))?$/i.exec(s);
    if (m) {
        n = parseInt(m[1], 10);
        if (n >= 0 && n <= 100) return { tool: "set_volume", args: { percent: n } };
        return null;
    }

    // 5. Volume relative (louder / quieter)
    if (/^(?:(?:mach(?:e)?\s+)?(?:es\s+|den\s+ton\s+)?(?:etwas\s+|ein\s+bisschen\s+|bisschen\s+)?lauter(?:\s+machen)?|(?:lautstärke|ton|volume|vol)\s+(?:höher|rauf|hoch|lauter|up|\+)|(?:turn\s+)?(?:the\s+)?(?:volume|sound)\s+(?:up|louder|higher)|louder|volume\s+up)$/i.test(s)) {
        return { tool: "adjust_volume", args: { delta: 10 } };
    }
    if (/^(?:(?:mach(?:e)?\s+)?(?:es\s+|den\s+ton\s+)?(?:etwas\s+|ein\s+bisschen\s+|bisschen\s+)?leiser(?:\s+machen)?|(?:lautstärke|ton|volume|vol)\s+(?:runter|niedriger|leiser|down|-)|(?:turn\s+)?(?:the\s+)?(?:volume|sound)\s+(?:down|quieter|lower|softer)|quieter|volume\s+down)$/i.test(s)) {
        return { tool: "adjust_volume", args: { delta: -10 } };
    }

    // 6. Brightness absolute (1..100)
    m = /^(?:(?:stell(?:e)?|setz(?:e)?|mach(?:e)?|set)\s+)?(?:die\s+|the\s+)?(?:bildschirm-?|screen\s+)?(?:helligkeit|brightness)\s+(?:auf\s+|to\s+)?(\d{1,3})\s*(?:%|prozent|percent)?(?:\s+(?:stellen|setzen))?$/i.exec(s);
    if (m) {
        n = parseInt(m[1], 10);
        if (n >= 1 && n <= 100) return { tool: "set_brightness", args: { percent: n } };
        return null;
    }

    // 7. Brightness relative (brighter / dimmer)
    if (/^(?:(?:mach(?:e)?\s+)?(?:den\s+bildschirm\s+|das\s+display\s+|es\s+)?(?:etwas\s+|ein\s+bisschen\s+)?heller(?:\s+machen)?|(?:bildschirm-?|screen\s+)?(?:helligkeit|brightness)\s+(?:höher|rauf|hoch|up|\+)|(?:turn\s+)?brightness\s+up|brighter)$/i.test(s)) {
        return { tool: "adjust_brightness", args: { delta: 10 } };
    }
    if (/^(?:(?:mach(?:e)?\s+)?(?:den\s+bildschirm\s+|das\s+display\s+|es\s+)?(?:etwas\s+|ein\s+bisschen\s+)?dunkler(?:\s+machen)?|(?:bildschirm-?|screen\s+)?(?:helligkeit|brightness)\s+(?:runter|niedriger|down|-)|(?:turn\s+)?brightness\s+down|dimmer)$/i.test(s)) {
        return { tool: "adjust_brightness", args: { delta: -10 } };
    }

    // 8. Do Not Disturb
    m = /^(?:(?:schalte|mach(?:e)?|turn)\s+)?(?:dnd|do\s+not\s+disturb|nicht\s+stören)\s+(an|ein|einschalten|aktivieren|on|aus|ausschalten|deaktivieren|off)$/i.exec(s);
    if (m) {
        onOff = parseOnOff(m[1]);
        if (onOff !== null) return { tool: "set_dnd", args: { on: onOff } };
    }
    m = /^(aktiviere|einschalten|enable|turn\s+on|deaktiviere|ausschalten|disable|turn\s+off)\s+(?:dnd|do\s+not\s+disturb|nicht\s+stören)$/i.exec(s);
    if (m) {
        onOff = /^(?:aktiviere|einschalten|enable|turn\s+on)$/i.test(m[1]);
        return { tool: "set_dnd", args: { on: onOff } };
    }

    // 9. Bluetooth
    m = /^(?:(?:schalte|mach(?:e)?|turn)\s+)?(?:bluetooth|bt)\s+(an|ein|einschalten|aktivieren|on|aus|ausschalten|deaktivieren|off)$/i.exec(s);
    if (m) {
        onOff = parseOnOff(m[1]);
        if (onOff !== null) return { tool: "set_bluetooth", args: { on: onOff } };
    }
    m = /^(aktiviere|einschalten|enable|turn\s+on|deaktiviere|ausschalten|disable|turn\s+off)\s+(?:bluetooth|bt)$/i.exec(s);
    if (m) {
        onOff = /^(?:aktiviere|einschalten|enable|turn\s+on)$/i.test(m[1]);
        return { tool: "set_bluetooth", args: { on: onOff } };
    }

    // 10. Wi-Fi / WLAN
    m = /^(?:(?:schalte|mach(?:e)?|turn)\s+)?(?:wlan|wi-?fi)\s+(an|ein|einschalten|aktivieren|on|aus|ausschalten|deaktivieren|off)$/i.exec(s);
    if (m) {
        onOff = parseOnOff(m[1]);
        if (onOff !== null) return { tool: "set_wifi", args: { on: onOff } };
    }
    m = /^(aktiviere|einschalten|enable|turn\s+on|deaktiviere|ausschalten|disable|turn\s+off)\s+(?:wlan|wi-?fi)$/i.exec(s);
    if (m) {
        onOff = /^(?:aktiviere|einschalten|enable|turn\s+on)$/i.test(m[1]);
        return { tool: "set_wifi", args: { on: onOff } };
    }

    // 11. Reminders / open_app / focus_window / search_files (AI-PERF-002).
    // These commands are deliberately case-sensitive on their leading verb: only the exact
    // lower-case command forms are unambiguous; capitalised/question-like input stays with the router.

    // 11a. Reminders (before open_app so "open my reminders list" stays list_reminders).
    if (/^(?:was habe ich mir notiert|welche erinnerungen habe ich noch)$/.test(s)
        || /^(?:zeig(?:e)?|zeige)\s+(?:mir\s+)?(?:mal\s+)?(?:(?:meine|die|alle)\s+)?(?:(?:letzten|aktuellen|latest|recent)\s+)?(?:erinnerungen|reminders)$/.test(s)
        || /^(?:liste|list)\s+(?:mir\s+)?(?:(?:meine|die|alle)\s+)?(?:(?:letzten|aktuellen|latest|recent)\s+)?(?:erinnerungen|reminders)$/.test(s)
        || /^(?:erinnerungen|reminders)\s+(?:anzeigen|zeigen|auflisten)$/.test(s)
        || /^(?:show|list|display|open|view)\s+(?:me\s+)?(?:(?:my|the|all)\s+)?(?:latest\s+|recent\s+|last\s+)?reminders?(?:\s+list)?$/.test(s)
        || /^what are my (?:latest |recent )?reminders$/.test(s)) {
        return { tool: "list_reminders", args: {} };
    }

    var SLOT_ARTICLES = /^(?:the|my|a|an|den|das|die|dem|ein|eine|einen|einem|einer|meinen|meine|mein)\s+/i;
    var SLOT_BAD_START = /^(?:on|about|of|at|to|for|with|in|von|\u00fcber|nach|auf|an|mit|f\u00fcr|und|or)\b/i;
    var QUESTION_WORDS = /\b(?:was|wie|warum|wieso|weshalb|wann|wer|wo|wohin|woher|welch\w*|ob|what|how|why|when|who|where|which)\b/i;
    var BLOCKED_APP = /^(?:it|this|that|them|these|those|something|anything|everything|nothing|me|mich|dich|uns|etwas|irgendwas|alles|nichts|ein|eine|einen|einem|einer|irgendein\w*|licht|light|ton|sound|musik|music|radio|tv|fernseher|computer|rechner|bildschirm|screen|fenster|window|door|t\u00fcr|book|buch|box|kiste|link|url|website|mail|brief|menu|men\u00fc|download|downloads|screensaver|passwort|password|abo|email|e-mail|nachricht|message|anruf|call|das|den|die|der|dem|the|my|a|an)$/i;
    var BLOCKED_APP_WORD = /\b(?:download|screensaver|passwort|password|abo|email|e-mail|nachricht|message|installier\w*)\b/i;

    function cleanSlot(raw) {
        var v = String(raw || "").trim().replace(/^["'\u201e\u201c]+|[\"'\u201c\u201d]+$/g, "").replace(/\s+/g, " ");
        return v.replace(/[.!]+$/, "").trim();
    }

    function stripAppWord(v) {
        return v.replace(/(?:\s*-\s*|\s+)(?:fenster|window|app|anwendung|application)$/i, "").trim();
    }

    function validSlot(raw, maxWords, allowQuestionWords) {
        var v = cleanSlot(raw);
        if (!v || v.length > 60) return "";
        if (/[?!:;"<>\x00-\x1f]/.test(v)) return "";
        if (v.split(/\s+/).length > maxWords) return "";
        if (/(?:,\s*|\s+(?:und|and)\s+)/i.test(v)) return "";
        if (SLOT_ARTICLES.test(v) || SLOT_BAD_START.test(v) || BLOCKED_APP.test(v) || BLOCKED_APP_WORD.test(v)) return "";
        if (!allowQuestionWords && QUESTION_WORDS.test(v)) return "";
        return v;
    }

    function cleanSearchQuery(raw) {
        var v = cleanSlot(raw), prev, i;
        for (i = 0; i < 3; i++) {
            prev = v;
            v = v.replace(/^(?:dem\s+wort|das\s+wort|dem\s+thema|das\s+thema|the\s+word|etwas)\s+/i, "").trim();
            v = v.replace(/^(?:meinen?\s+|meine\s+)?(?:notizen|dateien|unterlagen|dokumenten|files|notes|documents|docs)\s+(?:\u00fcber|zu|nach|about|on|for)\s+/i, "").trim();
            v = v.replace(/^(?:zu|\u00fcber|nach|about|on|for|the|a|an)\s+/i, "").trim();
            if (v === prev) break;
        }
        v = cleanSlot(v);
        if (!v || v.length > 60) return "";
        if (/[?!:;"<>\x00-\x1f]/.test(v)) return "";
        if (v.split(/\s+/).length > 8) return "";
        if (QUESTION_WORDS.test(v)) return "";
        if (/(?:,\s*|\s+(?:und|and)\s+)/i.test(v)) return "";
        return v;
    }

    // 11b. Open application.
    m = /^(?:\u00f6ffne|oeffne|starte)(?:\s+mal)?\s+(?:(?:den|das|die)\s+)?(.+)$/.exec(s);
    if (m) {
        n = validSlot(stripAppWord(m[1]), 4, false);
        if (n) return { tool: "open_app", args: { name: n.charAt(0).toUpperCase() + n.slice(1) } };
        return null;
    }
    m = /^mach\s+(?:mal\s+)?(?:(?:den|das|die)\s+)?(.+?)\s+(auf|an)$/.exec(s);
    if (m) {
        n = validSlot(stripAppWord(m[1]), 4, false);
        if (n) return { tool: "open_app", args: { name: n.charAt(0).toUpperCase() + n.slice(1) } };
        return null;
    }
    m = /^(?:open|launch|start)\s+(?:up\s+)?(?:(?:the|my|a|an)\s+)?(.+)$/.exec(s);
    if (m) {
        n = validSlot(stripAppWord(m[1]), 4, false);
        if (n) return { tool: "open_app", args: { name: n.charAt(0).toUpperCase() + n.slice(1) } };
        return null;
    }

    // 11c. Focus an open window.
    var focusRaw = null;
    if ((m = /^fokussiere\s+(?:mal\s+)?(?:(?:den|das|die)\s+)?(.+)$/.exec(s))) focusRaw = m[1];
    else if ((m = /^(?:wechsle|wechsele|wechsel)\s+(?:zu|in)\s+(?:(?:den|das|die|dem)\s+)?(.+)$/.exec(s))) focusRaw = m[1];
    else if ((m = /^switch\s+(?:to|zu)\s+(?:(?:the|das|den|die)\s+)?(.+)$/.exec(s))) focusRaw = m[1];
    else if ((m = /^geh(?:e)?\s+(?:zu[mr]|in)\s+(?:(?:den|das|die|dem)\s+)?(.+)$/.exec(s))) focusRaw = m[1];
    else if ((m = /^focus\s+(?:mal\s+)?(?:(?:the|my|das|den|die)\s+)?(.+)$/.exec(s))) focusRaw = m[1];
    else if ((m = /^jump\s+to\s+(?:(?:the|my)\s+)?(.+)$/.exec(s))) focusRaw = m[1];
    else if ((m = /^bring\s+(?:(?:the|my|den|das|die)\s+)?(.+?)\s+(?:to\s+the\s+(?:front|foreground)|nach\s+vorn?e?)$/.exec(s))) focusRaw = m[1];
    else if ((m = /^hol\s+(?:(?:the|my|den|das|die)\s+)?(.+?)\s+nach\s+vorn?$/.exec(s))) focusRaw = m[1];
    else if ((m = /^mach\s+(?:(?:den|das|die)\s+)?(.+?)(?:\s*-\s*|\s+)fenster\s+aktiv$/.exec(s))) focusRaw = m[1];
    else if ((m = /^zeig(?:e)?\s+mir\s+(?:mal\s+)?(?:(?:den|das|die)\s+)?(.+)$/.exec(s))) focusRaw = m[1];
    if (focusRaw !== null) {
        n = validSlot(stripAppWord(focusRaw), 4, false);
        if (n) return { tool: "focus_window", args: { query: n } };
        return null;
    }

    // 11d. Search own notes/documents.
    var searchRaw = null;
    if ((m = /^(?:suche|such|durchsuche|durchsuch)\s+(?:mal\s+)?(?:in\s+)?(?:(?:meinen|meine|mein)\s+)?(?:(?:notizen|dateien|unterlagen|dokumenten|files)\s+)?(?:nach|\u00fcber)\s+(.+)$/.exec(s))) searchRaw = m[1];
    else if ((m = /^(?:search|look)\s+(?:in\s+)?(?:my\s+|meine[n]?\s+)?(?:notes|documents|files|docs|notizen|dateien)\s+(?:for|about|on|nach|\u00fcber|zu)\s+(.+)$/.exec(s))) searchRaw = m[1];
    else if ((m = /^finde\s+(?:mal\s+)?(?:in\s+(?:meinen|meine|mein)\s+(?:notizen|dateien|unterlagen|dokumenten|files)\s+)?(?:etwas\s+)?(?:(?:meine|meinen|mein|das|die|den)\s+)?(.+)$/.exec(s))) searchRaw = m[1];
    else if ((m = /^find\s+(?:my\s+|meine[n]?\s+)(?:documents?|notes|files|docs|notizen|dateien)\s+(?:(?:about|for|on|in|\u00fcber|zu|nach)\s+)?(.+)$/.exec(s))) searchRaw = m[1];
    if (searchRaw !== null) {
        n = cleanSearchQuery(searchRaw);
        if (n) return { tool: "search_files", args: { query: n } };
        return null;
    }

    return null;
}
