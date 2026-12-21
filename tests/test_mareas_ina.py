"""Mareas del INA en texto: lectura de la tabla del grafico (mareas_ina.py), tendencia
(estado_marea.py) y frescura (mareas_frescura.py)."""
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

import numpy as np
from PIL import Image

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

import mareas_ina as m
import estado_marea
import mareas_frescura

FIXTURES = os.path.join(RAIZ, "tests", "fixtures", "ina")
LIENZO = (1600, 1200)


def fixture(nombre, corrimiento=(0, 0)):
    """(gris del grafico entero, filas esperadas): el recorte de la tabla real pegado
    en un lienzo blanco del tamaño del grafico, donde estaba (mas un corrimiento)."""
    with open(os.path.join(FIXTURES, nombre + ".json"), encoding="utf-8") as f:
        datos = json.load(f)
    lienzo = Image.new("L", LIENZO, 255)
    ox, oy = datos["origen"]
    lienzo.paste(Image.open(os.path.join(FIXTURES, nombre + ".png")).convert("L"),
                 (ox + corrimiento[0], oy + corrimiento[1]))
    esperadas = [(d, h, n) for d, h, n in datos["filas"]]
    return np.array(lienzo), esperadas


class LecturaDeLaTabla(unittest.TestCase):
    def test_lee_las_dos_tablas_reales(self):
        # Una tiene 13 filas y la otra 15: la grilla se detecta, no esta fija.
        for nombre in ("tabla_a", "tabla_b"):
            gris, esperadas = fixture(nombre)
            self.assertEqual(m.leer_tabla(gris), esperadas, nombre)

    def test_no_depende_de_donde_este_la_tabla(self):
        gris, esperadas = fixture("tabla_a", corrimiento=(9, -14))
        self.assertEqual(m.leer_tabla(gris), esperadas)

    def test_si_un_caracter_no_se_reconoce_no_devuelve_nada(self):
        # Mejor "no tengo el dato" que un nivel mal leido: la gente cruza el rio con esto.
        gris, _ = fixture("tabla_a")
        # Una mancha sobre un digito de la columna Nivel de la fila 3.
        gris[697:709, 1255:1262] = 0
        with self.assertRaises(m.ErrorLecturaINA):
            m.leer_tabla(gris)

    def test_imagen_sin_tabla(self):
        with self.assertRaises(m.ErrorLecturaINA):
            m.leer_tabla(np.full((1200, 1600), 255, dtype=np.uint8))

    def test_el_guion_es_un_menos(self):
        # Una raya corta de 5x2 px: nivel negativo (bajante fuerte). No esta en las
        # plantillas porque nunca aparecio en las tablas de las que salieron.
        raya = {"matriz": np.zeros((m.LIENZO_ALTO, m.LIENZO_ANCHO)), "ancho": 5, "alto": 2}
        self.assertEqual(m._reconocer(raya, m._plantillas())[0], "-")
        punto = {"matriz": np.zeros((m.LIENZO_ALTO, m.LIENZO_ANCHO)), "ancho": 3, "alto": 3}
        self.assertNotEqual(m._reconocer(punto, m._plantillas())[0], "-")


class Fechas(unittest.TestCase):
    def test_mes_mas_cercano_a_la_referencia(self):
        self.assertEqual(m.resolver_fecha(21, 18, datetime(2026, 12, 21, 12, 50)),
                         datetime(2026, 12, 21, 18))
        # Cambio de mes y de año: la tabla no los trae.
        self.assertEqual(m.resolver_fecha(1, 6, datetime(2026, 12, 31, 22)), datetime(2027, 1, 1, 6))
        self.assertEqual(m.resolver_fecha(28, 18, datetime(2026, 3, 1, 8)), datetime(2026, 2, 28, 18))

    def test_dia_imposible(self):
        with self.assertRaises(m.ErrorLecturaINA):
            m.resolver_fecha(45, 0, datetime(2026, 12, 21))

    def test_fechar_exige_pasos_parejos_y_niveles_razonables(self):
        ref = datetime(2026, 12, 21, 12)
        ok = [(21, 18, 1.0), (22, 0, 1.1), (22, 6, 1.2), (22, 12, 1.3)]
        self.assertEqual(len(m.fechar(ok, ref)), 4)
        with self.assertRaises(m.ErrorLecturaINA):      # salta 12 horas
            m.fechar([(21, 18, 1.0), (22, 0, 1.1), (22, 12, 1.2), (22, 18, 1.3)], ref)
        with self.assertRaises(m.ErrorLecturaINA):      # no avanza
            m.fechar([(21, 18, 1.0), (21, 12, 1.1), (21, 6, 1.2), (21, 0, 1.3)], ref)
        with self.assertRaises(m.ErrorLecturaINA):      # 14 m en San Fernando: mal leido
            m.fechar([(21, 18, 1.0), (22, 0, 14.0), (22, 6, 1.2), (22, 12, 1.3)], ref)


