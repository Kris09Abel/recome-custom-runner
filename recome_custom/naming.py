"""Reconoce a que episodio pertenece cada video por el nombre del archivo.

Subir quince episodios a mano, uno por uno, es donde se cuelan los errores: el
E07 acaba en el E08 y nadie se entera hasta que un usuario lo reporta. Esto lee
el nombre, saca el numero de episodio y avisa de lo que no cuadra antes de
gastar una hora de VM.

Formato aceptado (lo que la app le muestra al usuario):

    <algo> - E07 <algo>.mp4
    <algo> E07.mp4
    <algo> - 07.mp4
    <algo> - Episodio 7.mkv

El numero puede venir como E07, e7, EP07, Ep. 7, #7 o "Episodio 7". Lo que va
antes se ignora: el anime ya lo eligio el usuario en la app, no hace falta que el
nombre lo repita. Lo que importa es el numero, y que no haya dos videos con el
mismo.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

# Formatos de video que ffmpeg acepta sin dramas.
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".m4v", ".webm", ".ts", ".flv", ".wmv"}

# E07, e7, EP07, Ep. 7, Episodio 7, #7, T07
_EPISODE = re.compile(
    r"(?:^|[\s._\-\[(])(?:episodio|episod|ep|e|cap|capitulo|t|#)\s*[.\-_]?\s*(\d{1,4})(?=$|[\s._\-\])v])",
    re.IGNORECASE,
)

# Un numero suelto al final: "Naruto 07.mp4". Solo se usa si no hubo otra pista.
_LOOSE_NUMBER = re.compile(r"(?:^|[\s._\-])(\d{1,4})(?=$|[\s._\-])")


@dataclass
class ParsedName:
    path: str
    episode: int
    how: str  # como se saco el numero, para poder explicarlo en la app

    @property
    def filename(self) -> str:
        return os.path.basename(self.path)


@dataclass
class ParseResult:
    parsed: list[ParsedName]
    ignored: list[tuple[str, str]]  # (archivo, motivo)
    duplicates: list[tuple[int, list[str]]]

    @property
    def ok(self) -> bool:
        return bool(self.parsed) and not self.duplicates and not self.ignored


def parse_episode(filename: str) -> tuple[int, str] | None:
    """Numero de episodio del nombre, o None si no se puede deducir."""
    stem = os.path.splitext(os.path.basename(filename))[0]

    match = _EPISODE.search(stem)
    if match:
        return int(match.group(1)), "prefijo de episodio"

    # Sin prefijo: se acepta un numero suelto, pero solo si es el ultimo que
    # aparece. "Naruto 07 1080p" daria 1080 mal, y por eso se descartan los que
    # parecen resoluciones.
    candidates = [
        int(m.group(1))
        for m in _LOOSE_NUMBER.finditer(stem)
        if int(m.group(1)) not in {480, 720, 1080, 1440, 2160, 264, 265, 2640}
    ]
    if candidates:
        return candidates[-1], "numero suelto"

    return None


def parse_many(paths: list[str]) -> ParseResult:
    """Lee una lista de archivos y dice que episodio es cada uno."""
    parsed: list[ParsedName] = []
    ignored: list[tuple[str, str]] = []
    by_episode: dict[int, list[str]] = {}

    for path in paths:
        name = os.path.basename(path)
        extension = os.path.splitext(name)[1].lower()
        if extension not in VIDEO_EXTENSIONS:
            ignored.append((name, f"no es un video ({extension or 'sin extension'})"))
            continue

        found = parse_episode(name)
        if found is None:
            ignored.append((name, "no se encontro el numero de episodio"))
            continue

        episode, how = found
        if episode <= 0:
            ignored.append((name, "el episodio no puede ser 0"))
            continue

        parsed.append(ParsedName(path=path, episode=episode, how=how))
        by_episode.setdefault(episode, []).append(name)

    duplicates = [
        (episode, names) for episode, names in sorted(by_episode.items()) if len(names) > 1
    ]
    parsed.sort(key=lambda item: item.episode)
    return ParseResult(parsed=parsed, ignored=ignored, duplicates=duplicates)


def describe_rules() -> str:
    """El texto que la app le muestra al usuario."""
    return (
        "Pon el numero de episodio en el nombre del archivo. Vale cualquiera de estos:\n"
        "  Naruto - E07.mp4\n"
        "  Naruto E07 1080p.mkv\n"
        "  Naruto - Episodio 7.mp4\n"
        "  Naruto - 07.mp4\n"
        "\n"
        "Lo que va antes del numero se ignora: el anime lo eliges tu en la app.\n"
        "Puedes subir varios a la vez y se ordenan solos por episodio."
    )
