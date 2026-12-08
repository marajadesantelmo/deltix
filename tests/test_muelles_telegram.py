"""Muelles favoritos del bot de Telegram (muelles_telegram.py y sus handlers).

La base MySQL se reemplaza por una lista en memoria: los tests no se conectan a nada.
Los handlers se prueban solo si está instalado python-telegram-bot.
"""
import asyncio
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import muelles_telegram as mdb

# Un punto sobre el río Sarmiento y otro a ~100 m
LAT, LON = -34.38, -58.56
LAT_CERCA = LAT + 0.0009


class FuncionesPuras(unittest.TestCase):
    def test_normalizar_saca_el_prefijo_y_espacios(self):
        self.assertEqual(mdb.normalizar_nombre("📌   Casa   de  Ana "), "Casa de Ana")

    def test_normalizar_corta_el_largo(self):
        self.assertEqual(len(mdb.normalizar_nombre("x" * 50)), mdb.LARGO_NOMBRE)

    def test_buscar_ignora_mayusculas_y_acentos(self):
        guardados = [{'nombre': 'Recreo Tómas', 'lat': LAT, 'lon': LON}]
        self.assertIs(mdb.buscar(guardados, "📌 recreo tomas"), guardados[0])
        self.assertIsNone(mdb.buscar(guardados, "📌 Casa"))
        self.assertIsNone(mdb.buscar(None, "Casa"))

    def test_cerca_de_alguno(self):
        guardados = [{'nombre': 'Casa', 'lat': LAT, 'lon': LON}]
        self.assertTrue(mdb.cerca_de_alguno(guardados, LAT_CERCA, LON, 200))
        self.assertFalse(mdb.cerca_de_alguno(guardados, LAT + 0.01, LON, 200))
        self.assertFalse(mdb.cerca_de_alguno([], LAT, LON, 200))

    def test_validar_nombre(self):
        guardados = [{'nombre': 'Casa', 'lat': LAT, 'lon': LON}]
        self.assertEqual(mdb.validar_nombre(guardados, " Lo de Ana "), ("Lo de Ana", None))
        for malo in ["", "   ", "casa", "/start", "⭐ algo", "🗑️ Borrar"]:
            nombre, motivo = mdb.validar_nombre(guardados, malo)
            self.assertIsNone(nombre, malo)
            self.assertTrue(motivo, malo)

    def test_sin_base_no_explota(self):
        with mock.patch.object(mdb, '_conexion', side_effect=Exception("sin MySQL")):
            self.assertIsNone(mdb.listar(1))
            self.assertFalse(mdb.guardar(1, "Casa", LAT, LON))
            self.assertIsNone(mdb.borrar(1))


def _importar_bot():
    """deltix_funciones lee user_experience.csv (relativo a la carpeta actual) al
    importarse: se lo importa desde una carpeta temporal con un CSV vacío."""
    import tempfile
    import telegram  # noqa: F401  (sin python-telegram-bot no se prueban los handlers)
    antes = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, 'user_experience.csv'), 'w', encoding='utf-8') as f:
            f.write("user_id\n")
        os.chdir(tmp)
        try:
            import deltix_funciones
        finally:
            os.chdir(antes)
    return deltix_funciones


try:
    df = _importar_bot()
except ImportError:
    df = None


class BaseFalsa:
    """Reemplaza listar/guardar/borrar de muelles_telegram por una lista en memoria."""
    def __init__(self):
        self.filas = []

    def listar(self, user_id):
        return [dict(f) for f in self.filas if f['user_id'] == user_id]

    def guardar(self, user_id, nombre, lat, lon):
        self.filas.append({'user_id': user_id, 'nombre': nombre, 'lat': lat, 'lon': lon})
        return True

    def borrar(self, user_id, nombre=None):
        antes = len(self.filas)
        self.filas = [f for f in self.filas
                      if not (f['user_id'] == user_id and (nombre is None or f['nombre'] == nombre))]
        return antes - len(self.filas)


class Mensaje:
    def __init__(self, texto=None, ubicacion=None):
        self.text = texto
        self.location = ubicacion
        self.date = None
        self.respuestas = []

    async def reply_text(self, texto, **kw):
        self.respuestas.append((texto, kw.get('reply_markup')))

    async def reply_photo(self, foto, **kw):
        self.respuestas.append(('[foto]', kw.get('reply_markup')))


def botones(teclado):
    """Textos de todos los botones de un ReplyKeyboardMarkup."""
    if teclado is None or not hasattr(teclado, 'keyboard'):
        return []
    return [b.text for fila in teclado.keyboard for b in fila]


