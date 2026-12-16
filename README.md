# Devlok Diary - video automation

Turns a `script.json` (Hindi narration + image prompts) into a finished video
using free tools: edge-tts (voice), Cloudflare Workers AI (images), FFmpeg (video).

## Setup
1. Install Python 3.11+ and FFmpeg (check: `ffmpeg -version`).
2. `python -m venv venv` then activate it
   (Windows: `venv\Scripts\activate`, Mac: `source venv/bin/activate`).
3. `pip install -r requirements.txt`
4. Copy `.env.example` to `.env` and add your Cloudflare Account ID and API token.

## Run
    python pipeline.py videos/story_001

Output: `videos/story_001/output.mp4`

Optional: add `music/calm.mp3` and SFX files in `sfx_library/` (e.g. wind.mp3, bell.mp3).
Optional: put animated clips at `videos/story_001/motion/scene_01.mp4` to replace the zoom effect.
