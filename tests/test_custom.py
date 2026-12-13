"""Tests del worker de episodios personalizados.

Se corren con `python -m unittest discover -s tests` desde la raiz del repo.
No tocan red ni ffmpeg: prueban la logica que decide que se publica y donde.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recome_custom import naming  # noqa: E402
import main as worker  # noqa: E402


class NamingTests(unittest.TestCase):
    def test_prefijo_de_episodio(self):
        self.assertEqual(naming.parse_episode("Naruto - E07.mp4")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto E07 1080p.mkv")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto e7.mkv")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto EP07.mp4")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto Ep. 7.mp4")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto - Episodio 7.mp4")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto #7.mp4")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto T07.mp4")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto - Cap 7.mp4")[0], 7)

    def test_numero_suelto(self):
        self.assertEqual(naming.parse_episode("Naruto - 07.mp4")[0], 7)
        self.assertEqual(naming.parse_episode("Naruto 07 1080p.mp4")[0], 7)

    def test_episodios_largos(self):
        self.assertEqual(naming.parse_episode("One Piece - E1223.mp4")[0], 1223)

    def test_sin_numero(self):
        self.assertIsNone(naming.parse_episode("sin numero.mp4"))
        self.assertIsNone(naming.parse_episode("Naruto.mp4"))

    def test_resolucion_no_es_episodio(self):
        # 1080 no puede leerse como episodio 1080.
        self.assertIsNone(naming.parse_episode("Naruto 1080p.mp4"))

    def test_lote_ordena_por_episodio(self):
        result = naming.parse_many([
            "Naruto - E03.mp4",
            "Naruto - E01.mp4",
            "Naruto - E02.mp4",
        ])
        self.assertTrue(result.ok)
        self.assertEqual([p.episode for p in result.parsed], [1, 2, 3])

    def test_lote_detecta_duplicados(self):
        result = naming.parse_many(["Naruto - E02.mp4", "Naruto - E02 (1).mp4"])
        self.assertFalse(result.ok)
        self.assertEqual(result.duplicates[0][0], 2)
        self.assertEqual(len(result.duplicates[0][1]), 2)

    def test_lote_ignora_lo_que_no_es_video(self):
        result = naming.parse_many(["Naruto - E01.mp4", "notas.txt"])
        self.assertEqual([p.episode for p in result.parsed], [1])
        self.assertEqual(result.ignored[0][0], "notas.txt")

    def test_lote_ignora_episodio_cero(self):
        result = naming.parse_many(["Naruto - E00.mp4"])
        self.assertEqual(result.parsed, [])
        self.assertIn("0", result.ignored[0][1])


class LadderTests(unittest.TestCase):
    def test_no_escala_hacia_arriba(self):
        self.assertEqual(worker.ladder_for(480), [480, 360])
        self.assertEqual(worker.ladder_for(360), [360])
        # Nunca aparece una altura mayor que la fuente.
        self.assertTrue(all(h <= 480 for h in worker.ladder_for(480)))

    def test_fuente_1080_da_cuatro(self):
        self.assertEqual(worker.ladder_for(1080), [1080, 720, 480, 360])

    def test_fuente_720_no_inventa_1080(self):
        self.assertEqual(worker.ladder_for(720), [720, 480, 360])

    def test_fuente_pequena_conserva_su_altura(self):
        self.assertEqual(worker.ladder_for(240), [240])


class StatusTests(unittest.TestCase):
    def test_el_estado_se_escribe_y_se_relee(self):
        with tempfile.TemporaryDirectory() as folder:
            status = worker.Status(job="206814-09-20261212120000", canonical_id=206814, episode=9)
            writer = worker.StatusWriter(status, folder, push=False)
            writer.write()

            path = os.path.join(folder, "206814-09-20261212120000.json")
            self.assertTrue(os.path.isfile(path))
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)

            self.assertEqual(data["canonicalId"], 206814)
            self.assertEqual(data["episode"], 9)
            self.assertEqual(data["step"], "recibido")
            self.assertEqual(data["stepLabel"], "Video recibido")
            self.assertFalse(data["ok"])

    def test_los_pasos_tienen_etiqueta(self):
        status = worker.Status(job="x", canonical_id=1, episode=1)
        for step, label in worker.STEPS:
            status.step = step
            self.assertEqual(status.step_label(), label)

    def test_el_error_queda_en_el_estado(self):
        with tempfile.TemporaryDirectory() as folder:
            status = worker.Status(job="j", canonical_id=1, episode=1)
            writer = worker.StatusWriter(status, folder, push=False)
            status.error = "ffmpeg fallo"
            writer.write()

            with open(os.path.join(folder, "j.json"), encoding="utf-8") as handle:
                data = json.load(handle)
            self.assertEqual(data["error"], "ffmpeg fallo")


class MainTests(unittest.TestCase):
    def test_sin_video_falla_con_mensaje_claro(self):
        with tempfile.TemporaryDirectory() as folder:
            code = worker.main([
                "--job", "j1",
                "--input", os.path.join(folder, "no-existe.mp4"),
                "--canonical", "1",
                "--episode", "1",
                "--status-dir", os.path.join(folder, "status"),
                "--work-dir", os.path.join(folder, "work"),
                "--no-push",
            ])
            self.assertEqual(code, 1)

            with open(os.path.join(folder, "status", "j1.json"), encoding="utf-8") as handle:
                data = json.load(handle)
            self.assertIn("no llego el video", data["error"])
            self.assertFalse(data["ok"])


if __name__ == "__main__":
    unittest.main()
