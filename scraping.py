"""
scraping.py — Actualiza imágenes y datos de mareas, WindGurú e Hidrografía.

Cada sección es independiente: si una falla, las demás siguen ejecutándose.
Pensado para correr como tarea programada en PythonAnywhere.
"""

import urllib.request
import time
import traceback
from datetime import datetime
from hora_local import ahora

LOG_PATH = "/home/facundol/deltix/scraping.log"

def log(msg):
    ts = ahora().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass

# ── 1. Mareas INA (descarga directa, sin Selenium) ───────────────────────────

try:
    log("Descargando imagen de mareas INA...")
    req = urllib.request.Request(
        "https://alerta.ina.gob.ar/ina/42-RIODELAPLATA/productos/Prono_SanFernando.png",
        headers={"User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    with open("/home/facundol/deltix/marea.png", "wb") as f:
        f.write(data)
    log(f"Mareas INA OK — {len(data):,} bytes guardados.")
except Exception as e:
    log(f"ERROR mareas INA: {e}\n{traceback.format_exc()}")

# ── 2. WindGurú (Selenium) ────────────────────────────────────────────────────

try:
    log("Iniciando Selenium para WindGurú...")
    from selenium import webdriver

    options = webdriver.ChromeOptions()
    options.add_argument("--no-sandbox")
    options.add_argument("--headless")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-dev-shm-usage")

    driver = webdriver.Chrome(options=options)
    driver.get("https://www.windguru.cz/632702")
    time.sleep(20)
    driver.save_screenshot("/home/facundol/deltix/windguru.png")
    log("WindGurú OK.")
except Exception as e:
    log(f"ERROR WindGurú: {e}\n{traceback.format_exc()}")
    driver = None

# ── 3. Hidrografía Naval ─────────────────────────────────────────────────────
# La pagina de pronostico se rehizo: /oceanografia/pronostico.asp ya no trae la
# tabla en el HTML, es un cliente JavaScript que le pide los datos a la API del
# SHN. Y esa API esta detras de Cloudflare, que contesta 403 a cualquier IP de
# datacenter: desde PythonAnywhere no entra ni urllib ni el navegador (por eso
# tampoco servia renderizar la pagina con Selenium, el JS se come el mismo 403).
#
# Asi que el dato se saca de Datos Abiertos del SHN, de las Tablas de Marea, que
# estan en www.hidro.gov.ar (sin Cloudflare) y se piden por POST:
#
#     https://www.hidro.gov.ar/DA/DatosAbiertos.asp
#
# OJO, no es exactamente el mismo dato: son las predicciones astronomicas, SIN
# la correccion meteorologica que traia el pronostico. Con sudestada o bajante
# fuerte la altura real se despega de la predicha. Por eso se sigue intentando
# primero la API del pronostico: si algun dia contesta, gana ese dato.

API_PRONOSTICO = "https://api.shn.gob.ar/pronostico-mareologico/ultimo"
TABLAS_MAREA = "https://www.hidro.gov.ar/Oceanografia/Tmareas/RE_TablasDeMarea.asp"
PUERTO_BUSCADO = "SAN FERNANDO"
LOCALIDAD_SHN = "SANF"          # codigo de San Fernando en el formulario
UA = "DeltixBot/1.0 (bot comunitario del Delta del Parana)"


def _hora_iso(iso):
    """'2026-10-20T07:00:00-03:00' -> '07:00'"""
    return iso[11:16]


def _fecha_iso(iso):
    """'2026-10-20T07:00:00-03:00' -> '20/10/2026'"""
    anio, mes, dia = iso[:10].split("-")
    return f"{dia}/{mes}/{anio}"


def _mareas_desde_api():
    """(filas, validez) del pronostico mareologico, que incluye la correccion
    meteorologica. Cada fila es [tipo, hora, altura, fecha]."""
    import json

    req = urllib.request.Request(API_PRONOSTICO, headers={
        "Accept": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as resp:
        datos = json.loads(resp.read().decode("utf-8"))

    filas = []
    for zona in datos.get("zonas", []):
        for puerto in zona.get("puertos", []):
            if PUERTO_BUSCADO in (puerto.get("puerto") or "").upper():
                for v in puerto.get("valores", []):
                    filas.append([str(v.get("extremo", "")).strip(),
                                  str(v.get("hora", "")).strip(),
                                  str(v.get("altura", "")).strip(),
                                  str(v.get("fecha", "")).strip()])
    validez = ""
    desde, hasta = datos.get("desde"), datos.get("hasta")
    if desde and hasta:
        validez = (f"VALIDO DESDE LAS {_hora_iso(desde)} Hs DE {_fecha_iso(desde)} "
                   f"HASTA LAS {_hora_iso(hasta)} Hs DE {_fecha_iso(hasta)}")
    return filas, validez


def _tipo_por_alternancia(serie):
    """Las Tablas de Marea dan dia, hora y altura, pero NO dicen si cada valor
    es pleamar o bajamar. Se deduce de la forma de la curva: un valor mayor que
    sus dos vecinos es pleamar, uno menor es bajamar. Sobre el mes entero, para
    que los extremos de cada dia tengan vecino del dia de al lado."""
    tipos = []
    for i, (_, _, altura) in enumerate(serie):
        previo = serie[i - 1][2] if i > 0 else None
        siguiente = serie[i + 1][2] if i < len(serie) - 1 else None
        if previo is None:
            tipos.append("PLEAMAR" if siguiente is not None and altura > siguiente else "BAJAMAR")
        elif siguiente is None:
            tipos.append("PLEAMAR" if altura > previo else "BAJAMAR")
        elif altura >= previo and altura >= siguiente:
            tipos.append("PLEAMAR")
        else:
            tipos.append("BAJAMAR")
    return tipos


def _mareas_desde_tablas():
    """(filas, validez) desde las Tablas de Marea de Datos Abiertos. Devuelve
    solo las de hoy, para no cambiarle el significado a table_data.txt."""
    import urllib.parse
    from bs4 import BeautifulSoup

    hoy = ahora().date()
    cuerpo = urllib.parse.urlencode({
        "Localidad": LOCALIDAD_SHN,
        "FAnio": str(hoy.year),
        "FMes": f"{hoy.month:02d}",
    }).encode("utf-8")
    req = urllib.request.Request(TABLAS_MAREA, data=cuerpo, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        soup = BeautifulSoup(resp.read(), "html.parser")   # que detecte el encoding

    # El mes viene partido en dos tablas (1-15 y 16-31), ambas con encabezado
    # DIA / HORA:MIN / ALTURA (m), y el dia solo en su primera fila.
    serie = []
    for tabla in soup.find_all("table"):
        filas_tabla = tabla.find_all("tr")
        if not filas_tabla:
            continue
        enc = [c.get_text(" ", strip=True).upper()
               for c in filas_tabla[0].find_all(["td", "th"])]
        if not (len(enc) >= 3 and "DIA" in enc[0] and "HORA" in enc[1]):
            continue
        dia = None
        for row in filas_tabla[1:]:
            cols = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
            if len(cols) < 3:
                continue
            if cols[0].strip():
                dia = cols[0].strip()
            if not dia or ":" not in cols[1]:
                continue
            try:
                altura = float(cols[2].replace(",", "."))   # vienen con coma
            except ValueError:
                continue
            serie.append((int(dia), cols[1].strip(), altura))

    serie.sort(key=lambda r: (r[0], r[1]))
    tipos = _tipo_por_alternancia(serie)

    filas = []
    for (dia, hora, altura), tipo in zip(serie, tipos):
        if dia == hoy.day:
            filas.append([tipo, hora, f"{altura:.2f}", hoy.strftime("%d/%m/%Y")])

    validez = ("tabla de predicción de mareas del SHN para "
               f"{hoy.strftime('%d/%m/%Y')} — es la marea astronómica, sin "
               "corrección por viento")
    return filas, validez


try:
    log("Hidrografía: pidiendo el pronóstico a la API del SHN...")
    try:
        filas, validez = _mareas_desde_api()
        origen = "API de pronóstico (con corrección meteorológica)"
    except Exception as e_api:
        log(f"Hidrografía: la API no contestó ({e_api}); "
            f"voy a las Tablas de Marea de Datos Abiertos.")
        filas, validez = _mareas_desde_tablas()
        origen = "Tablas de Marea (predicción astronómica)"

    # Si no se parseo nada NO se escribe: antes se escribia el string vacio y se
    # perdia el ultimo dato bueno, justo cuando la pagina cambiaba y era cuando
    # mas falta hacia conservarlo. El bot prefiere un dato viejo, que ya avisa
    # solo que esta viejo, antes que ninguno.
    if not filas:
        raise RuntimeError(f"no se encontró ninguna fila de {PUERTO_BUSCADO} "
                           f"({origen}). No se toca table_data.txt.")

    table_text = f"{PUERTO_BUSCADO}\nTipo\tHora\tAltura\tFecha\n"
    for f_ in filas:
        table_text += f"{f_[0]}\t{f_[1]}\t{f_[2]}\t{f_[3]}\n"
    with open("/home/facundol/deltix/table_data.txt", "w", encoding="utf-8") as f:
        f.write(table_text)

    # Mismo criterio: no pisar lo bueno con vacío.
    if validez:
        with open("/home/facundol/deltix/validity.txt", "w", encoding="utf-8") as f:
            f.write(validez)

    log(f"Hidrografía OK por {origen} — {len(filas)} filas de {PUERTO_BUSCADO}.")

except Exception as e:
    log(f"ERROR Hidrografía: {e}\n{traceback.format_exc()}")

log("scraping.py finalizado.")
