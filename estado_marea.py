# -*- coding: utf-8 -*-
"""
Tendencia del agua: si sube o baja, y hasta cuando.

La tabla de Hidrografia Naval (table_data.txt) trae la proxima pleamar y la
proxima bajamar de San Fernando, cada una con hora, altura y fecha. Con eso
alcanza para contestar las preguntas que mas se repiten en el log ("esta
subiendo?", "esta alta el agua ahora?", "hay mas agua de la habitual?", "de
cuanto sera la bajamar de las 19") sin pasar por el LLM, que recibia la misma
tabla en el contexto pero podia leerla mal. Es aritmetica: cual de las dos
mareas viene primero.

Lo que NO hace: pronostico. La tabla tiene dos eventos, asi que una pregunta por
otro dia no se contesta con esto y tiene que seguir yendo al LLM. Y si la tabla
esta vencida, devuelve vacio en vez de afirmar una tendencia: la gente usa el
dato para cruzar el rio.

Vive en un modulo propio, como niveles_agua y mareas_frescura, porque lo usan
deltix_funciones (Telegram) y web_app (Flask), que no se importan entre si.
"""

import os
from datetime import datetime

from hora_local import ahora
from niveles_agua import frase
from mareas_frescura import BASE_PATH, tabla_vencida

PLEAMAR = "PLEAMAR"
BAJAMAR = "BAJAMAR"


def _lineas():
    try:
        with open(os.path.join(BASE_PATH, "table_data.txt"), 'r', encoding='utf-8') as f:
            return f.read().splitlines()
    except Exception:
        return []


def estacion():
    """Nombre de la estacion, que es la primera linea de la tabla."""
    lineas = _lineas()
    return lineas[0].strip().title() if lineas else ""


def mareas():
    """[(tipo, cuando, altura)] de la tabla, ordenadas por fecha y hora.

    `cuando` es un datetime naive en hora local, igual que ahora(). Las filas sin
    dato vienen con '---' y se saltean, que es lo mismo que hace format_hidrografia.
    """
    filas = []
    for linea in _lineas()[2:]:
        partes = linea.strip().split('\t')
        if len(partes) < 4:
            continue
        tipo, hora, altura, fecha = (p.strip() for p in partes[:4])
        if not hora or hora.strip('-') == '' or not fecha or fecha.strip('-') == '':
            continue
        try:
            cuando = datetime.strptime("%s %s" % (fecha, hora), "%d/%m/%Y %H:%M")
        except ValueError:
            continue
        filas.append((tipo.upper(), cuando, altura))
    return sorted(filas, key=lambda f: f[1])


def proximas(referencia=None):
    """Las mareas de la tabla que todavia no pasaron, en orden."""
    ref = referencia or ahora()
    return [f for f in mareas() if f[1] > ref]


def tendencia(referencia=None):
    """'subiendo', 'bajando', o None si la tabla no alcanza para decirlo.

    Si la proxima marea es la pleamar, el agua esta subiendo hacia ella; si es la
    bajamar, bajando.
    """
    siguientes = proximas(referencia)
    if not siguientes:
        return None
    tipo = siguientes[0][0]
    if tipo == PLEAMAR:
        return "subiendo"
    if tipo == BAJAMAR:
        return "bajando"
    return None


def _falta(cuando, referencia):
    """'en 2 h 10 min' / 'en 40 min' / '' si ya es la hora."""
    minutos = int((cuando - referencia).total_seconds() // 60)
    if minutos <= 0:
        return ""
    horas, minutos = divmod(minutos, 60)
    if horas and minutos:
        return "en %d h %d min" % (horas, minutos)
    if horas:
        return "en %d h" % horas
    return "en %d min" % minutos


def _renglon(tipo, cuando, altura, referencia=None):
    emoji = "🌊" if tipo == PLEAMAR else "⬇️"
    nivel = frase(altura)
    nivel = ", %s" % nivel if nivel else ""
    falta = _falta(cuando, referencia) if referencia else ""
    falta = " (%s)" % falta if falta else ""
    return "%s %s: %s hs%s — %s m%s" % (
        emoji, tipo.capitalize(), cuando.strftime("%H:%M"), falta, altura, nivel)


def resumen(referencia=None):
    """Respuesta lista para mandar, o '' si la tabla no da para contestar.

    Devuelve '' —y el que llama sigue al camino de antes— cuando la tabla esta
    vencida, cuando no tiene filas usables, o cuando sus dos mareas ya pasaron.
    """
    if tabla_vencida():
        return ""
    ref = referencia or ahora()
    siguientes = proximas(ref)
    if not siguientes:
        return ""
    hacia = tendencia(ref)
    if hacia is None:
        return ""

    flecha = "⬆️" if hacia == "subiendo" else "⬇️"
    partes = ["%s El río está %s" % (flecha, hacia), ""]
    partes.append(_renglon(*siguientes[0], referencia=ref))
    for tipo, cuando, altura in siguientes[1:2]:
        sigue = _renglon(tipo, cuando, altura).lstrip("🌊⬇️ ")
        partes.append("Después " + sigue[0].lower() + sigue[1:])
    donde = estacion()
    partes.append("")
    partes.append("Datos de Hidrografía Naval%s." % (" para %s" % donde if donde else ""))
    return "\n".join(partes)
