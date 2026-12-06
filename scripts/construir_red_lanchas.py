"""
construir_red_lanchas.py — Arma los recorridos de las lanchas colectivas sobre los ríos.

Lee colectivas/horarios_lanchas.json, baja de OpenStreetMap los ríos, arroyos y
canales del Delta, y para cada recorrido calcula por dónde pasa la lancha y a
cuántos kilómetros de la terminal queda cada punto. El resultado lo usa
proximas_lanchas.py para estimar a qué hora pasa una lancha cerca del usuario.

Uso:
    python scripts/construir_red_lanchas.py              # baja OSM y genera colectivas/red_lanchas.json
    python scripts/construir_red_lanchas.py --osm x.json # usa un archivo de Overpass ya bajado
    python scripts/construir_red_lanchas.py --feriados   # además actualiza los feriados (ArgentinaDatos)

Hay que volver a correrlo cuando cambia un recorrido en horarios_lanchas.json.
Si solo cambian horas o días, no hace falta.

Cómo se arma cada recorrido: desde el muelle de la terminal se busca el camino
por el agua hasta el primer río de la lista; de ahí la lancha sigue por ese río
hasta cruzarse con el segundo, y así. Si un río no toca al siguiente, se busca el
camino que se aparta menos de él. Del último río se toman hasta 10 km desde
donde entra (o hasta el punto "hasta" del servicio). Hasta dónde llega cada
lancha dentro de eso lo decide proximas_lanchas.py con la duración del viaje.

Datos de ríos: © colaboradores de OpenStreetMap, licencia ODbL.
"""

import argparse
import heapq
import json
import math
import os
import sys
import unicodedata
from datetime import date

import requests

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HORARIOS = os.path.join(RAIZ, 'colectivas', 'horarios_lanchas.json')
SALIDA = os.path.join(RAIZ, 'colectivas', 'red_lanchas.json')
MAPA_BASE = os.path.join(RAIZ, 'colectivas', 'mapa_rios.json')
CALENDARIO = os.path.join(RAIZ, 'colectivas', 'calendario_lanchas.json')
# Ríos que el mapa dibuja más gruesos.
RIOS_GRANDES = ('Río Paraná de las Palmas', 'Río Paraná Guazú', 'Río Paraná Miní', 'Río Luján',
                'Río Barca Grande', 'Río Carabelas Grande')
SIMPLIFICACION_GRADOS = 0.00025   # ~25 m: el mapa base no necesita más detalle

# Recuadro del Delta inferior: de Tigre y Escobar hasta Brazo Largo.
RECUADRO = (-34.47, -59.10, -33.85, -58.35)
SERVIDORES_OVERPASS = [
    'https://overpass-api.de/api/interpreter',
    'https://maps.mail.ru/osm/tools/overpass/api/interpreter',
]
UNION_MAXIMA_KM = 0.3   # une puntas sueltas de cauces que en OSM no se tocan
SEPARACION_KM = 0.12    # un punto guardado cada ~120 m de recorrido
TRAMO_MAXIMO_KM = 0.1   # los tramos de OSM más largos se parten (ver Red)
ULTIMO_RIO_MAX_KM = 10  # del último río se toma hasta esta distancia desde donde entra la lancha
# Si un río de la lista no toca al siguiente, la lancha sigue igual por el río en el
# que está: cada km fuera de él cuenta como este número de km al elegir el camino.
RECARGO_FUERA_DEL_RIO = 3


def normalizar(texto):
    texto = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode()
    return ' '.join(texto.lower().replace('–', ' ').replace('-', ' ').split())


def km_entre(lat1, lon1, lat2, lon2):
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371.0 * math.hypot(x, y)


def bajar_osm():
    sur, oeste, norte, este = RECUADRO
    consulta = (
        f'[out:json][timeout:240];('
        f'way["waterway"~"^(river|canal)$"]({sur},{oeste},{norte},{este});'
        f'way["waterway"="stream"]["name"]({sur},{oeste},{norte},{este}););out geom;'
    )
    for servidor in SERVIDORES_OVERPASS:
        try:
            r = requests.post(servidor, data={'data': consulta}, timeout=300,
                              headers={'User-Agent': 'deltix-red-lanchas/1.0'})
            r.raise_for_status()
            return r.json()
        except Exception as e:
            print(f'  Overpass {servidor} falló: {e}')
    sys.exit('No se pudo bajar OpenStreetMap de ningún servidor.')


