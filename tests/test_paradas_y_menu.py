"""Mejoras del análisis de conversaciones del 9 al 23/12.

- Paradas escritas a mano ("Arroyo espera", "rama negra"): qué lanchas pasan hoy,
  desde los horarios y no desde el LLM (paradas_lanchas.py).
- Menú de colectivas de la web que pierde un paso: "No escolar" o "Invierno" sueltos
  siguen el menú en vez de ir al LLM. En Telegram, con la conversación cerrada,
  ofrecen los botones de la consulta completa.
"""
import asyncio
import os
import sys
import types
import unittest
from datetime import date

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

import paradas_lanchas as p

MIERCOLES = date(2026, 12, 23)      # época no escolar y temporada de verano
SABADO = date(2026, 12, 26)


class ParadaEnTexto(unittest.TestCase):
    def nombre(self, texto):
        r = p.parada_en_texto(texto)
        return r and r['nombre']

    def test_paradas_del_historial(self):
        self.assertEqual(self.nombre("Arroyo espera"), "Arroyo Espera")
        self.assertEqual(self.nombre("Rama negra"), "Arroyo Rama Negra")
        self.assertEqual(self.nombre("a que hora pasa la lancha por arroyo espera"), "Arroyo Espera")
        self.assertEqual(self.nombre("horario hacia continente que pasan por prefectura rio sarmiento"),
                         "Río Sarmiento")

    def test_sin_prefijo_alcanza_con_el_nombre_o_hablando_de_lanchas(self):
        self.assertEqual(self.nombre("capitan"), "Río Capitán")
        self.assertEqual(self.nombre("a que hora pasa la lancha por el capitan"), "Río Capitán")
        self.assertEqual(self.nombre("la serna"), "Canal Gobernador de La Serna")
        self.assertEqual(self.nombre("Arroyo Banco"), "Arroyo Banco")
        self.assertEqual(self.nombre("arroyo blanco"), "Arroyo Banco")

    def test_palabras_comunes_y_botones_no_son_paradas(self):
        for texto in ("espera", "espera un toque", "toro", "Sarmiento", "Museo Sarmiento",
                      "como esta el agua en el carapachay", "paraná", "Rio Lujan", "mareas",
                      "No escolar", "Invierno", "Vuelta a Tigre", "Jilguero", "hola"):
            self.assertIsNone(p.parada_en_texto(texto), texto)


class TextoParada(unittest.TestCase):
    def test_espera_trae_las_dos_empresas(self):
        # El recorrido de Jilguero "Angostura y Espera" no lista el Arroyo Espera:
        # tiene que salir igual, por el destino.
        t = p.texto_parada(p.parada_en_texto("Arroyo espera"), MIERCOLES)
        self.assertIn("Jilguero", t)
        self.assertIn("Interisleña", t)
        self.assertIn("Ida, sale de Tigre: 17:00 — Angostura y Espera", t)

    def test_la_vuelta_es_llegada_a_tigre(self):
        # El LLM decía "Vuelta (desde Rama Negra): 7:30": es la llegada a Tigre
        t = p.texto_parada(p.parada_en_texto("rama negra"), SABADO)
        self.assertIn("Vuelta, llega a Tigre: 7:30 / 12:15 / 18:00 / 19:30", t)

    def test_un_renglon_por_destino(self):
        t = p.texto_parada(p.parada_en_texto("arroyo banco"), MIERCOLES)
        self.assertEqual(t.count("— Arroyo Banco por Caraguatá"), 1)
        self.assertIn("12:15", t)       # la vuelta no escolar nueva (salida 10:30)

    def test_html_para_telegram(self):
        t = p.texto_parada(p.parada_en_texto("rama negra"), SABADO, html=True)
        self.assertIn("<b>Arroyo Rama Negra</b>", t)


def _importar_web():
    try:
        import web_app
        return web_app
    except Exception:
        return None


web = _importar_web()


@unittest.skipIf(web is None, "web_app no se puede importar en este entorno")
class WebMenuColectivas(unittest.TestCase):
    def flujo(self, *mensajes, col_inicial=None):
        respuestas = []
        with web.app.test_request_context('/'):
            if col_inicial is not None:
                web.session['col'] = col_inicial
            for m in mensajes:
                respuestas.append(web.handle_colectivas_flow(m))
        return respuestas

    def test_paso_perdido_del_23_12(self):
        # La cookie del paso "período" no volvió: el estado quedó en "elegí línea"
        r = self.flujo("No escolar", "Vuelta", col_inicial={'step': 'linea'})
        self.assertEqual(r[0]["reply"], "Período no escolar 🏖️ ¿Ida o vuelta?")
        self.assertEqual(r[1]["images"], ["/img/colectivas/lineas_delta_vuelta_no_escolar.png"])

    def test_no_escolar_sin_sesion(self):
        r = self.flujo("No escolar", "Ida")
        self.assertEqual(r[1]["images"], ["/img/colectivas/lineas_delta_ida_no_escolar.png"])

    def test_invierno_suelto(self):
        r = self.flujo("Invierno", "Ida")
        self.assertEqual(r[1]["images"], ["/img/colectivas/interislena_ida_invierno.png"])

    def test_vuelta_antes_de_la_linea(self):
        r = self.flujo("Vuelta", "Jilguero")
        self.assertEqual(r[0]["reply"], "¿Qué querés consultar? 🚢")
        self.assertEqual(r[1]["images"], ["/img/colectivas/jilguero_vuelta.png"])

    def test_flujo_normal_sigue_igual(self):
        r = self.flujo("colectivas", "Líneas Delta", "Escolar", "Ida")
        self.assertEqual(r[1]["quick_replies"], ["Escolar", "No escolar"])
        self.assertEqual(r[2]["reply"], "Período escolar 📚 ¿Ida o vuelta?")
        self.assertEqual(r[3]["images"], ["/img/colectivas/lineas_delta_ida_escolar.png"])

    def test_parada_escrita(self):
        r = self.flujo("Arroyo espera")
        self.assertIn("Arroyo Espera", r[0]["reply"])
        self.assertIn(web.CHIP_LANCHAS_CERCA, r[0]["quick_replies"])

    def test_con_la_empresa_sigue_el_menu_de_la_empresa(self):
        r = self.flujo("Interisleña rama negra")
        self.assertEqual(r[0]["reply"], "Interisleña ⛵ ¿Qué querés ver?")


class TelegramPasoSuelto(unittest.TestCase):
    def responder(self, funcion, texto):
        enviados = []

        async def reply(t, *a, **k):
            enviados.append((t, k.get('reply_markup')))
        upd = types.SimpleNamespace(message=types.SimpleNamespace(text=texto))
        ctx = types.SimpleNamespace(tracked_reply=reply, user_data={})
        asyncio.run(funcion(upd, ctx))
        return enviados

    def test_no_escolar_ofrece_la_consulta_completa(self):
        import deltix_funciones as df
        e = self.responder(df.responder_paso_suelto, "No escolar")
        botones = [b.text for fila in e[0][1].keyboard for b in fila]
        self.assertEqual(botones, ['Lineas Delta ida no escolar', 'Lineas Delta vuelta no escolar'])
        # y esos botones los contesta el parser de consulta completa, sin estado
        for b in botones:
            self.assertEqual(df.parsear_colectiva(b), b)

    def test_parada_con_el_menu_de_interislena_abierto(self):
        import deltix_funciones as df
        e = self.responder(df.answer_interislena, "Arroyo espera")
        self.assertIn("Arroyo Espera", e[0][0])
        self.assertNotIn("no entendí", e[0][0])


if __name__ == '__main__':
    unittest.main()
