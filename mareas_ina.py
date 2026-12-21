# -*- coding: utf-8 -*-
"""
Pronostico de mareas del INA en texto.

El INA publica para San Fernando un grafico (marea.png) que trae, a la derecha,
una tabla con el nivel pronosticado cada 6 horas:

        Fecha       Nivel
        21 18hrs     1.44
        22 00hrs     1.03
        ...

Esa tabla es la fuente de datos de Deltix para el texto de las mareas, para los
envios a suscriptos y para el contexto que recibe el LLM (el "RAG" de mareas).
Antes se usaba la tabla de Hidrografia Naval, que dejo de ser confiable.

El INA no ofrece la tabla como dato: solo viene dibujada en la imagen. Para pasarla
a texto no se usa OCR de terceros (Tesseract no esta en el server): la tabla la dibuja
matplotlib con una fuente fija, asi que alcanza con ubicar la grilla, separar los
caracteres y compararlos con plantillas (ina_plantillas.json, que genera
scripts/generar_plantillas_ina.py a partir de tablas reales). Solo usa Pillow y numpy.

Si la imagen cambia de formato y algo no se reconoce con seguridad, NO se devuelve
nada: el bot prefiere decir "no tengo el dato" antes que dar un nivel mal leido, que
la gente usa para cruzar el rio.

Vive en un modulo propio, como niveles_agua y mareas_frescura, porque lo usan
deltix_funciones (Telegram) y web_app (Flask), que no se importan entre si.
"""

import json
import os
from datetime import datetime, timedelta

import numpy as np
from PIL import Image

from hora_local import ahora, desde_timestamp
from niveles_agua import clasificar, frase, REFERENCIA_TEXTO

if os.path.exists('/home/facundol/deltix/'):
    BASE_PATH = '/home/facundol/deltix/'
else:
    BASE_PATH = os.path.dirname(os.path.abspath(__file__))

PNG_PATH = os.path.join(BASE_PATH, "marea.png")
PLANTILLAS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ina_plantillas.json")

ESTACION = "San Fernando"

# ── Lectura de la imagen ─────────────────────────────────────────────────────

# La tabla esta en el cuarto derecho del grafico. Se busca solo ahi para no
# confundir los ejes del grafico con la grilla.
FRACCION_IZQUIERDA = 0.72
UMBRAL_TINTA = 128          # gris por debajo del cual un pixel es linea de la grilla
UMBRAL_GLIFO = 40           # oscuridad (0-255) minima para contar un pixel de texto
LARGO_LINEA_H = 120         # largo minimo de una linea horizontal de la grilla
LARGO_LINEA_V = 150         # largo minimo de una linea vertical de la grilla
ANCHO_MAX_CARACTER = 10     # mas ancho que esto son dos caracteres pegados
LIENZO_ALTO, LIENZO_ANCHO = 20, 16
DISTANCIA_MAXIMA = 0.10     # por encima, el caracter no se reconoce y se descarta todo
MARGEN_AMBIGUEDAD = 0.02    # si el segundo candidato esta tan cerca, tampoco se confia
MIN_FILAS = 4


class ErrorLecturaINA(Exception):
    """La imagen no tiene la tabla esperada o no se pudo leer con seguridad."""


def _tramos(mascara):
    """[(inicio, fin)] de los tramos consecutivos de True."""
    salida, ini = [], None
    for i, v in enumerate(mascara):
        if v and ini is None:
            ini = i
        elif not v and ini is not None:
            salida.append((ini, i))
            ini = None
    if ini is not None:
        salida.append((ini, len(mascara)))
    return salida


def _tramo_mas_largo_por_fila(mascara):
    """Largo del tramo consecutivo de True mas largo de cada fila de una matriz."""
    corrida = np.zeros(mascara.shape[0], dtype=int)
    mejor = np.zeros(mascara.shape[0], dtype=int)
    for j in range(mascara.shape[1]):
        corrida = (corrida + 1) * mascara[:, j]
        mejor = np.maximum(mejor, corrida)
    return mejor


