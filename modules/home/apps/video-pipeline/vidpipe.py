#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import base64
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Any

import websockets
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vidpipe_kdenlive import build_kdenlive_project, load_defaults  # noqa: E402


STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")) / "vidpipe"
CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "vidpipe"
WHISPER_DIR = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "whisper"
SESSION_FILE = STATE_DIR / "active_session.json"
VIDEO_EXTS = {".mkv", ".mp4", ".mov", ".ts", ".flv", ".webm"}


def fmt_tc(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    mins, secs = divmod(seconds, 60.0)
    hours, mins = divmod(int(mins), 60)
    return f"{hours:02d}:{mins:02d}:{secs:05.2f}" if hours else f"{mins:02d}:{secs:05.2f}"


def notify(title: str, body: str, urgency: str = "normal") -> None:
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.run(
            ["notify-send", "-u", urgency, "-t", "2200", "-i", "camera-video", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        pass


def get_obs_config() -> tuple[str, str]:
    defaults = load_defaults()
    obs_cfg = defaults.get("obs", {})
    host = obs_cfg.get("host", "127.0.0.1")
    port = int(obs_cfg.get("port", 4455))
    uri = os.environ.get("OBS_WS_URL") or f"ws://{host}:{port}"

    password = os.environ.get("OBS_WS_PASSWORD", "")
    if not password:
        pw_file = CONF_DIR / "obs_password"
        if pw_file.is_file():
            password = pw_file.read_text(encoding="utf-8").strip()
    return uri, password


def _b64_sha256(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("utf-8")


async def obs_identify(ws: Any, password: str, event_subscriptions: int = 0) -> None:
    hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
    if hello.get("op") != 0:
        raise RuntimeError(f"Unexpected OBS greeting: {hello}")

    ident: dict[str, Any] = {
        "rpcVersion": 1,
        "eventSubscriptions": event_subscriptions,
    }
    auth = hello.get("d", {}).get("authentication")
    if auth:
        if not password:
            raise RuntimeError(
                "OBS WebSocket requires a password. Set ~/.config/vidpipe/obs_password "
                "or disable authentication in OBS Tools -> WebSocket Server Settings."
            )
        secret = _b64_sha256(password + auth["salt"])
        ident["authentication"] = _b64_sha256(secret + auth["challenge"])

    await asyncio.wait_for(ws.send(json.dumps({"op": 1, "d": ident})), timeout=3.0)
    identified = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
    if identified.get("op") != 2:
        raise RuntimeError(f"OBS authentication/identify failed: {identified}")


async def obs_request(
    ws: Any,
    request_type: str,
    request_data: dict[str, Any] | None = None,
    req_id: str = "1",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "op": 6,
        "d": {
            "requestType": request_type,
            "requestId": req_id,
        },
    }
    if request_data:
        payload["d"]["requestData"] = request_data

    await asyncio.wait_for(ws.send(json.dumps(payload)), timeout=3.0)
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
        if msg.get("op") == 7 and msg.get("d", {}).get("requestId") == req_id:
            status = msg["d"].get("requestStatus", {})
            if not status.get("result", False):
                raise RuntimeError(
                    f"OBS {request_type} failed ({status.get('code')}): {status.get('comment', '')}"
                )
            return msg["d"].get("responseData") or {}


def find_newest_recording(rec_dir: str) -> str | None:
    d = Path(rec_dir)
    if not d.is_dir():
        return None
    candidates = [
        p for p in d.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO_EXTS and not p.name.endswith(".rough.mkv")
    ]
    if not candidates:
        return None
    newest = max(candidates, key=lambda p: p.stat().st_mtime)
    return str(newest)


def meta_path_for_video(video_path: str) -> Path:
    return Path(f"{video_path}.meta.json")


def update_meta_locked(
    video_path: str,
    mutator: Any,
) -> dict[str, Any]:
    mpath = meta_path_for_video(video_path)
    mpath.parent.mkdir(parents=True, exist_ok=True)
    lock_path = mpath.with_suffix(".lock")
    with open(lock_path, "w", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            data: dict[str, Any] = {
                "version": 1,
                "video": str(Path(video_path).resolve()),
                "created_at": time.time(),
                "markers": [],
                "cursor_events": [],
            }
            if mpath.is_file():
                try:
                    loaded = json.loads(mpath.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data.update(loaded)
                except Exception:
                    pass
            mutator(data)
            tmp = mpath.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, mpath)
            return data
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def save_active_session(video_path: str | None) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if video_path is None:
        if SESSION_FILE.is_file():
            SESSION_FILE.unlink()
        return
    SESSION_FILE.write_text(
        json.dumps({"video": video_path, "updated_at": time.time()}),
        encoding="utf-8",
    )


def resolve_active_video(obs_rec_dir: str | None) -> str | None:
    if SESSION_FILE.is_file():
        try:
            info = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
            vp = info.get("video")
            if vp and Path(vp).exists():
                return vp
        except Exception:
            pass
    if obs_rec_dir:
        return find_newest_recording(obs_rec_dir)
    return None


async def cmd_obs_action(action: str, label: str = "", scrap_sec: float = 10.0) -> int:
    uri, password = get_obs_config()
    try:
        async with websockets.connect(uri, open_timeout=2.0, close_timeout=2.0) as ws:
            await obs_identify(ws, password, event_subscriptions=0)
            rec = await obs_request(ws, "GetRecordStatus", req_id="status")
            if not rec.get("outputActive"):
                notify("OBS Pipeline", "OBS is not currently recording.", urgency="normal")
                print("OBS is not currently recording.", file=sys.stderr)
                return 1

            t_ms = int(rec.get("outputDuration") or 0)
            scene_res = await obs_request(ws, "GetCurrentProgramScene", req_id="scene")
            scene_name = scene_res.get("currentProgramSceneName", "")
            dir_res = await obs_request(ws, "GetRecordDirectory", req_id="recdir")
            rec_dir = dir_res.get("recordDirectory", "")

            video_path = resolve_active_video(rec_dir)
            if not video_path:
                notify("OBS Pipeline", "Recording active, but could not locate output file.", urgency="critical")
                return 1

            if action == "checkpoint":
                chap_title = label or f"CP @ {fmt_tc(t_ms / 1000.0)}"
                try:
                    await obs_request(ws, "CreateRecordChapter", {"chapterName": chap_title}, req_id="chap")
                except Exception:
                    pass

            marker: dict[str, Any] = {
                "type": action,
                "t_ms": t_ms,
                "scene": scene_name,
                "ts": time.time(),
            }
            if label:
                marker["label"] = label
            if action == "scrap":
                marker["scrap_ms"] = int(max(1.0, scrap_sec) * 1000.0)

            def add_marker(d: dict[str, Any]) -> None:
                markers = d.setdefault("markers", [])
                markers.append(marker)

            data = update_meta_locked(video_path, add_marker)
            markers = data.get("markers", [])
            cp_count = sum(1 for m in markers if m.get("type") == "checkpoint")

            t_str = fmt_tc(t_ms / 1000.0)
            if action == "checkpoint":
                msg = f"Checkpoint #{cp_count} saved @ {t_str}"
                if label:
                    msg += f" ({label})"
                notify("OBS Checkpoint", msg)
            elif action == "redo":
                last_cp = max(
                    [0] + [int(m["t_ms"]) for m in markers[:-1] if m.get("type") == "checkpoint"]
                )
                msg = f"Cut back to {fmt_tc(last_cp / 1000.0)} (dropped {(t_ms - last_cp)/1000.0:.1f}s)"
                notify("OBS Redo", msg)
            elif action == "scrap":
                msg = f"Scrapped last {scrap_sec:.0f}s @ {t_str}"
                notify("OBS Scrap", msg)
            elif action == "note":
                notify("OBS Note", f"@ {t_str}: {label}")

            print(f"[{action.upper()}] {t_str} -> {meta_path_for_video(video_path)}")
            return 0
    except Exception as exc:
        notify("OBS Pipeline Error", str(exc), urgency="critical")
        print(f"Error: {exc}", file=sys.stderr)
        return 1


async def cmd_obs_status() -> int:
    uri, password = get_obs_config()
    try:
        async with websockets.connect(uri, open_timeout=2.0, close_timeout=2.0) as ws:
            await obs_identify(ws, password, event_subscriptions=0)
            rec = await obs_request(ws, "GetRecordStatus", req_id="status")
            dir_res = await obs_request(ws, "GetRecordDirectory", req_id="recdir")
            out = {
                "connected": True,
                "recording": bool(rec.get("outputActive")),
                "paused": bool(rec.get("outputPaused")),
                "duration_ms": int(rec.get("outputDuration") or 0),
                "timecode": rec.get("outputTimecode", ""),
                "record_dir": dir_res.get("recordDirectory", ""),
                "active_video": resolve_active_video(dir_res.get("recordDirectory", "")),
            }
            print(json.dumps(out, indent=2))
            return 0
    except Exception as exc:
        print(json.dumps({"connected": False, "error": str(exc)}, indent=2))
        return 1


def discover_hypr_env() -> dict[str, str]:
    env = os.environ.copy()
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return env
    runtime = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "hypr"
    if runtime.is_dir():
        dirs = [p for p in runtime.iterdir() if p.is_dir()]
        if dirs:
            newest = max(dirs, key=lambda p: p.stat().st_mtime)
            env["HYPRLAND_INSTANCE_SIGNATURE"] = newest.name
    return env


def poll_hyprland_focus(env: dict[str, str]) -> dict[str, Any] | None:
    if not shutil.which("hyprctl"):
        return None
    try:
        pos_res = subprocess.run(
            ["hyprctl", "cursorpos"],
            env=env,
            capture_output=True,
            text=True,
            timeout=0.3,
            check=False,
        )
        if pos_res.returncode != 0 or "," not in pos_res.stdout:
            return None
        x_s, y_s = pos_res.stdout.strip().split(",", 1)
        cx, cy = int(float(x_s.strip())), int(float(y_s.strip()))

        mon_res = subprocess.run(
            ["hyprctl", "monitors", "-j"],
            env=env,
            capture_output=True,
            text=True,
            timeout=0.3,
            check=False,
        )
        win_res = subprocess.run(
            ["hyprctl", "activewindow", "-j"],
            env=env,
            capture_output=True,
            text=True,
            timeout=0.3,
            check=False,
        )

        nx, ny = 0.5, 0.5
        if mon_res.returncode == 0 and mon_res.stdout.strip():
            mons = json.loads(mon_res.stdout)
            focused = next((m for m in mons if m.get("focused")), mons[0] if mons else None)
            if focused:
                mx = float(focused.get("x", 0))
                my = float(focused.get("y", 0))
                mw = max(1.0, float(focused.get("width", 1920)) / float(focused.get("scale", 1.0)))
                mh = max(1.0, float(focused.get("height", 1080)) / float(focused.get("scale", 1.0)))
                nx = max(0.0, min(1.0, (cx - mx) / mw))
                ny = max(0.0, min(1.0, (cy - my) / mh))

        win_cls = ""
        win_title = ""
        if win_res.returncode == 0 and win_res.stdout.strip():
            w = json.loads(win_res.stdout)
            if isinstance(w, dict):
                win_cls = str(w.get("class") or "")
                win_title = str(w.get("title") or "")[:80]

        return {
            "x": round(nx, 4),
            "y": round(ny, 4),
            "cls": win_cls,
            "title": win_title,
        }
    except Exception:
        return None


async def cmd_obs_watch() -> int:
    uri, password = get_obs_config()
    while True:
        try:
            async with websockets.connect(uri, open_timeout=2.0, close_timeout=2.0) as ws:
                await obs_identify(ws, password, event_subscriptions=64)
                rec = await obs_request(ws, "GetRecordStatus", req_id="init_status")
                dir_res = await obs_request(ws, "GetRecordDirectory", req_id="init_dir")
                rec_dir = dir_res.get("recordDirectory", "")

                active = bool(rec.get("outputActive"))
                paused = bool(rec.get("outputPaused"))
                active_video = resolve_active_video(rec_dir) if active else None
                if active_video:
                    save_active_session(active_video)
                else:
                    save_active_session(None)

                base_ms = int(rec.get("outputDuration") or 0)
                base_mono = time.monotonic()

                hypr_env = discover_hypr_env()
                buf: list[dict[str, Any]] = []
                last_sample: dict[str, Any] | None = None
                last_flush = time.monotonic()

                def flush_cursor() -> None:
                    nonlocal buf, last_flush
                    if not active_video or not buf:
                        buf.clear()
                        return
                    chunk = list(buf)
                    buf.clear()
                    last_flush = time.monotonic()

                    def append_cursor(d: dict[str, Any]) -> None:
                        d.setdefault("cursor_events", []).extend(chunk)

                    update_meta_locked(active_video, append_cursor)

                while True:
                    timeout = 0.12 if (active and not paused) else 2.5
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                        msg = json.loads(raw)
                        if msg.get("op") == 5:
                            ev = msg.get("d", {})
                            if ev.get("eventType") == "RecordStateChanged":
                                ed = ev.get("eventData", {})
                                state = ed.get("outputState", "")
                                out_path = ed.get("outputPath") or ""
                                if state == "OBS_WEBSOCKET_OUTPUT_STARTED":
                                    active = True
                                    paused = False
                                    base_ms = 0
                                    base_mono = time.monotonic()
                                    active_video = out_path or find_newest_recording(rec_dir)
                                    if active_video:
                                        save_active_session(active_video)
                                        update_meta_locked(active_video, lambda d: d)
                                elif state == "OBS_WEBSOCKET_OUTPUT_PAUSED":
                                    paused = True
                                    flush_cursor()
                                elif state == "OBS_WEBSOCKET_OUTPUT_RESUMED":
                                    paused = False
                                    stat = await obs_request(ws, "GetRecordStatus", req_id="resync")
                                    base_ms = int(stat.get("outputDuration") or 0)
                                    base_mono = time.monotonic()
                                elif state == "OBS_WEBSOCKET_OUTPUT_STOPPED":
                                    flush_cursor()
                                    active = False
                                    paused = False
                                    active_video = None
                                    save_active_session(None)
                    except asyncio.TimeoutError:
                        pass

                    if active and not paused and active_video:
                        if not hypr_env.get("HYPRLAND_INSTANCE_SIGNATURE"):
                            hypr_env = discover_hypr_env()
                        sample = poll_hyprland_focus(hypr_env)
                        if sample is not None:
                            t_ms = base_ms + int((time.monotonic() - base_mono) * 1000.0)
                            moved = (
                                last_sample is None
                                or abs(sample["x"] - last_sample["x"]) > 0.008
                                or abs(sample["y"] - last_sample["y"]) > 0.008
                                or sample["cls"] != last_sample["cls"]
                            )
                            if moved:
                                entry = {"t_ms": t_ms, **sample}
                                buf.append(entry)
                                last_sample = sample
                        if buf and (time.monotonic() - last_flush) >= 1.5:
                            flush_cursor()
        except asyncio.CancelledError:
            return 0
        except Exception:
            await asyncio.sleep(3.0)


def compute_kept_intervals(markers: list[dict[str, Any]], total_ms: int) -> tuple[list[tuple[float, float]], list[dict[str, Any]]]:
    sorted_m = sorted(markers, key=lambda m: int(m.get("t_ms", 0)))
    last_cp_ms = 0
    cuts_ms: list[tuple[int, int]] = []
    checkpoints: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []

    for m in sorted_m:
        mtype = m.get("type")
        t_ms = max(0, min(total_ms, int(m.get("t_ms", 0))))
        if mtype == "checkpoint":
            last_cp_ms = t_ms
            checkpoints.append({
                "src_ms": t_ms,
                "label": m.get("label") or f"Checkpoint {len(checkpoints) + 1}",
                "scene": m.get("scene", ""),
            })
        elif mtype == "redo":
            if t_ms > last_cp_ms:
                cuts_ms.append((last_cp_ms, t_ms))
        elif mtype == "scrap":
            scrap_ms = int(m.get("scrap_ms", 10000))
            cut_start = max(last_cp_ms, t_ms - scrap_ms)
            if t_ms > cut_start:
                cuts_ms.append((cut_start, t_ms))
        elif mtype == "note":
            notes.append({
                "src_ms": t_ms,
                "label": m.get("label", ""),
            })

    cuts_ms.sort()
    merged_cuts: list[tuple[int, int]] = []
    for cs, ce in cuts_ms:
        if not merged_cuts or cs > merged_cuts[-1][1]:
            merged_cuts.append((cs, ce))
        else:
            merged_cuts[-1] = (merged_cuts[-1][0], max(merged_cuts[-1][1], ce))

    kept: list[tuple[float, float]] = []
    cursor = 0
    for cs, ce in merged_cuts:
        if cs - cursor > 150:
            kept.append((cursor / 1000.0, cs / 1000.0))
        cursor = max(cursor, ce)
    if total_ms - cursor > 150:
        kept.append((cursor / 1000.0, total_ms / 1000.0))

    if not kept and total_ms > 0:
        kept = [(0.0, total_ms / 1000.0)]

    return kept, checkpoints + [{"src_ms": n["src_ms"], "label": f"NOTE: {n['label']}", "is_note": True} for n in notes]


def probe_media(video_path: str) -> dict[str, Any]:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        video_path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = json.loads(res.stdout)
    streams = info.get("streams", [])
    vstreams = [s for s in streams if s.get("codec_type") == "video"]
    astreams = [s for s in streams if s.get("codec_type") == "audio"]
    if not vstreams:
        raise RuntimeError(f"No video stream found in {video_path}")

    vs = vstreams[0]
    width = int(vs.get("width", 1920))
    height = int(vs.get("height", 1080))
    r_fps = vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "60/1"
    if "/" in r_fps:
        fn, fd = (int(x) for x in r_fps.split("/", 1))
    else:
        fn, fd = int(float(r_fps)), 1
    if fd <= 0 or fn <= 0:
        fn, fd = 60, 1
    duration = float(info.get("format", {}).get("duration") or vs.get("duration") or 0.0)
    return {
        "width": width,
        "height": height,
        "fps_num": fn,
        "fps_den": fd,
        "fps": fn / fd,
        "duration": duration,
        "audio_streams": len(astreams),
    }


def detect_silences(
    video_path: str,
    audio_stream: int,
    noise_db: float,
    min_silence_dur: float,
) -> list[tuple[float, float]]:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i", video_path,
        "-map", f"0:a:{audio_stream}",
        "-af", f"silencedetect=noise={noise_db}dB:d={min_silence_dur}",
        "-f", "null",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    silences: list[tuple[float, float]] = []
    cur_start: float | None = None
    for line in res.stderr.splitlines():
        m_start = re.search(r"silence_start:\s*([0-9.]+)", line)
        if m_start:
            cur_start = float(m_start.group(1))
            continue
        m_end = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m_end and cur_start is not None:
            silences.append((cur_start, float(m_end.group(1))))
            cur_start = None
    return silences


def build_speech_segments(
    kept_ranges: list[tuple[float, float]],
    silences: list[tuple[float, float]],
    pad_before: float = 0.09,
    pad_after: float = 0.11,
    min_gap: float = 0.18,
    min_seg_dur: float = 0.20,
) -> list[dict[str, Any]]:
    raw_segments: list[tuple[float, float]] = []

    for r_start, r_end in kept_ranges:
        cursor = r_start
        for s_start, s_end in silences:
            if s_end <= r_start:
                continue
            if s_start >= r_end:
                break
            cut_a = max(r_start, s_start + pad_after)
            cut_b = min(r_end, s_end - pad_before)
            if cut_b - cut_a < min_gap:
                continue
            if cut_a - cursor >= min_seg_dur:
                raw_segments.append((cursor, cut_a))
            cursor = max(cursor, cut_b)
        if r_end - cursor >= min_seg_dur:
            raw_segments.append((cursor, r_end))

    merged: list[tuple[float, float]] = []
    for s, e in raw_segments:
        if not merged or s - merged[-1][1] > 0.14:
            merged.append((s, e))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))

    segments: list[dict[str, Any]] = []
    clean_cursor = 0.0
    for idx, (s, e) in enumerate(merged):
        dur = e - s
        segments.append({
            "index": idx,
            "src_start": round(s, 3),
            "src_end": round(e, 3),
            "clean_start": round(clean_cursor, 3),
            "clean_end": round(clean_cursor + dur, 3),
            "duration": round(dur, 3),
        })
        clean_cursor += dur
    return segments


def clean_to_src(clean_t: float, segments: list[dict[str, Any]]) -> float:
    if not segments:
        return clean_t
    for seg in segments:
        if clean_t <= seg["clean_end"] + 1e-4:
            offset = max(0.0, clean_t - seg["clean_start"])
            return min(seg["src_end"], seg["src_start"] + offset)
    return segments[-1]["src_end"]


def src_to_clean(src_t: float, segments: list[dict[str, Any]]) -> float | None:
    for seg in segments:
        if seg["src_start"] - 0.05 <= src_t <= seg["src_end"] + 0.05:
            clamped = max(seg["src_start"], min(seg["src_end"], src_t))
            return seg["clean_start"] + (clamped - seg["src_start"])
    return None


def extract_clean_wav(
    video_path: str,
    audio_stream: int,
    segments: list[dict[str, Any]],
    out_wav: Path,
) -> None:
    full_wav = out_wav.with_name("full_mic_16k.wav")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", video_path,
            "-map", f"0:a:{audio_stream}",
            "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le",
            str(full_wav),
        ],
        check=True,
    )
    try:
        with wave.open(str(full_wav), "rb") as src_w, wave.open(str(out_wav), "wb") as dst_w:
            dst_w.setnchannels(1)
            dst_w.setsampwidth(2)
            dst_w.setframerate(16000)
            nframes = src_w.getnframes()
            for seg in segments:
                start_f = max(0, min(nframes, int(round(seg["src_start"] * 16000))))
                end_f = max(start_f, min(nframes, int(round(seg["src_end"] * 16000))))
                if end_f > start_f:
                    src_w.setpos(start_f)
                    dst_w.writeframes(src_w.readframes(end_f - start_f))
    finally:
        if full_wav.exists():
            full_wav.unlink()


def ensure_whisper_model(model_name: str) -> Path:
    p = Path(model_name)
    if p.is_file():
        return p
    model_path = WHISPER_DIR / f"ggml-{model_name}.bin"
    if model_path.is_file() and model_path.stat().st_size > 1024:
        return model_path
    WHISPER_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Downloading Whisper model '{model_name}' to {WHISPER_DIR}...")
    subprocess.run(
        ["whisper-cpp-download-ggml-model", model_name, str(WHISPER_DIR)],
        check=True,
    )
    return model_path


def run_whisper(
    wav_path: Path,
    model_name: str,
    lang: str,
    prompt: str,
    out_base: Path,
    segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    model_path = ensure_whisper_model(model_name)
    threads = max(2, min(12, os.cpu_count() or 4))
    cmd = [
        "whisper-cli",
        "-m", str(model_path),
        "-l", lang,
        "-f", str(wav_path),
        "-t", str(threads),
        "-ojf",
        "-np",
        "-of", str(out_base),
    ]
    if prompt.strip():
        cmd.extend(["--prompt", prompt.strip()])
    subprocess.run(cmd, check=True)

    json_file = Path(f"{out_base}.json")
    raw = json.loads(json_file.read_text(encoding="utf-8"))
    items = raw.get("transcription", [])
    transcript: list[dict[str, Any]] = []
    for item in items:
        text = (item.get("text") or "").strip()
        if not text:
            continue
        off = item.get("offsets", {})
        c_start = float(off.get("from", 0)) / 1000.0
        c_end = float(off.get("to", 0)) / 1000.0
        if c_end <= c_start:
            c_end = c_start + 0.5
        s_start = clean_to_src(c_start, segments)
        s_end = clean_to_src(c_end, segments)
        transcript.append({
            "clean_start": round(c_start, 3),
            "clean_end": round(c_end, 3),
            "src_start": round(s_start, 3),
            "src_end": round(s_end, 3),
            "text": text,
        })
    return transcript


def write_srt(transcript: list[dict[str, Any]], srt_path: Path) -> None:
    def srt_tc(sec: float) -> str:
        ms = max(0, int(round(sec * 1000)))
        h, rem = divmod(ms, 3600000)
        m, rem = divmod(rem, 60000)
        s, ms_rem = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms_rem:03d}"

    lines: list[str] = []
    for i, item in enumerate(transcript, start=1):
        lines.append(str(i))
        lines.append(f"{srt_tc(item['clean_start'])} --> {srt_tc(item['clean_end'])}")
        lines.append(item["text"])
        lines.append("")
    srt_path.write_text("\n".join(lines), encoding="utf-8")


def detect_scene_changes(video_path: str, threshold: float = 0.08) -> list[float]:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-i", video_path,
        "-vf", f"fps=2,select='gt(scene,{threshold})',showinfo",
        "-f", "null",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    times: list[float] = []
    for line in res.stderr.splitlines():
        m = re.search(r"pts_time:([0-9.]+)", line)
        if m:
            times.append(float(m.group(1)))
    return times


def build_contact_sheets(
    video_path: str,
    segments: list[dict[str, Any]],
    markers: list[dict[str, Any]],
    interval: float,
    prep_dir: Path,
    max_frames: int = 128,
) -> list[dict[str, Any]]:
    clean_total = segments[-1]["clean_end"] if segments else 0.0
    if clean_total <= 0.1:
        return []

    candidates: list[tuple[float, float, str]] = []

    t = 0.5
    while t < clean_total:
        candidates.append((t, clean_to_src(t, segments), "periodic"))
        t += max(2.0, interval)

    for m in markers:
        src_t = float(m.get("src_ms", 0)) / 1000.0 + 0.4
        ct = src_to_clean(src_t, segments)
        if ct is not None:
            candidates.append((ct, src_t, m.get("label", "checkpoint")))

    for st in detect_scene_changes(video_path):
        ct = src_to_clean(st, segments)
        if ct is not None:
            candidates.append((ct, st, "scene"))

    candidates.sort(key=lambda x: x[0])

    min_spacing = 2.0
    if len(candidates) > max_frames:
        min_spacing = max(2.0, clean_total / max_frames)

    chosen: list[tuple[float, float, str]] = []
    for ct, st, reason in candidates:
        if not chosen or (ct - chosen[-1][0]) >= min_spacing or reason not in ("periodic", "scene"):
            if chosen and (ct - chosen[-1][0]) < 0.8:
                continue
            chosen.append((ct, st, reason))
    chosen = chosen[:max_frames]

    frames_dir = prep_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    font = ImageFont.load_default()
    for candidate_font in (
        "/run/current-system/sw/share/X11/fonts/JetBrainsMonoNerdFont-Bold.ttf",
        "/etc/profiles/per-user/{}/share/fonts/truetype/NerdFonts/JetBrainsMonoNerdFont-Bold.ttf".format(
            os.environ.get("USER", "")
        ),
    ):
        if Path(candidate_font).is_file():
            try:
                font = ImageFont.truetype(candidate_font, 15)
                break
            except Exception:
                pass

    tile_w, tile_h = 480, 270
    tiles: list[tuple[Image.Image, float, float, str]] = []

    for idx, (ct, st, reason) in enumerate(chosen):
        out_jpg = frames_dir / f"f_{idx:04d}.jpg"
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-ss", f"{st:.3f}",
                "-i", video_path,
                "-frames:v", "1",
                "-vf", f"scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:color=#0d0e11",
                "-q:v", "4",
                str(out_jpg),
            ],
            check=False,
        )
        if out_jpg.is_file():
            im = Image.open(out_jpg).convert("RGB")
            draw = ImageDraw.Draw(im)
            badge = f" {fmt_tc(ct)} (src {fmt_tc(st)}) "
            draw.rectangle([6, 6, 6 + len(badge) * 8, 28], fill=(13, 14, 17))
            draw.text((10, 9), badge, fill=(230, 230, 234), font=font)
            tiles.append((im, ct, st, reason))

    sheets: list[dict[str, Any]] = []
    cols, rows = 4, 4
    per_sheet = cols * rows
    for s_idx in range(0, len(tiles), per_sheet):
        batch = tiles[s_idx:s_idx + per_sheet]
        sheet_im = Image.new("RGB", (cols * tile_w, rows * tile_h), (13, 14, 17))
        entries = []
        for pos, (tile_im, ct, st, reason) in enumerate(batch):
            r, c = divmod(pos, cols)
            sheet_im.paste(tile_im, (c * tile_w, r * tile_h))
            entries.append({
                "clean_t": round(ct, 2),
                "src_t": round(st, 2),
                "reason": reason,
            })
        sheet_path = prep_dir / f"sheet_{(s_idx // per_sheet) + 1:03d}.jpg"
        sheet_im.save(sheet_path, quality=88)
        sheets.append({
            "file": str(sheet_path),
            "frames": entries,
        })

    shutil.rmtree(frames_dir, ignore_errors=True)
    return sheets


