# -*- coding: utf-8 -*-
"""Pruebas de proximas_lanchas. Correr desde la raíz: python -m unittest tests.test_proximas_lanchas"""

import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proximas_lanchas import (RADIO_MUELLE_M, aviso_precision, botones_radio, distancia_texto,  # noqa: E402
                              pide_lanchas_cerca, proximas_lanchas, radio_en_texto,
                              temporadas, texto_de_resultado, texto_proximas_lanchas, tipo_de_dia)

MUSEO = (-34.3830, -58.5768)          # muelle del Museo Sarmiento, Río Sarmiento
MUELLE_RIO_CAPITAN = (-34.33331, -58.56089)
ESTACION_TIGRE = (-34.4210, -58.5800)
MUELLE_ESCOBAR = (-34.2468, -58.7309)
CARAPACHAY = (-34.3846, -58.5996)     # un muelle sobre el Carapachay, a ~5 km de Tigre
OBELISCO = (-34.6037, -58.3816)


class TipoDeDia(unittest.TestCase):
    def test_semana_y_fin_de_semana(self):
        self.assertEqual(tipo_de_dia(date(2026, 12, 2))['tipo'], 'hábil')
        self.assertEqual(tipo_de_dia(date(2026, 12, 5))['codigo'], 'sa')
        self.assertEqual(tipo_de_dia(date(2026, 12, 6))['codigo'], 'do')

    def test_feriado_usa_horario_de_domingo(self):
        d = tipo_de_dia(date(2026, 12, 8))          # martes, Inmaculada Concepción
        self.assertEqual((d['tipo'], d['codigo']), ('feriado', 'do'))
        self.assertFalse(d['puente'])

    def test_puente_turistico(self):
        self.assertTrue(tipo_de_dia(date(2026, 12, 7))['puente'])


class Temporadas(unittest.TestCase):
    def test_clases(self):
        self.assertEqual(temporadas(date(2026, 10, 15)), {'escolar', 'invierno'})

    def test_receso_de_invierno(self):
        self.assertEqual(temporadas(date(2026, 7, 25)), {'no_escolar', 'invierno'})

    def test_verano(self):
        self.assertEqual(temporadas(date(2027, 1, 15)), {'no_escolar', 'verano'})