def _centros(indices):
    """Agrupa indices consecutivos (una linea de 2 px) y devuelve el centro de cada grupo."""
    grupos, actual = [], []
    for i in indices:
        if actual and i != actual[-1] + 1:
            grupos.append(actual)
            actual = []
        actual.append(i)
    if actual:
        grupos.append(actual)
    return [int(round(sum(g) / len(g))) for g in grupos]


def _grilla(gris):
    """(lineas_horizontales, lineas_verticales) de la tabla, en coordenadas de la imagen."""
    alto, ancho = gris.shape
    x0 = int(ancho * FRACCION_IZQUIERDA)
    tinta = gris[:, x0:] < UMBRAL_TINTA
    hs = np.where(_tramo_mas_largo_por_fila(tinta) >= LARGO_LINEA_H)[0].tolist()
    vs = np.where(_tramo_mas_largo_por_fila(tinta.T) >= LARGO_LINEA_V)[0].tolist()
    return _centros(hs), [x + x0 for x in _centros(vs)]


def _separar_pegados(oscuridad, tramo):
    """Parte un tramo demasiado ancho por la columna con menos tinta."""
    ini, fin = tramo
    if fin - ini <= ANCHO_MAX_CARACTER:
        return [tramo]
    tinta = oscuridad[:, ini:fin].sum(axis=0)
    lo, hi = 4, (fin - ini) - 4
    if hi <= lo:
        return [tramo]
    corte = ini + lo + int(np.argmin(tinta[lo:hi]))
    return (_separar_pegados(oscuridad, (ini, corte)) +
            _separar_pegados(oscuridad, (corte, fin)))


def _glifos(oscuridad):
    """Recortes de cada caracter de una celda: [(matriz_lienzo, ancho, alto, desde_arriba)]."""
    columnas = (oscuridad >= UMBRAL_GLIFO).any(axis=0)
    salida = []
    for tramo in _tramos(columnas):
        for ini, fin in _separar_pegados(oscuridad, tramo):
            recorte = oscuridad[:, ini:fin]
            filas = np.where((recorte >= UMBRAL_GLIFO).any(axis=1))[0]
            if len(filas) == 0:
                continue
            arriba, abajo = filas.min(), filas.max() + 1
            caja = recorte[arriba:abajo].astype(float) / 255.0
            salida.append({"matriz": _al_lienzo(caja), "ancho": fin - ini,
                           "alto": abajo - arriba, "arriba": int(arriba)})
    return salida


def _al_lienzo(caja):
    """Pone el caracter en un lienzo fijo, alineado abajo (todos apoyan en la
    misma linea de base) y a la izquierda."""
    lienzo = np.zeros((LIENZO_ALTO, LIENZO_ANCHO))
    h = min(caja.shape[0], LIENZO_ALTO)
    w = min(caja.shape[1], LIENZO_ANCHO)
    lienzo[LIENZO_ALTO - h:, :w] = caja[caja.shape[0] - h:, :w]
    return lienzo


def _hex_a_matriz(filas):
    return np.array([[int(fila[i:i + 2], 16) for i in range(0, len(fila), 2)]
                     for fila in filas], dtype=float) / 255.0


def matriz_a_hex(matriz):
    return ["".join("%02x" % int(round(v * 255)) for v in fila) for fila in matriz]


