# -*- coding: utf-8 -*-
"""
Mapa de «Lanchas cerca de mí»: el punto, el radio de búsqueda y, con el color de
cada empresa, los tramos de río por donde pasan las lanchas de la respuesta.

El dibujo se arma una sola vez en píxeles (dibujo()) y sale en dos formatos:
  - para_web(): SVG que la web muestra al tocar «🗺️ Mapa» debajo de los horarios,
  - png(): imagen que el bot de Telegram manda con el botón «🗺️ Mapa» (necesita
    Pillow; sin Pillow devuelve None).

Los ríos de fondo salen de colectivas/mapa_rios.json y los recorridos de
colectivas/red_lanchas.json, los dos armados con OpenStreetMap por
scripts/construir_red_lanchas.py.

Un tramo de río se pinta con el color de una empresa si queda a menos de
CERCA_DEL_RECORRIDO_M de los puntos de su recorrido. Los ríos largos se miran en
pedazos de PEDAZO_M, así se pinta solo la parte por donde pasa la lancha.
"""

import html
import io
import json
import math
import os

from proximas_lanchas import puntos_de_recorrido, terminales

BASE = os.path.dirname(os.path.abspath(__file__))
ARCHIVO_MAPA = os.path.join(BASE, 'colectivas', 'mapa_rios.json')

ISLA = '#1c452f'
AGUA = '#d3b276'
TINTA = '#13261b'
COLOR_LINEA = {'interislena': '#ff8a3d', 'jilguero': '#ffd447',
               'lineas_delta': '#5ec8f2', 'pfluger': '#ff6aa8'}
ATRIBUCION = 'Mapa: © colaboradores de OpenStreetMap'
CERCA_DEL_RECORRIDO_M = 100
PEDAZO_M = 60
MITAD_MINIMA_M = 1200      # el mapa muestra al menos 2,4 km de lado
ANCHO_RIO = {0: 1.2, 1: 2.2, 2: 6.0}            # por clase de cauce, en píxeles de un mapa de 600
OPACIDAD_RIO = {0: 0.5, 1: 0.85, 2: 1.0}
ANCHO_LINEA = [9.0, 6.0, 3.5, 2.0]              # la primera empresa más ancha, las otras adentro

_vias = None


def _cargar_vias():
    global _vias
    if _vias is None:
        with open(ARCHIVO_MAPA, encoding='utf-8') as f:
            _vias = json.load(f)['vias']
    return _vias


