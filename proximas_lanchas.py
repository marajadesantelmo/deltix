# -*- coding: utf-8 -*-
"""
Próximas lanchas colectivas que pasan cerca de un punto.

Cruza tres cosas:
  - la ubicación del dispositivo (latitud y longitud),
  - la fecha y la hora: tipo de día (hábil, sábado, domingo o feriado) y
    temporada (época escolar para Líneas Delta, invierno o verano para Interisleña),
  - los horarios de colectivas/horarios_lanchas.json, que dan la hora de salida
    o de llegada en la terminal (Tigre o Escobar), no la de cada muelle.

La hora de paso por el punto se estima con la distancia por el agua desde la
terminal (colectivas/red_lanchas.json, armado con OpenStreetMap por
scripts/construir_red_lanchas.py) y una velocidad calibrada con tiempos que
publican las empresas (Tigre–Museo Sarmiento en 30 min, Tigre–Paraná y La Serna
en unos 72, los viajes de la 455 desde Escobar):
  - los primeros 4,5 km a unos 9 km/h, porque cerca de la terminal las paradas son seguidas,
  - el resto a unos 24 km/h.
Es una estimación: la marea, el clima y la cantidad de gente que sube o baja la
mueven. Por eso cada paso lleva un margen que crece con la distancia.

Uso:
    from proximas_lanchas import proximas_lanchas, texto_proximas_lanchas
    texto_proximas_lanchas(-34.3830, -58.5768)          # ahora, en el Museo Sarmiento
    proximas_lanchas(lat, lon, momento=datetime(...))   # datos para armar otra respuesta
"""

import json
import math
import statistics
import os
import re
import unicodedata
from datetime import date, datetime, timedelta

from hora_local import ARGENTINA, ahora
import interislena_museo

BASE = os.path.dirname(os.path.abspath(__file__))
ARCHIVO_HORARIOS = os.path.join(BASE, 'colectivas', 'horarios_lanchas.json')
ARCHIVO_RED = os.path.join(BASE, 'colectivas', 'red_lanchas.json')
ARCHIVO_CALENDARIO = os.path.join(BASE, 'colectivas', 'calendario_lanchas.json')

# Modelo de velocidad (ver docstring del módulo).
TRAMO_LENTO_KM = 4.5
VELOCIDAD_LENTA_KMH = 9.0
VELOCIDAD_KMH = 24.0

RADIO_M = 600              # distancia máxima entre el usuario y el recorrido (se puede cambiar por consulta)
RADIO_TERMINAL_M = 400     # a esta distancia de la terminal se muestran las salidas
DISTANCIA_A_MOSTRAR_M = 300  # si la lancha pasa más lejos que esto, la respuesta dice a cuánto
TOLERANCIA_DURACION = 1.15  # un punto más lejos que la duración del viaje no está en el recorrido

# Muelle del Museo Sarmiento. Ahí Interisleña tiene un cartel con los horarios
# reales de paso (ver interislena_museo.py): a menos de RADIO_MUSEO_M se usan esos
# en vez de estimarlos desde Tigre. La estimación daba la vuelta 6 a 16 minutos
# más tarde que el cartel, y sumaba lanchas que el cartel no tiene.
MUSEO_SARMIENTO = (-34.3830, -58.5768)
RADIO_MUSEO_M = 300


# La vuelta de Cruz Colorada / Espera no figura en el cartel: de lunes a viernes
# llega a Tigre 7:00 y 12:00 y ningún horario del cartel le corresponde. En el
# Museo no se muestra. (La ida sí para: sus salidas 9:00, 15:00, 18:30 y 21:00
# están todas en el cartel.)
VUELTAS_SIN_PARADA_EN_MUSEO = ('Cruz Colorada',)

# Para calibrar: el paso por el Museo que le corresponde a una llegada a Tigre es
# el último del cartel entre estos minutos antes.
_MUSEO_A_TIGRE_MIN = (25, 55)
_calibracion = None


def _minutos_hhmm(h):
    hora, minuto = h.split(':')
    return int(hora) * 60 + int(minuto)


def _calibracion_museo():
    """Cuánto tarda cada recorrido de Interisleña del Museo a Tigre según el cartel.

    El cartel ("A TIGRE") es lo que la gente del lugar sabe que pasa, y vale de lunes
    a viernes. A cada llegada a Tigre de lunes a viernes se le asigna su paso del
    cartel. Devuelve:
      'paso': {minuto de llegada: minuto de paso del cartel},
      'viaje': {destino del recorrido: mediana de minutos Museo → Tigre},
      'general': mediana de todos (40 min).
    Con eso se corrigen los sábados, domingos y feriados (ver _paso_museo_finde).
    """
    global _calibracion
    if _calibracion is None:
        cartel = [_minutos_hhmm(h) for h in interislena_museo.A_TIGRE]
        desde, hasta = _MUSEO_A_TIGRE_MIN
        paso, viajes = {}, {}
        for sv in _cargar()['horarios']['servicios']:
            if sv['linea'] != 'interislena' or sv['sentido'] != 'vuelta':
                continue
            dias = ATAJOS_DIAS[sv['dias']] if isinstance(sv['dias'], str) else sv['dias']
            if not set(dias) & set(DIAS[:5]):
                continue
            for h in sv.get('horas') or []:
                llegada = _minutos_hhmm(h)
                candidatos = [c for c in cartel if desde <= llegada - c <= hasta]
                if candidatos:
                    paso[llegada] = max(candidatos)
                    viajes.setdefault(sv['destino'], []).append(llegada - max(candidatos))
        todos = [v for lista in viajes.values() for v in lista]
        _calibracion = {'paso': paso,
                        'viaje': {k: statistics.median(v) for k, v in viajes.items()},
                        'general': statistics.median(todos) if todos else interislena_museo.VIAJE_MINUTOS}
    return _calibracion


