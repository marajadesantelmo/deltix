# -*- coding: utf-8 -*-
"""
paradas_lanchas.py — "Arroyo Espera", "rama negra", "a qué hora pasa la lancha por
el Capitán": qué colectivas pasan por un río o arroyo escrito a mano.

En el historial del 9 al 23/12 hubo tres personas que escribieron el nombre de su
parada y el bot no supo qué hacer: en Telegram contestó "Perdón, no entendí" (y la
persona recorrió el menú de Interisleña cuatro veces sin encontrarla), y en la web
la pregunta fue al LLM, que confundió la hora de llegada a Tigre con la de salida
de la isla. Los horarios ya dicen por qué ríos va cada servicio (el campo
"recorrido" de colectivas/horarios_lanchas.json, con los nombres de OpenStreetMap),
así que la respuesta sale de ahí y no del LLM.

La respuesta lista los servicios de HOY (día de la semana, feriados y temporada,
igual que el cálculo por muelle) con los horarios en la terminal: salida en la ida
y llegada en la vuelta. A qué hora pasa por el muelle de la persona depende de
dónde está sobre el río, y eso lo calcula "📍 Calcular horario en que pasa por mi
muelle"; la respuesta lo dice y ofrece el botón.
"""

import re
import unicodedata

import proximas_lanchas as pl
from hora_local import ahora

# Prefijos que la gente escribe o no: "Arroyo Espera" y "espera" son lo mismo.
_PREFIJOS = ('canal gobernador de ', 'canal gobernador ', 'arroyo ', 'rio ', 'canal ')

# Núcleos que son palabras comunes o que el menú ya usa para otra cosa: solo
# valen con el prefijo ("arroyo espera", "rio sarmiento"). "espera un toque",
# "el este", "Museo Sarmiento" (el botón de Interisleña) no son paradas.
_SOLO_CON_PREFIJO = {'espera', 'este', 'del este', 'honda', 'toro', 'dorado', 'naranjo',
                     'sarmiento', 'fermin', 'pacifico', 'estudiante', 'lujan'}

# Lugares que no son un río del recorrido pero figuran en el destino del servicio
# ("Arroyo Banco por Arias", "Espera hasta el Torito"). Clave: cómo se escribe;
# valor: qué buscar (normalizado) en el destino.
_DESTINOS = {
    'arroyo banco': 'arroyo banco', 'arroyo el banco': 'arroyo banco',
    'arroyo blanco': 'arroyo banco',  # como figuraba antes
    'arroyo merlo': 'merlo', 'merlo': 'merlo',
    'los platos': 'los platos', 'ceibo': 'ceibo', 'canal arana': 'arana',
    'torito': 'torito', 'bonanza': 'bonanza', 'camino inta': 'camino inta',
    'paso del toro': 'paso del toro', 'otamendi': 'otamendi', 'el tropezon': 'tropezon',
    'canal 5': 'canal 5', 'dique lujan': 'dique lujan', 'boca carabelas': 'boca carabelas',
}

# Alias de ríos que no salen de sacar el prefijo
_ALIAS_RIOS = {
    'canal alem': 'Canal Leandro N. Alem', 'alem': 'Canal Leandro N. Alem',
    'la serna': 'Canal Gobernador de La Serna', 'serna': 'Canal Gobernador de La Serna',
    'arias': 'Canal Gobernador Arias', 'palmas': 'Río Paraná de las Palmas',
    'parana de las palmas': 'Río Paraná de las Palmas',
    'paicarabi': 'Arroyo Paycarabí', 'estudiantes': 'Arroyo Estudiante',
    'arroyo estudiantes': 'Arroyo Estudiante', 'borasso': 'Arroyo Boraso',
    'carabelas': 'Río Carabelas Grande',
}

# Palabras que dicen que se pregunta por lanchas: con ellas alcanza el nombre sin
# prefijo ("a que hora pasa la lancha por el capitan").
_DE_LANCHAS = re.compile(r'\b(lanchas?|colectivas?|horarios?|pasa|pasan|sale|salen|llega|'
                         r'llegan|vuelve|vuelven|ida|vuelta)\b')