class Red:
    """Grafo de cauces: cada vértice de OSM es un nodo y cada tramo, una arista en km.

    En los tramos rectos OSM pone un vértice cada varios cientos de metros (en el
    Paraná de las Palmas, hasta 800 m). Esos tramos se parten en puntos cada
    TRAMO_MAXIMO_KM: si no, alguien parado sobre el río quedaba "a 400 m" del
    recorrido y el mapa pintaba el recorrido a pedacitos. Las distancias por el
    agua no cambian, porque los puntos nuevos caen sobre el mismo tramo.
    """

    def __init__(self, osm):
        self.coord = {}
        self.vecinos = {}
        self.por_nombre = {}
        self.nombre_de = {}      # nodo → nombre del cauce, para decirle al usuario dónde está
        self._virtual = 0        # los puntos agregados llevan números negativos
        for via in osm['elements']:
            if via.get('type') != 'way' or not via.get('geometry'):
                continue
            ids = via['nodes']
            for n, g in zip(ids, via['geometry']):
                self.coord[n] = (g['lat'], g['lon'])
                self.vecinos.setdefault(n, {})
            todos = list(ids)
            for a, b in zip(ids, ids[1:]):
                todos += self._unir_partido(a, b)
            nombre = via.get('tags', {}).get('name')
            if nombre:
                self.por_nombre.setdefault(normalizar(nombre), set()).update(todos)
                for n in todos:
                    self.nombre_de.setdefault(n, nombre)
        self._unir_puntas_sueltas()

    def _unir_partido(self, a, b):
        """Une a y b; si el tramo es largo, lo parte. Devuelve los puntos agregados."""
        if a == b:
            return []
        partes = math.ceil(km_entre(*self.coord[a], *self.coord[b]) / TRAMO_MAXIMO_KM)
        if partes <= 1:
            self._unir(a, b)
            return []
        (la1, lo1), (la2, lo2) = self.coord[a], self.coord[b]
        anterior, nuevos = a, []
        for k in range(1, partes):
            self._virtual -= 1
            v = self._virtual
            self.coord[v] = (la1 + (la2 - la1) * k / partes, lo1 + (lo2 - lo1) * k / partes)
            self.vecinos[v] = {}
            self._unir(anterior, v)
            nuevos.append(v)
            anterior = v
        self._unir(anterior, b)
        return nuevos

    def _unir(self, a, b):
        if a == b:
            return
        d = km_entre(*self.coord[a], *self.coord[b])
        self.vecinos[a][b] = d
        self.vecinos[b][a] = d

    def _grilla(self):
        celdas = {}
        for n, (la, lo) in self.coord.items():
            celdas.setdefault((int(la / 0.005), int(lo / 0.005)), []).append(n)
        return celdas

    def _unir_puntas_sueltas(self):
        celdas = self._grilla()
        sueltas = [n for n, v in self.vecinos.items() if len(v) <= 1]
        for n in sueltas:
            la, lo = self.coord[n]
            cx, cy = int(la / 0.005), int(lo / 0.005)
            mejor = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for m in celdas.get((cx + dx, cy + dy), ()):
                        if m == n or m in self.vecinos[n]:
                            continue
                        d = km_entre(la, lo, *self.coord[m])
                        if d < UNION_MAXIMA_KM and (mejor is None or d < mejor[0]):
                            mejor = (d, m)
            if mejor:
                self._unir(n, mejor[1])

    def nodos_de(self, nombre):
        buscado = normalizar(nombre)
        nodos = set()
        for clave, ids in self.por_nombre.items():
            if clave == buscado or clave.startswith(buscado + ' '):
                nodos |= ids
        return nodos

    def mas_cercano(self, lat, lon):
        return min(self.coord, key=lambda n: km_entre(lat, lon, *self.coord[n]))

    def camino(self, origen, destinos, preferido=None):
        """Dijkstra desde origen hasta el destino más cercano. Devuelve [(nodo, km acumulado)].

        preferido: nodos del río en el que está la lancha. Salir de él cuesta
        RECARGO_FUERA_DEL_RIO veces más, así que el camino sigue por ese río todo lo
        que puede (Carapachay → La Serna va por todo el Carapachay, no corta por el
        Luján y el Caraguatá). Los km devueltos son siempre los reales.
        """
        costo = {origen: 0.0}
        km = {origen: 0.0}
        previo = {}
        cola = [(0.0, origen)]
        while cola:
            c, n = heapq.heappop(cola)
            if c > costo.get(n, math.inf):
                continue
            if n in destinos:
                tramo = [n]
                while tramo[-1] in previo:
                    tramo.append(previo[tramo[-1]])
                return [(m, km[m]) for m in reversed(tramo)]
            for m, w in self.vecinos[n].items():
                fuera = preferido is not None and not (n in preferido and m in preferido)
                nc = c + w * (RECARGO_FUERA_DEL_RIO if fuera else 1)
                if nc < costo.get(m, math.inf):
                    costo[m] = nc
                    km[m] = km[n] + w
                    previo[m] = n
                    heapq.heappush(cola, (nc, m))
        return None

    def recorrer_cauce(self, origen, nodos, tope_km=math.inf):
        """Distancias desde origen a los nodos de un cauce, moviéndose solo por él.

        Devuelve (distancias, previo) para poder reconstruir el camino.
        """
        dist = {origen: 0.0}
        previo = {}
        cola = [(0.0, origen)]
        while cola:
            d, n = heapq.heappop(cola)
            if d > dist.get(n, math.inf):
                continue
            for m, w in self.vecinos[n].items():
                if m in nodos and d + w <= tope_km and d + w < dist.get(m, math.inf):
                    dist[m] = d + w
                    previo[m] = n
                    heapq.heappush(cola, (d + w, m))
        return dist, previo

    def seguir_cauce(self, origen, nodos_cauce, destinos):
        """Camino por el cauce actual hasta donde se cruza con alguno de los destinos.

        Así "Sarmiento → Capitán" sigue el Sarmiento (y pasa por el Museo) en vez
        de cortar por el canal más corto. None si el cauce no toca los destinos.
        """
        dist, previo = self.recorrer_cauce(origen, nodos_cauce)
        cruces = [n for n in dist if n in destinos or any(m in destinos for m in self.vecinos[n])]
        if not cruces:
            return None
        fin = min(cruces, key=dist.get)
        tramo = [fin]
        while tramo[-1] in previo:
            tramo.append(previo[tramo[-1]])
        camino = [(n, dist[n]) for n in reversed(tramo)]
        if fin not in destinos:      # un paso más para entrar al cauce siguiente
            siguiente = min((m for m in self.vecinos[fin] if m in destinos), key=lambda m: self.vecinos[fin][m])
            camino.append((siguiente, dist[fin] + self.vecinos[fin][siguiente]))
        return camino


