#!/usr/bin/env python3
"""
Reusable SikhRPA Single-Product Deal Story Generator (9:16, 1080x1920).

Generates an on-brand Instagram Story graphic featuring an official
manufacturer product photo (never Amazon-hosted imagery), discount badge,
key specs grid, Link Sticker / CTA zone, and FTC + Amazon Associates disclosure.

Outputs:
  - posts/black-friday-2026/<slug>/<filename>.png
  - posts/black-friday-2026/<slug>/jpg/<filename>.jpg
  - media/jpg/<slug>/<filename>.jpg  (for auto_post.py / raw.githubusercontent.com)

Example:
    python3 scripts/generate_deal_story.py \
      --slug bf-test-osight-se \
      --filename story-01-osight-se.png \
      --eyebrow "Black Friday Optic Deal • Subcompact RMSc" \
      --title "OSIGHT SE" \
      --subtitle "Enclosed Reflex Sight" \
      --discount "20% OFF" \
      --image "https://cdn.olightstore.com/image/se-gn-a8txty-1-lgsrmf.jpg" \
      --image-credit "Image: OSIGHT / Olight" \
      --spec "ENCLOSED EMITTER|Sealed against rain, lint & dust (IPX7)" \
      --spec "MULTI-RETICLE|2 MOA dot + 32 MOA circle, parallax-free" \
      --spec "RMSc FOOTPRINT|Direct fit for subcompact carry slides" \
      --spec "SIDE-LOAD BATTERY|Swap CR1620 without losing zero" \
      --cta-label "Check Live Deal on Amazon →" \
      --slide-label "OSIGHT SE"
"""

from __future__ import annotations

import argparse
import base64
import html
import io
import mimetypes
import shutil
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from generate_all import audit_policy_guardrails  # noqa: E402
from styles import ROOT_DIR, build_slide_html  # noqa: E402

OUT_ROOT = ROOT_DIR / "posts" / "black-friday-2026"
MEDIA_JPG_ROOT = ROOT_DIR / "media" / "jpg"
DISCLOSURE_SLIDE = (
    "Affiliate disclosure (#ad): As an Amazon Associate, SikhRPA earns from qualifying "
    "purchases at no extra cost to you. Proceeds fund free 501(c)(3) safety education."
)


def _trim_studio_margins(raw: bytes) -> tuple[bytes, str]:
    """Auto-trim excessive near-white studio padding so the product fills the card cleanly."""
    img = Image.open(io.BytesIO(raw))
    rgb = img.convert("RGB")
    bg = Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))
    diff = ImageChops.difference(rgb, bg).convert("L")
    # Threshold out faint JPEG compression noise near the background color
    mask = diff.point(lambda p: 255 if p > 14 else 0)
    bbox = mask.getbbox()
    if bbox:
        x0, y0, x1, y1 = bbox
        w, h = img.size
        pad_x = int((x1 - x0) * 0.04)
        pad_y = int((y1 - y0) * 0.04)
        crop_box = (
            max(0, x0 - pad_x),
            max(0, y0 - pad_y),
            min(w, x1 + pad_x),
            min(h, y1 + pad_y),
        )
        img = img.crop(crop_box)
    out = io.BytesIO()
    fmt = "PNG" if img.mode in ("RGBA", "LA") else "JPEG"
    if fmt == "JPEG":
        img.convert("RGB").save(out, format="JPEG", quality=95)
        return out.getvalue(), "image/jpeg"
    img.save(out, format="PNG")
    return out.getvalue(), "image/png"


