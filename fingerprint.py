#!/usr/bin/env python3
"""Fingerprint por slot — padrão NATIVO COERENTE (desenho C# do PC).

IdentityMode (slot_cfg["identity_mode"]):
- "native_coherent" (PADRÃO, canais/Google): UA nativo do Chrome real,
  sem UA de lista, sem spoof de platform/WebGL/canvas/hardware — para
  UA/Sec-CH-UA/userAgentData/TLS baterem entre si. Spoof mal casado é
  assinatura. Locale pt-BR e timezone da geolocalização do proxy via CDP
  (motor_server). O undetected-chromedriver já trata a automação.
- "game_spoof" (OPÇÃO DESLIGADA, só se explicitamente configurada no
  slot): fingerprint determinística injetada (UA Windows de lista,
  WebGL mascarado, ruído de canvas, platform/hardware) — desenho do
  farm/Huntera, NÃO usar em canal social sem decisão explícita.

Migração: fingerprint.json antigo com campos de spoof, em modo nativo, é
reescrito nativo preservando viewport/timezone/locale.
"""

import hashlib
import json
import random
from pathlib import Path
from typing import Any, Dict

PROFILES_DIR = Path(__file__).resolve().parent / "profiles"

IDENTITY_NATIVE = "native_coherent"
IDENTITY_GAME_SPOOF = "game_spoof"

# Campos que só existem em game_spoof; em modo nativo são removidos.
SPOOF_FIELDS = (
    "user_agent", "platform", "hardware_concurrency", "device_memory",
    "webgl_vendor", "webgl_renderer", "canvas_noise_seed",
)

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


def resolver_identity_mode(slot_cfg: Dict[str, Any]) -> str:
    """native_coherent é o padrão; game_spoof só explícito no slot_cfg."""
    mode = str((slot_cfg or {}).get("identity_mode") or "").strip().lower()
    return IDENTITY_GAME_SPOOF if mode == IDENTITY_GAME_SPOOF else IDENTITY_NATIVE


def _rng(slot_id: int) -> random.Random:
    seed = int(hashlib.sha256(f"v5-motor-slot-{slot_id}".encode("utf-8")).hexdigest()[:8], 16)
    return random.Random(seed)


def _fingerprint_nativa(slot_id: int, slot_cfg: Dict[str, Any],
                        anterior: Dict[str, Any]) -> Dict[str, Any]:
    """Nativa coerente: só viewport real, locale e timezone do proxy."""
    rng = _rng(slot_id)
    viewport = anterior.get("viewport") or slot_cfg.get("viewport") or rng.choice(_VIEWPORTS)
    return {
        "slot_id": int(slot_id),
        "identity_mode": IDENTITY_NATIVE,
        "locale": slot_cfg.get("locale") or anterior.get("locale") or "pt-BR",
        "timezone": slot_cfg.get("timezone") or anterior.get("timezone") or "America/Sao_Paulo",
        "viewport": viewport,
    }


def _fingerprint_game_spoof(slot_id: int, slot_cfg: Dict[str, Any],
                            anterior: Dict[str, Any]) -> Dict[str, Any]:
    rng = _rng(slot_id)
    vp = anterior.get("viewport") or rng.choice(_VIEWPORTS)
    webgl_vendor, webgl_renderer = rng.choice(_WEBGL_PROFILES)
    ua = rng.choice(_USER_AGENTS)
    platform = "Win32" if "Windows" in ua else "Linux x86_64"
    return {
        "slot_id": int(slot_id),
        "identity_mode": IDENTITY_GAME_SPOOF,
        "user_agent": ua,
        "platform": platform,
        "locale": slot_cfg.get("locale") or anterior.get("locale") or "pt-BR",
        "timezone": slot_cfg.get("timezone") or anterior.get("timezone") or "America/Sao_Paulo",
        "geolocation": slot_cfg.get("geolocation") or anterior.get("geolocation")
        or {"latitude": -23.5505, "longitude": -46.6333},
        "viewport": vp,
        "hardware_concurrency": rng.choice([4, 6, 8, 12]),
        "device_memory": rng.choice([4, 8, 16]),
        "webgl_vendor": webgl_vendor,
        "webgl_renderer": webgl_renderer,
        "canvas_noise_seed": rng.randint(1, 999999),
    }


def load_or_create_fingerprint(slot_id: int, slot_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Fingerprint persistente do slot, no identity_mode configurado.

    Arquivo antigo incompatível com o modo (spoof em modo nativo, ou
    nativo em modo game_spoof) é migrado preservando viewport/timezone/
    locale — a sessão (chrome_data) nunca é tocada.
    """
    slot_cfg = slot_cfg or {}
    mode = resolver_identity_mode(slot_cfg)
    pdir = get_slot_profile_dir(slot_id)
    fp_file = pdir / "fingerprint.json"
    anterior: Dict[str, Any] = {}
    if fp_file.exists():
        try:
            anterior = json.loads(fp_file.read_text(encoding="utf-8"))
            if not isinstance(anterior, dict):
                anterior = {}
        except Exception:
            anterior = {}

    if anterior:
        tem_spoof = any(campo in anterior for campo in SPOOF_FIELDS)
        if mode == IDENTITY_NATIVE and not tem_spoof \
                and anterior.get("identity_mode") == IDENTITY_NATIVE:
            # Já nativa: só timezone/locale explícitos do cfg (geo do proxy)
            # podem atualizar; sem mudança, devolve como está.
            atualizada = dict(anterior)
            for campo in ("locale", "timezone"):
                if slot_cfg.get(campo):
                    atualizada[campo] = slot_cfg[campo]
            if atualizada != anterior:
                fp_file.write_text(json.dumps(atualizada, indent=2, ensure_ascii=False),
                                   encoding="utf-8")
            return atualizada
        if mode == IDENTITY_GAME_SPOOF and tem_spoof \
                and anterior.get("identity_mode") == IDENTITY_GAME_SPOOF:
            return anterior

    if mode == IDENTITY_GAME_SPOOF:
        fp = _fingerprint_game_spoof(slot_id, slot_cfg, anterior)
    else:
        fp = _fingerprint_nativa(slot_id, slot_cfg, anterior)
    fp_file.write_text(json.dumps(fp, indent=2, ensure_ascii=False), encoding="utf-8")
    return fp


def build_stealth_init_script(fp: Dict[str, Any]) -> str:
    """Script injetado por página. VAZIO em native_coherent (padrão):
    o undetected-chromedriver já trata automação e nada é mascarado.
    Só game_spoof injeta platform/WebGL/canvas/hardware."""
    if (fp or {}).get("identity_mode") != IDENTITY_GAME_SPOOF:
        return ""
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
