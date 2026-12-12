.pragma library

// Lock screen translations (MacLock runs as its own Quickshell config, so it keeps its own small table).
// I18n.tr("English text") returns the text in the chosen language, or the English text.

var dicts = {
    ru: {
        " more notification": " ещё уведомл.",
        " more notifications": " ещё уведомл.",
        " · Paused": " · Пауза",
        "Enter Password": "Введите пароль",
        "Enter your password to unlock": "Введите пароль для разблокировки",
        "Instrumental": "Инструментал",
        "Loading lyrics…": "Загрузка текста…",
        "No lyrics for this song": "Нет текста для этой песни",
        "Lyrics are unavailable right now": "Текст сейчас недоступен",
        "Notification": "Уведомление",
        "Timer": "Таймер",
        "Stopwatch": "Секундомер",
        "Alarm": "Будильник",
        "Done": "Готово",
        "Snooze": "Отложить",
        "Stop": "Стоп",
        "Password": "Пароль",
        "Authenticating…": "Проверка…",
        "Authentication cancelled": "Аутентификация отменена",
        "Caps Lock is on": "Caps Lock включён",
        "Try again shortly": "Повторите попытку позже",
        "Incorrect password": "Неверный пароль",
        "Authentication timed out": "Время аутентификации истекло",
        "Authentication error": "Ошибка аутентификации",
        "Not started by greetd": "Запущено не через greetd",
        "No user to log in": "Нет пользователя для входа",
        "Sleep": "Сон",
        "Restart": "Перезагрузка",
        "Shut Down": "Выключить",
        "H:mm": "H:mm",
        "ddd MMM d": "ddd, d MMM",
        "dddd, MMMM d": "dddd, d MMMM"
    },
    es: {
        " more notification": " notificación más",
        " more notifications": " notificaciones más",
        " · Paused": " · En pausa",
        "Enter Password": "Introduce la contraseña",
        "Enter your password to unlock": "Introduce tu contraseña para desbloquear",
        "Instrumental": "Instrumental",
        "Loading lyrics…": "Cargando letra…",
        "No lyrics for this song": "No hay letra para esta canción",
        "Lyrics are unavailable right now": "La letra no está disponible ahora",
        "Notification": "Notificación",
        "Timer": "Temporizador",
        "Stopwatch": "Cronómetro",
        "Alarm": "Alarma",
        "Done": "Listo",
        "Snooze": "Posponer",
        "Stop": "Detener",
        "Password": "Contraseña",
        "Authenticating…": "Autenticando…",
        "Authentication cancelled": "Autenticación cancelada",
        "Caps Lock is on": "Bloq Mayús activado",
        "Try again shortly": "Inténtalo de nuevo en un momento",
        "Incorrect password": "Contraseña incorrecta",
        "Authentication timed out": "Se agotó el tiempo de autenticación",
        "Authentication error": "Error de autenticación",
        "Not started by greetd": "No iniciado por greetd",
        "No user to log in": "No hay usuario para iniciar sesión",
        "Sleep": "Suspender",
        "Restart": "Reiniciar",
        "Shut Down": "Apagar",
        "H:mm": "H:mm",
        "ddd MMM d": "ddd d MMM",
        "dddd, MMMM d": "dddd, d MMMM"
    }
};
// the language chosen in System Settings (shell.qml sets Qt.uiLanguage), or the system locale
function code() {
    // Qt.uiLanguage can carry a region ("es_ES"); the dictionaries are keyed by language only.
    var l = Qt.uiLanguage !== "" ? Qt.uiLanguage : String(Qt.locale().name || "en");
    return String(l || "en").split(/[_-]/)[0];
}

function tr(text) {
    var d = dicts[code()];
    if (!d || typeof text !== "string")
        return text;
    var t = d[text];
    return t !== undefined ? t : text;
}

function locale() {
    return Qt.uiLanguage !== "" ? Qt.locale(Qt.uiLanguage) : Qt.locale();
}
