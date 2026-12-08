import re
import json
import anthropic
from json_repair import repair_json
from config import ANTHROPIC_API_KEY, CLAUDE_MODEL, SITES
from prompts.system import get_system_prompt
from tools.faq_schema import rebuild_faq_jsonld

# Sonnet 5.5 piensa por defecto (adaptive) y ese pensamiento cuenta contra max_tokens.
# Con 20000, como en Sonnet 4.5, un artículo largo podía cortarse a medias y abortar.
# Por encima de ~21000 el SDK exige streaming, de ahí _llamar().
MAX_TOKENS = 32000


def _llamar(client, **kwargs):
    """messages.create por streaming; devuelve el mensaje completo, igual que create."""
    with client.messages.stream(**kwargs) as stream:
        return stream.get_final_message()


def _texto(bloques) -> str:
    """Junta solo los bloques de texto: la respuesta puede traer bloques `thinking`
    (vacíos por defecto) y, con web_search, los avisos entre búsquedas también
    llegan como `thinking`. Leer por tipo, nunca por posición."""
    return "".join(b.text for b in bloques if getattr(b, "type", "") == "text")


def _revisar_negativa(response, que: str):
    """Una negativa llega como HTTP 200 con stop_reason «refusal» y sin texto útil."""
    if response.stop_reason == "refusal":
        raise RuntimeError(
            f"[Writer] El modelo se negó a responder ({que}); "
            f"detalle: {getattr(response, 'stop_details', None)}. NO se publica nada.")


def _faq_script_en_content(site: dict) -> bool:
    """¿El <script> FAQPage va dentro del content?

    No, si el sitio lo guarda en Rank Math (`faq_schema_via_meta`) o si no lleva
    schema FAQ (`sin_faq_schema`). La compuerta G07e rechaza cualquier <script> en
    el content, así que con el valor por defecto (True) ningún artículo pasaría:
    eso tuvo a raditech y propertyledger sin publicar desde el 14-ago-2026.
    """
    return not (site.get("faq_schema_via_meta") or site.get("sin_faq_schema"))


def _parse_json(text: str) -> dict:
    """Extrae y parsea JSON de la respuesta de Claude, con reparación automática."""
    clean = text.strip()
    if "```" in clean:
        parts = clean.split("```")
        for part in parts[1::2]:
            candidate = part.lstrip("json").strip()
            if candidate.startswith("{"):
                clean = candidate
                break
    clean = clean.strip()

    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        repaired = repair_json(clean, return_objects=True)
        if isinstance(repaired, dict):
            return repaired
        raise ValueError(f"No se pudo parsear el JSON: {clean[:200]}")