def _paso_museo_finde(fecha, hora_terminal, destinos):
    """Paso por el Museo de una vuelta de fin de semana o feriado, calibrado con el
    cartel: si llega a Tigre a la misma hora que una de lunes a viernes, el paso es el
    del cartel; si no, la llegada menos lo que tardan esos recorridos según el cartel.

    destinos: todos los recorridos que llegan a Tigre a esa hora ese día. Llegan en la
    misma lancha, así que se usa una sola demora (la mediana) y salen juntos.
    """
    c = _calibracion_museo()
    llegada = hora_terminal.hour * 60 + hora_terminal.minute
    minuto = c['paso'].get(llegada)
    if minuto is not None:
        return datetime(fecha.year, fecha.month, fecha.day) + timedelta(minutes=minuto)
    viajes = [c['viaje'][d] for d in destinos if d in c['viaje']] or [c['general']]
    return hora_terminal - timedelta(minutes=round(statistics.median(viajes)))


def _rige_cartel_museo(codigo_dia):
    """El cartel dice "DÍAS DE SEMANA": se usa de lunes a viernes. Sábados, domingos
    y feriados (código 'do') siguen con la estimación, que usa los horarios de fin de
    semana: con el cartel el domingo aparecían lanchas a las 5:50 y 6:50 cuando la
    primera llega a Tigre 7:30, y el sábado salía la mitad de las lanchas."""
    return codigo_dia not in ('sa', 'do')

DIAS = ['lu', 'ma', 'mi', 'ju', 'vi', 'sa', 'do']
NOMBRE_DIA = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']
ATAJOS_DIAS = {'lv': DIAS[:5], 'sd': ['sa', 'do'], 'sa': ['sa'], 'do': ['do'], 'todos': DIAS}

_datos = None


def _cargar():
    """Lee los tres archivos una sola vez y arma índices para buscar rápido."""
    global _datos
    if _datos is None:
        with open(ARCHIVO_HORARIOS, encoding='utf-8') as f:
            horarios = json.load(f)
        with open(ARCHIVO_RED, encoding='utf-8') as f:
            red = json.load(f)
        with open(ARCHIVO_CALENDARIO, encoding='utf-8') as f:
            calendario = json.load(f)
        recorridos = {}
        for clave, r in red['recorridos'].items():
            puntos = r['puntos']
            recorridos[clave] = {
                'puntos': puntos,
                # recuadro del recorrido, para descartarlo sin mirar punto por punto
                'caja': (min(p[0] for p in puntos), max(p[0] for p in puntos),
                         min(p[1] for p in puntos), max(p[1] for p in puntos)),
            }
        feriados = {}
        for lista in calendario.get('feriados', {}).values():
            for f in lista:
                feriados[f['fecha']] = f
        _datos = {'horarios': horarios, 'rios': red['rios'], 'recorridos': recorridos,
                  'feriados': feriados, 'escolar': calendario.get('calendario_escolar', {})}
    return _datos


# ── Calendario ──────────────────────────────────────────────────────────────

def tipo_de_dia(fecha):
    """Qué horarios rigen en una fecha.

    Devuelve {'codigo': 'lu'…'do', 'tipo': 'hábil'|'sábado'|'domingo'|'feriado',
    'feriado': nombre o None, 'puente': bool}. Los feriados y los días no
    laborables con fines turísticos (puentes) usan los horarios de domingo.
    """
    feriado = _cargar()['feriados'].get(fecha.isoformat())
    if feriado:
        return {'codigo': 'do', 'tipo': 'feriado', 'feriado': feriado['nombre'],
                'puente': feriado.get('tipo') == 'puente'}
    codigo = DIAS[fecha.weekday()]
    tipo = 'sábado' if codigo == 'sa' else 'domingo' if codigo == 'do' else 'hábil'
    return {'codigo': codigo, 'tipo': tipo, 'feriado': None, 'puente': False}


