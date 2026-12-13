"""Compuerta 9: enlaces internos verificados de verdad.

Cada enlace se prueba con una peticion que NO sigue redirecciones. Solo cuenta un
200. Un 301 se reescribe al destino final; cualquier otra respuesta (404, 410,
403, 429, 5xx o sin respuesta) quita el enlace y deja el texto.

Motivo: el 14-ago-2026, la lista `internal_links` de config.py para propertyledger
apuntaba a /hoa-condo-accounting/ (404 estable, 3/3, tanto para Chrome como para
Googlebot) y a /hoa-accounting-basics-guide-board-members-treasurers/ (404 para
Googlebot porque el post #115 sigue en BORRADOR). El post #322 los enlazo igual.

13-dic-2026: raditech #1224 salió del agente con
https://raditech.mx/dicom-viewer-guide-placeholder (404). Antes solo se quitaban
los 404 y los «sin respuesta»; un 403 (el firewall de Hostinger rechaza a ratos
a un «Googlebot» que llega desde Railway: G00 vio [200, 403, 403, 200, 200] en esa
misma corrida) dejaba el enlace en el texto sin contarlo como vivo, y G09a pasaba
igual con los otros. Ahora un enlace que no da 200 ni con Googlebot ni con un
navegador no se publica. Tampoco se revisaban los relativos (href="/algo").
"""
import re
from urllib.parse import urlparse

from gates import GateResult
from tools.html_tools import normalize_text
from tools.http import BROWSER_UA, GOOGLEBOT_UA, probe

_REDIRECCION = (301, 302, 307, 308)
# Respuestas que se aceptan tal cual con el UA de Googlebot. Lo demás se repite con
# UA de navegador antes de decidir (ver el docstring del módulo y tools/http.py:
# propertyledger bloquea al navegador; raditech, a veces, al «Googlebot» falso).
_DEFINITIVAS = (200, 404, 410) + _REDIRECCION


def _probar_interno(url: str) -> dict:
    r = probe(url, ua=GOOGLEBOT_UA)
    if r["status"] in _DEFINITIVAS:
        return r
    r2 = probe(url, ua=BROWSER_UA, retries=1)
    r2["status_googlebot"] = r["status"]
    return r2

MIN_INTERNOS = 3
MIN_EXTERNOS = 2


def extract_links(content: str) -> list[dict]:
    out = []
    for m in re.finditer(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                         content or "", re.I | re.S):
        out.append({"url": m.group(1).strip(),
                    "anchor": normalize_text(m.group(2)),
                    "raw": m.group(0)})
    return out


def _is_internal(url: str, site_host: str) -> bool:
    try:
        h = urlparse(url).netloc.lower().replace("www.", "")
        return (not h) or h == site_host
    except Exception:
        return False


def _es_relativo(url: str) -> bool:
    """href="/algo" (no "//otro-dominio"): es interno y también hay que probarlo."""
    return url.startswith("/") and not url.startswith("//")


