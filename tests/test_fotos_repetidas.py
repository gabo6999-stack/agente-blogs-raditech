"""Prueba sin red del registro de fotos y de la comprobación 2b.

Casos reales del 18-dic-2026 en raditech:
  - #1232 salió con la misma foto que #1224, que se había publicado a mano y por eso
    nunca entró al registro. WordPress la había recomprimido: los bytes no coincidían.
  - 2b_imagen_destacada_visible daba NO en todos los posts, porque el sitio pinta la
    portada con un módulo propio, sin la clase wp-post-image.

    python tests/test_fotos_repetidas.py
"""
import io
import os
import random
import sys
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="fotos-")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw  # noqa: E402

from tools import image_registry as reg  # noqa: E402
from tools.site_health import _img_con_archivo  # noqa: E402

fallos = []


def ok(nombre, cond):
    print(("OK   " if cond else "FALLA") + " " + nombre)
    if not cond:
        fallos.append(nombre)


def foto(semilla, w=1080, h=720, calidad=90):
    r = random.Random(semilla)
    im = Image.new("RGB", (1080, 720), (r.randrange(256),) * 3)
    d = ImageDraw.Draw(im)
    for _ in range(25):
        x, y = r.randrange(1080), r.randrange(720)
        d.ellipse((x, y, x + r.randrange(80, 500), y + r.randrange(80, 400)), fill=(r.randrange(256),) * 3)
    b = io.BytesIO()
    im.resize((w, h)).save(b, "JPEG", quality=calidad)
    return b.getvalue()


# ── Huella visual ────────────────────────────────────────────────────────────
unsplash, en_wp = foto(1), foto(1, 1024, 683, 60)
ok("la recompresión de WordPress cambia los bytes", reg.sha256(unsplash) != reg.sha256(en_wp))
reg.register("s", en_wp, post_id=1224, media_id=1223)
d = reg.check("s", unsplash)
ok("la misma foto recomprimida se detecta", d["duplicate"] and "1224" in d["reason"])
ok("veinte fotos distintas no se confunden con ella",
   not any(reg.check("s", foto(i))["duplicate"] for i in range(2, 22)))
liso = io.BytesIO()
Image.new("RGB", (800, 600), (30, 30, 30)).save(liso, "JPEG")
ok("una imagen lisa no tiene huella", reg.huella(liso.getvalue()) is None)
ok("unos bytes que no son imagen no tumban nada", reg.huella(b"<svg/>") is None)

# ── Un registro guardado por la versión anterior (sin by_huella) sigue sirviendo ─
from tools import store  # noqa: E402
store.save("viejo", reg.NAME, {"by_hash": {"x": {"post_id": 1}}, "by_filename": {}})
ok("un registro viejo se lee sin error", not reg.check("viejo", unsplash)["duplicate"])

# ── Sincronización con WordPress ─────────────────────────────────────────────
PEDIDAS = []


class Resp:
    def __init__(self, content, status=200):
        self.content, self.status = content, status

    def raise_for_status(self):
        if self.status != 200:
            raise RuntimeError(f"HTTP {self.status}")


SERVIDOR = {"https://w/a.jpg": Resp(foto(50, 1024, 683, 60)), "https://w/b.jpg": Resp(foto(51)),
            "https://w/rota.jpg": Resp(b"", 404)}


def get_falso(url, **kw):
    PEDIDAS.append(url)
    return SERVIDOR[url]


reg.requests.get = get_falso
PORTADAS = [{"post_id": 1232, "media_id": 10, "url": "https://w/a.jpg"},
            {"post_id": 1190, "media_id": 11, "url": "https://w/b.jpg"},
            {"post_id": 1180, "media_id": 12, "url": "https://w/rota.jpg"}]
ok("registra las dos que responden y salta la rota", reg.sincronizar("t", PORTADAS) == 2)
d = reg.check("t", foto(50))
ok("una foto publicada a mano ya no se puede repetir", d["duplicate"] and "1232" in d["reason"])
PEDIDAS.clear()
reg.sincronizar("t", PORTADAS)
ok("la segunda vez solo reintenta la rota", PEDIDAS == ["https://w/rota.jpg"])
PEDIDAS.clear()
reg.sincronizar("caido", [{"post_id": i, "media_id": i, "url": "https://w/rota.jpg"} for i in range(1, 50)])
ok("con el servidor caído se rinde a los 3 fallos", len(PEDIDAS) == 3)

# ── Comprobación 2b ──────────────────────────────────────────────────────────
URL = "https://raditech.mx/wp-content/uploads/2026/12/seguridad-informatica.jpg"
PORTADA = ('<figure class="rt-post-portada"><img width="1024" height="768" '
           'src="https://raditech.mx/wp-content/uploads/2026/12/seguridad-informatica-1024x768.jpg" '
           'class="attachment-large size-large" alt="x"></figure>')
OG = f'<meta property="og:image" content="{URL}" />'
ENLACE = '<a href="https://sparkdynamic.com/en/shop/product/seguridad-informatica?vid=1">x</a>'
ok("2b: ve la portada del módulo propio", _img_con_archivo(PORTADA, URL))
ok("2b: og:image y un enlace no cuentan como foto", not _img_con_archivo(OG + ENLACE, URL))
ok("2b: otra foto con nombre parecido no cuenta",
   not _img_con_archivo('<img src="/wp-content/uploads/seguridad-informatica-hospital.jpg">', URL))
ok("2b: reconoce el original -scaled",
   _img_con_archivo('<img src="/wp-content/uploads/foto-300x200.jpg">', "https://w/foto-scaled.jpg"))
ok("2b: sin URL de la imagen no inventa un sí", not _img_con_archivo(PORTADA, ""))

print("\nRESULTADO: " + ("todo OK" if not fallos else f"{len(fallos)} FALLAN: {fallos}"))
sys.exit(1 if fallos else 0)
