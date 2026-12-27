#!/bin/sh
# Set the MacShell wallpaper: a picture (awww) or an animated one (video → mpvpaper on every monitor).
#   macshell-setwall.sh <file>        apply it
#   macshell-setwall.sh --restore     re-apply the saved animated wallpaper at login (no-op if none)
#   macshell-setwall.sh --stop        end the animated wallpaper and forget it
#   macshell-setwall.sh --prepare <video>   only build the cached files (thumbnail frame + optimized copy)
# Prints the still image the Liquid Glass should refract (the picture itself, or a frame grabbed from the video).
# The current animated wallpaper is remembered in ~/.config/macshell/wallpaper-video (MacLock reads it too).
#
# Performance: videos are never played as-is. A 4K/60 fps clip decoded twice (one per monitor) cost ~45% CPU and
# could wake the NVIDIA GPU. Each video gets a cached copy sized to the largest monitor at 30 fps (H.264, decoded
# on the Intel iGPU via VA-API): ~5% CPU. The copy is built once in the background; the still frame shows meanwhile.
state="$HOME/.config/macshell/wallpaper-video"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/macshell"
mkdir -p "$HOME/.config/macshell" "$cache/frames" "$cache/anim"

# Intel render node (never the NVIDIA one, so the dGPU can stay asleep)
igpu=""
for n in /dev/dri/renderD*; do
    [ "$(basename "$(readlink -f "/sys/class/drm/$(basename "$n")/device/driver")")" = i915 ] && { igpu="$n"; break; }
    [ "$(basename "$(readlink -f "/sys/class/drm/$(basename "$n")/device/driver")")" = xe ] && { igpu="$n"; break; }
done
MPV_OPTS="no-audio loop-file=inf profile=fast panscan=1.0 hwdec=vaapi${igpu:+ vaapi-device=$igpu} vd-lavc-threads=2 framedrop=vo"

is_video() { case "$(printf %s "$1" | tr 'A-Z' 'a-z')" in *.mp4|*.webm|*.mkv|*.mov|*.m4v) return 0 ;; esac; return 1; }
# cache key: path + mtime + size + inode, so a replaced file with the same mtime is not served from the old cache
# (one stat instead of three: same "path:mtime:size:inode" string, so existing cache keys stay valid)
key_of() { _st=$(stat -c '%Y:%s:%i' -- "$1" 2>/dev/null) || _st="::"; printf '%s:%s' "$1" "$_st" | md5sum | cut -c1-16; }
# absolute, canonical path: relative paths and a leading '-' must not reach ffmpeg as an option
abs_path() { readlink -f -- "$1" 2>/dev/null || printf '%s' "$1"; }

frame_for() {
    out="$cache/frames/$(key_of "$1").png"
    if [ ! -s "$out" ]; then
        tmp="${out%.png}.tmp.$$.png"
        (
            trap 'rm -f "$tmp"' EXIT INT TERM HUP
            ffmpeg -loglevel error -y -ss 1 -i "$1" -frames:v 1 -f image2 "$tmp" </dev/null \
                || ffmpeg -loglevel error -y -i "$1" -frames:v 1 -f image2 "$tmp" </dev/null \
                || exit 1
            [ -s "$tmp" ] || exit 1
            mv -f "$tmp" "$out"
        ) || rm -f "$tmp"
    fi
    printf '%s' "$out"
}

# small looping preview for the pickers (animated WebP: no video player needed inside the shell)
preview_for() {
    k=$(key_of "$1"); mkdir -p "$cache/thumbs"
    t="$cache/thumbs/$k.jpg"; w="$cache/thumbs/$k.webp"
    if [ ! -s "$t" ]; then
        tmp="${t%.jpg}.tmp.$$.jpg"
        (
            trap 'rm -f "$tmp"' EXIT INT TERM HUP
            ffmpeg -loglevel error -y -ss 1 -i "$1" -frames:v 1 -vf "scale=480:-2" "$tmp" </dev/null \
                || ffmpeg -loglevel error -y -i "$1" -frames:v 1 -vf "scale=480:-2" "$tmp" </dev/null \
                || exit 1
            [ -s "$tmp" ] || exit 1
            mv -f "$tmp" "$t"
        ) || rm -f "$tmp"
    fi
    if [ ! -s "$w" ]; then
        tmp="${w%.webp}.tmp.$$.webp"
        (
            trap 'rm -f "$tmp"' EXIT INT TERM HUP
            nice -n 15 ffmpeg -loglevel error -y -t 4 -i "$1" -an -vf "fps=12,scale=360:-2:flags=lanczos" \
                -c:v libwebp_anim -lossless 0 -q:v 60 -loop 0 "$tmp" </dev/null || exit 1
            [ -s "$tmp" ] || exit 1
            mv -f "$tmp" "$w"
        ) || rm -f "$tmp"
    fi
}

