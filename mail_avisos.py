# -*- coding: utf-8 -*-
"""
mail_avisos.py — Avisos por mail al equipo de Deltix.

Es el mismo envío que usaba web_app.py para las sugerencias, los emprendimientos y
las solicitudes de datos, movido acá para que también lo use alerta_datos.py (que
corre desde scraping.py, sin la web).

MAIL_CUENTA es la cuenta de Gmail que envía (Gmail exige que el remitente sea la
misma cuenta que inicia sesión) y MAIL_DESTINO quien los recibe. Por defecto, los
dos son la cuenta de siempre.
"""

import os
import smtplib
from email.message import EmailMessage

try:
    from tokens import gmail_token
except ImportError:
    gmail_token = os.getenv('GMAIL_TOKEN', '')

MAIL_CUENTA = os.getenv('MAIL_CUENTA', 'marajadesantelmo@gmail.com')
MAIL_DESTINO = os.getenv('MAIL_DESTINO', MAIL_CUENTA)


def enviar_mail(asunto, cuerpo):
    """Manda un aviso a MAIL_DESTINO. Sin la clave de Gmail no intenta conectarse:
    antes lo intentaba igual y cada formulario tardaba un par de segundos en fallar."""
    if not gmail_token:
        print(f"[mail] Sin GMAIL_TOKEN, no se envía: {asunto}", flush=True)
        return False
    msg = EmailMessage()
    msg['From'] = MAIL_CUENTA
    msg['To'] = MAIL_DESTINO
    msg['Subject'] = asunto
    msg.set_content(cuerpo)
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as server:
        server.starttls()
        server.login(MAIL_CUENTA, gmail_token)
        server.send_message(msg)
    return True
