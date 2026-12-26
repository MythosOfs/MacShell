#!/usr/bin/env python3
"""Return synchronized lyrics from the optional syncedlyrics providers."""
import json
import os
import sys
import threading

TOTAL_BUDGET = 10.0


def main():
    if len(sys.argv) != 3 or not sys.argv[1].strip():
        return
    found = []

    def fetch():
        try:
            import syncedlyrics

            text = syncedlyrics.search(
                f"{sys.argv[2]} {sys.argv[1]}".strip(),
                synced_only=True,
                providers=["Musixmatch", "NetEase", "Megalobiz"],
            )
        except Exception:
            return
        if text:
            found.append({"syncedLyrics": text})

    worker = threading.Thread(target=fetch, daemon=True)
    worker.start()
    worker.join(TOTAL_BUDGET)
    if found:
        print(json.dumps(found[0]), flush=True)
    if worker.is_alive():
        os._exit(0)


if __name__ == "__main__":
    main()
