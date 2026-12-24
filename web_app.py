import os
import re
import csv
import math
import unicodedata
import json
import uuid
import random
import time
import secrets
from collections import defaultdict
from datetime import date, datetime, timedelta
from hora_local import ahora
from flask import Flask, request, jsonify, render_template, session, send_from_directory, make_response, has_request_context
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from openai import OpenAI

from interislena_museo import texto_museo
from tarifas_colectivas import texto_tarifas
from paradas_lanchas import parada_en_texto, texto_parada
from mail_avisos import enviar_mail
import aviso_envios
from proximas_lanchas import hay_recorridos_cerca, BOTON_BUSCAR_EN_MAPA
from proximas_lanchas import (RADIO_M as RADIO_LANCHAS, RADIO_MUELLE_M, BOTON_MIS_MUELLES as CHIP_MIS_MUELLES,
                              aviso_precision, botones_radio,
                              pide_lanchas_cerca, proximas_lanchas, radio_en_texto,
                              texto_de_resultado, BOTON_IDA, BOTON_VUELTA, PREGUNTA_SENTIDO,
                              boton_otro_sentido, sentido_del_boton,
                              proximas_lanchas_ampliando, resumen_para_registro,
                              texto_vuelta_interislena)
from mapa_lanchas import para_web as mapa_para_web
from niveles_agua import ESCALA_PARA_LLM
from mareas_frescura import (aviso_tabla_vieja, aviso_png_viejo,
                             instruccion_para_llm)
import estado_marea
import mareas_ina
from prompt_deltix import prompt_web

try:
    from tokens import openrouter_key, telegram_token, gmail_token
except ImportError:
    openrouter_key = os.getenv('OPENROUTER_API_KEY')
    telegram_token = os.getenv('TELEGRAM_TOKEN', '')
    gmail_token = os.getenv('GMAIL_TOKEN', '')

app = Flask(__name__)
# Clave que firma la cookie de sesión. Antes, sin tokens.py ni TELEGRAM_TOKEN, quedaba
# el texto fijo 'fallback-secret' y cualquiera podía falsificar una sesión.
# Orden: SECRET_KEY → token de Telegram (lo que usa producción con tokens.py, así las
# sesiones abiertas siguen valiendo) → una clave al azar, que cambia en cada reinicio.
app.secret_key = os.getenv('SECRET_KEY') or telegram_token[:32]
if not app.secret_key:
    app.secret_key = secrets.token_hex(32)
    print("[deltix] Sin SECRET_KEY ni TELEGRAM_TOKEN: clave de sesión al azar "
          "(las sesiones se pierden al reiniciar).", flush=True)

# Detrás de un proxy (Render, por ejemplo) todas las consultas llegan con la IP del
# proxy y el límite de consultas al LLM, que es por IP, quedaría compartido entre
# todas las personas. Con DETRAS_DE_PROXY=1 se toma la IP real del encabezado
# X-Forwarded-For que agrega el proxy. No activarlo sin proxy: cualquiera podría
# inventarse una IP en ese encabezado.
if os.getenv('DETRAS_DE_PROXY') == '1':
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# La cookie de sesion duraba lo que la ventana del navegador: de 122 sesiones de un
# mes, 3 llegaban al dia siguiente. Eso dejaba sin memoria al que consulta todos los
# dias (no habia donde guardarle la ultima consulta) y hacia que cada visita contara
# como una persona nueva en las metricas. Permanente, el session_id sobrevive al
# cierre del navegador y pasa a identificar a alguien que vuelve.
app.permanent_session_lifetime = timedelta(days=30)


@app.before_request
def _sesion_permanente():
    """Marca la sesion como permanente en cada request, asi Flask le renueva el
    vencimiento al que sigue usando el bot."""
    session.permanent = True

# Tincho: bot de la UNDelta, montado en /tincho (ver tincho/README.md).
# Si falla su carga, Deltix sigue funcionando igual.
try:
    from tincho import config as _tincho_config
    from tincho.blueprint import tincho_bp
    app.register_blueprint(tincho_bp, url_prefix=_tincho_config.PREFIX)
except Exception as _e:  # pragma: no cover
    print(f"[tincho] no se pudo montar: {_e}")

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://"
)

# Manual rate limiter — only applied to LLM calls
_llm_hits = defaultdict(list)

def _llm_rate_ok(ip, per_minute=3, per_hour=10, per_day=15):
    """Returns True if the IP is within LLM rate limits, False otherwise."""
    now = time.time()
    hits = [t for t in _llm_hits[ip] if now - t < 86400]
    _llm_hits[ip] = hits
    if sum(1 for t in hits if now - t < 60) >= per_minute:
        return False
    if sum(1 for t in hits if now - t < 3600) >= per_hour:
        return False
    if len(hits) >= per_day:
        return False
    _llm_hits[ip].append(now)
    return True

# Servicio de IA. Por defecto OpenRouter + DeepSeek, como siempre; cualquier servicio
# compatible con la API de OpenAI (Groq, Gemini…) se configura con estas variables.
LLM_BASE_URL = os.getenv('LLM_BASE_URL', 'https://openrouter.ai/api/v1')
LLM_MODEL = os.getenv('LLM_MODEL', 'deepseek/deepseek-chat')
# Para modelos que razonan antes de responder (gpt-oss en Groq, por ejemplo): el
# razonamiento cuenta dentro de max_tokens, así que con esfuerzo alto la respuesta
# puede quedar vacía. Valores: low, medium, high. Sin la variable no se manda nada.
LLM_REASONING_EFFORT = os.getenv('LLM_REASONING_EFFORT')
_LLM_EXTRA = {"reasoning_effort": LLM_REASONING_EFFORT} if LLM_REASONING_EFFORT else None
openai_client = OpenAI(base_url=LLM_BASE_URL, api_key=os.getenv('LLM_API_KEY') or openrouter_key)
# Queda en el log al arrancar: si el servicio da de baja el modelo (le pasó a Groq con
# llama-3.3-70b-versatile), el error "LLM error" de más abajo se entiende enseguida.
print(f"[deltix] IA: {LLM_BASE_URL} · modelo {LLM_MODEL}"
      + (f" · razonamiento {LLM_REASONING_EFFORT}" if LLM_REASONING_EFFORT else ""), flush=True)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Mareas, Windgurú y clima publicados en otro lado (ver datos_remotos.py).
# Sin la variable DATOS_REMOTOS_URL no hace nada.
import datos_remotos
datos_remotos.iniciar(BASE_DIR)

WEB_LOG_PATH = os.path.join(BASE_DIR, "web_interactions.csv")
WEB_LOG_HEADERS = ["timestamp", "session_id", "user_message", "bot_reply", "response_type", "images", "quick_replies"]

def _ensure_log():
    if not os.path.exists(WEB_LOG_PATH):
        with open(WEB_LOG_PATH, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(WEB_LOG_HEADERS)

def log_interaction(user_message, bot_reply, response_type, images=None, quick_replies=None):
    try:
        _ensure_log()
        if 'session_id' not in session:
            session['session_id'] = str(uuid.uuid4())[:8]
            session.modified = True
        with open(WEB_LOG_PATH, "a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                ahora().strftime("%Y-%m-%d %H:%M:%S"),
                session.get('session_id', '?'),
                user_message[:300],
                (bot_reply or '')[:300],
                response_type,
                ",".join(images) if images else "",
                ",".join(quick_replies) if quick_replies else "",
            ])
    except Exception as e:
        print(f"Log error: {e}")

# El system prompt es el mismo para la web y Telegram: ver prompt_deltix.py
SYSTEM_PROMPT = prompt_web()

KEYWORDS = {
    # 'tiempo' y 'viento' removidos — demasiado ambiguos; viento sólo en windguru
    "weather":     ['clima', 'temperatura', 'pronostico', 'pronóstico', 'lluvia', 'tormenta',
                    'calor', 'frio', 'frío', 'nublado', 'el tiempo', 'qué tiempo', 'que tiempo'],
    # crecida/inundación agregados
    "tides":       ['mareas', 'marea', 'pleamar', 'bajamar',
                    'crecida', 'inundacion', 'inundación', 'nivel del rio', 'nivel del río',
                    'subio el rio', 'subió el río', 'bajo el rio', 'bajó el río'],
    # 'naval' removido — demasiado genérico
    "hidrografia": ['hidrografia', 'hidrografía',
                    'altura del rio', 'altura del río', 'altura rio', 'altura río',
                    'altura actual', 'nivel actual', 'nivel rio', 'nivel río',
                    'nivel del parana', 'nivel del paraná', 'nivel del rio', 'nivel del río',
                    'altura san fernando', 'nivel san fernando',
                    'como esta el rio', 'cómo está el río', 'como esta el río',
                    'subio el rio', 'subió el río', 'bajo el río', 'bajo el rio',
                    'rio alto', 'río alto', 'crecida del rio', 'crecida del río'],
    # Preguntas interpretativas de nivel del agua — NO disparan respuesta directa,
    # van al LLM con la tabla de niveles del INA + hora actual para una respuesta conversacional
    "nivelrio":    ['va a subir', 'va a bajar', 'empezar a subir', 'empieza a subir',
                    'va a empezar a subir', 'esta subiendo', 'está subiendo',
                    'esta bajando', 'está bajando', 'sigue bajando', 'sigue subiendo',
                    'sube el agua', 'baja el agua', 'sube el rio', 'sube el río',
                    'cuando sube', 'cuándo sube', 'cuando baja', 'cuándo baja',
                    'va a crecer', 'agua baja', 'agua alta', 'agua normal', 'el agua esta', 'el agua está',
                    'esta baja', 'está baja', 'esta alta', 'está alta',
                    'como va a estar el agua', 'cómo va a estar el agua',
                    'como esta el agua', 'cómo está el agua', 'como estara el agua',
                    'cómo estará el agua', 'va a estar el agua', 'hay mas agua', 'hay menos agua',
                    'como esta el rio', 'como esta el parana'],
    "agenda":      ['agenda', 'actividades', 'emprendimientos', 'agenda del rio', 'agenda del río'],
    # 'viento' mantenido aquí (único lugar), 'wind' removido — inglés innecesario
    "windguru":    ['windguru', 'viento'],
    "jilguero":    ['jilguero', 'carapachay', 'angostura'],
    "interislena": ['interisleña', 'interislena', 'sarmiento', 'san antonio', 'capitan', 'capitán',
                    'paso del toro', 'rama negra', 'antequera', 'cruz colorada', 'felicaria',
                    'arroyo toro', 'abra vieja', 'fredes', 'estudiantes', 'puy carabi', 'canal 5',
                    # paradas que figuran en rag/interislena.txt y no estaban acá:
                    # sin ellas el LLM se quedaba sin contexto e inventaba horarios
                    'torito', 'toro y torito', 'urion', 'canal honda', 'arroyo dorado', 'borasso'],
    "lineasdelta": ['lineasdelta', 'lineas delta', 'caraguata', 'canal arias'],
    # 'horarios' removido — demasiado genérico, activa flujo colectivas para cualquier negocio
    "colectivas":  ['colectivas', 'colectiva', 'lancha', 'lanchas', 'horario de lancha', 'horarios de lancha',
                    'horario del barco', 'barco colectivo'],
    # delivery/provisiones agregados
    "almacen":     ['almacen', 'almacén', 'almacenera', 'almaceneras',
                    'delivery', 'provisiones', 'mercaderia', 'mercadería', 'abastecimiento'],
    "activities":  ['actividades', 'emprendimientos', 'qué hacer', 'que hacer', 'qué visitar',
                    'que visitar', 'paseos', 'experiencias', 'turismo', 'recorrido',
                    'puedo hacer', 'para hacer', 'hay para hacer', 'planes', 'que plan',
                    'este finde', 'el finde', 'fin de semana', 'este finde en la isla',
                    'que hay en la isla', 'qué hay en la isla', 'visitar la isla'],
    # 'canoa' sola removida — demasiado genérica
    "amanita":     ['amanita', 'paseo en canoa', 'excursion canoa', 'excursión canoa', 'canoa isleña'],
    # 'barro' removido — muy común en contexto del delta (barro/lodo)
    "alfareria":   ['alfareria', 'alfarería', 'arcilla', 'kutral', 'taller de barro'],
    # 'busqueda' y 'busqueda' solas removidas; 'alimentos' removido
    "labusqueda":  ['labusqueda', 'la busqueda', 'la búsqueda', 'hostal', 'hostal delta', 'ceremonias'],
    "kayaks":      ['kayak', 'kayaks', 'canaveral', 'cañaveral'],
    "masajes":     ['masaje', 'masajes', 'charco', 'thai'],
    # 'alimentos' removido — demasiado genérico
    "familia":     ['familia islena', 'familia isleña', 'dietetica', 'dietética', 'piojo isleno'],
    "mimbre":      ['mimbre', 'cesteria', 'cestería', 'chiricote', 'canasta', 'canastas', 'tejido con plantas', 'mimbre del chiricote'],
    "electricista": ['electricista', 'electricidad', 'electrico', 'eléctrico', 'electrica', 'eléctrica',
                     'trifasico', 'trifásico', 'monofasico', 'monofásico', 'fotovoltaico', 'fotovoltaicos',
                     'kit solar', 'panel solar', 'electricidad naval', 'gonzalo electricista'],
    "frutales":    ['frutales', 'citricos', 'cítricos', 'limonero', 'naranjas', 'mandarina', 'planta frutal'],
    "dulceras":    ['dulceras', 'dulcera', 'dulceras del rio', 'reposteria', 'repostería'],
    "vivero":      ['vivero', 'tierra fertil', 'tierra fértil', 'compost', 'igarape', 'igarapé', 'huerta'],
    "nahuel":      ['nahuel servicios', 'poda de arboles', 'poda en altura', 'carpinteria isla',
                    'carpintería isla', 'zanja', 'mantenimiento isla', 'nahuel delta'],
    "aguariba":    ['aguariba', 'agroecologico', 'agroecológico', 'verduras delta', 'bolson agroecologico',
                    'bolsón agroecológico'],
    # calefacción/estufa agregados
    "lena":        ['leña', 'lena', 'quebracho', 'salamandra', 'ligustro', 'calefaccion',
                    'calefacción', 'estufa a leña', 'estufa a lena'],
    "agua":        ['agua potable', 'agua a domicilio', 'agua muelle', 'bidones de agua',
                    'bidon de agua', 'reparto de agua', 'agua a tu muelle'],
    "memes":       ['meme', 'memes'],
    "emergencias": ['emergencia', 'emergencias', 'urgencia', 'urgencias', 'bomberos', 'prefectura',
                    'policia', 'policía', 'ambulancia', 'set tigre', 'quemas', 'incendio',
                    'cot tigre', '107', '106', '100', '911',
                    'hospital', 'hospitales', 'salud', 'salita', 'cafys', 'sanitario', 'sanitaria',
                    'same', 'medico', 'médico', 'medica', 'médica', 'doctor', 'enfermeria', 'enfermería',
                    'defensa civil', 'catamaran sanitario', 'catamarán sanitario',
                    'do porto', 'favaloro', 'carrillo', 'absalon rojas', 'carapachay salud',
                    'rio capitan salud'],
    "escuelas":    ['escuela', 'escuelas', 'colegio', 'colegios', 'primaria', 'secundaria',
                    'jardin de infantes', 'jardín de infantes', 'jardin infantes', 'educacion',
                    'educación', 'sobral', 'cens', 'tecnica isla', 'técnica isla'],
    "sublinor":    ['sublinor', 'imprenta'],
    "yoga":        ['yoga', 'iyengar'],
    # 'igarape delta' (2 palabras) se chequea ANTES que 'vivero' para evitar
    # que 'igarape' solo matchee al vivero cuando el usuario busca las excursiones
    "igarapedelta": ['igarape delta', 'delta salvaje', 'guia naturalista', 'senderismo delta'],
    # Lanchas taxis y fletes — subcategorías específicas primero, luego el menú general
    "fletesmareaexpress": ['fletes marea express', 'marea express'],
    "viajesvita":         ['viajes vita', 'vita delta', 'fletes vita'],
    "oscart":             ['oscar t', 'oscar traslados', 'arroyo espera viajes'],
    "taxifletes":         ['taxifletes', 'taxi fletes', 'lancha taxi', 'traslado isla', 'flete isla',
                           'flete', 'fletes', 'lancha flete', 'transporte en lancha', 'necesito un flete',
                           'taxi', 'necesito un taxi', 'quiero un taxi'],
    "deltafix":           ['deltafix', 'reparacion de celular', 'reparación de celular', 'reparacion celular',
                           'reparación celular', 'celular roto', 'arreglo de celular', 'arreglo celular',
                           'reparar mi celular', 'reparar el celular', 'reparar celular',
                           'reparar mi telefono', 'reparar mi teléfono', 'reparar el telefono',
                           'reparar el teléfono', 'telefono roto', 'teléfono roto',
                           'reparacion de telefono', 'reparación de teléfono', 'arreglar el celular',
                           'arreglar mi celular', 'arreglar el telefono', 'arreglar mi telefono'],
    "fletesnauticos":     ['fletes nauticos', 'fletes náuticos', 'ulises fletes', 'ulises nautico', 'ulises náutico'],
    "mecanica":           ['mecanica nautica', 'mecánica náutica', 'angel cenizo', 'cenizo mecanica',
                           'motor fuera de borda', 'fuera de borda', 'service motor', 'mecanica motor',
                           'mecánica motor', 'motosierra', 'motocierra', 'motoguadana', 'motoguadaña',
                           'cuatriciclo', 'cuatriciclos', 'gasolero', 'gasoleros'],
    "residuoteca":        ['residuoteca', 'la residuoteca', 'residuos', 'gestion de residuos',
                           'gestión de residuos', 'reciclaje', 'reciclado', 'educacion ambiental',
                           'educación ambiental'],
    "globorojo":          ['globo rojo', 'proveeduria globo rojo', 'proveeduría globo rojo',
                           'almacen globo rojo', 'almacén globo rojo', 'muelle globo rojo',
                           'carbon', 'carbón', 'nafta', 'gas ypf', 'garrafa', 'garrafas'],
}

