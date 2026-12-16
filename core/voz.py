"""Helpers puros para la entrada y salida de voz de Arex."""
from __future__ import annotations

import io
import re
import wave
from importlib.metadata import PackageNotFoundError, version

from packaging.version import InvalidVersion, Version

MIN_STREAMLIT_AUDIO = Version("1.52.0")
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_AUDIO_SECONDS = 60
MIN_AUDIO_SECONDS = 0.25
MAX_TTS_CHARS = 1200


def streamlit_acepta_audio(installed_version: str | None = None) -> bool:
    """Indica si la versión instalada de Streamlit ofrece audio en chat_input."""
    if installed_version is None:
        try:
            installed_version = version("streamlit")
        except PackageNotFoundError:
            return False
    try:
        return Version(str(installed_version)) >= MIN_STREAMLIT_AUDIO
    except InvalidVersion:
        return False


def normalizar_entrada_chat(valor) -> tuple[str, object | None]:
    """Devuelve texto y audio de una entrada str o ChatInputValue.

    Cuando se reciben ambos, el texto escrito tiene prioridad y el audio se descarta.
    """
    if isinstance(valor, str):
        return valor.strip(), None
    texto = getattr(valor, "text", "") or ""
    audio = getattr(valor, "audio", None)
    texto = str(texto).strip()
    return texto, None if texto else audio


def validar_audio_wav(audio: bytes) -> float:
    """Valida tamaño y duración de un WAV y devuelve su duración en segundos."""
    if not isinstance(audio, bytes) or not audio:
        raise ValueError("No te escuché bien, ¿puedes repetirlo?")
    if len(audio) > MAX_AUDIO_BYTES:
        raise ValueError("El audio supera el tamaño máximo de 10 MB. Graba un mensaje más corto.")
    try:
        with wave.open(io.BytesIO(audio), "rb") as archivo:
            parametros = archivo.getparams()
            cuadros = parametros.nframes
            frecuencia = parametros.framerate
            if cuadros <= 0 or frecuencia <= 0:
                raise ValueError("No te escuché bien, ¿puedes repetirlo?")
            duracion = cuadros / frecuencia
            if duracion > MAX_AUDIO_SECONDS:
                raise ValueError("El audio supera el límite de 60 segundos. Graba un mensaje más corto.")
            if duracion < MIN_AUDIO_SECONDS:
                raise ValueError("No te escuché bien, ¿puedes repetirlo?")
            bytes_esperados = cuadros * parametros.nchannels * parametros.sampwidth
            if len(archivo.readframes(cuadros)) < bytes_esperados:
                raise ValueError("El audio WAV está incompleto. Vuelve a grabarlo o escribe tu pregunta.")
    except (wave.Error, EOFError) as exc:
        raise ValueError("El audio no tiene un formato WAV válido. Vuelve a grabarlo o escribe tu pregunta.") from exc
    return duracion