# low-res looping animated WebP of the whole clip: what the Liquid Glass (widgets) refracts — it's blurred anyway,
# so 480 px at 15 fps is plenty, and an image needs no video player inside the shell
glass_for() {
    k=$(key_of "$1"); g="$cache/anim/$k-glass.webp"
    if [ ! -s "$g" ]; then
        # only build (and replace) when it is missing: an existing valid WebP must never be clobbered by a stale .part
        tmp="$g.part.$$.webp"
        nice -n 15 ionice -c3 ffmpeg -loglevel error -y -i "$1" -an -vf "fps=15,scale=480:-2:flags=bilinear" \
            -c:v libwebp_anim -lossless 0 -q:v 45 -compression_level 3 -loop 0 "$tmp" </dev/null \
            && [ -s "$tmp" ] && mv -f "$tmp" "$g" || rm -f "$tmp"
    fi
    printf '%s' "$g"
}

# width of the widest monitor in physical pixels (no /scale — a fractional scale must not shrink the copy),
# accounting for a rotated output where the visible width is the mode height
target_width() {
    w=$(hyprctl -j monitors 2>/dev/null | jq '[.[] | (if (.transform % 2) == 1 then .height else .width end)] | max | floor' 2>/dev/null)
    case "$w" in ''|null|*[!0-9]*) w=1920 ;; esac
    [ "$w" -lt 1280 ] && w=1280
    printf '%s' "$w"
}

# optimized copy: largest-monitor width, 30 fps, H.264, keyframe every 2 s.
# Concurrent callers (--prepare, the picker, the background build) serialize on a per-file flock and only publish a
# copy that ffprobe confirms is complete, so a half-written .mp4 can never become the wallpaper.
anim_for() {
    tw=$(target_width)
    k=$(key_of "$1")
    out="$cache/anim/$k-$tw.mp4"
    if [ ! -s "$out" ]; then
        lock="$cache/anim/$k-$tw.lock"
        if [ -L "$lock" ]; then
            printf '%s' "$1"
            return
        fi
        (
            flock 9
            [ -s "$out" ] && exit 0
            tmp="$out.part.$$.mp4"
            if nice -n 15 ionice -c3 ffmpeg -loglevel error -y -i "$1" -an \
                -vf "scale='min($tw,iw)':-2:flags=lanczos,fps=30" \
                -c:v libx264 -preset faster -crf 21 -pix_fmt yuv420p -g 60 -movflags +faststart -f mp4 "$tmp" </dev/null \
                && ffprobe -v error -select_streams v:0 -show_entries stream=codec_type -of csv=p=0 "$tmp" 2>/dev/null | grep -q video; then
                mv -f "$tmp" "$out"
            else
                rm -f "$tmp"
            fi
        ) 9>"$lock"
    fi
    [ -s "$out" ] || { printf '%s' "$1"; return; }
    printf '%s' "$out"
}

awww_ready() {
    awww query >/dev/null 2>&1 && return 0
    pgrep -x awww-daemon >/dev/null || { setsid awww-daemon 9>&- >/dev/null 2>&1 & }
    for _ in 1 2 3 4 5 6 7 8 9 10; do awww query >/dev/null 2>&1 && return 0; sleep 0.3; done
    return 1
}

supfile="$cache/wallsup.pid"
stop_video() {
    # the supervisor runs in its own process group (setsid): stop the whole group, nothing else.
    # The pidfile can be stale after a crash + PID reuse, so only kill it when it is a number and really our
    # supervisor (comm "sh") or still owns an mpvpaper; otherwise leave the unrelated group alone.
    g=""
    if [ -f "$supfile" ]; then
        g=$(cat "$supfile" 2>/dev/null)
        case "$g" in
            ''|*[!0-9]*|0*) g="" ;;
            *)
                if { cat "/proc/$g/cmdline" 2>/dev/null | tr '\0' ' ' | grep -q 'macshell-wallsupervisor\.sh'; } \
                    || pgrep -g "$g" -x mpvpaper >/dev/null 2>&1; then
                    kill -TERM -- "-$g" 2>/dev/null
                else
                    g=""
                fi
                ;;
        esac
        rm -f "$supfile"
    fi
    [ -n "$g" ] || return 0
    # mpvpaper can ignore SIGTERM (and a Game Mode SIGSTOP blocks it): wake it, ask, then force it — but only the
    # players of OUR supervisor group. `pkill -x mpvpaper` also killed mpvpaper instances the user started
    # themselves.
    for p in $(pgrep -g "$g" -x mpvpaper 2>/dev/null); do
        kill -CONT "$p" 2>/dev/null; kill -TERM "$p" 2>/dev/null
    done
    for _ in 1 2 3 4 5; do
        [ -n "$(pgrep -g "$g" -x mpvpaper 2>/dev/null)" ] || break
        sleep 0.1
    done
    for p in $(pgrep -g "$g" -x mpvpaper 2>/dev/null); do kill -KILL "$p" 2>/dev/null; done
    return 0
}

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

