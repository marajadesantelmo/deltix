"""
enviar_pronostico.py — Trae el pronóstico mareológico del SHN y lo sube al server.

CORRE EN TU COMPUTADORA, no en PythonAnywhere.

Por qué existe
--------------
La API del SHN está detrás de Cloudflare, que contesta 403 a cualquier IP de
datacenter. Desde PythonAnywhere no entra ni urllib ni el navegador: la propia
página del SHN muestra "No se pudo obtener el pronóstico mareológico". Desde una
conexión hogareña sí entra, pero sólo desde un navegador de verdad: requests,
curl y Chrome headless también reciben 403. Por eso el pedido lo hace un Chrome
normal (con la ventana fuera de la pantalla) abriendo la página pública.

Así que el pedido se hace acá y el resultado se sube al server, donde
scraping.py lo levanta y arma table_data.txt como si lo hubiera bajado él.

Uso
---
    python enviar_pronostico.py

Necesita Chrome y selenium >= 4.11 (pip install -U selenium), y dashboard/.env con PA_USERNAME y PA_API_TOKEN, el mismo archivo que ya
usa dashboard/sync_csv.py. Si no lo tenés, el token sale de
https://www.pythonanywhere.com/account/#api_token

Conviene dejarlo corriendo una o dos veces por día (Programador de tareas en
Windows, cron o launchd en Mac/Linux). El pronóstico del SHN vale unas doce
horas, así que dos corridas diarias lo mantienen fresco.
"""

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

API = "https://api.shn.gob.ar/pronostico-mareologico/ultimo"
PAGINA = "https://www.hidro.gov.ar/oceanografia/pronostico.asp"
DESTINO = "pronostico_mareologico.json"   # queda en /home/<user>/deltix/
PUERTO = "SAN FERNANDO"

# Mismo .env que sync_csv.py, para no tener el token en dos lugares.
env_path = Path(__file__).parent / "dashboard" / ".env"
if env_path.exists():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, val = line.partition("=")
            os.environ.setdefault(key.strip(), val.strip().strip("'").strip('"'))

PA_USERNAME  = os.environ.get("PA_USERNAME", "facundol")
PA_API_TOKEN = os.environ.get("PA_API_TOKEN", "")


def bajar():
    """El JSON del pronóstico, ya validado.

    Lo baja un Chrome de verdad abriendo la página pública del SHN, como haría
    cualquiera que la visita. Un pedido directo a la API (requests, curl) recibe
    403 de Cloudflare incluso desde acá, y Chrome headless también: sólo pasa un
    navegador normal. No se falsea nada: se lee la misma respuesta que la página
    usa para armar su tabla.
    """
    from selenium import webdriver

    opts = webdriver.ChromeOptions()
    # Ventana fuera de la pantalla, para que no moleste. Headless no sirve.
    opts.add_argument("--window-position=-32000,-32000")
    opts.add_argument("--window-size=1200,900")
    opts.set_capability("goog:loggingPrefs", {"performance": "ALL"})

    print(f"Abriendo {PAGINA} en Chrome ...")
    driver = webdriver.Chrome(options=opts)
    try:
        driver.get(PAGINA)
        datos, estado = None, None
        fin = time.time() + 45
        while datos is None and time.time() < fin:
            time.sleep(1)
            for e in driver.get_log("performance"):
                m = json.loads(e["message"])["message"]
                if m.get("method") != "Network.responseReceived":
                    continue
                resp = m["params"]["response"]
                if not resp["url"].startswith(API):
                    continue
                estado = resp["status"]
                if estado == 200:
                    # El cuerpo puede no estar listo en el mismo instante.
                    for _ in range(10):
                        try:
                            cuerpo = driver.execute_cdp_cmd(
                                "Network.getResponseBody",
                                {"requestId": m["params"]["requestId"]})
                            datos = json.loads(cuerpo["body"])
                            break
                        except Exception:
                            time.sleep(0.5)
    finally:
        driver.quit()

    if datos is None:
        print(f"\nERROR: la página no obtuvo el pronóstico (estado de la API: {estado}).")
        print("  Abrí la página a mano para ver si está funcionando:")
        print(f"  {PAGINA}")
        print("  No se sube nada, para no pisar el último dato bueno del server.")
        sys.exit(1)

    # Chequear que traiga lo que nos importa antes de pisar nada en el server.
    puertos = [p.get("puerto", "") for z in datos.get("zonas", [])
               for p in z.get("puertos", [])]
    if not any(PUERTO in (p or "").upper() for p in puertos):
        print(f"\nERROR: el pronóstico no trae {PUERTO}. Puertos que vinieron: {puertos}")
        print("  No se sube nada, para no pisar el último dato bueno del server.")
        sys.exit(1)

    return datos


def resumir(datos):
    """Lo que se va a ver en el bot, para revisarlo antes de subir."""
    print(f"\n  Válido: {datos.get('desde')} → {datos.get('hasta')}")
    for zona in datos.get("zonas", []):
        for puerto in zona.get("puertos", []):
            if PUERTO not in (puerto.get("puerto") or "").upper():
                continue
            for v in puerto.get("valores", []):
                print(f"    {v.get('extremo'):<8} {v.get('hora')}  "
                      f"{v.get('altura')} m  {v.get('fecha')}")
            if zona.get("correccion"):
                print(f"    corrección: {zona['correccion']}")


def subir(datos):
    """Deja el JSON en /home/<user>/deltix/ vía la API de PythonAnywhere."""
    if not PA_API_TOKEN:
        print("\nERROR: falta PA_API_TOKEN.")
        print(f"  Creá {env_path} con PA_USERNAME y PA_API_TOKEN.")
        print("  El token sale de https://www.pythonanywhere.com/account/#api_token")
        sys.exit(1)

    remoto = f"/home/{PA_USERNAME}/deltix/{DESTINO}"
    url = (f"https://www.pythonanywhere.com/api/v0/user/{PA_USERNAME}"
           f"/files/path{remoto}")
    cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")

    print(f"\nSubiendo a {remoto} ...")
    r = requests.post(url, headers={"Authorization": f"Token {PA_API_TOKEN}"},
                      files={"content": (DESTINO, cuerpo, "application/json")},
                      timeout=30)
    if r.status_code in (200, 201):
        print(f"  OK ({len(cuerpo):,} bytes). "
              f"El bot lo toma en la próxima corrida de scraping.py.")
        return True
    if r.status_code == 401:
        print("  ERROR 401: el token no sirve.")
    else:
        print(f"  ERROR {r.status_code}: {r.text[:200]}")
    return False


if __name__ == "__main__":
    datos = bajar()
    resumir(datos)
    ok = subir(datos)
    print(f"\n[{datetime.now():%Y-%m-%d %H:%M}] "
          f"{'listo' if ok else 'falló la subida'}")
    sys.exit(0 if ok else 1)
