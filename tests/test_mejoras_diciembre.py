"""Mejoras de diciembre 2026, salidas del análisis de conversaciones de la semana
del 4 al 11/12: vencimiento silencioso, flujo web que no se traba, vuelta de
Interisleña, ampliar solo desde un muelle, registro más claro y contexto para las
preguntas de seguimiento al LLM.
"""
import asyncio
import os
import sys
import time
import types
import unittest
from datetime import datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, 'tests'))

from proximas_lanchas import (_recorridos_cercanos, pide_lanchas_cerca, proximas_lanchas,
                              proximas_lanchas_ampliando, resumen_para_registro,
                              texto_de_resultado, texto_vuelta_interislena)

# Cerca del Río Carapachay pero a más de 200 m de cualquier recorrido (ver test_punto_de_prueba)
TIERRA_ADENTRO = (-34.391, -58.5848)
MUSEO = (-34.3830, -58.5768)
OBELISCO = (-34.6037, -58.3816)
MARTES = datetime(2026, 12, 1, 15, 0)


class AmpliarSolo(unittest.TestCase):
    def test_punto_de_prueba(self):
        self.assertFalse(_recorridos_cercanos(*TIERRA_ADENTRO, 200))
        self.assertTrue(_recorridos_cercanos(*TIERRA_ADENTRO, 600))

    def test_amplia_si_no_hay_recorrido(self):
        r = proximas_lanchas_ampliando(*TIERRA_ADENTRO, radio_m=200, momento=MARTES)
        self.assertEqual(r['ampliado_desde'], 200)
        self.assertEqual(r['radio_m'], 600)
        texto = texto_de_resultado(r, muelle="Casa")
        self.assertIn("A menos de 200 m de tu muelle «Casa» no pasa ninguna lancha: busqué hasta 600 m", texto)

    def test_no_amplia_si_ya_hay(self):
        r = proximas_lanchas_ampliando(*MUSEO, radio_m=200, momento=MARTES)
        self.assertNotIn('ampliado_desde', r)
        self.assertEqual(r['radio_m'], 200)

    def test_no_pasa_de_1_km(self):
        r = proximas_lanchas_ampliando(*OBELISCO, radio_m=200, momento=MARTES)
        self.assertIsNone(r['rio'])
        self.assertEqual(r['radio_m'], 200)

    def test_resumen_separa_sin_recorrido_de_cero_pasadas(self):
        sin = proximas_lanchas(*OBELISCO, radio_m=200, momento=MARTES)
        self.assertEqual(resumen_para_registro(sin), "sin recorrido a 200 m")
        con = proximas_lanchas(*MUSEO, radio_m=200, momento=MARTES)
        self.assertRegex(resumen_para_registro(con), r"^radio 200 m · \d+ lanchas$")
        cero = dict(con, pasadas=[])
        self.assertIn("0 pasadas", resumen_para_registro(cero))
        amp = proximas_lanchas_ampliando(*TIERRA_ADENTRO, radio_m=200, momento=MARTES)
        self.assertIn("ampliado desde 200 m", resumen_para_registro(amp))