def armar_recorrido(red, inicio, rios, lat_minima=None, hasta=None):
    """Puntos [lat, lon, km desde la terminal, río] de un recorrido y los km hasta el último río.

    Entre un río y el siguiente de la lista la lancha sigue por el río en el que
    está hasta cruzarse con el siguiente; si no se tocan, toma el camino más corto.
    Del último río se toma hasta ULTIMO_RIO_MAX_KM más allá de donde entra, o hasta
    el punto "hasta" si el servicio dice dónde termina.
    lat_minima descarta lo que queda al sur de la terminal: en Tigre, el Río Tigre
    aguas arriba de la Estación Fluvial, por donde no va ninguna colectiva.
    """
    actual, km = inicio, 0.0
    puntos = {inicio: 0.0}
    faltan = []
    nodos_actual = None
    for rio in rios:
        nodos = red.nodos_de(rio)
        if not nodos:
            faltan.append(rio)
            continue
        if actual not in nodos:
            tramo = red.seguir_cauce(actual, nodos_actual, nodos) if nodos_actual else None
            tramo = tramo or red.camino(actual, nodos, preferido=nodos_actual)
            if tramo is None:
                faltan.append(rio)
                continue
            for n, d in tramo:
                puntos[n] = min(puntos.get(n, math.inf), km + d)
            km += tramo[-1][1]
            actual = tramo[-1][0]
        nodos_actual = nodos
    km_hasta_ultimo = km
    ultimo = red.nodos_de(rios[-1])
    if hasta and ultimo:
        fin = min(ultimo, key=lambda n: km_entre(*hasta, *red.coord[n]))
        dist, previo = red.recorrer_cauce(actual, ultimo)
        if fin in dist:
            n = fin
            while True:
                puntos[n] = min(puntos.get(n, math.inf), km + dist[n])
                if n not in previo:
                    break
                n = previo[n]
    elif ultimo and actual in ultimo:
        dist, _ = red.recorrer_cauce(actual, ultimo, ULTIMO_RIO_MAX_KM)
        for n, d in dist.items():
            puntos[n] = min(puntos.get(n, math.inf), km + d)
    if lat_minima is not None:
        puntos = {n: d for n, d in puntos.items() if red.coord[n][0] >= lat_minima}
    return raleo(red, puntos), km_hasta_ultimo, faltan


