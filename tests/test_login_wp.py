"""Prueba sin red: G01 no confunde la pantalla «confirmar correo de administrador»
con un login rechazado (raditech, 11-dic-2026, borrador #1224).

    python tests/test_login_wp.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.rankmath_browser import _sesion_iniciada  # noqa: E402

BASE = "https://raditech.mx"
SESION = [{"name": "wordpress_test_cookie", "value": "WP Cookie check"},
          {"name": "wordpress_logged_in_0123456789abcdef", "value": "GavitoA|..."}]
SIN_SESION = [{"name": "wordpress_test_cookie", "value": "WP Cookie check"}]

CASOS = [
    # (descripción, url después de enviar el formulario, cookies, esperado)
    ("entra al escritorio", f"{BASE}/wp-admin/", SESION, True),
    ("pantalla de confirmar correo (el caso del 11-dic)",
     f"{BASE}/wp-login.php?action=confirm_admin_email&wp_lang=es_MX", SESION, True),
    ("contraseña mala: se queda en wp-login sin cookie", f"{BASE}/wp-login.php", SIN_SESION, False),
    ("contraseña mala sin ninguna cookie", f"{BASE}/wp-login.php", [], False),
    ("redirige fuera de wp-login aunque no haya cookie legible", f"{BASE}/wp-admin/", [], True),
]

fallos = 0
for desc, url, cookies, esperado in CASOS:
    obtenido = _sesion_iniciada(url, cookies)
    ok = obtenido == esperado
    fallos += not ok
    print(f"[{'OK' if ok else 'FALLA'}] {desc}: {obtenido}")

print("RESULTADO:", "todo OK" if not fallos else f"{fallos} falla(s)")
sys.exit(1 if fallos else 0)
