#!/usr/bin/env python3
"""Read image metadata as JSON (Pillow first, exiv2 fallback). Local files only, no network."""
import json
import os
import subprocess
import sys


def _rational(v):
    try:
        if isinstance(v, tuple) and len(v) == 2 and v[1]:
            return v[0] / v[1]
        return float(v)
    except Exception:
        return None


def _fmt_float(v, digits=1):
    try:
        return round(float(v), digits)
    except Exception:
        return None


def _gps_deg(vals, ref):
    try:
        d, m, s = (_rational(x) for x in vals)
        if d is None or m is None or s is None:
            return None
        deg = d + m / 60.0 + s / 3600.0
        if ref in ("S", "W"):
            deg = -deg
        return round(deg, 6)
    except Exception:
        return None


def with_pillow(path):
    from PIL import Image, ExifTags

    out = {}
    with Image.open(path) as im:
        out["width"], out["height"] = im.size
        out["format"] = im.format or ""
        out["mode"] = im.mode or ""
        out["animated"] = bool(getattr(im, "is_animated", False))
        frames = getattr(im, "n_frames", 1)
        if frames and frames > 1:
            out["frames"] = int(frames)
        exif = im.getexif()
        if exif:
            names = ExifTags.TAGS
            gps_ifd = {}
            try:
                gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
            except Exception:
                gps_ifd = {}
            for k, v in exif.items():
                name = names.get(k)
                if name == "GPSInfo":
                    continue
                if name == "DateTime":
                    out["date"] = str(v)
                elif name == "Orientation":
                    out["orientation"] = int(v) if isinstance(v, (int, float)) else v
                elif name == "Make":
                    out["make"] = str(v).strip("\x00 ")
                elif name == "Model":
                    out["model"] = str(v).strip("\x00 ")
                elif name == "Software":
                    out["software"] = str(v).strip("\x00 ")
            for k, v in gps_ifd.items():
                gname = ExifTags.GPSTAGS.get(k)
                if gname == "GPSLatitude":
                    out["_lat"] = v
                elif gname == "GPSLatitudeRef":
                    out["_latref"] = str(v)
                elif gname == "GPSLongitude":
                    out["_lon"] = v
                elif gname == "GPSLongitudeRef":
                    out["_lonref"] = str(v)
            if "_lat" in out:
                lat = _gps_deg(out.pop("_lat"), out.pop("_latref", "N"))
                if lat is not None:
                    out["gpsLat"] = lat
            if "_lon" in out:
                lon = _gps_deg(out.pop("_lon"), out.pop("_lonref", "E"))
                if lon is not None:
                    out["gpsLon"] = lon
            try:
                sub = exif.get_ifd(0x8769)
            except Exception:
                sub = {}
            for k, v in sub.items():
                name = names.get(k)
                if name == "ExposureTime":
                    r = _rational(v)
                    if r:
                        out["exposure"] = ("1/" + str(int(round(1 / r)))) if r < 1 else (str(_fmt_float(r, 2)) + " s")
                elif name == "FNumber":
                    f = _rational(v)
                    if f:
                        out["aperture"] = "f/" + str(_fmt_float(f, 1)).rstrip("0").rstrip(".")
                elif name == "ISOSpeedRatings" or name == "PhotographicSensitivity":
                    try:
                        out["iso"] = int(v[0] if isinstance(v, (list, tuple)) else v)
                    except Exception:
                        pass
                elif name == "FocalLength":
                    f = _rational(v)
                    if f:
                        out["focal"] = str(_fmt_float(f, 1)).rstrip("0").rstrip(".") + " mm"
                elif name == "LensModel":
                    out["lens"] = str(v).strip("\x00 ")
                elif name == "DateTimeOriginal":
                    out["date"] = str(v).strip("\x00 ")
    return out


def exiv2_meta(path):
    out = {}
    try:
        res = subprocess.run(["exiv2", "-pa", "--", path], capture_output=True, text=True, timeout=5)
    except Exception:
        return out
    if res.returncode != 0:
        return out
    tags = {}
    for line in res.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 3:
            tags[parts[0]] = parts[2].strip()
    mapping = {
        "Exif.Photo.ExposureTime": "exposure",
        "Exif.Photo.FNumber": "aperture",
        "Exif.Photo.ISOSpeedRatings": "iso",
        "Exif.Photo.FocalLength": "focal",
        "Exif.Image.Make": "make",
        "Exif.Image.Model": "model",
        "Exif.Image.Software": "software",
        "Exif.Image.DateTime": "date",
        "Exif.Photo.DateTimeOriginal": "date",
        "Exif.Photo.LensModel": "lens",
        "Exif.Image.Orientation": "orientation",
    }
    for tag, key in mapping.items():
        if tag in tags and key not in out:
            out[key] = tags[tag]
    return out


def main(argv):
    if len(argv) < 2:
        print(json.dumps({"ok": False, "error": "usage: exif-info.py <file>"}))
        return 2
    path = os.path.realpath(argv[1])
    if not os.path.isfile(path):
        print(json.dumps({"ok": False, "error": "not a file"}))
        return 1
    try:
        size = os.path.getsize(path)
    except OSError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 1
    data = {"ok": True, "path": path, "name": os.path.basename(path), "bytes": size}
    err = None
    try:
        data.update(with_pillow(path))
    except Exception as e:
        err = str(e)
    if "width" not in data:
        try:
            meta = exiv2_meta(path)
            data.update(meta)
            if "width" not in data:
                res = subprocess.run(["identify", "-format", "%w %h %m", "--", path],
                                     capture_output=True, text=True, timeout=5)
                if res.returncode == 0:
                    p = res.stdout.strip().split()
                    if len(p) >= 2:
                        data["width"], data["height"] = int(p[0]), int(p[1])
                    if len(p) >= 3:
                        data["format"] = p[2]
        except Exception as e:
            err = err or str(e)
    if "width" not in data:
        data["ok"] = False
        data["error"] = err or "could not read image"
        print(json.dumps(data, ensure_ascii=False))
        return 1
    print(json.dumps(data, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