def _ciclo_lectivo(anio):
    """Inicio, fin y receso de invierno de las clases en la Provincia.

    Si el año no está cargado en calendario_lanchas.json se aproxima: primer día
    hábil de marzo, 20 de diciembre y las dos semanas desde el tercer lunes de julio.
    """
    c = _cargar()['escolar'].get(str(anio))
    if c:
        receso = c.get('receso_invierno') or [None, None]
        return (date.fromisoformat(c['inicio']), date.fromisoformat(c['fin']),
                date.fromisoformat(receso[0]) if receso[0] else None,
                date.fromisoformat(receso[1]) if receso[1] else None)
    inicio = date(anio, 3, 1)
    while inicio.weekday() >= 5:
        inicio += timedelta(days=1)
    julio = date(anio, 7, 1)
    tercer_lunes = julio + timedelta(days=(7 - julio.weekday()) % 7 + 14)
    return inicio, date(anio, 12, 20), tercer_lunes, tercer_lunes + timedelta(days=11)


def temporadas(fecha):
    """Temporadas que rigen en la fecha: {'escolar' o 'no_escolar', 'invierno' o 'verano'}."""
    inicio, fin, receso_desde, receso_hasta = _ciclo_lectivo(fecha.year)
    verano = fecha < inicio or fecha > fin
    receso = receso_desde is not None and receso_desde <= fecha <= receso_hasta
    return {'no_escolar' if verano or receso else 'escolar', 'verano' if verano else 'invierno'}


def _corre(servicio, codigo_dia, temporadas_del_dia):
    dias = servicio['dias']
    dias = ATAJOS_DIAS[dias] if isinstance(dias, str) else dias
    if codigo_dia not in dias:
        return False
    temporada = servicio.get('temporada')
    return temporada is None or temporada in temporadas_del_dia


# ── Geometría ───────────────────────────────────────────────────────────────

def _metros(lat1, lon1, lat2, lon2):
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371000.0 * math.hypot(x, y)


def minutos_de_viaje(km):
    """Minutos que tarda una lancha en recorrer km por el agua desde la terminal."""
    if km <= TRAMO_LENTO_KM:
        return km / VELOCIDAD_LENTA_KMH * 60
    return TRAMO_LENTO_KM / VELOCIDAD_LENTA_KMH * 60 + (km - TRAMO_LENTO_KM) / VELOCIDAD_KMH * 60


def _recorridos_cercanos(lat, lon, radio_m):
    """Para cada recorrido que pasa a menos de radio_m: (metros, km desde la terminal, río)."""
    d = _cargar()
    margen = radio_m / 111000.0
    cercanos = {}
    for clave, r in d['recorridos'].items():
        sur, norte, oeste, este = r['caja']
        if not (sur - margen <= lat <= norte + margen and oeste - margen * 1.3 <= lon <= este + margen * 1.3):
            continue
        mejor = None
        for p in r['puntos']:
            m = _metros(lat, lon, p[0], p[1])
            if m <= radio_m and (mejor is None or m < mejor[0]):
                mejor = (m, p[2], d['rios'][p[3]])
        if mejor:
            cercanos[clave] = mejor
    return cercanos


def puntos_de_recorrido(clave):
    """Puntos [lat, lon, km, río] de un recorrido de red_lanchas.json."""
    return _cargar()['recorridos'][clave]['puntos']


def terminales():
    """Terminales de los horarios: {clave: {'nombre', 'lat', 'lon', ...}}."""
    return _cargar()['horarios']['terminales']


def _clave(terminal, servicio):
    clave = terminal + '|' + '|'.join(servicio['recorrido'])
    hasta = servicio.get('hasta')
    return clave + (f'>{hasta[0]},{hasta[1]}' if hasta else '')


def _hora(fecha, hhmm):
    h, m = hhmm.split(':')
    return datetime(fecha.year, fecha.month, fecha.day) + timedelta(hours=int(h), minutes=int(m))


# ── Función principal ──────────────────────────────────────────────────────