_plantillas_cache = None
CORRIMIENTOS = [(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]


def _plantillas():
    """(caracteres, pila): `pila[i]` es el lienzo de una plantilla del caracter
    `caracteres[i]`. Hay varias por caracter (el suavizado del borde cambia con la
    posicion fraccionaria del texto)."""
    global _plantillas_cache
    if _plantillas_cache is None:
        try:
            with open(PLANTILLAS_PATH, "r", encoding="utf-8") as f:
                crudo = json.load(f)
        except (OSError, ValueError) as e:
            raise ErrorLecturaINA("faltan las plantillas de caracteres (%s)" % e)
        caracteres, matrices = [], []
        for car, variantes in crudo.items():
            for filas in variantes:
                caracteres.append(car)
                matrices.append(_hex_a_matriz(filas))
        _plantillas_cache = (caracteres, np.stack(matrices))
    return _plantillas_cache


def _distancias(matriz, pila):
    """Diferencia media de un lienzo contra cada plantilla, tolerando un pixel de
    corrimiento (el suavizado del borde cambia segun la posicion fraccionaria del
    texto): se queda con el mejor de los 9 corrimientos."""
    corridas = np.stack([np.roll(np.roll(matriz, dy, axis=0), dx, axis=1)
                         for dy, dx in CORRIMIENTOS])                 # (9, alto, ancho)
    return np.abs(corridas[:, None] - pila[None]).mean(axis=(2, 3)).min(axis=0)


def _reconocer(glifo, plantillas):
    """(caracter, distancia) del mejor candidato, o (None, distancia) si no es de fiar."""
    # El guion es una raya corta en el medio del renglon: no esta en las plantillas
    # (nunca aparecio en las tablas de las que salieron) y es inconfundible por forma.
    if glifo["alto"] <= 3 and glifo["ancho"] >= 4:
        return "-", 0.0
    caracteres, pila = plantillas
    dist = _distancias(glifo["matriz"], pila)
    # La mejor distancia de cada caracter (varias plantillas por caracter).
    por_caracter = {}
    for car, d in zip(caracteres, dist):
        if d < por_caracter.get(car, 9.0):
            por_caracter[car] = float(d)
    orden = sorted(por_caracter.items(), key=lambda kv: kv[1])
    (mejor, d1), (_, d2) = orden[0], orden[1]
    if d1 > DISTANCIA_MAXIMA or d2 - d1 < MARGEN_AMBIGUEDAD:
        return None, d1
    return mejor, d1


def segmentar_tabla(gris):
    """Para cada fila de datos: (glifos_de_la_fecha, glifos_del_nivel).

    Levanta ErrorLecturaINA si no encuentra la grilla. `gris` es un array 2D uint8.
    """
    hs, vs = _grilla(gris)
    if len(hs) < MIN_FILAS + 2 or len(vs) < 3:
        raise ErrorLecturaINA("no encontré la tabla de niveles en la imagen "
                              "(%d líneas horizontales, %d verticales)" % (len(hs), len(vs)))
    oscuridad = 255 - gris.astype(int)
    filas = []
    # La primera fila es el encabezado ("Fecha", "Nivel").
    for y0, y1 in zip(hs[1:-1], hs[2:]):
        celdas = []
        for x0, x1 in ((vs[0], vs[1]), (vs[1], vs[2])):
            celdas.append(_glifos(oscuridad[y0 + 2:y1 - 1, x0 + 2:x1 - 1]))
        filas.append(tuple(celdas))
    return filas


def _leer_texto(glifos, plantillas, parar_en_h=False):
    texto = []
    for g in glifos:
        car, _ = _reconocer(g, plantillas)
        if car is None:
            raise ErrorLecturaINA("hay un carácter de la tabla que no reconozco")
        if parar_en_h and car == "h":
            break
        texto.append(car)
    return "".join(texto)


def leer_tabla(gris):
    """[(dia, hora, nivel)] tal como figuran en la tabla, de arriba hacia abajo."""
    plantillas = _plantillas()
    filas = []
    for fecha, nivel in segmentar_tabla(gris):
        t_fecha = _leer_texto(fecha, plantillas, parar_en_h=True)
        t_nivel = _leer_texto(nivel, plantillas)
        if not t_fecha.isdigit() or len(t_fecha) < 3:
            raise ErrorLecturaINA("fecha ilegible en la tabla: %r" % t_fecha)
        try:
            valor = float(t_nivel)
        except ValueError:
            raise ErrorLecturaINA("nivel ilegible en la tabla: %r" % t_nivel)
        filas.append((int(t_fecha[:-2]), int(t_fecha[-2:]), valor))
    if len(filas) < MIN_FILAS:
        raise ErrorLecturaINA("la tabla trae solo %d filas" % len(filas))
    return filas


# ── Fechas ───────────────────────────────────────────────────────────────────

def _mes_desplazado(anio, mes, delta):
    n = anio * 12 + (mes - 1) + delta
    return n // 12, n % 12 + 1


def resolver_fecha(dia, hora, referencia):
    """datetime de una fila "21 18hrs". La tabla no trae mes ni año: se toma el
    mes (anterior, actual o siguiente) que deja la fecha mas cerca de la
    referencia, que es el momento en que se bajo la imagen."""
    mejor = None
    for delta in (-1, 0, 1):
        anio, mes = _mes_desplazado(referencia.year, referencia.month, delta)
        try:
            candidata = datetime(anio, mes, dia, hora)
        except ValueError:
            continue            # 31 de un mes de 30 dias, 29 de febrero...
        if mejor is None or abs(candidata - referencia) < abs(mejor - referencia):
            mejor = candidata
    if mejor is None:
        raise ErrorLecturaINA("fecha imposible en la tabla: día %s, %s hs" % (dia, hora))
    return mejor


def fechar(filas, referencia):
    """[(datetime, nivel)] ya verificado: en orden, sin saltos raros y con niveles
    que tengan sentido para San Fernando."""
    fechadas = [(resolver_fecha(d, h, referencia), n) for d, h, n in filas]
    pasos = {fechadas[i + 1][0] - fechadas[i][0] for i in range(len(fechadas) - 1)}
    if len(pasos) != 1 or next(iter(pasos)) <= timedelta(0):
        raise ErrorLecturaINA("las fechas de la tabla no avanzan de a un paso fijo: %s"
                              % sorted(str(p) for p in pasos))
    for _, nivel in fechadas:
        if not -2.0 <= nivel <= 6.0:
            raise ErrorLecturaINA("nivel fuera de lo esperable: %s m" % nivel)
    return fechadas


# ── Datos listos para usar ───────────────────────────────────────────────────

JSON_PATH = os.path.join(BASE_PATH, "mareas_ina.json")
_memoria = {}       # {"mtime": ..., "datos": ...}


def _log(msg):
    try:
        print("[mareas_ina] %s" % msg)
    except Exception:
        pass


def _mtime_png():
    try:
        return os.path.getmtime(PNG_PATH)
    except OSError:
        return None


def _leer_json():
    try:
        with open(JSON_PATH, "r", encoding="utf-8") as f:
            crudo = json.load(f)
        return {"png_mtime": crudo["png_mtime"],
                "descargado": datetime.fromisoformat(crudo["descargado"]),
                "filas": [(datetime.fromisoformat(c), float(n)) for c, n in crudo["filas"]]}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _guardar_json(datos):
    crudo = {"estacion": ESTACION, "png_mtime": datos["png_mtime"],
             "descargado": datos["descargado"].isoformat(timespec="minutes"),
             "filas": [[c.isoformat(timespec="minutes"), n] for c, n in datos["filas"]]}
    temporal = JSON_PATH + ".tmp"
    try:
        with open(temporal, "w", encoding="utf-8") as f:
            json.dump(crudo, f, ensure_ascii=False, indent=1)
        os.replace(temporal, JSON_PATH)
    except OSError as e:
        _log("no pude guardar %s: %s" % (JSON_PATH, e))


def leer_png(ruta=PNG_PATH, referencia=None):
    """Lee la tabla de un grafico del INA. Levanta ErrorLecturaINA si no se puede
    con seguridad. `referencia` es cuando se bajo la imagen (por defecto, la fecha
    del archivo)."""
    if referencia is None:
        referencia = desde_timestamp(os.path.getmtime(ruta))
    try:
        gris = np.array(Image.open(ruta).convert("L"))
    except (OSError, ValueError) as e:
        raise ErrorLecturaINA("no pude abrir la imagen: %s" % e)
    return fechar(leer_tabla(gris), referencia)


def datos():
    """{"filas": [(datetime, nivel)], "descargado": datetime} o None.

    Lee la tabla de marea.png cuando la imagen es nueva y guarda el resultado en
    mareas_ina.json; mientras la imagen no cambie, usa lo guardado. Si una imagen
    nueva no se puede leer, se queda con el ultimo resultado bueno (que trae sus
    propias fechas, asi que el aviso de dato vencido sigue funcionando).
    """
    mtime = _mtime_png()
    if mtime is not None and _memoria.get("mtime") == mtime:
        return _memoria["datos"]

    guardado = _leer_json()
    if mtime is not None and guardado and guardado["png_mtime"] == mtime:
        resultado = guardado
    elif mtime is not None:
        try:
            filas = leer_png(PNG_PATH, desde_timestamp(mtime))
            resultado = {"png_mtime": mtime, "descargado": desde_timestamp(mtime),
                         "filas": filas}
            _guardar_json(resultado)
            _log("tabla leída: %d filas, de %s a %s" % (len(filas), filas[0][0], filas[-1][0]))
        except ErrorLecturaINA as e:
            _log("NO pude leer la tabla de marea.png (%s); uso la última lectura buena." % e)
            resultado = guardado
    else:
        resultado = guardado        # no hay imagen: lo ultimo que se supo

    if mtime is not None:
        _memoria.update(mtime=mtime, datos=resultado)
    return resultado


def filas(referencia=None, desde_hace=timedelta(hours=1)):
    """[(datetime, nivel)] de lo que todavia sirve: desde una hora antes de la
    referencia en adelante."""
    d = datos()
    if not d:
        return []
    ref = referencia or ahora()
    return [f for f in d["filas"] if f[0] >= ref - desde_hace]


def ultima_fila():
    """datetime de la ultima fila de la tabla, o None si no hay datos."""
    d = datos()
    return d["filas"][-1][0] if d else None


# ── Lectura de la curva: sube o baja ─────────────────────────────────────────

UMBRAL_ESTABLE = 0.05       # menos que esto entre dos puntos es "se mantiene"


def tendencia(referencia=None):
    """{"direccion": 'subiendo'|'bajando'|'estable', "desde": (cuando, nivel),
    "hasta": (cuando, nivel)} o None si la tabla no alcanza.

    La tabla trae niveles cada 6 horas, no la hora de la pleamar. Si hay un punto
    ya pasado y uno por venir, se compara ese par (es lo que pasa ahora); si la
    imagen es reciente y solo hay futuros, se compara el primero con el segundo,
    y el que llama lo presenta como "a partir de las X".
    """
    d = datos()
    if not d:
        return None
    ref = referencia or ahora()
    pasadas = [f for f in d["filas"] if f[0] <= ref]
    futuras = [f for f in d["filas"] if f[0] > ref]
    if pasadas and futuras:
        a, b = pasadas[-1], futuras[0]
    elif len(futuras) >= 2:
        a, b = futuras[0], futuras[1]
    else:
        return None
    dif = b[1] - a[1]
    direccion = "estable" if abs(dif) < UMBRAL_ESTABLE else ("subiendo" if dif > 0 else "bajando")
    return {"direccion": direccion, "desde": a, "hasta": b, "es_ahora": bool(pasadas and futuras)}


# ── Texto ────────────────────────────────────────────────────────────────────

DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
ICONOS = {"muy baja": "🟤", "baja": "🟡", "normal": "🟢", "alta": "🟠",
          "muy alta": "🔴", "evacuación": "🚨"}


def fmt_num(n):
    return ("%g" % n).replace(".", ",") if n != int(n) else ("%.1f" % n).replace(".", ",")


def fmt_dia(c):
    return "%s %s" % (DIAS[c.weekday()], c.strftime("%d/%m"))


def fmt_hs(c):
    return "%02d hs" % c.hour


def _extremos(lista):
    """(maximo, minimo) como (cuando, nivel). Si hay empate, el primero."""
    return (max(lista, key=lambda f: f[1]), min(lista, key=lambda f: f[1]))


def texto(referencia=None, html=False, markdown=False):
    """Pronostico en texto para San Fernando, o '' si no hay nada vigente.

    html=True resalta con <b> (Telegram); markdown=True con ** (chat web); sin
    ninguno, texto plano.
    """
    ref = referencia or ahora()
    lista = filas(ref)
    if not lista:
        return ""

    def negrita(s):
        if html:
            return "<b>%s</b>" % s
        return "**%s**" % s if markdown else s

    out = [negrita("📊 PRONÓSTICO DE MAREAS · INA"),
           negrita("🚢 %s" % ESTACION), ""]

    t = tendencia(ref)
    if t:
        flecha = {"subiendo": "⬆️", "bajando": "⬇️", "estable": "➡️"}[t["direccion"]]
        (c1, n1), (c2, n2) = t["desde"], t["hasta"]
        verbo = {"subiendo": "sube", "bajando": "baja", "estable": "se mantiene"}[t["direccion"]]
        if t["es_ahora"]:
            out.append("%s Ahora el agua %s: de %s m (%s) a %s m (%s)." % (
                flecha, verbo, fmt_num(n1), fmt_hs(c1), fmt_num(n2), fmt_hs(c2)))
        else:
            out.append("%s A partir de las %s el agua %s: de %s m a %s m (%s)." % (
                flecha, fmt_hs(c1), verbo, fmt_num(n1), fmt_num(n2), fmt_hs(c2)))
        out.append("")

    dia_actual = None
    for c, n in lista:
        if c.date() != dia_actual:
            dia_actual = c.date()
            out.append("📅 " + negrita(fmt_dia(c).capitalize()))
        etiqueta = frase(n)
        icono = ICONOS.get(clasificar(n), "▫️")
        out.append("%s %s · %s m%s" % (icono, fmt_hs(c), negrita(fmt_num(n)),
                                       (" · " + etiqueta) if etiqueta else ""))

    if len(lista) >= 3:
        (cmax, nmax), (cmin, nmin) = _extremos(lista)
        out += ["", "📈 Más alto: %s m (%s, %s) · 📉 más bajo: %s m (%s, %s)" % (
            fmt_num(nmax), fmt_dia(cmax), fmt_hs(cmax), fmt_num(nmin), fmt_dia(cmin), fmt_hs(cmin))]

    out += ["", REFERENCIA_TEXTO + ".",
            "Niveles pronosticados cada 6 horas, referidos al cero local de San Fernando. "
            "La curva completa está en el gráfico. Fuente: INA."]
    return "\n".join(out)


def contexto_llm(referencia=None):
    """Lo que ve el LLM (el 'RAG' de mareas): la tabla completa con su lectura."""
    ref = referencia or ahora()
    lista = filas(ref)
    if not lista:
        return ("No hay pronóstico de mareas del INA disponible en este momento: "
                "no lo inventes, decile al usuario que consulte el gráfico en /mareas.")
    out = ["PRONÓSTICO DE NIVELES DEL RÍO - INA, estación %s." % ESTACION,
           "Hora actual: %s." % ref.strftime("%d/%m/%Y %H:%M"),
           "Niveles pronosticados en metros, cada 6 horas, referidos al cero local. "
           "No hay horarios exactos de pleamar ni bajamar: la pleamar y la bajamar "
           "caen entre dos de estos puntos. No inventes valores para otras horas."]
    for c, n in lista:
        etiqueta = frase(n)
        out.append("- %s %s hs: %s m%s" % (fmt_dia(c), "%02d:00" % c.hour, fmt_num(n),
                                           (" (%s)" % etiqueta) if etiqueta else ""))
    (cmax, nmax), (cmin, nmin) = _extremos(lista)
    out.append("Máximo de la tabla: %s m (%s %s). Mínimo: %s m (%s %s)." % (
        fmt_num(nmax), fmt_dia(cmax), fmt_hs(cmax), fmt_num(nmin), fmt_dia(cmin), fmt_hs(cmin)))
    t = tendencia(ref)
    if t:
        cuando = "Ahora" if t["es_ahora"] else "A partir de las %s" % t["desde"][0].strftime("%H:%M")
        out.append("Tendencia: %s el nivel está %s (de %s m a %s m entre las %s y las %s)." % (
            cuando, t["direccion"], fmt_num(t["desde"][1]), fmt_num(t["hasta"][1]),
            t["desde"][0].strftime("%H:%M"), t["hasta"][0].strftime("%H:%M")))
    return "\n".join(out)