def dibujo(resultado, lat, lon, lado=600, marcar_centro=True):
    """Elementos del mapa en píxeles (de 0 a lado), o None si no hay lanchas para mostrar.

    marcar_centro: False cuando el centro es un muelle favorito y no la persona; la
    web marca los muelles por su cuenta (ver proyeccion).
    """
    pasadas = resultado.get('pasadas') or []
    if not pasadas:
        return None
    mitad = max(1.5 * resultado['radio_m'], MITAD_MINIMA_M)
    kx = math.cos(math.radians(lat)) * 111320.0
    ky = 110540.0
    escala = lado / (2 * mitad)

    def metros(la, lo):
        return (lo - lon) * kx, (la - lat) * ky

    def pixel(p):
        return round((p[0] + mitad) * escala, 1), round((mitad - p[1]) * escala, 1)

    def toca_el_cuadro(xs, ys):
        m = mitad * 1.05
        return not (max(xs) < -m or min(xs) > m or max(ys) < -m or min(ys) > m)

    # Ríos de fondo: las vías que tocan el cuadro (lo que sobra lo recorta el dibujo).
    rios, segmentos = [], []
    for _, clase, pts in _cargar_vias():
        ms = [metros(la, lo) for la, lo in pts]
        if len(ms) < 2 or not toca_el_cuadro([m[0] for m in ms], [m[1] for m in ms]):
            continue
        rios.append((clase, [pixel(m) for m in ms]))
        for a, b in zip(ms, ms[1:]):
            if toca_el_cuadro((a[0], b[0]), (a[1], b[1])):
                segmentos.append((a, b))

    # Recorridos de cada empresa, en el orden en que aparecen en la respuesta.
    lineas = []
    for p in pasadas:
        linea = next((l for l in lineas if l['linea'] == p['linea']), None)
        if linea is None:
            linea = {'linea': p['linea'], 'nombre': f"{p['empresa']} {p['numero']}",
                     'color': COLOR_LINEA.get(p['linea'], '#ffffff'), 'recorridos': set()}
            lineas.append(linea)
        linea['recorridos'].update(p['recorridos'])

    celda = CERCA_DEL_RECORRIDO_M
    for i, linea in enumerate(lineas):
        grilla = {}
        for clave in linea.pop('recorridos'):
            for q in puntos_de_recorrido(clave):
                x, y = metros(q[0], q[1])
                grilla.setdefault((int(x // celda), int(y // celda)), []).append((x, y))

        def cerca(x, y):
            cx, cy = int(x // celda), int(y // celda)
            return any(math.hypot(x - qx, y - qy) <= CERCA_DEL_RECORRIDO_M
                       for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                       for qx, qy in grilla.get((cx + dx, cy + dy), ()))

        tramos = []
        for a, b in segmentos:
            n = max(1, math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / PEDAZO_M))
            puntos = [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]
            adentro = [cerca(*q) for q in puntos]
            for k in range(n):
                if adentro[k] and adentro[k + 1]:
                    tramos.append((pixel(puntos[k]), pixel(puntos[k + 1])))
        linea['tramos'] = tramos
        linea['ancho'] = ANCHO_LINEA[min(i, len(ANCHO_LINEA) - 1)]

    terms = []
    for t in terminales().values():
        x, y = metros(t['lat'], t['lon'])
        if abs(x) < mitad and abs(y) < mitad:
            terms.append((pixel((x, y)), t['nombre'].replace('Muelle Isleño de ', 'Muelle de ')))

    return {'lado': lado, 'rios': rios, 'lineas': lineas, 'centro': pixel((0, 0)),
            'radio_px': round(resultado['radio_m'] * escala, 1), 'terminales': terms,
            'marcar_centro': marcar_centro,
            # Para pasar de grados a píxeles: x = lado/2 + (lon - centro) * px_lon,
            # y = lado/2 - (lat - centro) * px_lat. La web la usa para dibujar los
            # muelles favoritos, que no salen del dispositivo.
            'proyeccion': {'lat': lat, 'lon': lon, 'lado': lado,
                           'px_lat': round(ky * escala, 3), 'px_lon': round(kx * escala, 3)}}


def leyenda(d):
    return [{'nombre': l['nombre'], 'color': l['color']} for l in d['lineas'] if l['tramos']]


# ── SVG para la web ─────────────────────────────────────────────────────────

def _camino(polilineas):
    return ''.join('M' + 'L'.join(f'{x} {y}' for x, y in pts) for pts in polilineas)


def svg(d):
    lado, (cx, cy), r = d['lado'], d['centro'], d['radio_px']
    partes = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {lado} {lado}" role="img" '
              f'aria-label="Mapa de las lanchas que pasan cerca">',
              f'<rect width="{lado}" height="{lado}" fill="{ISLA}"/>']
    for clase in (0, 1, 2):
        polis = [pts for c, pts in d['rios'] if c == clase]
        if polis:
            partes.append(f'<path d="{_camino(polis)}" fill="none" stroke="{AGUA}" '
                          f'stroke-opacity="{OPACIDAD_RIO[clase]}" stroke-width="{ANCHO_RIO[clase]}" '
                          'stroke-linecap="round" stroke-linejoin="round"/>')
    for l in d['lineas']:
        if l['tramos']:
            partes.append(f'<path d="{_camino(l["tramos"])}" fill="none" stroke="{l["color"]}" '
                          f'stroke-width="{l["ancho"]}" stroke-linecap="round" stroke-linejoin="round"/>')
    partes.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#ffffff" fill-opacity=".08" stroke="#ffffff" '
                  'stroke-width="2" stroke-dasharray="8 6"/>')
    for (x, y), nombre in d['terminales']:
        partes.append(f'<rect x="{x - 6}" y="{y - 6}" width="12" height="12" fill="#ffffff" stroke="{TINTA}" '
                      f'stroke-width="2"/><text x="{x + 10}" y="{y + 5}" font-size="15" fill="#ffffff" '
                      f'font-family="sans-serif" style="paint-order:stroke;stroke:{ISLA};stroke-width:4px">'
                      f'{html.escape(nombre)}</text>')
    if d['marcar_centro']:
        partes.append(f'<circle cx="{cx}" cy="{cy}" r="10" fill="#ffffff" stroke="{TINTA}" stroke-width="4"/>'
                      f'<circle cx="{cx}" cy="{cy}" r="3.5" fill="{TINTA}"/>')
    partes.append('</svg>')
    return ''.join(partes)


def para_web(resultado, lat, lon, marcar_centro=True):
    """{'svg', 'leyenda', 'atribucion', 'proyeccion'} para mostrar debajo de la respuesta, o None.

    marcar_centro: False si la consulta se hizo desde un muelle favorito.
    """
    d = dibujo(resultado, lat, lon, marcar_centro=marcar_centro)
    if d is None:
        return None
    return {'svg': svg(d), 'leyenda': leyenda(d), 'atribucion': ATRIBUCION, 'proyeccion': d['proyeccion']}


# ── PNG para Telegram ───────────────────────────────────────────────────────

def _fuente(tamano):
    from PIL import ImageFont
    for nombre in ('DejaVuSans.ttf', 'arial.ttf'):
        try:
            return ImageFont.truetype(nombre, tamano)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=tamano)     # Pillow 10.1 en adelante
    except TypeError:
        return ImageFont.load_default()