def datos_falsos(ref, niveles, paso=6):
    """Reemplaza mareas_ina.datos() por una tabla de prueba que arranca 'ref'."""
    filas = [(ref + timedelta(hours=paso * i), n) for i, n in enumerate(niveles)]
    return {"png_mtime": 0, "descargado": ref, "filas": filas}


class ConDatosFalsos(unittest.TestCase):
    def setUp(self):
        self._datos = m.datos
        self._ultima_fila = mareas_frescura.ultima_fila
        self._ultima_fila_estado = estado_marea.mareas_ina
        self.ref = datetime(2026, 12, 21, 12, 50)

    def poner(self, niveles, primera=datetime(2026, 12, 21, 18)):
        d = datos_falsos(primera, niveles)
        m.datos = lambda: d
        mareas_frescura.ultima_fila = lambda: d["filas"][-1][0]

    def tearDown(self):
        m.datos = self._datos
        mareas_frescura.ultima_fila = self._ultima_fila


class Texto(ConDatosFalsos):
    def test_texto_con_referencia_baja_normal_alta(self):
        self.poner([1.44, 0.8, 2.6, 3.2, 0.3])
        t = m.texto(self.ref)
        self.assertIn("1,44 m\n", t + "\n")          # normal: sin aclaracion, alcanza el verde
        self.assertNotIn("agua normal", t)
        self.assertIn("0,8 m · agua baja", t)
        self.assertIn("2,6 m · agua alta", t)
        self.assertIn("3,2 m · agua muy alta", t)
        self.assertIn("0,3 m · agua muy baja", t)

    def test_es_solo_la_lista_por_dia(self):
        self.poner([1.44, 1.03, 1.8, 1.03, 1.29])
        self.assertEqual(m.texto(self.ref), "\n".join([
            "📅 Lun 21/12",
            "🟢 18 hs · 1,44 m",
            "📅 Mar 22/12",
            "🟢 00 hs · 1,03 m",
            "🟢 06 hs · 1,8 m",
            "🟢 12 hs · 1,03 m",
            "🟢 18 hs · 1,29 m"]))

    def test_formatos(self):
        self.poner([1.44, 1.0, 1.2])
        self.assertIn("<b>1,44</b>", m.texto(self.ref, html=True))
        self.assertIn("**1,44**", m.texto(self.ref, markdown=True))
        plano = m.texto(self.ref)
        self.assertNotIn("<b>", plano)
        self.assertNotIn("**", plano)

    def test_no_muestra_lo_que_ya_paso(self):
        self.poner([1.0, 1.1, 1.2, 1.3, 1.4], primera=datetime(2026, 12, 20, 18))
        # Son las 12:50: quedan las de las 12 (una hora de gracia) y las 18 de hoy.
        filas = m.filas(self.ref)
        self.assertTrue(all(c >= self.ref - timedelta(hours=1) for c, _ in filas))
        self.assertEqual([c.hour for c, _ in filas], [12, 18])

    def test_sin_datos_no_inventa(self):
        m.datos = lambda: None
        self.assertEqual(m.texto(self.ref), "")
        self.assertIn("no lo inventes", m.contexto_llm(self.ref))

    def test_contexto_para_el_llm_trae_toda_la_tabla(self):
        self.poner([1.44, 1.03, 1.8])
        c = m.contexto_llm(self.ref)
        self.assertIn("1,44 m (agua normal)", c)
        self.assertIn("1,8 m (agua normal)", c)
        self.assertIn("lun 21/12 18:00", c)
        self.assertIn("No inventes", c)
        self.assertIn("Tendencia", c)


