"""Conversion de un episodio personalizado en la VM de GitHub Actions.

Entra un video que el usuario subio a un Release del repo (o a la rama, si es
pequeno), sale el episodio en varias calidades, subido a los hosts y publicado en
el panel.

El estado se escribe en `status/<job>.json` y se sube a la rama `status` en cada
paso: la app lo lee por la API de GitHub y muestra el progreso en vivo. Es la
misma idea que el reporte del pipeline de proveedores, pero por episodio y con
pasos intermedios, porque aqui el usuario esta esperando delante de la pantalla.

Uso:
    python main.py --job <id> --input <ruta> --canonical <id> --episode <n>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# El worker privado se clona en `code/`. Sin esto, `import recome` falla cuando
# el script se lanza desde otra carpeta, que es justo lo que hace el workflow.
_CODE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "code")
if os.path.isdir(_CODE) and _CODE not in sys.path:
    sys.path.insert(0, _CODE)

# --------------------------------------------------------------------- estado

STEPS = [
    ("recibido", "Video recibido"),
    ("analizado", "Video analizado"),
    ("codificando", "Codificando calidades"),
    ("subiendo", "Subiendo a los servidores"),
    ("publicando", "Publicando en el panel"),
    ("listo", "Publicado"),
]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Status:
    """Estado del trabajo, tal como lo lee la app.

    Se reescribe entero en cada paso: es un archivo pequeno y asi nunca queda a
    medias si el runner muere en mitad de una escritura.
    """

    job: str
    canonical_id: int
    episode: int
    title: str = ""
    language: str = ""
    step: str = "recibido"
    percent: int = 0
    message: str = ""
    ok: bool = False
    error: str = ""
    source_height: int = 0
    duration_seconds: float = 0.0
    subtitle: bool = False
    qualities: list[dict[str, Any]] = field(default_factory=list)
    servers: list[dict[str, Any]] = field(default_factory=list)
    panel_total: int = 0
    started_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    finished_at: str = ""

    def step_label(self) -> str:
        for key, label in STEPS:
            if key == self.step:
                return label
        return self.step

    def to_dict(self) -> dict[str, Any]:
        return {
            "job": self.job,
            "canonicalId": self.canonical_id,
            "episode": self.episode,
            "title": self.title,
            "language": self.language,
            "step": self.step,
            "stepLabel": self.step_label(),
            "percent": self.percent,
            "message": self.message,
            "ok": self.ok,
            "error": self.error,
            "sourceHeight": self.source_height,
            "durationSeconds": self.duration_seconds,
            "subtitle": self.subtitle,
            "qualities": self.qualities,
            "servers": self.servers,
            "panelTotal": self.panel_total,
            "startedAt": self.started_at,
            "updatedAt": self.updated_at,
            "finishedAt": self.finished_at,
        }


class StatusWriter:
    """Escribe el estado en disco y lo empuja a la rama `status` del repo de datos.

    El push es best-effort: si falla (red, permisos, carrera con otro job) el
    trabajo sigue. Perder una actualizacion de progreso no puede tumbar una
    conversion que ya lleva veinte minutos.
    """

    def __init__(self, status: Status, directory: str, push: bool,
                 repo_dir: str = "", data_repo: str = "") -> None:
        self.status = status
        self.directory = directory
        self.push = push
        # `repo_dir` es el clon del repo de datos; `directory` el subdirectorio
        # donde vive el JSON dentro de ese clon.
        self.repo_dir = repo_dir or directory
        self.data_repo = data_repo or os.environ.get("DATA_REPO", "")
        self.path = os.path.join(directory, f"{status.job}.json")
        os.makedirs(directory, exist_ok=True)

    def write(self, push: bool = True) -> None:
        self.status.updated_at = now()
        payload = json.dumps(self.status.to_dict(), ensure_ascii=False, indent=2)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp, self.path)
        if self.push and push:
            self._push()

    def _push(self) -> None:
        token = os.environ.get("DATA_TOKEN", "")
        repo = self.data_repo
        if not token or not repo:
            return
        url = f"https://x-access-token:{token}@github.com/{repo}.git"
        # `git add` quiere la ruta relativa al repo, no al directorio actual: el
        # JSON vive en `state/status/` y el clon esta en `state/`.
        relative = os.path.relpath(self.path, self.repo_dir).replace(os.sep, "/")
        try:
            run_git(["add", "--", relative], cwd=self.repo_dir)
            run_git(
                ["-c", "user.name=recome-custom", "-c", "user.email=actions@github.com",
                 "commit", "-m", f"estado {self.status.job}: {self.status.step}"],
                cwd=self.repo_dir,
                check=False,
            )
            run_git(["push", url, "HEAD:status"], cwd=self.repo_dir, check=False)
        except Exception as exc:  # el progreso no es critico
            print(f"[aviso] no se pudo empujar el estado: {exc}", flush=True)


def run_git(args: list[str], cwd: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=120
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()[:300]}")
    return result


# ------------------------------------------------------------------- ffmpeg

def binary(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"falta {name} en el runner")
    return found


def probe(path: str) -> dict[str, Any]:
    """Ancho, alto y duracion del video de entrada."""
    result = subprocess.run(
        [binary("ffprobe"), "-v", "error", "-print_format", "json",
         "-show_streams", "-show_format", path],
        capture_output=True, text=True, timeout=300,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe no pudo leer el video: {result.stderr.strip()[:300]}")

    data = json.loads(result.stdout or "{}")
    video = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"), None
    )
    if video is None:
        raise RuntimeError("el archivo no tiene pista de video")

    duration = float(data.get("format", {}).get("duration") or 0)
    if duration <= 0:
        duration = float(video.get("duration") or 0)

    return {
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "duration": duration,
        "codec": str(video.get("codec_name") or ""),
        "audio": any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
    }


def ladder_for(height: int) -> list[int]:
    """Alturas a generar segun la fuente. Nunca se escala hacia arriba."""
    standard = [1080, 720, 480, 360]
    return [h for h in standard if h <= height] or [height]


def escape_filter_path(path: str) -> str:
    """Escapa una ruta para usarla dentro de un filtro de ffmpeg.

    ffmpeg parsea el filtro dos veces: primero separa por comas y dos puntos, y
    luego interpreta las comillas. Una ruta con `:`, `'` o `\\` rompe el filtro
    entero si no se escapa, y en Windows las rutas llevan dos puntos siempre.
    """
    text = path.replace("\\", "/")
    for char in ("\\", ":", "'", ",", "[", "]"):
        text = text.replace(char, "\\" + char)
    return text


def subtitle_filter(subtitle: str, fonts_dir: str) -> str:
    """Filtro que quema un .ass sobre el video."""
    args = f"filename='{escape_filter_path(subtitle)}'"
    if fonts_dir and os.path.isdir(fonts_dir):
        args += f":fontsdir='{escape_filter_path(fonts_dir)}'"
    return f"subtitles={args}"


def encode_variant(source: str, output: str, height: int, duration: float,
                   progress, subtitle: str = "", fonts_dir: str = "") -> dict[str, Any]:
    """Codifica una altura. Devuelve lo que hay que reportar.

    Si se pasa `subtitle`, el .ass se quema sobre el video ya escalado: asi el
    texto se renderiza a la resolucion final y no se pixela al reducir.
    """
    started = time.time()
    chain = [f"scale=-2:{height}:flags=lanczos"]
    if subtitle:
        chain.append(subtitle_filter(subtitle, fonts_dir))

    cmd = [
        binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
        "-i", source,
        "-vf", ",".join(chain),
        "-c:v", "libx264", "-preset", "medium", "-crf", "21",
        "-profile:v", "high", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2",
        "-movflags", "+faststart",
        "-progress", "pipe:1", "-nostats",
        output,
    ]
    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    for line in process.stdout:
        line = line.strip()
        if line.startswith("out_time_ms=") and duration > 0:
            try:
                done = float(line.split("=", 1)[1]) / 1_000_000
            except ValueError:
                continue
            progress(min(1.0, done / duration))
    process.wait()
    if process.returncode != 0:
        error = (process.stderr.read() if process.stderr else "")[:400]
        raise RuntimeError(f"ffmpeg fallo en {height}p: {error}")

    size = os.path.getsize(output)
    return {
        "height": height,
        "label": f"{height}p",
        "bytes": size,
        "seconds": round(time.time() - started, 1),
    }


# ------------------------------------------------------------------ subida

def upload_all(files: list[dict[str, Any]], title: str, language: str,
               progress) -> list[dict[str, Any]]:
    """Sube cada calidad a cada host configurado, en paralelo.

    Reusa el mismo codigo del pipeline de proveedores (`recome.hosts`): los hosts
    son los mismos y ya sabe hablar con sus APIs.
    """
    from concurrent.futures import ThreadPoolExecutor

    from recome import hosts as hostmod
    from recome.config import load as load_config

    cfg = load_config(dry_run=True)
    if not cfg.hosts:
        raise RuntimeError("no hay hosts configurados (RECOME_HOSTS)")

    jobs = [(item, host) for item in files for host in cfg.hosts]
    done = {"n": 0}
    uploaded: list[dict[str, Any]] = []
    lock = __import__("threading").Lock()

    def work(item: dict[str, Any], host) -> None:
        name = f"{title} E{int(item.get('episode', 0)):02d} {item['label']}"
        try:
            result = hostmod.upload(host, item["path"], name, item["height"])
            with lock:
                uploaded.append({
                    "host": result.host_name,
                    "height": result.height,
                    "embedUrl": result.embed_url,
                    "code": result.code,
                })
        except Exception as exc:
            print(f"[aviso] {host.name} {item['label']}: {exc}", flush=True)
        finally:
            with lock:
                done["n"] += 1
                progress(done["n"] / max(1, len(jobs)))

    with ThreadPoolExecutor(max_workers=max(1, min(6, len(jobs)))) as pool:
        for item, host in jobs:
            pool.submit(work, item, host)

    return uploaded


def publish(canonical_id: int, episode: int, servers: list[dict[str, Any]],
            language: str) -> int:
    from recome import panel
    from recome.config import load as load_config

    cfg = load_config(dry_run=True)
    payload = [
        {"name": s["host"], "url": s["embedUrl"], "lang": language, "q": s["height"]}
        for s in servers
        if s.get("embedUrl")
    ]
    if not payload:
        raise RuntimeError("ningun host devolvio enlace embed")
    return panel.publish(cfg, canonical_id, episode, payload)


# --------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Episodio personalizado.")
    parser.add_argument("--job", required=True)
    parser.add_argument("--input", required=True)
    parser.add_argument("--canonical", type=int, required=True)
    parser.add_argument("--episode", type=int, required=True)
    parser.add_argument("--title", default="")
    parser.add_argument("--language", default="Subtitulado al Español")
    parser.add_argument("--status-dir", default="status")
    parser.add_argument("--status-repo", default="", help="clon del repo de datos")
    parser.add_argument("--work-dir", default="work")
    parser.add_argument("--subtitle", default="", help=".ass a quemar sobre el video")
    parser.add_argument("--fonts-dir", default="", help="carpeta con las fuentes del .ass")
    parser.add_argument("--no-push", action="store_true")
    args = parser.parse_args(argv)

    status = Status(
        job=args.job,
        canonical_id=args.canonical,
        episode=args.episode,
        title=args.title,
        language=args.language,
    )
    status.subtitle = bool(args.subtitle)
    writer = StatusWriter(
        status, args.status_dir, push=not args.no_push,
        repo_dir=args.status_repo or args.status_dir,
    )
    writer.write()

    try:
        if not os.path.isfile(args.input):
            raise RuntimeError(f"no llego el video: {args.input}")
        size_mb = os.path.getsize(args.input) / (1024 * 1024)
        status.message = f"{size_mb:.0f} MB recibidos"
        writer.write()

        # --- analisis
        info = probe(args.input)
        status.source_height = info["height"]
        status.duration_seconds = round(info["duration"], 1)
        status.step = "analizado"
        status.percent = 5
        status.message = (
            f"{info['width']}x{info['height']} · {info['duration'] / 60:.0f} min"
        )
        writer.write()

        # --- encode
        heights = ladder_for(info["height"])
        status.step = "codificando"
        status.percent = 10
        status.message = (
            f"{len(heights)} calidades: {', '.join(f'{h}p' for h in heights)}"
            + (" · con subtítulos quemados" if args.subtitle else "")
        )
        writer.write()

        work = os.path.join(args.work_dir, args.job)
        os.makedirs(work, exist_ok=True)
        files: list[dict[str, Any]] = []
        for index, height in enumerate(heights):
            output = os.path.join(work, f"{args.job}_{height}p.mp4")
            base = index / len(heights)

            def progress(fraction: float, base=base, height=height) -> None:
                # El encode ocupa del 10% al 70% del total.
                status.percent = int(10 + (base + fraction / len(heights)) * 60)
                status.message = f"codificando {height}p"
                writer.write(push=False)

            result = encode_variant(
                args.input, output, height, info["duration"], progress,
                subtitle=args.subtitle, fonts_dir=args.fonts_dir,
            )
            result["path"] = output
            result["episode"] = args.episode
            files.append(result)
            status.qualities = [
                {k: v for k, v in f.items() if k != "path"} for f in files
            ]
            writer.write()

        # --- subida
        status.step = "subiendo"
        status.percent = 70
        status.message = "subiendo a los servidores"
        writer.write()

        def up_progress(fraction: float) -> None:
            status.percent = int(70 + fraction * 25)
            writer.write(push=False)

        servers = upload_all(files, args.title or f"#{args.canonical}", args.language, up_progress)
        if not servers:
            raise RuntimeError("ningun servidor acepto el archivo")
        status.servers = servers
        status.percent = 95
        status.message = f"{len(servers)} archivo(s) en {len({s['host'] for s in servers})} host(s)"
        writer.write()

        # --- publicacion
        status.step = "publicando"
        status.message = "publicando en el panel"
        writer.write()

        total = publish(args.canonical, args.episode, servers, args.language)
        status.panel_total = total
        status.step = "listo"
        status.percent = 100
        status.ok = True
        status.message = f"publicado: {total} servidor(es) en el panel"
        status.finished_at = now()
        writer.write()
        return 0

    except Exception as exc:
        status.ok = False
        status.error = str(exc)[:600]
        status.message = status.error
        status.finished_at = now()
        writer.write()
        traceback.print_exc()
        return 1
    finally:
        shutil.rmtree(os.path.join(args.work_dir, args.job), ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