def edit_blog(site_key: str, current_post: dict, instruction: str) -> dict:
    """
    Usa Claude para corregir/editar un blog existente según una instrucción.
    Retorna el mismo diccionario de blog_data con los cambios aplicados.
    """
    site = SITES[site_key]
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    language = site.get("language", "es")

    if language == "en":
        system_prompt = f"""You are an expert SEO content editor specialized in {site['niche']}.
Your task is to correct and improve an existing blog article according to the editor's instructions.

INSTRUCTIONS:
- Language: US English
- Tone: professional but accessible, precise but easy to understand
- Apply ONLY the changes requested by the editor
- Keep the existing HTML structure unless told otherwise
- Preserve all correct information from the original article
- NEVER include <img> tags in the content — images are handled separately

RESPONSE FORMAT:
Respond ONLY with valid JSON in this EXACT field order. The large "content" field MUST come LAST so metadata is never lost if the response is long:
{{
  "title": "Article title",
  "slug": "article-title-in-slug-form",
  "rank_math_title": "SEO meta title (60 characters max)",
  "rank_math_description": "SEO meta description (160 characters max)",
  "rank_math_focus_keyword": "primary keyword",
  "tags": ["tag1", "tag2", "tag3"],
  "unsplash_query": "2-3 word English query to search a related image on Unsplash",
  "excerpt": "Summary, 150 characters max",
  "content": "Full HTML content of the article (this field LAST)"
}}

JSON RULES:
- Emit all small metadata fields FIRST, then "content" LAST.
- The "content" field is HTML — escape ALL internal quotes as \\\"
- Do not include the H1 inside content, only the article body
- Do not add text outside the JSON"""
    else:
        system_prompt = f"""Eres un experto editor de contenido SEO especializado en {site['niche']}.
Tu tarea es corregir y mejorar un artículo de blog existente según las instrucciones del editor.

INSTRUCCIONES:
- Idioma: español (México)
- Tono: profesional pero accesible, científico pero entendible
- Aplica SOLO los cambios indicados por el editor
- Mantén la estructura HTML existente a menos que se indique lo contrario
- Conserva toda la información correcta del artículo original
- NUNCA incluyas etiquetas <img> en el content — las imágenes se manejan por separado

FORMATO DE RESPUESTA:
Responde ÚNICAMENTE con un JSON válido en ESTE orden exacto de campos. El campo grande "content" DEBE ir AL FINAL para que el metadata nunca se pierda si la respuesta es larga:
{{
  "title": "Título del artículo",
  "slug": "titulo-del-articulo-en-slug",
  "rank_math_title": "Meta title SEO (60 caracteres máximo)",
  "rank_math_description": "Meta description SEO (160 caracteres máximo)",
  "rank_math_focus_keyword": "keyword principal",
  "tags": ["tag1", "tag2", "tag3"],
  "unsplash_query": "2-3 palabras en inglés para buscar imagen en Unsplash",
  "excerpt": "Resumen de 150 caracteres máximo",
  "content": "Contenido HTML completo del artículo (este campo AL FINAL)"
}}

REGLAS DEL JSON:
- Emite primero todos los campos de metadata y el "content" AL FINAL.
- El campo "content" es HTML — escapa TODAS las comillas internas como \\\"
- No incluyas el H1 dentro del content, solo el cuerpo del artículo
- No agregues texto fuera del JSON"""

    tags_str = ", ".join(current_post.get("tags", [])) or "(ninguno)"
    user_message = f"""Corrige y mejora el siguiente artículo según esta instrucción:

INSTRUCCIÓN DEL EDITOR: {instruction}

ARTÍCULO ACTUAL:
Título: {current_post.get('title', '')}
Excerpt: {current_post.get('excerpt', '')}
Meta title: {current_post.get('rank_math_title', '')}
Meta description: {current_post.get('rank_math_description', '')}
Focus keyword: {current_post.get('rank_math_focus_keyword', '')}
Tags: {tags_str}

CONTENIDO ACTUAL:
{current_post.get('content', '')}

Responde únicamente con el JSON corregido."""

    print(f"[Writer] Editando post con instrucción: {instruction}")

    response = _llamar(
        client,
        model=CLAUDE_MODEL,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}]
    )

    # Ver el comentario largo en generate_blog(): si la respuesta se corto por
    # limite de tokens, el JSON "content" queda a medias y repair_json lo
    # cierra en silencio sin que nadie se entere. Abortar antes de parsear.
    if response.stop_reason == "max_tokens":
        raise RuntimeError(
            "[Writer] La respuesta de Claude se cortó por límite de tokens "
            f"(max_tokens={MAX_TOKENS}) editando el post. NO se publica contenido truncado."
        )
    _revisar_negativa(response, "editando el post")

    full_text = _texto(response.content)

    try:
        blog_data = _parse_json(full_text)
        if blog_data.get("content"):
            blog_data["content"] = rebuild_faq_jsonld(
                blog_data["content"], include_script=_faq_script_en_content(site))
        print(f"[Writer] Blog editado: {blog_data.get('title', 'Sin título')}")
        return blog_data
    except Exception as e:
        print(f"[Writer] Error parseando JSON: {e}")
        print(f"[Writer] Respuesta cruda: {full_text[:500]}")
        raise


_ENLACE_EXTERNO = re.compile(r'<a\s[^>]*href="(https?://[^"]+)"[^>]*>.*?</a>', re.I | re.S)


def _conservar_enlaces_externos(original: str, mejorado: str, site_url: str) -> str:
    """improve_blog no tiene web_search y a veces descarta los enlaces externos que
    el redactor SI verifico; sin ellos G09d bloquea el post (cmlc, oct-2026: 0 de 0
    en dos intentos seguidos). Lo que se perdio se vuelve a poner antes de la FAQ."""
    host = re.sub(r"^https?://(www\.)?", "", site_url or "").split("/")[0].lower()
    ya = {m.group(1) for m in _ENLACE_EXTERNO.finditer(mejorado)}
    perdidos, vistos = [], set()
    for m in _ENLACE_EXTERNO.finditer(original):
        url = m.group(1)
        if url in ya or url in vistos:
            continue
        vistos.add(url)
        perdidos.append(m.group(0))
    if not perdidos:
        return mejorado
    bloque = "<p>Más información: " + ", ".join(perdidos) + ".</p>\n"
    faq = re.search(r"<h2[^>]*>\s*(Preguntas frecuentes|Frequently Asked)", mejorado, re.I)
    if faq:
        return mejorado[:faq.start()] + bloque + mejorado[faq.start():]
    return mejorado + "\n" + bloque