class CartelDelMuseo(unittest.TestCase):
    """En el muelle del Museo, Interisleña sale del cartel y no de la estimación."""

    def interislena(self, r):
        return [p for p in r['pasadas'] if p['linea'] == 'interislena']

    def test_vuelta_son_las_horas_del_cartel(self):
        from interislena_museo import A_TIGRE
        r = proximas_lanchas(*MUSEO, radio_m=200, sentido='vuelta', cantidad=30,
                             momento=datetime(2026, 12, 1, 5, 0), horizonte_horas=16)
        horas = [f"{p['hora'].hour}:{p['hora']:%M}" for p in self.interislena(r)]
        self.assertEqual(horas, A_TIGRE)
        self.assertFalse(any(p['estimada'] for p in self.interislena(r)))
        self.assertIn('cartel del muelle del Museo', r['avisos'][0])

    def test_ida_salida_mas_30(self):
        martes = datetime(2026, 12, 1, 18, 0)
        r = proximas_lanchas(*MUSEO, radio_m=200, sentido='ida', cantidad=30, momento=martes,
                             horizonte_horas=4)
        salidas = [f"{p['hora_terminal']:%H:%M}" for p in self.interislena(r)]
        self.assertEqual(salidas, ["17:30", "18:30", "19:00", "20:00", "21:00"])
        p = self.interislena(r)[0]
        self.assertEqual((p['hora'] - p['hora_terminal']).seconds // 60, 30)

    def test_fin_de_semana_y_feriado_siguen_con_la_estimacion(self):
        # El cartel dice "DÍAS DE SEMANA": el domingo la primera lancha a Tigre no es 5:50
        for momento in (datetime(2026, 12, 5, 4, 0), datetime(2026, 12, 6, 4, 0),
                        datetime(2026, 12, 8, 4, 0)):       # sábado, domingo, feriado 8/12
            r = proximas_lanchas(*MUSEO, radio_m=200, sentido='vuelta', cantidad=40, momento=momento,
                                 horizonte_horas=18)
            del_dia = [p for p in self.interislena(r) if p['hora'].day == momento.day]
            self.assertTrue(del_dia, momento)
            self.assertFalse(any(p.get('cartel_museo') for p in del_dia), momento)
        domingo = proximas_lanchas(*MUSEO, radio_m=200, sentido='vuelta', momento=datetime(2026, 12, 6, 4, 0))
        self.assertGreaterEqual(self.interislena(domingo)[0]['hora'].hour, 6)
        self.assertNotEqual(f"{self.interislena(domingo)[0]['hora']:%H:%M}", "05:50")

    def pasos_finde(self, momento):
        r = proximas_lanchas(*MUSEO, radio_m=200, sentido='vuelta', cantidad=80, momento=momento,
                             horizonte_horas=18)
        return {f"{p['hora_terminal']:%H:%M}": f"{p['hora']:%H:%M}" for p in self.interislena(r)
                if p['hora'].day == momento.day}, r

    def test_finde_calibrado_con_el_cartel(self):
        sabado, r = self.pasos_finde(datetime(2026, 12, 12, 4, 0))
        # Misma llegada que de lunes a viernes: el paso del cartel
        self.assertEqual(sabado['10:30'], '09:45')
        self.assertEqual(sabado['18:00'], '17:30')
        # Llegada que solo existe el fin de semana: menos lo que tarda según el cartel
        self.assertEqual(sabado['09:15'], '08:35')
        self.assertEqual(sabado['13:50'], '13:10')
        self.assertIn('corregidas con el cartel', r['avisos'][0])
        domingo, _ = self.pasos_finde(datetime(2026, 12, 13, 4, 0))
        self.assertEqual(min(domingo.values()), '06:50')       # no 5:50
        self.assertEqual(domingo['15:00'], '14:20')

    def test_una_lancha_por_llegada(self):
        # 11:15 del sábado: Paso del Toro y Arroyo Toro llegan juntos, salen una vez
        r = proximas_lanchas(*MUSEO, radio_m=200, sentido='vuelta', cantidad=80,
                             momento=datetime(2026, 12, 12, 4, 0), horizonte_horas=18)
        llegadas = [f"{p['hora_terminal']:%H:%M}" for p in self.interislena(r) if p['hora'].day == 12]
        self.assertEqual(llegadas.count('11:15'), 1)

    def test_cruz_colorada_no_vuelve_por_el_museo(self):
        sabado, _ = self.pasos_finde(datetime(2026, 12, 12, 4, 0))
        self.assertNotIn('07:00', sabado)           # solo Cruz Colorada llega a esa hora
        r = proximas_lanchas(*MUSEO, radio_m=200, sentido='vuelta', cantidad=80,
                             momento=datetime(2026, 12, 12, 4, 0), horizonte_horas=18)
        self.assertFalse(any('Cruz Colorada' in d for p in self.interislena(r) for d in p['destinos']))

    def test_lejos_del_museo_sigue_la_estimacion(self):
        lejos = (-34.3913, -58.5783)     # Río Sarmiento, más cerca de Tigre
        r = proximas_lanchas(*lejos, radio_m=600, momento=datetime(2026, 12, 1, 9, 0))
        self.assertFalse(any(p.get('cartel_museo') for p in r['pasadas']))

    def test_el_mapa_tiene_recorridos(self):
        r = proximas_lanchas(*MUSEO, radio_m=200, momento=datetime(2026, 12, 1, 9, 0))
        self.assertTrue(all(p['recorridos'] for p in self.interislena(r)))


class VueltaInterislena(unittest.TestCase):
    def test_texto_con_todos_los_recorridos(self):
        t = texto_vuelta_interislena()
        self.assertIn("LLEGADA", t)
        for destino in ("Paso del Toro", "Rama Negra", "Antequera", "Cruz Colorada",
                        "Felicaria", "Abra Vieja", "Fredes"):
            self.assertIn(destino, t)
        # El de las 10:30 sale de la isla a las 8:30 (nota del PDF)
        self.assertIn("10:30 (sale de la isla 8:30)", t)
        self.assertIn("verano", t)

    def test_html(self):
        self.assertIn("<b>Interisleña — Vuelta a Tigre ⛵</b>", texto_vuelta_interislena(html=True))


class PedidosEscritos(unittest.TestCase):
    def test_calcular_y_mi_muelle(self):
        for t in ("Calcular horario interisleña", "a qué hora pasa por mi muelle?",
                  "calculá el horario de la lancha"):
            self.assertTrue(pide_lanchas_cerca(t), t)
        for t in ("horario interislena", "lancha a rama negra", "el museo calcula"):
            self.assertFalse(pide_lanchas_cerca(t), t)


class Main2SinEstadoTimeout(unittest.TestCase):
    def test_no_hay_estado_timeout(self):
        # El estado TIMEOUT volvía a correr el último mensaje 10 minutos después y le
        # mandaba "La conversación expiró" a quien no estaba escribiendo.
        with open(os.path.join(RAIZ, 'main2.py'), encoding='utf-8') as f:
            codigo = f.read()
        self.assertNotIn("ConversationHandler.TIMEOUT:", codigo)
        self.assertIn("conversation_timeout=600", codigo)


try:
    from test_muelles_telegram import df, Mensaje, botones
except Exception:
    df = None


@unittest.skipIf(df is None, "python-telegram-bot no está instalado")
class Telegram(unittest.TestCase):
    def setUp(self):
        self.contexto = types.SimpleNamespace(user_data={})
        self.enviados = []

    def enviar(self, handler, texto):
        msg = Mensaje(texto)
        update = types.SimpleNamespace(message=msg, effective_user=types.SimpleNamespace(id=1),
                                       effective_chat=types.SimpleNamespace(id=1))
        self.contexto.tracked_reply = msg.reply_text

        async def send(chat_id, text, **kw):
            self.enviados.append((text, kw.get('reply_markup')))

        async def photo(chat_id, foto, **kw):
            self.enviados.append(('[foto]', kw.get('reply_markup')))
        self.contexto.tracked_send = send
        self.contexto.tracked_photo = photo
        asyncio.run(handler(update, self.contexto))
        return msg.respuestas + self.enviados

    def test_parsear_vuelta(self):
        self.assertEqual(df.parsear_colectiva("horario interisleña de vuelta"), "Interisleña vuelta")
        self.assertEqual(df.parsear_colectiva("interislena hacia continente por el sarmiento"),
                         "Interisleña vuelta")
        self.assertIsNone(df.parsear_colectiva("interisleña desde tigre"))
        self.assertEqual(df.parsear_colectiva("interisleña museo"), "Museo Sarmiento")
        self.assertEqual(df.parsear_colectiva("interisleña museo vuelta"), "Museo Sarmiento")
        self.assertEqual(df.parsear_colectiva("vuelta del museo sarmiento"), "Museo Sarmiento")

    def test_menu_interislena_ofrece_vuelta_y_calcular(self):
        resp = self.enviar(df.Interislena, "interisleña")
        bs = botones(resp[-1][1])
        self.assertIn("Vuelta a Tigre", bs)
        self.assertIn(df.BOTON_LANCHAS_CERCA, bs)

    def test_vuelta_responde_el_texto(self):
        from unittest import mock
        with mock.patch.object(df, 'guardar_ultima_colectiva', lambda *a: None):
            resp = self.enviar(df.answer_interislena, "Vuelta a Tigre")
        self.assertIn("Vuelta a Tigre", resp[0][0])
        self.assertIn("Paso del Toro", resp[0][0])
        self.assertIn(df.BOTON_LANCHAS_CERCA, botones(resp[-1][1]))
        self.assertIn('ultimo_lanchas', self.contexto.user_data)

    def test_calcular_desde_el_flujo(self):
        from unittest import mock
        with mock.patch.object(df.muelles_db, 'listar', lambda u: []), \
                mock.patch.object(df, '_primera_vez_calcular', lambda u: False):
            resp = self.enviar(df.answer_interislena, "Calcular horario interisleña")
        self.assertIn(df.BOTON_COMPARTIR_UBICACION, botones(resp[-1][1]))
        # Sin muelles guardados, la alternativa de marcarlo en el mapa
        self.assertIn(df.BOTON_BUSCAR_EN_MAPA, botones(resp[-1][1]))

    def test_seguimiento_al_llm(self):
        self.assertIsNone(df.contexto_seguimiento_lanchas(self.contexto, "No hay una a las 6 am?"))
        df.recordar_respuesta_lanchas(self.contexto, "• 07:30 Interisleña (llega 08:00)")
        extra = df.contexto_seguimiento_lanchas(self.contexto, "No hay una a las 6 am?")
        self.assertIn("07:30 Interisleña", extra)
        self.assertIsNone(df.contexto_seguimiento_lanchas(self.contexto, "jaja buenísimo"))
        self.contexto.user_data['ultimo_lanchas']['cuando'] = time.time() - 3600
        self.assertIsNone(df.contexto_seguimiento_lanchas(self.contexto, "No hay una a las 6 am?"))


def _importar_web():
    try:
        import web_app
        return web_app
    except Exception:
        return None


web = _importar_web()


@unittest.skipIf(web is None, "web_app no se puede importar en este entorno")
class WebColectivas(unittest.TestCase):
    def flujo(self, *mensajes):
        respuestas = []
        with web.app.test_request_context('/'):
            for m in mensajes:
                respuestas.append(web.handle_colectivas_flow(m))
        return respuestas

    def test_no_se_traba_en_ida_o_vuelta(self):
        r = self.flujo("Jilguero", "colectivas")
        self.assertEqual(r[0]["quick_replies"], ["Ida", "Vuelta"])
        self.assertEqual(r[1]["reply"], "¿Qué querés consultar? 🚢")

    def test_otra_linea_en_ida_o_vuelta(self):
        r = self.flujo("Jilguero", "lineas delta")
        self.assertIn("Líneas Delta", r[1]["reply"])

    def test_pregunta_en_ida_o_vuelta_va_al_llm(self):
        r = self.flujo("Jilguero", "a qué hora pasa la primera?")
        self.assertIsNone(r[1])

    def test_respuesta_invalida_sigue_recordando(self):
        r = self.flujo("Jilguero", "x")
        self.assertEqual(r[1]["reply"], "Por favor elegí una opción:")

    def test_vuelta_interislena(self):
        r = self.flujo("Interisleña", "Vuelta a Tigre")
        self.assertIn("Vuelta a Tigre", r[1]["reply"])
        self.assertIn("Paso del Toro", r[1]["reply"])
        self.assertIn(web.CHIP_LANCHAS_CERCA, r[1]["quick_replies"])
        r = self.flujo("interisleña vuelta")
        self.assertIn("LLEGADA", r[0]["reply"])

    def test_tablas_ofrecen_calcular(self):
        r = self.flujo("Jilguero", "Ida")
        self.assertIn(web.CHIP_LANCHAS_CERCA, r[1]["quick_replies"])


if __name__ == '__main__':
    unittest.main()
