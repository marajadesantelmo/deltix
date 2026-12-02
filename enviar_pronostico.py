"""
enviar_pronostico.py — Trae el pronóstico mareológico del SHN y lo sube al server.

CORRE EN TU COMPUTADORA, no en PythonAnywhere.

Por qué existe
--------------
La API del SHN está detrás de Cloudflare, que contesta 403 a cualquier IP de
datacenter. Desde PythonAnywhere no entra ni urllib ni el navegador: la propia
página del SHN muestra "No se pudo obtener el pronóstico mareológico". Desde una
conexión hogareña argentina sí entra, que es por qué vos la ves bien.

Así que el pedido se hace acá y el resultado se sube al server, donde
scraping.py lo levanta y arma table_data.txt como si lo hubiera bajado él.

Uso
---
    python enviar_pronostico.py

Necesita dashboard/.env con PA_USERNAME y PA_API_TOKEN, el mismo archivo que ya
usa dashboard/sync_csv.py. Si no lo tenés, el token sale de
https://www.pythonanywhere.com/account/#api_token

Conviene dejarlo corriendo una o dos veces por día (Programador de tareas en
Windows, cron o launchd en Mac/Linux). El pronóstico del SHN vale unas doce
horas, así que dos corridas diarias lo mantienen fresco.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import requests

API = "https://api.shn.gob.ar/pronostico-mareologico/ultimo"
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
    """El JSON del pronóstico, ya validado."""
    print(f"Pidiendo el pronóstico a {API} ...")
    resp = requests.get(API, timeout=30, headers={
        "Accept": "application/json",
        "User-Agent": "DeltixBot/1.0 (bot comunitario del Delta del Parana)",
    })
    if resp.status_code == 403:
        print("\nERROR 403: Cloudflare bloqueó el pedido también desde esta máquina.")
        print("  Si en el navegador la página sí se ve, probá de nuevo más tarde:")
        print("  https://www.hidro.gov.ar/oceanografia/pronostico.asp")
        print("  El arreglo de fondo es pedirle acceso al SHN: pronomarea@hidro.gov.ar")
        sys.exit(1)
    resp.raise_for_status()
    datos = resp.json()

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
