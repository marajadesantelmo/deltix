"""
actualizar_datos.py — Descarga mareas, Windgurú, Hidrografía y clima en una carpeta.

Es la versión portable de scraping.py + get_weather.py: no tiene rutas fijas del
servidor y no necesita tokens.py. La usa la tarea de GitHub Actions de la demo
(.github/workflows/datos-demo.yml), pero sirve en cualquier máquina con Chrome.

Uso:
    python scripts/actualizar_datos.py <carpeta de salida>

Archivos que genera (los mismos nombres que lee web_app.py):
    marea.png            pronóstico de mareas del INA para San Fernando
    windguru.png         captura de Windgurú (necesita Chrome)
    table_data.txt       tabla de Hidrografía Naval para San Fernando
    validity.txt         validez del pronóstico de Hidrografía
    weather_data.json    clima actual + pronóstico (OpenWeatherMap)
    current_weather.json clima actual
    forecast_data.json   pronóstico

El clima necesita la variable de entorno OPENWEATHER_KEY. Cada sección es
independiente: si una falla, las demás siguen. Sale con código 1 si falló alguna,
así la tarea programada queda marcada en rojo.
"""

import json
import os
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

ARGENTINA = timezone(timedelta(hours=-3))
NAVEGADOR = {"User-Agent": "Mozilla/5.0"}
URL_INA = "https://alerta.ina.gob.ar/ina/42-RIODELAPLATA/productos/Prono_SanFernando.png"
URL_WINDGURU = "https://www.windguru.cz/632702"
URL_HIDRO = "https://www.hidro.gov.ar/oceanografia/pronostico.asp"
URL_OWM = "https://api.openweathermap.org/data/2.5/"
CIUDAD = "Tigre, Buenos Aires"


def ahora_txt():
    return datetime.now(ARGENTINA).strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    print(f"[{ahora_txt()}] {msg}", flush=True)


def guardar(carpeta, nombre, contenido, binario=False):
    """Escribe a un archivo temporal y lo renombra: nunca queda un archivo a medias."""
    destino = os.path.join(carpeta, nombre)
    temporal = destino + ".tmp"
    if binario:
        with open(temporal, "wb") as f:
            f.write(contenido)
    else:
        with open(temporal, "w", encoding="utf-8") as f:
            f.write(contenido)
    os.replace(temporal, destino)


def mareas_ina(carpeta):
    r = requests.get(URL_INA, headers=NAVEGADOR, timeout=30)
    r.raise_for_status()
    if not r.headers.get("Content-Type", "").startswith("image/"):
        raise RuntimeError(f"El INA no devolvió una imagen ({r.headers.get('Content-Type')})")
    guardar(carpeta, "marea.png", r.content, binario=True)
    log(f"Mareas INA OK — {len(r.content):,} bytes.")


def windguru(carpeta):
    from selenium import webdriver

    opciones = webdriver.ChromeOptions()
    for arg in ("--no-sandbox", "--headless=new", "--disable-gpu",
                "--disable-dev-shm-usage", "--window-size=800,600", "--lang=es"):
        opciones.add_argument(arg)
    # Windgurú elige el idioma por el navegador y muestra las horas en la zona horaria
    # de la máquina: en un servidor saldría en inglés y en UTC. La zona se fija con la
    # variable TZ (ver datos-demo.yml); el idioma, con esta preferencia.
    opciones.add_experimental_option("prefs", {"intl.accept_languages": "es-AR,es"})
    driver = webdriver.Chrome(options=opciones)
    try:
        driver.get(URL_WINDGURU)
        time.sleep(20)   # igual que scraping.py: el pronóstico se dibuja con JavaScript
        png = driver.get_screenshot_as_png()
    finally:
        driver.quit()
    guardar(carpeta, "windguru.png", png, binario=True)
    log(f"Windgurú OK — {len(png):,} bytes.")