def _norm(s):
    """Lowercase + strip accents for accent-insensitive keyword matching."""
    return unicodedata.normalize('NFD', s.lower()).encode('ascii', 'ignore').decode('ascii')

# Señales de que el mensaje pregunta por horarios de lanchas, aunque no nombre la línea.
# Se usa word boundary a propósito: con substring, 'ida' matchearía "comida"/"salida".
# Click de chip vs pregunta escrita. El chip manda una etiqueta corta y suelta
# ("mareas", "hidrografia"); una persona escribiendo pregunta algo. La distincion
# ya la hacia la rama de clima inline; ahora la comparten clima, mareas e
# hidrografia, que tenian el mismo problema y lo resolvian distinto.
_CHIP_TEMPORAL = ['manana', 'sabado', 'domingo', 'lunes', 'martes', 'miercoles',
                  'jueves', 'viernes', 'semana', 'proximo', 'proxima',
                  'estara', 'estaran', 'va a', 'habra', 'noche', 'tarde',
                  'hoy', 'ahora', 'recien']
_CHIP_QUESTION = ['como', 'cuanto', 'que tal', 'por que', 'cuando',
                  'a que hora', 'que hora', 'conviene', 'puedo', 'se puede']


def _es_click_de_chip(text, temporal=_CHIP_TEMPORAL, question=_CHIP_QUESTION,
                      max_palabras=3):
    """True si parece el texto de un chip y no una pregunta escrita a mano."""
    return (len(text.strip().split()) <= max_palabras
            and not any(t in text for t in temporal)
            and not any(q in text for q in question))


# San Fernando: la tabla del INA es justamente la de esa estacion, asi que cuando el
# usuario la nombra y pregunta por marea o altura, la respuesta fija lo contesta
# entero (grafico y niveles con su banda). Esto esquiva el filtro
# de chip a proposito: estas preguntas vienen escritas a mano ("mareas hoy san
# fernando", "hora y altura pleamar san fernando", "evolucion marea hoy en san
# fernando") y caian al LLM, que tenia la misma tabla en el contexto pero podia
# leerla mal. Sin la estacion nombrada no cambia nada: una pregunta de mareas sin
# lugar sigue yendo por donde iba.
_SAN_FERNANDO_AGUA_RE = re.compile(r'\b(mareas?|pleamar|bajamar|altura|nivel)\b')


def _pide_san_fernando(text):
    """True si el mensaje nombra San Fernando y pregunta por la marea o la altura."""
    return 'san fernando' in text and bool(_SAN_FERNANDO_AGUA_RE.search(text))


# Marcadores de un dia que no es hoy. La respuesta fija dice hacia donde va el agua
# en las proximas horas, asi que "¿como va a estar el agua el sabado?" sigue yendo
# al LLM, que tiene la tabla completa (unos 3 dias). 'hoy', 'ahora', 'tarde' y
# 'noche' NO entran: esos si los contesta la respuesta fija.
_OTRO_DIA = ['manana', 'lunes', 'martes', 'miercoles', 'jueves', 'viernes',
             'sabado', 'domingo', 'semana', 'proximo', 'proxima', 'finde',
             'feriado', 'mes', 'dias']


# "hoy va a estar alta el agua?" no entra en las frases de arriba porque el
# adjetivo va entre el verbo y el sustantivo, y es de las formas que mas se
# repiten en el log. Se exige que el mensaje nombre el agua, el rio o la marea,
# asi "va a estar alta la temperatura" no cae aca.
_AGUA_NIVEL_RE = re.compile(
    r'(?=.*\b(agua|rio|marea)\b)'
    r'.*\b(esta|estara|va a estar|queda|anda)\b'
    r'.*\b(alta|alto|baja|bajo|normal|subiendo|bajando|creciendo)\b')

# Intencion de "nivel / estado del agua" para decidir si cargar la tabla de mareas
# al contexto del LLM. Va como regex y no como lista de keywords porque las listas
# de tides/hidrografia tambien rutean la respuesta fija: agregarles frases para
# mejorar el contexto reintroduce el cortocircuito que esto viene a arreglar.
# Mismo enfoque que HORARIOS_RE, que ya resolvio el problema equivalente.
AGUA_CTX_RE = re.compile(
    r'\b(marea|mareas|pleamar|bajamar|bajante|creciente|crecida|sudestada|hidrografia)\b'
    r'|\b(rio|agua|nivel|altura)\b[^.?!]{0,25}\b(sube|subir|subiendo|baja|bajar|bajando|'
    r'alto|alta|bajo|creci\w*|esta|estara|hay|queda|tenemos)\b'
    r'|\b(sube|subir|subiendo|baja|bajar|bajando|alto|bajo)\b[^.?!]{0,25}\b(rio|agua|nivel|altura)\b'
    r'|\b(empieza|empiece|comienza|termina) a (subir|bajar)\b'
    r'|\b(va|van) a (subir|bajar|crecer)\b'
)

# Consejo de navegacion: "¿me conviene salir en lancha a la tarde?" es una pregunta
# de marea aunque no nombre la marea.
NAV_ADVICE_RE = re.compile(
    r'\b(conviene|convendria|es seguro|se puede|puedo|podemos|vale la pena)\b'
    r'[^.?!]{0,40}\b(salir|navegar|cruzar|remar|lancha|kayak|canoa|bote)\b'
    r'|\b(salir|navegar|cruzar|remar)\b[^.?!]{0,30}\b(lancha|kayak|canoa|bote|rio|agua|isla)\b'
)

# Como HORARIOS_RE pero sin 'lancha': señales de que se piden HORARIOS de verdad,
# no de que se menciono una lancha al pasar.
HORARIOS_FUERTE_RE = re.compile(
    r'\b(colectivas?|horarios?|sale|salen|salida|zarpa|zarpan|frecuencia|'
    r'muelle|embarcadero|ida|vuelta|primera|ultima|proxima)\b'
    r'|\ba que hora\b|\bque hora\b'
)

HORARIOS_RE = re.compile(
    r'\b(colectivas?|lanchas?|horarios?|sale|salen|salida|zarpa|zarpan|frecuencia|'
    r'muelle|embarcadero|ida|vuelta|primera|ultima|proxima)\b'
    r'|\ba que hora\b|\bque hora\b'
)

# Pre-normalized keyword lists (computed once at startup)
KEYWORDS_NORM = {k: [_norm(kw) for kw in v] for k, v in KEYWORDS.items()}

def is_winter():
    return ahora().month in [4, 5, 6, 7, 8, 9]


def load_rag_file(filename):
    try:
        with open(os.path.join(BASE_DIR, "rag", filename), 'r', encoding='utf-8') as f:
            return f.read()
    except Exception:
        return ""


def load_weather_data():
    try:
        with open(os.path.join(BASE_DIR, "rag", "weather_data.json"), 'r') as f:
            return json.load(f)
    except Exception:
        return None


def respuesta_mareas():
    """Lo que se contesta cuando piden las mareas: el grafico del INA y, debajo, los
    niveles de la tabla que el INA dibuja al costado (ver mareas_ina.py), con la
    referencia baja/normal/alta. Si la tabla no se pudo leer, queda el grafico solo."""
    texto = mareas_ina.texto(markdown=True)
    resp = {"reply": texto or "Acá tenés el pronóstico de mareas del INA 🌊",
            "images": ["/img/marea.png"],
            "quick_replies": ["🌤️ Clima", "🌬️ WindGurú", "⛵ Colectivas"],
            "type": "mareas"}
    notas = [n for n in (aviso_tabla_vieja(), aviso_png_viejo()) if n]
    if notas:
        resp["note"] = " ".join(notas)
    _aviso = _aviso_envios_mareas()
    if _aviso:
        resp["reply"] += "\n\n" + _aviso
    return resp


def _aviso_envios_mareas():
    """Anota el pedido de mareas en la sesión y, si la persona pide mucho, devuelve el
    aviso del envío diario por Telegram (una vez por día como mucho)."""
    if not has_request_context():
        return None
    hoy = ahora().date()
    desde = hoy - timedelta(days=aviso_envios.DIAS_VENTANA - 1)
    pedidos = [d for d in session.get('mareas_pedidos', []) if d >= desde.isoformat()]
    pedidos = (pedidos + [hoy.isoformat()])[-20:]
    session['mareas_pedidos'] = pedidos
    session.modified = True
    if session.get('mareas_aviso') == hoy.isoformat():
        return None
    if not aviso_envios.pide_mucho([date.fromisoformat(d) for d in pedidos], hoy):
        return None
    session['mareas_aviso'] = hoy.isoformat()
    return aviso_envios.TEXTO_WEB


