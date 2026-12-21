# -*- coding: utf-8 -*-
"""
Tendencia del agua: si sube o baja, y hasta cuando.

La tabla del grafico del INA (ver mareas_ina.py) trae el nivel de San Fernando cada
6 horas durante unos 3 dias. Con eso alcanza para contestar las preguntas que mas
se repiten en el log ("esta subiendo?", "esta alta el agua ahora?", "hay mas agua de
la habitual?") sin pasar por el LLM, que recibia los mismos datos en el contexto
pero podia leerlos mal. Es aritmetica: comparar el punto que viene con el anterior.

Lo que NO hace: decir la hora de la pleamar. La tabla es cada 6 horas, no trae el
instante del maximo. Y si la tabla esta vencida, devuelve vacio en vez de afirmar una
tendencia: la gente usa el dato para cruzar el rio.

Vive en un modulo propio, como niveles_agua y mareas_frescura, porque lo usan
deltix_funciones (Telegram) y web_app (Flask), que no se importan entre si.
"""

from datetime import timedelta

from hora_local import ahora
from niveles_agua import frase
import mareas_ina
from mareas_frescura import tabla_vencida, BASE_PATH   # noqa: F401  (BASE_PATH: compat)

PUNTOS_A_MOSTRAR = 3


def estacion():
    return mareas_ina.ESTACION


def tendencia(referencia=None):
    """'subiendo', 'bajando', 'estable', o None si la tabla no alcanza para decirlo."""
    t = mareas_ina.tendencia(referencia)
    return t["direccion"] if t else None


def _renglon(cuando, nivel, ref):
    dia = "" if cuando.date() == ref.date() else " (%s)" % mareas_ina.fmt_dia(cuando)
    etiqueta = frase(nivel)
    return "• %s%s — %s m%s" % (mareas_ina.fmt_hs(cuando), dia, mareas_ina.fmt_num(nivel),
                                (", " + etiqueta) if etiqueta else "")


def resumen(referencia=None):
    """Respuesta lista para mandar, o '' si la tabla no da para contestar.

    Devuelve '' —y el que llama sigue al camino de antes— cuando la tabla esta
    vencida, cuando no hay datos o cuando no alcanza para saber hacia donde va el agua.
    """
    if tabla_vencida():
        return ""
    ref = referencia or ahora()
    t = mareas_ina.tendencia(ref)
    if t is None:
        return ""

    flecha = {"subiendo": "⬆️", "bajando": "⬇️", "estable": "➡️"}[t["direccion"]]
    if t["es_ahora"]:
        titulo = {"subiendo": "El agua está subiendo", "bajando": "El agua está bajando",
                  "estable": "El agua se mantiene"}[t["direccion"]]
    else:
        verbo = {"subiendo": "sube", "bajando": "baja", "estable": "se mantiene"}[t["direccion"]]
        titulo = "A partir de las %s el agua %s" % (mareas_ina.fmt_hs(t["desde"][0]), verbo)

    partes = ["%s %s" % (flecha, titulo), "", "Los próximos niveles pronosticados:"]
    for cuando, nivel in mareas_ina.filas(ref, desde_hace=timedelta(0))[:PUNTOS_A_MOSTRAR]:
        partes.append(_renglon(cuando, nivel, ref))
    partes.append("")
    partes.append("Datos del INA para %s, un nivel cada 6 horas." % estacion())
    return "\n".join(partes)
