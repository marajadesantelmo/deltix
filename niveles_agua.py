# -*- coding: utf-8 -*-
"""
Escala de altura del agua en el Delta.

Referencia del equipo Deltix para interpretar las alturas de la tabla de
Hidrografia Naval, que vienen en metros y sin ninguna lectura: "0.45" no le dice
nada a nadie que no viva midiendo el rio.

Bandas (cada piso entra en la banda de arriba: 1,00 m ya es "normal"):
    menos de 0,40 m   muy baja
    0,40 a 1 m        baja
    1 a 2,5 m         normal
    2,5 a 3 m         alta
    3 a 4 m           muy alta
    4 m o mas         evacuacion

La etiqueta sale del numero de la tabla tal cual: no suma el ajuste del alerta
de Hidrografia ("treinta centimetros sobre los valores indicados...").

Vive en un modulo propio, como interislena_museo y mareas_frescura, porque lo
usan deltix_funciones (Telegram) y web_app (Flask), que no se importan entre si.
"""

# (piso en metros, etiqueta). De mayor a menor: se devuelve la primera que entra.
BANDAS = [
    (4.0,  "evacuación"),
    (3.0,  "muy alta"),
    (2.5,  "alta"),
    (1.0,  "normal"),
    (0.40, "baja"),
    (0.0,  "muy baja"),
]

# Referencia corta para el usuario, debajo de una lista de alturas. Tambien es la
# misma escala de BANDAS: si se toca una hay que tocar la otra.
REFERENCIA_TEXTO = ("Referencia: agua muy baja menos de 0,4 m · baja de 0,4 a 1 m · "
                    "normal de 1 a 2,5 m · alta de 2,5 a 3 m · muy alta desde 3 m")

# Texto para el LLM. Es la misma escala de BANDAS escrita en prosa: si se toca
# una hay que tocar la otra, por eso estan pegadas.
ESCALA_PARA_LLM = (
    "Escala de altura del agua en el Delta, para interpretar las alturas en metros "
    "de la tabla: menos de 0,40 m es MUY BAJA; de 0,40 a 1 m es BAJA; de 1 a 2,5 m es "
    "NORMAL; de 2,5 a 3 m es ALTA; de 3 a 4 m es MUY ALTA; 4 m o mas es situacion de "
    "EVACUACION. "
    "Usa esta escala para decir si el agua va a estar baja, normal o alta, en vez de dar "
    "el numero solo. Si la altura llega a 3 m o mas, avisale al usuario que es una "
    "creciente importante; si llega a 4 m, decile que es situacion de evacuacion y "
    "que se contacte con Prefectura. No inventes alturas que no esten en la tabla."
)


def clasificar(altura):
    """Etiqueta para una altura en metros. None si no es un numero usable.

    Acepta el string crudo de la tabla, que puede venir '---' o con coma decimal.
    """
    if altura is None:
        return None
    if isinstance(altura, str):
        altura = altura.strip().replace(',', '.')
        if altura.strip('-') == '':
            return None          # las filas sin dato vienen '---'
    try:
        metros = float(altura)
    except (TypeError, ValueError):
        return None
    for piso, etiqueta in BANDAS:
        if metros >= piso:
            return etiqueta
    return None


def describir(altura):
    """'0.45' -> 'baja'. Devuelve '' si no se puede clasificar, para poder
    concatenarlo sin chequear."""
    etiqueta = clasificar(altura)
    return etiqueta or ""


def frase(altura):
    """Texto listo para pegar despues de la altura en un mensaje. La banda de
    evacuacion no se escribe como adjetivo ('agua evacuacion' no quiere decir
    nada): va como alerta."""
    etiqueta = clasificar(altura)
    if etiqueta is None:
        return ""
    if etiqueta == "evacuación":
        return "⚠️ NIVEL DE EVACUACIÓN"
    return "agua %s" % etiqueta