def hidrografia(carpeta):
    """Misma lectura que scraping.py, pero sin Selenium: la tabla viene en el HTML."""
    r = requests.get(URL_HIDRO, headers=NAVEGADOR, timeout=30)
    r.raise_for_status()
    r.encoding = r.apparent_encoding
    soup = BeautifulSoup(r.text, "html.parser")

    tabla = soup.find("table")
    filas = []
    if tabla:
        for fila in tabla.find_all("tr"):
            filas.append([celda.text.strip() for celda in fila.find_all("td")])

    puerto_actual = None
    es_san_fernando = False
    nombre_puerto = None
    san_fernando = []
    for fila in filas:
        if not fila:
            continue
        if fila[0]:
            puerto_actual = fila[0]
            es_san_fernando = "SAN FERNANDO" in puerto_actual.upper()
        if len(fila) >= 4 and es_san_fernando:
            nombre_puerto = nombre_puerto or puerto_actual
            san_fernando.append(fila[1:])

    if not san_fernando:
        raise RuntimeError("No encontré la tabla de San Fernando en la página de Hidrografía")

    texto = f"{nombre_puerto}\nTipo\tHora\tAltura\tFecha\n"
    for fila in san_fernando:
        if len(fila) >= 4:
            texto += f"{fila[0]}\t{fila[1]}\t{fila[2]}\t{fila[3]}\n"
    guardar(carpeta, "table_data.txt", texto)

    # Texto de validez: misma búsqueda que scraping.py
    validez = ""
    for nodo in soup.find_all(string=lambda t: t and "VALIDO" in t.upper() and "DESDE" in t.upper()):
        el = nodo.parent
        for _ in range(5):
            txt = " ".join(el.get_text(separator=" ").split())
            if ("HASTA" in txt.upper() or any(c.isdigit() for c in txt)) and len(txt) < 250:
                validez = txt
                break
            if el.parent and len(" ".join(el.parent.get_text(separator=" ").split())) < 300:
                el = el.parent
            else:
                break
        if not validez:
            validez = " ".join(nodo.split())
        break
    guardar(carpeta, "validity.txt", validez)
    log(f"Hidrografía OK — {len(san_fernando)} filas. Validez: '{validez}'")


def clima(carpeta):
    clave = os.getenv("OPENWEATHER_KEY")
    if not clave:
        raise RuntimeError("Falta la variable OPENWEATHER_KEY")
    params = {"q": CIUDAD, "appid": clave, "units": "metric", "lang": "es"}
    actual = requests.get(URL_OWM + "weather", params=params, timeout=30)
    actual.raise_for_status()
    pronostico = requests.get(URL_OWM + "forecast", params=params, timeout=30)
    pronostico.raise_for_status()
    actual, pronostico = actual.json(), pronostico.json()

    # Mismo formato que get_weather.py
    momento = ahora_txt()
    guardar(carpeta, "weather_data.json", json.dumps(
        {"timestamp": momento, "current_weather": actual, "forecast": pronostico}, indent=2))
    guardar(carpeta, "current_weather.json", json.dumps(
        {"timestamp": momento, "type": "current", "data": actual}, indent=2))
    guardar(carpeta, "forecast_data.json", json.dumps(
        {"timestamp": momento, "type": "forecast", "data": pronostico}, indent=2))
    log(f"Clima OK — {actual['main']['temp']}°C, {actual['weather'][0]['description']}.")


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    carpeta = sys.argv[1]
    os.makedirs(carpeta, exist_ok=True)

    fallas = []
    for nombre, tarea in [("mareas INA", mareas_ina), ("Hidrografía", hidrografia),
                          ("clima", clima), ("Windgurú", windguru)]:
        try:
            tarea(carpeta)
        except Exception as e:
            fallas.append(nombre)
            log(f"ERROR {nombre}: {e}\n{traceback.format_exc()}")

    if fallas:
        log("Fallaron: " + ", ".join(fallas))
        sys.exit(1)
    log("Todo actualizado.")


if __name__ == "__main__":
    main()
