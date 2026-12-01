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
# La pagina dejo de traer la tabla en el HTML. Ahora /oceanografia/pronostico.asp
# es un cliente JavaScript que le pide los datos a la API publica del SHN y arma
# la tabla en el navegador: el HTML que baja no tiene NI UN <table>. Por eso
# soup.find("table") no encontraba nada y el scraper venia fallando.
#
# Se intenta primero la API, que es de donde sale el dato y no necesita
# navegador ni esperar a que renderice. Si no contesta, se cae al camino viejo:
# dejar que Selenium ejecute el JS y parsear la tabla que quedo armada. Las
# columnas que arma el JS son LUGAR / ESTADO / HORA / ALTURA / FECHA, o sea la
# misma forma que ya esperaba el parser, con el nombre del puerto solo en su
# primera fila.

API_MAREAS = "https://api.shn.gob.ar/pronostico-mareologico/ultimo"
PUERTO_BUSCADO = "SAN FERNANDO"


def _hora_iso(iso):
    """'2026-10-20T07:00:00-03:00' -> '07:00'"""
    return iso[11:16]


def _fecha_iso(iso):
    """'2026-10-20T07:00:00-03:00' -> '20/10/2026'"""
    anio, mes, dia = iso[:10].split("-")
    return f"{dia}/{mes}/{anio}"


def _mareas_desde_api():
    """(filas, validez) desde la API del SHN. Cada fila es
    [extremo, hora, altura, fecha]. Levanta excepcion si no sirve."""
    import json

    req = urllib.request.Request(API_MAREAS, headers={
        "Accept": "application/json",
        # Identificarse, no disfrazarse: muchos servidores rechazan el
        # User-Agent por defecto de urllib.
        "User-Agent": "DeltixBot/1.0 (bot comunitario del Delta del Parana)",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        datos = json.loads(resp.read().decode("utf-8"))

    filas = []
    for zona in datos.get("zonas", []):
        for puerto in zona.get("puertos", []):
            if PUERTO_BUSCADO in (puerto.get("puerto") or "").upper():
                for v in puerto.get("valores", []):
                    filas.append([
                        str(v.get("extremo", "")).strip(),
                        str(v.get("hora", "")).strip(),
                        str(v.get("altura", "")).strip(),
                        str(v.get("fecha", "")).strip(),
                    ])

    validez = ""
    desde, hasta = datos.get("desde"), datos.get("hasta")
    if desde and hasta:
        # Mismo texto que mostraba la pagina.
        validez = (f"VALIDO DESDE LAS {_hora_iso(desde)} Hs DE {_fecha_iso(desde)} "
                   f"HASTA LAS {_hora_iso(hasta)} Hs DE {_fecha_iso(hasta)}")
    return filas, validez


def _tabla_de_mareas(soup):
    """La tabla del pronostico entre todas las de la pagina, o None.

    Antes se tomaba soup.find("table"), o sea la primera del documento:
    cualquier tabla de layout o de menu se llevaba puesto el scraper."""
    def _califica(tabla):
        txt = tabla.get_text(" ", strip=True).upper()
        return ("PLEAMAR" in txt or "BAJAMAR" in txt) and PUERTO_BUSCADO in txt

    candidatas = [t for t in soup.find_all("table") if _califica(t)]
    # La mas interna: una tabla de layout que envuelva a la buena tambien
    # contiene el texto, y si no nos llevariamos el envoltorio.
    for t in candidatas:
        if not any(o is not t and o in t.find_all("table") for o in candidatas):
            return t
    return None


def _mareas_desde_dom(driver):
    """(filas, validez) renderizando la pagina con Selenium. Respaldo para
    cuando la API no contesta."""
    from bs4 import BeautifulSoup

    driver.get("https://www.hidro.gov.ar/oceanografia/pronostico.asp")
    # El JS pide la API y recien ahi arma la tabla: se espera a que aparezca en
    # vez de dormir un rato fijo y cruzar los dedos.
    tabla = None
    soup = None
    for _ in range(20):
        time.sleep(1)
        soup = BeautifulSoup(driver.page_source, "html.parser")
        tabla = _tabla_de_mareas(soup)
        if tabla is not None:
            break
    if tabla is None:
        raise RuntimeError(
            f"la pagina no mostro la tabla despues de 20s "
            f"({len(soup.find_all('table')) if soup else 0} tablas en el DOM)")

    filas = []
    mirando = False
    for row in tabla.find_all("tr"):
        # th de respaldo por si la fila del puerto es encabezado.
        celdas = row.find_all("td") or row.find_all("th")
        cols = [c.get_text(" ", strip=True) for c in celdas]
        if len(cols) >= 5:
            # LUGAR / ESTADO / HORA / ALTURA / FECHA. El nombre del puerto va
            # solo en la primera fila de cada puerto, asi que se arrastra hasta
            # que aparezca otro.
            if cols[0]:
                mirando = PUERTO_BUSCADO in cols[0].upper()
            if mirando:
                filas.append(cols[1:5])

    validez = ""
    for tag in soup.find_all(string=lambda t: t and "VALIDO" in t.upper() and "DESDE" in t.upper()):
        validez = " ".join(tag.parent.get_text(separator=" ").split())[:250]
        break
    return filas, validez


try:
    log("Hidrografía: pidiendo datos a la API del SHN...")
    try:
        filas, validez = _mareas_desde_api()
        origen = "API"
    except Exception as e_api:
        log(f"Hidrografía: la API no sirvió ({e_api}); probando con el navegador.")
        if driver is None:
            raise RuntimeError(f"API falló ({e_api}) y no hay Selenium para el respaldo")
        filas, validez = _mareas_desde_dom(driver)
        origen = "DOM"

    # Si no se parseo nada, NO se escribe. Antes se escribia el string vacio y
    # se perdia el ultimo dato bueno, justo cuando la pagina cambiaba y era
    # cuando mas falta hacia conservarlo. El bot prefiere un dato viejo, que ya
    # avisa solo que esta viejo, antes que ninguno.
    if not filas:
        raise RuntimeError(f"no se encontró ninguna fila de {PUERTO_BUSCADO} "
                           f"(origen {origen}). No se toca table_data.txt.")

    table_text = f"{PUERTO_BUSCADO}\nTipo\tHora\tAltura\tFecha\n"
    for f_ in filas:
        table_text += f"{f_[0]}\t{f_[1]}\t{f_[2]}\t{f_[3]}\n"
    with open("/home/facundol/deltix/table_data.txt", "w", encoding="utf-8") as f:
        f.write(table_text)

    # Mismo criterio: no pisar lo bueno con vacío.
    if validez:
        with open("/home/facundol/deltix/validity.txt", "w", encoding="utf-8") as f:
            f.write(validez)
    else:
        log("AVISO: sin texto de validez; se deja el anterior.")

    log(f"Hidrografía OK por {origen} — {len(filas)} filas de {PUERTO_BUSCADO}. "
        f"Validez: '{validez}'")

except Exception as e:
    log(f"ERROR Hidrografía: {e}\n{traceback.format_exc()}")

log("scraping.py finalizado.")