# keeps mpvpaper running for as long as this video is the chosen wallpaper (restarts it if it crashes) and follows
# monitor hotplug, so a newly attached monitor gets its own player and a removed one leaves no corpse behind
start_video() {
    src="$1"; play="$2"
    stop_video
    # a late call for an older video must never start (and later kill) the supervisor of the newer pick
    [ "$(cat "$state" 2>/dev/null)" = "$src" ] || return 0
    printf '%s\n' "$play" > "$HOME/.config/macshell/wallpaper-video-play"     # the optimized copy (MacLock plays this one)
    # one supervised mpvpaper per monitor, each with an IPC socket: MacShell pauses a monitor's video while windows
    # cover it (or the screen is locked) and resumes it when the desktop shows again — no decoding nobody can see
    outs=$(hyprctl -j monitors 2>/dev/null | jq -r '.[].name' 2>/dev/null); [ -n "$outs" ] || outs=ALL
    if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -d "$XDG_RUNTIME_DIR" ]; then
        run="$XDG_RUNTIME_DIR"
    else
        run="${XDG_STATE_HOME:-$HOME/.local/state}/macshell"
        mkdir -p "$run" && chmod 700 "$run" || return 1
    fi
    log="$cache/wallsup.log"
    # a new wallpaper retries every monitor. A monitor that is covered right now stays paused; MacShell only reports
    # changes, so its marker must survive. Markers of unplugged monitors go.
    rm -f "$run"/macshell-mpv-*.gaveup
    for pf in "$run"/macshell-mpv-*.paused; do
        o=${pf##*/macshell-mpv-}; o=${o%.paused}
        case " $(printf %s "$outs" | tr '\n' ' ') " in *" $o "*|" ALL ") ;; *) rm -f "$pf" ;; esac
    done
    # shellcheck disable=SC2086 # $outs is an intentional list of monitor names
    setsid sh "$here/macshell-wallsupervisor.sh" "$src" "$play" "$state" "$MPV_OPTS" "$supfile" "$run" "$log" $outs \
        9>&- >/dev/null 2>&1 </dev/null &
}

# serialize the check -> stop_video -> start_video section of concurrent setwall calls. Takes the lock on
# fd 9 of the calling subshell; start_video closes fd 9 for the supervisor, so the lock never outlives the section.
wall_lock() {
    command -v flock >/dev/null 2>&1 || return 0
    if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -d "$XDG_RUNTIME_DIR" ]; then
        _lr="$XDG_RUNTIME_DIR"
    else
        _lr="${XDG_STATE_HOME:-$HOME/.local/state}/macshell"
        mkdir -p "$_lr" && chmod 700 "$_lr" || return 0
    fi
    if [ -L "$_lr/macshell-setwall.lock" ]; then
        echo "refusing symlinked lock: $_lr/macshell-setwall.lock" >&2
        exit 1
    fi
    exec 9>"$_lr/macshell-setwall.lock" && flock 9
}

# end the video for good: no login restore, and only the players of our own supervisor
forget_video() (
    wall_lock
    rm -f "$state" "$HOME/.config/macshell/wallpaper-video-play" "$HOME/.config/macshell/wallpaper-video-glass"
    stop_video
)

case "$1" in
    --stop) forget_video || exit 1; exit 0 ;;
    --prepare) f="$2"; [ -f "$f" ] && is_video "$f" && { f=$(abs_path "$f"); preview_for "$f"; frame_for "$f" >/dev/null; a=$(anim_for "$f"); glass_for "$a" >/dev/null; }; exit 0 ;;
    --restore)
        [ -f "$state" ] || exit 0
        f=$(cat "$state")
        [ -f "$f" ] || { rm -f "$state"; exit 0; } ;;
    *) f="$1" ;;
esac
f=$(abs_path "$f")
[ -f "$f" ] || { echo "no such file: $f" >&2; exit 1; }

if is_video "$f"; then
    # claim the choice before the slow frame grab: whoever picks something later finds, and overrules, it
    wall_lock
    tmp_state="$state.tmp.$$"
    printf '%s\n' "$f" > "$tmp_state" && mv -f "$tmp_state" "$state" || rm -f "$tmp_state"
    exec 9>&-
    still=$(frame_for "$f")
    wall_lock
    [ "$(cat "$state" 2>/dev/null)" = "$f" ] || exit 0          # another wallpaper was picked meanwhile
    # the frame goes up first, so there is never a black flash and the glass has something to refract right away
    awww_ready && [ -s "$still" ] && awww img "$still" --transition-type grow --transition-duration 0.8 >/dev/null 2>&1
    exec 9>&-
    printf '%s\n' "$still"
    # build the optimized copy in the background (only the first time), then play it
    (
        play=$(anim_for "$f")
        wall_lock
        [ "$(cat "$state" 2>/dev/null)" = "$f" ] || exit 0      # another wallpaper was picked meanwhile
        start_video "$f" "$play"
        exec 9>&-                                               # release the lock before the slow glass build
        g=$(glass_for "$play")
        [ "$(cat "$state" 2>/dev/null)" = "$f" ] && [ -s "$g" ] && printf '%s\n' "$g" > "$HOME/.config/macshell/wallpaper-video-glass"
    ) >/dev/null 2>&1 </dev/null &
else
    forget_video || exit 1
    awww_ready && awww img "$f" --transition-type grow --transition-duration 0.9 >/dev/null 2>&1
    printf '%s\n' "$f"
fi