def proximas_lanchas(lat, lon, momento=None, cantidad=6, radio_m=RADIO_M, horizonte_horas=None, sentido=None):
    """Próximas lanchas que pasan cerca de (lat, lon) a partir de momento.

    momento: datetime; si trae zona horaria se pasa a hora argentina. Por defecto, ahora.
    radio_m: hasta qué distancia del punto se buscan recorridos. Con radios grandes
    entran lanchas que pasan por otro río o arroyo; cada pasada dice a cuántos metros.
    sentido: 'ida' (de la terminal a las islas), 'vuelta' (de las islas a la terminal)
    o None para los dos. Con un solo sentido se mira más adelante (18 horas en vez
    de 12), para que de noche aparezca la primera lancha de la mañana.
    Devuelve un dict con:
      'momento', 'radio_m', 'sentido', 'dia' (lo que devuelve tipo_de_dia), 'temporadas',
      'terminal': clave de la terminal si el punto está en una (tigre, escobar) o None,
      'rio': cauce más cercano por el que pasan lanchas, 'distancia_m' al recorrido,
      'pasadas': lista ordenada de dicts con
          hora (datetime), estimada (False si es la hora del horario en la terminal),
          margen_min, minutos (que faltan), linea, empresa, numero, sentido ('ida' o
          'vuelta'), hora_terminal (salida o llegada en la terminal), terminal,
          destinos (lista de textos), distancia_m (del punto al recorrido de esa lancha),
          recorridos (claves en red_lanchas.json, para dibujarlos: ver mapa_lanchas.py),
      'avisos': textos para mostrar junto con los horarios.
    """
    d = _cargar()
    if horizonte_horas is None:
        horizonte_horas = 18 if sentido else 12
    if momento is None:
        momento = ahora()
    elif momento.tzinfo is not None:
        momento = momento.astimezone(ARGENTINA).replace(tzinfo=None)

    terminales = d['horarios']['terminales']
    en_terminal = next((t for t, v in terminales.items()
                        if _metros(lat, lon, v['lat'], v['lon']) <= RADIO_TERMINAL_M), None)
    cercanos = _recorridos_cercanos(lat, lon, radio_m)
    en_museo = _metros(lat, lon, *MUSEO_SARMIENTO) <= RADIO_MUSEO_M
    dia = tipo_de_dia(momento.date())
    resultado = {'momento': momento, 'radio_m': radio_m, 'sentido': sentido, 'dia': dia, 'temporadas': temporadas(momento.date()),
                 'terminal': en_terminal, 'rio': None, 'distancia_m': None, 'pasadas': [], 'avisos': []}
    if not cercanos:
        return resultado
    distancia, _, rio = min(cercanos.values())
    resultado['rio'], resultado['distancia_m'] = rio, round(distancia)

    pasadas = {}
    lineas_usadas = set()
    for dias_despues in (0, 1):            # hoy y, si hace falta, mañana temprano
        fecha = momento.date() + timedelta(days=dias_despues)
        codigo = tipo_de_dia(fecha)['codigo']
        temps = temporadas(fecha)
        # Recorridos de Interisleña que llegan a Tigre a cada hora (para el Museo)
        llegan = {}
        for sv in d['horarios']['servicios']:
            if (sv['linea'] == 'interislena' and sv['sentido'] == 'vuelta' and _corre(sv, codigo, temps)
                    and not any(x in sv['destino'] for x in VUELTAS_SIN_PARADA_EN_MUSEO)):
                for h in sv.get('horas') or []:
                    llegan.setdefault(h, []).append(sv['destino'])
        for s in d['horarios']['servicios']:
            if not _corre(s, codigo, temps) or (sentido and s['sentido'] != sentido):
                continue
            museo = en_museo and s['linea'] == 'interislena'
            if museo and _rige_cartel_museo(codigo):
                continue            # en el Museo manda el cartel (ver _pasadas_museo)
            if museo and s['sentido'] == 'vuelta' and any(x in s['destino'] for x in VUELTAS_SIN_PARADA_EN_MUSEO):
                continue
            linea = d['horarios']['lineas'][s['linea']]
            cerca = cercanos.get(_clave(linea['terminal'], s))
            if not cerca:
                continue
            km = 0.0 if en_terminal == linea['terminal'] else cerca[1]
            viaje = minutos_de_viaje(km)
            llegadas = s.get('horas') or [None] * len(s['salidas'])
            salidas = s.get('salidas') or [None] * len(llegadas)
            for hhmm, sale in zip(llegadas, salidas):
                if s['sentido'] == 'ida':
                    duracion = s['duracion']
                    hora_terminal = _hora(fecha, hhmm)
                    paso = hora_terminal + timedelta(minutes=viaje)
                else:
                    salida = _hora(fecha, sale) if sale else None
                    hora_terminal = _hora(fecha, hhmm) if hhmm else salida + timedelta(minutes=s['duracion'])
                    duracion = (hora_terminal - salida).total_seconds() / 60 if salida else s['duracion']
                    paso = hora_terminal - timedelta(minutes=viaje)
                    if museo:       # fin de semana en el Museo: calibrado con el cartel
                        paso = _paso_museo_finde(fecha, hora_terminal, llegan.get(hhmm) or [s['destino']])
                if viaje > duracion * TOLERANCIA_DURACION + 5:
                    continue        # el punto queda más allá de donde llega esta lancha
                margen = 5 * round((5 + 0.15 * viaje) / 5)
                if paso + timedelta(minutes=margen) < momento or paso > momento + timedelta(hours=horizonte_horas):
                    continue
                clave = (s['linea'], s['sentido'], paso.replace(second=0, microsecond=0))
                p = pasadas.setdefault(clave, {
                    'hora': paso, 'margen_min': margen, 'estimada': viaje > 0,
                    'minutos': max(0, round((paso - momento).total_seconds() / 60)),
                    'linea': s['linea'], 'empresa': linea['nombre'], 'numero': linea['numero'],
                    'sentido': s['sentido'], 'hora_terminal': hora_terminal,
                    'terminal': terminales[linea['terminal']]['nombre'], 'destinos': [],
                    'distancia_m': round(cerca[0]), 'recorridos': []})
                if s['destino'] not in p['destinos']:
                    p['destinos'].append(s['destino'])
                p['distancia_m'] = min(p['distancia_m'], round(cerca[0]))
                if _clave(linea['terminal'], s) not in p['recorridos']:
                    p['recorridos'].append(_clave(linea['terminal'], s))
                lineas_usadas.add(s['linea'])

    if en_museo:
        for p in _pasadas_museo(momento, horizonte_horas, sentido, cercanos):
            pasadas[('museo', p['sentido'], p['hora'])] = p

    resultado['pasadas'] = sorted(pasadas.values(), key=lambda p: p['hora'])[:cantidad]
    resultado['avisos'] = _avisos(dia, resultado['temporadas'], {p['linea'] for p in resultado['pasadas']})
    if any(p.get('cartel_museo') for p in resultado['pasadas']):
        resultado['avisos'] = [a for a in resultado['avisos'] if 'Interisleña' not in a]
        resultado['avisos'].insert(0, 'Interisleña: horarios del cartel del muelle del Museo Sarmiento.')
    elif en_museo and any(p['linea'] == 'interislena' and p['sentido'] == 'vuelta' for p in resultado['pasadas']):
        resultado['avisos'].insert(0, 'Interisleña hacia Tigre: horas de paso corregidas con el cartel '
                                      'del Museo de lunes a viernes.')
    return resultado


