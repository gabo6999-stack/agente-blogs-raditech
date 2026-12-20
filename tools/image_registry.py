"""Registro de imagenes usadas por sitio (compuerta 2).

Tres indices, porque el hash solo no basta: Unsplash sirve el mismo recurso con
distinto nombre y a veces recomprimido, asi que un byte distinto cambia el
SHA-256. Se guarda tambien nombre de archivo y dimensiones para cazar re-subidas
del mismo recurso con otro nombre.

Desde el 20-dic-2026 hay un cuarto indice, la HUELLA VISUAL (dHash de 64 bits).
WordPress recomprime lo que se sube, asi que los bytes de una foto ya publicada
nunca coinciden con los que entrega Unsplash. Medido sobre las 38 portadas de
raditech: la misma foto queda a distancia 0-1 y dos fotos distintas a 20 o mas.
"""
import hashlib
import io

import requests

from tools import store
from tools.http import BROWSER_UA

NAME = "image-registry"
HUELLA_MAX_DIST = 6        # bits distintos (de 64) para considerarlas la misma foto


def _empty():
    return {"by_hash": {}, "by_filename": {}, "by_dims": {}, "by_unsplash_id": {},
            "by_huella": {}}


def load(site_key: str) -> dict:
    reg = store.load(site_key, NAME, _empty())
    for k in _empty():
        reg.setdefault(k, {})
    return reg


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def huella(data: bytes) -> str | None:
    """dHash de 64 bits en hexadecimal, o None si los bytes no son una imagen
    legible o la imagen es lisa (sin contraste todas se parecen entre si)."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("L").resize((9, 8), Image.LANCZOS)
        px = im.tobytes()
    except Exception as e:
        print(f"[image-registry] sin huella visual: {e}")
        return None
    if max(px) - min(px) < 16:
        return None
    bits = 0
    for fila in range(8):
        for col in range(8):
            i = fila * 9 + col
            bits = (bits << 1) | (px[i] > px[i + 1])
    return f"{bits:016x}"


def _misma_foto(reg: dict, h: str | None) -> dict | None:
    if not h:
        return None
    for otra, entry in reg["by_huella"].items():
        if bin(int(h, 16) ^ int(otra, 16)).count("1") <= HUELLA_MAX_DIST:
            return entry
    return None


def check(site_key: str, image_bytes: bytes, filename: str = "",
          width: int = None, height: int = None, unsplash_id: str = "") -> dict:
    """Devuelve {'duplicate': bool, 'reason': str, 'match': ...} SIN registrar."""
    reg = load(site_key)
    h = sha256(image_bytes)

    if h in reg["by_hash"]:
        return {"duplicate": True, "hash": h,
                "reason": f"SHA-256 identico a la imagen del post {reg['by_hash'][h].get('post_id')}",
                "match": reg["by_hash"][h]}

    igual = _misma_foto(reg, huella(image_bytes))
    if igual:
        return {"duplicate": True, "hash": h,
                "reason": f"es la misma foto del post {igual.get('post_id')} (huella visual)",
                "match": igual}

    if unsplash_id and unsplash_id in reg["by_unsplash_id"]:
        return {"duplicate": True, "hash": h,
                "reason": f"mismo recurso de Unsplash ({unsplash_id}) ya usado en el post "
                          f"{reg['by_unsplash_id'][unsplash_id].get('post_id')}",
                "match": reg["by_unsplash_id"][unsplash_id]}

    if filename and filename in reg["by_filename"]:
        return {"duplicate": True, "hash": h,
                "reason": f"nombre de archivo repetido ({filename})",
                "match": reg["by_filename"][filename]}

    dims = f"{width}x{height}" if width and height else None
    if dims and dims in reg["by_dims"]:
        prev = reg["by_dims"][dims]
        # mismas dimensiones + mismo tamaño en bytes ~ misma foto recomprimida
        if abs(prev.get("bytes", 0) - len(image_bytes)) < 1024:
            return {"duplicate": True, "hash": h,
                    "reason": f"mismas dimensiones ({dims}) y tamaño casi identico al del post "
                              f"{prev.get('post_id')} — probable re-subida del mismo recurso",
                    "match": prev}

    return {"duplicate": False, "hash": h, "reason": "", "match": None}


def register(site_key: str, image_bytes: bytes, filename: str = "", width: int = None,
             height: int = None, unsplash_id: str = "", post_id: int = None,
             media_id: int = None, url: str = "") -> dict:
    reg = load(site_key)
    h = sha256(image_bytes)
    entry = {"hash": h, "filename": filename, "width": width, "height": height,
             "bytes": len(image_bytes), "unsplash_id": unsplash_id,
             "post_id": post_id, "media_id": media_id, "url": url}
    reg["by_hash"][h] = entry
    hv = huella(image_bytes)
    if hv:
        reg["by_huella"][hv] = entry
    if filename:
        reg["by_filename"][filename] = entry
    if width and height:
        reg["by_dims"][f"{width}x{height}"] = entry
    if unsplash_id:
        reg["by_unsplash_id"][unsplash_id] = entry
    store.save(site_key, NAME, reg)
    return entry


def count(site_key: str) -> int:
    return len(load(site_key)["by_hash"])


def sincronizar(site_key: str, portadas: list[dict], max_descargas: int = 60) -> int:
    """Registra las portadas que ya estan en WordPress y el agente no conoce.

    `register` solo corre cuando publica el agente: las fotos de un borrador que
    una persona publica a mano, o de un post escrito fuera del agente, no entraban
    al registro. Paso con raditech #1224 (publicado a mano el 13-dic-2026): el 18-dic
    el agente eligio la misma foto para #1232.

    `portadas` es [{'post_id', 'media_id', 'url'}], de la mas nueva a la mas vieja.
    Se guarda por media_id, asi que cada foto se descarga una sola vez. Si algo
    falla se sigue adelante: esto no debe tumbar la corrida.
    """
    reg = load(site_key)
    vistas = reg.setdefault("media_vistas", {})
    nuevas = intentos = fallos = 0
    for p in portadas:
        mid = str(p.get("media_id") or "")
        if not mid or mid in vistas or not p.get("url"):
            continue
        if intentos >= max_descargas or fallos >= 3:     # servidor caido: se reintenta otro dia
            break
        intentos += 1
        try:
            r = requests.get(p["url"], headers={"User-Agent": BROWSER_UA}, timeout=20)
            r.raise_for_status()
        except Exception as e:
            print(f"[image-registry] no se pudo leer la portada {mid}: {e}")
            fallos += 1
            continue
        h, hv = sha256(r.content), huella(r.content)
        entry = {"hash": h, "filename": "", "width": None, "height": None,
                 "bytes": len(r.content), "unsplash_id": "", "post_id": p.get("post_id"),
                 "media_id": p.get("media_id"), "url": p["url"]}
        reg["by_hash"].setdefault(h, entry)
        if hv:
            reg["by_huella"].setdefault(hv, entry)
        vistas[mid] = hv or ""
        nuevas += 1
    if nuevas:
        store.save(site_key, NAME, reg)
    return nuevas