def raleo(red, puntos):
    """Deja un punto cada SEPARACION_KM (el de menor km en cada celda) para achicar el archivo."""
    paso = SEPARACION_KM / 111.0
    celdas = {}
    for n, km in puntos.items():
        la, lo = red.coord[n]
        clave = (round(la / paso), round(lo / paso))
        if clave not in celdas or km < celdas[clave][2]:
            celdas[clave] = (round(la, 5), round(lo, 5), round(km, 2), red.nombre_de.get(n, ''))
    return sorted(celdas.values(), key=lambda p: p[2])


def clave_recorrido(terminal, rios, hasta=None):
    clave = terminal + '|' + '|'.join(rios)
    return clave + (f'>{hasta[0]},{hasta[1]}' if hasta else '')


def calibrar(red, terminales):
    """Distancias por el agua de tramos con tiempo conocido, para elegir la velocidad."""
    tigre = red.mas_cercano(terminales['tigre']['lat'], terminales['tigre']['lon'])
    escobar = red.mas_cercano(terminales['escobar']['lat'], terminales['escobar']['lon'])

    def hasta(origen, lat, lon):
        tramo = red.camino(origen, {red.mas_cercano(lat, lon)})
        return tramo[-1][1] if tramo else None

    def hasta_cruce(origen, rio_a, rio_b):
        a, b = red.nodos_de(rio_a), red.nodos_de(rio_b)
        comun = a & b or {min(a, key=lambda n: min(km_entre(*red.coord[n], *red.coord[m]) for m in b))}
        tramo = red.camino(origen, comun)
        return tramo[-1][1] if tramo else None

    casos = [
        ('Tigre → Museo Sarmiento (Interisleña)', 30, hasta(tigre, -34.3830, -58.5768)),
        ('Tigre → Paraná y La Serna (Líneas Delta, mediana)', 72,
         hasta_cruce(tigre, 'Río Paraná de las Palmas', 'Canal Gobernador de La Serna')),
        ('Escobar → Boca Carabelas (455)', 15, hasta_cruce(escobar, 'Río Paraná de las Palmas', 'Río Carabelas Grande')),
        ('Escobar → Canal de la Serna (455)', 35, hasta_cruce(escobar, 'Río Paraná de las Palmas', 'Canal Gobernador de La Serna')),
        ('Escobar → Arroyo Fermín (455)', 30, hasta_cruce(escobar, 'Río Paraná de las Palmas', 'Arroyo Fermín')),
    ]
    print('\nCalibración (distancia por el agua y velocidad que implica):')
    for nombre, minutos, km in casos:
        if km is None:
            print(f'  {nombre}: sin camino')
        else:
            print(f'  {nombre}: {km:.1f} km en {minutos} min → {km / (minutos / 60):.1f} km/h')


def simplificar(puntos, tolerancia):
    """Douglas-Peucker: saca vértices que se apartan menos que la tolerancia (en grados)."""
    if len(puntos) < 3:
        return puntos
    a, b = puntos[0], puntos[-1]
    kx = math.cos(math.radians(a[0]))

    def distancia(p):
        ax, ay = (b[1] - a[1]) * kx, b[0] - a[0]
        px_, py_ = (p[1] - a[1]) * kx, p[0] - a[0]
        largo = ax * ax + ay * ay
        t = 0 if largo == 0 else max(0, min(1, (px_ * ax + py_ * ay) / largo))
        return math.hypot(px_ - t * ax, py_ - t * ay)

    i, maximo = max(((i, distancia(p)) for i, p in enumerate(puntos[1:-1], 1)), key=lambda x: x[1])
    if maximo <= tolerancia:
        return [a, b]
    return simplificar(puntos[:i + 1], tolerancia)[:-1] + simplificar(puntos[i:], tolerancia)