def _pasadas_museo(momento, horizonte_horas, sentido, cercanos):
    """Pasadas de Interisleña por el muelle del Museo según su cartel.

    Vuelta: la columna "A TIGRE" son las horas de paso por el Museo, iguales todos
    los días, así que no son estimadas. Ida: las salidas de Tigre de la columna
    "DE TIGRE" (recortadas el fin de semana) más el viaje de unos 30 minutos.
    """
    d = _cargar()['horarios']
    linea = d['lineas']['interislena']
    terminal = d['terminales'][linea['terminal']]['nombre']
    # Para el mapa: los recorridos de Interisleña que pasan por acá
    claves = [k for k in cercanos if any(k == _clave(linea['terminal'], s) for s in d['servicios']
                                         if s['linea'] == 'interislena')]
    distancia = round(min((cercanos[k][0] for k in claves), default=0))
    viaje = interislena_museo.VIAJE_MINUTOS
    salida = []
    for dias_despues in (0, 1):
        fecha = momento.date() + timedelta(days=dias_despues)
        if not _rige_cartel_museo(tipo_de_dia(fecha)['codigo']):
            continue
        if sentido in (None, 'ida'):
            for h in interislena_museo.de_tigre('semana'):
                sale = _hora(fecha, h)
                salida.append(('ida', sale + timedelta(minutes=viaje), sale, True))
        if sentido in (None, 'vuelta'):
            for h in interislena_museo.A_TIGRE:
                paso = _hora(fecha, h)
                salida.append(('vuelta', paso, paso + timedelta(minutes=viaje), False))
    pasadas = []
    for sentido_p, paso, hora_terminal, estimada in salida:
        margen = 5 if estimada else 0
        if paso + timedelta(minutes=margen) < momento or paso > momento + timedelta(hours=horizonte_horas):
            continue
        pasadas.append({
            'hora': paso, 'margen_min': margen, 'estimada': estimada,
            'minutos': max(0, round((paso - momento).total_seconds() / 60)),
            'linea': 'interislena', 'empresa': linea['nombre'], 'numero': linea['numero'],
            'sentido': sentido_p, 'hora_terminal': hora_terminal, 'terminal': terminal,
            'destinos': ['Cartel del Museo Sarmiento (pasan todos los recorridos)'],
            'distancia_m': distancia, 'recorridos': claves, 'cartel_museo': True})
    return pasadas


def _avisos(dia, temps, lineas):
    avisos = []
    if dia['puente']:
        avisos.append('Hoy es día no laborable: se toman los horarios de domingo y feriados, y pueden cambiar.')
    if 'verano' in temps and 'interislena' in lineas:
        avisos.append('En verano Interisleña puede tener otros horarios: de varios recorridos solo están los de invierno.')
    if 'pfluger' in lineas:
        avisos.append('Los horarios de la 455 (Pfluger, desde Escobar) son de 2024.')
    return avisos


# ── Texto para el bot ──────────────────────────────────────────────────────

def _sentido(p, sentido_elegido=None, varias_terminales=False):
    """Sentido de una pasada. Si la persona eligió el sentido, va en el encabezado y
    acá queda solo la hora en la terminal (con la terminal si hay más de una)."""
    if sentido_elegido:
        terminal = f" {'de' if p['sentido'] == 'ida' else 'a'} {_corto(p['terminal'])}" if varias_terminales else ""
        verbo = 'sale' if p['sentido'] == 'ida' else 'llega'
        return f"({verbo}{terminal} {p['hora_terminal']:%H:%M})"
    if p['sentido'] == 'ida':
        return f"hacia las islas (sale de {_corto(p['terminal'])} {p['hora_terminal']:%H:%M})"
    return f"hacia {_corto(p['terminal'])} (llega {p['hora_terminal']:%H:%M})"


def _corto(nombre_terminal):
    return 'Escobar' if 'Escobar' in nombre_terminal else 'Tigre'


