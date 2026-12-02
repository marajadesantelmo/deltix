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
# datacenter. Desde PythonAnywhere no entra por ningun lado:
#
#   - urllib recibe 403 directo.
#   - El navegador tampoco: hace el pedido, Cloudflare le contesta 403 sin
#     cabeceras CORS, y la propia pagina del SHN muestra "No se pudo obtener el
#     pronostico mareologico". Verificado con un Chrome real. Por eso no sirve
#     ni parsear el DOM ni sacarle un screenshot como a WindGuru: desde esta IP
#     la pagina no tiene los datos.
#
# Desde una conexion hogareña argentina si entra. Asi que el pedido lo hace
# enviar_pronostico.py, que corre en la maquina de Facundo y deja el JSON acá
# al lado; esta seccion lo levanta y arma table_data.txt igual que antes.
#
# Se probaron y descartaron las Tablas de Marea de Datos Abiertos: entran, pero
# son la prediccion astronomica SIN la correccion meteorologica, y con sudestada
# o bajante la altura real se despega bastante. Ese dato puede mandar a alguien
# al rio con una lectura equivocada, asi que esta afuera a proposito.
#
# El arreglo de fondo sigue siendo que el SHN habilite el acceso del server:
# pronomarea@hidro.gov.ar. Su propio codigo llama al endpoint "publico", asi que
# el bloqueo parece colateral de la proteccion anti-bot. Por eso se sigue
# intentando la API primero: el dia que conteste, el archivo deja de hacer falta.

API_PRONOSTICO = "https://api.shn.gob.ar/pronostico-mareologico/ultimo"
ARCHIVO_PRONOSTICO = "/home/facundol/deltix/pronostico_mareologico.json"
PUERTO_BUSCADO = "SAN FERNANDO"
UA = "DeltixBot/1.0 (bot comunitario del Delta del Parana)"


def _hora_iso(iso):
    """'2026-10-20T07:00:00-03:00' -> '07:00'"""
    return iso[11:16]


def _fecha_iso(iso):
    """'2026-10-20T07:00:00-03:00' -> '20/10/2026'"""
    anio, mes, dia = iso[:10].split("-")
    return f"{dia}/{mes}/{anio}"


def _parsear_pronostico(datos):
    """(filas, validez) desde el JSON del pronostico mareologico. Cada fila es
    [tipo, hora, altura, fecha]. Es el mismo parser venga el JSON de la API o
    del archivo que sube enviar_pronostico.py."""
    filas = []
    correcciones = []
    for zona in datos.get("zonas", []):
        tiene_sanf = False
        for puerto in zona.get("puertos", []):
            if PUERTO_BUSCADO in (puerto.get("puerto") or "").upper():
                tiene_sanf = True
                for v in puerto.get("valores", []):
                    filas.append([str(v.get("extremo", "")).strip(),
                                  str(v.get("hora", "")).strip(),
                                  str(v.get("altura", "")).strip(),
                                  str(v.get("fecha", "")).strip()])
        # La correccion de la zona ("DIEZ CENTIMETROS POR DEBAJO DE LOS VALORES
        # INDICADOS...") es parte del pronostico, no decoracion: va al usuario.
        if tiene_sanf:
            for clave in ("correccion", "observacion"):
                texto = (zona.get(clave) or "").strip()
                if texto:
                    correcciones.append(texto)

    validez = ""
    desde, hasta = datos.get("desde"), datos.get("hasta")
    if desde and hasta:
        validez = (f"VALIDO DESDE LAS {_hora_iso(desde)} Hs DE {_fecha_iso(desde)} "
                   f"HASTA LAS {_hora_iso(hasta)} Hs DE {_fecha_iso(hasta)}")
    if correcciones:
        validez = (validez + " — " if validez else "") + " ".join(correcciones)
    return filas, validez


def _pronostico_desde_api():
    import json
    req = urllib.request.Request(API_PRONOSTICO, headers={
        "Accept": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _pronostico_desde_archivo():
    """El JSON que dejo enviar_pronostico.py desde la maquina de Facundo."""
    import json
    with open(ARCHIVO_PRONOSTICO, "r", encoding="utf-8") as f:
        datos = json.load(f)
    # Avisar si quedo viejo, pero usarlo igual: las filas traen su propia fecha
    # y el bot ya avisa solo cuando el dato esta vencido.
    hasta = datos.get("hasta")
    if hasta:
        try:
            vence = datetime.strptime(hasta[:19], "%Y-%m-%dT%H:%M:%S")
            horas = (ahora() - vence).total_seconds() / 3600
            if horas > 0:
                log(f"  (el pronóstico del archivo venció hace {horas:.0f} h; "
                    f"¿corrió enviar_pronostico.py en la compu?)")
        except ValueError:
            pass
    return datos


try:
    log("Hidrografía: pidiendo el pronóstico a la API del SHN...")
    try:
        datos = _pronostico_desde_api()
        origen = "API"
    except Exception as e_api:
        log(f"Hidrografía: la API no contestó ({e_api}); "
            f"uso el archivo que sube enviar_pronostico.py.")
        datos = _pronostico_desde_archivo()
        origen = "archivo subido desde la compu"

    filas, validez = _parsear_pronostico(datos)

    # Si no se parseo nada NO se escribe: antes se escribia el string vacio y se
    # perdia el ultimo dato bueno, justo cuando la pagina cambiaba y era cuando
    # mas falta hacia conservarlo. El bot prefiere un dato viejo, que ya avisa
    # solo que esta viejo, antes que ninguno.
    if not filas:
        raise RuntimeError(f"el pronóstico ({origen}) no trae filas de "
                           f"{PUERTO_BUSCADO}. No se toca table_data.txt.")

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

except FileNotFoundError:
    log(f"ERROR Hidrografía: no está {ARCHIVO_PRONOSTICO}. "
        f"Hay que correr enviar_pronostico.py en la compu. "
        f"No se tocó table_data.txt.")
except Exception as e:
    log(f"ERROR Hidrografía: {e}\n{traceback.format_exc()}")

log("scraping.py finalizado.")