class Pasadas(unittest.TestCase):
    def test_museo_coincide_con_los_30_minutos_de_interislena(self):
        # Interisleña publica que de Tigre al Museo son unos 30 minutos.
        r = proximas_lanchas(*MUSEO, momento=datetime(2026, 12, 1, 4, 0), cantidad=200, horizonte_horas=19)
        idas = [p for p in r['pasadas'] if p['linea'] == 'interislena' and p['sentido'] == 'ida']
        self.assertGreaterEqual(len(idas), 16)
        for p in idas:
            minutos = (p['hora'] - p['hora_terminal']).total_seconds() / 60
            self.assertLessEqual(abs(minutos - 30), 10)

    def test_ordenadas_y_desde_ahora(self):
        momento = datetime(2026, 11, 30, 16, 5)
        r = proximas_lanchas(*MUSEO, momento=momento)
        horas = [p['hora'] for p in r['pasadas']]
        self.assertEqual(horas, sorted(horas))
        for p in r['pasadas']:
            self.assertGreaterEqual(p['hora'] + timedelta(minutes=p['margen_min']), momento)

    def test_de_noche_muestra_las_de_manana(self):
        r = proximas_lanchas(*MUSEO, momento=datetime(2026, 12, 1, 23, 30))
        self.assertTrue(r['pasadas'])
        self.assertTrue(all(p['hora'].date() == date(2026, 12, 2) for p in r['pasadas']))

    def test_en_la_terminal_son_horas_del_horario(self):
        r = proximas_lanchas(*MUELLE_ESCOBAR, momento=datetime(2026, 12, 5, 14, 0))
        self.assertEqual(r['terminal'], 'escobar')
        propias = [p for p in r['pasadas'] if p['linea'] == 'pfluger']
        self.assertTrue(propias)
        self.assertTrue(all(not p['estimada'] for p in propias))

    def test_hora_con_zona_horaria(self):
        # 19:05 UTC son las 16:05 en Argentina.
        r = proximas_lanchas(*MUSEO, momento=datetime(2026, 11, 30, 19, 5, tzinfo=timezone.utc))
        self.assertEqual(r['momento'], datetime(2026, 11, 30, 16, 5))

    def test_lejos_del_delta(self):
        r = proximas_lanchas(*OBELISCO, momento=datetime(2026, 12, 1, 10, 0))
        self.assertIsNone(r['rio'])
        self.assertEqual(r['pasadas'], [])
        self.assertIn('No encontré', texto_proximas_lanchas(*OBELISCO, momento=datetime(2026, 12, 1, 10, 0)))

    def test_radio_mas_grande_encuentra_lanchas_mas_lejos(self):
        # En tierra firme del lado de Nordelta: el Río Luján queda a unos 1,8 km.
        momento = datetime(2026, 12, 2, 9, 0)
        self.assertIsNone(proximas_lanchas(-34.40, -58.64, momento=momento, radio_m=600)['rio'])
        r = proximas_lanchas(-34.40, -58.64, momento=momento, radio_m=2000)
        self.assertEqual(r['radio_m'], 2000)
        self.assertTrue(r['pasadas'])
        self.assertTrue(all(600 < p['distancia_m'] <= 2000 for p in r['pasadas']))
        self.assertIn('pasa a 1,8 km', texto_proximas_lanchas(-34.40, -58.64, momento=momento, radio_m=2000))

    def test_distancia_texto(self):
        self.assertEqual(distancia_texto(850), '850 m')
        self.assertEqual(distancia_texto(1250), '1,2 km')    # redondeo a par, como en la página
        self.assertEqual(distancia_texto(1350), '1,4 km')
        self.assertEqual(distancia_texto(2000), '2,0 km')

    def test_texto_desde_la_estacion(self):
        texto = texto_proximas_lanchas(*ESTACION_TIGRE, momento=datetime(2026, 12, 1, 8, 0))
        self.assertIn('Estación Fluvial de Tigre', texto)
        self.assertIn('08:30', texto)

    def test_texto_desde_un_muelle_favorito(self):
        r = proximas_lanchas(*MUSEO, momento=datetime(2026, 11, 30, 16, 5))
        texto = texto_de_resultado(r, muelle='Casa')
        self.assertTrue(texto.startswith('Próximas lanchas por tu muelle «Casa» · Río Sarmiento · lunes 30/11 16:05'))
        self.assertIn('Interisleña', texto)
        self.assertIn('Las horas son estimadas. Confirmá con la empresa.', texto)
        self.assertNotIn('±', texto)

    def test_un_solo_sentido(self):
        momento = datetime(2026, 12, 5, 21, 3)       # sábado a la noche
        for sentido in ('ida', 'vuelta'):
            r = proximas_lanchas(*CARAPACHAY, momento=momento, radio_m=RADIO_MUELLE_M, sentido=sentido)
            self.assertTrue(r['pasadas'])
            self.assertEqual({p['sentido'] for p in r['pasadas']}, {sentido})

    def test_la_serna_va_por_todo_el_carapachay(self):
        # La vuelta de Jilguero del domingo (Durazno, La Serna y Carapachay, llega
        # 07:15) pasa por el Carapachay. El recorrido armado cortaba por el Luján y
        # el Caraguatá, y esa lancha no aparecía en los muelles del Carapachay.
        r = proximas_lanchas(*CARAPACHAY, momento=datetime(2026, 12, 5, 21, 3),
                             radio_m=RADIO_MUELLE_M, sentido='vuelta')
        primera = r['pasadas'][0]
        self.assertEqual((primera['linea'], f"{primera['hora_terminal']:%H:%M}"), ('jilguero', '07:15'))

    def test_muelle_favorito_lejos_de_los_recorridos(self):
        r = proximas_lanchas(*OBELISCO, momento=datetime(2026, 12, 1, 10, 0))
        texto = texto_de_resultado(r, muelle='Casa')
        self.assertIn('de tu muelle «Casa»', texto)
        self.assertIn('Mis muelles', texto)

    def test_desde_un_muelle_solo_las_lanchas_de_ese_rio(self):
        # Sobre el Río Capitán pasa Interisleña; Líneas Delta va por otro cauce a
        # unos 500 m. Con el radio del GPS entra; con el de los muelles, no.
        momento = datetime(2026, 12, 1, 4, 0)
        lineas = {radio: {p['linea'] for p in proximas_lanchas(*MUELLE_RIO_CAPITAN, momento=momento, cantidad=300,
                                                                horizonte_horas=19, radio_m=radio)['pasadas']}
                  for radio in (RADIO_MUELLE_M, 600)}
        self.assertEqual(lineas[RADIO_MUELLE_M], {'interislena'})
        self.assertIn('lineas_delta', lineas[600])