def distancia_texto(metros):
    """850 → '850 m'; 1250 → '1,2 km' (redondeo a par, igual que en la página de prueba)."""
    if metros < 1000:
        return f"{metros} m"
    decimas = round(metros / 100)
    return f"{decimas // 10},{decimas % 10} km"


# ── Radio de búsqueda, botones y pedidos escritos (los usan la web y Telegram) ──

RADIOS = [600, 1000, 2000, 3000]          # los que ofrecen los botones de ampliar
# Antes de calcular se pregunta para dónde va la persona; cada respuesta muestra un
# solo sentido y ofrece el otro con su botón.
BOTON_IDA = "🏝️ De Tigre a la isla"
BOTON_VUELTA = "🏙️ De la isla a Tigre"
PREGUNTA_SENTIDO = "¿Para dónde vas? 🚤"


def sentido_del_boton(texto):
    """'ida' o 'vuelta' según el botón de sentido tocado, o None."""
    t = (texto or '').strip()
    return 'ida' if t == BOTON_IDA else 'vuelta' if t == BOTON_VUELTA else None


def boton_otro_sentido(sentido):
    """El botón para ver el otro sentido después de una respuesta (lista vacía sin sentido)."""
    return {'ida': [BOTON_VUELTA], 'vuelta': [BOTON_IDA]}.get(sentido, [])
# Un lugar sirve como muelle favorito si pasa algún recorrido de colectiva a esta
# distancia. Si no, en vez de ofrecer guardarlo se ofrece buscar el muelle en el mapa.
RADIO_PARA_GUARDAR_M = 1000
BOTON_BUSCAR_EN_MAPA = "🔎 Buscar mi muelle en el mapa"


def hay_recorridos_cerca(lat, lon, radio_m=RADIO_PARA_GUARDAR_M):
    """True si algún recorrido de lancha colectiva pasa a menos de radio_m del punto."""
    _cargar()
    return bool(_recorridos_cercanos(lat, lon, radio_m))
# Muelles favoritos (solo en la web). Desde un muelle se busca más cerca: el muelle
# está sobre el río, y con 600 m entran lanchas que pasan por otro río o arroyo.
RADIO_MUELLE_M = 200
BOTON_MIS_MUELLES = "⭐ Mis muelles"       # abre la ventana donde se marcan
VIGENCIA_UBICACION_MIN = 10               # "Ampliar" reusa la ubicación si no es más vieja
PRECISION_A_AVISAR_M = 300                # GPS con más margen que esto: se avisa
_RADIO_EN_TEXTO_RE = re.compile(r'(\d+(?:[.,]\d+)?)\s*(km|m)\b')
# "hay lanchas cerca mío?", "qué colectiva pasa cerca de mi ubicación", sobre el
# texto sin acentos y en minúsculas. Exige "cerca mío/de mí/de acá" o "mi
# ubicación": "la lancha que pasa cerca del museo" es otra pregunta.
# También "calcular horario interisleña" o "a qué hora pasa por mi muelle": así lo
# escribió gente que había visto el botón "📍 Calcular horario…" y no lo encontraba.
_PIDE_LANCHAS_CERCA_RE = re.compile(
    r'\b(lanchas?|colectivas?)\b.*\b(cerca (mio|mia|de mi|de aca|de donde estoy)|donde estoy|mi ubicacion)\b'
    r'|\bcalcul\w*\b.*\b(horarios?|lanchas?|colectivas?|muelle)\b'
    r'|\bpor mi muelle\b')


def radio_texto(metros):
    """Para los botones: 600 → '600 m', 1000 → '1 km', 1500 → '1,5 km'."""
    if metros < 1000:
        return f"{metros} m"
    return f"{metros // 1000} km" if metros % 1000 == 0 else distancia_texto(metros)


def radio_en_texto(texto):
    """Radio que dice un botón ('📏 Ampliar a 1 km' → 1000), o None. Entre 100 m y 5 km."""
    m = _RADIO_EN_TEXTO_RE.search(texto or '')
    if not m:
        return None
    valor = float(m.group(1).replace(',', '.')) * (1000 if m.group(2) == 'km' else 1)
    return int(valor) if 100 <= valor <= 5000 else None


def botones_radio(radio, hay_recorridos, base=RADIO_M):
    """Botones para cambiar el radio después de una respuesta.

    base: el radio de partida, al que vuelve "Volver a" (RADIO_MUELLE_M desde un muelle).
    """
    siguiente = next((x for x in RADIOS if x > radio), None)
    botones = [f"📏 Ampliar a {radio_texto(siguiente)}"] if siguiente else []
    if hay_recorridos and radio > base:
        botones.append(f"📏 Volver a {radio_texto(base)}")
    return botones


def aviso_precision(precision_m):
    """Línea para sumar a la respuesta si el GPS da una ubicación con mucho margen."""
    if not precision_m or precision_m <= PRECISION_A_AVISAR_M:
        return ""
    return (f"\n📡 Tu ubicación es aproximada (±{distancia_texto(round(precision_m))}): "
            "alguna de estas lanchas puede quedarte más lejos.")


