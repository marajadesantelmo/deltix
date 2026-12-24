"""Cambios del 24/12, después del análisis del 9 al 23/12.

- El envío "Hidrografía" se llama "Mareas en texto" en /suscribirme y /desuscribirme.
- alerta_datos.py: mail al equipo cuando un dato del bot queda viejo.
- La agenda abre el menú solo cuando se lo pide; una pregunta va al LLM.
- A quien pide mucho las mareas, el aviso del envío diario por Telegram.
"""
import asyncio
import os
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

import alerta_datos
import aviso_envios


class EnvioMareasEnTexto(unittest.TestCase):
    def test_eleccion(self):
        import deltix_funciones as df
        self.assertEqual(df.eleccion_envio("Mareas en texto"), "texto")
        self.assertEqual(df.eleccion_envio("hidrografía"), "texto")   # lo de siempre sigue valiendo
        self.assertEqual(df.eleccion_envio("Mareas"), "mareas")
        self.assertEqual(df.eleccion_envio("WindGurú"), "windguru")
        self.assertIsNone(df.eleccion_envio("otra cosa"))

    def test_desuscribirme_no_ofrece_hidrografia(self):
        import deltix_funciones as df
        enviados = []

        async def reply(t, *a, **k):
            enviados.append((t, k.get('reply_markup')))
        upd = types.SimpleNamespace(effective_user=types.SimpleNamespace(id=1),
                                    effective_chat=types.SimpleNamespace(id=1))
        ctx = types.SimpleNamespace(tracked_reply=reply)
        viejo = df.update_user_experience
        df.update_user_experience = lambda *a, **k: None
        try:
            asyncio.run(df.desuscribirme(upd, ctx))
        finally:
            df.update_user_experience = viejo
        botones = [b.text for fila in enviados[0][1].keyboard for b in fila]
        self.assertEqual(botones, ["Mareas", "Mareas en texto", "Windguru"])
        self.assertNotIn("Hidrograf", enviados[0][0])


class AlertaDatos(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.viejo_estado = alerta_datos.ARCHIVO_ESTADO
        self.viejas_fuentes = alerta_datos.FUENTES
        alerta_datos.ARCHIVO_ESTADO = os.path.join(self.dir.name, 'estado.json')
        self.problema = None
        alerta_datos.FUENTES = [('windguru', 'Captura de WindGurú', lambda: self.problema, 'scraping.log')]
        self.mails = []
        self.t0 = datetime(2026, 12, 24, 10, 0)

    def tearDown(self):
        alerta_datos.ARCHIVO_ESTADO = self.viejo_estado
        alerta_datos.FUENTES = self.viejas_fuentes
        self.dir.cleanup()

    def revisar(self, horas):
        return alerta_datos.revisar(enviar=lambda a, c: self.mails.append((a, c)),
                                    momento=self.t0 + timedelta(hours=horas))

    def test_al_dia_no_manda_nada(self):
        self.assertEqual(self.revisar(0), [])

    def test_avisa_recuerda_y_avisa_cuando_vuelve(self):
        self.problema = "el archivo windguru.png no se actualiza desde el 24/12 05:00"
        self.assertEqual(len(self.revisar(0)), 1)
        self.assertIn("WindGurú", self.mails[0][0])
        self.assertIn("no se actualiza", self.mails[0][1])
        self.assertEqual(self.revisar(1), [])          # la hora siguiente no repite
        self.assertEqual(self.revisar(23), [])
        self.assertEqual(len(self.revisar(24)), 1)     # recordatorio al día
        self.assertIn("sigue así", self.mails[-1][1])
        self.problema = None
        r = self.revisar(25)
        self.assertEqual(len(r), 1)
        self.assertIn("volvieron a actualizarse", r[0])
        self.assertEqual(self.revisar(26), [])

    def test_fuente_rota_no_frena(self):
        def rota():
            raise ValueError("tabla ilegible")
        alerta_datos.FUENTES = [('tabla_ina', 'Tabla de niveles del INA', rota, 'scraping.log')]
        self.assertEqual(len(self.revisar(0)), 1)
        self.assertIn("tabla ilegible", self.mails[0][1])


class AvisoEnvios(unittest.TestCase):
    HOY = date(2026, 12, 24)

    def test_regla(self):
        d = lambda n: self.HOY - timedelta(days=n)
        self.assertFalse(aviso_envios.pide_mucho([d(0), d(1)], self.HOY))
        self.assertTrue(aviso_envios.pide_mucho([d(0), d(1), d(5)], self.HOY))     # 3 días distintos
        self.assertTrue(aviso_envios.pide_mucho([d(0)] * 5, self.HOY))              # 5 veces
        self.assertFalse(aviso_envios.pide_mucho([d(0), d(7), d(8)], self.HOY))     # fuera de la semana

    def test_telegram_solo_a_no_suscriptos_y_una_vez_por_dia(self):
        import deltix_funciones as df
        enviados = []

        async def reply(t, *a, **k):
            enviados.append(t)
        upd = types.SimpleNamespace(effective_user=types.SimpleNamespace(id=7))
        ctx = types.SimpleNamespace(tracked_reply=reply, user_data={})
        hoy = df.ahora().date()
        viejo_dias, viejo_susc = df._dias_que_pidio_mareas, df._suscripto_a_mareas
        try:
            df._dias_que_pidio_mareas = lambda uid: [hoy - timedelta(days=1), hoy - timedelta(days=3)]
            df._suscripto_a_mareas = lambda uid: True
            self.assertFalse(asyncio.run(df.avisar_envio_mareas(upd, ctx)))
            df._suscripto_a_mareas = lambda uid: False
            self.assertTrue(asyncio.run(df.avisar_envio_mareas(upd, ctx)))
            self.assertIn("/suscribirme", enviados[0])
            self.assertFalse(asyncio.run(df.avisar_envio_mareas(upd, ctx)))    # ya avisado hoy
        finally:
            df._dias_que_pidio_mareas, df._suscripto_a_mareas = viejo_dias, viejo_susc


def _importar_web():
    try:
        import web_app
        return web_app
    except Exception:
        return None


web = _importar_web()


@unittest.skipIf(web is None, "web_app no se puede importar en este entorno")
class Web(unittest.TestCase):
    def test_agenda_menu_o_pregunta(self):
        with web.app.test_request_context('/'):
            self.assertIn("¿Qué actividad te interesa?", web.handle_agenda_flow("agenda")["reply"])
        with web.app.test_request_context('/'):
            self.assertIn("¿Qué actividad te interesa?",
                          web.handle_agenda_flow("actividades del delta")["reply"])
        with web.app.test_request_context('/'):
            self.assertIsNone(web.handle_agenda_flow(
                "Según el pronóstico del clima, qué actividades me recomendás hacer en el delta "
                "este fin de semana?"))

    def test_aviso_de_envios_al_que_pide_mucho(self):
        hoy = web.ahora().date()
        with web.app.test_request_context('/'):
            web.session['mareas_pedidos'] = [(hoy - timedelta(days=n)).isoformat() for n in (2, 1)]
            r = web.respuesta_mareas()
            self.assertIn(aviso_envios.TEXTO_WEB, r["reply"])
            self.assertIn("https://t.me/deltix_del_humedal_bot", r["reply"])
            # una vez por día
            self.assertNotIn(aviso_envios.TEXTO_WEB, web.respuesta_mareas()["reply"])

    def test_sin_aviso_al_que_pide_poco(self):
        with web.app.test_request_context('/'):
            self.assertNotIn(aviso_envios.TEXTO_WEB, web.respuesta_mareas()["reply"])


if __name__ == '__main__':
    unittest.main()