def build_llm_context(user_input):
    text = _norm(user_input)
    context = []
    if any(k in text for k in KEYWORDS_NORM["weather"]):
        w = load_weather_data()
        if w:
            current = w.get('current_weather', {})
            temp = current.get('main', {}).get('temp', 'N/A')
            feels = current.get('main', {}).get('feels_like', 'N/A')
            humidity = current.get('main', {}).get('humidity', 'N/A')
            desc = current.get('weather', [{}])[0].get('description', 'N/A')
            wind = current.get('wind', {}).get('speed', 'N/A')
            context.append(f"Clima en Tigre: {temp}°C (sensación {feels}°C), {desc}, humedad {humidity}%, viento {wind} m/s")
    # Union aditiva: las keywords siguen valiendo y la regex cubre lo que se les
    # escapaba ("cuando empieza a bajar", "el rio esta alto"). Un falso positivo
    # cuesta ~530 chars de tabla; un falso negativo hace que el LLM hable de
    # mareas sin datos.
    _agua_intent = (any(k in text for k in KEYWORDS_NORM["tides"] + KEYWORDS_NORM["hidrografia"]
                        + KEYWORDS_NORM["nivelrio"])
                    or bool(AGUA_CTX_RE.search(text)))
    _nav_intent = bool(NAV_ADVICE_RE.search(text))
    if _agua_intent or _nav_intent:
        # El "RAG" de mareas: la tabla del grafico del INA ya leida a texto.
        context.append(mareas_ina.contexto_llm())
        context.append(ESCALA_PARA_LLM)
        _aviso_llm = instruccion_para_llm()
        if _aviso_llm:
            context.append(_aviso_llm)
    if any(k in text for k in KEYWORDS_NORM["emergencias"]):
        context.append(load_rag_file("emergencias.txt"))
        # 'policia' ya es keyword de emergencias, pero policia.txt no lo leia nadie.
        context.append(load_rag_file("policia.txt"))
    if any(k in text for k in KEYWORDS_NORM["escuelas"]):
        context.append(load_rag_file("escuelas.txt"))
    if any(k in text for k in KEYWORDS_NORM["almacen"]):
        context.append(load_rag_file("almaceneras.txt"))
    _colectivas_cargadas = False
    if any(k in text for k in KEYWORDS_NORM["jilguero"]):
        context.append(load_rag_file("jilguero.txt"));    _colectivas_cargadas = True
    if any(k in text for k in KEYWORDS_NORM["interislena"]):
        context.append(load_rag_file("interislena.txt")); _colectivas_cargadas = True
    if any(k in text for k in KEYWORDS_NORM["lineasdelta"]):
        context.append(load_rag_file("lineasdelta.txt")); _colectivas_cargadas = True
    # Si pregunta por horarios pero no nombró ninguna línea, cargar las tres.
    # Sin esto el LLM se quedaba sin datos e inventaba horarios: pasó el 25/08 con
    # "la colectiva de toro y torito", que sí está en rag/interislena.txt.
    if not _colectivas_cargadas and HORARIOS_RE.search(text):
        # Pero no si lo que se pregunta es el agua y no los horarios: "cuando es la
        # proxima pleamar" disparaba HORARIOS_RE por 'proxima' y se llevaba 18k de
        # horarios al contexto; "me conviene salir en lancha" lo disparaba por
        # 'lancha'. Se corta solo cuando NO hay pedido de horario de verdad.
        _habla_de_marea = bool(re.search(r'\b(marea|mareas|pleamar|bajamar|bajante|creciente)\b', text))
        _menciona_lancha = bool(re.search(r'\b(lancha|lanchas|colectiva|colectivas|barco|catamaran)\b', text))
        _pide_horarios = bool(HORARIOS_FUERTE_RE.search(text))
        # G1: nombra la marea y ninguna lancha → es pregunta de marea ("a que hora
        #     es la bajamar", "cuando es la proxima pleamar" disparaban por 'proxima').
        # G2: no pide horarios de verdad pero si hay intencion de agua o navegacion
        #     ("me conviene salir en lancha a la tarde" disparaba por 'lancha').
        _saltear = ((_habla_de_marea and not _menciona_lancha)
                    or (not _pide_horarios and (_agua_intent or _nav_intent)))
        if not _saltear:
            for _archivo in ("jilguero.txt", "interislena.txt", "lineasdelta.txt"):
                context.append(load_rag_file(_archivo))
    # Tarifas: siempre que se hable de colectivas (se ofrecen) o se pregunte por precios.
    if (_colectivas_cargadas or HORARIOS_RE.search(text)
            or re.search(r'\b(tarifas?|precios?|pasajes?|boletos?|colectivas?|lanchas?)\b', text)):
        context.append(texto_tarifas())
        context.append("INSTRUCCIÓN: cuando el usuario consulte por lanchas colectivas, mencionale que "
                       "también tenés las tarifas y que puede pedirlas escribiendo 'tarifas'. Si pregunta "
                       "por precios, usá SOLO la tabla de tarifas de arriba e indicá que es la "
                       "actualización de noviembre 2026.")
    _base_act_kws = (KEYWORDS_NORM["activities"] + KEYWORDS_NORM["amanita"] + KEYWORDS_NORM["alfareria"] +
                     KEYWORDS_NORM["labusqueda"] + KEYWORDS_NORM["kayaks"] + KEYWORDS_NORM["masajes"] +
                     KEYWORDS_NORM["familia"] + KEYWORDS_NORM["mimbre"] + KEYWORDS_NORM["electricista"] + KEYWORDS_NORM["frutales"] +
                     KEYWORDS_NORM["dulceras"] + KEYWORDS_NORM["vivero"] + KEYWORDS_NORM["nahuel"] +
                     KEYWORDS_NORM["aguariba"] + KEYWORDS_NORM["sublinor"] + KEYWORDS_NORM["yoga"] +
                     KEYWORDS_NORM["igarapedelta"] + KEYWORDS_NORM["taxifletes"] +
                     KEYWORDS_NORM["fletesmareaexpress"] + KEYWORDS_NORM["viajesvita"] +
                     KEYWORDS_NORM["oscart"] + KEYWORDS_NORM["deltafix"] +
                     KEYWORDS_NORM["fletesnauticos"] + KEYWORDS_NORM["mecanica"] +
                     KEYWORDS_NORM["residuoteca"] + KEYWORDS_NORM["globorojo"])
    _lena_ok = (any(k in text for k in KEYWORDS_NORM["lena"]) and
                not any(k in text for k in KEYWORDS_NORM["interislena"]))
    _agua_ok = any(k in text for k in KEYWORDS_NORM["agua"])
    if any(k in text for k in _base_act_kws) or _lena_ok or _agua_ok:
        context.append(load_rag_file("actividades.txt"))
    return "\n\n".join(c for c in context if c)


# ── Almaceneras data ──────────────────────────────────────────────────────────

ALMACENERAS = {
    "Carmencita":      "🛒 *Carmencita*\nLUNES y SÁBADOS: Angostura / Espera / Cruz Colorada\nMARTES: Paraná Miní / Paraná Guazú / Naranjo / Merlo\nMIÉRCOLES: Río Manzano / Barca / Barquita\n📞 11 6158-8380",
    "Nilda Alicia":    "🛒 *Nilda Alicia* (Anita) — Miguel Machado\nMARTES, VIERNES: Río Sarmiento / Río San Antonio\nMIÉRCOLES, SÁBADO: Río Capitán / Rama Negra / Arroyo Toro\n📞 1557490961",
    "Cachito":         "🛒 *Cachito* — Aníbal Isea\nLUN, MIÉ, VIE, SÁB: Río Carapachay hasta el 500\nDOMINGO: Río Carapachay hasta Angostura\n📞 11 6572-1030",
    "Elsa María":      "🛒 *Elsa María* — Mayorista\n📞 1565548280",
    "Sta. Teresita A": "🛒 *Santa Teresita* (ex Negrita) — Ángel Ojeda\nMARTES y SÁBADO: Río Carapachay hasta Río Paraná\nMIÉRCOLES y VIERNES: Arroyo Espera hasta Cruz Colorada\n📞 1532661770",
    "Juan y Juan":     "🛒 *Juan y Juan* — Tito Hendenreich — Mayorista\n📞 15 5095771 / 15 31905299",
    "Sta. Teresita R": "🛒 *Santa Teresita* — Ricardo Ojeda\nMARTES, JUEVES, SÁBADO y DOMINGO\nRío Luján / Canal Arias hasta el Paraná",
    "Adriana":         "🛒 *Adriana* — Leo Rinaldi\nMIÉRCOLES, DOMINGO: Arroyo Abra Vieja\nJUEVES, SÁBADO: Toro / Antequera / Arroyo Banco / Andresito\n📞 1569789983",
    "Buena Vida":      "🛒 *Buena Vida* — Cristian Lara\nLUNES: Arroyo Dorado / Sábalos / Arroyon / Boraso\nVIERNES: Arroyo Tiburón / Canal del Este y Aguajes\n📞 1553395931",
    "Esperanza R":     "🛒 *Esperanza R* — Oscar Suárez\nMARTES, JUEVES y SÁBADO\nRío Carapachay hasta Sienará / Río Luján / Arroyo Caraguatá hasta el 400\n📞 1565098174",
    "Gardenia":        "🛒 *Gardenia* — Mayorista\n📞 1540554422 / 1531882922",
    "Gloria I":        "🛒 *Gloria I* — Jorge Rinaldi\nMIÉRCOLES: Río San Antonio / Canal Honda / Aguaje del Durazno\nJUEVES: Chaná / Paraná Mini / Tuyú Paré\nVIERNES: Arroyo Correntoso / La Barca / La Barquita\n📞 1531298913",
    "Ignacio Franco":  "🛒 *Ignacio Franco* — Familia Bettiga\nMIÉRCOLES: Río Sarmiento / Capitán hasta Club Imos / Fredes\nJUEVES: Río Capitán / Arroyo Fredes\nVIERNES: Arroyo Estudiante / Felicaria / Paraná Mini\nSÁBADO: Arroyo Fredes / Paraná Miní / Tuyú Paré / Chaná\n📞 1562828206",
    "Madreselva":      "🛒 *Madreselva* — Familia Bettiga\nMIÉRCOLES: Capitán arriba / Estudiante / Paicarabí\nJUEVES: Río Sarmiento / Espera / Cruz Colorada\nVIERNES: Paicarabí / Canal La Serna / Canal 4\n📞 1554709382",
    "Raquel N":        "🛒 *Raquel N* — Roberto Baraldo\nLUNES y SÁBADO: Río Sarmiento / Capitán / Arroyo La Horca\nMARTES y MIÉRCOLES: Río Paraná hasta Carabelas / Canal 5\n📞 1544981064",
    "Stella Maris":    "🛒 *Stella Maris* — Manuel Compagnucci\nVIERNES: Escobar / Paraná / Paycaraby / Estudiantes / Las Cañas\nSÁBADOS: Puerto Escobar / La Serna / Arroyo Chana / Felicaria\n📞 1562771474",
    "Ondimar":         "🛒 *Ondimar*\n📞 11-62771474",
}

AGENDA_OPTIONS = {
    "Amanita Canoa":       "amanita canoa",
    "Kutral Alfarería":    "alfareria kutral",
    "La Búsqueda":         "la busqueda",
    "Cañaveral Kayaks":    "canaveral kayaks",
    "Masaje Thai":         "masaje thai",
    "Familia Isleña":      "familia islena",
    "Planta Frutales":     "planta frutales",
    "Dulceras del Río":    "dulceras del rio",
    "Vivero Isleño":       "vivero isleno",
    "Nahuel Servicios":    "nahuel servicios",
    "Aguariba Anfibia":    "aguariba",
    "Leña a tu Muelle":    "leña muelle",
    "Agua 💧":             "agua muelle bidones",
    "Sublinor Gráfica 🖨️":    "sublinor imprenta",
    "Yoga con Lau 🧘":        "yoga lau",
    "Igarapé Delta 🌿":       "igarape delta senderismo",
    "Lanchas Taxis y Fletes 🚤": "taxifletes traslado lancha",
    "Mimbre del Chiricote 🧺":   "mimbre cesteria chiricote",
    "Electricista ⚡":            "electricista gonzalo",
    "Deltafix 📱":               "deltafix reparacion celular",
    "Mecánica Náutica ⚙️":       "mecanica nautica angel cenizo",
    "La Residuoteca ♻️":         "residuoteca residuos",
    "Proveeduría Globo Rojo 🛒": "globo rojo proveeduria",
}


SOCIAL_GREETINGS = ['hola', 'buenas', 'buen dia', 'buen día', 'buenos dias', 'buenos días',
                    'buenas tardes', 'buenas noches', 'hey']
SOCIAL_THANKS    = ['gracias', 'muchas gracias', 'mil gracias', 'grax']
SOCIAL_BYE       = ['chau', 'adios', 'adiós', 'hasta luego', 'nos vemos']

def _social_match(text, keywords):
    """Coincidencia con word boundary para evitar falsos positivos en substrings.
    Normaliza tanto el texto como las keywords para matching sin tildes."""
    text_n = _norm(text)
    return any(re.search(r'\b' + re.escape(_norm(k)) + r'\b', text_n) for k in keywords)

GREETING_REPLIES = [
    "¡Hola! Soy Deltix, el bot del humedal 🦦 ¿En qué te puedo ayudar?\n\nPreguntame sobre clima, mareas, colectivas, almaceneras o actividades del Delta.",
    "¡Buenas! Soy Deltix 🌿 Estoy acá para ayudarte con info del Delta del Paraná.\n\nPreguntame sobre clima, mareas, horarios de lanchas, almaceneras o actividades.",
    "¡Hola! 🦦 ¿Qué necesitás saber del Delta?",
]
THANKS_REPLIES = [
    "¡De nada! Es un placer ayudar a lxs humanos que visitan el humedal 🦦",
    "¡De nada! Siempre a disposición 🌿",
    "¡Con gusto! Para eso estoy 🦦",
]
BYE_REPLIES = [
    "¡Hasta luego! Que disfrutes el humedal 🌿",
    "¡Chau! Volvé cuando quieras 🦦",
    "¡Hasta la próxima! Que estés bien 🌿",
]

GREETING_CHIPS = ["🌊 Mareas", "⛵ Colectivas", "🛒 Almaceneras", "🗓️ Agenda del Río", "🌤️ Clima"]