class BotonesYPedidos(unittest.TestCase):
    """Lo que comparten la web y el bot de Telegram."""

    def test_radio_de_los_botones(self):
        self.assertEqual(radio_en_texto('📏 Ampliar a 1 km'), 1000)
        self.assertEqual(radio_en_texto('📏 Ampliar a 1,5 km'), 1500)
        self.assertEqual(radio_en_texto('📏 Volver a 600 m'), 600)
        self.assertIsNone(radio_en_texto('📍 Lanchas cerca de mí'))
        self.assertIsNone(radio_en_texto('📏 Ampliar a 50 km'))     # fuera de rango

    def test_botones_para_ampliar_y_volver(self):
        self.assertEqual(botones_radio(600, True), ['📏 Ampliar a 1 km'])
        self.assertEqual(botones_radio(1000, True), ['📏 Ampliar a 2 km', '📏 Volver a 600 m'])
        self.assertEqual(botones_radio(3000, True), ['📏 Volver a 600 m'])
        self.assertEqual(botones_radio(1000, False), ['📏 Ampliar a 2 km'])   # sin recorridos, solo ampliar

    def test_botones_desde_un_muelle(self):
        self.assertEqual(botones_radio(RADIO_MUELLE_M, True, base=RADIO_MUELLE_M), ['📏 Ampliar a 600 m'])
        self.assertEqual(botones_radio(600, True, base=RADIO_MUELLE_M), ['📏 Ampliar a 1 km', '📏 Volver a 200 m'])
        self.assertEqual(radio_en_texto('📏 Volver a 200 m'), 200)

    def test_pedido_escrito(self):
        self.assertTrue(pide_lanchas_cerca('hay lanchas cerca mío?'))
        self.assertTrue(pide_lanchas_cerca('Qué colectiva pasa por mi ubicación'))
        self.assertFalse(pide_lanchas_cerca('a qué hora pasa la lancha cerca del museo?'))

    def test_aviso_de_gps_impreciso(self):
        self.assertEqual(aviso_precision(None), '')
        self.assertEqual(aviso_precision(50), '')
        self.assertIn('±1,5 km', aviso_precision(1500))


class Mapa(unittest.TestCase):
    def test_mapa_para_la_web(self):
        import xml.etree.ElementTree as ET
        from mapa_lanchas import para_web
        r = proximas_lanchas(*MUSEO, momento=datetime(2026, 11, 30, 16, 5))
        mapa = para_web(r, *MUSEO)
        ET.fromstring(mapa['svg'])                     # SVG bien formado
        self.assertEqual([l['nombre'] for l in mapa['leyenda']], ['Interisleña 451/452'])
        self.assertIn('OpenStreetMap', mapa['atribucion'])

    def test_desde_un_muelle_no_marca_el_centro(self):
        from mapa_lanchas import para_web
        r = proximas_lanchas(*MUSEO, momento=datetime(2026, 11, 30, 16, 5))
        self.assertIn('r="10"', para_web(r, *MUSEO)['svg'])                       # "estás acá"
        self.assertNotIn('r="10"', para_web(r, *MUSEO, marcar_centro=False)['svg'])

    def test_proyeccion_para_los_muelles_coincide_con_el_dibujo(self):
        # La web ubica los muelles favoritos con la proyección: tiene que caer donde
        # el servidor dibuja las cosas. Se compara con el cuadrado de la terminal.
        import xml.etree.ElementTree as ET
        from mapa_lanchas import para_web
        from proximas_lanchas import terminales
        r = proximas_lanchas(*ESTACION_TIGRE, momento=datetime(2026, 12, 1, 8, 0))
        mapa = para_web(r, *ESTACION_TIGRE)
        p, t = mapa['proyeccion'], terminales()['tigre']
        x = p['lado'] / 2 + (t['lon'] - p['lon']) * p['px_lon']
        y = p['lado'] / 2 - (t['lat'] - p['lat']) * p['px_lat']
        cuadro = ET.fromstring(mapa['svg']).findall('{http://www.w3.org/2000/svg}rect')[1]
        self.assertAlmostEqual(float(cuadro.get('x')) + 6, x, delta=0.2)
        self.assertAlmostEqual(float(cuadro.get('y')) + 6, y, delta=0.2)

    def test_sin_lanchas_no_hay_mapa(self):
        from mapa_lanchas import para_web, png
        r = proximas_lanchas(*OBELISCO, momento=datetime(2026, 12, 1, 10, 0))
        self.assertIsNone(para_web(r, *OBELISCO))
        self.assertIsNone(png(r, *OBELISCO))

    def test_imagen_para_telegram(self):
        from mapa_lanchas import png
        r = proximas_lanchas(*MUSEO, momento=datetime(2026, 11, 30, 16, 5))
        imagen = png(r, *MUSEO)
        if imagen is None:
            self.skipTest('Pillow no está instalado')
        self.assertTrue(imagen.startswith(b'\x89PNG'))


if __name__ == '__main__':
    unittest.main()