@unittest.skipIf(df is None, "python-telegram-bot no está instalado")
class Handlers(unittest.TestCase):
    USUARIO = 123

    def setUp(self):
        self.base = BaseFalsa()
        self.contexto = types.SimpleNamespace(user_data={})
        parches = [
            mock.patch.object(df.muelles_db, 'listar', self.base.listar),
            mock.patch.object(df.muelles_db, 'guardar', self.base.guardar),
            mock.patch.object(df.muelles_db, 'borrar', self.base.borrar),
            # La explicación de la primera vez no se anota en el disco durante los tests
            mock.patch.object(df, '_primera_vez_calcular', lambda usuario: False),
            # El horario de la última consulta tampoco
            mock.patch.object(df, 'ultima_colectiva', lambda usuario: None),
        ]
        for p in parches:
            p.start()
            self.addCleanup(p.stop)

    def enviar(self, handler, texto=None, ubicacion=None):
        msg = Mensaje(texto, ubicacion)
        update = types.SimpleNamespace(message=msg, effective_user=types.SimpleNamespace(id=self.USUARIO))
        # En el bot lo pone wrap_handler_with_tracking (main2.py): responde y guarda en MySQL
        self.contexto.tracked_reply = msg.reply_text
        estado = asyncio.run(handler(update, self.contexto))
        return estado, msg.respuestas

    def ubicacion(self, lat=LAT, lon=LON):
        return types.SimpleNamespace(latitude=lat, longitude=lon, horizontal_accuracy=10)

    def elegir_sentido(self, boton=None):
        return self.enviar(df.lanchas_sentido, boton or df.BOTON_IDA)

    def test_el_boton_del_menu_pide_la_ubicacion_de_una(self):
        _, resp = self.enviar(df.colectivas, "colectivas")
        boton = next(b for fila in resp[-1][1].keyboard for b in fila if b.text == df.BOTON_LANCHAS_CERCA)
        self.assertTrue(boton.request_location)

    def test_ubicacion_y_despues_para_donde_va(self):
        # /cerca (o el botón como texto, en la computadora): pide la ubicación, sin preguntar antes
        _, resp = self.enviar(df.lanchas_pedir_ubicacion, df.BOTON_LANCHAS_CERCA)
        self.assertIn(df.BOTON_COMPARTIR_UBICACION, botones(resp[-1][1]))
        self.assertNotIn(df.PREGUNTA_SENTIDO, resp[-1][0])
        # Llega la ubicación: pregunta para dónde va
        _, resp = self.enviar(df.lanchas_cerca, ubicacion=self.ubicacion())
        self.assertIn(df.PREGUNTA_SENTIDO, resp[-1][0])
        self.assertEqual(botones(resp[-1][1])[:2], [df.BOTON_IDA, df.BOTON_VUELTA])
        # Calcula solo la vuelta y ofrece el otro sentido
        _, resp = self.elegir_sentido(df.BOTON_VUELTA)
        self.assertEqual(self.contexto.user_data['lanchas_resultado']['sentido'], 'vuelta')
        self.assertIn(df.BOTON_IDA, botones(resp[-1][1]))
        _, resp = self.elegir_sentido(df.BOTON_IDA)
        self.assertEqual(self.contexto.user_data['lanchas_resultado']['sentido'], 'ida')

    def test_ubicacion_sin_sentido_pregunta_antes_de_calcular(self):
        _, resp = self.enviar(df.lanchas_cerca, ubicacion=self.ubicacion())
        self.assertIn(df.PREGUNTA_SENTIDO, resp[-1][0])
        self.assertNotIn('lanchas_resultado', self.contexto.user_data)
        _, resp = self.elegir_sentido()
        self.assertTrue(resp[-1][0].startswith("Próximas lanchas de Tigre a las islas cerca de vos"))

    def test_boton_de_ubicacion_como_texto_no_vuelve_a_preguntar(self):
        # Telegram de computadora manda el botón como texto
        self.elegir_sentido()
        _, resp = self.enviar(df.lanchas_pedir_ubicacion, df.BOTON_COMPARTIR_UBICACION)
        self.assertIn("clip 📎", resp[-1][0])
        self.assertEqual(self.contexto.user_data['lanchas_sentido']['sentido'], 'ida')

    def test_menu_sin_muelles_no_muestra_mis_muelles(self):
        _, resp = self.enviar(df.colectivas, "colectivas")
        texto, teclado = resp[-1]
        self.assertIn(df.TITULO_TABLAS_FLUVIAL, texto)
        self.assertIn(df.BOTON_LANCHAS_CERCA, botones(teclado))
        self.assertNotIn(df.BOTON_MIS_MUELLES, botones(teclado))

    def test_circuito_completo(self):
        # 1. Ubicación por GPS: resultado con la oferta de guardar
        self.elegir_sentido()
        _, resp = self.enviar(df.lanchas_cerca, ubicacion=self.ubicacion())
        texto, teclado = resp[-1]
        self.assertIn("¿Querés guardar esta ubicación", texto)
        self.assertEqual(botones(teclado)[0], df.BOTON_GUARDAR_MUELLE)

        # 2. Guardar: pide el nombre y espera
        estado, resp = self.enviar(df.guardar_muelle_pedir_nombre, df.BOTON_GUARDAR_MUELLE)
        self.assertEqual(estado, df.ANSWER_nombre_muelle)

        # 3. Un nombre inválido sigue esperando; uno bueno guarda
        estado, resp = self.enviar(df.guardar_muelle_nombre, "/menu")
        self.assertEqual(estado, df.ANSWER_nombre_muelle)
        estado, resp = self.enviar(df.guardar_muelle_nombre, "Casa")
        self.assertEqual(estado, df.ConversationHandler.END)
        self.assertEqual([f['nombre'] for f in self.base.filas], ["Casa"])
        self.assertIn("📌 Casa", botones(resp[-1][1]))

        # 4. El menú ahora muestra el muelle y "Mis muelles"
        _, resp = self.enviar(df.colectivas, "colectivas")
        self.assertIn("📌 Casa", botones(resp[-1][1]))
        self.assertIn(df.BOTON_MIS_MUELLES, botones(resp[-1][1]))

        # 5. Desde el muelle: pregunta para dónde va (el menú olvidó el sentido),
        # calcula con el nombre y sin ofrecer guardarlo de nuevo
        _, resp = self.enviar(df.lanchas_muelle, "📌 Casa")
        self.assertIn(df.PREGUNTA_SENTIDO, resp[-1][0])
        _, resp = self.elegir_sentido()
        texto, teclado = resp[-1]
        self.assertIn("Casa", texto)
        self.assertNotIn(df.BOTON_GUARDAR_MUELLE, botones(teclado))
        self.assertIn(df.BOTON_COMPARTIR_UBICACION, botones(teclado))      # la alternativa: el GPS
        self.assertTrue(any(b.startswith("📏 Ampliar") for b in botones(teclado)))

        # 6. Con el GPS a 100 m del muelle guardado no vuelve a ofrecer guardar
        _, resp = self.enviar(df.lanchas_cerca, ubicacion=self.ubicacion(LAT_CERCA))
        self.assertNotIn(df.BOTON_GUARDAR_MUELLE, botones(resp[-1][1]))

        # 7. Mis muelles y borrar
        _, resp = self.enviar(df.mis_muelles, df.BOTON_MIS_MUELLES)
        self.assertIn("🗑️ Borrar Casa", botones(resp[-1][1]))
        _, resp = self.enviar(df.borrar_muelle, "🗑️ Borrar Casa")
        self.assertIn("borré «Casa»", resp[-1][0])
        self.assertEqual(self.base.filas, [])

    def test_muelle_desde_el_menu_de_colectivas(self):
        self.base.guardar(self.USUARIO, "Casa", LAT, LON)
        self.elegir_sentido()
        _, resp = self.enviar(df.answer_colectivas, "📌 Casa")
        self.assertIn("Casa", resp[-1][0])

    def test_muelle_de_otro_usuario_no_aparece(self):
        self.base.guardar(999, "Casa", LAT, LON)
        _, resp = self.enviar(df.lanchas_muelle, "📌 Casa")
        self.assertIn("No encuentro ese muelle", resp[-1][0])

    def test_guardar_sin_ubicacion_previa(self):
        estado, resp = self.enviar(df.guardar_muelle_pedir_nombre, df.BOTON_GUARDAR_MUELLE)
        self.assertEqual(estado, df.ConversationHandler.END)
        self.assertIn("Primero compartí la ubicación", resp[-1][0])

    def test_lejos_de_los_recorridos_ofrece_buscar_en_el_mapa(self):
        # Centro de Buenos Aires: ninguna colectiva a menos de 1 km
        self.elegir_sentido()
        _, resp = self.enviar(df.lanchas_cerca, ubicacion=self.ubicacion(-34.6037, -58.3816))
        texto, teclado = resp[-1]
        self.assertIn("a menos de 1 km", texto)
        self.assertEqual(botones(teclado)[0], df.BOTON_BUSCAR_EN_MAPA)
        self.assertNotIn(df.BOTON_GUARDAR_MUELLE, botones(teclado))
        self.assertNotIn('muelle_para_guardar', self.contexto.user_data)
        _, resp = self.enviar(df.buscar_muelle_en_mapa, df.BOTON_BUSCAR_EN_MAPA)
        self.assertIn("clip 📎", resp[-1][0])

    def test_sin_base_no_ofrece_guardar(self):
        self.elegir_sentido()
        with mock.patch.object(df.muelles_db, 'listar', lambda u: None):
            _, resp = self.enviar(df.lanchas_cerca, ubicacion=self.ubicacion())
        self.assertNotIn(df.BOTON_GUARDAR_MUELLE, botones(resp[-1][1]))


if __name__ == '__main__':
    unittest.main()
