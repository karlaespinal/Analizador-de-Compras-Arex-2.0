"""Dos documentos públicos estáticos. Sin dependencia de sesión, base ni configuración."""
from functools import lru_cache
from pathlib import Path
import re
from string import Template

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(include_in_schema=False)
DIRECTORY = Path(__file__).resolve().parents[3] / "frontend" / "native" / "legal"
DOCUMENTS = {
    "privacidad": ("Política de privacidad", "Qué información usamos, para qué la necesitamos y cómo puedes controlarla.", "0.1"),
    "terminos": ("Condiciones del servicio", "Cómo utilizar AREX, gestionar tu cuenta y tomar decisiones con los resultados del análisis.", "0.1"),
}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex",
}


@lru_cache(maxsize=2)
def render_document(slug: str) -> str:
    title, summary, version = DOCUMENTS[slug]
    body = (DIRECTORY / f"{slug}.html").read_text(encoding="utf-8")
    # Los títulos son texto editorial de los archivos locales. No hay entradas de la petición.
    headings = re.findall(r'<section id="([a-z0-9-]+)">\s*<h2>([^<]+)</h2>', body)
    if not headings or len(headings) != body.count("<section ") or len({key for key, _ in headings}) != len(headings):
        raise ValueError("Revisa el índice del documento legal")
    links = "".join(f'<li><a href="#{key}">{label}</a></li>' for key, label in headings)
    other = "terminos" if slug == "privacidad" else "privacidad"
    template = Template((DIRECTORY / "pagina.html").read_text(encoding="utf-8"))
    return template.substitute(title=title, summary=summary, version=version, links=links, body=body,
                               other=other, other_title=DOCUMENTS[other][0])


@router.api_route("/privacidad", methods=["GET", "HEAD"])
def privacy_policy():
    return HTMLResponse(render_document("privacidad"), headers=HEADERS)


@router.api_route("/terminos", methods=["GET", "HEAD"])
def terms():
    return HTMLResponse(render_document("terminos"), headers=HEADERS)
