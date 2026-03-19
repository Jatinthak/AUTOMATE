"""
Design Utils
- Scrape color palette + fonts from a reference website
- Fetch relevant images from Unsplash API (free)
- Apply design presets
"""

import re
import requests
from urllib.parse import urlparse, urljoin


# ─────────────────────────────────────────────────────
#  Design Presets
# ─────────────────────────────────────────────────────

DESIGN_PRESETS = {
    "minimal": {
        "primary":    "#1a1a1a",
        "secondary":  "#555555",
        "accent":     "#0070f3",
        "background": "#ffffff",
        "surface":    "#f5f5f5",
        "font_heading": "Inter, sans-serif",
        "font_body":    "Inter, sans-serif",
        "border_radius": "6px",
        "shadow": "0 1px 3px rgba(0,0,0,0.1)",
        "description": "Clean and minimal — white space focused",
    },
    "bold": {
        "primary":    "#ff3b00",
        "secondary":  "#1a1a2e",
        "accent":     "#ffd700",
        "background": "#0f0f0f",
        "surface":    "#1c1c1c",
        "font_heading": "Syne, sans-serif",
        "font_body":    "DM Sans, sans-serif",
        "border_radius": "2px",
        "shadow": "4px 4px 0px #ff3b00",
        "description": "Bold and striking — high contrast",
    },
    "corporate": {
        "primary":    "#0052cc",
        "secondary":  "#172b4d",
        "accent":     "#00b8d9",
        "background": "#ffffff",
        "surface":    "#f4f5f7",
        "font_heading": "Roboto, sans-serif",
        "font_body":    "Roboto, sans-serif",
        "border_radius": "4px",
        "shadow": "0 2px 8px rgba(0,0,0,0.15)",
        "description": "Professional and trustworthy",
    },
    "startup": {
        "primary":    "#6c47ff",
        "secondary":  "#1e1e2e",
        "accent":     "#ff6b6b",
        "background": "#0d0d1a",
        "surface":    "#1a1a2e",
        "font_heading": "Plus Jakarta Sans, sans-serif",
        "font_body":    "Inter, sans-serif",
        "border_radius": "12px",
        "shadow": "0 8px 32px rgba(108,71,255,0.3)",
        "description": "Modern startup — dark + purple gradient",
    },
    "dark": {
        "primary":    "#00ff88",
        "secondary":  "#888888",
        "accent":     "#00d4ff",
        "background": "#0a0a0a",
        "surface":    "#111111",
        "font_heading": "JetBrains Mono, monospace",
        "font_body":    "Inter, sans-serif",
        "border_radius": "8px",
        "shadow": "0 0 20px rgba(0,255,136,0.2)",
        "description": "Dark hacker aesthetic — terminal inspired",
    },
}


def get_preset(style: str) -> dict:
    """Get design preset by name."""
    return DESIGN_PRESETS.get(style, DESIGN_PRESETS["startup"])


def preset_to_css_vars(preset: dict) -> str:
    """Convert preset to CSS custom properties."""
    return f"""
:root {{
  --color-primary:    {preset['primary']};
  --color-secondary:  {preset['secondary']};
  --color-accent:     {preset['accent']};
  --color-bg:         {preset['background']};
  --color-surface:    {preset['surface']};
  --font-heading:     {preset['font_heading']};
  --font-body:        {preset['font_body']};
  --radius:           {preset['border_radius']};
  --shadow:           {preset['shadow']};
}}
"""


# ─────────────────────────────────────────────────────
#  Reference Site Scraper
# ─────────────────────────────────────────────────────

def scrape_design_from_url(url: str) -> dict:
    """
    Scrape color palette and fonts from a reference website.
    Returns design dict compatible with presets.
    """
    try:
        headers = {"User-Agent": "Mozilla/5.0 (DevOps Bot)"}
        r = requests.get(url, headers=headers, timeout=10)
        html = r.text

        # Extract inline colors from style attributes and CSS
        hex_colors = re.findall(r'#([0-9a-fA-F]{3,6})\b', html)
        rgb_colors = re.findall(r'rgb\((\d+),\s*(\d+),\s*(\d+)\)', html)

        # Count frequency and pick dominant colors
        from collections import Counter
        color_counts = Counter(hex_colors)
        top_colors = [f"#{c}" for c, _ in color_counts.most_common(10)]

        # Extract Google Fonts or font-family declarations
        fonts = re.findall(r'font-family:\s*["\']?([^;"\']+)["\']?', html)
        font = fonts[0].split(",")[0].strip() if fonts else "Inter, sans-serif"

        # Try to get border-radius
        radii = re.findall(r'border-radius:\s*(\d+px)', html)
        radius = radii[0] if radii else "8px"

        # Build design from scraped data
        colors = top_colors[:5] if len(top_colors) >= 5 else top_colors + ["#ffffff"] * (5 - len(top_colors))

        return {
            "primary":      colors[0] if colors else "#6c47ff",
            "secondary":    colors[1] if len(colors) > 1 else "#1e1e2e",
            "accent":       colors[2] if len(colors) > 2 else "#ff6b6b",
            "background":   colors[3] if len(colors) > 3 else "#ffffff",
            "surface":      colors[4] if len(colors) > 4 else "#f5f5f5",
            "font_heading": font,
            "font_body":    font,
            "border_radius": radius,
            "shadow":       "0 4px 16px rgba(0,0,0,0.1)",
            "scraped_from": url,
        }
    except Exception as e:
        print(f"[Design] Scrape error: {e}")
        return get_preset("startup")


# ─────────────────────────────────────────────────────
#  Unsplash Image Fetcher
# ─────────────────────────────────────────────────────

UNSPLASH_API = "https://api.unsplash.com"


def fetch_images(
    query: str,
    count: int = 5,
    access_key: str = "",
) -> list[dict]:
    """
    Fetch relevant images from Unsplash (free API).
    Returns list of {url, thumb, alt, photographer}.
    """
    if not access_key:
        # Return placeholder images using picsum (no key needed)
        return [
            {
                "url": f"https://picsum.photos/1200/600?random={i}",
                "thumb": f"https://picsum.photos/400/200?random={i}",
                "alt": f"{query} image {i}",
                "photographer": "Picsum",
                "download_url": f"https://picsum.photos/1200/600?random={i}",
            }
            for i in range(count)
        ]

    try:
        r = requests.get(
            f"{UNSPLASH_API}/search/photos",
            params={"query": query, "per_page": count, "orientation": "landscape"},
            headers={"Authorization": f"Client-ID {access_key}"},
            timeout=10,
        )
        results = r.json().get("results", [])
        return [
            {
                "url": img["urls"]["regular"],
                "thumb": img["urls"]["thumb"],
                "alt": img.get("alt_description", query),
                "photographer": img["user"]["name"],
                "download_url": img["links"]["download"],
            }
            for img in results
        ]
    except Exception as e:
        print(f"[Unsplash] Error: {e}")
        return []


def images_to_html_context(images: list[dict], project_name: str) -> str:
    """Convert image list to context string for AI code generator."""
    if not images:
        return "No images available — use CSS gradients for backgrounds."
    lines = [f"Available images for {project_name}:"]
    for i, img in enumerate(images):
        lines.append(f"  Image {i+1}: {img['url']} (alt: {img['alt']})")
    return "\n".join(lines)
