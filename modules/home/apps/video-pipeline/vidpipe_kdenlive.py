#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "vidpipe"


def load_defaults() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "palette": {
            "base": "#0d0e11",
            "mantle": "#131418",
            "surface0": "#18191e",
            "surface1": "#27282f",
            "border": "#27282f",
            "accent": "#4c50bc",
            "text": "#e6e6ea",
            "subtext0": "#b5b7c0",
            "font": "JetBrainsMono Nerd Font",
        }
    }
    cfg_file = CONF_DIR / "defaults.json"
    if cfg_file.is_file():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                defaults.update(loaded)
        except Exception:
            pass
    return defaults


def hex_to_rgba_tuple(hex_color: str, alpha: int = 255) -> str:
    h = hex_color.lstrip("#")
    if len(h) == 6:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return f"{r},{g},{b},{alpha}"
    return f"230,230,234,{alpha}"


def hex_to_mlt_color(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    if len(h) == 6:
        return f"0x{h.lower()}ff"
    return "0x0d0e11ff"


def hex_to_ass_bgr(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    if len(h) == 6:
        r, g, b = h[0:2], h[2:4], h[4:6]
        return f"&H{alpha:02X}{b.upper()}{g.upper()}{r.upper()}"
    return "&H00EAE6E6"


def sec_to_frames(sec: float, fps: float) -> int:
    return max(0, int(round(sec * fps)))


def frames_to_tc(frames: int, fps: float) -> str:
    frames = max(0, int(frames))
    ms_total = int(round((frames * 1000.0) / fps))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def add_prop(parent: ET.Element, name: str, value: Any) -> ET.Element:
    p = ET.SubElement(parent, "property", {"name": name})
    p.text = str(value)
    return p


def detect_kdenlive_version() -> str:
    try:
        res = subprocess.run(
            ["kdenlive", "--version"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        m = re.search(r"(\d+\.\d+\.\d+)", res.stdout or res.stderr or "")
        if m:
            return m.group(1)
    except Exception:
        pass
    return "25.08.0"


def apply_drop_ranges(
    segments: list[dict[str, Any]],
    drops: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not drops:
        return segments

    intervals = sorted(
        (float(d["start"]), float(d["end"]))
        for d in drops
        if float(d.get("end", 0)) > float(d.get("start", 0))
    )
    if not intervals:
        return segments

    kept: list[dict[str, Any]] = []
    clean_cursor = 0.0
    for seg in segments:
        s0, s1 = float(seg["clean_start"]), float(seg["clean_end"])
        src0 = float(seg["src_start"])
        cur = s0
        for ds, de in intervals:
            if de <= cur:
                continue
            if ds >= s1:
                break
            if ds - cur > 0.15:
                dur = ds - cur
                kept.append({
                    "src_start": round(src0 + (cur - s0), 3),
                    "src_end": round(src0 + (ds - s0), 3),
                    "clean_start": round(clean_cursor, 3),
                    "clean_end": round(clean_cursor + dur, 3),
                    "duration": round(dur, 3),
                })
                clean_cursor += dur
            cur = max(cur, de)
        if s1 - cur > 0.15:
            dur = s1 - cur
            kept.append({
                "src_start": round(src0 + (cur - s0), 3),
                "src_end": round(src0 + (s1 - s0), 3),
                "clean_start": round(clean_cursor, 3),
                "clean_end": round(clean_cursor + dur, 3),
                "duration": round(dur, 3),
            })
            clean_cursor += dur
    return kept


def resolve_zoom_target(
    zoom: dict[str, Any],
    cursor_events: list[dict[str, Any]],
    src_mid: float,
) -> tuple[float, float]:
    presets = {
        "center": (0.5, 0.5),
        "top-left": (0.25, 0.25),
        "top-right": (0.75, 0.25),
        "bottom-left": (0.25, 0.75),
        "bottom-right": (0.75, 0.75),
        "left": (0.28, 0.5),
        "right": (0.72, 0.5),
    }
    tgt = zoom.get("target", "center")
    if isinstance(tgt, (list, tuple)) and len(tgt) == 2:
        return max(0.0, min(1.0, float(tgt[0]))), max(0.0, min(1.0, float(tgt[1])))
    if isinstance(tgt, str) and tgt in presets:
        return presets[tgt]
    if tgt == "cursor" and cursor_events:
        mid_ms = src_mid * 1000.0
        nearest = min(cursor_events, key=lambda e: abs(float(e.get("t_ms", 0)) - mid_ms))
        if abs(float(nearest.get("t_ms", 0)) - mid_ms) < 5000:
            return float(nearest["x"]), float(nearest["y"])
    return 0.5, 0.5


def build_qtblend_rect_keyframes(
    clip_in_f: int,
    clip_out_f: int,
    clip_clean_start: float,
    clip_clean_end: float,
    width: int,
    height: int,
    fps: float,
    base_scale: float,
    zooms: list[dict[str, Any]],
    cursor_events: list[dict[str, Any]],
    segments: list[dict[str, Any]],
) -> str:
    bw = int(round(width * base_scale))
    bh = int(round(height * base_scale))
    bx = int(round((width - bw) / 2.0))
    by = int(round((height - bh) / 2.0))
    base_rect = f"{bx} {by} {bw} {bh} 1.000000"

    kf: list[tuple[int, str, str]] = [(clip_in_f, "", base_rect)]

    ease_frames = max(6, int(round(0.32 * fps)))
    for z in zooms:
        zs = float(z["start"])
        ze = float(z["end"])
        if ze <= clip_clean_start or zs >= clip_clean_end:
            continue

        z_scale = max(1.05, min(3.0, float(z.get("scale", 1.6))))
        local_s = max(0.0, zs - clip_clean_start)
        local_e = min(clip_clean_end - clip_clean_start, ze - clip_clean_start)
        if local_e - local_s < 0.4:
            continue

        f_s = clip_in_f + sec_to_frames(local_s, fps)
        f_e = min(clip_out_f, clip_in_f + sec_to_frames(local_e, fps))
        f_in_done = min(f_e, f_s + ease_frames)
        f_out_start = max(f_in_done, f_e - ease_frames)

        src_mid = float(segments[0]["src_start"]) if segments else 0.0
        for seg in segments:
            if seg["clean_start"] <= (zs + ze) / 2.0 <= seg["clean_end"]:
                src_mid = seg["src_start"] + ((zs + ze) / 2.0 - seg["clean_start"])
                break

        cx, cy = resolve_zoom_target(z, cursor_events, src_mid)
        zw = int(round(width * z_scale))
        zh = int(round(height * z_scale))
        zx = max(width - zw, min(0, int(round(width / 2.0 - cx * zw))))
        zy = max(height - zh, min(0, int(round(height / 2.0 - cy * zh))))
        zoom_rect = f"{zx} {zy} {zw} {zh} 1.000000"

        if f_s > clip_in_f:
            kf.append((f_s, "", base_rect))
        kf.append((f_in_done, "i=", zoom_rect))
        if f_out_start > f_in_done:
            kf.append((f_out_start, "", zoom_rect))
        if f_e > f_out_start:
            kf.append((f_e, "i=", base_rect))

    dedup: dict[int, tuple[str, str]] = {}
    for frame_num, mode, val in sorted(kf, key=lambda x: x[0]):
        dedup[frame_num] = (mode, val)

    return ";".join(f"{fn}{mode}={val}" for fn, (mode, val) in sorted(dedup.items()))


def make_chapter_title_xml(
    title: str,
    width: int,
    height: int,
    dur_frames: int,
    palette: dict[str, str],
) -> str:
    font = palette.get("font", "JetBrainsMono Nerd Font")
    card_bg = hex_to_rgba_tuple(palette.get("mantle", "#131418"), 235)
    accent = hex_to_rgba_tuple(palette.get("accent", "#4c50bc"), 255)
    text_col = hex_to_rgba_tuple(palette.get("text", "#e6e6ea"), 255)

    card_w = min(int(width * 0.62), 1180)
    card_h = 150
    card_x = (width - card_w) // 2
    card_y = (height - card_h) // 2

    root = ET.Element(
        "kdenlivetitle",
        {
            "duration": str(dur_frames),
            "out": str(max(1, dur_frames - 1)),
            "width": str(width),
            "height": str(height),
            "LC_NUMERIC": "C",
        },
    )

    bg_item = ET.SubElement(root, "item", {"z-index": "1", "type": "QGraphicsRectItem"})
    pos = ET.SubElement(bg_item, "position", {"x": str(card_x), "y": str(card_y)})
    ET.SubElement(pos, "transform", {"zoom": "100"}).text = "1,0,0,0,1,0,0,0,1"
    ET.SubElement(
        bg_item,
        "content",
        {
            "rect": f"0,0,{card_w},{card_h}",
            "penwidth": "2",
            "pencolor": accent,
            "brushcolor": card_bg,
        },
    )

    bar_item = ET.SubElement(root, "item", {"z-index": "2", "type": "QGraphicsRectItem"})
    pos_b = ET.SubElement(bar_item, "position", {"x": str(card_x), "y": str(card_y)})
    ET.SubElement(pos_b, "transform", {"zoom": "100"}).text = "1,0,0,0,1,0,0,0,1"
    ET.SubElement(
        bar_item,
        "content",
        {
            "rect": f"0,0,10,{card_h}",
            "penwidth": "0",
            "pencolor": accent,
            "brushcolor": accent,
        },
    )

    txt_item = ET.SubElement(root, "item", {"z-index": "3", "type": "QGraphicsTextItem"})
    pos_t = ET.SubElement(txt_item, "position", {"x": str(card_x + 44), "y": str(card_y + 42)})
    ET.SubElement(pos_t, "transform").text = "1,0,0,0,1,0,0,0,1"
    t_content = ET.SubElement(
        txt_item,
        "content",
        {
            "font": font,
            "font-pixel-size": "52",
            "font-weight": "75",
            "font-italic": "0",
            "font-underline": "0",
            "letter-spacing": "0",
            "font-color": text_col,
            "font-outline": "0",
            "font-outline-color": "0,0,0,255",
            "shadow": "1;#99000000;4;2;3",
            "alignment": "1",
            "box-width": str(card_w - 80),
            "box-height": "72",
        },
    )
    t_content.text = title

    ET.SubElement(root, "startviewport", {"rect": f"0,0,{width},{height}"})
    ET.SubElement(root, "endviewport", {"rect": f"0,0,{width},{height}"})
    ET.SubElement(root, "background", {"color": "0,0,0,0"})
    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode")


def make_punchline_title_xml(
    text: str,
    width: int,
    height: int,
    dur_frames: int,
    palette: dict[str, str],
    dim_bg: bool = True,
) -> str:
    """Minimal plain monospace punchline overlay (zero cards/decorations)."""
    font = palette.get("font", "JetBrainsMono Nerd Font")
    text_col = hex_to_rgba_tuple(palette.get("text", "#e6e6ea"), 255)
    scrim_col = hex_to_rgba_tuple(palette.get("base", "#0d0e11"), 205 if dim_bg else 0)

    root = ET.Element(
        "kdenlivetitle",
        {
            "duration": str(dur_frames),
            "out": str(max(1, dur_frames - 1)),
            "width": str(width),
            "height": str(height),
            "LC_NUMERIC": "C",
        },
    )

    if dim_bg:
        scrim = ET.SubElement(root, "item", {"z-index": "1", "type": "QGraphicsRectItem"})
        ps = ET.SubElement(scrim, "position", {"x": "0", "y": "0"})
        ET.SubElement(ps, "transform", {"zoom": "100"}).text = "1,0,0,0,1,0,0,0,1"
        ET.SubElement(
            scrim,
            "content",
            {
                "rect": f"0,0,{width},{height}",
                "penwidth": "0",
                "pencolor": scrim_col,
                "brushcolor": scrim_col,
            },
        )

    txt_item = ET.SubElement(root, "item", {"z-index": "2", "type": "QGraphicsTextItem"})
    box_w = int(width * 0.86)
    box_h = 120
    pos_t = ET.SubElement(
        txt_item,
        "position",
        {"x": str((width - box_w) // 2), "y": str((height - box_h) // 2)},
    )
    ET.SubElement(pos_t, "transform").text = "1,0,0,0,1,0,0,0,1"
    t_content = ET.SubElement(
        txt_item,
        "content",
        {
            "font": font,
            "font-pixel-size": "78",
            "font-weight": "75",
            "font-italic": "0",
            "font-underline": "0",
            "letter-spacing": "0",
            "font-color": text_col,
            "font-outline": "0",
            "font-outline-color": "0,0,0,255",
            "shadow": "1;#cc000000;6;2;4",
            "alignment": "4",
            "box-width": str(box_w),
            "box-height": str(box_h),
        },
    )
    t_content.text = text

    ET.SubElement(root, "startviewport", {"rect": f"0,0,{width},{height}"})
    ET.SubElement(root, "endviewport", {"rect": f"0,0,{width},{height}"})
    ET.SubElement(root, "background", {"color": "0,0,0,0"})
    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode")


def make_callout_title_xml(
    title: str,
    subtitle: str,
    width: int,
    height: int,
    dur_frames: int,
    palette: dict[str, str],
) -> str:
    font = palette.get("font", "JetBrainsMono Nerd Font")
    card_bg = hex_to_rgba_tuple(palette.get("surface0", "#18191e"), 238)
    accent = hex_to_rgba_tuple(palette.get("accent", "#4c50bc"), 255)
    text_col = hex_to_rgba_tuple(palette.get("text", "#e6e6ea"), 255)
    sub_col = hex_to_rgba_tuple(palette.get("subtext0", "#b5b7c0"), 255)

    card_w = min(760, max(380, max(len(title) * 20, len(subtitle) * 14) + 70))
    card_h = 104 if subtitle else 72
    card_x = 64
    card_y = height - card_h - 96

    root = ET.Element(
        "kdenlivetitle",
        {
            "duration": str(dur_frames),
            "out": str(max(1, dur_frames - 1)),
            "width": str(width),
            "height": str(height),
            "LC_NUMERIC": "C",
        },
    )

    bg_item = ET.SubElement(root, "item", {"z-index": "1", "type": "QGraphicsRectItem"})
    pos = ET.SubElement(bg_item, "position", {"x": str(card_x), "y": str(card_y)})
    ET.SubElement(pos, "transform", {"zoom": "100"}).text = "1,0,0,0,1,0,0,0,1"
    ET.SubElement(
        bg_item,
        "content",
        {
            "rect": f"0,0,{card_w},{card_h}",
            "penwidth": "1",
            "pencolor": accent,
            "brushcolor": card_bg,
        },
    )

    bar_item = ET.SubElement(root, "item", {"z-index": "2", "type": "QGraphicsRectItem"})
    pos_b = ET.SubElement(bar_item, "position", {"x": str(card_x), "y": str(card_y)})
    ET.SubElement(pos_b, "transform", {"zoom": "100"}).text = "1,0,0,0,1,0,0,0,1"
    ET.SubElement(
        bar_item,
        "content",
        {
            "rect": f"0,0,8,{card_h}",
            "penwidth": "0",
            "pencolor": accent,
            "brushcolor": accent,
        },
    )

    t1 = ET.SubElement(root, "item", {"z-index": "3", "type": "QGraphicsTextItem"})
    p1 = ET.SubElement(t1, "position", {"x": str(card_x + 28), "y": str(card_y + 16)})
    ET.SubElement(p1, "transform").text = "1,0,0,0,1,0,0,0,1"
    c1 = ET.SubElement(
        t1,
        "content",
        {
            "font": font,
            "font-pixel-size": "32",
            "font-weight": "75",
            "font-italic": "0",
            "font-underline": "0",
            "letter-spacing": "0",
            "font-color": text_col,
            "font-outline": "0",
            "font-outline-color": "0,0,0,255",
            "shadow": "0;#88000000;3;1;2",
            "alignment": "1",
            "box-width": str(card_w - 48),
            "box-height": "40",
        },
    )
    c1.text = title

    if subtitle:
        t2 = ET.SubElement(root, "item", {"z-index": "4", "type": "QGraphicsTextItem"})
        p2 = ET.SubElement(t2, "position", {"x": str(card_x + 28), "y": str(card_y + 58)})
        ET.SubElement(p2, "transform").text = "1,0,0,0,1,0,0,0,1"
        c2 = ET.SubElement(
            t2,
            "content",
            {
                "font": font,
                "font-pixel-size": "21",
                "font-weight": "50",
                "font-italic": "0",
                "font-underline": "0",
                "letter-spacing": "0",
                "font-color": sub_col,
                "font-outline": "0",
                "font-outline-color": "0,0,0,255",
                "shadow": "0;#88000000;2;1;1",
                "alignment": "1",
                "box-width": str(card_w - 48),
                "box-height": "30",
            },
        )
        c2.text = subtitle

    ET.SubElement(root, "startviewport", {"rect": f"0,0,{width},{height}"})
    ET.SubElement(root, "endviewport", {"rect": f"0,0,{width},{height}"})
    ET.SubElement(root, "background", {"color": "0,0,0,0"})
    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode")


def filter_and_shift_transcript(
    transcript: list[dict[str, Any]],
    new_segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not transcript or not new_segments:
        return []
    out: list[dict[str, Any]] = []
    for item in transcript:
        src_mid = (float(item["src_start"]) + float(item["src_end"])) / 2.0
        for ns in new_segments:
            if ns["src_start"] - 0.05 <= src_mid <= ns["src_end"] + 0.05:
                dur = max(0.3, float(item["src_end"]) - float(item["src_start"]))
                c_s = ns["clean_start"] + max(0.0, float(item["src_start"]) - ns["src_start"])
                c_e = min(ns["clean_end"], c_s + dur)
                if c_e > c_s + 0.1:
                    out.append({
                        "clean_start": round(c_s, 3),
                        "clean_end": round(c_e, 3),
                        "text": item["text"],
                    })
                break
    return out


def build_kdenlive_project(
    ctx: dict[str, Any],
    plan: dict[str, Any],
    out_path: Path,
) -> None:
    defaults = load_defaults()
    palette = defaults.get("palette", {})

    media = ctx["media"]
    width = int(media["width"])
    height = int(media["height"])
    fps_num = int(media["fps_num"])
    fps_den = int(media["fps_den"])
    fps = fps_num / fps_den

    video_path = str(Path(ctx["video"]).resolve())
    audio_stream = int(ctx.get("audio_stream", 0))
    has_audio = int(media.get("audio_streams", 0)) > 0
    src_total_frames = max(1, sec_to_frames(float(media["duration"]), fps))
    src_out_tc = frames_to_tc(src_total_frames - 1, fps)

    segments = apply_drop_ranges(ctx.get("segments", []), plan.get("drop_clean_ranges", []))
    if not segments:
        segments = [{"src_start": 0.0, "src_end": float(media["duration"]), "clean_start": 0.0, "clean_end": float(media["duration"]), "duration": float(media["duration"])}]

    total_clean_sec = segments[-1]["clean_end"]
    total_frames = max(1, sec_to_frames(total_clean_sec, fps))
    total_out_tc = frames_to_tc(total_frames - 1, fps)

    base_scale = float(plan.get("frame_scale", 0.94))
    zooms = plan.get("zooms", [])
    chapters = plan.get("chapters", [])
    callouts = plan.get("callouts", [])
    punchlines = plan.get("punchlines", [])
    cursor_events = ctx.get("cursor_events", [])

    seq_uuid = "{" + str(uuid.uuid4()) + "}"
    doc_id = str(int(time.time() * 1000))
    kdenlive_ver = detect_kdenlive_version()

    mlt = ET.Element(
        "mlt",
        {
            "LC_NUMERIC": "C",
            "producer": "main_bin",
            "version": "7.32.0",
            "root": str(out_path.resolve().parent),
        },
    )

    ET.SubElement(
        mlt,
        "profile",
        {
            "description": f"HD {width}x{height} {fps:.2f} fps",
            "width": str(width),
            "height": str(height),
            "progressive": "1",
            "sample_aspect_num": "1",
            "sample_aspect_den": "1",
            "display_aspect_num": "16",
            "display_aspect_den": "9",
            "frame_rate_num": str(fps_num),
            "frame_rate_den": str(fps_den),
            "colorspace": "709",
        },
    )

    black_prod = ET.SubElement(
        mlt,
        "producer",
        {"id": "black_track", "in": "00:00:00.000", "out": total_out_tc},
    )
    add_prop(black_prod, "length", total_frames)
    add_prop(black_prod, "eof", "pause")
    add_prop(black_prod, "resource", "black")
    add_prop(black_prod, "aspect_ratio", "1")
    add_prop(black_prod, "mlt_service", "color")
    add_prop(black_prod, "mlt_image_format", "rgba")
    add_prop(black_prod, "set.test_audio", "0")

    bin_items: list[str] = []
    next_k_id = 4

    bg_prod = ET.SubElement(
        mlt,
        "producer",
        {"id": "producer_backdrop", "in": "00:00:00.000", "out": total_out_tc},
    )
    add_prop(bg_prod, "length", total_frames)
    add_prop(bg_prod, "eof", "pause")
    add_prop(bg_prod, "resource", hex_to_mlt_color(palette.get("base", "#0d0e11")))
    add_prop(bg_prod, "aspect_ratio", "1")
    add_prop(bg_prod, "mlt_service", "color")
    add_prop(bg_prod, "mlt_image_format", "rgb")
    add_prop(bg_prod, "kdenlive:clipname", "Backdrop")
    add_prop(bg_prod, "kdenlive:clip_type", "1")
    add_prop(bg_prod, "kdenlive:id", str(next_k_id))
    add_prop(bg_prod, "kdenlive:folderid", "-1")
    bg_k_id = next_k_id
    next_k_id += 1
    bin_items.append("producer_backdrop")

    main_k_id = next_k_id
    next_k_id += 1
    bin_chain = ET.SubElement(
        mlt,
        "chain",
        {"id": "chain_main_bin", "out": src_out_tc},
    )
    add_prop(bin_chain, "length", src_total_frames)
    add_prop(bin_chain, "eof", "pause")
    add_prop(bin_chain, "resource", video_path)
    add_prop(bin_chain, "mlt_service", "avformat-novalidate")
    add_prop(bin_chain, "seekable", "1")
    add_prop(bin_chain, "audio_index", str(audio_stream) if has_audio else "-1")
    add_prop(bin_chain, "video_index", "0")
    add_prop(bin_chain, "kdenlive:clipname", Path(video_path).name)
    add_prop(bin_chain, "kdenlive:clip_type", "0")
    add_prop(bin_chain, "kdenlive:id", str(main_k_id))
    add_prop(bin_chain, "kdenlive:folderid", "-1")
    bin_items.append("chain_main_bin")

    music_cfg = plan.get("music", {}) or {}
    music_path = str(music_cfg.get("path") or "").strip()
    music_k_id = None
    if music_path and Path(music_path).is_file():
        music_k_id = next_k_id
        next_k_id += 1
        mc = ET.SubElement(mlt, "chain", {"id": "chain_music_bin", "out": total_out_tc})
        add_prop(mc, "length", total_frames)
        add_prop(mc, "eof", "loop")
        add_prop(mc, "resource", str(Path(music_path).resolve()))
        add_prop(mc, "mlt_service", "avformat-novalidate")
        add_prop(mc, "seekable", "1")
        add_prop(mc, "video_index", "-1")
        add_prop(mc, "audio_index", "0")
        add_prop(mc, "kdenlive:clipname", Path(music_path).name)
        add_prop(mc, "kdenlive:clip_type", "1")
        add_prop(mc, "kdenlive:id", str(music_k_id))
        add_prop(mc, "kdenlive:folderid", "-1")
        bin_items.append("chain_music_bin")

    sfx_map: dict[str, tuple[str, int]] = {}
    for sfx_key, sfx_file in (plan.get("sfx", {}) or {}).items():
        if sfx_file and Path(str(sfx_file)).is_file():
            sk_id = next_k_id
            next_k_id += 1
            cid = f"chain_sfx_{sfx_key}"
            sc = ET.SubElement(mlt, "chain", {"id": cid, "out": "00:00:05.000"})
            add_prop(sc, "length", sec_to_frames(5.0, fps))
            add_prop(sc, "eof", "pause")
            add_prop(sc, "resource", str(Path(str(sfx_file)).resolve()))
            add_prop(sc, "mlt_service", "avformat-novalidate")
            add_prop(sc, "seekable", "1")
            add_prop(sc, "video_index", "-1")
            add_prop(sc, "audio_index", "0")
            add_prop(sc, "kdenlive:clipname", f"SFX: {sfx_key}")
            add_prop(sc, "kdenlive:clip_type", "1")
            add_prop(sc, "kdenlive:id", str(sk_id))
            add_prop(sc, "kdenlive:folderid", "-1")
            bin_items.append(cid)
            sfx_map[sfx_key] = (cid, sk_id)

    v3_placements: list[dict[str, Any]] = []
    v4_placements: list[dict[str, Any]] = []

    for idx, ch in enumerate(chapters):
        dur_s = float(ch.get("duration", 2.4))
        dur_f = max(12, sec_to_frames(dur_s, fps))
        pid = f"producer_chap_{idx}"
        k_id = next_k_id
        next_k_id += 1
        prod = ET.SubElement(
            mlt,
            "producer",
            {"id": pid, "in": "00:00:00.000", "out": frames_to_tc(dur_f - 1, fps)},
        )
        add_prop(prod, "length", dur_f)
        add_prop(prod, "eof", "pause")
        add_prop(prod, "resource", "")
        add_prop(prod, "mlt_service", "kdenlivetitle")
        add_prop(prod, "kdenlive:clipname", f"Chapter: {ch.get('title', '')}")
        add_prop(prod, "kdenlive:clip_type", "2")
        add_prop(prod, "kdenlive:id", str(k_id))
        add_prop(prod, "kdenlive:folderid", "-1")
        add_prop(prod, "xmldata", make_chapter_title_xml(str(ch.get("title", "")), width, height, dur_f, palette))
        bin_items.append(pid)
        v4_placements.append({"pid": pid, "k_id": str(k_id), "at": float(ch.get("at", 0.0)), "dur_f": dur_f})

    for idx, pline in enumerate(punchlines):
        dur_s = float(pline.get("duration", 0.9))
        dur_f = max(8, sec_to_frames(dur_s, fps))
        pid = f"producer_punch_{idx}"
        k_id = next_k_id
        next_k_id += 1
        prod = ET.SubElement(
            mlt,
            "producer",
            {"id": pid, "in": "00:00:00.000", "out": frames_to_tc(dur_f - 1, fps)},
        )
        add_prop(prod, "length", dur_f)
        add_prop(prod, "eof", "pause")
        add_prop(prod, "resource", "")
        add_prop(prod, "mlt_service", "kdenlivetitle")
        add_prop(prod, "kdenlive:clipname", f"Punch: {pline.get('text', '')}")
        add_prop(prod, "kdenlive:clip_type", "2")
        add_prop(prod, "kdenlive:id", str(k_id))
        add_prop(prod, "kdenlive:folderid", "-1")
        add_prop(
            prod,
            "xmldata",
            make_punchline_title_xml(
                str(pline.get("text", "")),
                width,
                height,
                dur_f,
                palette,
                dim_bg=bool(pline.get("dim_bg", True)),
            ),
        )
        bin_items.append(pid)
        v4_placements.append({"pid": pid, "k_id": str(k_id), "at": float(pline.get("at", 0.0)), "dur_f": dur_f})

    for idx, co in enumerate(callouts):
        dur_s = float(co.get("duration", 3.0))
        dur_f = max(12, sec_to_frames(dur_s, fps))
        pid = f"producer_callout_{idx}"
        k_id = next_k_id
        next_k_id += 1
        prod = ET.SubElement(
            mlt,
            "producer",
            {"id": pid, "in": "00:00:00.000", "out": frames_to_tc(dur_f - 1, fps)},
        )
        add_prop(prod, "length", dur_f)
        add_prop(prod, "eof", "pause")
        add_prop(prod, "resource", "")
        add_prop(prod, "mlt_service", "kdenlivetitle")
        add_prop(prod, "kdenlive:clipname", f"Callout: {co.get('title', '')}")
        add_prop(prod, "kdenlive:clip_type", "2")
        add_prop(prod, "kdenlive:id", str(k_id))
        add_prop(prod, "kdenlive:folderid", "-1")
        add_prop(
            prod,
            "xmldata",
            make_callout_title_xml(
                str(co.get("title", "")),
                str(co.get("subtitle", "")),
                width,
                height,
                dur_f,
                palette,
            ),
        )
        bin_items.append(pid)
        v3_placements.append({"pid": pid, "k_id": str(k_id), "at": float(co.get("at", 0.0)), "dur_f": dur_f})

    v_chains: list[tuple[str, str, str]] = []
    a_chains: list[tuple[str, str, str]] = []
    for idx, seg in enumerate(segments):
        in_f = sec_to_frames(float(seg["src_start"]), fps)
        dur_f = max(1, sec_to_frames(float(seg["duration"]), fps))
        out_f = min(src_total_frames - 1, in_f + dur_f - 1)
        in_tc = frames_to_tc(in_f, fps)
        out_tc = frames_to_tc(out_f, fps)

        vc_id = f"chain_v_{idx:04d}"
        vc = ET.SubElement(mlt, "chain", {"id": vc_id, "out": src_out_tc})
        add_prop(vc, "length", src_total_frames)
        add_prop(vc, "eof", "pause")
        add_prop(vc, "resource", video_path)
        add_prop(vc, "mlt_service", "avformat-novalidate")
        add_prop(vc, "seekable", "1")
        add_prop(vc, "audio_index", "-1")
        add_prop(vc, "video_index", "0")
        add_prop(vc, "set.test_audio", "1")
        add_prop(vc, "set.test_image", "0")
        add_prop(vc, "kdenlive:id", str(main_k_id))

        rect_kf = build_qtblend_rect_keyframes(
            in_f,
            out_f,
            float(seg["clean_start"]),
            float(seg["clean_end"]),
            width,
            height,
            fps,
            base_scale,
            zooms,
            cursor_events,
            segments,
        )
        qf = ET.SubElement(vc, "filter", {"id": f"filter_qtblend_{idx:04d}"})
        add_prop(qf, "rotate_center", "1")
        add_prop(qf, "mlt_service", "qtblend")
        add_prop(qf, "kdenlive_id", "qtblend")
        add_prop(qf, "rect", rect_kf)
        add_prop(qf, "rotation", f"{in_f}=0")
        add_prop(qf, "compositing", "0")
        add_prop(qf, "distort", "0")
        v_chains.append((vc_id, in_tc, out_tc))

        if has_audio:
            ac_id = f"chain_a_{idx:04d}"
            ac = ET.SubElement(mlt, "chain", {"id": ac_id, "out": src_out_tc})
            add_prop(ac, "length", src_total_frames)
            add_prop(ac, "eof", "pause")
            add_prop(ac, "resource", video_path)
            add_prop(ac, "mlt_service", "avformat-novalidate")
            add_prop(ac, "seekable", "1")
            add_prop(ac, "audio_index", str(audio_stream))
            add_prop(ac, "video_index", "-1")
            add_prop(ac, "set.test_audio", "0")
            add_prop(ac, "set.test_image", "1")
            add_prop(ac, "kdenlive:id", str(main_k_id))
            a_chains.append((ac_id, in_tc, out_tc))

    def make_empty_playlist(pid: str) -> ET.Element:
        return ET.SubElement(mlt, "playlist", {"id": pid})

    pl_a3 = make_empty_playlist("playlist_a3")
    make_empty_playlist("playlist_a3_b")
    if music_k_id is not None:
        base_db = float(music_cfg.get("base_db", -16.0))
        duck_db = float(music_cfg.get("ducked_db", -27.0))
        me = ET.SubElement(
            pl_a3,
            "entry",
            {"producer": "chain_music_bin", "in": "00:00:00.000", "out": total_out_tc},
        )
        add_prop(me, "kdenlive:id", str(music_k_id))
        kf_vol: list[str] = [f"0={base_db:.1f}"]
        ramp_f = max(4, sec_to_frames(0.25, fps))
        for seg in segments:
            sf = sec_to_frames(float(seg["clean_start"]), fps)
            ef = sec_to_frames(float(seg["clean_end"]), fps)
            if sf > ramp_f:
                kf_vol.append(f"{sf - ramp_f}={base_db:.1f}")
            kf_vol.append(f"{sf}={duck_db:.1f}")
            kf_vol.append(f"{ef}={duck_db:.1f}")
            kf_vol.append(f"{ef + ramp_f}={base_db:.1f}")
        vf = ET.SubElement(me, "filter", {"id": "filter_music_duck"})
        add_prop(vf, "window", "75")
        add_prop(vf, "max_gain", "20dB")
        add_prop(vf, "level", ";".join(kf_vol))
        add_prop(vf, "mlt_service", "volume")
        add_prop(vf, "kdenlive_id", "volume")

    tr_a3 = ET.SubElement(mlt, "tractor", {"id": "tractor_a3", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(tr_a3, "kdenlive:audio_track", "1")
    add_prop(tr_a3, "kdenlive:track_name", "A3 Music")
    add_prop(tr_a3, "kdenlive:trackheight", "56")
    ET.SubElement(tr_a3, "track", {"hide": "video", "producer": "playlist_a3"})
    ET.SubElement(tr_a3, "track", {"hide": "video", "producer": "playlist_a3_b"})

    pl_a2 = make_empty_playlist("playlist_a2")
    make_empty_playlist("playlist_a2_b")
    sfx_events: list[tuple[float, str]] = []
    for z in zooms:
        if z.get("sfx") and z["sfx"] in sfx_map:
            sfx_events.append((float(z["start"]), str(z["sfx"])))
    for c_item in chapters:
        if c_item.get("sfx") and c_item["sfx"] in sfx_map:
            sfx_events.append((float(c_item["at"]), str(c_item["sfx"])))
    for p_item in punchlines:
        if p_item.get("sfx") and p_item["sfx"] in sfx_map:
            sfx_events.append((float(p_item["at"]), str(p_item["sfx"])))
    sfx_cursor_f = 0
    for at_s, key in sorted(sfx_events, key=lambda x: x[0]):
        at_f = sec_to_frames(at_s, fps)
        if at_f < sfx_cursor_f:
            continue
        if at_f > sfx_cursor_f:
            ET.SubElement(pl_a2, "blank", {"length": frames_to_tc(at_f - sfx_cursor_f, fps)})
        cid, sk_id = sfx_map[key]
        sfx_dur_f = sec_to_frames(1.2, fps)
        se = ET.SubElement(pl_a2, "entry", {"producer": cid, "in": "00:00:00.000", "out": frames_to_tc(sfx_dur_f - 1, fps)})
        add_prop(se, "kdenlive:id", str(sk_id))
        sfx_cursor_f = at_f + sfx_dur_f

    tr_a2 = ET.SubElement(mlt, "tractor", {"id": "tractor_a2", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(tr_a2, "kdenlive:audio_track", "1")
    add_prop(tr_a2, "kdenlive:track_name", "A2 SFX")
    add_prop(tr_a2, "kdenlive:trackheight", "56")
    ET.SubElement(tr_a2, "track", {"hide": "video", "producer": "playlist_a2"})
    ET.SubElement(tr_a2, "track", {"hide": "video", "producer": "playlist_a2_b"})

    pl_a1 = make_empty_playlist("playlist_a1")
    make_empty_playlist("playlist_a1_b")
    for ac_id, in_tc, out_tc in a_chains:
        e = ET.SubElement(pl_a1, "entry", {"producer": ac_id, "in": in_tc, "out": out_tc})
        add_prop(e, "kdenlive:id", str(main_k_id))

    tr_a1 = ET.SubElement(mlt, "tractor", {"id": "tractor_a1", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(tr_a1, "kdenlive:audio_track", "1")
    add_prop(tr_a1, "kdenlive:track_name", "A1 Voice")
    add_prop(tr_a1, "kdenlive:trackheight", "64")
    ET.SubElement(tr_a1, "track", {"hide": "video", "producer": "playlist_a1"})
    ET.SubElement(tr_a1, "track", {"hide": "video", "producer": "playlist_a1_b"})
    voice_gain = float(plan.get("voice_gain_db", 1.5))
    if abs(voice_gain) > 0.05:
        vf_a1 = ET.SubElement(tr_a1, "filter", {"id": "filter_voice_gain"})
        add_prop(vf_a1, "window", "75")
        add_prop(vf_a1, "max_gain", "20dB")
        add_prop(vf_a1, "level", f"0={voice_gain:.1f}")
        add_prop(vf_a1, "mlt_service", "volume")
        add_prop(vf_a1, "kdenlive_id", "volume")

    pl_v1 = make_empty_playlist("playlist_v1")
    make_empty_playlist("playlist_v1_b")
    e_bg = ET.SubElement(pl_v1, "entry", {"producer": "producer_backdrop", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(e_bg, "kdenlive:id", str(bg_k_id))

    tr_v1 = ET.SubElement(mlt, "tractor", {"id": "tractor_v1", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(tr_v1, "kdenlive:track_name", "V1 Backdrop")
    add_prop(tr_v1, "kdenlive:trackheight", "56")
    ET.SubElement(tr_v1, "track", {"hide": "audio", "producer": "playlist_v1"})
    ET.SubElement(tr_v1, "track", {"hide": "audio", "producer": "playlist_v1_b"})

    pl_v2 = make_empty_playlist("playlist_v2")
    make_empty_playlist("playlist_v2_b")
    for vc_id, in_tc, out_tc in v_chains:
        e = ET.SubElement(pl_v2, "entry", {"producer": vc_id, "in": in_tc, "out": out_tc})
        add_prop(e, "kdenlive:id", str(main_k_id))

    tr_v2 = ET.SubElement(mlt, "tractor", {"id": "tractor_v2", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(tr_v2, "kdenlive:track_name", "V2 Screen")
    add_prop(tr_v2, "kdenlive:trackheight", "72")
    ET.SubElement(tr_v2, "track", {"hide": "audio", "producer": "playlist_v2"})
    ET.SubElement(tr_v2, "track", {"hide": "audio", "producer": "playlist_v2_b"})

    def populate_overlay_playlist(pl: ET.Element, items: list[dict[str, Any]]) -> None:
        cur_f = 0
        for item in sorted(items, key=lambda x: x["at"]):
            start_f = sec_to_frames(item["at"], fps)
            if start_f < cur_f:
                start_f = cur_f
            if start_f > cur_f:
                ET.SubElement(pl, "blank", {"length": frames_to_tc(start_f - cur_f, fps)})
            dur_f = int(item["dur_f"])
            entry = ET.SubElement(
                pl,
                "entry",
                {
                    "producer": item["pid"],
                    "in": "00:00:00.000",
                    "out": frames_to_tc(dur_f - 1, fps),
                },
            )
            add_prop(entry, "kdenlive:id", item["k_id"])
            cur_f = start_f + dur_f

    pl_v3 = make_empty_playlist("playlist_v3")
    make_empty_playlist("playlist_v3_b")
    populate_overlay_playlist(pl_v3, v3_placements)
    tr_v3 = ET.SubElement(mlt, "tractor", {"id": "tractor_v3", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(tr_v3, "kdenlive:track_name", "V3 Callouts")
    add_prop(tr_v3, "kdenlive:trackheight", "56")
    ET.SubElement(tr_v3, "track", {"hide": "audio", "producer": "playlist_v3"})
    ET.SubElement(tr_v3, "track", {"hide": "audio", "producer": "playlist_v3_b"})

    pl_v4 = make_empty_playlist("playlist_v4")
    make_empty_playlist("playlist_v4_b")
    populate_overlay_playlist(pl_v4, v4_placements)
    tr_v4 = ET.SubElement(mlt, "tractor", {"id": "tractor_v4", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(tr_v4, "kdenlive:track_name", "V4 Titles")
    add_prop(tr_v4, "kdenlive:trackheight", "56")
    ET.SubElement(tr_v4, "track", {"hide": "audio", "producer": "playlist_v4"})
    ET.SubElement(tr_v4, "track", {"hide": "audio", "producer": "playlist_v4_b"})

    guides: list[dict[str, Any]] = []
    for cp in ctx.get("checkpoints", []):
        ct = cp.get("clean_t")
        if ct is not None:
            guides.append({
                "comment": str(cp.get("label", "Checkpoint")),
                "pos": sec_to_frames(float(ct), fps),
                "type": 2 if cp.get("is_note") else 0,
            })
    for ch in chapters:
        guides.append({
            "comment": f"Chapter: {ch.get('title', '')}",
            "pos": sec_to_frames(float(ch.get("at", 0.0)), fps),
            "type": 4,
        })
    guides_json = json.dumps(guides, ensure_ascii=False)

    seq_tr = ET.SubElement(
        mlt,
        "tractor",
        {"id": seq_uuid, "in": "00:00:00.000", "out": total_out_tc},
    )
    add_prop(seq_tr, "kdenlive:uuid", seq_uuid)
    add_prop(seq_tr, "kdenlive:clipname", "Sequence 1")
    add_prop(seq_tr, "kdenlive:sequenceproperties.hasAudio", "1")
    add_prop(seq_tr, "kdenlive:sequenceproperties.hasVideo", "1")
    add_prop(seq_tr, "kdenlive:sequenceproperties.activeTrack", "4")
    add_prop(seq_tr, "kdenlive:sequenceproperties.tracksCount", "7")
    add_prop(seq_tr, "kdenlive:sequenceproperties.guides", guides_json)

    ET.SubElement(seq_tr, "track", {"producer": "black_track"})
    track_ids = ["tractor_a3", "tractor_a2", "tractor_a1", "tractor_v1", "tractor_v2", "tractor_v3", "tractor_v4"]
    for tid in track_ids:
        ET.SubElement(seq_tr, "track", {"producer": tid})

    for b_idx in (1, 2, 3):
        tr_mix = ET.SubElement(seq_tr, "transition", {"id": f"transition_mix_{b_idx}"})
        add_prop(tr_mix, "a_track", "0")
        add_prop(tr_mix, "b_track", str(b_idx))
        add_prop(tr_mix, "mlt_service", "mix")
        add_prop(tr_mix, "kdenlive_id", "mix")
        add_prop(tr_mix, "internal_added", "237")
        add_prop(tr_mix, "always_active", "1")
        add_prop(tr_mix, "accepts_blanks", "1")
        add_prop(tr_mix, "sum", "1")

    for b_idx in (4, 5, 6, 7):
        tr_blend = ET.SubElement(seq_tr, "transition", {"id": f"transition_qtblend_{b_idx}"})
        add_prop(tr_blend, "a_track", "0")
        add_prop(tr_blend, "b_track", str(b_idx))
        add_prop(tr_blend, "compositing", "0")
        add_prop(tr_blend, "distort", "0")
        add_prop(tr_blend, "rotate_center", "0")
        add_prop(tr_blend, "mlt_service", "qtblend")
        add_prop(tr_blend, "kdenlive_id", "qtblend")
        add_prop(tr_blend, "internal_added", "237")
        add_prop(tr_blend, "always_active", "1")

    shifted_subs = filter_and_shift_transcript(
        ctx.get("transcript", []),
        segments,
    )
    if plan.get("enable_subtitles", True) and shifted_subs:
        kdenlive_srt = out_path.with_name(f"{out_path.name}.srt")

        def srt_tc(sec: float) -> str:
            ms = max(0, int(round(sec * 1000)))
            h, rem = divmod(ms, 3600000)
            m, rem = divmod(rem, 60000)
            s, ms_rem = divmod(rem, 1000)
            return f"{h:02d}:{m:02d}:{s:02d},{ms_rem:03d}"

        srt_lines = []
        for i, item in enumerate(shifted_subs, start=1):
            srt_lines.append(str(i))
            srt_lines.append(f"{srt_tc(item['clean_start'])} --> {srt_tc(item['clean_end'])}")
            srt_lines.append(item["text"])
            srt_lines.append("")
        kdenlive_srt.write_text("\n".join(srt_lines), encoding="utf-8")

        sub_filter = ET.SubElement(seq_tr, "filter", {"id": "filter_subtitles"})
        add_prop(sub_filter, "mlt_service", "avfilter.subtitles")
        add_prop(sub_filter, "internal_added", "237")
        add_prop(sub_filter, "av.filename", str(kdenlive_srt.resolve()))
        font_name = palette.get("font", "JetBrainsMono Nerd Font")
        primary_col = hex_to_ass_bgr(palette.get("text", "#e6e6ea"), 0)
        outline_col = hex_to_ass_bgr(palette.get("base", "#0d0e11"), 32)
        add_prop(
            sub_filter,
            "av.force_style",
            f"FontName={font_name},FontSize=18,PrimaryColour={primary_col},OutlineColour={outline_col},BorderStyle=1,Outline=2,Shadow=1,MarginV=34",
        )
        add_prop(seq_tr, "kdenlive:sequenceproperties.subtitlesList", json.dumps([
            {"file": str(kdenlive_srt.resolve()), "id": 0, "name": "Subtitles"}
        ]))

    main_bin = ET.SubElement(mlt, "playlist", {"id": "main_bin"})
    add_prop(main_bin, "kdenlive:docproperties.decimalPoint", ".")
    add_prop(main_bin, "kdenlive:docproperties.documentid", doc_id)
    add_prop(main_bin, "kdenlive:docproperties.kdenliveversion", kdenlive_ver)
    add_prop(main_bin, "kdenlive:docproperties.version", "1.1")
    add_prop(main_bin, "kdenlive:docproperties.guides", guides_json)
    add_prop(main_bin, "kdenlive:docproperties.groups", "[]")
    add_prop(main_bin, "kdenlive:docproperties.opensequences", seq_uuid)
    add_prop(main_bin, "kdenlive:docproperties.activetimeline", seq_uuid)
    add_prop(main_bin, "xml_retain", "1")
    for item_id in bin_items:
        ET.SubElement(main_bin, "entry", {"producer": item_id, "in": "00:00:00.000", "out": total_out_tc})
    ET.SubElement(main_bin, "entry", {"producer": seq_uuid, "in": "00:00:00.000", "out": total_out_tc})

    proj_tr = ET.SubElement(mlt, "tractor", {"id": "tractor_project", "in": "00:00:00.000", "out": total_out_tc})
    add_prop(proj_tr, "kdenlive:projectTractor", "1")
    ET.SubElement(proj_tr, "track", {"producer": seq_uuid, "in": "00:00:00.000", "out": total_out_tc})

    ET.indent(mlt, space=" ")
    xml_bytes = ET.tostring(mlt, encoding="utf-8", xml_declaration=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(xml_bytes)
