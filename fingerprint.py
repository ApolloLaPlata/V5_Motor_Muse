#!/usr/bin/env python3
"""Deterministic anti-detect browser fingerprint manager per slot."""

import hashlib
import json
import random
from pathlib import Path
from typing import Any, Dict

PROFILES_DIR = Path(__file__).resolve().parent / "profiles"

_VIEWPORTS = [
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1920, "height": 1080},
]

_WEBGL_PROFILES = [
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 580 Series Direct3D11 vs_5_0 ps_5_0, D3D11)"),
]

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]


def get_slot_profile_dir(slot_id: int) -> Path:
    d = PROFILES_DIR / f"slot_{int(slot_id)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_or_create_fingerprint(slot_id: int, slot_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Return a stable, persistent fingerprint for this slot so sessions never mutate."""
    pdir = get_slot_profile_dir(slot_id)
    fp_file = pdir / "fingerprint.json"
    if fp_file.exists():
        try:
            return json.loads(fp_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    seed = int(hashlib.sha256(f"v5-motor-slot-{slot_id}".encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    vp = rng.choice(_VIEWPORTS)
    webgl_vendor, webgl_renderer = rng.choice(_WEBGL_PROFILES)
    ua = rng.choice(_USER_AGENTS)
    platform = "Win32" if "Windows" in ua else "Linux x86_64"

    fp = {
        "slot_id": int(slot_id),
        "user_agent": ua,
        "platform": platform,
        "locale": slot_cfg.get("locale") or "pt-BR",
        "timezone": slot_cfg.get("timezone") or "America/Sao_Paulo",
        "geolocation": slot_cfg.get("geolocation") or {"latitude": -23.5505, "longitude": -46.6333},
        "viewport": vp,
        "hardware_concurrency": rng.choice([4, 6, 8, 12]),
        "device_memory": rng.choice([4, 8, 16]),
        "webgl_vendor": webgl_vendor,
        "webgl_renderer": webgl_renderer,
        "canvas_noise_seed": rng.randint(1, 999999),
    }
    fp_file.write_text(json.dumps(fp, indent=2, ensure_ascii=False), encoding="utf-8")
    return fp


def build_stealth_init_script(fp: Dict[str, Any]) -> str:
    """JavaScript init script injected into every page before site JS runs."""
    return f"""
(() => {{
  const overrideProp = (obj, prop, value) => {{
    try {{
      Object.defineProperty(obj, prop, {{ get: () => value, configurable: true }});
    }} catch (e) {{}}
  }};

  overrideProp(navigator, 'webdriver', undefined);
  overrideProp(navigator, 'platform', {json.dumps(fp["platform"])});
  overrideProp(navigator, 'languages', ['pt-BR', 'pt', 'en-US', 'en']);
  overrideProp(navigator, 'hardwareConcurrency', {int(fp["hardware_concurrency"])});
  overrideProp(navigator, 'deviceMemory', {int(fp["device_memory"])});

  if (!window.chrome) {{
    window.chrome = {{ runtime: {{}} }};
  }}

  const getParam = WebGLRenderingContext.prototype.getParameter;
  WebGLRenderingContext.prototype.getParameter = function(param) {{
    if (param === 37445) return {json.dumps(fp["webgl_vendor"])};
    if (param === 37446) return {json.dumps(fp["webgl_renderer"])};
    return getParam.call(this, param);
  }};

  // Subtle deterministic canvas fingerprint offset
  const seed = {int(fp["canvas_noise_seed"])};
  const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = function(...args) {{
    try {{
      const ctx = this.getContext('2d');
      if (ctx && this.width > 0 && this.height > 0) {{
        const img = ctx.getImageData(0, 0, 1, 1);
        img.data[0] = (img.data[0] ^ (seed & 3)) & 255;
        ctx.putImageData(img, 0, 0);
      }}
    }} catch (e) {{}}
    return origToDataURL.apply(this, args);
  }};
}})();
"""