# Lo que la persona puede agregar alrededor del nombre sin dejar de pedir la parada
_RELLENO = {'arroyo', 'rio', 'canal', 'el', 'la', 'los', 'las', 'del', 'de', 'por', 'en',
            'al', 'a', 'para', 'hasta', 'zona', 'muelle'}


def normalizar(texto):
    t = unicodedata.normalize('NFD', (texto or '').lower())
    t = t.encode('ascii', 'ignore').decode('ascii')
    return ' '.join(re.sub('[^a-z0-9 ]+', ' ', t).split())


def _nucleo(nombre_rio):
    n = normalizar(nombre_rio)
    for p in _PREFIJOS:
        if n.startswith(p):
            return n[len(p):]
    return n


def _indice():
    """{forma escrita normalizada: ('rio', nombre) o ('destino', fragmento), con prefijo?}"""
    servicios = pl._cargar()['horarios']['servicios']
    rios = sorted({r for s in servicios for r in s['recorrido']})
    indice = {}
    for rio in rios:
        completo = normalizar(rio)
        nucleo = _nucleo(rio)
        indice[completo] = (('rio', rio), True)
        # "Río Paraná de las Palmas" -> "parana de las palmas"; "Arroyo Espera" -> "espera"
        if nucleo != completo:
            indice.setdefault(nucleo, (('rio', rio), nucleo not in _SOLO_CON_PREFIJO))
            # también "arroyo X" / "rio X" escrito con otro prefijo que el de OSM
            for p in ('arroyo ', 'rio ', 'canal '):
                indice.setdefault(p + nucleo, (('rio', rio), True))
    for forma, rio in _ALIAS_RIOS.items():
        indice.setdefault(forma, (('rio', rio), True))
    for forma, fragmento in _DESTINOS.items():
        indice.setdefault(forma, (('destino', fragmento), True))
    # Los genéricos no identifican una parada: "parana" solo, "rio", "lujan" (es el
    # río por el que salen casi todas), "tigre" (es la terminal).
    for generico in ('parana', 'lujan', 'rio lujan', 'tigre', 'rio tigre'):
        indice.pop(generico, None)
    return indice


_INDICE = None


def parada_en_texto(texto):
    """El lugar que nombra el mensaje, o None.

    Devuelve {'nombre': como mostrarlo, 'tipo': 'rio'|'destino', 'clave': ...}.
    Un mensaje cuenta como pedido de parada si es solo el nombre ("Arroyo espera",
    "rama negra") o si nombra el lugar y además habla de lanchas ("a que hora pasa
    la lancha por el capitan"). Si nombra más de un lugar, gana el más largo.
    """
    global _INDICE
    if _INDICE is None:
        _INDICE = _indice()
    t = normalizar(texto)
    if not t or 'museo' in t:
        return None
    de_lanchas = bool(_DE_LANCHAS.search(t))
    encontrados = []
    for forma, (destino, vale_sin_contexto) in _INDICE.items():
        if not re.search(r'\b%s\b' % re.escape(forma), t):
            continue
        resto = set(re.sub(r'\b%s\b' % re.escape(forma), ' ', t).split()) - _RELLENO
        solo_el_nombre = not resto
        if solo_el_nombre and (vale_sin_contexto or len(forma.split()) > 1):
            encontrados.append((forma, destino))
        elif de_lanchas and (vale_sin_contexto or forma.split()[0] in ('arroyo', 'rio', 'canal')):
            encontrados.append((forma, destino))
    if not encontrados:
        return None
    forma, (tipo, clave) = max(encontrados, key=lambda e: len(e[0]))
    nombre = clave if tipo == 'rio' else (clave if clave == 'arroyo banco' else forma).title()
    return {'nombre': nombre, 'tipo': tipo, 'clave': clave}