class Tendencia(ConDatosFalsos):
    def test_con_un_punto_pasado_y_uno_futuro_es_ahora(self):
        self.poner([1.0, 1.8, 1.2], primera=datetime(2026, 12, 21, 6))     # 6, 12, 18 hs
        t = m.tendencia(self.ref)                                          # 12:50
        self.assertEqual(t["direccion"], "bajando")      # de 1,8 (12 hs) a 1,2 (18 hs)
        self.assertTrue(t["es_ahora"])
        self.assertEqual(estado_marea.tendencia(self.ref), "bajando")

    def test_con_solo_futuros_compara_los_dos_primeros(self):
        self.poner([1.0, 1.8, 1.2])                                        # 18, 00, 06
        t = m.tendencia(self.ref)
        self.assertEqual(t["direccion"], "subiendo")
        self.assertFalse(t["es_ahora"])
        self.assertIn("A partir de las 18 hs", estado_marea.resumen(self.ref))

    def test_estable(self):
        self.poner([1.0, 1.02, 1.2])
        self.assertEqual(m.tendencia(self.ref)["direccion"], "estable")

    def test_sin_puntos_suficientes(self):
        self.poner([1.0])
        self.assertIsNone(m.tendencia(self.ref))
        self.assertEqual(estado_marea.resumen(self.ref), "")

    def test_resumen_con_la_banda(self):
        self.poner([0.8, 0.3, 0.5, 1.1])
        r = estado_marea.resumen(self.ref)
        self.assertIn("0,3 m, agua muy baja", r)
        self.assertIn("INA", r)

    def test_tabla_vencida_no_afirma_nada(self):
        # Todo el pronostico ya paso: nada de tendencias, que el LLM avise.
        self.poner([1.0, 1.8, 1.2], primera=datetime(2026, 12, 10))
        self.assertEqual(estado_marea.resumen(self.ref), "")


class Frescura(ConDatosFalsos):
    def test_vencida_cuando_ya_paso_la_ultima_fila(self):
        ahora = datetime(2026, 12, 21, 12, 50)
        self.poner([1.0, 1.1, 1.2], primera=datetime(2026, 12, 21, 18))   # hasta las 06 del 22
        orig = mareas_frescura.ahora
        try:
            mareas_frescura.ahora = lambda: ahora
            self.assertFalse(mareas_frescura.tabla_vencida())
            self.assertEqual(mareas_frescura.aviso_tabla_vieja(), "")
            mareas_frescura.ahora = lambda: datetime(2026, 12, 22, 9)
            self.assertTrue(mareas_frescura.tabla_vencida())
            self.assertIn("desactualizado", mareas_frescura.aviso_tabla_vieja())
            self.assertIn("ATENCION", mareas_frescura.instruccion_para_llm())
        finally:
            mareas_frescura.ahora = orig

    def test_sin_tabla_no_es_vencida(self):
        mareas_frescura.ultima_fila = lambda: None
        self.assertFalse(mareas_frescura.tabla_vencida())
        self.assertIsNone(mareas_frescura.dias_de_atraso_tabla())


class DatosDesdeElArchivo(unittest.TestCase):
    """datos(): lee marea.png solo si es nueva y se queda con la ultima lectura buena."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.png = os.path.join(self.tmp, "marea.png")
        self.jsn = os.path.join(self.tmp, "mareas_ina.json")
        self._orig = (m.PNG_PATH, m.JSON_PATH, dict(m._memoria))
        m.PNG_PATH, m.JSON_PATH = self.png, self.jsn
        m._memoria.clear()

    def tearDown(self):
        m.PNG_PATH, m.JSON_PATH = self._orig[0], self._orig[1]
        m._memoria.clear()
        m._memoria.update(self._orig[2])

    def grafico(self, ref_ts):
        gris, _ = fixture("tabla_a")
        Image.fromarray(gris).save(self.png)
        os.utime(self.png, (ref_ts, ref_ts))

    def test_lee_guarda_y_reusa(self):
        ts = datetime(2026, 12, 21, 12, 50).timestamp()
        self.grafico(ts)
        d = m.datos()
        self.assertEqual(len(d["filas"]), 13)
        self.assertEqual(d["filas"][0], (datetime(2026, 12, 21, 18), 1.44))
        self.assertTrue(os.path.exists(self.jsn))
        # Segunda vez: no vuelve a leer la imagen.
        original = m.leer_png
        m.leer_png = lambda *a, **k: self.fail("releyó una imagen que no cambió")
        try:
            self.assertEqual(m.datos()["filas"], d["filas"])
            m._memoria.clear()                      # y tampoco desde el json
            self.assertEqual(m.datos()["filas"], d["filas"])
        finally:
            m.leer_png = original

    def test_imagen_nueva_que_no_se_puede_leer_conserva_lo_bueno(self):
        self.grafico(datetime(2026, 12, 21, 12, 50).timestamp())
        bueno = m.datos()["filas"]
        # El INA cambia el formato: llega una imagen sin tabla, mas nueva.
        Image.new("L", LIENZO, 255).save(self.png)
        os.utime(self.png, (time.time(), time.time()))
        self.assertEqual(m.datos()["filas"], bueno)

    def test_sin_imagen_ni_json(self):
        self.assertIsNone(m.datos())


if __name__ == "__main__":
    unittest.main()