def pide_lanchas_cerca(texto):
    """True si un mensaje escrito pide las lanchas que pasan cerca de quien escribe."""
    t = unicodedata.normalize('NFD', (texto or '').lower()).encode('ascii', 'ignore').decode('ascii')
    return bool(_PIDE_LANCHAS_CERCA_RE.search(t))


def texto_proximas_lanchas(lat, lon, momento=None, cantidad=6, radio_m=RADIO_M, sentido=None):
    """Respuesta lista para mandar: próximas lanchas cerca del punto, con avisos."""
    return texto_de_resultado(proximas_lanchas(lat, lon, momento=momento, cantidad=cantidad,
                                               radio_m=radio_m, sentido=sentido))


def texto_de_resultado(r, muelle=None):
    """Arma la respuesta a partir de lo que devolvió proximas_lanchas().

    muelle: nombre del muelle favorito cuando la consulta se hizo desde uno de los
    muelles que la persona guardó en la web, en vez de desde su ubicación.
    """
    dia = r['dia']
    cuando = f"{NOMBRE_DIA[r['momento'].weekday()]} {r['momento']:%d/%m %H:%M}"

    if r['rio'] is None and muelle:
        return ("🛥️ No encontré recorridos de lanchas colectivas a menos de "
                f"{distancia_texto(r['radio_m'])} de tu muelle «{muelle}».\n"
                f"Puede que haya quedado marcado lejos del río: fijate en «{BOTON_MIS_MUELLES}» que "
                "esté sobre la orilla, o mirá los horarios completos de cada línea.")
    if r['rio'] is None:
        return ("🛥️ No encontré recorridos de lanchas colectivas a menos de "
                f"{distancia_texto(r['radio_m'])} de tu ubicación.\n"
                "Si estás en una isla, probá desde el muelle o mirá los horarios completos de cada línea.")

    # Con un sentido elegido, la dirección va una sola vez, en el encabezado
    sentido = r.get('sentido')
    terminales_usadas = sorted({_corto(p['terminal']) for p in r['pasadas']}) or ['Tigre']
    varias = len(terminales_usadas) > 1
    lugar = ' y '.join(terminales_usadas)
    direccion = {'ida': f" de {lugar} a las islas", 'vuelta': f" hacia {lugar}"}.get(sentido, "")
    if r['terminal']:
        nombre = _cargar()['horarios']['terminales'][r['terminal']]['nombre']
        que = {'ida': "Próximas salidas hacia las islas",
               'vuelta': f"Próximas lanchas{direccion}"}.get(sentido, "Próximas lanchas")
        encabezado = f"{que} en {nombre} · {cuando}"
    elif muelle:
        encabezado = f"Próximas lanchas{direccion} por tu muelle «{muelle}» · {r['rio']} · {cuando}"
    else:
        encabezado = f"Próximas lanchas{direccion} cerca de vos · {r['rio']} · {cuando}"
    lineas = [encabezado]
    if r.get('ampliado_desde'):
        donde = f"de tu muelle «{muelle}»" if muelle else "de tu ubicación"
        lineas.append(f"📏 A menos de {distancia_texto(r['ampliado_desde'])} {donde} no pasa ninguna "
                      f"lancha: busqué hasta {distancia_texto(r['radio_m'])}.")
    if dia['feriado']:
        lineas.append(f"Feriado ({dia['feriado']}): horarios de domingo.")
    lineas.append("")

    if not r['pasadas']:
        hacia = {'ida': ' hacia las islas', 'vuelta': ' hacia la terminal'}.get(r.get('sentido'), '')
        lineas.append(f"No hay lanchas{hacia} en las próximas horas según los horarios cargados.")
    for p in r['pasadas']:
        if p['minutos'] == 0:
            falta = ' (ahora)' if not p['estimada'] else ' (pasando ahora)'
        else:
            falta = f" (en {p['minutos']} min)" if p['minutos'] < 60 else ""
        if sentido and not p['estimada']:
            detalle = ""            # en su terminal, la hora ya es la de salida o llegada
        else:
            detalle = " " + _sentido(p, sentido, varias)
        lineas.append(f"• {p['hora']:%H:%M}{falta} {p['empresa']}{detalle}")
        lejos = (f" · pasa a {distancia_texto(p['distancia_m'])}"
                 if not r['terminal'] and p['distancia_m'] > DISTANCIA_A_MOSTRAR_M else "")
        lineas.append(f"{' / '.join(p['destinos'])}{lejos}")

    lineas.append("")
    lineas.extend(r['avisos'])
    telefonos = {f"{l['nombre']}: {l['telefono']}" for p in r['pasadas']
                 for k, l in _cargar()['horarios']['lineas'].items() if k == p['linea'] and l.get('telefono')}
    estimadas = "Las horas son estimadas. " if any(p['estimada'] for p in r['pasadas']) else ""
    lineas.append(estimadas + "Confirmá con la empresa." + (f" {', '.join(sorted(telefonos))}." if telefonos else ""))
    return "\n".join(lineas)


