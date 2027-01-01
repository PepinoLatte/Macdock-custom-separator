#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the two launcher .app bundles for the current project path."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server  # noqa: E402


def rounded_rect_dist(x, y, cx, cy, hw, hh, r):
    qx = abs(x - cx) - (hw - r)
    qy = abs(y - cy) - (hh - r)
    if qx > 0.0:
        if qy > 0.0:
            import math
            return math.sqrt(qx * qx + qy * qy) - r
        return qx - r
    if qy > 0.0:
        return qy - r
    return (qx if qx > qy else qy) - r


def composite_over(dst, src, n):
    for i in range(n * n):
        k = i * 4
        sa = src[k + 3] / 255.0
        if sa <= 0.0:
            continue
        da = dst[k + 3] / 255.0
        oa = sa + da * (1.0 - sa)
        if oa <= 0.0:
            continue
        for c in range(3):
            dst[k + c] = int(round((src[k + c] * sa + dst[k + c] * da * (1.0 - sa)) / oa))
        dst[k + 3] = int(round(oa * 255.0))


def make_squircle_bg(n):
    buf = bytearray(n * n * 4)
    cx = cy = n / 2.0
    half = n / 2.0 - n * 0.045
    r = n * 0.22
    top = (44, 46, 56)
    bot = (20, 21, 26)
    idx = 0
    for py in range(n):
        y = py + 0.5
        t = py / max(1, n - 1)
        cr = int(round(top[0] + (bot[0] - top[0]) * t))
        cg = int(round(top[1] + (bot[1] - top[1]) * t))
        cb = int(round(top[2] + (bot[2] - top[2]) * t))
        for px in range(n):
            x = px + 0.5
            d = rounded_rect_dist(x, y, cx, cy, half, half, r)
            cov = 0.5 - d
            if cov > 0.0:
                if cov > 1.0:
                    cov = 1.0
                a = int(round(cov * 255.0))
                # subtle light inner border
                if d > -n * 0.014:
                    mix = 0.16 * cov
                    cr2 = int(round(cr * (1 - mix) + 255 * mix))
                    cg2 = int(round(cg * (1 - mix) + 255 * mix))
                    cb2 = int(round(cb * (1 - mix) + 255 * mix))
                else:
                    cr2, cg2, cb2 = cr, cg, cb
                buf[idx] = cr2
                buf[idx + 1] = cg2
                buf[idx + 2] = cb2
                buf[idx + 3] = a
            idx += 4
    return buf


def make_launcher_icon(n=256):
    buf = make_squircle_bg(n)
    line = bytearray(server.render_icon_rgba(
        {"top": "#FFB23E", "bottom": "#FF5A45", "width": 4.0, "height": 0.62,
         "radius": 1.0, "glow": 3.0, "opacity": 1.0}, n))
    composite_over(buf, line, n)
    return bytes(buf)


def make_stop_icon(n=256):
    import math
    buf = make_squircle_bg(n)
    cx = cy = n / 2.0
    half = n * 0.17
    r = n * 0.045
    sigma = n * 0.04
    idx = 0
    for py in range(n):
        y = py + 0.5
        for px in range(n):
            x = px + 0.5
            d = rounded_rect_dist(x, y, cx, cy, half, half, r)
            cov = 0.5 - d
            if cov < 0.0:
                cov = 0.0
            elif cov > 1.0:
                cov = 1.0
            a_line = cov
            if d <= 0.0:
                gm = 0.62
            else:
                z = d / sigma
                gm = 0.62 * math.exp(-0.5 * z * z) if z < 3.4 else 0.0
            a = a_line + gm * (1.0 - a_line)
            if a > 0.0:
                da = buf[idx + 3] / 255.0
                oa = a + da * (1.0 - a)
                if oa > 0.0:
                    for c, sc in enumerate((255, 92, 70)):
                        buf[idx + c] = int(round((sc * a + buf[idx + c] * da * (1.0 - a)) / oa))
                    buf[idx + 3] = int(round(oa * 255.0))
            idx += 4
    return bytes(buf)


def build_icns(rgba, tmp, size=256):
    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    master = tmp / "master.png"
    master.write_bytes(server.write_png(size, size, rgba))
    iconset = tmp / "AppIcon.iconset"
    server.make_iconset(master, iconset)
    icns = tmp / "applet.icns"
    p = subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(icns)], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("iconutil failed: " + p.stderr.decode("utf-8", "replace"))
    return icns


def applescript_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def launcher_script(root, py):
    base = str(root)
    log_path = str(root / "run" / "server.log")
    return (
        "on run\n"
        "\tset basePath to %s\n"
        "\tset pyPath to %s\n"
        "\tset logPath to %s\n"
        "\tdo shell script \"mkdir -p \" & quoted form of (basePath & \"/run\") & \" && cd \" & quoted form of basePath & \" && (nohup \" & quoted form of pyPath & \" \" & quoted form of (basePath & \"/server.py\") & \" --ensure >> \" & quoted form of logPath & \" 2>&1 < /dev/null &)\"\n"
        "\tdelay 0.7\n"
        "\topen location \"http://127.0.0.1:8765/\"\n"
        "end run\n"
    ) % (applescript_str(base), applescript_str(py), applescript_str(log_path))


def stop_script(root, py):
    base = str(root)
    return (
        "on run\n"
        "\tset basePath to %s\n"
        "\tset pyPath to %s\n"
        "\ttry\n"
        "\t\tdo shell script quoted form of pyPath & \" \" & quoted form of (basePath & \"/server.py\") & \" --stop\"\n"
        "\t\tdisplay notification \"8765 端口已关闭，Dock 分隔线继续正常显示。\" with title \"Dock 分隔符工坊已停止\"\n"
        "\ton error errMsg\n"
        "\t\tdisplay dialog \"停止失败：\" & errMsg buttons {\"好\"} default button 1 with icon caution\n"
        "\tend try\n"
        "end run\n"
    ) % (applescript_str(base), applescript_str(py))


def build_app(app_path, script_text, icns, tmp):
    if app_path.exists():
        shutil.rmtree(app_path)
    script_file = tmp / (app_path.stem + ".applescript")
    script_file.write_text(script_text, "utf-8")
    p = subprocess.run(["/usr/bin/osacompile", "-o", str(app_path), str(script_file)], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("osacompile failed: " + p.stderr.decode("utf-8", "replace"))
    res = app_path / "Contents" / "Resources"
    if res.exists():
        shutil.copy2(icns, res / "applet.icns")
    subprocess.run(["/usr/bin/codesign", "--force", "--deep", "-s", "-", str(app_path)], capture_output=True)
    print("built:", app_path)


def main():
    py = sys.executable or "/usr/bin/python3"
    (ROOT / "run").mkdir(exist_ok=True)
    for tool in ("swiftc", "iconutil", "sips", "osacompile"):
        if not (shutil.which(tool) or Path("/usr/bin/" + tool).exists()):
            raise SystemExit("缺少系统工具 %s，请先安装 Xcode Command Line Tools：xcode-select --install" % tool)
    with tempfile.TemporaryDirectory(dir=str(ROOT), prefix=".build-") as td:
        tmp = Path(td)
        launcher_icns = build_icns(make_launcher_icon(), tmp / "launcher")
        stop_icns = build_icns(make_stop_icon(), tmp / "stop")
        build_app(ROOT / "Dock分隔符工坊.app", launcher_script(ROOT, py), launcher_icns, tmp)
        build_app(ROOT / "停止工坊.app", stop_script(ROOT, py), stop_icns, tmp)


if __name__ == "__main__":
    main()
