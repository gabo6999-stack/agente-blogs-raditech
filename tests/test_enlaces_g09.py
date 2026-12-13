"""Prueba sin red de G09: ningún enlace interno que no dé 200 llega publicado.

Caso real: raditech #1224 (11-dic-2026) salió con
https://raditech.mx/dicom-viewer-guide-placeholder (404 para un navegador), porque
la compuerta solo quitaba los 404 y los «sin respuesta», y el «Googlebot» que llega
desde Railway a veces recibe 403 del firewall de Hostinger.

    python tests/test_enlaces_g09.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import gates.links as links  # noqa: E402
from tools.http import BROWSER_UA, GOOGLEBOT_UA  # noqa: E402

SITE = "https://raditech.mx"

# (status con Googlebot, status con navegador, location)
SERVIDOR = {
    f"{SITE}/viva/": (200, 200, None),
    f"{SITE}/otra-viva/": (200, 200, None),
    f"{SITE}/tercera-viva/": (200, 200, None),
    f"{SITE}/dicom-viewer-guide-placeholder": (403, 404, None),     # el caso del 11-dic
    f"{SITE}/firewall-a-googlebot/": (403, 200, None),              # buena: el WAF solo frena al «Googlebot»
    f"{SITE}/bloqueada-siempre/": (403, 403, None),
    f"{SITE}/caida/": (503, 503, None),
    f"{SITE}/borrada/": (410, 410, None),
    f"{SITE}/movida/": (301, 301, f"{SITE}/viva/"),
    f"{SITE}/relativa-rota/": (404, 404, None),
    f"{SITE}/relativa-buena/": (200, 200, None),
}
LLAMADAS = []


def probe_falso(url, ua=GOOGLEBOT_UA, timeout=25, retries=2):
    LLAMADAS.append((url, "googlebot" if ua == GOOGLEBOT_UA else "navegador"))
    gb, nav, loc = SERVIDOR.get(url, (404, 404, None))
    st = gb if ua == GOOGLEBOT_UA else nav
    return {"url": url, "status": st, "location": loc if st in (301, 302, 307, 308) else None,
            "ms": 1, "error": None}


links.probe = probe_falso

def a(href, texto):
    return f'<a href="{href}">{texto}</a>'

CONTENT = "<p>" + " · ".join([
    a(f"{SITE}/viva/", "uno"), a(f"{SITE}/otra-viva/", "dos"), a(f"{SITE}/tercera-viva/", "tres"),
    a(f"{SITE}/dicom-viewer-guide-placeholder", "guía de DICOM"),
    a(f"{SITE}/firewall-a-googlebot/", "cuatro"),
    a(f"{SITE}/bloqueada-siempre/", "bloqueada"),
    a(f"{SITE}/caida/", "caída"),
    a(f"{SITE}/borrada/", "borrada"),
    a(f"{SITE}/movida/", "movida"),
    a("/relativa-rota/", "relativa rota"),
    a("/relativa-buena/", "relativa buena"),
    a("https://dicom.nema.org/", "externo"),
]) + "</p>"

res, corregido, diag = links.g09_internal_links(CONTENT, SITE, [])
por_url = {l["url"]: l for l in diag["internos"]}

CASOS = [
    ("el placeholder del 11-dic (403 a Googlebot, 404 a navegador) se retira",
     "dicom-viewer-guide-placeholder" not in corregido and "guía de DICOM" in corregido),
    ("403 solo para Googlebot y 200 para navegador: se conserva y cuenta como vivo",
     f'href="{SITE}/firewall-a-googlebot/"' in corregido
     and por_url[f"{SITE}/firewall-a-googlebot/"]["status"] == 200),
    ("403 con los dos se retira", "bloqueada-siempre" not in corregido),
    ("503 se retira", f"{SITE}/caida/" not in corregido),
    ("410 se retira sin repetir con navegador",
     "borrada" in corregido and f"{SITE}/borrada/" not in corregido
     and (f"{SITE}/borrada/", "navegador") not in LLAMADAS),
    ("301 se reescribe al destino", f'href="{SITE}/movida/"' not in corregido
     and corregido.count(f'href="{SITE}/viva/"') == 2),
    ("relativo roto se retira", 'href="/relativa-rota/"' not in corregido and "relativa rota" in corregido),
    ("relativo bueno se conserva", 'href="/relativa-buena/"' in corregido),
    ("el externo no se toca", 'href="https://dicom.nema.org/"' in corregido),
    ("G09a pasa con los vivos (3 + firewall + relativa + movida)",
     res[0].passed and res[0].details["vivos"] == 6),
]

fallos = 0
for desc, ok in CASOS:
    fallos += not ok
    print(f"[{'OK' if ok else 'FALLA'}] {desc}")
print("arreglos:", *diag["arreglos"], sep="\n  ")
print("RESULTADO:", "todo OK" if not fallos else f"{fallos} falla(s)")
sys.exit(1 if fallos else 0)
