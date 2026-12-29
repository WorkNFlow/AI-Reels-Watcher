#!/usr/bin/env python3
"""Cross-platform Instagram Reels collector for Google Chrome (macOS / Windows / Linux).

Two clean backends:
- `native` (macOS recommended): ScreenCaptureKit + Vision OCR + Chrome Apple Events
  (no debugging port needed, captures Chrome window audio even when Mac speakers are muted).
- `cdp` (Windows / Linux / macOS universal): attaches to Google Chrome launched with
  `--remote-debugging-port=9222` + records screen/audio via `ffmpeg`.

Features:
- Skips already-seen Reels (URL deduplication)
- Optional likes > min_likes gate before recording
- Auto-unmutes Reels player and resumes paused video (`video.play()`, never accidental toggle)
- Stops recording cleanly on loop detection (native) or max_record_seconds
- Immediately stops on CAPTCHA / login / warning screens (never attempts to bypass)
- Always returns the tab back to https://www.instagram.com/ when finished
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import db  # noqa: E402

IG_CAPTURE = ROOT / "src" / "macos" / "ig_capture"
BUFFER_REC = ROOT / "buffer" / "recording"
BUFFER_READY = ROOT / "buffer" / "ready"
CONFIG_PATH = ROOT / "config.yaml"
CONFIG_EXAMPLE = ROOT / "config.example.yaml"

ALERT_KEYWORDS = [
    "try again later",
    "we limit how often",
    "help us confirm it's you",
    "confirm your account",
    "suspicious activity",
    "verify you are human",
    "enter the code",
    "captcha",
    "account has been suspended",
    "log in to instagram",
    "попробуйте позже",
    "мы ограничиваем",
    "подтвердите, что это вы",
    "подтвердите свой аккаунт",
    "подозрительная активность",
    "введите код",
    "войти в instagram",
    "аккаунт заблокирован",
    "проверка безопасности",
]

JS_UNMUTE_PLAY = """(function(){
  var actions = [];
  var btns = document.querySelectorAll('svg[aria-label]');
  for (var i = 0; i < btns.length; i++) {
    var lbl = (btns[i].getAttribute('aria-label') || '').toLowerCase();
    if (lbl.indexOf('muted') !== -1 || lbl.indexOf('audio is muted') !== -1 ||
        lbl.indexOf('выключен') !== -1 || lbl.indexOf('без звука') !== -1 ||
        lbl.indexOf('включить звук') !== -1 || lbl.indexOf('unmute') !== -1) {
      var b = btns[i].closest('button, [role=button]');
      if (b) { b.click(); actions.push('clicked_unmute_btn'); break; }
    }
  }
  var vids = document.querySelectorAll('video');
  var best = null, bestArea = 0;
  for (var j = 0; j < vids.length; j++) {
    var v = vids[j];
    var r = v.getBoundingClientRect();
    var vis = r.width > 120 && r.height > 120 && r.bottom > 0 && r.top < window.innerHeight;
    if (vis && r.width * r.height > bestArea) { best = v; bestArea = r.width * r.height; }
    if (v.muted || v.volume === 0) {
      v.muted = false;
      if (v.volume === 0) v.volume = 1.0;
      actions.push('unmuted_video_prop');
    }
  }
  if (best && best.paused) {
    try { best.play().catch(function(){}); } catch(e) {}
    actions.push('resumed_paused_video');
  }
  return actions.length ? Array.from(new Set(actions)).join(',') : 'already_playing_unmuted';
})()"""

JS_NEXT_REEL = """(function(){
  var els = document.querySelectorAll('div');
  var moved = false;
  var h = window.innerHeight || 800;
  for (var i = 0; i < els.length; i++) {
    var el = els[i];
    var st = window.getComputedStyle(el);
    if ((st.overflowY === 'scroll' || st.overflowY === 'auto') && el.scrollHeight > el.clientHeight + 200) {
      el.scrollBy({top: el.clientHeight, behavior: 'smooth'});
      moved = true; break;
    }
  }
  if (!moved) { window.scrollBy({top: h, behavior: 'smooth'}); }
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', code: 'ArrowDown', keyCode: 40, bubbles: true}));
  return 'ok';
})()"""


def load_config() -> dict:
    path = CONFIG_PATH if CONFIG_PATH.exists() else CONFIG_EXAMPLE
    defaults = {
        "backend": "auto",
        "browser": {
            "app_name": "Google Chrome",
            "cdp_url": "http://127.0.0.1:9222",
            "reels_url": "https://www.instagram.com/reels/",
            "return_home_url": "https://www.instagram.com/",
        },
        "instagram": {
            "min_likes": 5000,
            "fail_open_on_unknown_likes": True,
            "min_record_seconds": 6,
            "max_record_seconds": 60,
            "trim_tail_seconds": 1.0,
            "pause_between_reels_min": 1.5,
            "pause_between_reels_max": 3.5,
            "max_ready_buffer": 12,
            "default_batch_size": 20,
        },
        "cdp_capture": {"audio_device": "auto", "video_size": "", "fps": 15},
    }
    if not path.exists():
        return defaults
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for k in ("browser", "instagram", "cdp_capture"):
            if isinstance(loaded.get(k), dict):
                defaults[k].update(loaded[k])
        if loaded.get("backend"):
            defaults["backend"] = loaded["backend"]
    except Exception as e:
        print(f"[collector] warning: failed to parse {path}: {e}", flush=True)
    return defaults


def parse_human_number(raw: str) -> int | None:
    s = raw.strip().lower().replace("\u00a0", " ")
    if not s or ":" in s or "/" in s:
        return None
    mult = 1.0
    for suffix, factor in (("млн", 1_000_000), ("тыс.", 1_000), ("тыс", 1_000), ("b", 1_000_000_000), ("m", 1_000_000), ("k", 1_000)):
        if s.endswith(suffix):
            mult = factor
            s = s[: -len(suffix)].strip()
            break
    if mult == 1.0:
        if s.startswith("0") and len(s) > 1 and not s.startswith(("0.", "0,")):
            return None
        digits = "".join(ch for ch in s if ch.isdigit())
        return int(digits) if digits else None
    s = s.replace(",", ".").replace(" ", "")
    try:
        return int(round(float(s) * mult))
    except ValueError:
        return None


def extract_reel_key(url: str) -> str:
    clean = url.split("?")[0].rstrip("/")
    parts = clean.split("/reels/")
    if len(parts) == 2 and parts[1]:
        return f"ig:{clean}"
    if "/reel/" in clean:
        return f"ig:{clean}"
    return ""


def trim_tail_ffmpeg(src: Path, dst: Path, duration_sec: float, trim_tail_sec: float) -> bool:
    if not shutil.which("ffmpeg"):
        return False
    keep = max(3.0, duration_sec - trim_tail_sec)
    res = subprocess.run(
        ["ffmpeg", "-y", "-i", str(src), "-t", f"{keep:.2f}", "-c", "copy", str(dst)],
        capture_output=True,
        text=True,
    )
    return res.returncode == 0 and dst.exists() and dst.stat().st_size > 10_000


# ---------------- macOS Native Backend ----------------

def osascript(script: str) -> tuple[int, str, str]:
    res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    return res.returncode, res.stdout.strip(), res.stderr.strip()


def macos_eval_js(app_name: str, win_idx: int, js: str) -> str:
    escaped = js.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    rc, out, _ = osascript(f'tell application "{app_name}" to tell active tab of window {win_idx} to execute javascript "{escaped}"')
    return out if rc == 0 else "error"


def run_ig_capture(args: list[str], timeout: int = 90) -> dict:
    res = subprocess.run([str(IG_CAPTURE)] + args, capture_output=True, text=True, timeout=timeout)
    out = res.stdout.strip()
    if not out:
        return {"ok": False, "error": res.stderr.strip() or f"exit_code={res.returncode}"}
    try:
        return json.loads(out.splitlines()[-1])
    except json.JSONDecodeError:
        return {"ok": False, "error": f"bad_json: {out[:200]}"}


class MacOSNativeBackend:
    def __init__(self, cfg: dict, window_index: int, window_id: int | None):
        self.app_name = cfg["browser"]["app_name"]
        self.win_idx = window_index
        self.win_args = ["--app", self.app_name, "--window-index", str(window_index)]
        if window_id is not None:
            self.win_args += ["--window-id", str(window_id)]

    def get_url(self) -> str:
        rc, out, _ = osascript(f'tell application "{self.app_name}" to get URL of active tab of window {self.win_idx}')
        return out if rc == 0 else ""

    def navigate(self, url: str) -> None:
        osascript(f'tell application "{self.app_name}" to set URL of active tab of window {self.win_idx} to "{url}"')

    def reload(self) -> None:
        osascript(f'tell application "{self.app_name}" to tell active tab of window {self.win_idx} to reload')
        time.sleep(5)

    def ensure_playing_unmuted(self) -> str:
        return macos_eval_js(self.app_name, self.win_idx, JS_UNMUTE_PLAY)

    def next_reel(self) -> None:
        macos_eval_js(self.app_name, self.win_idx, JS_NEXT_REEL)

    def check_likes_and_alert(self) -> dict:
        return run_ig_capture(["ocr-likes"] + self.win_args, timeout=30)

    def record(self, out_path: Path, min_sec: int, max_sec: int) -> dict:
        return run_ig_capture(
            ["record", "--out", str(out_path), "--min-seconds", str(min_sec), "--max-seconds", str(max_sec)] + self.win_args,
            timeout=max_sec + 25,
        )


# ---------------- Cross-platform Chrome CDP Backend (Windows / Linux / macOS) ----------------

class ChromeCDPBackend:
    def __init__(self, cfg: dict):
        import websocket  # type: ignore

        self.cdp_url = cfg["browser"]["cdp_url"].rstrip("/")
        self.cap_cfg = cfg["cdp_capture"]
        self.ws_mod = websocket
        self.msg_id = 0
        self.ws = self._connect()

    def _connect(self):
        with urllib.request.urlopen(f"{self.cdp_url}/json/list", timeout=10) as resp:
            tabs = json.loads(resp.read().decode("utf-8"))
        page = next((t for t in tabs if t.get("type") == "page" and "instagram.com" in t.get("url", "")), None)
        if page is None:
            page = next((t for t in tabs if t.get("type") == "page"), None)
        if not page or not page.get("webSocketDebuggerUrl"):
            raise RuntimeError(
                f"No Chrome page found at {self.cdp_url}. Start Chrome with --remote-debugging-port=9222"
            )
        return self.ws_mod.create_connection(page["webSocketDebuggerUrl"], timeout=15)

    def _send(self, method: str, params: dict | None = None) -> dict:
        self.msg_id += 1
        cid = self.msg_id
        self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == cid:
                return msg.get("result", {})

    def eval_js(self, expr: str):
        res = self._send("Runtime.evaluate", {"expression": expr, "returnByValue": True})
        return res.get("result", {}).get("value")

    def get_url(self) -> str:
        return str(self.eval_js("location.href") or "")

    def navigate(self, url: str) -> None:
        self._send("Page.navigate", {"url": url})

    def reload(self) -> None:
        self._send("Page.reload", {"ignoreCache": False})
        time.sleep(5)

    def ensure_playing_unmuted(self) -> str:
        return str(self.eval_js(JS_UNMUTE_PLAY) or "error")

    def next_reel(self) -> None:
        self.eval_js(JS_NEXT_REEL)

    def check_likes_and_alert(self) -> dict:
        text = str(self.eval_js("document.body ? document.body.innerText.slice(0, 4000) : ''") or "")
        low = text.lower()
        for kw in ALERT_KEYWORDS:
            if kw in low:
                return {"ok": True, "alert_detected": True, "alert_reason": kw, "likes_estimate": None, "likes_raw": None}

        # Try optional Tesseract OCR on screenshot if installed; otherwise fail_open
        likes = None
        likes_raw = None
        if shutil.which("tesseract"):
            try:
                import pytesseract  # type: ignore
                from PIL import Image  # type: ignore
                import io

                shot = self._send("Page.captureScreenshot", {"format": "png"})
                img = Image.open(io.BytesIO(base64.b64decode(shot["data"])))
                w, h = img.size
                crop = img.crop((int(w * 0.56), int(h * 0.30), int(w * 0.74), int(h * 0.92)))
                ocr_txt = pytesseract.image_to_string(crop)
                for line in ocr_txt.splitlines():
                    val = parse_human_number(line)
                    if val is not None and 0 <= val <= 500_000_000:
                        likes = val
                        likes_raw = line.strip()
                        break
            except Exception:
                pass
        return {"ok": True, "alert_detected": False, "alert_reason": None, "likes_estimate": likes, "likes_raw": likes_raw}

    def record(self, out_path: Path, min_sec: int, max_sec: int) -> dict:
        if not shutil.which("ffmpeg"):
            return {"ok": False, "error": "ffmpeg is required for cdp backend"}

        # Determine OS-specific ffmpeg capture input
        system = platform.system()
        fps = str(self.cap_cfg.get("fps", 15))
        video_size = str(self.cap_cfg.get("video_size") or "")
        audio_dev = str(self.cap_cfg.get("audio_device") or "auto")

        cmd = ["ffmpeg", "-y", "-t", str(max_sec)]
        has_audio = False
        if system == "Windows":
            cmd += ["-f", "gdigrab", "-framerate", fps]
            if video_size:
                cmd += ["-video_size", video_size]
            cmd += ["-i", "desktop"]
            if audio_dev != "auto":
                cmd += ["-f", "dshow", "-i", f"audio={audio_dev}"]
                has_audio = True
        elif system == "Linux":
            display = os.environ.get("DISPLAY", ":0.0")
            cmd += ["-f", "x11grab", "-framerate", fps]
            if video_size:
                cmd += ["-video_size", video_size]
            cmd += ["-i", display]
            pulse_src = "default" if audio_dev == "auto" else audio_dev
            cmd += ["-f", "pulse", "-i", pulse_src]
            has_audio = True
        else:
            cmd += ["-f", "avfoundation", "-framerate", fps, "-i", "1:none"]

        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p"]
        if has_audio:
            cmd += ["-c:a", "aac", "-b:a", "128k"]
        cmd += ["-movflags", "+faststart", str(out_path)]

        # Stop early when the Reel's HTML5 video loops (currentTime drops back down)
        start_ts = time.time()
        last_ct = 0.0
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        stop_reason = "max_seconds"
        try:
            while time.time() - start_ts < max_sec:
                time.sleep(0.5)
                if proc.poll() is not None:
                    break
                elapsed = time.time() - start_ts
                ct = self.eval_js(
                    "(function(){var v=document.querySelector('video');return v?v.currentTime:0;})()"
                )
                try:
                    ct_f = float(ct or 0)
                except (TypeError, ValueError):
                    ct_f = 0.0
                if elapsed >= min_sec and last_ct > 3.0 and ct_f + 1.0 < last_ct:
                    stop_reason = "loop_detected"
                    break
                last_ct = max(last_ct, ct_f)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

        dur = round(time.time() - start_ts, 2)
        return {
            "ok": out_path.exists() and out_path.stat().st_size > 10_000,
            "output": str(out_path),
            "stop_reason": stop_reason,
            "duration_seconds": dur,
            "has_audio": has_audio,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Cross-platform Instagram Reels collector")
    parser.add_argument("--backend", choices=["auto", "native", "cdp"], default=None)
    parser.add_argument("--account", default="en", help="Account/language tag (e.g. en, ru)")
    parser.add_argument("--batch", type=int, default=None, help="Reels to inspect (0 = unlimited)")
    parser.add_argument("--min-likes", type=int, default=None)
    parser.add_argument("--window-index", type=int, default=1, help="1-based Chrome window index (macOS native)")
    parser.add_argument("--window-id", type=int, default=None, help="Explicit SCWindow ID (macOS native)")
    parser.add_argument("--no-open-reels", action="store_true")
    parser.add_argument("--no-return-home", action="store_true")
    args = parser.parse_args()

    db.ensure_dirs()
    cfg = load_config()
    ig_cfg = cfg["instagram"]
    backend_name = args.backend or cfg["backend"]
    if backend_name == "auto":
        backend_name = "native" if (platform.system() == "Darwin" and IG_CAPTURE.exists()) else "cdp"

    backend = (
        MacOSNativeBackend(cfg, args.window_index, args.window_id)
        if backend_name == "native"
        else ChromeCDPBackend(cfg)
    )

    batch = int(ig_cfg["default_batch_size"]) if args.batch is None else args.batch
    min_likes = int(ig_cfg["min_likes"]) if args.min_likes is None else args.min_likes
    home_url = str(cfg["browser"]["return_home_url"])
    reels_url = str(cfg["browser"]["reels_url"])
    seen = db.load_seen_keys()
    status_section = f"instagram_{args.account}"

    if not args.no_open_reels and "/reel" not in backend.get_url():
        backend.navigate(reels_url)
        time.sleep(5)

    inspected = 0
    recorded = 0
    skipped_likes = 0
    skipped_seen = 0
    short_loop_streak = 0
    last_url = ""
    same_url_streak = 0

    db.update_status(status_section, {"state": "running", "backend": backend_name, "account": args.account, "inspected": 0, "recorded": 0, "last_alert": None})

    try:
        while batch == 0 or inspected < batch:
            ready_count = len(list(BUFFER_READY.glob("*.mp4")))
            if ready_count >= int(ig_cfg["max_ready_buffer"]):
                print(f"[IG:{args.account}] buffer full ({ready_count}), waiting 15s...", flush=True)
                time.sleep(15)
                continue

            url = backend.get_url()
            if url and url == last_url:
                same_url_streak += 1
                if same_url_streak >= 2:
                    print(f"[IG:{args.account}] stuck on {url}, reloading...", flush=True)
                    backend.reload()
                    same_url_streak = 0
                    continue
            else:
                same_url_streak = 0
                last_url = url

            url_key = extract_reel_key(url)
            if url_key and url_key in seen:
                skipped_seen += 1
                print(f"[IG:{args.account}] already seen: {url}", flush=True)
                backend.next_reel()
                time.sleep(random.uniform(ig_cfg["pause_between_reels_min"], ig_cfg["pause_between_reels_max"]))
                continue

            ocr = backend.check_likes_and_alert()
            if not ocr.get("ok"):
                print(f"[IG:{args.account}] ERROR: {ocr.get('error')}", flush=True)
                db.update_status(status_section, {"state": "error", "error": ocr.get("error")})
                break

            if ocr.get("alert_detected"):
                reason = ocr.get("alert_reason") or "instagram_alert"
                print(f"[IG:{args.account}] STOP — alert/CAPTCHA detected: {reason}", flush=True)
                db.update_status(status_section, {"state": "paused_alert", "last_alert": reason})
                break

            inspected += 1
            likes = ocr.get("likes_estimate")
            likes_raw = ocr.get("likes_raw")

            if likes is not None and likes <= min_likes:
                skipped_likes += 1
                print(f"[IG:{args.account} #{inspected}] SKIP likes={likes_raw or likes} <= {min_likes}", flush=True)
                if url_key:
                    db.mark_seen(url_key, "skipped_likes", url=url, metric=likes, reason=f"<={min_likes}")
                    seen.add(url_key)
                backend.next_reel()
                time.sleep(random.uniform(ig_cfg["pause_between_reels_min"], ig_cfg["pause_between_reels_max"]))
                continue

            if likes is None and not ig_cfg["fail_open_on_unknown_likes"]:
                skipped_likes += 1
                print(f"[IG:{args.account} #{inspected}] SKIP unknown likes", flush=True)
                backend.next_reel()
                time.sleep(random.uniform(ig_cfg["pause_between_reels_min"], ig_cfg["pause_between_reels_max"]))
                continue

            audio_state = backend.ensure_playing_unmuted()
            if audio_state not in ("already_playing_unmuted", "error"):
                print(f"[IG:{args.account} #{inspected}] Audio: {audio_state}", flush=True)

            clip_id = datetime.now().strftime(f"ig_{args.account}_%Y%m%d_%H%M%S_%f")[:-3]
            rec_path = BUFFER_REC / f"{clip_id}.mp4"
            trimmed_path = BUFFER_REC / f"{clip_id}_trim.mp4"
            ready_mp4 = BUFFER_READY / f"{clip_id}.mp4"
            ready_meta = BUFFER_READY / f"{clip_id}.json"

            print(f"[IG:{args.account} #{inspected}] RECORD {clip_id} (likes={likes_raw or likes or 'unknown'})...", flush=True)
            rec = backend.record(rec_path, int(ig_cfg["min_record_seconds"]), int(ig_cfg["max_record_seconds"]))
            if not rec.get("ok") or not rec_path.exists():
                print(f"[IG:{args.account} #{inspected}] record failed: {rec.get('error')}", flush=True)
                backend.next_reel()
                time.sleep(random.uniform(ig_cfg["pause_between_reels_min"], ig_cfg["pause_between_reels_max"]))
                continue

            dur = float(rec.get("duration_seconds", 0))
            stop_reason = str(rec.get("stop_reason", ""))
            final_src = rec_path
            if stop_reason == "loop_detected" and float(ig_cfg["trim_tail_seconds"]) > 0 and dur > 4:
                if trim_tail_ffmpeg(rec_path, trimmed_path, dur, float(ig_cfg["trim_tail_seconds"])):
                    rec_path.unlink(missing_ok=True)
                    final_src = trimmed_path

            final_url = backend.get_url() or url
            os.replace(final_src, ready_mp4)

            meta = {
                "id": clip_id,
                "account": args.account,
                "url": final_url,
                "likes_estimate": likes,
                "likes_raw": likes_raw,
                "duration_seconds": dur,
                "stop_reason": stop_reason,
                "has_audio": bool(rec.get("has_audio", False)),
                "video_path": str(ready_mp4),
                "captured_at": db.now_iso(),
            }
            ready_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            recorded += 1
            print(f"[IG:{args.account} #{inspected}] READY {clip_id}.mp4 ({dur:.1f}s, {stop_reason}, audio={meta['has_audio']})", flush=True)

            db.update_status(status_section, {"state": "running", "inspected": inspected, "recorded": recorded, "skipped_likes": skipped_likes, "skipped_seen": skipped_seen})

            if stop_reason == "loop_detected" and dur <= float(ig_cfg["min_record_seconds"]) + 1.0:
                short_loop_streak += 1
                if short_loop_streak >= 3:
                    print(f"[IG:{args.account}] {short_loop_streak} consecutive short loops, reloading tab...", flush=True)
                    backend.reload()
                    short_loop_streak = 0
            else:
                short_loop_streak = 0

            backend.next_reel()
            time.sleep(random.uniform(ig_cfg["pause_between_reels_min"], ig_cfg["pause_between_reels_max"]))

    except KeyboardInterrupt:
        print(f"\n[IG:{args.account}] Stopped by user.", flush=True)
        db.update_status(status_section, {"state": "stopped_by_user"})
    else:
        cur = db.stats().get("status", {}).get(status_section, {}).get("state")
        if cur == "running":
            db.update_status(status_section, {"state": "batch_complete", "inspected": inspected, "recorded": recorded})
    finally:
        if not args.no_return_home:
            print(f"[IG:{args.account}] Returning Chrome to {home_url}", flush=True)
            backend.navigate(home_url)

    print(json.dumps({"ok": True, "backend": backend_name, "inspected": inspected, "recorded": recorded, "skipped_likes": skipped_likes, "skipped_seen": skipped_seen}, ensure_ascii=False))


if __name__ == "__main__":
    main()