def summarize_cursor_hints(
    cursor_events: list[dict[str, Any]],
    segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not cursor_events:
        return []
    hints: list[dict[str, Any]] = []
    bucket: dict[int, list[dict[str, Any]]] = {}
    for ev in cursor_events:
        src_t = float(ev.get("t_ms", 0)) / 1000.0
        ct = src_to_clean(src_t, segments)
        if ct is None:
            continue
        sec_bin = int(ct // 5) * 5
        bucket.setdefault(sec_bin, []).append(ev)

    for sec_bin in sorted(bucket):
        evs = bucket[sec_bin]
        avg_x = sum(e["x"] for e in evs) / len(evs)
        avg_y = sum(e["y"] for e in evs) / len(evs)
        cls_counts: dict[str, int] = {}
        for e in evs:
            c = e.get("cls") or ""
            if c:
                cls_counts[c] = cls_counts.get(c, 0) + 1
        top_cls = max(cls_counts, key=lambda k: cls_counts[k]) if cls_counts else ""
        hints.append({
            "clean_t": sec_bin,
            "x": round(avg_x, 3),
            "y": round(avg_y, 3),
            "window": top_cls,
        })
    return hints


def write_brief_markdown(ctx: dict[str, Any], brief_path: Path) -> None:
    lines = [
        f"# Video Edit Brief (Screen-First): {Path(ctx['video']).name}",
        "",
        f"- **Resolution / FPS:** {ctx['media']['width']}x{ctx['media']['height']} @ {ctx['media']['fps']:.2f} fps",
        f"- **Raw duration:** {fmt_tc(ctx['media']['duration'])}",
        f"- **Clean pre-cut duration:** {fmt_tc(ctx['clean_duration'])} ({len(ctx['segments'])} speech segments)",
        f"- **Rough Kdenlive project:** `{ctx['rough_kdenlive']}`",
        f"- **Contact sheets:** {len(ctx['contact_sheets'])} file(s) (`sheet_001.jpg`, ...)",
        "",
        "## Checkpoints & Notes",
    ]
    if ctx["checkpoints"]:
        for cp in ctx["checkpoints"]:
            ct_str = fmt_tc(cp["clean_t"]) if cp.get("clean_t") is not None else "cut"
            lines.append(f"- **[{ct_str} | src {fmt_tc(cp['src_ms']/1000.0)}]** {cp['label']}")
    else:
        lines.append("- *(None recorded)*")

    lines.extend(["", "## Transcript (Clean Timeline -> Source Time)"])
    for item in ctx["transcript"]:
        lines.append(
            f"- `[{fmt_tc(item['clean_start'])} - {fmt_tc(item['clean_end'])}]` "
            f"*(src {fmt_tc(item['src_start'])})*: {item['text']}"
        )

    if ctx["cursor_hints"]:
        lines.extend(["", "## Cursor & Active Window Focus (5s buckets)"])
        for h in ctx["cursor_hints"]:
            lines.append(
                f"- `{fmt_tc(h['clean_t'])}`: cursor=({h['x']:.2f}, {h['y']:.2f}) window=`{h['window']}`"
            )

    lines.extend([
        "",
        "---",
        "## Instructions for AI Editor -> Output `edit_plan.json`",
        "Style: **Screen-First** (zero extra assets, tight cuts, cursor-guided zooms, occasional 1-3 word plain monospace punchlines).",
        "Generate `edit_plan.json` (timestamps in **clean timeline seconds**):",
        "```json",
        json.dumps(
            {
                "frame_scale": 0.94,
                "enable_subtitles": True,
                "voice_gain_db": 2.0,
                "music": {
                    "path": "",
                    "base_db": -16.0,
                    "ducked_db": -27.0,
                },
                "sfx": {
                    "whoosh": "",
                    "pop": "",
                },
                "drop_clean_ranges": [
                    {"start": 12.4, "end": 15.0, "reason": "ramble / filler"}
                ],
                "chapters": [
                    {"at": 0.0, "title": "01 // Setup", "duration": 2.2}
                ],
                "punchlines": [
                    {"at": 4.5, "duration": 0.8, "text": "KEIN BOT.", "dim_bg": True}
                ],
                "zooms": [
                    {
                        "start": 18.0,
                        "end": 23.5,
                        "scale": 1.65,
                        "target": "cursor",
                        "sfx": "whoosh",
                    }
                ],
                "callouts": [
                    {"at": 20.0, "duration": 3.0, "title": "flake.nix", "subtitle": "Overlay & Home-Manager"}
                ],
            },
            indent=2,
            ensure_ascii=False,
        ),
        "```",
        "Then run: `vidbuild context.json edit_plan.json -o final.kdenlive`",
        "",
    ])
    brief_path.write_text("\n".join(lines), encoding="utf-8")


def cmd_prep(args: argparse.Namespace) -> int:
    defaults = load_defaults()
    w_cfg = defaults.get("whisper", {})

    video_path = str(Path(args.video).resolve())
    if not Path(video_path).is_file():
        print(f"Video not found: {video_path}", file=sys.stderr)
        return 1

    prep_dir = Path(args.out_dir) if args.out_dir else Path(f"{video_path}.vidpipe")
    prep_dir.mkdir(parents=True, exist_ok=True)

    print(f"[1/5] Probing media: {video_path}")
    media = probe_media(video_path)
    total_ms = int(round(media["duration"] * 1000.0))

    meta_file = meta_path_for_video(video_path)
    markers: list[dict[str, Any]] = []
    cursor_events: list[dict[str, Any]] = []
    if meta_file.is_file():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        markers = meta.get("markers", [])
        cursor_events = meta.get("cursor_events", [])
        print(f"      Loaded {len(markers)} OBS marker(s) and {len(cursor_events)} cursor event(s).")

    kept_ranges, checkpoints = compute_kept_intervals(markers, total_ms)

    audio_stream = args.audio_stream
    if audio_stream >= media["audio_streams"]:
        audio_stream = 0

    min_sil = 0.32 if args.tight else args.min_silence
    print(f"[2/5] Detecting silences on audio stream #{audio_stream}...")
    if media["audio_streams"] > 0:
        silences = detect_silences(video_path, audio_stream, args.noise_db, min_sil)
    else:
        silences = []
    if args.tight:
        segments = build_speech_segments(
            kept_ranges,
            silences,
            pad_before=0.06,
            pad_after=0.08,
            min_gap=0.14,
            min_seg_dur=0.18,
        )
    else:
        segments = build_speech_segments(kept_ranges, silences)
    clean_duration = segments[-1]["clean_end"] if segments else 0.0
    print(f"      Kept {len(segments)} speech segments ({fmt_tc(clean_duration)} clean vs {fmt_tc(media['duration'])} raw)")

    for cp in checkpoints:
        cp["clean_t"] = src_to_clean(cp["src_ms"] / 1000.0, segments)

    transcript: list[dict[str, Any]] = []
    srt_path = prep_dir / "subtitles.srt"
    if media["audio_streams"] > 0 and segments:
        print(f"[3/5] Transcribing with whisper-cli (lang={args.lang or w_cfg.get('language', 'de')}, model={args.model or w_cfg.get('model', 'medium')})...")
        clean_wav = prep_dir / "clean_audio.wav"
        extract_clean_wav(video_path, audio_stream, segments, clean_wav)
        transcript = run_whisper(
            clean_wav,
            args.model or w_cfg.get("model", "medium"),
            args.lang or w_cfg.get("language", "de"),
            args.prompt if args.prompt is not None else w_cfg.get("prompt", ""),
            prep_dir / "transcript",
            segments,
        )
        write_srt(transcript, srt_path)
    else:
        print("[3/5] Skipping Whisper (no audio stream or no speech segments).")

    print("[4/5] Building 4x4 timestamped contact sheets...")
    sheets = build_contact_sheets(video_path, segments, checkpoints, args.interval, prep_dir)
    cursor_hints = summarize_cursor_hints(cursor_events, segments)

    rough_kdenlive = Path(f"{video_path}.rough.kdenlive")
    ctx: dict[str, Any] = {
        "version": 1,
        "video": video_path,
        "prep_dir": str(prep_dir),
        "rough_kdenlive": str(rough_kdenlive),
        "media": media,
        "audio_stream": audio_stream,
        "clean_duration": round(clean_duration, 3),
        "kept_ranges": kept_ranges,
        "segments": segments,
        "checkpoints": checkpoints,
        "transcript": transcript,
        "srt_path": str(srt_path) if srt_path.is_file() else "",
        "contact_sheets": sheets,
        "cursor_events": cursor_events,
        "cursor_hints": cursor_hints,
    }

    print("[5/5] Generating rough Kdenlive cut & BRIEF.md...")
    rough_plan = {
        "frame_scale": 0.94,
        "enable_subtitles": bool(srt_path.is_file()),
        "chapters": [
            {
                "at": round(cp["clean_t"], 2),
                "title": cp["label"],
                "duration": 2.2,
            }
            for cp in checkpoints
            if cp.get("clean_t") is not None and not cp.get("is_note")
        ],
        "zooms": [],
        "callouts": [],
    }
    build_kdenlive_project(ctx, rough_plan, rough_kdenlive)

    ctx_path = prep_dir / "context.json"
    ctx_path.write_text(json.dumps(ctx, indent=2, ensure_ascii=False), encoding="utf-8")
    write_brief_markdown(ctx, prep_dir / "BRIEF.md")

    print("")
    print(f"Done! Edit Pack created in: {prep_dir}")
    print(f"  - AI Brief:        {prep_dir / 'BRIEF.md'}")
    print(f"  - Context JSON:    {ctx_path}")
    print(f"  - Contact sheets:  {len(sheets)} sheet(s)")
    print(f"  - Rough Kdenlive:  {rough_kdenlive}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    ctx = json.loads(Path(args.context).read_text(encoding="utf-8"))
    if args.plan:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    else:
        plan = {}

    out_path = Path(args.output) if args.output else Path(ctx["video"]).with_suffix(".edited.kdenlive")
    build_kdenlive_project(ctx, plan, out_path)
    print(f"Generated Kdenlive project: {out_path}")

    if shutil.which("melt") and not args.no_validate:
        res = subprocess.run(
            ["melt", "-query", "formats"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            val = subprocess.run(
                ["melt", str(out_path), "out=1", "-consumer", "null"],
                capture_output=True,
                text=True,
                check=False,
            )
            if val.returncode != 0:
                print(f"Warning: melt validation reported:\n{val.stderr}", file=sys.stderr)
            else:
                print("Verified MLT graph cleanly with melt.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="vidpipe", description="OBS -> Whisper/Vision -> Kdenlive Video Pipeline")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_obs = sub.add_parser("obs", help="Control OBS checkpoints & recording watcher")
    obs_sub = p_obs.add_subparsers(dest="obs_cmd", required=True)
    p_cp = obs_sub.add_parser("checkpoint", help="Mark a good checkpoint at current OBS record time")
    p_cp.add_argument("--label", default="", help="Optional section label")
    obs_sub.add_parser("redo", help="Mark redo back to the last checkpoint")
    p_scrap = obs_sub.add_parser("scrap", help="Scrap the last N seconds (bounded by last checkpoint)")
    p_scrap.add_argument("seconds", type=float, nargs="?", default=10.0)
    p_note = obs_sub.add_parser("note", help="Add a note marker for the AI editor")
    p_note.add_argument("text", nargs="+")
    obs_sub.add_parser("note-prompt", help="Prompt via zenity for an AI editor note")
    obs_sub.add_parser("status", help="Show OBS WebSocket & recording status")
    obs_sub.add_parser("watch", help="Run background OBS + Hyprland cursor/window watcher")

    p_prep = sub.add_parser("prep", help="Prune redos, detect silences, transcribe & build contact sheets")
    p_prep.add_argument("video", help="Path to OBS recording")
    p_prep.add_argument("-o", "--out-dir", default="", help="Output directory for edit pack")
    p_prep.add_argument("-l", "--lang", default="", help="Whisper language (default from config: de)")
    p_prep.add_argument("-m", "--model", default="", help="Whisper GGML model (default: medium)")
    p_prep.add_argument("--prompt", default=None, help="Whisper initial technical prompt")
    p_prep.add_argument("--audio-stream", type=int, default=0, help="Audio stream index for Mic (default: 0)")
    p_prep.add_argument("--noise-db", type=float, default=-34.0, help="Silence threshold in dB (default: -34)")
    p_prep.add_argument("--min-silence", type=float, default=0.45, help="Minimum silence duration in sec")
    p_prep.add_argument("--tight", action="store_true", help="Extra-snappy micro-cut silence trimming")
    p_prep.add_argument("--interval", type=float, default=8.0, help="Periodic screenshot interval in sec")

    p_build = sub.add_parser("build", help="Generate a polished .kdenlive project from context.json + edit_plan.json")
    p_build.add_argument("context", help="Path to context.json")
    p_build.add_argument("plan", nargs="?", default="", help="Path to edit_plan.json")
    p_build.add_argument("-o", "--output", default="", help="Output .kdenlive path")
    p_build.add_argument("--no-validate", action="store_true", help="Skip melt verification")

    args = parser.parse_args()

    if args.cmd == "obs":
        if args.obs_cmd == "checkpoint":
            return asyncio.run(cmd_obs_action("checkpoint", label=args.label))
        if args.obs_cmd == "redo":
            return asyncio.run(cmd_obs_action("redo"))
        if args.obs_cmd == "scrap":
            return asyncio.run(cmd_obs_action("scrap", scrap_sec=args.seconds))
        if args.obs_cmd == "note":
            return asyncio.run(cmd_obs_action("note", label=" ".join(args.text)))
        if args.obs_cmd == "note-prompt":
            res = subprocess.run(
                ["zenity", "--entry", "--title=OBS AI Note", "--text=Note at current recording timestamp:"],
                capture_output=True,
                text=True,
                check=False,
            )
            txt = res.stdout.strip()
            if not txt:
                return 0
            return asyncio.run(cmd_obs_action("note", label=txt))
        if args.obs_cmd == "status":
            return asyncio.run(cmd_obs_status())
        if args.obs_cmd == "watch":
            return asyncio.run(cmd_obs_watch())

    if args.cmd == "prep":
        return cmd_prep(args)
    if args.cmd == "build":
        return cmd_build(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
