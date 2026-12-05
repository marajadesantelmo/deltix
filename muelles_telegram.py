"""
muelles_telegram.py — Muelles favoritos del bot de Telegram, guardados en MySQL.

En la web los muelles quedan solo en el navegador (localStorage). Telegram no
tiene dónde guardarlos del lado de la persona, así que acá van a la base MySQL
del bot, en la tabla muelles_telegram: user_id, nombre y coordenadas. Es la
ubicación de la casa de alguien, así que:
  - solo se guarda cuando la persona toca "⭐ Guardar como mi muelle" y le pone nombre;
  - las coordenadas no pasan por el log de interacciones ni por chat_history
    (llegan como ubicación, no como texto);
  - la persona los borra cuando quiere desde "⭐ Mis muelles" (o /muelles).

Las funciones no levantan excepciones: si la base no responde devuelven None
(listar) o False (guardar, borrar), y el bot sigue andando sin muelles.
"""

import math
import unicodedata

LARGO_NOMBRE = 30          # igual que LARGO_NOMBRE_MUELLE en la web
MAX_MUELLES = 8            # igual que MAX_MUELLES en la web
PREFIJO = "📌"             # botón de cada muelle: "📌 Casa"

CREAR_TABLA = """
CREATE TABLE IF NOT EXISTS muelles_telegram (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT NOT NULL,
    nombre VARCHAR(30) NOT NULL,
    lat DECIMAL(9,6) NOT NULL,
    lon DECIMAL(9,6) NOT NULL,
    creado TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_usuario_nombre (user_id, nombre),
    KEY ix_usuario (user_id)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
"""

_tabla_lista = False


def _conexion():
    # Import tardío: llm_connector se conecta a MySQL al importarse, y así los
    # tests (y la demo web, que no usa esto) no lo necesitan.
    from llm_connector import get_db_connection
    global _tabla_lista
    conn = get_db_connection()
    if not _tabla_lista:
        cur = conn.cursor()
        cur.execute(CREAR_TABLA)
        conn.commit()
        cur.close()
        _tabla_lista = True
    return conn


def normalizar_nombre(texto):
    """Nombre limpio: sin el 📌 del botón, espacios simples y hasta LARGO_NOMBRE letras."""
    t = (texto or '').strip()
    if t.startswith(PREFIJO):
        t = t[len(PREFIJO):]
    return ' '.join(t.split())[:LARGO_NOMBRE]


def boton(nombre):
    return f"{PREFIJO} {nombre}"


def _clave(nombre):
    """Para comparar nombres sin mayúsculas ni acentos ("Casa" = "casa")."""
    t = unicodedata.normalize('NFD', nombre.lower())
    return ''.join(c for c in t if unicodedata.category(c) != 'Mn')


def distancia_m(lat1, lon1, lat2, lon2):
    r = math.pi / 180
    d_lat, d_lon = (lat2 - lat1) * r, (lon2 - lon1) * r
    h = math.sin(d_lat / 2) ** 2 + math.cos(lat1 * r) * math.cos(lat2 * r) * math.sin(d_lon / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def listar(user_id):
    """[{'nombre', 'lat', 'lon'}, ...] en el orden en que se guardaron, o None si la base falla."""
    try:
        conn = _conexion()
        cur = conn.cursor()
        cur.execute("SELECT nombre, lat, lon FROM muelles_telegram WHERE user_id = %s ORDER BY id",
                    (user_id,))
        filas = cur.fetchall()
        cur.close()
        return [{'nombre': n, 'lat': float(la), 'lon': float(lo)} for n, la, lo in filas]
    except Exception as e:
        print(f"[muelles] no se pudieron leer: {e}")
        return None


def buscar(muelles, texto):
    """El muelle de la lista que nombra el botón o el texto, o None."""
    clave = _clave(normalizar_nombre(texto))
    return next((m for m in muelles or [] if _clave(m['nombre']) == clave), None)


def cerca_de_alguno(muelles, lat, lon, radio_m):
    return any(distancia_m(m['lat'], m['lon'], lat, lon) <= radio_m for m in muelles or [])


def validar_nombre(muelles, texto):
    """(nombre, None) si se puede usar, o (None, motivo) si no."""
    nombre = normalizar_nombre(texto)
    if not nombre:
        return None, "Ponele un nombre al muelle, por ejemplo «Casa» o «Lo de Ana»."
    if nombre.startswith(('/', '📍', '📏', '⭐', '🗑', '🗺', '🔁')):
        return None, "Ese nombre no me sirve: escribilo sin comandos ni emojis al principio."
    if buscar(muelles, nombre):
        return None, f"Ya tenés un muelle que se llama «{nombre}». Elegí otro nombre."
    return nombre, None


def guardar(user_id, nombre, lat, lon):
    """Guarda un muelle. False si la base falla (o el nombre ya existía)."""
    try:
        conn = _conexion()
        cur = conn.cursor()
        cur.execute("INSERT INTO muelles_telegram (user_id, nombre, lat, lon) VALUES (%s, %s, %s, %s)",
                    (user_id, nombre, round(lat, 6), round(lon, 6)))
        conn.commit()
        cur.close()
        return True
    except Exception as e:
        print(f"[muelles] no se pudo guardar: {e}")
        return False


def borrar(user_id, nombre=None):
    """Borra un muelle por nombre, o todos los del usuario si nombre es None.
    Devuelve cuántos borró, o None si la base falla."""
    try:
        conn = _conexion()
        cur = conn.cursor()
        if nombre is None:
            cur.execute("DELETE FROM muelles_telegram WHERE user_id = %s", (user_id,))
        else:
            cur.execute("DELETE FROM muelles_telegram WHERE user_id = %s AND nombre = %s", (user_id, nombre))
        conn.commit()
        borrados = cur.rowcount
        cur.close()
        return borrados
    except Exception as e:
        print(f"[muelles] no se pudo borrar: {e}")
        return None
