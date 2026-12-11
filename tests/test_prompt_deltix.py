"""System prompt común de la web y Telegram (prompt_deltix.py)."""
import ast
import os
import re
import sys
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

import prompt_deltix as p


class PromptComun(unittest.TestCase):
    def test_reglas_compartidas_en_los_dos(self):
        for prompt in (p.prompt_web(), p.prompt_telegram()):
            self.assertIn("Fuiste creado por Facu y Felipe", prompt)
            self.assertIn("anticapitalista", prompt)
            self.assertIn("REGLA MÁS IMPORTANTE", prompt)
            self.assertIn("HORARIOS:", prompt)
            self.assertIn("datos de contacto", prompt)
            self.assertIn("emergencias, escuelas", prompt)

    def test_comandos_solo_en_telegram(self):
        self.assertIn("ÚNICOS comandos", p.prompt_telegram())
        self.assertIn("/suscribirme", p.prompt_telegram())
        self.assertEqual(re.findall(r"(?<![\w'])/[a-z]+", p.prompt_web()), [])   # la web no tiene comandos
        self.assertIn("sección de colectivas", p.prompt_web())

    def test_los_comandos_del_prompt_existen_en_el_bot(self):
        """Si el prompt nombra un comando que main2.py no atiende, el bot lo ofrece y
        no anda; si falta uno que sí existe, el bot dice que no existe (pasó con /cerca)."""
        with open(os.path.join(RAIZ, 'main2.py'), encoding='utf-8') as f:
            codigo = f.read()
        atendidos = set()
        for nombres in re.findall(r"CommandHandler\((\[[^\]]*\]|'[^']*'|\"[^\"]*\")", codigo):
            atendidos.update(re.findall(r"['\"]([^'\"]+)['\"]", nombres))
        del_prompt = set(re.findall(r"/(\w+)", p.COMANDOS_TELEGRAM))
        self.assertTrue(del_prompt <= atendidos, del_prompt - atendidos)

    def test_menu_principal_ofrece_lo_mismo_que_el_prompt(self):
        """El menú de Telegram y el prompt tienen que ofrecer los mismos comandos: si el
        menú muestra uno que el prompt no conoce, el LLM dice que no existe."""
        with open(os.path.join(RAIZ, 'deltix_funciones.py'), encoding='utf-8') as f:
            arbol = ast.parse(f.read())
        fn = next(n for n in arbol.body
                  if isinstance(n, ast.FunctionDef) and n.name == 'generate_main_menu')
        retorno = next(n for n in ast.walk(fn) if isinstance(n, ast.Return))
        menu = ast.literal_eval(retorno.value)
        self.assertEqual(set(re.findall(r"(?<!<)/(\w+)", menu)),   # no los </b> </i>
                         set(re.findall(r"/(\w+)", p.COMANDOS_TELEGRAM)))

    def test_rag_deltix_nombra_solo_los_comandos_ofrecidos(self):
        """rag/deltix.txt reemplaza lo que contaban /charlar e /informacion: tiene que
        listar todos los comandos que se ofrecen y ninguno que el prompt no permita."""
        with open(os.path.join(RAIZ, 'rag', 'deltix.txt'), encoding='utf-8') as f:
            rag = f.read()
        en_rag = set(re.findall(r"(?<![\w./])/(\w+)", rag))   # no las URLs
        self.assertEqual(en_rag, set(re.findall(r"/(\w+)", p.COMANDOS_TELEGRAM)))


if __name__ == '__main__':
    unittest.main()
