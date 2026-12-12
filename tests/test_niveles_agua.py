"""Escala de altura del agua (niveles_agua.py)."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import niveles_agua as n


class Escala(unittest.TestCase):
    def test_bandas_y_bordes(self):
        # Cada piso entra en la banda de arriba.
        casos = {
            0.0: "muy baja", 0.39: "muy baja",
            0.40: "baja", 0.99: "baja",
            1.0: "normal", 1.60: "normal", 2.49: "normal",
            2.5: "alta", 2.99: "alta",
            3.0: "muy alta", 3.99: "muy alta",
            4.0: "evacuación", 5.2: "evacuación",
        }
        for altura, etiqueta in casos.items():
            self.assertEqual(n.clasificar(altura), etiqueta, altura)

    def test_strings_de_la_tabla(self):
        self.assertEqual(n.clasificar("1.00"), "normal")
        self.assertEqual(n.clasificar("2,50"), "alta")
        self.assertIsNone(n.clasificar("---"))
        self.assertIsNone(n.clasificar(""))
        self.assertIsNone(n.clasificar(None))

    def test_frase(self):
        self.assertEqual(n.frase("1.60"), "agua normal")
        self.assertEqual(n.frase("2.7"), "agua alta")
        self.assertEqual(n.frase("4.1"), "⚠️ NIVEL DE EVACUACIÓN")
        self.assertEqual(n.frase("---"), "")

    def test_texto_para_la_ia_tiene_las_mismas_bandas(self):
        """BANDAS y ESCALA_PARA_LLM se escriben a mano por separado: si se cambia una
        y no la otra, la IA contesta con otra escala que la tabla."""
        texto = n.ESCALA_PARA_LLM.upper()
        for piso, etiqueta in n.BANDAS:
            self.assertIn(etiqueta.upper().replace("Ó", "O"), texto, etiqueta)
            if piso:   # "0,40 m" o "0,4 m", "2,5 m"
                numero = re.escape(("%g" % piso).replace(".", ","))
                self.assertRegex(texto, r"(?<![\d,])%s0* M" % numero, piso)


if __name__ == '__main__':
    unittest.main()
