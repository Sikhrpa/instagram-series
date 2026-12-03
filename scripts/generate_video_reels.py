#!/usr/bin/env python3
"""
SikhRPA Firearm Basics — Monthly AI Video Reels Generator
=========================================================
Generates 10-15 second vertical (9:16) photorealistic firearm-safety Reels
featuring SikhRPA's recurring Sikh characters (Instructor Harpreet Singh &
Student Simran Kaur) using Google's Gemini Omni 1.2 Flash API
(`gemini-omni-1.2-flash`) via the official `google-genai` Interactions API.

Key features:
  - Character consistency via locked reference photos in `assets/characters/`
    (up to 6 reference images per request: 3 per character x up to 2 characters).
  - Native 3-15s 9:16 vertical video with synchronized spoken audio.
  - Multi-turn conversational editing (`--edit <episode_id> --edit-prompt ...`)
    using the stored `interaction_id` so small fixes don't require regenerating
    from scratch.
  - Pixel-accurate English + Gurmukhi caption overlays, SikhRPA crest pill,
    9:16 Reels cover thumbnail, and branded 1.8s end card composited via
    Playwright + ffmpeg (keeps Gurmukhi ligatures crisp and avoids AI text artifacts).
  - Built-in Meta Firearm-Education Policy Guardrail Audit on all copy/hashtags.
  - Idempotent tracking in `video_generation_state.json` and seamless
    registration into `publish_manifest.json` + `publish_state.json` for
    `scripts/auto_post.py` (only publishes after PR review & merge to `main`).

Required Environment Variable (for live generation):
  GEMINI_API_KEY   - Paid Google AI Studio / Gemini API key

Examples:
  # Validate catalog, character refs, Meta policy, and preview next batch of 4
  python3 scripts/generate_video_reels.py --batch-next 4 --dry-run

  # Generate the next 4 ungenerated episodes (monthly batch) at 720p (~$0.07/s)
  python3 scripts/generate_video_reels.py --batch-next 4 --register-manifest

  # Generate a single episode (great for first test)
  python3 scripts/generate_video_reels.py --episode reel-01 --register-manifest

  # Conversationally edit a previously generated episode without starting over
  python3 scripts/generate_video_reels.py --edit reel-01 \
      --edit-prompt "Make his smile slightly warmer and brighten the classroom windows"

  # Local offline end-to-end test (overlays + ffmpeg + cover + manifest check)
  python3 scripts/generate_video_reels.py --episode reel-01 --mock-render
"""

from __future__ import annotations

import argparse
import base64
import html as html_lib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
EPISODES_PATH = ROOT_DIR / "scripts" / "video_episodes.json"
GEN_STATE_PATH = ROOT_DIR / "video_generation_state.json"
MANIFEST_PATH = ROOT_DIR / "publish_manifest.json"
PUBLISH_STATE_PATH = ROOT_DIR / "publish_state.json"
LOGO_PATH = ROOT_DIR / "assets" / "srpa-logo.png"
MEDIA_REELS_DIR = ROOT_DIR / "media" / "reels"
MEDIA_RAW_DIR = ROOT_DIR / "media" / "reels-raw"
MEDIA_COVERS_DIR = ROOT_DIR / "media" / "jpg" / "reels"
RAW_BASE_URL = "https://raw.githubusercontent.com/Sikhrpa/instagram-series/main"

# Estimated Gemini Omni 1.2 Flash pricing per second (Dec 2026 published guidance)
COST_PER_SEC_USD = {
    "360p": 0.035,
    "720p": 0.07,
    "1080p": 0.14,
    "4k": 0.28,
}