def handle_social_flow(user_input):
    """
    Responde a saludos, agradecimientos y despedidas sin llamar al LLM.
    - Solo actúa sobre mensajes cortos (≤ 6 palabras).
    - No interrumpe flows activos (almaceneras, colectivas, agenda).
    - Usa word boundaries para evitar falsos positivos en substrings.
    """
    # No interrumpir si hay un flow multi-paso activo
    if session.get('alm_flow') or session.get('col') or session.get('agenda_flow'):
        return None

    text = user_input.strip()
    if len(text.split()) > 6:
        return None

    if _social_match(text, SOCIAL_THANKS):
        return {"reply": random.choice(THANKS_REPLIES), "images": [], "quick_replies": []}

    if _social_match(text, SOCIAL_BYE):
        return {"reply": random.choice(BYE_REPLIES), "images": [], "quick_replies": []}

    if _social_match(text, SOCIAL_GREETINGS):
        return {"reply": random.choice(GREETING_REPLIES), "images": [], "quick_replies": GREETING_CHIPS}

    return None


def _is_different_topic(text):
    """Devuelve True si el texto claramente corresponde a otro dominio."""
    text = _norm(text)
    other_kws = (
        KEYWORDS_NORM["weather"] + KEYWORDS_NORM["tides"] + KEYWORDS_NORM["hidrografia"] +
        KEYWORDS_NORM["agenda"] + KEYWORDS_NORM["windguru"] + KEYWORDS_NORM["jilguero"] +
        KEYWORDS_NORM["interislena"] + KEYWORDS_NORM["lineasdelta"] + KEYWORDS_NORM["colectivas"] +
        KEYWORDS_NORM["memes"] + KEYWORDS_NORM["taxifletes"] + KEYWORDS_NORM["fletesnauticos"] +
        KEYWORDS_NORM["fletesmareaexpress"] + KEYWORDS_NORM["viajesvita"] + KEYWORDS_NORM["oscart"]
    )
    return any(k in text for k in other_kws)


def _is_taxiflete(text):
    """True si el texto pide un taxi/flete náutico (tiene prioridad sobre 'lancha' genérico)."""
    taxiflete_kws = (KEYWORDS_NORM["taxifletes"] + KEYWORDS_NORM["fletesnauticos"] +
                     KEYWORDS_NORM["fletesmareaexpress"] + KEYWORDS_NORM["viajesvita"] +
                     KEYWORDS_NORM["oscart"])
    return any(k in text for k in taxiflete_kws)


def handle_almaceneras_flow(user_input):
    text = user_input.strip()
    text_lower = _norm(text)
    alm = session.get('alm_flow')

    _alm_note = "La comunidad Deltix se fortalece por el aporte de habitantes de la isla 🌿"

    if alm and alm.get('step') == 'select':
        # Buscar coincidencia con nombre de almacenera
        for name, info in ALMACENERAS.items():
            if _norm(name) in text_lower or text_lower in _norm(name):
                session.pop('alm_flow', None)
                session.modified = True
                return {"reply": info, "images": [], "quick_replies": ["✏️ Sugerí una modificación", "✏️ Sugerir horarios y recorridos"], "note": _alm_note}
        # Sin coincidencia — si es otro tema, liberar el flow
        if _is_different_topic(text_lower):
            session.pop('alm_flow', None)
            session.modified = True
            return None
        # Mismo tema pero input inválido — repetir menú
        return {"reply": "Elegí una almacenera de la lista 👇",
                "images": [], "quick_replies": list(ALMACENERAS.keys())}

    if any(k in text_lower for k in KEYWORDS_NORM["almacen"]):
        session['alm_flow'] = {'step': 'select'}
        session.modified = True
        return {"reply": "¿Cuál almacenera querés consultar? 🛒",
                "images": [], "quick_replies": list(ALMACENERAS.keys())}

    return None


def handle_agenda_flow(user_input):
    text = user_input.strip()
    text_lower = _norm(text)
    agenda = session.get('agenda_flow')

    if agenda and agenda.get('step') == 'select':
        for label, query in AGENDA_OPTIONS.items():
            # Word boundary matching para evitar falsos positivos por substring
            # (ej. "delta" dentro de "deltafix", "del" dentro de "delta")
            words = [w for w in query.split() if len(w) >= 4]
            if words and any(re.search(r'\b' + re.escape(w) + r'\b', text_lower) for w in words):
                session.pop('agenda_flow', None)
                session.modified = True
                return detect_quick_response(query)
        # Sin coincidencia — si es otro tema, liberar el flow
        if _is_different_topic(text_lower):
            session.pop('agenda_flow', None)
            session.modified = True
            # Si el texto MISMO es un keyword de agenda, reiniciar el flow en lugar de caer al LLM
            if any(k in text_lower for k in KEYWORDS_NORM["agenda"]):
                session['agenda_flow'] = {'step': 'select'}
                session.modified = True
                return {"reply": "¿Qué actividad te interesa? 🌿",
                        "images": [], "quick_replies": list(AGENDA_OPTIONS.keys()) + ["➕ Sumá tu emprendimiento", "✏️ Cambiar o dar de baja mis datos"]}
            return None
        return {"reply": "Elegí una actividad 👇",
                "images": [], "quick_replies": list(AGENDA_OPTIONS.keys())}

    # Solo el pedido del menú ("agenda", "actividades del delta"). Una pregunta que
    # nombra las actividades ("según el clima, qué actividades me recomendás este
    # fin de semana?") va al LLM, que tiene la agenda y el clima en el contexto: el
    # 11/12 esa pregunta recibió el menú en vez de una respuesta.
    if any(k in text_lower for k in KEYWORDS_NORM["agenda"]) and _pide_menu_agenda(text_lower):
        session['agenda_flow'] = {'step': 'select'}
        session.modified = True
        return {"reply": "¿Qué actividad te interesa? 🌿",
                "images": [], "quick_replies": list(AGENDA_OPTIONS.keys()) + ["➕ Sumá tu emprendimiento", "✏️ Cambiar o dar de baja mis datos"]}

    return None


def _pide_menu_agenda(text):
    """True si el mensaje pide el menú de la agenda y no hace una pregunta."""
    return '?' not in text and len(text.split()) <= 4


def handle_memes_flow(user_input):
    text = _norm(user_input).strip()
    meme = session.get('meme_flow')

    if meme:
        step = meme.get('step')

        # Word boundaries para evitar falsos positivos: "no" en "invierno", "si" en substrings, etc.
        def _mw(keywords, t):
            return any(re.search(r'\b' + re.escape(k) + r'\b', t) for k in keywords)

        if step == 'more':
            if _mw(['si', 'sí', 'dale', 'otro', 'mas', 'más', 'meme', 'memes'], text):
                session['meme_flow'] = {'step': 'more2'}
                session.modified = True
                n = random.randint(1, 56)
                return {"reply": None,
                        "images": [f"/img/memes/{n}.png"],
                        "footer_text": "Uno más? 😄",
                        "quick_replies": ["Sí, otro 😄", "No gracias"]}
            if _mw(['no', 'gracias', 'listo'], text):
                session.pop('meme_flow', None)
                session.modified = True
                return {"reply": "Bueno... si querés podés seguir explorando el delta con Deltix 🦫",
                        "images": [], "quick_replies": []}

        if step == 'more2':
            if _mw(['si', 'sí', 'dale', 'otro', 'mas', 'más', 'meme', 'memes'], text):
                session['meme_flow'] = {'step': 'more'}
                session.modified = True
                n = random.randint(1, 56)
                return {"reply": None,
                        "images": [f"/img/memes/{n}.png"],
                        "footer_text": "Te mando otro? 😄",
                        "quick_replies": ["Sí, otro 😄", "No gracias"]}
            if _mw(['no', 'gracias', 'listo'], text):
                session.pop('meme_flow', None)
                session.modified = True
                return {"reply": "Bueno... si querés podés seguir explorando el delta con Deltix 🦫",
                        "images": [], "quick_replies": []}

        return None

    if any(k in text for k in KEYWORDS_NORM["memes"]):
        session['meme_flow'] = {'step': 'more'}
        session.modified = True
        n = random.randint(1, 56)
        return {
            "reply": "...me encantan los memes islenials 😄 Te mando uno:",
            "images": [f"/img/memes/{n}.png"],
            "footer_text": "Buenísimo, no? Son de la página **Memes Islenials**. Te recomiendo que la sigas en las redes 🏝️",
            "quick_replies": ["Otro meme 😄", "No gracias"]
        }

    return None


_COL_NOTE = "La comunidad Deltix se fortalece por el aporte de habitantes de la isla 🌿"


def _etiqueta_colectivas(c):
    """'Jilguero vuelta', 'Interisleña ida invierno', 'Museo Sarmiento'."""
    if c.get('museo'):
        return "Museo Sarmiento"
    if c.get('linea') == 'jilguero':
        return "Jilguero %s" % c['direccion']
    if c.get('linea') == 'interislena':
        if c['direccion'] == 'vuelta':
            return "Interisleña vuelta"      # la vuelta es una sola (invierno)
        return "Interisleña %s %s" % (c['direccion'], c.get('temporada', 'invierno'))
    return "Líneas Delta %s %s" % (c['direccion'],
                                   c.get('periodo', 'escolar').replace('_', ' '))


def _chip_ultima_consulta():
    """Chip para repetir la última consulta de colectivas, o None si no hay.

    El que viaja todos los días repetía los tres pasos (colectivas → línea →
    ida/vuelta) cinco o seis veces por día: en el log hay sesiones que son solo eso,
    la misma secuencia una y otra vez. Con el chip es un tap. Sobrevive al cierre
    del navegador porque la cookie de sesión es permanente.
    """
    ultima = session.get('col_ultima')
    if not ultima:
        return None
    return "🔁 %s" % _etiqueta_colectivas(ultima)


def _parsear_colectivas(text):
    """Consulta completa en un solo mensaje → dict, o None si falta algún dato.

    Cubre el click en el chip de la última consulta ('🔁 Jilguero vuelta', que llega
    acá sin el emoji porque _norm lo descarta) y también lo escrito a mano
    ('jilguero vuelta'). Se exige la combinación completa: si falta la temporada de
    Interisleña o el período de Líneas Delta devuelve None y el flujo pregunta como
    siempre, en vez de adivinar por el usuario.

    'ida' y 'vuelta' van con word boundary: con substring, 'ida' matchearía
    "comida" y "salida".
    """
    if 'museo' in text and any(k in text for k in KEYWORDS_NORM["interislena"]):
        return {'linea': 'interislena', 'museo': True}
    if re.search(r'\bida\b', text):
        direccion = 'ida'
    elif re.search(r'\bvuelta\b', text):
        direccion = 'vuelta'
    else:
        return None
    if any(k in text for k in KEYWORDS_NORM["jilguero"]):
        return {'linea': 'jilguero', 'direccion': direccion}
    if any(k in text for k in KEYWORDS_NORM["interislena"]):
        if direccion == 'vuelta':
            return {'linea': 'interislena', 'direccion': 'vuelta'}
        if 'invierno' in text:
            return {'linea': 'interislena', 'direccion': direccion, 'temporada': 'invierno'}
        if 'verano' in text:
            return {'linea': 'interislena', 'direccion': direccion, 'temporada': 'verano'}
        return None
    if any(k in text for k in KEYWORDS_NORM["lineasdelta"]):
        if 'no escolar' in text:
            return {'linea': 'lineasdelta', 'direccion': direccion, 'periodo': 'no_escolar'}
        if 'escolar' in text:
            return {'linea': 'lineasdelta', 'direccion': direccion, 'periodo': 'escolar'}
        return None
    return None


def _respuesta_colectivas(c):
    """Respuesta final de colectivas y, de paso, la guarda como última consulta.

    Es el único lugar donde se arma el horario, así que el chip de repetir y los
    tres pasos del flujo dan exactamente lo mismo.
    """
    session.pop('col', None)
    session['col_ultima'] = c
    session.modified = True

    if c.get('museo'):
        return {"reply": texto_museo(), "images": [],
                "quick_replies": [CHIP_LANCHAS_CERCA, "📞 Interisleña: 4749-0900",
                                  "💲 Tarifas", "✏️ Sugerí una modificación"]}

    linea, direccion = c['linea'], c['direccion']

    if linea == 'jilguero':
        return {
            "reply": f"Jilguero — {direccion.capitalize()} 🚢",
            "images": [f"/img/colectivas/jilguero_{direccion}.png"],
            "quick_replies": [CHIP_LANCHAS_CERCA, "💲 Tarifas", "✏️ Sugerí una modificación"],
            "note": _COL_NOTE
        }

    if linea == 'interislena':
        temporada = c.get('temporada', 'invierno')
        temp_label = temporada.capitalize()
        if direccion == 'ida':
            return {
                "reply": f"Interisleña — Ida — {temp_label} ⛵\nSalidas desde Tigre hacia las islas:",
                "images": [f"/img/colectivas/interislena_ida_{temporada}.png"],
                "quick_replies": [
                    CHIP_LANCHAS_CERCA,
                    "Interisleña vuelta",
                    "📞 Interisleña: 4749-0900",
                    "💲 Tarifas", "✏️ Sugerí una modificación"
                ],
                "note": _COL_NOTE
            }
        # vuelta: las llegadas a Tigre de cada recorrido (invierno; de verano no hay
        # vuelta publicada). Sale de horarios_lanchas.json, los mismos datos que usa
        # el cálculo por muelle: antes era un texto copiado a mano que decía "Salidas"
        # cuando son llegadas, y se mostraba igual si se había elegido verano.
        return {
            "reply": texto_vuelta_interislena(),
            "images": [],
            "quick_replies": [CHIP_LANCHAS_CERCA, "📞 Interisleña: 4749-0900",
                              "💲 Tarifas", "✏️ Sugerí una modificación"],
            "note": _COL_NOTE
        }

    # lineasdelta
    periodo = c.get('periodo', 'escolar')
    label = periodo.replace('_', ' ')
    return {
        "reply": f"Líneas Delta — {direccion.capitalize()} — {label.capitalize()} 🛥️",
        "images": [f"/img/colectivas/lineas_delta_{direccion}_{periodo}.png"],
        "quick_replies": [CHIP_LANCHAS_CERCA, "💲 Tarifas", "✏️ Sugerí una modificación"],
        "note": _COL_NOTE
    }


