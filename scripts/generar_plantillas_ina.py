# -*- coding: utf-8 -*-
"""
generar_plantillas_ina.py — Arma ina_plantillas.json, los caracteres de referencia
con los que mareas_ina.py lee la tabla del grafico del INA.

Se corre a mano, una sola vez (o si hay que sumar un caracter que nunca se vio).
Toma las tablas de tests/fixtures/ina/: cada tabla_X.png es un recorte del grafico
real y tabla_X.json trae lo que dice, escrito a ojo:

    {"origen": [1180, 540], "filas": [[dia, hora, nivel], ...]}

Recorre cada celda, separa los caracteres y los etiqueta con lo que dice el json. Si
la cantidad de caracteres no coincide con el texto esperado, se frena: eso es que la
segmentacion esta fallando, y no se debe guardar una plantilla mal etiquetada.

Uso (desde la raiz del proyecto):
    python scripts/generar_plantillas_ina.py
"""

import glob
import json
import os
import sys

import numpy as np
from PIL import Image

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

import mareas_ina as m   # noqa: E402

FIXTURES = os.path.join(RAIZ, "tests", "fixtures", "ina")
SALIDA = os.path.join(RAIZ, "ina_plantillas.json")
LIENZO = (1600, 1200)


def lienzo_con(tabla_png, origen):
    """El recorte pegado en un lienzo blanco del tamaño del grafico, donde estaba."""
    gris = Image.new("L", LIENZO, 255)
    gris.paste(Image.open(tabla_png).convert("L"), tuple(origen))
    return np.array(gris)


def texto_esperado(fila):
    dia, hora, nivel = fila
    return "%d%02dhrs" % (dia, hora), repr(float(nivel))


def main():
    plantillas = {}
    for png in sorted(glob.glob(os.path.join(FIXTURES, "tabla_*.png"))):
        datos = json.load(open(png[:-4] + ".json", encoding="utf-8"))
        filas = m.segmentar_tabla(lienzo_con(png, datos["origen"]))
        if len(filas) != len(datos["filas"]):
            sys.exit("%s: %d filas segmentadas, %d esperadas" %
                     (os.path.basename(png), len(filas), len(datos["filas"])))
        for (g_fecha, g_nivel), esperado in zip(filas, datos["filas"]):
            t_fecha, t_nivel = texto_esperado(esperado)
            # En la fecha, "hrs" sale como "h", "r", "s"; la "r" y la "s" no se etiquetan
            # (el lector corta en la "h").
            etiquetas_fecha = list(t_fecha[:-2])           # dia y hora + 'h'
            g_fecha = g_fecha[:len(etiquetas_fecha) + 2]   # + "r" y "s"
            if len(g_fecha) != len(etiquetas_fecha) + 2:
                sys.exit("%s: la fecha %r no tiene \"rs\" al final" % (os.path.basename(png), t_fecha))
            g_fecha = g_fecha[:-2]
            if len(g_fecha) != len(etiquetas_fecha) or etiquetas_fecha[-1] != "h":
                sys.exit("%s: la fecha %r se separó en %d caracteres" %
                         (os.path.basename(png), t_fecha, len(g_fecha)))
            if len(g_nivel) != len(t_nivel):
                sys.exit("%s: el nivel %r se separó en %d caracteres" %
                         (os.path.basename(png), t_nivel, len(g_nivel)))
            for glifo, car in list(zip(g_fecha, etiquetas_fecha)) + list(zip(g_nivel, t_nivel)):
                plantillas.setdefault(car, []).append(glifo["matriz"])

    salida = {}
    for car, matrices in sorted(plantillas.items()):
        # Una copia por cada variante distinta (el suavizado cambia con la posición
        # fraccionaria del texto), sin repetir las que son iguales.
        vistas = []
        for mat in matrices:
            if not any(np.abs(mat - v).max() < 0.02 for v in vistas):
                vistas.append(mat)
        salida[car] = [m.matriz_a_hex(v) for v in vistas]
        print("%r: %d variantes" % (car, len(vistas)))

    faltan = [c for c in "0123456789.h" if c not in salida]
    if faltan:
        sys.exit("Faltan caracteres en los ejemplos: %s" % faltan)
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump(salida, f, separators=(",", ":"))
    print("Guardado %s (%d bytes)" % (SALIDA, os.path.getsize(SALIDA)))


if __name__ == "__main__":
    main()