def verify_links(content: str, site_url: str, service_pages: list = None) -> dict:
    """Verifica todos los enlaces y devuelve el diagnostico + el content corregido
    (301 -> destino final; cualquier cosa que no sea 200 -> enlace quitado dejando
    el texto)."""
    host = urlparse(site_url).netloc.lower().replace("www.", "")
    links = extract_links(content)
    internos = [l for l in links
                if (l["url"].startswith("http") and _is_internal(l["url"], host))
                or _es_relativo(l["url"])]
    externos = [l for l in links if l["url"].startswith("http") and not _is_internal(l["url"], host)]

    cache, arreglos = {}, []
    nuevo = content or ""

    for l in internos:
        u = l["url"]
        absoluta = f"{site_url.rstrip('/')}{u}" if _es_relativo(u) else u
        if absoluta not in cache:
            cache[absoluta] = _probar_interno(absoluta)
        r = cache[absoluta]
        l["status"] = r["status"]
        l["location"] = r["location"]
        l["ms"] = r["ms"]
        if "status_googlebot" in r:
            l["status_googlebot"] = r["status_googlebot"]

        if r["status"] in _REDIRECCION and r["location"]:
            destino = r["location"]
            if destino.startswith("/"):
                destino = f"{site_url.rstrip('/')}{destino}"
            nuevo = nuevo.replace(f'href="{u}"', f'href="{destino}"').replace(
                f"href='{u}'", f"href='{destino}'")
            arreglos.append(f"{r['status']}: {u} -> {destino} (reescrito al destino final)")
            l["reescrito_a"] = destino
        elif r["status"] != 200:
            # 404, 410, 403, 429, 5xx o sin respuesta, también tras repetir con UA
            # de navegador: no se publica un enlace que no se pudo comprobar.
            # Quita el <a> pero conserva el texto del ancla.
            nuevo = re.sub(re.escape(l["raw"]),
                           re.search(r"<a\b[^>]*>(.*?)</a>", l["raw"], re.I | re.S).group(1),
                           nuevo, count=1)
            gb = (f" (Googlebot: {r['status_googlebot']})"
                  if r.get("status_googlebot") not in (None, r["status"]) else "")
            arreglos.append(f"{r['status']}{gb}: {u} — enlace retirado (se conserva el texto)")
            l["retirado"] = True

    for l in externos:
        u = l["url"]
        if u not in cache:
            cache[u] = probe(u, ua=GOOGLEBOT_UA, retries=1)
        r = cache[u]
        l.update({"status": r["status"], "location": r["location"], "ms": r["ms"]})

    return {"internos": internos, "externos": externos,
            "content_corregido": nuevo, "arreglos": arreglos}


def g09_internal_links(content: str, site_url: str, service_pages: list = None) -> tuple:
    """Devuelve (lista de GateResult, content_corregido, diagnostico)."""
    v = verify_links(content, site_url, service_pages)
    internos, externos = v["internos"], v["externos"]
    vivos = [l for l in internos if l.get("status") == 200 or l.get("reescrito_a")]
    out = []

    out.append(GateResult(
        "G09a", f"Minimo {MIN_INTERNOS} enlaces internos que responden 200",
        passed=len(vivos) >= MIN_INTERNOS,
        reason="" if len(vivos) >= MIN_INTERNOS else
               f"solo {len(vivos)} enlaces internos vivos de {len(internos)} encontrados",
        details={"total": len(internos), "vivos": len(vivos),
                 "verificados": [{k: l.get(k) for k in
                                  ("url", "anchor", "status", "status_googlebot", "location", "ms",
                                   "reescrito_a", "retirado")}
                                 for l in internos]},
    ))

    anchors = [l["anchor"] for l in vivos if l.get("anchor")]
    variados = len(set(anchors)) >= max(2, len(anchors) - 1) if anchors else False
    out.append(GateResult(
        "G09b", "Anclas descriptivas y variadas",
        passed=variados,
        reason="" if variados else f"anclas repetidas: {[a for a in set(anchors) if anchors.count(a) > 1]}",
        details={"anchors": anchors},
    ))

    servicio = service_pages or []
    a_servicio = [l for l in vivos
                  if any(s.rstrip("/") in (l.get("reescrito_a") or l["url"]).rstrip("/")
                         for s in servicio)]
    out.append(GateResult(
        "G09c", "Al menos 1 enlace a la pagina de servicio pertinente",
        passed=bool(a_servicio),
        reason="" if a_servicio else
               f"ningun enlace apunta a una pagina de servicio ({len(servicio)} configuradas)",
        details={"paginas_servicio": servicio,
                 "encontrados": [l["url"] for l in a_servicio]},
    ))

    ext_ok = [l for l in externos if l.get("status") in (200, 301, 302, 307, 308)]
    out.append(GateResult(
        "G09d", f"Minimo {MIN_EXTERNOS} enlaces externos a fuentes reales",
        passed=len(ext_ok) >= MIN_EXTERNOS,
        reason="" if len(ext_ok) >= MIN_EXTERNOS else
               f"solo {len(ext_ok)} externos alcanzables de {len(externos)}",
        details={"verificados": [{k: l.get(k) for k in ("url", "anchor", "status", "ms")}
                                 for l in externos]},
    ))

    return out, v["content_corregido"], v