def guardar_mapa_base(osm):
    """colectivas/mapa_rios.json: todos los cauces, simplificados, para dibujar el mapa.

    Cada vía es [nombre, clase, [[lat, lon], ...]], con clase 2 para los ríos
    grandes, 1 para los demás con nombre y 0 para los canales sin nombre.
    """
    vias = []
    for via in osm['elements']:
        if via.get('type') != 'way' or not via.get('geometry'):
            continue
        nombre = via.get('tags', {}).get('name', '')
        clase = 2 if nombre.startswith(RIOS_GRANDES) else (1 if nombre else 0)
        puntos = simplificar([(g['lat'], g['lon']) for g in via['geometry']], SIMPLIFICACION_GRADOS)
        vias.append([nombre, clase, [[round(la, 4), round(lo, 4)] for la, lo in puntos]])
    with open(MAPA_BASE, 'w', encoding='utf-8') as f:
        json.dump({'_descripcion': 'Cauces del Delta para dibujar el mapa de "Lanchas cerca de mí". '
                                   'Generado por scripts/construir_red_lanchas.py. No editar a mano.',
                   '_fuente': '© colaboradores de OpenStreetMap, licencia ODbL (openstreetmap.org/copyright)',
                   'vias': vias}, f, ensure_ascii=False, separators=(',', ':'))
    print(f'Guardado {MAPA_BASE} ({os.path.getsize(MAPA_BASE) // 1024} KB, {len(vias)} cauces)')


def actualizar_feriados():
    with open(CALENDARIO, encoding='utf-8') as f:
        calendario = json.load(f)
    anio = date.today().year
    for a in (anio, anio + 1):
        try:
            r = requests.get(f'https://api.argentinadatos.com/v1/feriados/{a}', timeout=30)
            r.raise_for_status()
            calendario['feriados'][str(a)] = [
                {'fecha': x['fecha'], 'tipo': x['tipo'], 'nombre': x['nombre']} for x in r.json()]
            print(f'Feriados {a}: {len(r.json())}')
        except Exception as e:
            print(f'No se pudieron bajar los feriados de {a}: {e}')
    with open(CALENDARIO, 'w', encoding='utf-8') as f:
        json.dump(calendario, f, ensure_ascii=False, indent=1)
        f.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    parser.add_argument('--osm', help='archivo JSON de Overpass ya bajado')
    parser.add_argument('--feriados', action='store_true', help='actualizar también los feriados')
    args = parser.parse_args()

    if args.feriados:
        actualizar_feriados()

    with open(HORARIOS, encoding='utf-8') as f:
        horarios = json.load(f)
    if args.osm:
        with open(args.osm, encoding='utf-8') as f:
            osm = json.load(f)
    else:
        print('Bajando ríos de OpenStreetMap...')
        osm = bajar_osm()
    red = Red(osm)
    print(f'Red: {len(red.coord)} nodos, {len(red.por_nombre)} cauces con nombre')

    terminales = horarios['terminales']
    inicios = {t: red.mas_cercano(v['lat'], v['lon']) for t, v in terminales.items()}
    recorridos = {}
    rios = []          # nombres de cauces; cada punto guarda su posición en esta lista
    for s in horarios['servicios']:
        terminal = horarios['lineas'][s['linea']]['terminal']
        clave = clave_recorrido(terminal, s['recorrido'], s.get('hasta'))
        if clave in recorridos:
            continue
        puntos, km_ultimo, faltan = armar_recorrido(red, inicios[terminal], s['recorrido'],
                                                    terminales[terminal].get('lat_minima'), s.get('hasta'))
        filas = []
        for la, lo, km, nombre in puntos:
            if nombre not in rios:
                rios.append(nombre)
            filas.append([la, lo, km, rios.index(nombre)])
        recorridos[clave] = {'km_hasta_ultimo_rio': round(km_ultimo, 2), 'puntos': filas}
        aviso = f'  (no están en OSM: {", ".join(faltan)})' if faltan else ''
        print(f'  {clave}: {len(puntos)} puntos, {km_ultimo:.1f} km hasta el último río{aviso}')

    calibrar(red, terminales)
    guardar_mapa_base(osm)

    salida = {
        '_descripcion': 'Recorridos de las lanchas sobre los ríos, generado por scripts/construir_red_lanchas.py. '
                        'Cada punto es [lat, lon, km por el agua desde la terminal, posición del cauce en "rios"]. '
                        'No editar a mano.',
        '_fuente': '© colaboradores de OpenStreetMap, licencia ODbL (openstreetmap.org/copyright)',
        'generado': date.today().isoformat(),
        'rios': rios,
        'recorridos': recorridos,
    }
    with open(SALIDA, 'w', encoding='utf-8') as f:
        json.dump(salida, f, ensure_ascii=False, separators=(',', ':'))
    print(f'\nGuardado {SALIDA} ({os.path.getsize(SALIDA) // 1024} KB, {len(recorridos)} recorridos)')


if __name__ == '__main__':
    main()
