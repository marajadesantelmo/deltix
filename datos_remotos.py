"""
datos_remotos.py — Trae mareas, Windgurú, Hidrografía y clima desde otra dirección.

En el servidor de producción esos archivos los genera scraping.py con tareas
programadas. Donde eso no se puede (la demo en Render, por ejemplo), una tarea de
GitHub Actions corre scripts/actualizar_datos.py y publica los archivos; esta app
los descarga de ahí cada pocos minutos y los deja donde web_app.py los busca.

Se activa con la variable de entorno DATOS_REMOTOS_URL, que apunta a la carpeta
donde están publicados, por ejemplo:
    https://github.com/<usuario>/<repo>/releases/download/datos
Sin esa variable no hace nada: producción sigue igual.
"""

import os
import threading
import time
from email.utils import parsedate_to_datetime

import requests

URL_BASE = (os.getenv("DATOS_REMOTOS_URL") or "").rstrip("/")
INTERVALO_SEGUNDOS = int(os.getenv("DATOS_REMOTOS_INTERVALO", "600"))

# nombre publicado → ruta dentro del proyecto
ARCHIVOS = {
    "marea.png":            "marea.png",
    "windguru.png":         "windguru.png",
    "table_data.txt":       "table_data.txt",
    "validity.txt":         "validity.txt",
    "weather_data.json":    "rag/weather_data.json",
    "current_weather.json": "rag/current_weather.json",
    "forecast_data.json":   "rag/forecast_data.json",
}

_iniciado = False


def _descargar(nombre, destino):
    r = requests.get(f"{URL_BASE}/{nombre}", timeout=30)
    r.raise_for_status()
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    temporal = destino + ".tmp"
    with open(temporal, "wb") as f:
        f.write(r.content)
    os.replace(temporal, destino)
    # La fecha del archivo es la de su publicación, no la de la descarga: así
    # mareas_frescura.py sigue avisando si los datos quedaron viejos porque la
    # tarea que los genera dejó de andar.
    publicado = r.headers.get("Last-Modified")
    if publicado:
        try:
            ts = parsedate_to_datetime(publicado).timestamp()
            os.utime(destino, (ts, ts))
        except (TypeError, ValueError):
            pass


def sincronizar(base_dir):
    """Descarga todos los archivos. Los que fallan conservan la versión anterior."""
    fallas = []
    for nombre, ruta in ARCHIVOS.items():
        try:
            _descargar(nombre, os.path.join(base_dir, ruta))
        except Exception as e:
            fallas.append(f"{nombre}: {e}")
    if fallas:
        print("[datos_remotos] no se pudieron actualizar: " + "; ".join(fallas), flush=True)


def iniciar(base_dir):
    """Sincroniza una vez (al arrancar, para que la primera consulta ya tenga datos
    al día) y después sigue en segundo plano cada INTERVALO_SEGUNDOS."""
    global _iniciado
    if not URL_BASE or _iniciado:
        return
    _iniciado = True
    print(f"[datos_remotos] mareas, Windgurú y clima desde {URL_BASE} "
          f"(cada {INTERVALO_SEGUNDOS // 60} min)", flush=True)
    sincronizar(base_dir)

    def _bucle():
        while True:
            time.sleep(INTERVALO_SEGUNDOS)
            sincronizar(base_dir)

    threading.Thread(target=_bucle, name="datos_remotos", daemon=True).start()