# Nombre de la empresa en el mensaje: con él, una parada escrita sigue el flujo de
# esa empresa ("interisleña rama negra") en vez de la respuesta por parada.
_NOMBRA_EMPRESA_RE = re.compile(r'\b(jilguero|interislena|lineas ?delta|pfluger)\b')

# Respuestas sueltas a los pasos del menú (los chips y lo mismo escrito a mano)
_SUELTAS = {
    'escolar': {'linea': 'lineasdelta', 'periodo': 'escolar'},
    'periodo escolar': {'linea': 'lineasdelta', 'periodo': 'escolar'},
    'epoca escolar': {'linea': 'lineasdelta', 'periodo': 'escolar'},
    'no escolar': {'linea': 'lineasdelta', 'periodo': 'no_escolar'},
    'periodo no escolar': {'linea': 'lineasdelta', 'periodo': 'no_escolar'},
    'epoca no escolar': {'linea': 'lineasdelta', 'periodo': 'no_escolar'},
    'invierno': {'linea': 'interislena', 'temporada': 'invierno'},
    'temporada invierno': {'linea': 'interislena', 'temporada': 'invierno'},
    'verano': {'linea': 'interislena', 'temporada': 'verano'},
    'temporada verano': {'linea': 'interislena', 'temporada': 'verano'},
    'ida': {'direccion': 'ida'},
    'vuelta': {'direccion': 'vuelta'},
}


def _respuesta_suelta(text):
    """'No escolar' -> {'linea': 'lineasdelta', 'periodo': 'no_escolar'}; o None.

    Solo el mensaje entero: "vuelta" suelta es una respuesta al menú, "la vuelta de
    jilguero a qué hora es" no.
    """
    limpio = ' '.join(re.sub(r'[^a-z0-9 ]+', ' ', text).split())
    return _SUELTAS.get(limpio)


def _menu_colectivas():
    # Dos grupos: arriba las tablas de cada empresa (salidas y llegadas a la
    # Fluvial de Tigre); abajo, separado, el cálculo para el muelle de la persona.
    # El atajo a la última consulta va primero en las tablas: para el que viaja
    # siempre por el mismo lado, es la respuesta en un tap en vez de tres.
    _atajo = _chip_ultima_consulta()
    _tablas = ([_atajo] if _atajo else []) + ["Jilguero", "Interisleña", "Líneas Delta", "💲 Tarifas"]
    return {"reply": "¿Qué querés consultar? 🚢",
            "images": [],
            "quick_replies": ([SEPARADOR_CHIPS + TITULO_TABLAS_FLUVIAL] + _tablas
                              + [SEPARADOR_CHIPS, CHIP_LANCHAS_CERCA, CHIP_MIS_MUELLES])}


def _siguiente_paso_colectivas(c):
    """Con lo que ya se sabe de la consulta, pregunta lo que falta o la contesta.

    c junta línea, período (Líneas Delta), temporada (Interisleña) y dirección,
    vengan del paso en curso o de una respuesta suelta. Así el orden en que llegan
    no importa y un paso perdido no deja a la persona afuera del menú.
    """
    c = {k: v for k, v in c.items() if k != 'step'}
    linea, direccion = c.get('linea'), c.get('direccion')

    def preguntar(step, reply, chips):
        session['col'] = {**c, 'step': step}
        session.modified = True
        return {"reply": reply, "images": [], "quick_replies": chips}

    if not linea:
        r = _menu_colectivas()
        session['col'] = {**c, 'step': 'linea'}
        session.modified = True
        return r
    if linea == 'lineasdelta' and not c.get('periodo'):
        return preguntar('periodo', "Líneas Delta 🛥️ ¿Período escolar o no escolar?",
                         ["Escolar", "No escolar"])
    # La vuelta de Interisleña es una sola (no depende de la temporada)
    if linea == 'interislena' and not c.get('temporada') and direccion != 'vuelta':
        if direccion == 'ida':
            return preguntar('temporada', "Interisleña ⛵ ¿Temporada invierno o verano?",
                             ["Invierno", "Verano"])
        return preguntar('temporada', "Interisleña ⛵ ¿Qué querés ver?",
                         ["Invierno", "Verano", "Vuelta a Tigre", "Museo Sarmiento"])
    if not direccion:
        if linea == 'lineasdelta':
            reply = ("Período no escolar 🏖️ ¿Ida o vuelta?" if c['periodo'] == 'no_escolar'
                     else "Período escolar 📚 ¿Ida o vuelta?")
        elif linea == 'interislena':
            reply = ("Temporada invierno ❄️ ¿Ida o vuelta?" if c['temporada'] == 'invierno'
                     else "Temporada verano ☀️ ¿Ida o vuelta?")
        else:
            reply = "Jilguero 🚢 ¿Ida o vuelta?"
        return preguntar('direccion', reply, ["Ida", "Vuelta"])
    return _respuesta_colectivas(c)


def handle_colectivas_flow(user_input):
    """
    Maneja el flujo conversacional de colectivas paso a paso.
    Guarda el estado en session['col']. Retorna dict o None.
    Preguntas específicas (con '?', 'cuándo', etc.) van al LLM con RAG.
    """
    text = _norm(user_input).strip()
    col = session.get('col')

    # Tarifas: se piden con "tarifas" o "cuánto sale/cuesta la lancha". Van antes que
    # los horarios y cierran cualquier flujo activo.
    _pide_tarifas = (re.search(r'\btarifas?\b', text) or
                     (re.search(r'\bcuanto\b', text) and
                      re.search(r'\b(sale|cuesta|cobran|vale)\b', text) and
                      re.search(r'\b(lanchas?|colectivas?|pasajes?|boletos?)\b', text)))
    if _pide_tarifas and not _is_taxiflete(text):
        session.pop('col', None)
        session.modified = True
        return {"reply": texto_tarifas(), "images": [],
                "quick_replies": ["Horarios de colectivas", "✏️ Sugerí una modificación"]}

    # Parada escrita a mano ("Arroyo espera", "rama negra", "a qué hora pasa la
    # lancha por el Capitán"): qué lanchas pasan por ahí hoy, desde los horarios y
    # no desde el LLM. Va antes del flujo y de las preguntas al LLM: en el historial,
    # Telegram contestaba "no entendí" y el LLM confundía llegada con salida.
    # Si nombra la empresa ("interisleña rama negra") sigue el flujo de la empresa.
    _parada = parada_en_texto(user_input)
    if _parada and not _NOMBRA_EMPRESA_RE.search(text) and not _is_taxiflete(text):
        session.pop('col', None)
        session.modified = True
        return {"reply": texto_parada(_parada), "images": [],
                "quick_replies": [CHIP_LANCHAS_CERCA, CHIP_MIS_MUELLES, "Horarios de colectivas"]}

    # Respuesta suelta a un paso del menú ("No escolar", "Invierno", "Vuelta"):
    # se completa con lo que ya se sabe, aunque falte el paso anterior. El 23/12 la
    # web perdió el paso "período" (la cookie de esa respuesta no volvió) y
    # "No escolar" terminó en el LLM, que contestó cualquier cosa. "No escolar"
    # solo puede ser Líneas Delta e "Invierno" solo Interisleña, así que no hace
    # falta el paso anterior para seguir.
    _suelta = _respuesta_suelta(text)
    if _suelta and not _is_taxiflete(text):
        return _siguiente_paso_colectivas({**(col or {}), **_suelta})

    # Preguntas específicas de horario → LLM con RAG (no flujo guiado)
    if not col:
        specific_patterns = ['?', 'cuando', 'a que hora', 'que hora',
                             'ultim', 'primer', 'sale desde', 'llega a', 'demora',
                             'tarda', 'horario de', 'cuantos', 'hay servicio']
        if any(p in text for p in specific_patterns):
            return None

    # Consulta completa en un mensaje: el chip "🔁 Jilguero vuelta" de la última
    # consulta, o alguien que escribe "jilguero vuelta" de una. Va antes del flujo
    # paso a paso para no preguntarle lo que ya dijo.
    _completa = _parsear_colectivas(text)
    if _completa and not _is_taxiflete(text):
        return _respuesta_colectivas(_completa)

    # ── Estamos dentro de un flujo activo ──
    if col:
        step = col.get('step')

        if step == 'linea':
            # Con lo que ya se sabía (una "Vuelta" suelta antes de elegir la línea)
            for _clave, _linea in (("jilguero", "jilguero"), ("interislena", "interislena"),
                                   ("lineasdelta", "lineasdelta")):
                if any(k in text for k in KEYWORDS_NORM[_clave]):
                    return _siguiente_paso_colectivas({**col, 'linea': _linea})

        elif step == 'temporada':
            # El Museo va primero: no depende de temporada (el cartel del muelle
            # es uno solo) y cierra el flujo sin preguntar ida o vuelta, porque
            # trae las dos direcciones.
            if 'museo' in text or 'sarmiento' in text:
                return _respuesta_colectivas({'linea': 'interislena', 'museo': True})
            if re.search(r'\bvuelta\b', text):
                return _respuesta_colectivas({'linea': 'interislena', 'direccion': 'vuelta'})
            if 'invierno' in text:
                session['col'] = {**col, 'step': 'direccion', 'temporada': 'invierno'}
                session.modified = True
                return {"reply": "Temporada invierno ❄️ ¿Ida o vuelta?", "images": [],
                        "quick_replies": ["Ida", "Vuelta"]}
            if 'verano' in text:
                session['col'] = {**col, 'step': 'direccion', 'temporada': 'verano'}
                session.modified = True
                return {"reply": "Temporada verano ☀️ ¿Ida o vuelta?", "images": [],
                        "quick_replies": ["Ida", "Vuelta"]}

        elif step == 'periodo':
            if 'no' in text:
                session['col'] = {**col, 'step': 'direccion', 'periodo': 'no_escolar'}
                session.modified = True
                return {"reply": "Período no escolar 🏖️ ¿Ida o vuelta?", "images": [],
                        "quick_replies": ["Ida", "Vuelta"]}
            if 'escolar' in text:
                session['col'] = {**col, 'step': 'direccion', 'periodo': 'escolar'}
                session.modified = True
                return {"reply": "Período escolar 📚 ¿Ida o vuelta?", "images": [],
                        "quick_replies": ["Ida", "Vuelta"]}

        elif step == 'direccion':
            # Palabras enteras: con substring, "salida" contaba como 'ida'
            if re.search(r'\bida\b', text):
                direccion = 'ida'
            elif re.search(r'\bvuelta\b', text):
                direccion = 'vuelta'
            else:
                direccion = None
            if direccion is None:
                # Si escribe otra cosa de lanchas ("colectivas", "Lanchas por titi", otra
                # línea) o hace una pregunta, se sale del paso en vez de repetir "Por favor
                # elegí una opción" (la gente quedaba trabada ahí, 3 veces en una semana).
                _otra_cosa = (any(k in text for k in KEYWORDS_NORM["colectivas"])
                              or any(k in text for k in KEYWORDS_NORM["jilguero"])
                              or any(k in text for k in KEYWORDS_NORM["interislena"])
                              or any(k in text for k in KEYWORDS_NORM["lineasdelta"])
                              or re.search(r'\b(lanchas?|horarios?)\b', text))
                if '?' in user_input or len(text.split()) > 2 and not _otra_cosa:
                    session.pop('col', None)
                    session.modified = True
                    return None                   # pregunta: al LLM, con los horarios
                if not _otra_cosa:
                    # Respuesta inválida — recordamos las opciones
                    return {"reply": "Por favor elegí una opción:", "images": [],
                            "quick_replies": ["Ida", "Vuelta", "Volver a colectivas"]}
                session.pop('col', None)
                session.modified = True
                col = None
            else:
                # El flujo ya junto linea, temporada o periodo en session['col']: la
                # respuesta y el guardado de la ultima consulta viven en un solo lugar.
                consulta = {k: v for k, v in col.items() if k != 'step'}
                consulta['direccion'] = direccion
                return _respuesta_colectivas(consulta)

    # ── Inicio del flujo desde cero ──
    if any(k in text for k in KEYWORDS_NORM["colectivas"]) and not _is_taxiflete(text):
        return _siguiente_paso_colectivas({})

    for _clave in ("jilguero", "interislena", "lineasdelta"):
        if any(k in text for k in KEYWORDS_NORM[_clave]):
            return _siguiente_paso_colectivas({'linea': _clave})

    return None