def improve_blog(site_key: str, blog_data: dict, fallos: str, score_actual: int = None) -> dict | None:
    """Itera un artículo que se quedó corto de puntuación (compuerta 1).

    Solo se llama cuando Rank Math devolvió entre 70 y 80: ahí el problema es de
    retoque y vale la pena reintentar (máximo 3 veces). Por debajo de 70 el
    problema es de fondo y el post se queda en borrador.
    """
    site = SITES[site_key]
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    language = site.get("language", "es")

    if language == "en":
        system_prompt = f"""You are an SEO editor for {site['niche']}.
Improve the article so it scores higher in Rank Math, WITHOUT padding it and WITHOUT
changing the topic. Fix exactly the failing checks listed by the editor.

HARD RULES:
- Do NOT put an <h1> in the content. The template renders the H1 from the post title.
- Every <li> must sit inside a <ul> or <ol>.
- Keep at least 3 internal links and 2 external links already present — do not invent new URLs.
- Do not add inline style attributes and do not write any <script>/JSON-LD.
- Keep the FAQ section (<h2>Frequently Asked Questions</h2> + 4 <h3>/<p> pairs).

RESPONSE FORMAT — valid JSON, metadata first and "content" LAST:
{{
  "title": "...", "slug": "...", "rank_math_title": "max 60 chars",
  "rank_math_description": "150-160 chars", "rank_math_focus_keyword": "one keyword",
  "tags": ["..."], "category": "...", "excerpt": "...", "content": "full HTML (LAST)"
}}
No text outside the JSON."""
    else:
        system_prompt = f"""Eres un editor SEO especializado en {site['niche']}.
Mejora el artículo para que puntúe más alto en Rank Math, SIN rellenar y SIN cambiar
el tema. Corrige exactamente los checks que el editor marca como fallidos.

REGLAS DURAS:
- NO pongas ningún <h1> en el content. La plantilla genera el H1 desde el título.
- Todo <li> debe ir dentro de un <ul> o <ol>.
- Conserva los 3 enlaces internos y 2 externos que ya trae — no inventes URLs nuevas.
- Sin atributos style en línea y sin escribir ningún <script>/JSON-LD.
- Conserva la FAQ (<h2>Preguntas frecuentes</h2> + 4 pares <h3>/<p>).

FORMATO DE RESPUESTA — JSON válido, metadata primero y "content" AL FINAL:
{{
  "title": "...", "slug": "...", "rank_math_title": "máx 60 caracteres",
  "rank_math_description": "150-160 caracteres", "rank_math_focus_keyword": "una keyword",
  "tags": ["..."], "category": "...", "excerpt": "...", "content": "HTML completo (AL FINAL)"
}}
No agregues texto fuera del JSON."""

    user_message = f"""Rank Math le dio {score_actual}/100 a este artículo y necesita al menos 81.

CHECKS QUE ESTÁN FALLANDO (los de más peso primero):
{fallos}

ARTÍCULO ACTUAL:
Título: {blog_data.get('title', '')}
Meta title: {blog_data.get('rank_math_title', '')}
Meta description: {blog_data.get('rank_math_description', '')}
Focus keyword: {blog_data.get('rank_math_focus_keyword', '')}
Slug: {blog_data.get('slug', '')}

CONTENIDO:
{blog_data.get('content', '')}

Responde solo con el JSON corregido."""

    print(f"[Writer] Iterando el artículo (Rank Math dio {score_actual})")
    try:
        response = _llamar(
            client,
            model=CLAUDE_MODEL,
            max_tokens=MAX_TOKENS,
            system=system_prompt,
            messages=[{"role": "user", "content": user_message}],
        )
        # Ver el comentario largo en generate_blog(): respuesta cortada por
        # limite de tokens = "content" a medias que repair_json cierra en
        # silencio. Tratarlo como fallo de la iteracion (ya cae en el except
        # de abajo, que devuelve None y el caller conserva la version buena).
        if response.stop_reason == "max_tokens":
            raise RuntimeError(f"la respuesta se cortó por límite de tokens (max_tokens={MAX_TOKENS})")
        _revisar_negativa(response, "iterando el artículo")
        full_text = _texto(response.content)
        mejor = _parse_json(full_text)
        if mejor.get("content"):
            mejor["content"] = _conservar_enlaces_externos(
                blog_data.get("content", ""), mejor["content"], site.get("wp_url") or "")
            mejor["content"] = rebuild_faq_jsonld(
                mejor["content"], include_script=_faq_script_en_content(site))
        return mejor
    except Exception as e:
        print(f"[Writer] No se pudo iterar el artículo: {e}")
        return None