def _pasa(servicio, parada):
    destino = normalizar(servicio['destino'])
    if parada['tipo'] == 'rio':
        # El destino también cuenta: el recorrido de Jilguero "Angostura y Espera"
        # termina en el Angostura y no lista el Arroyo Espera.
        return (parada['clave'] in servicio['recorrido']
                or re.search(r'\b%s\b' % re.escape(_nucleo(parada['clave'])), destino) is not None)
    return re.search(r'\b%s\b' % re.escape(parada['clave']), destino) is not None


def _llegadas(servicio):
    """Horas en la terminal: salida en la ida, llegada en la vuelta."""
    if servicio.get('horas'):
        return list(servicio['horas'])
    # Vuelta sin llegada cargada: salida de la isla + duración del viaje
    out = []
    for s in servicio.get('salidas', []):
        h, m = map(int, s.split(':'))
        total = h * 60 + m + int(servicio.get('duracion', 0))
        out.append('%02d:%02d' % (total // 60 % 24, total % 60))
    return out


def servicios_de_hoy(parada, fecha=None):
    """Servicios que pasan por la parada y corren en la fecha (hoy si no se dice)."""
    fecha = fecha or ahora().date()
    dia = pl.tipo_de_dia(fecha)
    temps = pl.temporadas(fecha)
    servicios = pl._cargar()['horarios']['servicios']
    return [s for s in servicios if _pasa(s, parada) and pl._corre(s, dia['codigo'], temps)], dia


def texto_parada(parada, fecha=None, html=False):
    """Respuesta para la web (markdown **) o Telegram (html=True)."""
    fecha = fecha or ahora().date()
    servicios, dia = servicios_de_hoy(parada, fecha)
    b = (lambda s: '<b>%s</b>' % s) if html else (lambda s: '**%s**' % s)
    d = pl._cargar()['horarios']
    nombre_dia = pl.NOMBRE_DIA[fecha.weekday()]
    if dia['feriado']:
        nombre_dia += ', feriado: horario de domingo'

    if not servicios:
        # Ninguno hoy: puede que pase otro día o que no lo tengamos cargado
        todos = [s for s in d['servicios'] if _pasa(s, parada)]
        if todos:
            return ('Hoy (%s) no tengo lanchas que pasen por %s. Otros días sí: fijate en '
                    '/colectivas los horarios de %s.' % (
                        nombre_dia, b(parada['nombre']),
                        ', '.join(sorted({d['lineas'][s['linea']]['nombre'] for s in todos}))))
        return 'No tengo cargadas lanchas que pasen por %s.' % b(parada['nombre'])

    lineas = []
    for clave_linea, linea in d['lineas'].items():
        propios = [s for s in servicios if s['linea'] == clave_linea]
        if not propios:
            continue
        terminal_corto = 'Escobar' if linea.get('terminal') == 'escobar' else 'Tigre'
        lineas.append('')
        lineas.append('🚤 ' + b(linea['nombre']))
        for sentido, rotulo in (('ida', 'Ida, sale de %s' % terminal_corto),
                                ('vuelta', 'Vuelta, llega a %s' % terminal_corto)):
            # Un renglón por destino: el mismo recorrido suele estar cargado en
            # varios servicios (uno por franja o temporada) y repetirlo confunde.
            por_destino = {}
            for s in propios:
                if s['sentido'] == sentido:
                    por_destino.setdefault(s['destino'], set()).update(_llegadas(s))
            for destino, horas in sorted(por_destino.items(), key=lambda e: min(e[1]) if e[1] else '99'):
                if horas:
                    lineas.append('• %s: %s — %s' % (
                        rotulo, ' / '.join(pl._hhmm(h) for h in sorted(horas)), destino))

    encabezado = 'Lanchas que pasan por %s hoy (%s):\n' % (b(parada['nombre']), nombre_dia)
    pie = ('\nLas horas de ida son de salida de la terminal y las de vuelta, de llegada: '
           'la lancha pasa por tu muelle en el medio. Para saber a qué hora pasa por tu '
           'muelle, usá «📍 Calcular horario en que pasa por mi muelle». Conviene confirmar '
           'con la empresa.')
    return encabezado + '\n'.join(lineas) + '\n' + pie
