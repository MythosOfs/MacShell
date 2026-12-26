.pragma library

// Deduplicates LiveWall video decoders across monitors per host role:
// at most one LiveWall per (role, video) pair owns an active MediaPlayer at any time.
// Distinct roles (e.g. "bar", "dock", "widgets", "desktop", "settings") never starve
// each other on the same desktop, while multi-monitor instances of the same role share
// a single decoder lease (preferring the primary/preferred monitor and handing off
// immediately when paused, unloaded, or destroyed).

var buckets = []; // Array<{ key: string, items: Array<LiveWall> }>

function makeKey(role, video) {
    if (!video) return "";
    return String(role || "") + "\u0000" + String(video);
}

function _findBucketIndex(key) {
    for (var i = 0; i < buckets.length; i++) {
        if (buckets[i].key === key) return i;
    }
    return -1;
}

function _isPlayingCandidate(item) {
    return !!(item && item.active && !item.unloaded && !item.paused);
}

function _isWarmCandidate(item) {
    return !!(item && item.active && !item.unloaded);
}

function _better(a, b, currentOwner) {
    if (!b) return true;
    var na = Number(a.priority), nb = Number(b.priority);
    var pa = isFinite(na) ? na : 0, pb = isFinite(nb) ? nb : 0;
    if (pa !== pb) return pa > pb;
    var fa = !!a.preferred, fb = !!b.preferred;
    if (fa !== fb) return fa;
    if (a === currentOwner) return true;
    if (b === currentOwner) return false;
    return false;
}

function _elect(key) {
    if (!key) return;
    var bIdx = _findBucketIndex(key);
    if (bIdx < 0) return;
    var list = buckets[bIdx].items;
    if (!list || list.length === 0) {
        buckets.splice(bIdx, 1);
        return;
    }
    var currentOwner = null;
    for (var i = 0; i < list.length; i++) {
        if (list[i] && list[i].ownsDecoder) { currentOwner = list[i]; break; }
    }
    var winner = null;
    // Pass 1: prefer active, unpaused consumers
    for (var j = 0; j < list.length; j++) {
        var it = list[j];
        if (!_isPlayingCandidate(it)) continue;
        if (_better(it, winner, currentOwner)) winner = it;
    }
    // Pass 2: if nobody is actively playing, let the current paused-but-not-unloaded owner keep its warm decoder
    if (!winner && _isWarmCandidate(currentOwner)) {
        winner = currentOwner;
    }
    for (var k = 0; k < list.length; k++) {
        var item = list[k];
        if (!item) continue;
        var shouldOwn = (item === winner);
        if (item.ownsDecoder !== shouldOwn) item.ownsDecoder = shouldOwn;
    }
}

function register(item, key) {
    if (!item || !key) return;
    var bIdx = _findBucketIndex(key);
    var list;
    if (bIdx < 0) {
        list = [];
        buckets.push({ key: key, items: list });
    } else {
        list = buckets[bIdx].items;
    }
    if (list.indexOf(item) < 0) list.push(item);
    _elect(key);
}

function unregister(item, key) {
    if (!item) return;
    if (key) {
        var bIdx = _findBucketIndex(key);
        if (bIdx >= 0) {
            var list = buckets[bIdx].items;
            var idx = list.indexOf(item);
            if (idx >= 0) list.splice(idx, 1);
            if (item.ownsDecoder) item.ownsDecoder = false;
            _elect(key);
            return;
        }
    }
    for (var k = buckets.length - 1; k >= 0; k--) {
        var b = buckets[k];
        var i = b.items.indexOf(item);
        if (i >= 0) {
            b.items.splice(i, 1);
            if (item.ownsDecoder) item.ownsDecoder = false;
            _elect(b.key);
        }
    }
}

function sync(item, oldKey, newKey) {
    if (!item) return;
    if (oldKey && oldKey !== newKey) {
        unregister(item, oldKey);
    }
    if (newKey) {
        register(item, newKey);
    } else if (item.ownsDecoder) {
        item.ownsDecoder = false;
    }
}

function activeDecoderCount(roleOrKey, video) {
    if (video !== undefined) {
        var k = makeKey(roleOrKey, video);
        var bIdx = _findBucketIndex(k);
        if (bIdx < 0) return 0;
        var list = buckets[bIdx].items;
        var n = 0;
        for (var i = 0; i < list.length; i++) if (list[i] && list[i].ownsDecoder) n++;
        return n;
    }
    if (roleOrKey !== undefined) {
        var bIdx2 = _findBucketIndex(roleOrKey);
        if (bIdx2 < 0) return 0;
        var list2 = buckets[bIdx2].items;
        var n2 = 0;
        for (var j = 0; j < list2.length; j++) if (list2[j] && list2[j].ownsDecoder) n2++;
        return n2;
    }
    var total = 0;
    for (var m = 0; m < buckets.length; m++) total += activeDecoderCount(buckets[m].key);
    return total;
}