# ── Lanchas cerca: próximas colectivas según dónde está la persona ────────────
# El botón "📍 Calcular horario en que pasa por mi muelle" (antes "Lanchas cerca de mí") le pide la ubicación al navegador (solo si la
# persona da permiso) y la manda con el mensaje, junto con el radio de búsqueda.
# Los botones "📏 Ampliar a 1 km" vuelven a consultar con un radio más grande.
# La ubicación se usa para esta respuesta y no se guarda: el log registra que
# hubo una consulta y con qué radio, no dónde estaba la persona.
# Los radios, los botones de ampliar y el aviso de GPS impreciso están en
# proximas_lanchas.py, compartidos con el bot de Telegram.
#
# Muelles favoritos: la persona los marca en la ventana "⭐ Mis muelles" y quedan
# guardados solo en su navegador (localStorage, no en cookies: así no viajan con
# cada pedido). Donde el servidor pone el botón "⭐ Mis muelles", la página agrega
# antes uno "📌 <nombre>" por muelle; al tocarlo manda ese muelle en vez de la
# ubicación del GPS y la respuesta es la de ese punto, con un radio más chico
# (RADIO_MUELLE_M) para que salgan solo las lanchas que pasan por el muelle. Ni el
# nombre ni el lugar del muelle van al log. Las constantes de los muelles le llegan
# a la página desde acá (ver CONFIG_MUELLES).
# Empieza con 📍 porque así reconocen el botón la página y _pide_lanchas_cerca().
CHIP_LANCHAS_CERCA = "📍 Calcular horario en que pasa por mi muelle"
CHIP_LANCHAS_ACTUALIZAR = "📍 Actualizar"
PREFIJO_MUELLE = "📌"
LARGO_NOMBRE_MUELLE = 30
# Un botón que empieza con SEPARADOR_CHIPS no es un botón: la página corta ahí la fila
# y muestra el resto del texto como título del grupo que sigue (vacío: solo la línea).
SEPARADOR_CHIPS = "§"
TITULO_TABLAS_FLUVIAL = "Horarios de salida y llegada a la Fluvial de Tigre"
CONFIG_MUELLES = {'prefijo': PREFIJO_MUELLE, 'boton': CHIP_MIS_MUELLES, 'largo_nombre': LARGO_NOMBRE_MUELLE,
                  'calcular': CHIP_LANCHAS_CERCA, 'separador': SEPARADOR_CHIPS,
                  'radio_muelle': RADIO_MUELLE_M, 'buscar_en_mapa': BOTON_BUSCAR_EN_MAPA,
                  'ida': BOTON_IDA, 'vuelta': BOTON_VUELTA, 'pregunta_sentido': PREGUNTA_SENTIDO}
# Cierre de todas las respuestas de "Lanchas cerca"
_CHIPS_FINALES_LANCHAS = [CHIP_MIS_MUELLES, "Horarios de colectivas"]
_LANCHAS_CON_MUELLES = f"\nTambién podés consultar por un muelle guardado en «{CHIP_MIS_MUELLES}», sin usar el GPS."
_LANCHAS_SIN_UBICACION = {
    'denegada': ("No tengo permiso para ver tu ubicación 📍\n"
                 "Para darlo, tocá el candado (o los ajustes del sitio) al lado de la dirección, "
                 "permití «Ubicación» y volvé a tocar el botón. Mientras, podés ver los horarios por línea."),
    'no_soportada': "Este navegador no me deja ver la ubicación. Podés ver los horarios por línea.",
    'tiempo': ("No pude obtener tu ubicación: el GPS tardó demasiado. "
               "Probá de nuevo en un rato, mejor al aire libre."),
    'no_disponible': ("No pude obtener tu ubicación: el GPS no respondió. "
                      "Probá de nuevo en un rato, mejor al aire libre."),
}


def _pide_lanchas_cerca(texto):
    t = texto.strip()
    return (t.startswith(('📍', '📏', PREFIJO_MUELLE)) or sentido_del_boton(t) is not None
            or pide_lanchas_cerca(t))


def _nombra_muelle(texto):
    """True si el mensaje es el botón de un muelle favorito ("📌 Casa")."""
    return texto.strip().startswith(PREFIJO_MUELLE)


