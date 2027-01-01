#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dock 分隔符工坊 — 本地 Web GUI + Dock 分隔符后端。

原理：为每条分隔线生成一个极小的后台 .app（LSUIElement，运行即退出），
图标是一张透明底、竖向渐变圆角线条的 .icns。把这个 .app 作为普通 file-tile
放进 com.apple.dock 的 persistent-apps 数组，Dock 就会把它当作可见图标渲染，
并且可以像普通应用图标一样在 Dock 里自由拖动排序。
"""
import json
import math
import os
import plistlib
import random
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
SEP_DIR = BASE / "separators"
BACKUP_DIR = BASE / "backups"
ASSET_DIR = BASE / "assets"
TEST_DIR = BASE / "test"
STATE_FILE = SEP_DIR / "state.json"
LOG_DIR = BASE / "run"
PID_FILE = LOG_DIR / "server.pid"

HOST = "127.0.0.1"
PORT = 8765
HTTPD = None

SEP_BUNDLE_PREFIX = "com.local.dockseparator."
DEFAULT_LABEL = "分隔符"
ICON_MODE = 6  # 6 = pure-Python rendered icon + Finder custom icon + per-revision bundle id + fresh GUID
PAD_TILE_TYPES = ("small-spacer-tile", "spacer-tile", "flex-spacer-tile")
MAX_SPACING = 2.0  # extra spacing per side, in icon widths (half-icon steps)
SEP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
APPLY_LOCK = threading.Lock()

ICON_SPECS = [
    (16, "icon_16x16.png"),
    (32, "icon_16x16@2x.png"),
    (32, "icon_32x32.png"),
    (64, "icon_32x32@2x.png"),
    (128, "icon_128x128.png"),
    (256, "icon_128x128@2x.png"),
    (256, "icon_256x256.png"),
    (512, "icon_256x256@2x.png"),
    (512, "icon_512x512.png"),
    (1024, "icon_512x512@2x.png"),
]

DEFAULT_STYLE = {
    "top": "#FFAE3C",
    "bottom": "#FF5A45",
    "width": 3.2,
    "height": 0.72,
    "radius": 1.0,
    "glow": 2.4,
    "opacity": 1.0,
    "spacing": 0.0,
}


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


def norm_hex(value, default):
    if isinstance(value, str):
        s = value.strip()
        if re.fullmatch(r"#[0-9a-fA-F]{6}", s):
            return s.upper()
    return default


def norm_style(raw):
    if not isinstance(raw, dict):
        raw = {}

    def number(key, lo, hi, default):
        try:
            x = float(raw.get(key, default))
        except (TypeError, ValueError):
            x = default
        if x != x:  # NaN
            x = default
        return round(clamp(x, lo, hi), 4)

    spacing = number("spacing", 0.0, MAX_SPACING, DEFAULT_STYLE["spacing"])
    return {
        "top": norm_hex(raw.get("top"), DEFAULT_STYLE["top"]),
        "bottom": norm_hex(raw.get("bottom"), DEFAULT_STYLE["bottom"]),
        "width": number("width", 0.8, 8.0, DEFAULT_STYLE["width"]),
        "height": number("height", 0.25, 1.0, DEFAULT_STYLE["height"]),
        "radius": number("radius", 0.0, 1.0, DEFAULT_STYLE["radius"]),
        "glow": number("glow", 0.0, 12.0, DEFAULT_STYLE["glow"]),
        "opacity": number("opacity", 0.1, 1.0, DEFAULT_STYLE["opacity"]),
        "spacing": round(round(spacing * 2) / 2, 1),
    }


PRESETS = [
    {
        "name": "橙红 · 参考",
        "style": norm_style({"top": "#FFAE3C", "bottom": "#FF5A45", "width": 3.2, "height": 0.72, "glow": 2.4}),
    },
    {
        "name": "系统原生",
        "style": norm_style({"top": "#FFFFFF", "bottom": "#FFFFFF", "width": 1.0, "height": 1.0, "radius": 0.0, "glow": 0.0, "opacity": 0.45}),
    },
    {
        "name": "日落金",
        "style": norm_style({"top": "#FFE08A", "bottom": "#FF8A2A", "width": 3.2, "height": 0.72, "glow": 2.6}),
    },
    {
        "name": "冰蓝",
        "style": norm_style({"top": "#9BE8FF", "bottom": "#3B82F6", "width": 3.2, "height": 0.72, "glow": 2.6}),
    },
    {
        "name": "极光青",
        "style": norm_style({"top": "#8CFFE0", "bottom": "#1FD1A5", "width": 3.2, "height": 0.72, "glow": 2.6}),
    },
    {
        "name": "玫瑰粉",
        "style": norm_style({"top": "#FFB4D8", "bottom": "#F0508C", "width": 3.2, "height": 0.72, "glow": 2.6}),
    },
    {
        "name": "象牙白",
        "style": norm_style({"top": "#FFFFFF", "bottom": "#B9C0CC", "width": 2.8, "height": 0.70, "glow": 2.0}),
    },
]


# ---------------------------------------------------------------------------
# icon rendering
# ---------------------------------------------------------------------------

def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _png_chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def write_png(width, height, rgba):
    """Write 8-bit RGBA bytes to a PNG using only the standard library."""
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )


def render_icon_rgba(style, size=256):
    """Analytic renderer for the rounded gradient line + glow (no Pillow)."""
    st = norm_style(style)
    n = int(size)
    top_rgb = hex_to_rgb(st["top"])
    bottom_rgb = hex_to_rgb(st["bottom"])
    scale = n / 54.0

    line_w = max(0.8, st["width"] * scale)
    line_h = max(1.0, min(float(n), st["height"] * n))
    cx = n / 2.0
    cy = n / 2.0
    hw = min(line_w, float(n)) / 2.0
    hh = line_h / 2.0
    radius = min(hw, hh) * st["radius"]
    bx = hw - radius
    by = hh - radius
    y0 = cy - hh
    opacity = st["opacity"]
    glow_sigma = st["glow"] * scale * 0.75
    use_glow = glow_sigma > 0.3

    buf = bytearray(n * n * 4)
    idx = 0
    sqrt = math.sqrt
    exp = math.exp
    for py in range(n):
        y = py + 0.5
        t = (y - y0) / line_h
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        cr = int(round(top_rgb[0] + (bottom_rgb[0] - top_rgb[0]) * t))
        cg = int(round(top_rgb[1] + (bottom_rgb[1] - top_rgb[1]) * t))
        cb = int(round(top_rgb[2] + (bottom_rgb[2] - top_rgb[2]) * t))
        dy = abs(y - cy) - by
        for px in range(n):
            x = px + 0.5
            dx = abs(x - cx) - bx
            if dx > 0.0:
                if dy > 0.0:
                    dist = sqrt(dx * dx + dy * dy) - radius
                else:
                    dist = dx - radius
            elif dy > 0.0:
                dist = dy - radius
            else:
                dist = (dx if dx > dy else dy) - radius

            cov = 0.5 - dist
            if cov < 0.0:
                cov = 0.0
            elif cov > 1.0:
                cov = 1.0
            a_line = opacity * cov
            a_glow = 0.0
            if use_glow:
                if dist <= 0.0:
                    gm = 0.82
                else:
                    z = dist / glow_sigma
                    gm = 0.82 * exp(-0.5 * z * z) if z < 3.6 else 0.0
                a_glow = opacity * gm
            a = a_line + a_glow * (1.0 - a_line)
            if a > 0.0:
                av = int(a * 255.0 + 0.5)
                if av > 255:
                    av = 255
                buf[idx] = cr
                buf[idx + 1] = cg
                buf[idx + 2] = cb
                buf[idx + 3] = av
            idx += 4
    return bytes(buf)


def render_icon_png(style, size=256):
    rgba = render_icon_rgba(style, size)
    return write_png(size, size, rgba)


def make_iconset(master_png, iconset_dir):
    """Build an .iconset directory from a master PNG using macOS sips."""
    master_png = Path(master_png)
    iconset_dir = Path(iconset_dir)
    iconset_dir.mkdir(parents=True, exist_ok=True)
    sips = shutil.which("sips") or "/usr/bin/sips"
    for sz, name in ICON_SPECS:
        out = iconset_dir / name
        p = subprocess.run([sips, "-z", str(sz), str(sz), str(master_png), "--out", str(out)], capture_output=True)
        if p.returncode != 0:
            raise RuntimeError("生成图标尺寸失败: " + p.stderr.decode("utf-8", "replace").strip())
        if not out.exists():
            raise RuntimeError("生成图标尺寸失败: 未输出 " + name)


# ---------------------------------------------------------------------------
# Dock config helpers
# ---------------------------------------------------------------------------

def export_dock_raw():
    p = subprocess.run(["/usr/bin/defaults", "export", "com.apple.dock", "-"], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("读取 Dock 配置失败: " + p.stderr.decode("utf-8", "replace").strip())
    return p.stdout


def load_dock():
    return plistlib.loads(export_dock_raw())


def backup_dock(raw):
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = BACKUP_DIR / ("dock-%s.plist" % stamp)
    n = 2
    while target.exists():
        target = BACKUP_DIR / ("dock-%s-%d.plist" % (stamp, n))
        n += 1
    target.write_bytes(raw)
    backups = sorted(BACKUP_DIR.glob("dock-*.plist"))
    for old in backups[:-25]:
        try:
            old.unlink()
        except OSError:
            pass
    return target.name


def import_dock(d):
    TEST_DIR.mkdir(parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".dock-import-", suffix=".plist", dir=str(TEST_DIR))
    os.close(fd)
    try:
        Path(path).write_bytes(plistlib.dumps(d, fmt=plistlib.FMT_XML))
        p = subprocess.run(["/usr/bin/defaults", "import", "com.apple.dock", path], capture_output=True)
        if p.returncode != 0:
            raise RuntimeError("写入 Dock 配置失败: " + p.stderr.decode("utf-8", "replace").strip())
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    subprocess.run(["/usr/bin/killall", "Dock"], capture_output=True)
    time.sleep(2.0)


# ---------------------------------------------------------------------------
# state + separator bundle building
# ---------------------------------------------------------------------------

def load_state():
    data = {}
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text("utf-8"))
        except Exception:
            data = {}
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("separators"), dict):
        data["separators"] = {}
    return data


def save_state(state):
    SEP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, STATE_FILE)


def compile_dummy_binary():
    """Compile a tiny AppKit agent that quits immediately after check-in.

    A bare C binary launched through LaunchServices can stay parked in the
    launcher's startup handshake; running NSApplication briefly and exiting
    makes the icon click a no-op within ~100ms and avoids a lingering app.
    """
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    bin_path = ASSET_DIR / "DockSeparatorAppBin"
    if not bin_path.exists():
        src = ASSET_DIR / "dummy_app.swift"
        if not src.exists():
            src.write_text(
                "import AppKit\n"
                "let app = NSApplication.shared\n"
                "app.setActivationPolicy(.prohibited)\n"
                "DispatchQueue.main.async { exit(0) }\n"
                "app.run()\n",
                "utf-8",
            )
        p = subprocess.run(["/usr/bin/swiftc", "-O", "-o", str(bin_path), str(src)], capture_output=True)
        if p.returncode != 0:
            raise RuntimeError("编译占位程序失败（需要 Xcode Command Line Tools：xcode-select --install）: " + p.stderr.decode("utf-8", "replace"))
        os.chmod(bin_path, 0o755)
    return bin_path


def compile_seticon_binary():
    """Compile a tiny helper that sets a Finder custom icon via NSWorkspace.

    On macOS 26+ (Tahoe and later) .app icons with transparent pixels get
    wrapped in a system squircle plate. A Finder custom icon bypasses that
    behavior, so after building the bundle we assign our transparent line
    artwork through NSWorkspace.setIcon().
    """
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    bin_path = ASSET_DIR / "SetFileIcon"
    if not bin_path.exists():
        src = ASSET_DIR / "seticon.swift"
        if not src.exists():
            src.write_text(
                "import AppKit\n"
                "import Foundation\n"
                "let args = CommandLine.arguments\n"
                "if args.count < 3 { exit(64) }\n"
                "guard let img = NSImage(contentsOfFile: args[1]) else { exit(65) }\n"
                "let ok = NSWorkspace.shared.setIcon(img, forFile: args[2], options: [])\n"
                "exit(ok ? 0 : 1)\n",
                "utf-8",
            )
        p = subprocess.run(["/usr/bin/swiftc", "-O", "-o", str(bin_path), str(src)], capture_output=True)
        if p.returncode != 0:
            raise RuntimeError("编译图标设置工具失败（需要 Xcode Command Line Tools：xcode-select --install）: " + p.stderr.decode("utf-8", "replace"))
        os.chmod(bin_path, 0o755)
    return bin_path


def build_separator_bundle(sep_id, rev, style):
    dummy = compile_dummy_binary()
    vdir = SEP_DIR / sep_id / ("v%d" % rev)
    if vdir.exists():
        shutil.rmtree(vdir)
    app = vdir / "DockSeparator.app"
    (app / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Resources").mkdir(parents=True, exist_ok=True)

    exe = app / "Contents" / "MacOS" / "DockSeparator"
    shutil.copy2(dummy, exe)
    os.chmod(exe, 0o755)

    master_png = vdir / "icon_master.png"
    master_png.write_bytes(render_icon_png(style, 512))
    iconset = vdir / "SeparatorIcon.iconset"
    make_iconset(master_png, iconset)
    icns = app / "Contents" / "Resources" / "SeparatorIcon.icns"
    p = subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(icns)], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("生成 icns 失败: " + p.stderr.decode("utf-8", "replace"))
    shutil.rmtree(iconset, ignore_errors=True)

    info = {
        "CFBundleDevelopmentRegion": "zh_CN",
        "CFBundleDisplayName": DEFAULT_LABEL,
        "CFBundleExecutable": "DockSeparator",
        "CFBundleIconFile": "SeparatorIcon",
        "CFBundleIdentifier": "%s%s.r%d" % (SEP_BUNDLE_PREFIX, sep_id, rev),
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": DEFAULT_LABEL,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": str(rev),
        "LSBackgroundOnly": True,
        "LSUIElement": True,
        "LSMinimumSystemVersion": "12.0",
    }
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(info, f)

    # Finder 自定义图标：macOS 26+ 用来自定义图标绕过透明图标的灰色圆角底板；
    # 旧系统上如果失败也保留普通 icns 即可正常显示。
    try:
        seticon = compile_seticon_binary()
        p = subprocess.run([str(seticon), str(master_png), str(app)], capture_output=True)
        if p.returncode != 0:
            sys.stderr.write("[warn] Finder 自定义图标设置失败，回退到普通 icns：%s\n" % p.stderr.decode("utf-8", "replace").strip())
    except Exception as e:
        sys.stderr.write("[warn] 无法设置 Finder 自定义图标，回退到普通 icns：%s\n" % e)
    try:
        master_png.unlink()
    except OSError:
        pass
    return app


# ---------------------------------------------------------------------------
# tile inspection
# ---------------------------------------------------------------------------

def sep_id_from_entry(entry):
    if not isinstance(entry, dict):
        return None
    td = entry.get("tile-data") or {}
    bid = td.get("bundle-identifier") or ""
    if isinstance(bid, str):
        m = re.search(r"(?:^|\.)dockseparator\.([a-z0-9][a-z0-9_-]{0,40})(?:\.r\d+)?$", bid.strip().lower())
        if m:
            sid = m.group(1)
            if sid == "test":
                return "sep-main"  # legacy prototype migration
            if SEP_ID_RE.fullmatch(sid):
                return sid
    file_data = td.get("file-data") or {}
    url = file_data.get("_CFURLString") if isinstance(file_data, dict) else ""
    if url:
        try:
            parsed_url = urllib.parse.urlparse(url)
            raw_path = urllib.parse.unquote(parsed_url.path) if parsed_url.scheme == "file" else urllib.parse.unquote(url)
            path = Path(raw_path).resolve()
            rel = path.relative_to(SEP_DIR.resolve())
            if rel.parts and SEP_ID_RE.fullmatch(rel.parts[0].lower()):
                return rel.parts[0].lower()
        except Exception:
            pass
    return None


def entry_uid(entry, idx):
    if isinstance(entry, dict) and entry.get("GUID") is not None:
        return "guid:%s" % entry.get("GUID")
    td = (entry.get("tile-data") or {}) if isinstance(entry, dict) else {}
    return "idx:%d:%s:%s" % (idx, entry.get("tile-type", "") if isinstance(entry, dict) else "", td.get("file-label", ""))


def make_tile_entry(guid, sep_id, app_path, rev):
    return {
        "GUID": int(guid),
        "tile-data": {
            "bundle-identifier": "%s%s.r%d" % (SEP_BUNDLE_PREFIX, sep_id, rev),
            "dock-extra": False,
            "file-data": {
                "_CFURLString": app_path.resolve().as_uri() + "/",
                "_CFURLStringType": 15,
            },
            "file-label": DEFAULT_LABEL,
            "file-mod-date": 0,
            "file-type": 41,
            "is-beta": False,
            "parent-mod-date": 0,
        },
        "tile-type": "file-tile",
    }


def random_guid():
    return random.SystemRandom().randrange(1000000000, 4294967295)


def make_pad_entries(spacing):
    """Build native blank Dock spacer tiles for extra spacing per side."""
    half_units = int(round(float(spacing or 0) * 2))
    if half_units <= 0:
        return []
    full = half_units // 2
    half = half_units % 2
    pads = [{"tile-data": {}, "tile-type": "spacer-tile"} for _ in range(full)]
    pads.extend([{"tile-data": {}, "tile-type": "small-spacer-tile"} for _ in range(half)])
    return pads


def read_items(dock, state):
    items = []
    for idx, entry in enumerate(dock.get("persistent-apps", [])):
        if entry.get("tile-type") in PAD_TILE_TYPES:
            continue
        sid = sep_id_from_entry(entry)
        if sid:
            rec = state.get("separators", {}).get(sid) or {}
            style = norm_style(rec.get("style", DEFAULT_STYLE))
            items.append({
                "kind": "separator",
                "uid": "sep:%s" % sid,
                "id": sid,
                "label": DEFAULT_LABEL,
                "style": style,
            })
            continue
        td = entry.get("tile-data") or {}
        tile_type = entry.get("tile-type")
        if tile_type == "file-tile":
            label = td.get("file-label") or ""
            if not label:
                url = (td.get("file-data") or {}).get("_CFURLString", "")
                label = Path(urllib.parse.unquote(url).rstrip("/")).stem or "应用"
            items.append({"kind": "app", "uid": entry_uid(entry, idx), "label": label})
        else:
            label = td.get("file-label") or ("空白占位符" if "spacer" in str(tile_type) else str(tile_type or "占位符"))
            items.append({"kind": "other", "uid": entry_uid(entry, idx), "label": label})
    return items


def get_state():
    state = load_state()
    dock = load_dock()
    return {
        "items": read_items(dock, state),
        "presets": PRESETS,
        "default_style": DEFAULT_STYLE,
    }


def safe_rmtree_within(path, root):
    try:
        rp = Path(path).resolve()
        rr = Path(root).resolve()
        if rp == rr or rr not in rp.parents:
            return
        if rp.exists():
            shutil.rmtree(rp, ignore_errors=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------

def apply_config(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("无效的配置数据")

    with APPLY_LOCK:
        raw = export_dock_raw()
        dock = plistlib.loads(raw)
        apps = dock.get("persistent-apps", [])
        state = load_state()
        old_seps = state.get("separators", {})

        cur_sep_entries = {}
        cur_other_by_uid = {}
        cur_other_list = []
        for idx, entry in enumerate(apps):
            sid = sep_id_from_entry(entry)
            if sid:
                cur_sep_entries[sid] = entry
            else:
                if entry.get("tile-type") in PAD_TILE_TYPES:
                    continue
                uid = entry_uid(entry, idx)
                cur_other_by_uid[uid] = entry
                cur_other_list.append((uid, entry))

        sep_entries = {}
        new_state_seps = {}
        old_paths_to_delete = []
        order_tokens = []  # ('sep', sid) or ('uid', uid)

        for pit in payload["items"]:
            if not isinstance(pit, dict):
                continue
            kind = pit.get("kind")
            if kind == "separator":
                sid = str(pit.get("id") or "").strip().lower()
                if not SEP_ID_RE.fullmatch(sid):
                    raise ValueError("分隔符 ID 不合法: %r" % (sid,))
                if sid in sep_entries:
                    continue
                style = norm_style(pit.get("style"))
                rec = old_seps.get(sid) if isinstance(old_seps.get(sid), dict) else {}
                old_rev = int(rec.get("rev", 0) or 0)
                old_rel = rec.get("bundle_rel") or ""
                old_style = rec.get("style")
                existing = cur_sep_entries.get(sid)

                reuse = False
                if existing is not None and old_rel and old_style is not None and rec.get("icon_mode") == ICON_MODE:
                    try:
                        if norm_style(old_style) == style:
                            bundle = (BASE / old_rel).resolve()
                            if bundle.exists() and (bundle / "Contents" / "Info.plist").exists():
                                url = (existing.get("tile-data") or {}).get("file-data", {}).get("_CFURLString", "")
                                if url:
                                    parsed_url = urllib.parse.urlparse(url)
                                    if parsed_url.scheme == "file":
                                        url_path = Path(urllib.parse.unquote(parsed_url.path)).resolve()
                                        if url_path == bundle:
                                            reuse = True
                    except Exception:
                        reuse = False

                if reuse:
                    entry = existing
                    new_rec = {
                        "rev": old_rev,
                        "style": style,
                        "bundle_rel": old_rel,
                        "bundle_id": "%s%s.r%d" % (SEP_BUNDLE_PREFIX, sid, old_rev),
                        "icon_mode": ICON_MODE,
                    }
                else:
                    max_v = old_rev
                    sep_dir = SEP_DIR / sid
                    if sep_dir.exists():
                        for child in sep_dir.iterdir():
                            m = re.fullmatch(r"v(\d+)", child.name)
                            if m:
                                max_v = max(max_v, int(m.group(1)))
                    rev = max_v + 1
                    app_path = build_separator_bundle(sid, rev, style)
                    rel = app_path.resolve().relative_to(BASE.resolve()).as_posix()
                    # 换用新的 GUID，避免 Dock 按 tile GUID 复用旧的图标缓存（白底板）
                    entry = make_tile_entry(random_guid(), sid, app_path, rev)
                    new_rec = {
                        "rev": rev,
                        "style": style,
                        "bundle_rel": rel,
                        "bundle_id": "%s%s.r%d" % (SEP_BUNDLE_PREFIX, sid, rev),
                        "icon_mode": ICON_MODE,
                    }
                    if old_rel and old_rel != rel:
                        old_paths_to_delete.append((sid, old_rel))
                sep_entries[sid] = entry
                new_state_seps[sid] = new_rec
                order_tokens.append(("sep", sid))
            else:
                uid = str(pit.get("uid") or "")
                if uid and uid in cur_other_by_uid:
                    order_tokens.append(("uid", uid))

        # Rebuild persistent-apps in requested order; preserve any entries that
        # were not included in the payload (e.g. Dock changed concurrently).
        ordered = []
        used_uids = set()
        added_sids = set()
        for token_type, value in order_tokens:
            if token_type == "sep":
                if value in added_sids:
                    continue
                added_sids.add(value)
                spacing = new_state_seps[value]["style"].get("spacing", 0.0)
                ordered.extend(make_pad_entries(spacing))
                ordered.append(sep_entries[value])
                ordered.extend(make_pad_entries(spacing))
            else:
                if value in used_uids:
                    continue
                used_uids.add(value)
                ordered.append(cur_other_by_uid[value])
        for uid, entry in cur_other_list:
            if uid not in used_uids:
                used_uids.add(uid)
                ordered.append(entry)

        dock["persistent-apps"] = ordered
        backup_name = backup_dock(raw)
        import_dock(dock)
        save_state({"separators": new_state_seps})

        # cleanup old bundles after the new Dock config is live
        new_rels = {rec["bundle_rel"] for rec in new_state_seps.values()}
        for sid, old_rel in old_paths_to_delete:
            if old_rel in new_rels:
                continue
            old_app = BASE / old_rel
            safe_rmtree_within(old_app.parent, SEP_DIR)
        for old_sid in list(old_seps.keys()):
            if old_sid not in new_state_seps:
                safe_rmtree_within(SEP_DIR / old_sid, SEP_DIR)

        result = get_state()
        result["backup"] = backup_name
        return result


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "DockSeparatorStudio/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), fmt % args))
        sys.stderr.flush()

    def _send(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def do_GET(self):
        try:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path in ("/", "/index.html"):
                html = (BASE / "ui.html").read_bytes()
                self._send(200, html, "text/html; charset=utf-8")
            elif parsed.path == "/api/state":
                self._json(200, get_state())
            elif parsed.path == "/api/preview":
                q = urllib.parse.parse_qs(parsed.query)
                raw = {k: q.get(k, [""])[0] for k in ("top", "bottom", "width", "height", "radius", "glow", "opacity")}
                self._send(200, render_icon_png(raw, 256), "image/png")
            elif parsed.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            else:
                self._json(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            self._json(500, {"error": str(e)})

    def do_POST(self):
        try:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/api/shutdown":
                self._json(200, {"ok": True, "message": "服务已停止，Dock 分隔线不受影响"})

                def _shutdown_later():
                    time.sleep(0.2)
                    if HTTPD is not None:
                        HTTPD.shutdown()
                    else:
                        os._exit(0)

                threading.Thread(target=_shutdown_later, daemon=True).start()
                return
            if parsed.path != "/api/apply":
                self._json(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > 2 * 1024 * 1024:
                raise ValueError("请求体无效")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            self._json(200, apply_config(payload))
        except Exception as e:
            traceback.print_exc()
            self._json(500, {"error": str(e)})


def already_running():
    try:
        with socket.create_connection((HOST, PORT), timeout=0.4):
            return True
    except OSError:
        return False


def write_pid_file():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        PID_FILE.write_text(str(os.getpid()), "utf-8")
    except OSError:
        pass


def remove_pid_file():
    try:
        if PID_FILE.exists() and PID_FILE.read_text("utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink()
    except OSError:
        pass


def stop_running():
    """Stop the local studio server only. Never touches Dock or separator apps."""
    try:
        req = urllib.request.Request(
            "http://%s:%d/api/shutdown" % (HOST, PORT), data=b"", method="POST"
        )
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            resp.read()
    except Exception:
        pass

    for _ in range(25):
        if not already_running():
            break
        time.sleep(0.12)

    if already_running():
        # Fallback for older server instances or stuck requests: terminate only
        # a PID that is verifiably our server.py process.
        try:
            pid = int(PID_FILE.read_text("utf-8").strip())
            cmd = subprocess.run(
                ["/bin/ps", "-o", "command=", "-p", str(pid)], capture_output=True
            ).stdout.decode("utf-8", "replace")
            if "server.py" in cmd:
                os.kill(pid, signal.SIGTERM)
                for _ in range(20):
                    if not already_running():
                        break
                    time.sleep(0.12)
        except Exception:
            pass

    if already_running():
        print("停止失败：端口 %d 仍有服务在监听" % PORT)
        return 1

    try:
        if PID_FILE.exists():
            PID_FILE.unlink()
    except OSError:
        pass
    print("工坊服务已停止（端口 %d 已关闭）；Dock 分隔线不受影响。" % PORT)
    return 0


def main():
    global HTTPD
    if "--stop" in sys.argv:
        return stop_running()
    ensure = "--ensure" in sys.argv
    if already_running():
        if ensure:
            print("already running")
            return 0
        print("端口 %d 已被占用（可能工坊已在运行）" % PORT)
        return 1
    try:
        httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        if ensure and already_running():
            return 0
        raise
    httpd.daemon_threads = True
    HTTPD = httpd
    write_pid_file()

    def _handle_term(signum, frame):
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _handle_term)
        signal.signal(signal.SIGINT, _handle_term)
    except Exception:
        pass

    print("Dock 分隔符工坊: http://%s:%d/" % (HOST, PORT), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
        remove_pid_file()
        HTTPD = None
    print("工坊服务已停止（端口 %d 已关闭）；Dock 分隔线不受影响。" % PORT, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