def png(resultado, lat, lon, lado=800):
    """Imagen PNG del mapa con su leyenda, o None si no hay lanchas o falta Pillow."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    d = dibujo(resultado, lat, lon, lado=600)
    if d is None:
        return None
    s = 2 * lado / 600                  # se dibuja al doble y se achica, para suavizar los bordes
    items = leyenda(d)
    alto_leyenda = 34 + 30 * len(items)
    img = Image.new('RGB', (round(600 * s), round((600 + alto_leyenda) * s)), ISLA)
    lapiz = ImageDraw.Draw(img)

    def esc(p):
        return p[0] * s, p[1] * s

    for clase in (0, 1, 2):
        color = _mezcla(AGUA, ISLA, OPACIDAD_RIO[clase])
        for c, pts in d['rios']:
            if c == clase:
                lapiz.line([esc(p) for p in pts], fill=color, width=max(1, round(ANCHO_RIO[clase] * s)), joint='curve')
    for l in d['lineas']:
        ancho = max(1, round(l['ancho'] * s))
        for a, b in l['tramos']:
            lapiz.line([esc(a), esc(b)], fill=l['color'], width=ancho)
            for p in (a, b):            # puntas redondas, para que los pedazos se vean como una línea
                x, y = esc(p)
                lapiz.ellipse([x - ancho / 2, y - ancho / 2, x + ancho / 2, y + ancho / 2], fill=l['color'])

    (cx, cy), r = esc(d['centro']), d['radio_px'] * s
    for inicio in range(0, 360, 10):    # círculo del radio, punteado
        lapiz.arc([cx - r, cy - r, cx + r, cy + r], inicio, inicio + 6, fill='#ffffff', width=max(1, round(2 * s)))
    fuente = _fuente(round(15 * s))
    for (x, y), nombre in d['terminales']:
        x, y = esc((x, y))
        lapiz.rectangle([x - 6 * s, y - 6 * s, x + 6 * s, y + 6 * s], fill='#ffffff', outline=TINTA, width=round(2 * s))
        lapiz.text((x + 10 * s, y - 9 * s), nombre, font=fuente, fill='#ffffff', stroke_width=round(3 * s), stroke_fill=ISLA)
    lapiz.ellipse([cx - 10 * s, cy - 10 * s, cx + 10 * s, cy + 10 * s], fill='#ffffff', outline=TINTA, width=round(4 * s))
    lapiz.ellipse([cx - 3.5 * s, cy - 3.5 * s, cx + 3.5 * s, cy + 3.5 * s], fill=TINTA)

    # Leyenda abajo, sobre fondo claro.
    y0 = 600 * s
    lapiz.rectangle([0, y0, img.width, img.height], fill='#f3f6f2')
    fuente = _fuente(round(17 * s))
    for i, item in enumerate(items):
        y = y0 + (12 + 30 * i) * s
        lapiz.rounded_rectangle([16 * s, y + 3 * s, 46 * s, y + 17 * s], radius=4 * s, fill=item['color'])
        lapiz.text((56 * s, y), item['nombre'], font=fuente, fill=TINTA)
    lapiz.text((16 * s, y0 + (12 + 30 * len(items)) * s), ATRIBUCION, font=_fuente(round(13 * s)), fill='#4b6153')

    img = img.resize((lado, round(img.height * lado / img.width)), Image.LANCZOS)
    salida = io.BytesIO()
    img.save(salida, format='PNG', optimize=True)
    return salida.getvalue()


def _mezcla(color, fondo, opacidad):
    a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(fondo[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x * opacidad + y * (1 - opacidad)):02x}' for x, y in zip(a, b))
