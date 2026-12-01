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

# ── 3. Hidrografía Naval (Selenium, reutiliza driver si sigue abierto) ────────

try:
    if driver is None:
        log("Selenium no disponible, saltando Hidrografía.")
        raise RuntimeError("driver no inicializado")

    from bs4 import BeautifulSoup

    log("Scrapeando Hidrografía Naval...")
    driver.get("https://www.hidro.gov.ar/oceanografia/pronostico.asp")
    time.sleep(10)
    html = driver.page_source
    soup = BeautifulSoup(html, "html.parser")

    # Antes se tomaba soup.find("table"), o sea la PRIMERA tabla del documento.
    # En una pagina ASP vieja como esta, cualquier tabla de layout o de menu que
    # agreguen arriba se lleva puesto el scraper sin que nadie se entere. Ahora
    # se busca, entre todas, la que de verdad tiene el pronostico.
    def _es_tabla_de_mareas(tabla):
        txt = tabla.get_text(" ", strip=True).upper()
        return ("PLEAMAR" in txt or "BAJAMAR" in txt) and "SAN FERNANDO" in txt

    _candidatas = [t for t in soup.find_all("table") if _es_tabla_de_mareas(t)]
    # Quedarse con la mas interna: una tabla de layout que envuelva a la buena
    # tambien contiene el texto, y si no nos llevariamos el envoltorio.
    table = None
    for _t in _candidatas:
        if not any(_o is not _t and _o in _t.find_all("table") for _o in _candidatas):
            table = _t
            break

    raw_table_data = []
    if table:
        for row in table.find_all("tr"):
            # th como respaldo: si la fila del puerto pasa a ser encabezado, con
            # td sola quedaba vacia y la fila se perdia. Con td presente, igual
            # que antes.
            celdas = row.find_all("td") or row.find_all("th")
            cols = [ele.get_text(" ", strip=True) for ele in celdas]
            raw_table_data.append(cols)

    processed_data = []
    san_fernando_data = []
    current_port = None
    is_san_fernando = False

    for row in raw_table_data:
        if not row:
            continue
        if row[0]:
            current_port = row[0]
            is_san_fernando = "SAN FERNANDO" in current_port.upper()
        if len(row) >= 4 and is_san_fernando:
            processed_data.append([current_port or ""] + row[1:])
            san_fernando_data.append(row[1:])

    # Si no se parseo nada, NO se escribe: antes se escribia el string vacio y
    # se perdia el ultimo dato bueno, justo cuando la pagina cambiaba y era
    # cuando mas falta hacia conservarlo. El bot prefiere un dato viejo, que ya
    # avisa que esta viejo, antes que ninguno.
    if not san_fernando_data:
        raise RuntimeError(
            "no se encontro ninguna fila de SAN FERNANDO: cambio la estructura "
            f"de la pagina ({len(soup.find_all('table'))} tablas, "
            f"{len(_candidatas)} candidatas). No se toca table_data.txt."
        )

    table_text = f"{processed_data[0][0]}\n"
    table_text += "Tipo\tHora\tAltura\tFecha\n"
    for row in san_fernando_data:
        if len(row) >= 4:
            table_text += f"{row[0]}\t{row[1]}\t{row[2]}\t{row[3]}\n"

    with open("/home/facundol/deltix/table_data.txt", "w", encoding="utf-8") as f:
        f.write(table_text)

    # Buscar texto de validez (aparece antes de la tabla en la página).
    # El nodo de texto puede contener solo "VALIDO DESDE LAS" mientras que la fecha/hora
    # está en elementos hermanos dentro del mismo contenedor — por eso subimos al parent.
    validity_text = ""
    for tag in soup.find_all(string=lambda t: t and "VALIDO" in t.upper() and "DESDE" in t.upper()):
        el = tag.parent
        for _ in range(5):
            txt = " ".join(el.get_text(separator=" ").split())
            if ("HASTA" in txt.upper() or any(c.isdigit() for c in txt)) and len(txt) < 250:
                validity_text = txt
                break
            if el.parent and len(" ".join(el.parent.get_text(separator=" ").split())) < 300:
                el = el.parent
            else:
                break
        if not validity_text:
            validity_text = " ".join(tag.split())
        break
    # Mismo criterio que arriba: no pisar lo bueno con vacio.
    if validity_text:
        with open("/home/facundol/deltix/validity.txt", "w", encoding="utf-8") as f:
            f.write(validity_text)
    else:
        log("AVISO: no se encontro el texto de validez; se deja el anterior.")

    log(f"Hidrografía OK — {len(san_fernando_data)} filas de San Fernando. Validez: '{validity_text}'")

except Exception as e:
    log(f"ERROR Hidrografía: {e}\n{traceback.format_exc()}")

finally:
    try:
        if driver:
            driver.quit()
    except Exception:
        pass

log("scraping.py finalizado.")
