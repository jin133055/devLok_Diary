"""
Devlok Diary - Phase 1 pipeline (all free tools).

Usage:
    python pipeline.py videos/story_001

Steps (each skips work that already exists, so you can re-run safely):
    1. Voiceover per scene   (edge-tts, Hindi)
    2. Image per scene       (Cloudflare Workers AI, FLUX.1 schnell)
    3. Video assembly        (FFmpeg: zoom effect or AI motion clip + voice + SFX + music)

Optional: put an animated clip at videos/<story>/motion/scene_01.mp4 to use it
instead of the zoom effect for that scene.

Needs: FFmpeg + ffprobe installed and on PATH.
"""
import asyncio
import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import edge_tts
import requests
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).parent
SFX_DIR = ROOT / "sfx_library"
MUSIC_DIR = ROOT / "music"

W, H, FPS = 1920, 1080, 25
TAIL_PAD = 0.6          # seconds of silence after each narration
MUSIC_VOLUME = 0.10
SFX_VOLUME = 0.5

CF_ACCOUNT_ID = os.getenv("CF_ACCOUNT_ID", "")
CF_API_TOKEN = os.getenv("CF_API_TOKEN", "")
CF_MODEL = "@cf/black-forest-labs/flux-1-schnell"


def run(cmd):
    """Run a command, show ffmpeg's error output if it fails."""
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr[-2000:])
        raise RuntimeError(f"Command failed: {' '.join(map(str, cmd[:3]))} ...")
    return result.stdout


def audio_duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", str(path)])
    return float(out.strip())


# ---------- 1. Voiceover ----------
async def _tts(text, voice, rate, out_path):
    await edge_tts.Communicate(text, voice, rate=rate).save(str(out_path))


def make_voice(script, vdir):
    adir = vdir / "audio"
    adir.mkdir(exist_ok=True)
    for i, scene in enumerate(script["scenes"], 1):
        out = adir / f"voice_{i:02d}.mp3"
        if out.exists():
            continue
        print(f"[voice] scene {i}")
        asyncio.run(_tts(scene["narration"], script.get("voice", "hi-IN-MadhurNeural"),
                         script.get("voice_rate", "+0%"), out))


# ---------- 2. Images ----------
def cf_image(prompt, out_path, retries=3):
    if not CF_ACCOUNT_ID or not CF_API_TOKEN:
        sys.exit("Set CF_ACCOUNT_ID and CF_API_TOKEN in your .env file.")
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/{CF_MODEL}"
    headers = {"Authorization": f"Bearer {CF_API_TOKEN}"}
    for attempt in range(1, retries + 1):
        try:
            r = requests.post(url, headers=headers,
                              json={"prompt": prompt, "steps": 6}, timeout=120)
            r.raise_for_status()
            if "application/json" in r.headers.get("content-type", ""):
                b64 = r.json()["result"]["image"]
                out_path.write_bytes(base64.b64decode(b64))
            else:
                out_path.write_bytes(r.content)
            return
        except Exception as e:
            print(f"[image] attempt {attempt} failed: {e}")
            time.sleep(3 * attempt)
    raise RuntimeError(f"Image generation failed for {out_path.name}")


def make_images(script, vdir):
    idir = vdir / "images"
    idir.mkdir(exist_ok=True)
    style = script.get("style_prompt", "")
    for i, scene in enumerate(script["scenes"], 1):
        out = idir / f"scene_{i:02d}.png"
        if out.exists():
            continue
        print(f"[image] scene {i}")
        cf_image(f"{scene['image_prompt']}. {style}", out)


# ---------- 3. Video ----------
def build_scene_clip(i, scene, vdir):
    img = vdir / "images" / f"scene_{i:02d}.png"
    motion = vdir / "motion" / f"scene_{i:02d}.mp4"   # optional AI-animated clip
    voice = vdir / "audio" / f"voice_{i:02d}.mp3"
    out = vdir / "clips" / f"clip_{i:02d}.mp4"
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        return out

    dur = audio_duration(voice) + TAIL_PAD
    frames = int(dur * FPS)

    if motion.exists():
        # Use the animated clip; loop it if the narration is longer than the clip
        print(f"[video] scene {i}: using AI motion clip")
        in_args = ["-stream_loop", "-1", "-i", str(motion)]
        vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,"
              f"crop={W}:{H},fps={FPS},format=yuv420p")
    else:
        # Fallback: slow zoom on the still image (alternate in/out per scene)
        in_args = ["-i", str(img)]
        if i % 2:
            zoom = "min(zoom+0.0007,1.25)"
        else:
            zoom = "if(eq(on,0),1.25,max(zoom-0.0007,1.0))"
        vf = (f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2},"
              f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
              f"d={frames}:s={W}x{H}:fps={FPS},format=yuv420p")

    cmd = ["ffmpeg", "-y"] + in_args + ["-i", str(voice)]
    sfx_name = scene.get("sfx_cue", "").strip()
    sfx_file = SFX_DIR / f"{sfx_name}.mp3" if sfx_name else None
    if sfx_file and sfx_file.exists():
        cmd += ["-i", str(sfx_file)]
        af = (f"[1:a]apad=pad_dur={TAIL_PAD}[v];[2:a]volume={SFX_VOLUME}[s];"
              f"[v][s]amix=inputs=2:duration=first:dropout_transition=0,volume=2[a]")
    else:
        if sfx_name:
            print(f"[video] SFX '{sfx_name}.mp3' not found in sfx_library, skipping")
        af = f"[1:a]apad=pad_dur={TAIL_PAD}[a]"

    fc = f"[0:v]{vf}[vid];{af}"
    cmd += ["-filter_complex", fc, "-map", "[vid]", "-map", "[a]",
            "-t", f"{dur:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "medium",
            "-crf", "20", "-c:a", "aac", "-ar", "44100", "-ac", "2", str(out)]
    print(f"[video] clip {i} ({dur:.1f}s)")
    run(cmd)
    return out


def make_video(script, vdir):
    clips = [build_scene_clip(i, s, vdir) for i, s in enumerate(script["scenes"], 1)]

    listfile = vdir / "clips" / "list.txt"
    listfile.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    joined = vdir / "clips" / "joined.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listfile),
         "-c", "copy", str(joined)])

    final = vdir / "output.mp4"
    music = MUSIC_DIR / f"{script.get('music', '')}.mp3"
    if script.get("music") and music.exists():
        print("[video] adding background music")
        run(["ffmpeg", "-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(music),
             "-filter_complex",
             f"[1:a]volume={MUSIC_VOLUME}[m];"
             f"[0:a][m]amix=inputs=2:duration=first:dropout_transition=0,volume=2[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", str(final)])
    else:
        print("[video] no music file found, skipping music")
        joined.replace(final)
    print(f"\nDone: {final}")


def main():
    if len(sys.argv) < 2:
        sys.exit("Usage: python pipeline.py videos/story_001")
    vdir = Path(sys.argv[1])
    script = json.loads((vdir / "script.json").read_text(encoding="utf-8"))
    make_voice(script, vdir)
    make_images(script, vdir)
    make_video(script, vdir)


if __name__ == "__main__":
    main()