# ── Ampliar solo cuando desde un muelle no aparece nada ────────────────────
# Desde un muelle guardado se arranca en 200 m. Si el muelle quedó marcado un poco
# tierra adentro, a 200 m no hay ningún recorrido y la respuesta era "no encontré
# nada": la gente no tocaba "Ampliar" y se iba (pasó en la web la primera semana).
# Ahora, si en el radio de partida no hay ningún recorrido, se prueba con los
# radios siguientes hasta AMPLIAR_HASTA_M y la respuesta avisa que se amplió.
AMPLIAR_HASTA_M = 1000


def proximas_lanchas_ampliando(lat, lon, radio_m=RADIO_M, hasta_m=AMPLIAR_HASTA_M, **kwargs):
    """Como proximas_lanchas, pero si en radio_m no hay ningún recorrido prueba con
    radios más grandes, hasta hasta_m. Si amplió, el resultado trae 'ampliado_desde'
    con el radio original y 'radio_m' con el que encontró algo."""
    r = proximas_lanchas(lat, lon, radio_m=radio_m, **kwargs)
    if r['rio'] is not None:
        return r
    for radio in [x for x in RADIOS if radio_m < x <= hasta_m]:
        otro = proximas_lanchas(lat, lon, radio_m=radio, **kwargs)
        if otro['rio'] is not None:
            otro['ampliado_desde'] = radio_m
            return otro
    return r


def resumen_para_registro(r):
    """Para el log: separa "no hay recorrido cerca" de "hay recorrido pero no pasan
    lanchas", que antes se veían iguales ("0 lanchas")."""
    if r['rio'] is None:
        return f"sin recorrido a {r['radio_m']} m"
    ampliado = f" (ampliado desde {r['ampliado_desde']} m)" if r.get('ampliado_desde') else ""
    if not r['pasadas']:
        return f"recorrido a {r['distancia_m']} m pero 0 pasadas · radio {r['radio_m']} m{ampliado}"
    return f"radio {r['radio_m']} m{ampliado} · {len(r['pasadas'])} lanchas"


# ── Vuelta de Interisleña, como texto ──────────────────────────────────────
# Los horarios de vuelta son los de temporada de invierno de
# rag/interislena.txt ("VUELTA — LLEGADAS A TIGRE DESDE LAS ISLAS"), sacados del
# PDF colectivas/interislena_deep/Horarios-Interisleña-REGRESO-INVIERNO.pdf.
# Son horas de LLEGADA a Tigre, no de salida de la isla. De verano no hay vuelta
# publicada. Se arma desde horarios_lanchas.json para que la tabla, el cálculo
# por muelle y esta respuesta usen los mismos datos.
_DIAS_TEXTO = {'lv': 'L a V', 'sa': 'Sáb', 'do': 'Dom', 'sd': 'Sáb y Dom'}
_ABREV = {'lu': 'L', 'ma': 'Ma', 'mi': 'Mi', 'ju': 'J', 'vi': 'V', 'sa': 'Sáb', 'do': 'Dom'}


def _dias_texto(dias):
    if isinstance(dias, list):
        return '/'.join(_ABREV.get(x, x) for x in dias)
    return _DIAS_TEXTO.get(dias, dias)


def _hhmm(h):
    return h[1:] if h.startswith('0') else h


def texto_vuelta_interislena(html=False):
    """Llegadas a Tigre de cada recorrido de Interisleña, agrupadas por recorrido."""
    d = _cargar()['horarios']
    grupos = {}
    for s in d['servicios']:
        if s['linea'] != 'interislena' or s['sentido'] != 'vuelta':
            continue
        filas = grupos.setdefault(s['destino'], {})
        horas = filas.setdefault(_dias_texto(s['dias']), [])
        for h, sale in zip(s.get('horas') or [], s.get('salidas') or [None] * len(s.get('horas') or [])):
            horas.append(_hhmm(h) + (f" (sale de la isla {_hhmm(sale)})" if sale else ""))
    negrita = (lambda t: f"<b>{t}</b>") if html else (lambda t: f"**{t}**")
    partes = [negrita("Interisleña — Vuelta a Tigre ⛵"),
              "Horarios de LLEGADA a la Estación Fluvial de Tigre (temporada de invierno). "
              "La lancha pasa por tu muelle un rato antes.", ""]
    for destino, filas in grupos.items():
        partes.append("🚤 " + negrita(destino))
        for dias, horas in filas.items():
            orden = sorted(horas, key=lambda x: [int(n) for n in x.split(' ')[0].split(':')])
            partes.append(f"{dias}: {' / '.join(orden)}")
        partes.append("")
    partes.append("De la temporada de verano todavía no tenemos la vuelta: confirmá con Interisleña al "
                  f"{d['lineas']['interislena']['telefono']}.")
    return "\n".join(partes)


if __name__ == '__main__':
    import sys
    if len(sys.argv) >= 3:
        lat, lon = float(sys.argv[1]), float(sys.argv[2])
        momento = datetime.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else None
    else:
        lat, lon, momento = -34.3830, -58.5768, None      # Museo Sarmiento
    print(texto_proximas_lanchas(lat, lon, momento))
