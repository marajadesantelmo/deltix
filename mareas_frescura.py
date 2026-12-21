# -*- coding: utf-8 -*-
"""
Frescura de los datos de mareas.

El scraper corre en el server y refresca marea.png, el grafico del INA. De ese
grafico sale la tabla de niveles (ver mareas_ina.py). Cuando el scraper se cae, o
el INA deja de publicar, quedan el ultimo grafico y la ultima tabla y el bot los
sigue sirviendo como si fueran de hoy. Ya paso: quedo el rastro en la linea
comentada de deltix_funciones.py que avisaba a mano que no habia pronostico, un
parche manual que despues se comento y nadie volvio a activar.

Esto detecta el caso para poder avisar en vez de afirmar un nivel vencido. La gente
usa el dato para cruzar el rio.

Hay dos señales distintas:
  - la tabla: vence cuando ya paso su ultima fila (el pronostico cubre unos 3 dias);
  - la imagen: se baja una vez por dia, y si el archivo tiene mas de 2 dias el
    grafico que se manda es viejo aunque la tabla todavia tenga filas por delante.

Vive en un modulo propio, como interislena_museo, porque lo usan deltix_funciones
(Telegram) y web_app (Flask), que no se importan entre si.
"""

import os
from hora_local import ahora, desde_timestamp
from mareas_ina import BASE_PATH, ultima_fila   # BASE_PATH lo importan otros modulos desde aca

# La imagen del INA se baja una vez por dia.
PNG_DIAS_TOLERANCIA = 2

SITIO_INA = "alerta.ina.gob.ar"


def dias_de_atraso_tabla():
    """Dias desde la ultima fila de la tabla. 0 = todavia hay pronostico por delante,
    None = no hay tabla."""
    ultima = ultima_fila()
    if ultima is None:
        return None
    return max(0, (ahora() - ultima).days)


def tabla_vencida():
    """True si hay tabla pero ya paso entera. Sin tabla no es 'vencida': no hay nada
    que avisar como viejo (el que llama dice que no tiene el dato)."""
    ultima = ultima_fila()
    return ultima is not None and ultima < ahora()


def dias_de_atraso_png():
    """Dias desde la ultima descarga de marea.png, o None si no esta el archivo."""
    try:
        mtime = os.path.getmtime(os.path.join(BASE_PATH, "marea.png"))
    except OSError:
        return None
    return max(0, (ahora() - desde_timestamp(mtime)).days)


def aviso_tabla_vieja():
    """Aviso para el usuario si la tabla esta vencida, o '' si esta al dia."""
    if not tabla_vencida():
        return ""
    return ("⚠️ Ojo: el último pronóstico que tengo es del %s hs y ya pasó. "
            "Puede estar desactualizado — confirmá en %s antes de salir."
            % (ultima_fila().strftime("%d/%m %H"), SITIO_INA))


def aviso_png_viejo():
    """Aviso para el usuario si marea.png quedo viejo, o '' si esta al dia."""
    atraso = dias_de_atraso_png()
    if atraso is None or atraso <= PNG_DIAS_TOLERANCIA:
        return ""
    return ("este gráfico se actualizó hace %d días — el INA puede estar sin "
            "publicar. Confirmá antes de salir." % atraso)


def instruccion_para_llm():
    """Instruccion extra para el LLM si la tabla esta vencida, o '' si no."""
    if not tabla_vencida():
        return ""
    return ("ATENCION: ese pronostico ya paso, no es de hoy (el ultimo dato es del %s hs). "
            "No afirmes esos niveles como si fueran de hoy: decile al usuario que el "
            "dato esta desactualizado y que confirme en %s."
            % (ultima_fila().strftime("%d/%m %H"), SITIO_INA))
