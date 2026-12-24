"""
scraping.py — Actualiza el gráfico de mareas del INA y WindGurú, y lee la tabla del INA.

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

# ── 3. Tabla de niveles del INA (texto de las mareas) ────────────────────────
# El grafico que se baja en la seccion 1 trae a la derecha una tabla con el nivel
# pronosticado cada 6 horas. De ahi sale el texto de /mareas, el envio a suscriptos
# y el contexto del LLM (ver mareas_ina.py). Antes esos datos eran los de
# Hidrografia Naval, que se abandono: su API esta detras de Cloudflare y bloquea las
# IP de datacenter, y habia que traerla desde una compu con un Chrome de verdad.
#
# El bot lee la imagen cuando la necesita, asi que esto no es imprescindible, pero
# lo hace al bajarla para dejar mareas_ina.json listo y, sobre todo, para que si el
# INA cambia el formato del grafico y la tabla deja de leerse, quede en este log.
# Si no se puede leer, no se toca nada: el bot sigue con la ultima lectura buena.

try:
    log("Leyendo la tabla de niveles de marea.png...")
    import mareas_ina
    filas = mareas_ina.leer_png("/home/facundol/deltix/marea.png")
    mareas_ina.datos()      # deja guardada la lectura en mareas_ina.json
    log(f"Tabla INA OK — {len(filas)} filas, de {filas[0][0]:%d/%m %H} hs "
        f"a {filas[-1][0]:%d/%m %H} hs.")
except Exception as e:
    log(f"ERROR tabla INA: no se pudo leer la tabla del grafico ({e}). "
        f"El bot sigue con la última lectura buena.\n{traceback.format_exc()}")

# ── Aviso por mail si algún dato quedó viejo (ver alerta_datos.py) ─────────────

try:
    import alerta_datos
    for asunto in alerta_datos.revisar():
        log(f"Mail enviado: {asunto}")
except Exception as e:
    log(f"ERROR alerta_datos: no se pudo revisar o avisar ({e}).\n{traceback.format_exc()}")

log("scraping.py finalizado.")