# Meta Firearm-Education Policy banned terms (mirrors scripts/generate_all.py)
BANNED_COMMERCIAL_PATTERNS = [
    r"\bfor sale\b",
    r"\bbuy now\b",
    r"\bpromo code\b",
    r"\bcoupon\b",
    r"\bdiscount code\b",
    r"\bgiveaway\b",
    r"\braffle\b",
    r"\bsweepstakes\b",
    r"\bwin a gun\b",
    r"\bwin a firearm\b",
    r"\bprivate transfer\b",
    r"\bdm to buy\b",
    r"\bshop firearms\b",
    r"\$\d+",
]
BANNED_HASHTAGS = {
    "#gunsforsale",
    "#gunshop",
    "#gunstore",
    "#gungiveaway",
    "#ammoforsale",
    "#2adeals",
    "#gunporn",
    "#pewpewlife",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_catalog() -> dict[str, Any]:
    if not EPISODES_PATH.exists():
        raise FileNotFoundError(f"Episode catalog not found: {EPISODES_PATH}")
    return json.loads(EPISODES_PATH.read_text(encoding="utf-8"))


def load_gen_state() -> dict[str, Any]:
    if GEN_STATE_PATH.exists():
        return json.loads(GEN_STATE_PATH.read_text(encoding="utf-8"))
    return {"episodes": {}}


def save_gen_state(state: dict[str, Any]) -> None:
    GEN_STATE_PATH.write_text(
        json.dumps(state, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def audit_meta_policy(episode: dict[str, Any]) -> list[str]:
    """Audit episode copy & hashtags against Meta firearm-education guardrails."""
    issues: list[str] = []
    caption_full = f"{episode['ig_caption']}\n\n{episode['hashtags']}".strip()
    if len(caption_full) > 2200:
        issues.append(f"Caption + hashtags exceeds Instagram 2,200-char limit ({len(caption_full)})")

    haystack = f"{episode['title']}\n{episode['ig_caption']}\n{episode.get('story_prompt', '')}".lower()
    for pat in BANNED_COMMERCIAL_PATTERNS:
        if re.search(pat, haystack, flags=re.IGNORECASE):
            issues.append(f"Matches banned commercial/sales pattern: {pat}")

    tags = {t.strip().lower() for t in episode["hashtags"].split() if t.strip().startswith("#")}
    bad_tags = tags.intersection(BANNED_HASHTAGS)
    if bad_tags:
        issues.append(f"Contains banned/flagged hashtags: {sorted(bad_tags)}")

    dur = int(episode.get("duration_sec", 12))
    if not (3 <= dur <= 15):
        issues.append(f"duration_sec={dur} outside Gemini Omni 1.2 Flash range (3..15)")

    return issues


def resolve_reference_images(catalog: dict[str, Any], episode: dict[str, Any]) -> list[Path]:
    """Collect up to 6 reference images (max 3 per character x 2 characters)."""
    chars = catalog.get("characters", {})
    selected: list[Path] = []
    for char_key in episode.get("characters", []):
        if char_key not in chars:
            raise ValueError(f"Unknown character '{char_key}' in episode {episode['episode_id']}")
        refs = chars[char_key].get("reference_images", [])[:3]
        for rel in refs:
            p = (ROOT_DIR / rel).resolve()
            if not p.exists():
                raise FileNotFoundError(
                    f"Missing reference image '{rel}' for character '{char_key}' ({p})"
                )
            selected.append(p)
    if len(selected) > 6:
        selected = selected[:6]
    return selected


def select_episodes(
    catalog: dict[str, Any],
    gen_state: dict[str, Any],
    *,
    episode_id: str | None,
    batch_next: int | None,
    batch_num: int | None,
    force: bool,
) -> list[dict[str, Any]]:
    episodes = catalog["episodes"]
    done_map = gen_state.get("episodes", {})

    if episode_id:
        target = episode_id.strip().lower()
        matches = [
            ep for ep in episodes
            if ep["episode_id"].lower() == target or ep["slug"].lower() == target
        ]
        if not matches:
            raise ValueError(f"Episode '{episode_id}' not found in {EPISODES_PATH.name}")
        return matches

    if batch_num is not None:
        matches = [ep for ep in episodes if ep.get("batch") == batch_num]
        if not force:
            matches = [
                ep for ep in matches
                if done_map.get(ep["episode_id"], {}).get("status") != "generated"
            ]
        return matches

    count = batch_next if batch_next is not None else 4
    pending = []
    for ep in episodes:
        st = done_map.get(ep["episode_id"], {}).get("status")
        if force or st != "generated":
            pending.append(ep)
        if len(pending) >= count:
            break
    return pending


def _extract_video_from_interaction(
    client: Any,
    interaction: Any,
    out_path: Path,
    api_key: str,
) -> None:
    """Download or decode the generated MP4 from a completed Gemini Interactions response."""
    # 1. SDK convenience helper: interaction.output_video
    out_vid = getattr(interaction, "output_video", None)
    if out_vid is not None:
        data = getattr(out_vid, "data", None)
        if data:
            raw = base64.b64decode(data) if isinstance(data, str) else bytes(data)
            out_path.write_bytes(raw)
            return
        uri = getattr(out_vid, "uri", None)
        if uri:
            _download_video_uri(client, uri, out_path, api_key)
            return

    # 2. Fallback: inspect interaction.steps / interaction.outputs
    containers = getattr(interaction, "steps", None) or getattr(interaction, "outputs", None) or []
    for step in containers:
        items = getattr(step, "content", None) or [step]
        if not isinstance(items, (list, tuple)):
            items = [items]
        for item in items:
            itype = getattr(item, "type", None) or (item.get("type") if isinstance(item, dict) else None)
            if itype == "video":
                data = getattr(item, "data", None) or (item.get("data") if isinstance(item, dict) else None)
                uri = getattr(item, "uri", None) or (item.get("uri") if isinstance(item, dict) else None)
                if data:
                    raw = base64.b64decode(data) if isinstance(data, str) else bytes(data)
                    out_path.write_bytes(raw)
                    return
                if uri:
                    _download_video_uri(client, uri, out_path, api_key)
                    return

    raise RuntimeError(
        f"Interaction {getattr(interaction, 'id', '<unknown>')} completed, "
        "but no output video data or URI was found in the response."
    )


def _download_video_uri(client: Any, uri: str, out_path: Path, api_key: str) -> None:
    """Download a video file from a Gemini Files API URI or HTTPS download URL."""
    # Try SDK helper first if available
    files_api = getattr(client, "files", None)
    if files_api is not None and hasattr(files_api, "download"):
        try:
            content = files_api.download(file=uri)
            if isinstance(content, (bytes, bytearray)) and len(content) > 1024:
                out_path.write_bytes(bytes(content))
                return
        except Exception as exc:
            print(f"  [info] client.files.download fallback to direct HTTPS ({exc})")

    # Direct authenticated HTTPS download
    req = urllib.request.Request(uri, headers={"x-goog-api-key": api_key})
    with urllib.request.urlopen(req, timeout=180) as resp:
        out_path.write_bytes(resp.read())


def generate_video_via_omni(
    *,
    prompt: str,
    ref_images: list[Path],
    duration_sec: int,
    resolution: str,
    aspect_ratio: str,
    model: str,
    out_raw_mp4: Path,
    previous_interaction_id: str | None = None,
    poll_interval_sec: int = 10,
    timeout_sec: int = 900,
) -> dict[str, Any]:
    """
    Call Google's Gemini Omni 1.2 Flash model via the official `google-genai`
    Interactions API (`client.interactions.create`) with background polling.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError(
            "GEMINI_API_KEY is not set. Add your paid Google AI Studio API key "
            "as a GitHub Secret or export GEMINI_API_KEY in your shell."
        )

    try:
        from google import genai
    except ImportError as exc:
        raise ImportError(
            "google-genai SDK is required. Install with: pip install -U 'google-genai>=3.2.0'"
        ) from exc

    client = genai.Client(api_key=api_key)

    input_items: list[dict[str, Any]] = []
    for img_path in ref_images:
        mime, _ = mimetypes.guess_type(str(img_path))
        mime = mime or "image/jpeg"
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        input_items.append({"type": "image", "data": b64, "mime_type": mime})
    input_items.append({"type": "text", "text": prompt})

    kwargs: dict[str, Any] = {
        "model": model,
        "input": input_items if input_items else prompt,
        "response_format": {
            "type": "video",
            "duration": f"{duration_sec}s",
            "resolution": resolution,
            "aspect_ratio": aspect_ratio,
        },
        "store": True,
        "background": True,
    }
    if previous_interaction_id:
        kwargs["previous_interaction_id"] = previous_interaction_id

    print(
        f"  -> Submitting to {model} "
        f"({duration_sec}s, {resolution}, {aspect_ratio}, {len(ref_images)} ref image(s))"
        + (f", editing interaction {previous_interaction_id}" if previous_interaction_id else "")
    )
    interaction = client.interactions.create(**kwargs)
    interaction_id = getattr(interaction, "id", None)
    status = str(getattr(interaction, "status", "unknown")).lower()
    print(f"  -> Interaction ID: {interaction_id} | initial status: {status}")

    start_ts = time.monotonic()
    while status in {"queued", "in_progress", "pending", "running"}:
        elapsed = int(time.monotonic() - start_ts)
        if elapsed > timeout_sec:
            raise TimeoutError(
                f"Timed out after {timeout_sec}s waiting for interaction {interaction_id}. "
                f"You can inspect/resume it later via interaction ID: {interaction_id}"
            )
        time.sleep(poll_interval_sec)
        interaction = client.interactions.get(interaction_id)
        status = str(getattr(interaction, "status", "unknown")).lower()
        print(f"     [{elapsed:3d}s] status={status}")

    if status not in {"completed", "succeeded"}:
        err = getattr(interaction, "error", None)
        raise RuntimeError(
            f"Video generation failed (status={status}, interaction_id={interaction_id}): {err}"
        )

    out_raw_mp4.parent.mkdir(parents=True, exist_ok=True)
    _extract_video_from_interaction(client, interaction, out_raw_mp4, api_key)

    if not out_raw_mp4.exists() or out_raw_mp4.stat().st_size < 4096:
        raise RuntimeError(f"Downloaded video file is missing or unexpectedly small: {out_raw_mp4}")

    return {
        "interaction_id": interaction_id,
        "model": model,
        "duration_sec": duration_sec,
        "resolution": resolution,
        "aspect_ratio": aspect_ratio,
        "estimated_cost_usd": round(duration_sec * COST_PER_SEC_USD.get(resolution, 0.07), 3),
    }


def generate_mock_raw_video(ref_image: Path, duration_sec: int, out_raw_mp4: Path) -> dict[str, Any]:
    """Create a synthetic 9:16 720p video with subtle zoom + silent audio for offline testing."""
    out_raw_mp4.parent.mkdir(parents=True, exist_ok=True)
    frames = duration_sec * 30
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(ref_image),
        "-f", "lavfi", "-t", str(duration_sec), "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
        "-vf", (
            f"scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,"
            f"zoompan=z='min(zoom+0.0005,1.08)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=720x1280:fps=30,"
            f"format=yuv420p"
        ),
        "-t", str(duration_sec),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23", "-preset", "veryfast",
        "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
        "-shortest",
        str(out_raw_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return {
        "interaction_id": f"mock-{int(time.time())}",
        "model": "mock-local-ffmpeg",
        "duration_sec": duration_sec,
        "resolution": "720p",
        "aspect_ratio": "9:16",
        "estimated_cost_usd": 0.0,
    }


def _logo_data_uri() -> str:
    b64 = base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _build_overlay_html(episode: dict[str, Any]) -> str:
    badge = html_lib.escape(episode["badge_en"])
    cap_en = html_lib.escape(episode["caption_overlay_en"])
    cap_pa = html_lib.escape(episode["caption_overlay_pa"])
    logo_uri = _logo_data_uri()
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: 1080px;
    height: 1920px;
    background: transparent;
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    -webkit-font-smoothing: antialiased;
    overflow: hidden;
  }}
  .frame {{
    position: relative;
    width: 1080px;
    height: 1920px;
    background: transparent;
  }}
  /* Top branding pill kept safely inside Reels 9:16 safe margin */
  .top-bar {{
    position: absolute;
    top: 118px;
    left: 52px;
    right: 52px;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }}
  .brand-pill {{
    display: inline-flex;
    align-items: center;
    gap: 14px;
    padding: 12px 24px 12px 14px;
    border-radius: 999px;
    background: rgba(15, 23, 42, 0.78);
    border: 2px solid rgba(245, 158, 11, 0.65);
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
  }}
  .brand-pill img {{
    width: 48px;
    height: 48px;
    border-radius: 50%;
    object-fit: contain;
    background: #0f172a;
  }}
  .brand-pill .org {{
    font-size: 26px;
    font-weight: 800;
    letter-spacing: 0.04em;
    color: #f8fafc;
  }}
  .topic-pill {{
    display: inline-flex;
    align-items: center;
    padding: 14px 24px;
    border-radius: 999px;
    background: rgba(217, 119, 6, 0.92);
    color: #0f172a;
    font-size: 22px;
    font-weight: 900;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    box-shadow: 0 10px 26px rgba(0, 0, 0, 0.35);
  }}
  /* Bottom bilingual caption card positioned above Instagram Reels UI overlay */
  .caption-card {{
    position: absolute;
    left: 52px;
    right: 136px;
    bottom: 270px;
    padding: 26px 32px;
    border-radius: 26px;
    background: linear-gradient(155deg, rgba(15, 23, 42, 0.86) 0%, rgba(11, 18, 34, 0.90) 100%);
    border: 2px solid rgba(245, 158, 11, 0.55);
    box-shadow: 0 18px 42px rgba(0, 0, 0, 0.48);
  }}
  .cap-en {{
    font-size: 34px;
    font-weight: 800;
    line-height: 1.28;
    color: #f8fafc;
    margin-bottom: 12px;
  }}
  .cap-pa {{
    font-family: 'Noto Sans Gurmukhi', 'Noto Sans Gurmukhi UI', 'FreeSans', sans-serif;
    font-size: 30px;
    font-weight: 700;
    line-height: 1.5;
    color: #fbbf24;
  }}
</style>
</head>
<body>
  <div class="frame">
    <div class="top-bar">
      <div class="brand-pill">
        <img src="{logo_uri}" alt="SikhRPA" />
        <span class="org">SIKHRPA</span>
      </div>
      <div class="topic-pill">{badge}</div>
    </div>
    <div class="caption-card">
      <div class="cap-en">{cap_en}</div>
      <div class="cap-pa">{cap_pa}</div>
    </div>
  </div>
</body>
</html>"""


def _build_endcard_html(episode: dict[str, Any]) -> str:
    logo_uri = _logo_data_uri()
    url_display = html_lib.escape(episode.get("link_in_bio", "https://sikhrpa.org/").replace("https://", "").rstrip("/"))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: 1080px;
    height: 1920px;
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    -webkit-font-smoothing: antialiased;
    overflow: hidden;
    background:
      radial-gradient(ellipse 80% 50% at 85% 12%, rgba(30, 58, 138, 0.45) 0%, rgba(15, 23, 42, 0) 68%),
      radial-gradient(ellipse 75% 50% at 15% 88%, rgba(217, 119, 6, 0.22) 0%, rgba(15, 23, 42, 0) 65%),
      linear-gradient(165deg, #0f172a 0%, #090e1a 60%, #0f172a 100%);
    color: #f8fafc;
  }}
  .wrap {{
    width: 1080px;
    height: 1920px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    padding: 96px 76px;
    gap: 36px;
  }}
  .crest {{
    width: 240px;
    height: 240px;
    object-fit: contain;
    filter: drop-shadow(0 18px 36px rgba(0, 0, 0, 0.55));
  }}
  .kicker {{
    font-size: 26px;
    font-weight: 800;
    letter-spacing: 0.14em;
    color: #fbbf24;
    text-transform: uppercase;
  }}
  .org-name {{
    font-size: 56px;
    font-weight: 900;
    line-height: 1.12;
    color: #f8fafc;
  }}
  .motto-pa {{
    font-family: 'Noto Sans Gurmukhi', 'Noto Sans Gurmukhi UI', 'FreeSans', sans-serif;
    font-size: 42px;
    font-weight: 700;
    color: #fbbf24;
    line-height: 1.5;
  }}
  .motto-en {{
    font-size: 34px;
    font-weight: 700;
    color: #e2e8f0;
  }}
  .cta {{
    margin-top: 16px;
    padding: 24px 52px;
    border-radius: 999px;
    background: linear-gradient(135deg, #d97706 0%, #f59e0b 100%);
    color: #0f172a;
    font-size: 36px;
    font-weight: 900;
    letter-spacing: 0.02em;
    box-shadow: 0 16px 36px rgba(217, 119, 6, 0.35);
  }}
  .footer {{
    margin-top: 18px;
    font-size: 24px;
    font-weight: 600;
    color: #94a3b8;
  }}
</style>
</head>
<body>
  <div class="wrap">
    <img class="crest" src="{logo_uri}" alt="SikhRPA Crest" />
    <div class="kicker">California 501(c)(3) Nonprofit • Firearm Safety Education</div>
    <div class="org-name">Sikh Rifle &amp; Pistol<br/>Association</div>
    <div class="motto-pa">ਸੁਰੱਖਿਅਤ ਰਹੋ, ਜ਼ਿੰਮੇਵਾਰ ਬਣੋ!</div>
    <div class="motto-en">Stay Safe, Be Responsible!</div>
    <div class="cta">{url_display}</div>
    <div class="footer">Free Bilingual Safety Guides &amp; CA FSC Practice Exam</div>
  </div>
</body>
</html>"""


def render_brand_overlays(
    episode: dict[str, Any],
    overlay_png: Path,
    endcard_png: Path,
) -> None:
    """Render transparent 1080x1920 bilingual overlay + solid endcard via Playwright (or Pillow fallback)."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)

            page.set_content(_build_overlay_html(episode), wait_until="load")
            page.screenshot(path=str(overlay_png), omit_background=True)

            page.set_content(_build_endcard_html(episode), wait_until="load")
            page.screenshot(path=str(endcard_png), omit_background=False)

            browser.close()
        return
    except Exception as exc:
        print(f"  [warn] Playwright unavailable ({exc}); falling back to Pillow overlays.")

    from PIL import Image, ImageDraw, ImageFont

    # Pillow fallback (transparent overlay + navy endcard)
    ov = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)
    draw.rounded_rectangle([(52, 118), (440, 194)], radius=38, fill=(15, 23, 42, 210), outline=(245, 158, 11, 220), width=3)
    draw.rounded_rectangle([(52, 1460), (960, 1660)], radius=24, fill=(15, 23, 42, 220), outline=(245, 158, 11, 200), width=3)
    font_bold = ImageFont.load_default()
    draw.text((130, 145), f"SIKHRPA  |  {episode['badge_en']}", fill=(248, 250, 252, 255), font=font_bold)
    draw.text((84, 1500), episode["caption_overlay_en"], fill=(248, 250, 252, 255), font=font_bold)
    if LOGO_PATH.exists():
        with Image.open(LOGO_PATH).convert("RGBA") as logo:
            logo.thumbnail((54, 54))
            ov.paste(logo, (64, 129), logo)
    ov.save(overlay_png, "PNG")

    ec = Image.new("RGB", (1080, 1920), (15, 23, 42))
    ed = ImageDraw.Draw(ec)
    if LOGO_PATH.exists():
        with Image.open(LOGO_PATH).convert("RGBA") as logo:
            logo.thumbnail((240, 240))
            ec.paste(logo, ((1080 - logo.width) // 2, 520), logo)
    ed.text((340, 840), "Sikh Rifle & Pistol Association (501c3)", fill=(248, 250, 252), font=font_bold)
    ed.text((380, 910), "Stay Safe, Be Responsible! — sikhrpa.org", fill=(251, 191, 36), font=font_bold)
    ec.save(endcard_png, "PNG")


def _probe_video_duration_and_audio(video_path: Path) -> tuple[float, bool]:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration:stream=codec_type",
        "-of", "json",
        str(video_path),
    ]
    res = subprocess.run(cmd, check=True, capture_output=True, text=True)
    info = json.loads(res.stdout)
    duration = float(info.get("format", {}).get("duration", 12.0))
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    return duration, has_audio


def postprocess_reel_mp4(
    raw_mp4: Path,
    episode: dict[str, Any],
    out_mp4: Path,
    out_cover_jpg: Path,
    *,
    skip_overlay: bool = False,
    endcard_sec: float = 1.8,
) -> dict[str, Any]:
    """
    Composite SikhRPA bilingual overlays + 1.8s branded end-card into an
    Instagram-Reels-compliant 1080x1920 H.264/AAC MP4 + 9:16 Cover JPEG.
    """
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    out_cover_jpg.parent.mkdir(parents=True, exist_ok=True)

    raw_dur, has_audio = _probe_video_duration_and_audio(raw_mp4)

    with tempfile.TemporaryDirectory(prefix="sikhrpa_reel_") as tmp_str:
        tmp = Path(tmp_str)
        overlay_png = tmp / "overlay.png"
        endcard_png = tmp / "endcard.png"
        branded_main = tmp / "main_branded.mp4"

        if skip_overlay:
            vf_main = (
                "scale=1080:1920:force_original_aspect_ratio=increase,"
                "crop=1080:1920,fps=30,format=yuv420p,setsar=1"
            )
            cmd_main = ["ffmpeg", "-y", "-i", str(raw_mp4)]
            if not has_audio:
                cmd_main += ["-f", "lavfi", "-t", f"{raw_dur:.2f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
                cmd_main += ["-map", "0:v:0", "-map", "1:a:0"]
            else:
                cmd_main += ["-map", "0:v:0", "-map", "0:a:0"]
            cmd_main += [
                "-vf", vf_main,
                "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
                "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "medium", "-r", "30",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart", "-shortest",
                str(out_mp4),
            ]
            subprocess.run(cmd_main, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        else:
            render_brand_overlays(episode, overlay_png, endcard_png)

            # 1. Scale raw clip to 1080x1920, composite transparent bilingual overlay
            cmd_main = ["ffmpeg", "-y", "-i", str(raw_mp4), "-loop", "1", "-t", f"{raw_dur:.2f}", "-i", str(overlay_png)]
            if not has_audio:
                cmd_main += ["-f", "lavfi", "-t", f"{raw_dur:.2f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
                audio_map = "2:a:0"
                audio_filter = "anull"
            else:
                audio_map = "0:a:0"
                audio_filter = "aresample=48000"

            fc_main = (
                "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
                "crop=1080:1920,fps=30,format=rgba,setsar=1[base];"
                "[1:v]fps=30,format=rgba,fade=t=in:st=0.25:d=0.35:alpha=1[ov];"
                "[base][ov]overlay=0:0:shortest=1,format=yuv420p[vmain]"
            )
            cmd_main += [
                "-filter_complex", fc_main,
                "-map", "[vmain]",
                "-map", audio_map,
                "-af", audio_filter,
                "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
                "-pix_fmt", "yuv420p", "-crf", "19", "-preset", "medium", "-r", "30",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                "-shortest",
                str(branded_main),
            ]
            subprocess.run(cmd_main, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

            # 2. Crossfade branded main clip into 1.8s SikhRPA end-card
            fade_dur = 0.35
            offset = max(0.5, raw_dur - fade_dur)
            cmd_final = [
                "ffmpeg", "-y",
                "-i", str(branded_main),
                "-loop", "1", "-t", f"{endcard_sec:.2f}", "-i", str(endcard_png),
                "-f", "lavfi", "-t", f"{endcard_sec:.2f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-filter_complex", (
                    f"[0:v]fps=30,format=yuv420p,setsar=1[v0];"
                    f"[1:v]fps=30,format=yuv420p,setsar=1[v1];"
                    f"[v0][v1]xfade=transition=fade:duration={fade_dur:.2f}:offset={offset:.2f}[vout];"
                    f"[0:a]aresample=48000,aformat=channel_layouts=stereo[a0];"
                    f"[2:a]aresample=48000,aformat=channel_layouts=stereo[a1];"
                    f"[a0][a1]concat=n=2:v=0:a=1[aout]"
                ),
                "-map", "[vout]",
                "-map", "[aout]",
                "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
                "-pix_fmt", "yuv420p", "-crf", "21", "-preset", "medium", "-r", "30",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart",
                "-shortest",
                str(out_mp4),
            ]
            subprocess.run(cmd_final, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        # 3. Extract 9:16 Reels Cover JPEG (around 1.0s mark so overlay is visible)
        cover_ts = min(1.0, max(0.2, raw_dur * 0.15))
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-ss", f"{cover_ts:.2f}",
                "-i", str(out_mp4),
                "-frames:v", "1",
                "-q:v", "2",
                str(out_cover_jpg),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    final_dur, final_audio = _probe_video_duration_and_audio(out_mp4)
    return {
        "final_duration_sec": round(final_dur, 2),
        "has_audio": final_audio,
        "file_size_mb": round(out_mp4.stat().st_size / (1024 * 1024), 2),
    }


def register_in_manifest(episode: dict[str, Any], out_mp4: Path, out_cover_jpg: Path) -> None:
    """Upsert the generated Reel into publish_manifest.json & publish_state.json."""
    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"Missing {MANIFEST_PATH}")

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    posts: list[dict[str, Any]] = manifest.get("posts", [])

    pid = episode["episode_id"]
    slug = episode["slug"]
    video_rel = out_mp4.relative_to(ROOT_DIR).as_posix()
    cover_rel = out_cover_jpg.relative_to(ROOT_DIR).as_posix()
    video_url = f"{RAW_BASE_URL}/{video_rel}"
    cover_url = f"{RAW_BASE_URL}/{cover_rel}"
    caption_full = f"{episode['ig_caption']}\n\n{episode['hashtags']}".strip()

    ep_num = int(re.sub(r"\D+", "", pid) or "1")
    entry = {
        "post_number": 200 + ep_num,
        "post_id": pid,
        "slug": slug,
        "week": ep_num,
        "title": episode["title"],
        "date_display": episode["date_display"],
        "time_pst": episode["time_pst"],
        "scheduled_at_iso": episode["scheduled_at_iso"],
        "format": f"AI Video Reel (9:16 • {episode.get('duration_sec', 12)}s + Branded End Card)",
        "link_in_bio": episode.get("link_in_bio", "https://sikhrpa.org/"),
        "caption_full": caption_full,
        "story_prompt": episode.get("story_prompt", ""),
        "publish_type": "reel",
        "video_url": video_url,
        "cover_url": cover_url,
        "media_urls": [video_url],
        "story_url": None,
    }

    replaced = False
    for idx, p in enumerate(posts):
        if p.get("post_id") == pid:
            posts[idx] = entry
            replaced = True
            break
    if not replaced:
        posts.append(entry)

    # Keep manifest neatly sorted chronologically where scheduled_at_iso is present
    posts.sort(key=lambda x: x.get("scheduled_at_iso") or "9999-12-31T23:59:59Z")
    manifest["posts"] = posts
    MANIFEST_PATH.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # Update publish_state.json idempotently (never overwrite already-published posts)
    pub_state: dict[str, Any] = {}
    if PUBLISH_STATE_PATH.exists():
        pub_state = json.loads(PUBLISH_STATE_PATH.read_text(encoding="utf-8"))
    if pid not in pub_state or pub_state[pid].get("status") != "published":
        pub_state[pid] = {
            "slug": slug,
            "scheduled_at_iso": episode["scheduled_at_iso"],
            "status": "pending",
            "published_at": None,
            "ig_media_id": None,
            "story_media_id": None,
        }
        PUBLISH_STATE_PATH.write_text(
            json.dumps(pub_state, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate SikhRPA 10-15s Firearm Basics Reels via Gemini Omni 1.2 Flash"
    )
    parser.add_argument("--episode", help="Generate a specific episode ID or slug (e.g. reel-01)")
    parser.add_argument("--batch-next", type=int, default=None, help="Generate next N pending episodes (default: 4)")
    parser.add_argument("--batch-num", type=int, default=None, help="Generate all pending episodes in batch number N")
    parser.add_argument("--edit", help="Episode ID to refine conversationally using its saved interaction_id")
    parser.add_argument("--edit-prompt", help="Natural-language edit instruction when using --edit")
    parser.add_argument("--resolution", choices=["360p", "720p", "1080p", "4k"], default=None, help="Override output resolution (default: 720p)")
    parser.add_argument("--model", default=None, help="Override model ID (default: gemini-omni-1.2-flash)")
    parser.add_argument("--keep-raw", action="store_true", help="Keep unbranded raw Omni clips in media/reels-raw/")
    parser.add_argument("--skip-overlay", action="store_true", help="Skip bilingual SikhRPA overlay & end-card")
    parser.add_argument("--register-manifest", action="store_true", help="Register generated Reels into publish_manifest.json + publish_state.json")
    parser.add_argument("--force", action="store_true", help="Regenerate episodes even if already marked generated")
    parser.add_argument("--dry-run", action="store_true", help="Validate prompts, reference images & Meta guardrails without calling API")
    parser.add_argument("--mock-render", action="store_true", help="Run full offline pipeline with synthetic ffmpeg clip (no API call)")
    parser.add_argument("--summary-md", help="Optional path to write a Markdown summary table (used by GitHub Actions PR)")
    args = parser.parse_args()

    catalog = load_catalog()
    gen_state = load_gen_state()

    model = args.model or catalog.get("default_model", "gemini-omni-1.2-flash")
    resolution = args.resolution or catalog.get("default_resolution", "720p")
    aspect_ratio = catalog.get("default_aspect_ratio", "9:16")

    # Handle conversational edit mode
    if args.edit:
        if not args.edit_prompt:
            print("ERROR: --edit-prompt is required when using --edit", file=sys.stderr)
            return 2
        target_eps = select_episodes(
            catalog, gen_state, episode_id=args.edit, batch_next=None, batch_num=None, force=True
        )
        prev_rec = gen_state.get("episodes", {}).get(target_eps[0]["episode_id"], {})
        prev_id = prev_rec.get("interaction_id")
        if not prev_id and not args.dry_run and not args.mock_render:
            print(
                f"ERROR: No saved interaction_id found for {args.edit} in {GEN_STATE_PATH.name}. "
                "Generate the episode once before editing it.",
                file=sys.stderr,
            )
            return 2
    else:
        target_eps = select_episodes(
            catalog,
            gen_state,
            episode_id=args.episode,
            batch_next=args.batch_next,
            batch_num=args.batch_num,
            force=args.force,
        )
        prev_id = None

    if not target_eps:
        print("No pending episodes to generate. Add more episodes to scripts/video_episodes.json or pass --force.")
        return 0

    print(f"SikhRPA Video Reels Generator | model={model} | resolution={resolution} | count={len(target_eps)}")
    print("-" * 76)

    # Pre-flight validation on ALL selected episodes before spending a penny
    total_est_cost = 0.0
    prepared: list[tuple[dict[str, Any], list[Path]]] = []
    for ep in target_eps:
        issues = audit_meta_policy(ep)
        if issues:
            print(f"POLICY AUDIT FAILED for {ep['episode_id']}:", file=sys.stderr)
            for iss in issues:
                print(f"  - {iss}", file=sys.stderr)
            return 1
        refs = resolve_reference_images(catalog, ep)
        dur = int(ep.get("duration_sec", catalog.get("default_duration_sec", 12)))
        est = dur * COST_PER_SEC_USD.get(resolution, 0.07)
        total_est_cost += est
        prepared.append((ep, refs))
        print(
            f"  [OK] {ep['episode_id']} ({ep['date_display']}) | {dur}s | "
            f"chars={','.join(ep['characters'])} ({len(refs)} refs) | est=${est:.2f}"
        )

    print(f"Total estimated Gemini API cost: ${total_est_cost:.2f} USD")
    if args.dry_run:
        print("Dry-run complete (no API calls made, no files written).")
        return 0

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        print("ERROR: ffmpeg and ffprobe must be installed and on PATH.", file=sys.stderr)
        return 2

    results: list[dict[str, Any]] = []
    for ep, refs in prepared:
        pid = ep["episode_id"]
        slug = ep["slug"]
        dur = int(ep.get("duration_sec", catalog.get("default_duration_sec", 12)))
        out_mp4 = MEDIA_REELS_DIR / f"{slug}.mp4"
        out_cover = MEDIA_COVERS_DIR / f"{slug}-cover.jpg"

        print(f"\n=== Processing {pid}: {ep['title']} ===")
        with tempfile.TemporaryDirectory(prefix=f"sikhrpa_raw_{pid}_") as tmp_dir:
            raw_mp4 = (MEDIA_RAW_DIR / f"{slug}-raw.mp4") if args.keep_raw else (Path(tmp_dir) / f"{slug}-raw.mp4")

            if args.mock_render:
                gen_meta = generate_mock_raw_video(refs[0], dur, raw_mp4)
            else:
                prompt_text = args.edit_prompt if args.edit else ep["video_prompt"]
                gen_meta = generate_video_via_omni(
                    prompt=prompt_text,
                    ref_images=[] if args.edit else refs,
                    duration_sec=dur,
                    resolution=resolution,
                    aspect_ratio=aspect_ratio,
                    model=model,
                    out_raw_mp4=raw_mp4,
                    previous_interaction_id=prev_id,
                )

            print("  -> Post-processing with SikhRPA bilingual overlay, end-card & Instagram Reels encoding...")
            pp_meta = postprocess_reel_mp4(
                raw_mp4,
                ep,
                out_mp4,
                out_cover,
                skip_overlay=args.skip_overlay,
            )

        print(
            f"  [DONE] {out_mp4.relative_to(ROOT_DIR)} "
            f"({pp_meta['final_duration_sec']}s, {pp_meta['file_size_mb']} MB, audio={pp_meta['has_audio']})"
        )

        rec = {
            "episode_id": pid,
            "slug": slug,
            "title": ep["title"],
            "date_display": ep["date_display"],
            "scheduled_at_iso": ep["scheduled_at_iso"],
            "status": "mock_generated" if args.mock_render else "generated",
            "generated_at": utc_now_iso(),
            "video_path": out_mp4.relative_to(ROOT_DIR).as_posix(),
            "cover_path": out_cover.relative_to(ROOT_DIR).as_posix(),
            **gen_meta,
            **pp_meta,
        }
        results.append(rec)

        if not args.mock_render:
            gen_state.setdefault("episodes", {})[pid] = rec
            save_gen_state(gen_state)

        if args.register_manifest and not args.mock_render:
            register_in_manifest(ep, out_mp4, out_cover)
            print(f"  -> Registered {pid} into publish_manifest.json & publish_state.json")

    if args.summary_md:
        lines = [
            "### Generated SikhRPA Firearm Basics Reels",
            "",
            "| Episode | Scheduled | Duration | Size | Est. Cost | Interaction ID | Video |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in results:
            lines.append(
                f"| `{r['episode_id']}` — {r['title']} | {r['date_display']} | "
                f"{r['final_duration_sec']}s | {r['file_size_mb']} MB | "
                f"${r['estimated_cost_usd']:.2f} | `{r['interaction_id']}` | "
                f"[Watch MP4]({r['video_path']}) |"
            )
        Path(args.summary_md).write_text("\n".join(lines) + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
