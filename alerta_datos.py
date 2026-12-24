# -*- coding: utf-8 -*-
"""
alerta_datos.py — Mail al equipo cuando los datos del bot quedan viejos.

Del 18 al 21/12 la API de Hidrografía Naval devolvió 403, el bot siguió mostrando
el pronóstico de días anteriores y nos enteramos por un usuario ("esta mandando
data vieja"). Esto revisa, cada vez que corre scraping.py (una vez por hora), que
cada fuente se haya actualizado, y si alguna no, manda un mail a MAIL_DESTINO
(mail_avisos.py, el mismo de las sugerencias de la web).

Para no llenar la casilla: un mail cuando una fuente se vence, un recordatorio cada
REPETIR_CADA_HORAS mientras siga vencida, y uno cuando vuelve a andar. El estado
(qué está vencido y cuándo se avisó) se guarda en alerta_datos_estado.json.
"""

import json
import os
from datetime import datetime, timedelta

import mail_avisos
from hora_local import ahora, desde_timestamp
from mareas_ina import BASE_PATH, ultima_fila

ARCHIVO_ESTADO = os.path.join(BASE_PATH, 'alerta_datos_estado.json')

# scraping.py y get_weather.py corren cada hora: 4 horas sin cambios son 3 corridas
# seguidas que fallaron.
HORAS_ARCHIVO = 4
# El gráfico del INA cubre unos 3 días hacia adelante. Si a la tabla le quedan menos
# de 24 horas por delante, el INA dejó de publicar aunque el archivo se baje igual.
HORAS_TABLA_POR_DELANTE = 24
REPETIR_CADA_HORAS = 24


def _archivo_viejo(ruta):
    """Detalle del problema, o None si el archivo se actualizó hace menos de HORAS_ARCHIVO."""
    if not os.path.exists(ruta):
        return "no existe el archivo %s" % ruta
    cuando = desde_timestamp(os.path.getmtime(ruta))
    horas = (ahora() - cuando).total_seconds() / 3600
    if horas < HORAS_ARCHIVO:
        return None
    return "el archivo %s no se actualiza desde el %s (hace %d horas)" % (
        os.path.basename(ruta), cuando.strftime('%d/%m %H:%M'), horas)


def _tabla_corta():
    ultima = ultima_fila()
    if ultima is None:
        return "no hay tabla de niveles leída del gráfico"
    if ultima - ahora() >= timedelta(hours=HORAS_TABLA_POR_DELANTE):
        return None
    if ultima < ahora():
        return "la tabla de niveles está vencida: su última fila es del %s" % ultima.strftime('%d/%m %H hs')
    return ("a la tabla de niveles le quedan menos de %d horas (llega hasta el %s): "
            "el INA puede haber dejado de publicar" % (HORAS_TABLA_POR_DELANTE, ultima.strftime('%d/%m %H hs')))


# (clave, nombre para el mail, función que devuelve el problema o None, qué revisar)
FUENTES = [
    ('marea_png', 'Gráfico de mareas del INA',
     lambda: _archivo_viejo(os.path.join(BASE_PATH, 'marea.png')),
     'scraping.log, sección "Descargando imagen de mareas INA"'),
    ('tabla_ina', 'Tabla de niveles del INA (el texto de /mareas)', _tabla_corta,
     'scraping.log, sección "Leyendo la tabla de niveles"; y si el INA publica en alerta.ina.gob.ar'),
    ('windguru', 'Captura de WindGurú',
     lambda: _archivo_viejo(os.path.join(BASE_PATH, 'windguru.png')),
     'scraping.log, sección "Iniciando Selenium para WindGurú"'),
    ('clima', 'Pronóstico del clima',
     lambda: _archivo_viejo(os.path.join(BASE_PATH, 'rag', 'weather_data.json')),
     'la tarea programada get_weather.py'),
]


def _leer_estado():
    try:
        with open(ARCHIVO_ESTADO, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _guardar_estado(estado):
    with open(ARCHIVO_ESTADO, 'w', encoding='utf-8') as f:
        json.dump(estado, f, ensure_ascii=False, indent=1)


def revisar(enviar=mail_avisos.enviar_mail, momento=None):
    """Revisa las fuentes y manda los mails que correspondan. Devuelve los asuntos enviados."""
    momento = momento or ahora()
    estado = _leer_estado()
    vencidas, recuperadas = [], []
    for clave, nombre, problema_de, que_revisar in FUENTES:
        try:
            problema = problema_de()
        except Exception as e:          # que una fuente rota no frene a las demás
            problema = "no se pudo revisar (%s)" % e
        previo = estado.get(clave)
        if problema:
            ultimo_aviso = previo and previo.get('avisado')
            if not ultimo_aviso or momento - _fecha(ultimo_aviso) >= timedelta(hours=REPETIR_CADA_HORAS):
                vencidas.append((nombre, problema, que_revisar, bool(previo)))
                estado[clave] = {'desde': (previo or {}).get('desde', momento.isoformat()),
                                 'avisado': momento.isoformat()}
        elif previo:
            recuperadas.append((nombre, _fecha(previo['desde'])))
            estado.pop(clave)

    enviados = []
    if vencidas:
        asunto = "⚠️ Deltix: datos vencidos (%s)" % ', '.join(v[0] for v in vencidas)
        cuerpo = ["El bot está mostrando datos viejos de:", ""]
        for nombre, problema, que_revisar, recordatorio in vencidas:
            cuerpo.append("• %s%s: %s." % (nombre, " (sigue así)" if recordatorio else "", problema))
            cuerpo.append("  Qué revisar: %s." % que_revisar)
        cuerpo += ["", "Mientras tanto la gente recibe el último dato bueno. Te vuelvo a "
                   "avisar en %d horas si sigue igual, y cuando se arregle." % REPETIR_CADA_HORAS]
        enviar(asunto, "\n".join(cuerpo))
        enviados.append(asunto)
    if recuperadas:
        asunto = "✅ Deltix: volvieron a actualizarse (%s)" % ', '.join(r[0] for r in recuperadas)
        cuerpo = ["Se actualizaron de nuevo:", ""] + [
            "• %s (vencido desde el %s)." % (n, d.strftime('%d/%m %H:%M')) for n, d in recuperadas]
        enviar(asunto, "\n".join(cuerpo))
        enviados.append(asunto)
    _guardar_estado(estado)
    return enviados


def _fecha(iso):
    return datetime.fromisoformat(iso)


if __name__ == '__main__':
    print(revisar() or "Todo al día.")