def limpiar_texto_tts(markdown: str, limite: int = MAX_TTS_CHARS) -> str:
    """Simplifica Markdown y símbolos para que la síntesis lea el contenido con naturalidad."""
    texto = str(markdown or "")
    texto = re.sub(r"```[^\n]*\n.*?```", " Hay código en pantalla. ", texto, flags=re.DOTALL)
    texto = re.sub(r"`([^`]+)`", r"\1", texto)

    lineas = texto.splitlines()
    limpias: list[str] = []
    indice = 0
    while indice < len(lineas):
        linea = lineas[indice]
        if "|" in linea and indice + 1 < len(lineas) and re.search(r"\|?\s*:?-{3,}", lineas[indice + 1]):
            limpias.append("Te muestro una tabla en pantalla.")
            indice += 2
            while indice < len(lineas) and "|" in lineas[indice]:
                indice += 1
            continue
        if re.match(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", linea):
            elemento = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", "", linea).strip()
            if elemento and not re.search(r"[.!?;:]$", elemento):
                elemento += "."
            limpias.append(elemento)
            indice += 1
            continue
        limpias.append(linea)
        indice += 1
    texto = "\n".join(limpias)

    texto = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", texto)
    texto = re.sub(r"https?://\S+|www\.\S+", "", texto, flags=re.IGNORECASE)
    texto = texto.replace("US$", " dólares estadounidenses ")
    texto = texto.replace("RD$", " pesos dominicanos ")
    texto = texto.replace("$", " dólares ")
    texto = texto.replace("€", " euros ")
    texto = re.sub(r"(?<=\d)\s*%", " por ciento", texto)
    texto = texto.replace("/", " por ")
    texto = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", texto)
    texto = re.sub(r"(?m)^\s*>\s?", "", texto)
    texto = re.sub(r"(?m)^\s*(?:[-*+]\s+|\d+[.)]\s+)", "", texto)
    texto = re.sub(r"[*_~]{1,3}", "", texto)
    texto = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    if len(texto) > max(1, limite):
        texto = texto[:max(1, limite)].rsplit(" ", 1)[0].rstrip(" ,;:") + ". Hay más texto en pantalla."
    return texto


def partir_en_frases(texto: str, max_chars: int = 200) -> list[str]:
    """Divide el texto en fragmentos breves para evitar cortes de la Web Speech API."""
    max_chars = max(1, int(max_chars))
    resultado: list[str] = []
    for frase in _separar_frases_completas(str(texto or "").strip()):
        palabras = frase.split()
        actual = ""
        for palabra in palabras:
            candidato = f"{actual} {palabra}".strip()
            if len(candidato) > max_chars and actual:
                resultado.append(actual)
                actual = palabra
            else:
                actual = candidato
        if actual:
            resultado.append(actual)
    return resultado


def _separar_frases_completas(texto: str) -> list[str]:
    abreviaturas = ("sr.", "sra.", "srta.", "dr.", "dra.", "etc.", "p.", "p. ej.", "núm.")
    frases: list[str] = []
    inicio = 0
    for indice, caracter in enumerate(texto):
        if caracter not in ".?!;:" or indice + 1 >= len(texto) or not texto[indice + 1].isspace():
            continue
        if caracter == ".":
            if (indice > 0 and texto[indice - 1].isdigit()
                    and indice + 1 < len(texto) and texto[indice + 1].isdigit()):
                continue
            if texto[inicio:indice + 1].casefold().endswith(abreviaturas):
                continue
            if indice > 0 and texto[indice - 1] == ".":
                continue
        fin = indice + 1
        frase = texto[inicio:fin].strip()
        if frase:
            frases.append(frase)
        while fin < len(texto) and texto[fin].isspace():
            fin += 1
        inicio = fin
    resto = texto[inicio:].strip()
    if resto:
        frases.append(resto)
    return frases


def _fin_frase_completa(texto: str) -> int:
    abreviaturas = ("sr.", "sra.", "srta.", "dr.", "dra.", "etc.", "p.", "p. ej.", "núm.")
    for indice, caracter in enumerate(texto):
        if caracter not in ".?!;:" or indice + 1 >= len(texto) or not texto[indice + 1].isspace():
            continue
        if caracter == ".":
            if indice > 0 and texto[indice - 1] == ".":
                continue
            if texto[:indice + 1].casefold().endswith(abreviaturas):
                continue
        return indice + 1
    return 0


class SegmentadorTTS:
    """Convierte fragmentos arbitrarios del chat en fragmentos naturales para TTS."""

    _SEPARADOR_TABLA = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")

    def __init__(
        self,
        max_chars: int = MAX_TTS_CHARS,
        max_frase: int = 200,
        min_palabras_stream: int = 12,
        min_palabras_coma: int = 6,
    ):
        self.max_chars = max(1, int(max_chars))
        self.max_frase = max(1, int(max_frase))
        self.min_palabras_stream = max(2, int(min_palabras_stream))
        self.min_palabras_coma = max(2, int(min_palabras_coma))
        self._linea = ""
        self._en_codigo = False
        self._fila_tabla_pendiente: str | None = None
        self._en_tabla = False
        self._detenido = False
        self._finalizado = False
        self._admitido = ""
        self._cantidad_contenido = 0

    def alimentar(self, fragmento: str) -> list[str]:
        """Agrega texto y entrega frases completas o fragmentos naturales disponibles."""
        if self._finalizado or self._detenido or not fragmento:
            return []
        self._linea += str(fragmento)
        emitidas: list[str] = []
        while "\n" in self._linea and not self._detenido:
            linea, self._linea = self._linea.split("\n", 1)
            emitidas.extend(self._procesar_linea(linea.rstrip("\r")))
        linea_actual = self._linea.lstrip()
        if (not self._detenido and self._linea and not self._en_codigo
                and not linea_actual.startswith("```") and "|" not in self._linea):
            fin = _fin_frase_completa(self._linea)
            if fin:
                frase = self._linea[:fin].strip()
                self._linea = self._linea[fin:].lstrip()
                emitidas.extend(self._aceptar_linea(frase, frase_completa=True))
            if self._linea:
                emitidas.extend(self._liberar_temprano())
        emitidas.extend(self._extraer_frases(False))
        return emitidas

    def finalizar(self) -> list[str]:
        """Vacía el texto restante y cierra bloques incompletos sin perder contenido."""
        if self._finalizado:
            return []
        self._finalizado = True
        emitidas: list[str] = []
        if not self._detenido and self._linea:
            emitidas.extend(self._procesar_linea(self._linea.rstrip("\r")))
            self._linea = ""
        if not self._detenido and self._fila_tabla_pendiente is not None:
            emitidas.extend(self._aceptar_linea(self._fila_tabla_pendiente))
            self._fila_tabla_pendiente = None
        if not self._detenido and self._en_codigo:
            self._en_codigo = False
            emitidas.extend(self._agregar_texto("Hay código en pantalla.", frase_completa=True))
        emitidas.extend(self._extraer_frases(True))
        return emitidas

    def _procesar_linea(self, linea: str) -> list[str]:
        if self._detenido:
            return []
        limpia = linea.strip()
        if self._en_codigo:
            if limpia.startswith("```"):
                self._en_codigo = False
                return self._agregar_texto("Hay código en pantalla.", frase_completa=True)
            return []
        if limpia.startswith("```"):
            self._en_codigo = True
            return []
        if self._fila_tabla_pendiente is not None:
            anterior = self._fila_tabla_pendiente
            self._fila_tabla_pendiente = None
            if self._SEPARADOR_TABLA.fullmatch(limpia):
                self._en_tabla = True
                return self._agregar_texto("Te muestro una tabla en pantalla.", frase_completa=True)
            emitidas = self._aceptar_linea(anterior)
            if self._detenido:
                return emitidas
            return emitidas + self._procesar_linea(linea)
        if self._en_tabla:
            if "|" in limpia:
                return []
            self._en_tabla = False
        if "|" in limpia:
            self._fila_tabla_pendiente = linea
            return []
        return self._aceptar_linea(linea)

    def _aceptar_linea(self, linea: str, frase_completa: bool = False) -> list[str]:
        limpia = limpiar_texto_tts(linea, limite=max(self.max_chars, len(linea) * 4 + 100))
        if not limpia:
            return []
        if not frase_completa:
            frase_completa = bool(re.search(r"[.!?;:]$", limpia))
        return self._agregar_texto(limpia, frase_completa=frase_completa)

    def _liberar_temprano(self) -> list[str]:
        texto = self._linea
        if self._en_codigo or self._estructura_markdown_abierta(texto):
            return []
        fin, coma = self._frontera_stream(texto)
        if not fin:
            return []
        original = texto[:fin].strip()
        self._linea = texto[fin:].lstrip()
        limpio = limpiar_texto_tts(original, limite=max(self.max_chars, len(original) * 4 + 100))
        if not limpio:
            return []
        return self._agregar_texto(limpio, frase_completa=coma, liberar=True)

    @staticmethod
    def _estructura_markdown_abierta(texto: str) -> bool:
        linea = texto.lstrip()
        if re.match(r"(?:```|#{1,6}\s|>\s|[-*+]\s|\d+[.)]\s)", linea):
            return True
        if "|" in texto or texto.count("`") % 2:
            return True
        if texto.count("**") % 2 or texto.count("__") % 2 or texto.count("~~") % 2:
            return True
        if texto.count("[") > texto.count("]") or re.search(r"\]\([^)]*$", texto):
            return True
        return False

    def _frontera_stream(self, texto: str) -> tuple[int, bool]:
        palabras = list(re.finditer(r"\S+", texto))
        if not palabras:
            return 0, False
        for coma in re.finditer(r",(?=\s)", texto):
            if (coma.start() > 0 and coma.end() < len(texto)
                    and texto[coma.start() - 1].isdigit() and texto[coma.end()].isdigit()):
                continue
            cuenta = sum(1 for palabra in palabras if palabra.start() < coma.start())
            if cuenta >= self.min_palabras_coma:
                return coma.end(), True
        if len(palabras) >= self.min_palabras_stream:
            palabra = palabras[self.min_palabras_stream - 1]
            if palabra.end() < len(texto) and texto[palabra.end()].isspace():
                return palabra.end(), False
            if len(palabras) == self.min_palabras_stream and texto.endswith(tuple(" \t\r\n")):
                return palabra.end(), False
        return 0, False

    def _agregar_texto(
        self, texto: str, frase_completa: bool = False, liberar: bool = False,
    ) -> list[str]:
        if self._detenido or not texto:
            return []
        separador = " " if self._cantidad_contenido else ""
        limite_contenido = max(0, self.max_chars - len("Hay más texto en pantalla.") - 1)
        disponible = limite_contenido - self._cantidad_contenido - len(separador)
        if len(texto) > disponible:
            contenido = texto[:max(0, disponible)]
            if len(contenido) < len(texto) and " " in contenido:
                contenido = contenido.rsplit(" ", 1)[0]
            contenido = contenido.rstrip(" ,;:")
            combinado = f"{separador}{contenido}" if contenido else ""
            self._admitido = f"{self._admitido}{combinado} Hay más texto en pantalla.".strip()
            self._cantidad_contenido += len(combinado)
            self._detenido = True
            return self._extraer_frases(True)
        self._admitido = f"{self._admitido}{separador}{texto}{' ' if frase_completa else ''}"
        self._cantidad_contenido += len(separador) + len(texto)
        if liberar:
            texto_listo = self._admitido.strip()
            self._admitido = ""
            return self._fragmentar(texto_listo)
        return self._extraer_frases(False)

    def _extraer_frases(self, final: bool) -> list[str]:
        emitidas: list[str] = []
        texto = self._admitido
        if final:
            emitidas.extend(self._fragmentar(texto))
            self._admitido = ""
            return emitidas
        while (fin := _fin_frase_completa(texto)):
            emitidas.extend(self._fragmentar(texto[:fin].strip()))
            texto = texto[fin:].lstrip()
        self._admitido = texto
        return emitidas

    def _fragmentar(self, texto: str) -> list[str]:
        return partir_en_frases(texto, max_chars=self.max_frase)