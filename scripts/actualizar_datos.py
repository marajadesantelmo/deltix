"""
actualizar_datos.py — Descarga mareas, Windgurú y clima en una carpeta.

Es la versión portable de scraping.py + get_weather.py: no tiene rutas fijas del
servidor y no necesita tokens.py. La usa la tarea de GitHub Actions de la demo
(.github/workflows/datos-demo.yml), pero sirve en cualquier máquina con Chrome.

Uso:
    python scripts/actualizar_datos.py <carpeta de salida>

Archivos que genera (los mismos nombres que lee web_app.py):
    marea.png            pronóstico de mareas del INA para San Fernando (el texto de la
                         tabla de niveles lo lee la app desde la imagen: mareas_ina.py)
    windguru.png         captura de Windgurú (necesita Chrome)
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

# mareas_ina.py esta en la raiz del proyecto
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ARGENTINA = timezone(timedelta(hours=-3))
NAVEGADOR = {"User-Agent": "Mozilla/5.0"}
URL_INA = "https://alerta.ina.gob.ar/ina/42-RIODELAPLATA/productos/Prono_SanFernando.png"
URL_WINDGURU = "https://www.windguru.cz/632702"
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

    # Control de salud: de esa imagen sale el texto de las mareas (tabla de niveles).
    # Si el INA cambia el formato y ya no se puede leer con seguridad, la corrida
    # queda en rojo en vez de publicar un grafico del que el bot no puede sacar texto.
    import mareas_ina as lector
    filas = lector.leer_png(os.path.join(carpeta, "marea.png"), datetime.now())
    log(f"Tabla de niveles leída — {len(filas)} filas, de {filas[0][0]:%d/%m %H} hs a {filas[-1][0]:%d/%m %H} hs.")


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
    for nombre, tarea in [("mareas INA", mareas_ina), ("clima", clima), ("Windgurú", windguru)]:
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