def load_image_data_uri(image_src: str) -> str:
    """Load a local file or official manufacturer HTTPS image URL as a base64 data URI."""
    if image_src.startswith(("http://", "https://")):
        req = urllib.request.Request(
            image_src,
            headers={"User-Agent": "Mozilla/5.0 (compatible; SikhRPA-StoryBuilder/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
    else:
        path = Path(image_src).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Product image not found: {path}")
        raw = path.read_bytes()

    trimmed, ctype = _trim_studio_margins(raw)
    encoded = base64.b64encode(trimmed).decode("ascii")
    return f"data:{ctype};base64,{encoded}"


def build_product_story_body(
    *,
    eyebrow: str,
    title: str,
    subtitle: str,
    discount: str,
    price: str,
    msrp: str,
    price_note: str,
    image_data_uri: str,
    image_credit: str,
    specs: list[tuple[str, str]],
    cta_label: str,
    cta_subtext: str,
    theme: str = "royal",
) -> str:
    is_light = theme == "light"
    label_color = "#b45309" if is_light else "#fbbf24"
    detail_color = "#0f172a" if is_light else "#f1f5f9"
    card_extra = (
        "background:#f8fafc;border:2px solid #e2e8f0;box-shadow:0 4px 12px rgba(15,23,42,0.05);"
        if is_light
        else ""
    )

    spec_cards = []
    for label, detail in specs[:4]:
        spec_cards.append(
            f"""
            <div class="card" style="padding:18px 22px;display:flex;flex-direction:column;gap:5px;{card_extra}">
              <div style="font-size:14px;font-weight:900;letter-spacing:0.08em;color:{label_color};text-transform:uppercase;">
                {html.escape(label)}
              </div>
              <div style="font-size:20px;font-weight:700;line-height:1.3;color:{detail_color};">
                {html.escape(detail)}
              </div>
            </div>
            """
        )
    specs_grid = (
        f'<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;width:100%;">{"".join(spec_cards)}</div>'
        if spec_cards
        else ""
    )

    credit_html = (
        f"""
        <div style="position:absolute;bottom:14px;right:18px;font-size:13px;font-weight:700;
                    color:#64748b;background:rgba(255,255,255,0.92);padding:3px 10px;
                    border-radius:999px;border:1px solid #e2e8f0;">
          {html.escape(image_credit)}
        </div>
        """
        if image_credit
        else ""
    )

    price_html = ""
    if price:
        msrp_span = (
            f'<span style="font-size:24px;font-weight:700;color:#94a3b8;text-decoration:line-through;margin-left:10px;">'
            f"{html.escape(msrp)}</span>"
            if msrp
            else ""
        )
        price_html = f"""
        <div style="position:absolute;bottom:16px;left:18px;background:#0f172a;color:#ffffff;
                    padding:10px 22px;border-radius:18px;border:2px solid #fbbf24;
                    box-shadow:0 10px 26px rgba(15,23,42,0.22);display:flex;align-items:baseline;">
          <span style="font-size:38px;font-weight:900;letter-spacing:-0.02em;color:#fbbf24;">
            {html.escape(price)}
          </span>
          {msrp_span}
        </div>
        """

    disclosure_text = DISCLOSURE_SLIDE
    if price and price_note:
        disclosure_text = f"{price_note} • {DISCLOSURE_SLIDE}"

    light_css = (
        """
        <style>
          .canvas.theme-light {
            background: #ffffff !important;
            color: #0f172a !important;
          }
          .canvas.theme-light::before {
            background-image:
              linear-gradient(to right, rgba(15,23,42,0.04) 1px, transparent 1px),
              linear-gradient(to bottom, rgba(15,23,42,0.04) 1px, transparent 1px) !important;
          }
          .canvas.theme-light::after {
            display: none !important;
          }
          .canvas.theme-light .slide-header {
            border-bottom: 1px solid #e2e8f0 !important;
          }
          .canvas.theme-light .brand-name { color: #0f172a !important; }
          .canvas.theme-light .brand-sub { color: #b45309 !important; }
          .canvas.theme-light .pill {
            background: #fffbeb !important;
            color: #92400e !important;
            border: 1.5px solid #f59e0b !important;
          }
          .canvas.theme-light .slide-counter {
            background: #f1f5f9 !important;
            color: #0f172a !important;
            border: 1.5px solid #cbd5e1 !important;
          }
          .canvas.theme-light .slide-counter span {
            color: #0f172a !important;
          }
          .canvas.theme-light .eyebrow { color: #b45309 !important; }
          .canvas.theme-light .eyebrow::before { background: #d97706 !important; }
          .canvas.theme-light .h1-hero { color: #0f172a !important; }
          .canvas.theme-light .h1-hero .gold { color: #d97706 !important; }
          .canvas.theme-light .sticker-zone {
            background: #fffbeb !important;
            border: 2.5px dashed #d97706 !important;
          }
          .canvas.theme-light .slide-footer {
            border-top: 1px solid #e2e8f0 !important;
            color: #475569 !important;
          }
          .canvas.theme-light .footer-url { color: #b45309 !important; }
          .canvas.theme-light .footer-swipe {
            background: #0f172a !important;
            color: #fbbf24 !important;
            border: 1.5px solid #0f172a !important;
          }
        </style>
        """
        if is_light
        else ""
    )

    frame_style = (
        "position:relative;width:100%;height:560px;background:#ffffff;border-radius:28px;"
        "border:2px solid #e2e8f0;box-shadow:0 18px 40px rgba(15,23,42,0.08);"
        "display:flex;align-items:center;justify-content:center;padding:34px 44px 56px;overflow:hidden;"
        if is_light
        else "position:relative;width:100%;height:560px;background:#ffffff;border-radius:28px;"
        "border:3px solid rgba(251,191,36,0.75);box-shadow:0 22px 48px rgba(0,0,0,0.45);"
        "display:flex;align-items:center;justify-content:center;padding:34px 44px 56px;overflow:hidden;"
    )
    cta_sub_color = "#b45309" if is_light else "#fbbf24"
    cta_main_color = "#0f172a" if is_light else "#ffffff"
    disc_color = "#64748b" if is_light else "#94a3b8"

    return f"""
    {light_css}
    <div style="display:flex;flex-direction:column;gap:22px;width:100%;">
      <div style="display:flex;flex-direction:column;align-items:center;text-align:center;gap:8px;">
        <div class="eyebrow" style="font-size:18px;">{html.escape(eyebrow)}</div>
        <h1 class="h1-hero" style="font-size:60px;line-height:1.05;margin:0;">
          {html.escape(title)} <span class="gold">{html.escape(subtitle)}</span>
        </h1>
      </div>

      <div style="{frame_style}">
        <img src="{image_data_uri}" alt="{html.escape(title)}"
             style="max-width:100%;max-height:100%;object-fit:contain;display:block;"/>
        <div style="position:absolute;top:18px;right:20px;background:#dc2626;color:#ffffff;
                    font-size:22px;font-weight:900;letter-spacing:0.06em;text-transform:uppercase;
                    padding:9px 20px;border-radius:999px;border:2px solid #fca5a5;
                    box-shadow:0 8px 20px rgba(220,38,38,0.35);">
          {html.escape(discount)}
        </div>
        {price_html}
        {credit_html}
      </div>

      {specs_grid}

      <div class="sticker-zone" style="width:100%;min-height:142px;padding:18px 24px;gap:6px;">
        <div style="font-size:15px;font-weight:900;letter-spacing:0.12em;color:{cta_sub_color};text-transform:uppercase;">
          {html.escape(cta_subtext)}
        </div>
        <div style="font-size:28px;font-weight:900;color:{cta_main_color};">{html.escape(cta_label)}</div>
      </div>

      <div style="font-size:14px;line-height:1.4;color:{disc_color};text-align:center;max-width:900px;margin:0 auto;">
        {html.escape(disclosure_text)}
      </div>
    </div>
    """


def render_deal_story(args: argparse.Namespace) -> int:
    specs: list[tuple[str, str]] = []
    for raw in args.spec or []:
        if "|" in raw:
            k, v = raw.split("|", 1)
            specs.append((k.strip(), v.strip()))
        else:
            specs.append(("HIGHLIGHT", raw.strip()))

    image_data_uri = load_image_data_uri(args.image)

    body_html = build_product_story_body(
        eyebrow=args.eyebrow,
        title=args.title,
        subtitle=args.subtitle,
        discount=args.discount,
        price=args.price,
        msrp=args.msrp,
        price_note=args.price_note,
        image_data_uri=image_data_uri,
        image_credit=args.image_credit,
        specs=specs,
        cta_label=args.cta_label,
        cta_subtext=args.cta_subtext,
        theme=args.theme,
    )

    # Audit visible text (without the base64 payload) against Meta policy guardrails
    audit_post = {
        "number": args.slug,
        "slug": args.slug,
        "title": f"{args.title} {args.subtitle}",
        "caption": f"{args.eyebrow} {args.cta_label} {args.cta_subtext}",
        "hashtags": "",
        "story_prompt": "",
        "slides": [
            {
                "filename": args.filename,
                "body_html": " ".join(
                    [args.eyebrow, args.title, args.subtitle, args.discount, args.price, args.msrp, args.cta_label]
                    + [f"{k} {v}" for k, v in specs]
                ),
            }
        ],
    }
    issues = audit_policy_guardrails([audit_post])
    if issues:
        print("POLICY GUARDRAIL FAILURES:")
        for issue in issues:
            print("  -", issue)
        return 1
    print("✓ Meta policy guardrail audit passed.")

    out_dir = OUT_ROOT / args.slug
    jpg_dir = out_dir / "jpg"
    media_dir = MEDIA_JPG_ROOT / args.slug
    jpg_dir.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(parents=True, exist_ok=True)

    full_html = build_slide_html(
        body_html=body_html,
        width=1080,
        height=1920,
        pill_text=args.pill_text,
        slide_label=args.slide_label,
        footer_url=args.footer_url,
        footer_right=args.footer_right,
        theme=args.theme,
        frame_variant="story-frame",
    )

    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    kwargs: dict = {"args": ["--no-sandbox", "--disable-gpu", "--font-render-hinting=none"]}
    if chrome:
        kwargs["executable_path"] = chrome

    with sync_playwright() as p:
        browser = p.chromium.launch(**kwargs)
        page = browser.new_context(device_scale_factor=1).new_page()
        page.set_viewport_size({"width": 1080, "height": 1920})
        page.set_content(full_html, wait_until="load")
        page.evaluate("() => document.fonts.ready")
        overflow = page.evaluate(
            """() => {
                const c = document.querySelector('.canvas');
                const b = document.querySelector('.slide-body');
                return { c: c.scrollHeight - c.clientHeight, b: b.scrollHeight - b.clientHeight };
            }"""
        )
        png_path = out_dir / args.filename
        page.screenshot(path=str(png_path), type="png")
        browser.close()

    if overflow["c"] > 2 or overflow["b"] > 2:
        print(f"⚠ OVERFLOW DETECTED: canvas={overflow['c']}px body={overflow['b']}px")
        return 2

    jpg_name = png_path.with_suffix(".jpg").name
    img_rgb = Image.open(png_path).convert("RGB")
    img_rgb.save(jpg_dir / jpg_name, quality=95)
    img_rgb.save(media_dir / jpg_name, quality=95)

    print(f"✓ Rendered PNG:       {png_path}")
    print(f"✓ Exported Story JPG: {jpg_dir / jpg_name}")
    print(f"✓ Exported Media JPG: {media_dir / jpg_name}")
    print("✓ Zero overflow confirmed.")
    return 0


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Generate a 9:16 SikhRPA product-deal Instagram Story with product photo.")
    ap.add_argument("--slug", required=True, help="Folder slug under posts/black-friday-2026/ and media/jpg/")
    ap.add_argument("--filename", required=True, help="Output PNG filename (e.g. story-01-osight-se.png)")
    ap.add_argument("--eyebrow", required=True, help="Top category/deal eyebrow text")
    ap.add_argument("--title", required=True, help="Primary product name")
    ap.add_argument("--subtitle", default="", help="Gold-accented product subtitle")
    ap.add_argument("--discount", required=True, help="Discount badge text (e.g. '20% OFF')")
    ap.add_argument("--price", default="", help="Optional sale price badge (e.g. '$159.99')")
    ap.add_argument("--msrp", default="", help="Optional original MSRP shown with strikethrough (e.g. '$199.99')")
    ap.add_argument(
        "--price-note",
        default="Price as of Nov 25, 2026 (subject to change)",
        help="Timestamp disclaimer appended when --price is displayed",
    )
    ap.add_argument("--image", required=True, help="Local path or official manufacturer HTTPS image URL")
    ap.add_argument("--image-credit", default="", help="Manufacturer image credit (e.g. 'Image: OSIGHT / Olight')")
    ap.add_argument("--spec", action="append", default=[], help="Spec item as 'LABEL|Detail' (up to 4)")
    ap.add_argument("--cta-label", default="Check Live Deal on Amazon →", help="Main CTA text")
    ap.add_argument("--cta-subtext", default="Link in Bio • sikhrpa.org/black-friday-2026", help="CTA eyebrow text")
    ap.add_argument("--pill-text", default="#ad • Black Friday Deal", help="Top-left header pill")
    ap.add_argument("--slide-label", default="DEAL ALERT", help="Top-right slide label")
    ap.add_argument("--footer-url", default="sikhrpa.org/black-friday-2026", help="Footer URL")
    ap.add_argument("--footer-right", default="TAP LINK IN BIO ↑", help="Footer right label")
    ap.add_argument("--theme", default="royal", help="Slide color theme (royal, default, gold)")
    return ap.parse_args()


if __name__ == "__main__":
    raise SystemExit(render_deal_story(parse_args()))