def generate_blog(site_key: str, topic: str) -> dict:
    """
    Usa Claude con web_search para investigar y escribir el blog completo.
    Retorna diccionario con título, contenido, SEO metadata, etc.
    """
    site = SITES[site_key]
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    language = site.get("language", "es")

    system_prompt = get_system_prompt(site["niche"], site["post_length"], site.get("prompt_profile"), language)

    if language == "en":
        user_message = f"""Write a complete, SEO-optimized blog article about: "{topic}"

Research with web_search to include current information, recent studies and accurate data.
The article should be useful for people interested in {site['niche']}.
Respond only with the requested JSON."""
    else:
        user_message = f"""Escribe un artículo de blog completo y optimizado para SEO sobre: "{topic}"

Investiga con web_search para incluir información actualizada, estudios recientes y datos precisos.
El artículo debe ser útil para personas interesadas en {site['niche']}.
Responde únicamente con el JSON solicitado."""

    print(f"[Writer] Generando blog sobre: {topic}")

    messages = [{"role": "user", "content": user_message}]

    response = _llamar(
        client,
        model=CLAUDE_MODEL,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        tools=[{"type": "web_search_20250305", "name": "web_search"}],
        messages=messages
    )

    # web_search es herramienta de SERVIDOR: la API hace las búsquedas sola y,
    # si el bucle de búsquedas se alarga, corta el turno con stop_reason
    # "pause_turn". Hay que reenviar el contenido tal cual para que siga. Antes
    # no se manejaba: se parseaba el texto a medias y repair_json lo "cerraba"
    # (raditech 9-nov: 356 palabras, 1 <h2>, 0 enlaces internos).
    continuaciones = 0
    while response.stop_reason in ("tool_use", "pause_turn"):
        continuaciones += 1
        if continuaciones > 6:
            raise RuntimeError(
                f"[Writer] Demasiadas continuaciones ({response.stop_reason}) "
                f"generando '{topic}'. NO se publica contenido incompleto.")
        print(f"[Writer] Continuando turno ({response.stop_reason}, {continuaciones})")
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "tool_use":
            tool_results = [{
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": "Search completed"
            } for block in response.content if block.type == "tool_use"]
            messages.append({"role": "user", "content": tool_results})

        response = _llamar(
            client,
            model=CLAUDE_MODEL,
            max_tokens=MAX_TOKENS,
            system=system_prompt,
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
            messages=messages
        )

    # La respuesta se corto (limite de tokens u otra causa): "content" va AL
    # FINAL del JSON justamente para que esto se pueda detectar, pero nadie
    # lo revisaba. json.loads fallaba (string sin cerrar), y el fallback
    # repair_json "arreglaba" el JSON cerrando el string a medio texto SIN
    # saberlo — deja el HTML cortado a mitad de una oracion, sin cerrar
    # </li></ul>, sin FAQ, sin conclusion, y el post se publicaba igual. Asi
    # salio el post #31 de cmlc el 2026-07-14 (rayos X a domicilio, cortado
    # en medio de un <li>). Con esto se aborta ANTES de intentar parsear.
    if response.stop_reason == "max_tokens":
        raise RuntimeError(
            f"[Writer] La respuesta de Claude se cortó por límite de tokens "
            f"(max_tokens={MAX_TOKENS}) generando '{topic}'. NO se publica contenido truncado."
        )
    _revisar_negativa(response, f"generando '{topic}'")
    if response.stop_reason != "end_turn":
        raise RuntimeError(
            f"[Writer] La respuesta terminó con stop_reason={response.stop_reason!r} "
            f"generando '{topic}'. NO se publica contenido incompleto.")

    # Tras un pause_turn el texto queda repartido en varios mensajes del asistente:
    # se junta todo lo que el modelo escribió en este turno, no solo la última parte.
    bloques = []
    for m in messages[1:]:
        if m["role"] == "assistant":
            bloques.extend(m["content"])
    bloques.extend(response.content)
    full_text = _texto(bloques)

    try:
        blog_data = _parse_json(full_text)
        if blog_data.get("content"):
            blog_data["content"] = rebuild_faq_jsonld(
                blog_data["content"], include_script=_faq_script_en_content(site))
        print(f"[Writer] Blog generado: {blog_data.get('title', 'Sin título')}")
        return blog_data
    except Exception as e:
        print(f"[Writer] Error parseando JSON: {e}")
        print(f"[Writer] Respuesta cruda: {full_text[:500]}")
        raise