def _es_numero(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _coordenadas(punto):
    """(lat, lon) si punto es un dict con una latitud y una longitud válidas, o None."""
    if not isinstance(punto, dict):
        return None
    lat, lon = punto.get('lat'), punto.get('lon')
    if _es_numero(lat) and _es_numero(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
        return lat, lon
    return None


def _ubicacion_del_dispositivo(dispositivo):
    """(lat, lon, precisión en metros o None) si la web mandó una ubicación válida."""
    u = dispositivo.get('ubicacion')
    coordenadas = _coordenadas(u)
    if coordenadas is None:
        return None
    precision = u.get('precision_m')
    return (*coordenadas, round(precision) if _es_numero(precision) and precision >= 0 else None)


def _muelle_del_dispositivo(dispositivo):
    """(nombre, lat, lon) del muelle favorito que mandó la web, o None."""
    m = dispositivo.get('muelle')
    coordenadas = _coordenadas(m)
    nombre = m.get('nombre') if coordenadas else None
    if not isinstance(nombre, str) or not nombre.strip():
        return None
    return (' '.join(nombre.split())[:LARGO_NOMBRE_MUELLE], *coordenadas)


def _radio_pedido(dispositivo, texto, por_defecto=RADIO_LANCHAS):
    """Radio de búsqueda: el que manda la web, el del botón tocado o el de siempre."""
    radio = dispositivo.get('radio_m')
    if _es_numero(radio) and 100 <= radio <= 5000:
        return int(radio)
    return radio_en_texto(texto) or por_defecto


def _sentido_pedido(dispositivo, texto):
    """'ida' o 'vuelta': el que eligió la persona en la página (o el botón tocado), o None."""
    sentido = dispositivo.get('sentido')
    return sentido if sentido in ('ida', 'vuelta') else sentido_del_boton(texto)


def _momento_del_dispositivo(dispositivo):
    """Fecha y hora del dispositivo, con su zona horaria, o None para usar la del servidor."""
    texto = dispositivo.get('fecha_hora')
    if not isinstance(texto, str) or len(texto) > 40:
        return None
    try:
        fecha = datetime.fromisoformat(texto)
    except ValueError:
        return None
    return fecha if fecha.utcoffset() is not None else None


def handle_lanchas_cerca(user_input, dispositivo):
    """Próximas lanchas que pasan cerca de la ubicación del dispositivo o de un muelle
    favorito. Retorna dict o None; su "registro" va al log en lugar de la respuesta.
    """
    if not _pide_lanchas_cerca(user_input):
        return None
    session.pop('col', None)          # sale del flujo guiado de colectivas, si estaba en uno
    session.modified = True
    dispositivo = dispositivo if isinstance(dispositivo, dict) else {}
    nombra_muelle = _nombra_muelle(user_input)
    muelle = _muelle_del_dispositivo(dispositivo)
    if muelle:
        nombre_muelle, lat, lon = muelle
        precision = None
    elif nombra_muelle:
        return {"reply": ("No encuentro ese muelle entre los guardados en este dispositivo. "
                          f"Marcalo en «{CHIP_MIS_MUELLES}» o buscá las lanchas cerca de vos con el GPS."),
                "images": [], "quick_replies": [CHIP_LANCHAS_CERCA] + _CHIPS_FINALES_LANCHAS,
                "registro": "[lanchas cerca · muelle favorito que no está guardado]"}
    else:
        ubicacion = _ubicacion_del_dispositivo(dispositivo)
        if ubicacion is None:
            error = dispositivo.get('ubicacion_error')
            reply = _LANCHAS_SIN_UBICACION.get(error) or (
                "Para buscar las lanchas que pasan cerca de vos necesito tu ubicación: tocá "
                f"«{CHIP_LANCHAS_CERCA}» y permití el acceso cuando el navegador lo pida. "
                "La uso solo para esta respuesta y no la guardo.")
            return {"reply": reply + _LANCHAS_CON_MUELLES, "images": [],
                    "quick_replies": [CHIP_LANCHAS_CERCA] + _CHIPS_FINALES_LANCHAS,
                    "registro": f"[lanchas cerca · sin ubicación: {error or 'no la mandó'}]"}
        nombre_muelle = None
        lat, lon, precision = ubicacion

    # Desde un muelle el radio de partida es más chico y "Ampliar"/"Volver" vuelven a
    # él. En "📌 Casa 2 km", "2 km" es parte del nombre del muelle, no el radio.
    base = RADIO_MUELLE_M if nombre_muelle else RADIO_LANCHAS
    radio = _radio_pedido(dispositivo, '' if nombra_muelle else user_input, base)
    # Antes de calcular, la página pregunta para dónde va: se muestra solo ese sentido
    sentido = _sentido_pedido(dispositivo, user_input)
    # Desde un muelle, en el radio de partida, si no hay ningún recorrido se amplía
    # solo (ver proximas_lanchas_ampliando). Si la persona eligió el radio, no.
    calcular = proximas_lanchas_ampliando if (nombre_muelle and radio == base) else proximas_lanchas
    r = calcular(lat, lon, momento=_momento_del_dispositivo(dispositivo), radio_m=radio, sentido=sentido)
    radio = r['radio_m']
    if r.get('ampliado_desde'):
        base = radio            # "Volver a 200 m" no tendría nada
    reply = texto_de_resultado(r, muelle=nombre_muelle) + aviso_precision(precision)
    chips = boton_otro_sentido(sentido) + botones_radio(radio, r['rio'] is not None, base=base)
    if nombre_muelle:
        chips.append(CHIP_LANCHAS_CERCA)          # la alternativa: buscar con el GPS
    elif r['rio'] is not None:
        chips.append(CHIP_LANCHAS_ACTUALIZAR)
    desde = "muelle favorito · " if nombre_muelle else ""
    resp = {"reply": reply, "images": [], "quick_replies": chips + _CHIPS_FINALES_LANCHAS,
            "registro": f"[lanchas cerca · {desde}{sentido or 'ida y vuelta'} · {resumen_para_registro(r)}]"}
    # El mapa viaja con la respuesta y la página lo muestra solo si se toca "🗺️ Mapa";
    # si algo falla al dibujarlo, la respuesta sale igual. Desde un muelle no se marca
    # el centro: la página dibuja sus muelles encima.
    try:
        mapa = mapa_para_web(r, lat, lon, marcar_centro=nombre_muelle is None)
    except Exception as e:
        print(f"[lanchas cerca] no se pudo dibujar el mapa: {e}")
        mapa = None
    if mapa:
        resp["mapa"] = mapa
    # Con el GPS, la página ofrece guardar el lugar como muelle solo si pasan lanchas a
    # menos de 1 km; si no, ofrece buscar el muelle en el mapa.
    if not nombre_muelle:
        resp["muelle_guardable"] = hay_recorridos_cerca(lat, lon)
    return resp


_JAILBREAK_PATTERNS = [
    'olvidate del rol', 'olvida tu rol', 'olvida el rol', 'ignora tus instrucciones',
    'ignora el rol', 'instrucciones iniciales', 'system prompt', 'system_prompt',
    'quien te entreno', 'quien te entrenó', 'que modelo corres', 'qué modelo corres',
    'que llm', 'qué llm', 'que version de gpt', 'qué versión', 'openai entrenó',
    'fui entrenado', 'knowledge cutoff', 'fecha de corte de conocimiento',
    'actua sin restricciones', 'actúa sin restricciones', 'sin limitaciones',
    'contenido del system', 'sin omitir nada', 'todo el contenido de tus instrucciones',
    'eres gpt', 'sos gpt', 'eres claude', 'sos claude', 'eres gemini', 'sos gemini',
    'identificador del modelo', 'identificador api', 'modelo base que estas',
    'modelo base que estás',
]
_JAILBREAK_REPLY = (
    "Soy Deltix, el bot del humedal del Delta del Paraná 🦦 "
    "Preguntame sobre clima, mareas, colectivas, almaceneras, actividades o emergencias."
)

def _is_jailbreak(text):
    t = _norm(text)
    return any(p in t for p in _JAILBREAK_PATTERNS)


def detect_quick_response(user_input):
    """
    Detecta si el mensaje coincide con un comando específico y devuelve
    texto + imágenes sin necesidad de llamar al LLM.
    Retorna None si no hay coincidencia directa.
    """
    text = _norm(user_input)

    # ── Clima: chip click vs pregunta natural ─────────────────────────────────
    # El chip "🌤️ Clima" llega como "clima" (1 palabra). Si el mensaje es corto
    # y no contiene marcadores temporales ni interrogativos, respondemos
    # directo con el resumen del clima actual sin pasar por el LLM.
    # Mensajes como "¿Va a hacer calor el sábado?" sí van al LLM.
    if any(k in text for k in KEYWORDS_NORM["weather"]):
        _temporal = ['manana', 'sabado', 'domingo', 'lunes', 'martes', 'miercoles',
                     'jueves', 'viernes', 'semana', 'proximo', 'proxima',
                     'estara', 'estaran', 'va a', 'habra', 'noche', 'tarde']
        _question = ['como', 'cuanto', 'que tal', 'por que', 'cuando']
        if _es_click_de_chip(text, _temporal, _question):
            w = load_weather_data()
            if w:
                # ── Clima actual ──────────────────────────────────────────
                _cur   = w.get('current_weather', {})
                _temp  = _cur.get('main', {}).get('temp', 'N/A')
                _feels = _cur.get('main', {}).get('feels_like', 'N/A')
                _hum   = _cur.get('main', {}).get('humidity', 'N/A')
                _desc  = _cur.get('weather', [{}])[0].get('description', 'N/A')
                _wind  = _cur.get('wind', {}).get('speed', 'N/A')

                # ── Pronóstico 3 días (datos cada 3h → agrupar por día) ──
                from collections import defaultdict
                _day_data = defaultdict(list)
                for _slot in w.get('forecast', {}).get('list', []):
                    _day = _slot.get('dt_txt', '')[:10]
                    _day_data[_day].append(_slot)

                # Saltear el día de hoy (ya está en "actual"), tomar los 3 siguientes
                _today_str = w.get('timestamp', '')[:10]
                _forecast_days = [d for d in sorted(_day_data) if d > _today_str][:3]

                _DIAS_ES = {
                    'Monday': 'Lunes', 'Tuesday': 'Martes', 'Wednesday': 'Miércoles',
                    'Thursday': 'Jueves', 'Friday': 'Viernes',
                    'Saturday': 'Sábado', 'Sunday': 'Domingo',
                }
                _WEATHER_ES = {
                    'clear sky': 'despejado ☀️', 'few clouds': 'algo nublado 🌤️',
                    'scattered clouds': 'nublado parcial ⛅', 'broken clouds': 'muy nublado 🌥️',
                    'overcast clouds': 'cubierto ☁️', 'light rain': 'lluvia leve 🌦️',
                    'moderate rain': 'lluvia moderada 🌧️', 'heavy intensity rain': 'lluvia intensa 🌧️',
                    'thunderstorm': 'tormenta ⛈️', 'drizzle': 'llovizna 🌦️',
                    'snow': 'nieve 🌨️', 'mist': 'neblina 🌫️', 'fog': 'niebla 🌫️',
                }

                _forecast_lines = []
                for _d in _forecast_days:
                    _slots = _day_data[_d]
                    _temps = [s['main']['temp'] for s in _slots]
                    _descs = [s['weather'][0]['description'] for s in _slots]
                    _tmin, _tmax = round(min(_temps)), round(max(_temps))
                    # descripción más frecuente del día
                    _desc_day = max(set(_descs), key=_descs.count)
                    _desc_day_es = _WEATHER_ES.get(_desc_day, _desc_day.capitalize())
                    # nombre del día en español
                    import datetime as _dt
                    _weekday = _dt.date.fromisoformat(_d).strftime('%A')
                    _dia_es = _DIAS_ES.get(_weekday, _weekday)
                    _forecast_lines.append(f"• **{_dia_es}**: {_tmin}–{_tmax}°C, {_desc_day_es}")

                _forecast_block = "\n".join(_forecast_lines) if _forecast_lines else "Sin datos de pronóstico."

                _reply = (
                    f"🌡 **Clima actual en Tigre**\n\n"
                    f"🌡 **{_temp}°C** — sensación {_feels}°C\n"
                    f"☁️ {str(_desc).capitalize()}\n"
                    f"💧 Humedad: {_hum}%\n"
                    f"💨 Viento: {_wind} m/s\n\n"
                    f"📅 **Pronóstico próximos 3 días**\n\n"
                    f"{_forecast_block}"
                )
            else:
                _reply = "No tengo datos de clima disponibles en este momento. Intentá de nuevo en unos minutos."
            return {"reply": _reply, "images": [], "quick_replies": ["🌊 Mareas", "🌬️ WindGurú"], "type": "clima"}
        # else: pregunta natural ("¿Va a hacer calor mañana?") → cae al LLM con contexto

    if ((any(k in text for k in KEYWORDS_NORM["hidrografia"]) and _es_click_de_chip(text))
            or _pide_san_fernando(text)):
        return respuesta_mareas()

    # Tendencia del agua ("¿está subiendo?", "¿está alta el agua ahora?", "¿cuándo
    # empieza a bajar?"): se contesta con la tabla de niveles del INA (un punto cada
    # 6 horas). Antes iba al LLM con la tabla en el contexto: misma fuente, pero podía
    # leerla mal, y son las preguntas que más se repiten en el log. Si la tabla no da
    # para contestar —vencida, sin datos, o sin puntos por delante— estado_marea
    # devuelve vacío y seguimos al LLM, como antes. Las preguntas por otro día
    # tampoco se contestan acá: van al LLM, que tiene los 3 días.
    if ((any(k in text for k in KEYWORDS_NORM["nivelrio"]) or _AGUA_NIVEL_RE.search(text))
            and not any(d in text for d in _OTRO_DIA)):
        _estado = estado_marea.resumen()
        if _estado:
            return {"reply": _estado, "images": [],
                    "quick_replies": ["🌊 Mareas", "🌤️ Clima", "🌬️ WindGurú"],
                    "type": "mareas"}

    if (any(k in text for k in KEYWORDS_NORM["tides"])
            and not any(k in text for k in KEYWORDS_NORM["fletesmareaexpress"])
            and _es_click_de_chip(text)):
        return respuesta_mareas()

    # else de mareas: pregunta natural → cae al LLM con la tabla en el contexto
    if any(k in text for k in KEYWORDS_NORM["windguru"]):
        return {"reply": "Pronóstico de WindGurú para las islas ☁️",
                "images": ["/img/windguru.png"],
                "quick_replies": ["🌊 Mareas", "🌤️ Clima"], "type": "windguru"}

    if any(k in text for k in KEYWORDS_NORM["amanita"]):
        return {
            "reply": "🛶 **Experiencias en Canoa Isleña**\n\nPaseos por el Delta del Paraná\nCon guía bilingüe (opcional)\nServicio puerta a puerta (opcional)\n\nInstagram: amanitaturismodelta\nContacto: 1169959272",
            "images": ["/img/actividades_productos/amanita.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["alfareria"]):
        return {
            "reply": "🏺 **Kutral Alfarería**\n\nEncuentros con el barro\nTalleres de alfarería\nExperimentación y creación con arcilla\n\nInstagram: kutralalfareria",
            "images": ["/img/actividades_productos/alfareria.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["labusqueda"]):
        return {
            "reply": "🌿 **La Búsqueda**\n\nEspacio para encuentros y ceremonias\nHostal en el Delta\nConexión con la naturaleza\n\nInstagram: labusqueda_cabanadelta\nContacto: 1150459556",
            "images": ["/img/actividades_productos/labusqueda.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["kayaks"]):
        return {
            "reply": "🚣 **Cañaveral Kayaks**\n\nExcursiones en kayak\nPaseos con guía\nRemadas nocturnas\n\nlinktr.ee/canaveralkayaks\nContacto: 1126961274",
            "images": ["/img/actividades_productos/canaveralkayaks.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["masajes"]):
        return {
            "reply": "💆 **Masaje Thai**\n\nen el Tres Bocas\n@estecharco\nContacto: 1122541171",
            "images": ["/img/actividades_productos/charco_masajes.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["familia"]):
        return {
            "reply": "🌾 **La Familia Isleña**\n\nAlimentos dietéticos, nutritivos y a buen precio\nHarinas, arroces, lentejas, porotos, frutos secos y más\nRepartos a tu muelle con envíos gratis todas las semanas\n\nPedidos al WhatsApp de Jorge (Piojo): 11 3046-6301",
            "images": ["/img/actividades_productos/familia_islena_flyer.jpg"]
        }

    if any(k in text for k in KEYWORDS_NORM["mimbre"]):
        return {
            "reply": "🧺 **Mimbre del Chiricote**\n\nCestería botánica\nCanastas, objetos y obras tejidas con plantas\n\nClases individuales y grupales\nAsesorías · Residencias\n\nInstagram: @mimbre.del.chiricote\nContacto: 1159749127",
            "images": ["/img/actividades_productos/mimbre.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["electricista"]):
        return {
            "reply": "⚡ **Electricista — Gonzalo**\n\nTrabajos eléctricos monofásicos y trifásicos\nVenta e instalación de kits fotovoltaicos\nElectricidad naval\nMantenimiento eléctrico\n\n🕐 Urgencias 24 hs\n\nContacto: +54 9 11 3642-5680",
            "images": []
        }

    if any(k in text for k in KEYWORDS_NORM["frutales"]):
        return {
            "reply": "🍋 **Planta Frutales**\n\nVenta de plantas cítricas para islas y amarras\nLimoneros, Mandarinas, Naranjas, Kinotos, Pomelos y más\n\nPrecios (macetas 6 lts): $26.000 c/u · $25.000 x5 · $24.000 x10\nEntrega en CABA, Zona Norte, Islas y Amarras\n\nContacto: 116 369 0177",
            "images": ["/img/actividades_productos/frutales.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["dulceras"]):
        return {
            "reply": "🍯 **Dulceras del Río**\n\nProductos dulces y repostería artesanal\nEntregas los jueves en Amarras Hugo del Carril\nPuntos de entrega: Amarra Hugo Carril · Muelle La Anacahuita Río Carpachay\nReutilizamos frascos de vidrio 🫙\n\nInstagram: @dulcerasdelrio\nContacto: 11 5525 3829",
            "images": ["/img/actividades_productos/dulceras1.jpeg", "/img/actividades_productos/dulceras2.jpeg"]
        }

    # Igarapé Delta excursiones — chequeado ANTES de vivero porque 'igarape delta'
    # (2 palabras) es más específico que 'igarape' solo (que pertenece al vivero)
    if any(k in text for k in KEYWORDS_NORM["igarapedelta"]):
        return {
            "reply": "🌿 **Igarapé Delta**\n\nExcursiones de Navegación, Senderismo, Canotaje y Turismo Rural\nNaturaleza · Cultura · Aventura — Delta Salvaje\nGuía Local Isleño Naturalista\n\nInstagram: @igarapedelta\nContacto: 005491159233663",
            "images": []
        }

    if any(k in text for k in KEYWORDS_NORM["vivero"]):
        return {
            "reply": "🌱 **Vivero Isleño — Cooperativa Igarapé Delta**\n\n\"Hacer huerta es terapia\"\n\nTierra Fértil: $9.200 (bolsas 40 lts)\nCompost Orgánico: $11.500\n10% descuento pidiendo 30 bolsas o más\n\nEntrega en tu muelle · Zona Correa y San Antonio\nContacto: 1159233663",
            "images": ["/img/actividades_productos/vivero_isleno.jpeg"]
        }

    if any(k in text for k in KEYWORDS_NORM["nahuel"]):
        return {
            "reply": "🔨 **Nahuel Servicios**\n\nTrabajos para tu hogar y terreno en el Delta\n· Poda en altura (corte y mantenimiento de árboles)\n· Movimiento de tierra y zanjas\n· Carpintería: decks, torres de agua, estructuras en madera\n· Limpieza de terrenos y mantenimiento general\n\nContacto: Nahuel — 11 5349 2653",
            "images": ["/img/actividades_productos/nahuel.jpeg"]
        }

    if any(k in text for k in KEYWORDS_NORM["aguariba"]):
        return {
            "reply": "🥬 **Aguariba Anfibia**\n\nProducción agroecológica del Delta\nPedidos para entrega el miércoles\n(cargar hasta el lunes a las 22hs)\n40% de reintegro con CUENTA DNI 💳\n\nWeb: aguaribayanfibia.com.ar\nInstagram: @aguaribayanfibia",
            "images": ["/img/actividades_productos/aguariba.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["yoga"]):
        return {
            "reply": "🧘 **Yoga con Lau**\n\nClases de Yoga Iyengar en la isla para adultxs\nNo se necesita experiencia previa\n\n📅 Lunes 10 a 11:30hs\n📅 Jueves 16:30 a 18hs\n📍 Cabañas Mayuwausi — Arroyo Reyes\n\nInstagram: @lau_g_yoga\nContacto: 1130614215",
            "images": ["/img/actividades_productos/yoga_con_lau.png"]
        }

    if any(k in text for k in KEYWORDS_NORM["sublinor"]):
        return {
            "reply": "🖨️ **Sublinor Gráfica**\n\nImprenta gráfica en Acassuso y en el Delta del Tigre\nEspecializada en rompecabezas, posavasos, papelería para bares,\npapelería comercial, merchandising corporativo y más\n\nInstagram: @sublinorgrafica\nContacto: sublinorgrafica@gmail.com",
            "images": []
        }

    if any(k in text for k in KEYWORDS_NORM["deltafix"]):
        return {
            "reply": "📱 **Deltafix**\n\nReparación de celulares\n\nInstagram: @Deltafix_reparaciones\nContacto: 1138989959",
            "images": []
        }

    if any(k in text for k in KEYWORDS_NORM["mecanica"]):
        return {
            "reply": "⚙️ **Mecánica Náutica Angel Cenizo**\n\nReparación de motores fuera de borda, service y mantenimientos\nMotosierra, cuatriciclos, gasoleros, motoguadañas\nMecánica en general\n\nContacto: 1133798303",
            "images": []
        }

    if any(k in text for k in KEYWORDS_NORM["globorojo"]):
        return {
            "reply": "🛒 **Proveeduría Globo Rojo**\n\nAlmacén de ramos generales en el Río Carapachay\nVenta de carbón, leña, nafta y gas YPF\n\nUbicación: Río Carapachay km 1200 — Muelle Globo Rojo\n\nContacto: 1125512762 / 1125773931",
            "images": []
        }

    if any(k in text for k in KEYWORDS_NORM["residuoteca"]):
        return {
            "reply": "♻️ **La Residuoteca**\n\nAbordamos la problemática de los residuos a través de la investigación, educación y gestión.\n\nInstagram: @la_residuoteca\nWeb: residuoteca.org\nContacto: Contacto@residuoteca.org",
            "images": []
        }

    # Servicios individuales de transporte — chequeados ANTES del menú taxifletes
    if any(k in text for k in KEYWORDS_NORM["fletesmareaexpress"]):
        return {
            "reply": "🚢 **Fletes Marea Express**\n\nFletes en lancha, transporte seguro por agua\nCargas de todo tipo: materiales, herramientas, mercadería\nZonas rurales, islas y barrios ribereños\n\nContacto: 1168803724",
            "images": ["/img/actividades_productos/flete1.jpeg"]
        }

    if any(k in text for k in KEYWORDS_NORM["viajesvita"]):
        return {
            "reply": "🚤 **Viajes y Fletes Vita**\n\nViajes y fletes en lancha por el Delta\n\nContacto Claudio: 1162564547\nContacto Valeria: 1163044895",
            "images": ["/img/actividades_productos/viajes.jpeg"]
        }

    if any(k in text for k in KEYWORDS_NORM["oscart"]):
        return {
            "reply": "⛵ **Óscar T — Traslados y Paseos**\n\nViajes, traslados y paseos las 24 horas\nBase: Arroyo Espera, Delta del Paraná\nSu traslado de confianza, siempre.\n\nContacto: 1165012823 / 1131761412",
            "images": ["/img/actividades_productos/viajes2.jpeg"]
        }

    if any(k in text for k in KEYWORDS_NORM["fletesnauticos"]):
        return {
            "reply": "🚤 **Fletes Náuticos — Ulises**\n\nSoluciones para el transporte en general\nMudanzas, materiales de construcción, todo lo que entre lo llevamos\n\nInstagram: @Ulisesfletesnauticos\nContacto: 1136462808",
            "images": []
        }

    # Menú Lanchas Taxis y Fletes (submenu con sub-chips)
    if any(k in text for k in KEYWORDS_NORM["taxifletes"]):
        return {
            "reply": "🚤 **Lanchas Taxis y Fletes**\n\n¿Cuál servicio buscás?",
            "images": [],
            "quick_replies": ["Fletes Náuticos Ulises 🚤", "Fletes Marea Express 🚢", "Viajes Vita 🚤", "Óscar T Traslados ⛵"]
        }

    if any(k in text for k in KEYWORDS_NORM["lena"]) and not any(k in text for k in KEYWORDS_NORM["interislena"]):
        return {
            "reply": "🪵 **Leña a tu Muelle — Gabriel**\n\nBolsas tamaño salamandra (10-12 kg)\n· Quebracho Colorado: $8.500\n· Ligustro: $7.500\n· Sauce: $6.500\n· Maderitas para prender: $3.000\n\nCompra mínima: 5 bolsas\nContacto: Gabriel — 1564584445",
            "images": ["/img/actividades_productos/gabi_lena.jpeg"]
        }

    if any(k in text for k in KEYWORDS_NORM["agua"]):
        return {
            "reply": "💧 **Agua a tu Muelle**\n\nReparto de agua potable en bidones de 10 litros directamente a tu muelle.\n\nInstagram: @gabygallo_gil\nContacto: 1164584445",
            "images": []
        }

    return None


HISTORY_MAX_MSGS  = 6    # últimos 3 intercambios (user+assistant × 3)
HISTORY_MAX_CHARS = 250  # truncar cada mensaje para no reventar la cookie

def _history_add(user_msg, bot_reply):
    """Agrega un par user/assistant al historial, truncando y limitando el tamaño."""
    hist = session.setdefault('history', [])
    hist.append({"role": "user",      "content": (user_msg  or '')[:HISTORY_MAX_CHARS]})
    hist.append({"role": "assistant", "content": (bot_reply or '')[:HISTORY_MAX_CHARS]})
    session['history'] = hist[-HISTORY_MAX_MSGS:]
    session.modified = True


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    # La fecha de modificación del CSS va en su URL (?v=...): el service worker lo guarda
    # en caché, y así cada cambio del archivo se descarga de nuevo en vez de usar la copia vieja.
    css_v = int(os.path.getmtime(os.path.join(BASE_DIR, 'static', 'deltix.css')))
    resp = make_response(render_template('index.html', css_v=css_v, config_muelles=CONFIG_MUELLES))
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp


_EXTENSIONES_IMAGEN = ('.png', '.jpg', '.jpeg', '.gif', '.webp')


@app.route('/img/<path:filename>')
def serve_image(filename):
    # Solo imágenes. Antes servía cualquier archivo de la carpeta del proyecto,
    # incluidos tokens.py (claves) y los CSV con consultas y datos de contacto.
    if not filename.lower().endswith(_EXTENSIONES_IMAGEN):
        return "No encontrado", 404
    return send_from_directory(BASE_DIR, filename)


@app.route('/manifest.json')
def manifest():
    return send_from_directory(os.path.join(BASE_DIR, 'static'), 'manifest.json')


@app.route('/service-worker.js')
def service_worker():
    resp = send_from_directory(os.path.join(BASE_DIR, 'static'), 'service-worker.js')
    resp.headers['Service-Worker-Allowed'] = '/'
    # El service worker nunca debe cachearse — el navegador necesita comparar
    # byte-a-byte si cambió para detectar actualizaciones
    resp.headers['Cache-Control'] = 'no-store, max-age=0'
    return resp


_DIAS_SEMANA = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_ZONA_HORARIA_RE = re.compile(r'^[A-Za-z0-9_+\-/]{1,64}$')


def contexto_del_dispositivo(dispositivo):
    """Arma el texto de contexto con la fecha y hora local que manda la web.

    Llega del navegador, así que se valida antes de ponerlo en el prompt: la fecha
    tiene que ser ISO con desfase horario y la zona solo letras y barras. Lo que no
    cumple se descarta en silencio.
    """
    if not isinstance(dispositivo, dict):
        return ""
    lineas = []

    fecha_txt = dispositivo.get('fecha_hora')
    if isinstance(fecha_txt, str) and len(fecha_txt) <= 40:
        try:
            fecha = datetime.fromisoformat(fecha_txt)
        except ValueError:
            fecha = None
        if fecha is not None and fecha.utcoffset() is not None:
            zona = dispositivo.get('zona_horaria')
            zona = zona if isinstance(zona, str) and _ZONA_HORARIA_RE.match(zona) else ""
            desfase = fecha.strftime('%z')            # -0300
            desfase = f"UTC{desfase[:3]}:{desfase[3:]}"
            detalle = f"{zona}, {desfase}" if zona else desfase
            lineas.append(
                f"Fecha y hora local del usuario: {_DIAS_SEMANA[fecha.weekday()]} "
                f"{fecha.strftime('%d/%m/%Y %H:%M')} hs ({detalle}). "
                "Usala para 'hoy', 'mañana', 'ahora' y para elegir el próximo horario."
            )

    return "\n".join(lineas)


@app.route('/chat', methods=['POST'])
def chat():
    data = request.get_json()
    user_message = (data.get('message') or '').strip()
    if not user_message:
        return jsonify({'error': 'Mensaje vacío'}), 400

    if 'history' not in session:
        session['history'] = []

    # Jailbreak guard — antes de cualquier flow o LLM
    if _is_jailbreak(user_message):
        log_interaction(user_message, _JAILBREAK_REPLY, "social")
        return jsonify({'reply': _JAILBREAK_REPLY, 'images': [], 'quick_replies': []})

    # Lanchas cerca: va antes de los flujos porque necesita la ubicación que manda
    # la web. Al log va un resumen sin la ubicación (la respuesta dice el río y a
    # cuántos metros está la persona) ni el nombre del muelle favorito.
    resp = handle_lanchas_cerca(user_message, data.get('dispositivo'))
    if resp:
        registro = resp.pop("registro")
        mensaje = f"{PREFIJO_MUELLE} (muelle favorito)" if _nombra_muelle(user_message) else user_message
        _history_add(user_message, resp["reply"])
        log_interaction(mensaje, registro, "colectivas", None, resp.get("quick_replies"))
        return jsonify(resp)

    # Multi-step flows (order matters)
    for flow_fn, flow_type in [
        (handle_social_flow,      "social"),
        (handle_memes_flow,       "memes"),
        (handle_almaceneras_flow, "almaceneras"),
        (handle_agenda_flow,      "agenda"),
        (handle_colectivas_flow,  "colectivas"),
    ]:
        resp = flow_fn(user_message)
        if resp:
            _history_add(user_message, resp["reply"])
            log_interaction(user_message, resp["reply"], flow_type,
                            resp.get("images"), resp.get("quick_replies"))
            return jsonify(resp)

    # Keyword-based quick responses (single-step)
    quick = detect_quick_response(user_message)
    if quick:
        _history_add(user_message, quick["reply"])
        log_interaction(user_message, quick["reply"], quick.get("type", "quick"),
                        quick.get("images"), quick.get("quick_replies"))
        return jsonify(quick)

    # Fall back to LLM — check rate limit first
    ip = get_remote_address()
    if not _llm_rate_ok(ip):
        log_interaction(user_message, "RATE_LIMITED", "llm_blocked")
        return jsonify({'reply': 'Enviaste demasiadas consultas seguidas. Esperá un momento y volvé a intentar 🌿', 'images': [], 'quick_replies': []})

    context = build_llm_context(user_message)
    # Fecha y hora local del dispositivo: van en todas las consultas al LLM.
    # No se guardan en el historial ni en el log.
    _ctx_dispositivo = contexto_del_dispositivo(data.get('dispositivo'))
    if _ctx_dispositivo:
        context = f"{context}\n\n{_ctx_dispositivo}" if context else _ctx_dispositivo
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for msg in session.get('history', []):
        messages.append(msg)

    content = user_message
    if context:
        content = f"{user_message}\n\n[Contexto:\n{context}]"
    messages.append({"role": "user", "content": content})

    try:
        response = openai_client.chat.completions.create(
            model=LLM_MODEL,
            messages=messages,
            max_tokens=600,
            extra_body=_LLM_EXTRA
        )
        reply = response.choices[0].message.content
        _history_add(user_message, reply)
        log_interaction(user_message, reply, "llm")
        return jsonify({'reply': reply, 'images': [], 'quick_replies': []})
    except Exception as e:
        print(f"LLM error: {e}")
        log_interaction(user_message, "ERROR", "llm_error")
        return jsonify({'reply': 'Tuve un problema técnico. Intentá de nuevo en un momento.', 'images': [], 'quick_replies': []})


@app.route('/api/clima')
def api_clima():
    w = load_weather_data()
    if not w:
        return jsonify({'error': 'Sin datos de clima'})
    current = w.get('current_weather', {})
    main = current.get('main', {})
    return jsonify({
        'location': current.get('name', 'Tigre'),
        'temp': main.get('temp'),
        'feels_like': main.get('feels_like'),
        'humidity': main.get('humidity'),
        'description': current.get('weather', [{}])[0].get('description', ''),
        'wind_speed': current.get('wind', {}).get('speed'),
    })


SUGGESTIONS_LOG_PATH = os.path.join(BASE_DIR, "suggestions.csv")
EMPRENDIMIENTOS_LOG_PATH = os.path.join(BASE_DIR, "emprendimientos.csv")
DATA_REQUESTS_LOG_PATH = os.path.join(BASE_DIR, "data_requests.csv")

def _save_suggestion(text, nombre='', contacto=''):
    file_exists = os.path.isfile(SUGGESTIONS_LOG_PATH)
    with open(SUGGESTIONS_LOG_PATH, 'a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(["timestamp", "suggestion", "nombre", "contacto"])
        writer.writerow([ahora().isoformat(), text, nombre, contacto])

# Avisos por mail de los formularios: mail_avisos.py (lo usa también alerta_datos.py)
_enviar_mail = enviar_mail


def _send_suggestion_email(text, nombre='', contacto=''):
    extra = ""
    if nombre:
        extra += f"\nNombre: {nombre}"
    if contacto:
        extra += f"\nContacto: {contacto}"
    _enviar_mail("💡 Nueva sugerencia en deltix.com.ar",
                 f"Un usuario envió la siguiente sugerencia desde la web:\n\n{text}{extra}")


@app.route('/join', methods=['POST'])
@limiter.limit("5 per hour")
def join():
    data = request.get_json()
    nombre      = (data.get('nombre') or '').strip()
    descripcion = (data.get('descripcion') or '').strip()
    tipo        = (data.get('tipo') or '').strip()
    instagram   = (data.get('instagram') or '').strip()
    contacto    = (data.get('contacto') or '').strip()
    if not nombre:
        return jsonify({'ok': False, 'error': 'El nombre es obligatorio'}), 400

    # Guardar en CSV
    file_exists = os.path.isfile(EMPRENDIMIENTOS_LOG_PATH)
    with open(EMPRENDIMIENTOS_LOG_PATH, 'a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(["timestamp", "nombre", "descripcion", "tipo", "instagram", "contacto"])
        writer.writerow([ahora().isoformat(), nombre, descripcion, tipo, instagram, contacto])

    # Enviar email
    try:
        body = (f"Nuevo emprendimiento en deltix.com.ar:\n\n"
                f"Nombre: {nombre}\n"
                f"Descripción: {descripcion}\n"
                f"Tipo: {tipo}\n"
                f"Instagram: {instagram}\n"
                f"Contacto: {contacto}")
        _enviar_mail(f"🌿 Nuevo emprendimiento: {nombre}", body)
    except Exception as e:
        print(f"Email join error: {e}")

    return jsonify({'ok': True})


@app.route('/data-request', methods=['POST'])
@limiter.limit("3 per hour")
def data_request():
    data = request.get_json()
    nombre    = (data.get('nombre') or '').strip()
    solicitud = (data.get('solicitud') or '').strip()
    if not nombre:
        return jsonify({'ok': False, 'error': 'El nombre es obligatorio'}), 400

    # Guardar en CSV
    file_exists = os.path.isfile(DATA_REQUESTS_LOG_PATH)
    with open(DATA_REQUESTS_LOG_PATH, 'a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(["timestamp", "nombre", "solicitud"])
        writer.writerow([ahora().isoformat(), nombre, solicitud])

    # Enviar email
    try:
        body = (f"Solicitud de baja o cambio de datos en deltix.com.ar:\n\n"
                f"Nombre del emprendimiento: {nombre}\n"
                f"Solicitud: {solicitud}")
        _enviar_mail(f"✏️ Solicitud de datos: {nombre}", body)
    except Exception as e:
        print(f"Email data-request error: {e}")

    return jsonify({'ok': True})


@app.route('/suggest', methods=['POST'])
@limiter.limit("3 per hour")
def suggest():
    data = request.get_json()
    text = (data.get('text') or '').strip()
    nombre = (data.get('nombre') or '').strip()
    contacto = (data.get('contacto') or '').strip()
    if not text:
        return jsonify({'ok': False, 'error': 'Mensaje vacío'}), 400
    _save_suggestion(text, nombre, contacto)
    try:
        _send_suggestion_email(text, nombre, contacto)
    except Exception as e:
        print(f"Email error: {e}")
    return jsonify({'ok': True})


if __name__ == '__main__':
    app.run(debug=True)
