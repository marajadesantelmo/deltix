# -*- coding: utf-8 -*-
"""
aviso_envios.py — A quien pide mucho las mareas, contarle que hay envío diario.

En la web, una persona pidió "mareas" 73 veces en dos semanas (unas 5 por día) y
en Telegram hay gente que escribe /mareas todos los días sin estar suscripta. El
envío diario por Telegram les ahorra la consulta.

"Pide mucho": en los últimos DIAS_VENTANA días, mareas en al menos DIAS_DISTINTOS
días distintos o al menos VECES pedidos. El aviso sale como mucho una vez por día
(eso lo lleva cada canal: la web en la sesión, Telegram en user_data).
"""

from datetime import timedelta

DIAS_VENTANA = 7
DIAS_DISTINTOS = 3
VECES = 5

ENLACE_BOT = "https://t.me/deltix_del_humedal_bot"

TEXTO_WEB = ("📲 ¿Sabías que hago envíos diarios de mareas por Telegram gratuitos? "
             "Entrá a %s y suscribite." % ENLACE_BOT)

TEXTO_TELEGRAM = ("📲 ¿Sabías que hago envíos diarios de mareas gratuitos? Escribí "
                  "/suscribirme y elegí «Mareas» (el gráfico) o «Mareas en texto», y te "
                  "llega todos los días sin tener que pedirlo.")


def pide_mucho(fechas, hoy):
    """fechas: días (date) en que pidió mareas, con repeticiones. hoy: date."""
    desde = hoy - timedelta(days=DIAS_VENTANA - 1)
    recientes = [f for f in fechas if desde <= f <= hoy]
    return len(set(recientes)) >= DIAS_DISTINTOS or len(recientes) >= VECES
