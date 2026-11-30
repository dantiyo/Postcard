#!/usr/bin/env python3
"""Recolor a MoveKit-style exercise clip (grey figure, white studio, red muscle
highlight) into a custom palette.

usage: recolor.py IN OUT [--crop W:H:X:Y] [--palette NAME]
"""
import argparse, subprocess, json
import numpy as np

def hx(c):
    c = c.lstrip('#'); return np.array([int(c[i:i+2], 16) for i in (0, 2, 4)]) / 255

# Gradient map: source luminance -> colour. The studio white (~0.91) maps to the
# dark background, the grey figure maps to light tones, so the body "pops".
PALETTES = {
    "navy-dark": {
        # dark studio: white backdrop -> near-black, grey body -> cool light steel
        "stops": [(0.00, "#05070B"), (0.20, "#1B2230"), (0.42, "#5F6C84"),
                  (0.60, "#C3CDDC"), (0.68, "#9AA6B9"), (0.78, "#2E3646"),
                  (0.88, "#151A23"), (1.00, "#0E1219")],
        "accent": "#FF5A1F",   # muscle highlight
        "accent_hot": "#FFC24A",
    },
    "navy-light": {
        # monotonic map: keeps original lighting exactly, just re-tinted
        "stops": [(0.00, "#0B1020"), (0.35, "#2B3A55"), (0.65, "#7E8FAA"),
                  (0.85, "#D9E0EA"), (1.00, "#F4F6FA")],
        "accent": "#E8430F",
        "accent_hot": "#FF8A3D",
    },
}

def gradient_map(L, stops):
    xs = np.array([s[0] for s in stops]); cs = np.stack([hx(s[1]) for s in stops])
    return np.stack([np.interp(L, xs, cs[:, i]) for i in range(3)], -1)

def smooth(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t)

def box_blur(x, r):
    """Separable box blur (x: HxW), applied twice ~ gaussian."""
    for _ in range(2):
        for ax in (0, 1):
            p = np.pad(x, [(r + 1, r) if a == ax else (0, 0) for a in range(2)], mode="edge")
            c = np.cumsum(p, axis=ax)
            x = (np.take(c, range(2 * r + 1, c.shape[ax]), axis=ax)
                 - np.take(c, range(0, c.shape[ax] - 2 * r - 1), axis=ax)) / (2 * r + 1)
    return x

# Colours sampled from the user's own squat render: warm-grey studio,
# matte charcoal figure, pale mint glowing muscles.
APEX = {
    "bg_top": "#9A938D", "bg_floor": "#CECCC9", "horizon": 0.62,
    "figure": [(0.00, "#17181B"), (0.30, "#303237"), (0.55, "#45474B"),
               (0.68, "#5B5C5D"), (0.80, "#78797A")],
    "mint": [(0.0, "#3C7F6B"), (0.40, "#7CC4AA"), (0.70, "#B5E3D1"), (1.0, "#DAF4E9")],
    "glow": "#8FD6BC",
}

def process_apex(f, pal=APEX):
    h, w, _ = f.shape
    L = f @ np.array([.2126, .7152, .0722])
    red = f[..., 0] - np.maximum(f[..., 1], f[..., 2])
    m = smooth(red, 0.06, 0.28)
    Lg = np.where(m > 0, (f[..., 1] + f[..., 2]) / 2, L)   # luminance with red removed
    # studio backdrop: vertical warm-grey gradient (darker wall, lighter floor)
    y = np.linspace(0, 1, h)[:, None, None]
    t = smooth(y, pal["horizon"] - 0.25, pal["horizon"] + 0.1)
    bg = hx(pal["bg_top"]) * (1 - t) + hx(pal["bg_floor"]) * t
    bg = bg * (0.80 + 0.20 * smooth(L, 0.66, 0.91))[..., None]   # keep floor shadows
    fig = gradient_map(Lg, pal["figure"])
    bw = smooth(Lg, 0.70, 0.86)[..., None]                       # 1 = backdrop
    out = fig * (1 - bw) + bg * bw
    # muscles: mint ramp driven by shading, brightened so they read as emissive
    mint = gradient_map(smooth(Lg, 0.10, 0.80) * 0.6 + 0.4, pal["mint"])
    out = out * (1 - m[..., None]) + mint * m[..., None]
    # soft glow bleeding onto nearby body (like the chest glow in the reference)
    g = np.clip(box_blur(m, max(4, w // 90)) * 1.6, 0, 1)[..., None] * (1 - bw) * 0.45
    out = out + (hx(pal["glow"]) - out) * g * (1 - m[..., None])
    return np.clip(out, 0, 1)

def process(f, pal):
    if pal == "apex": return process_apex(f)
    L = f @ np.array([.2126, .7152, .0722])
    red = f[..., 0] - np.maximum(f[..., 1], f[..., 2])
    m = smooth(red, 0.06, 0.28)[..., None]               # muscle mask
    # use luminance as if the red area were grey so the body shading continues
    base = gradient_map(np.where(m[..., 0] > 0, (f[..., 1] + f[..., 2]) / 2 * 0.95, L), pal["stops"])
    shade = smooth(L, 0.15, 0.75)[..., None]
    acc = hx(pal["accent"]) * (1 - shade) + hx(pal["accent_hot"]) * shade
    acc = acc * (0.55 + 0.6 * shade)
    out = base * (1 - m) + acc * m
    return np.clip(out, 0, 1)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inp"); ap.add_argument("out")
    ap.add_argument("--crop"); ap.add_argument("--palette", default="apex")
    a = ap.parse_args()
    pal = "apex" if a.palette == "apex" else PALETTES[a.palette]
    vf = [f"crop={a.crop}"] if a.crop else []
    info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v",
        "-show_entries", "stream=width,height,r_frame_rate", "-of", "json", a.inp],
        capture_output=True, text=True).stdout)["streams"][0]
    w, h = (map(int, a.crop.split(":")[:2]) if a.crop else (info["width"], info["height"]))
    fps = info["r_frame_rate"]
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-i", a.inp] + (["-vf", ",".join(vf)] if vf else [])
                           + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{w}x{h}", "-r", fps, "-i", "-", "-c:v", "libx264", "-crf", "18",
                            "-pix_fmt", "yuv420p", "-movflags", "+faststart", a.out], stdin=subprocess.PIPE)
    n = w * h * 3
    while True:
        buf = dec.stdout.read(n)
        if len(buf) < n: break
        f = np.frombuffer(buf, np.uint8).reshape(h, w, 3) / 255.0
        enc.stdin.write((process(f, pal) * 255 + 0.5).astype(np.uint8).tobytes())
    enc.stdin.close(); enc.wait(); dec.wait()

if __name__ == "__main__":
    main()
