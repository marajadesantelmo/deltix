from telegram.ext import ApplicationBuilder,  CommandHandler, ConversationHandler, filters, MessageHandler
import pandas as pd
import nest_asyncio
import os
import re
import difflib
import unicodedata
import csv
import asyncio
import random
from datetime import datetime
from hora_local import ahora
import estado_marea
from tokens import telegram_token
from deltix_funciones import *
from llm_connector import get_llm_response, create_conversation, get_db_connection, LLM_MENSAJE_ERROR
import mysql.connector
from mysql.connector import Error

# Initialize a dictionary to store project IDs for each user
user_projects = {}

if os.path.exists('/home/facundol/deltix/'):
    base_path = '/home/facundol/deltix/'
else:
        base_path = ''
user_experience_path = base_path + 'user_experience.csv'

# ── Telegram interaction logging ──────────────────────────────────────────────
TG_LOG_PATH = base_path + 'tg_interactions.csv'
TG_LOG_HEADERS = ["timestamp", "user_id", "user_message", "response_type", "bot_reply"]

# Maps each handler function name → response_type label (mirrors web_app.py types)
HANDLER_RESPONSE_TYPES = {
    "start":            "social",
    "menu":             "social",
    "cancel":           "social",
    "de_nada":          "social",
    "colaborar":        "social",
    "suscribirme":      "social",
    "desuscribirme":    "social",
    "mensaje_trigger":  "social",
    "mensajear":        "social",
    "informacion":      "social",
    "mareas":           "mareas",
    "windguru":         "windguru",
    "hidrografia":      "hidrografia",
    "memes":            "memes",
    "colectivas":       "colectivas",
    "tarifas_colectivas": "colectivas",
    "Jilguero":        "colectivas",
    "Interislena":      "colectivas",
    "LineasDelta":      "colectivas",
    "almaceneras":      "almaceneras",
    "almacenera_selected": "almaceneras",
    "charlar":          "llm",
    "llm_fallback":     "llm",
    "nivel_agua":       "llm",
    "colectiva_directa": "colectivas",
    "lanchas_cerca":           "colectivas",
    "lanchas_radio":           "colectivas",
    "lanchas_mapa":            "colectivas",
    "lanchas_pedir_ubicacion": "colectivas",
    "lanchas_sentido":         "colectivas",
    "lanchas_muelle":              "colectivas",
    "mis_muelles":                 "colectivas",
    "guardar_muelle_pedir_nombre": "colectivas",
    "guardar_muelle_nombre":       "colectivas",
    "borrar_muelle":               "colectivas",
    "buscar_muelle_en_mapa":       "colectivas",
    "agenda_rio":       "agenda",
    "amanita":          "agenda",
    "alfareria":        "agenda",
    "labusqueda":       "agenda",
    "canaveralkayaks":  "agenda",
    "charco_masajes":   "agenda",
    "familia_islena":        "agenda",
    "mimbre_del_chiricote":  "agenda",
    # Handlers de los flujos conversacionales: sin estos, sus mensajes se
    # registraban como "other" y el dashboard ocultaba el uso real (18% de Telegram).
    "answer_colectivas":     "colectivas",
    "answer_jilguero":       "colectivas",
    "answer_interislena":    "colectivas",
    "direction":             "colectivas",
    "schedule":              "colectivas",
    "answer_meme":           "memes",
    "answer_meme2":          "memes",
    "answer_meme_fallback":  "memes",
    "answer_agenda":         "agenda",
    "answer_colaborar":      "social",
    "answer_suscribirme":    "social",
    "answer_desuscribir":    "social",
    "mareas_suscribir":      "social",
    "windguru_suscribir":    "social",
    "hidrografia_suscribir": "social",
    "charlar_windguru":      "social",
    "answer_charlar":        "llm",
}

def log_tg_interaction(user_id, user_message, response_type, bot_reply=""):
    """Append one row to tg_interactions.csv (non-fatal on error)."""
    try:
        file_exists = os.path.isfile(TG_LOG_PATH)
        with open(TG_LOG_PATH, 'a', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(TG_LOG_HEADERS)
            writer.writerow([
                ahora().isoformat(),
                str(user_id),
                (user_message or '')[:300],
                response_type,
                (bot_reply or '')[:300],
            ])
    except Exception as e:
        print(f"TG log error: {e}")

def store_chat_message(phone_number, role, content):
    """Store a chat message in MySQL."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # get conversation ID from the database by phone number
        cursor.execute("SELECT id FROM conversations WHERE name = %s", (phone_number,))
        conversation_id = cursor.fetchone()
        
        if conversation_id is None:
            print(f"No conversation found for phone: {phone_number}. Creating a new one.")
            conversation_id = create_conversation(phone_number)
            # Get the conversation ID in the correct format
            if not isinstance(conversation_id, (tuple, list)):
                conversation_id = (conversation_id,)

        conn = get_db_connection()
        cursor = conn.cursor()    
        cursor.execute(
            "INSERT INTO chat_history (conversation_id, role, content) VALUES (%s, %s, %s)",
            (conversation_id[0], role, content)
        )
        conn.commit()
        
        # Verify insertion
        message_id = cursor.lastrowid
        print(f"Message stored with ID: {message_id}")
        
        cursor.close()
        return True
    except Error as err:
        print(f"Error storing chat message: {err}")
        if 'conn' in locals() and conn:
            conn.rollback()
        return False

try:
    user_experience = pd.read_csv(user_experience_path)
except pd.errors.ParserError:
    # If there's a parser error, try with more robust error handling
    print("Warning: Issues detected in the CSV file. Attempting to load with error handling...")
    # Use on_bad_lines='skip' for newer pandas versions or error_bad_lines=False for older versions
    try:
        # Try with newer pandas syntax
        user_experience = pd.read_csv(user_experience_path, on_bad_lines='skip')
    except TypeError:
        # Fall back to older pandas syntax if needed
        user_experience = pd.read_csv(user_experience_path, error_bad_lines=False)
    
    # Save a clean version of the file to prevent future errors
    print("Saving a cleaned version of the user experience data...")
    user_experience.to_csv(user_experience_path, index=False)
    print("File cleaned and saved successfully.")

# Create helper function to track bot responses
async def track_bot_response(user_id, message_text):
    """Store bot response in chat history"""
    try:
        store_chat_message(user_id, "assistant", message_text)
    except Exception as e:
        print(f"Failed to store bot message: {e}")

# Create a function to track the reply
async def tracked_reply(update, text, *args, **kwargs):
    """Helper function to send a reply and track it in history"""
    # First send the reply
    await update.message.reply_text(text, *args, **kwargs)
    
    # Then store it in chat history
    try:
        await track_bot_response(update.effective_user.id, text)
    except Exception as e:
        print(f"Failed to track bot response: {e}")

async def tracked_send(context, chat_id, text, *args, **kwargs):
    """context.bot.send_message que ademas guarda el texto en chat_history."""
    msg = await context.bot.send_message(chat_id, text, *args, **kwargs)
    try:
        await track_bot_response(chat_id, text)
    except Exception as e:
        print(f"Failed to track bot response: {e}")
    return msg


async def tracked_photo(context, chat_id, photo, *args, **kwargs):
    """context.bot.send_photo que deja constancia en chat_history ("[imagen] <caption>")."""
    msg = await context.bot.send_photo(chat_id, photo, *args, **kwargs)
    try:
        caption = kwargs.get('caption') or ''
        await track_bot_response(chat_id, ("[imagen] " + caption).strip())
    except Exception as e:
        print(f"Failed to track bot response: {e}")
    return msg


# Update the llm_fallback handler to use tracked_reply
COMANDOS_MSG = (
    "Ese comando no existe 🦦 Estos son los comandos disponibles:\n\n"
    "/mareas — pronóstico de mareas del INA: gráfico y niveles del agua\n"
    "/windguru — pronóstico de viento\n"
    "/colectivas — horarios y tarifas de lanchas colectivas, y a qué hora pasan por tu muelle\n"
    "/almaceneras — lanchas almacén\n"
    "/agenda — agenda del río\n"
    "/suscribirme — recibir envíos automáticos diarios\n"
    "/desuscribirme — dejar de recibirlos\n"
    "/memes — memes del humedal"
)


def _comandos_validos():
    """Nombre de comando (sin acentos) -> función que lo atiende."""
    return {
        "start": start, "menu": menu, "cancel": cancel, "charlar": charlar,
        "mareas": mareas, "mareaa": mareas, "windguru": windguru, "memes": memes,
        "colaborar": colaborar, "mensajear": mensaje_trigger, "colectivas": colectivas,
        "cerca": lanchas_pedir_ubicacion,
        "tarifas": tarifas_colectivas, "tarifa": tarifas_colectivas,
        "agenda": agenda_rio, "almaceneras": almaceneras, "hidrografia": hidrografia,
        "suscribirme": suscribirme, "desuscribirme": desuscribirme,
        "informacion": informacion, "amanita": amanita, "alfareria": alfareria,
        "labusqueda": labusqueda, "canaveralkayaks": canaveralkayaks,
        "charco_masajes": charco_masajes, "familia_islena": familia_islena,
        "mimbre": mimbre_del_chiricote,
    }


def _normalizar_comando(texto):
    """'/Hidrografía' -> 'hidrografia'. Saca la barra, el @bot, mayúsculas y acentos."""
    t = (texto or "").strip()
    if not t:
        return ""
    t = t.split()[0].lstrip("/").split("@")[0].lower()
    return unicodedata.normalize("NFD", t).encode("ascii", "ignore").decode("ascii")


def _normalizar_texto(texto):
    """'Familia Isleña' -> 'familia islena'. Minusculas, sin acentos ni signos."""
    t = (texto or "").strip().lower()
    t = unicodedata.normalize("NFD", t).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", t)).strip()


def _sinonimos():
    """Mensaje suelto (normalizado) -> funcion que lo atiende.

    Son las etiquetas de los teclados y las palabras que la gente escribe sola.
    Los regex de message_handlers cubren muchas, pero son sensibles a acentos y
    a la forma exacta: 'Familia Isleña' no matchea '^familia islena$' por la ñ,
    'Kayaks' no matchea '^canaveralkayaks$', y las 22 etiquetas de AGENDA_KEYBOARD
    solo se entienden dentro del flujo de la agenda. Escritas en frio caian al LLM.

    Las etiquetas de la agenda van todas a answer_agenda, que ya hace el match por
    substring y es el unico lugar que tiene las 22: evita duplicar las fichas.
    """
    tabla = {
        "mareas": mareas, "marea": mareas, "mares": mareas,
        "pleamar": mareas, "bajamar": mareas,
        "windguru": windguru, "viento": windguru, "windy": windguru,
        "hidrografia": hidrografia,
        "colectivas": colectivas, "colectiva": colectivas, "colectivos": colectivas,
        "lanchas": colectivas, "lancha": colectivas,
        "jilguero": Jilguero, "interislena": Interislena,
        "lineas delta": LineasDelta, "lineasdelta": LineasDelta,
        "almaceneras": almaceneras, "almacenera": almaceneras, "almacen": almaceneras,
        "tarifas": tarifas_colectivas, "tarifa": tarifas_colectivas,
        "precios": tarifas_colectivas, "precio": tarifas_colectivas,
        "memes": memes, "meme": memes,
        "agenda": agenda_rio, "actividades": agenda_rio, "emprendimientos": agenda_rio,
        "suscribirme": suscribirme, "desuscribirme": desuscribirme,
        "informacion": informacion, "colaborar": colaborar, "mensajear": mensaje_trigger,
    }
    # Las 22 etiquetas de AGENDA_KEYBOARD, con las variantes cortas que la gente
    # escribe. Todas al mismo handler.
    for etiqueta in ("amanita", "alfareria", "la busqueda", "busqueda", "kayaks",
                     "kayak", "masajes", "masaje", "familia islena", "mimbre",
                     "chiricote", "frutales", "frutal", "dulceras", "dulcera",
                     "vivero", "nahuel", "aguariba", "lena", "agua", "sublinor",
                     "yoga", "igarape delta", "igarape", "fletes", "flete",
                     "viajes vita", "oscar t", "electricista", "globo rojo"):
        tabla[etiqueta] = answer_agenda
    return tabla


def _resolver_sinonimo(texto):
    """Funcion que atiende `texto`, o None si no es una palabra conocida.

    Primero match exacto del mensaje entero normalizado; despues, para mensajes de
    una o dos palabras, tolerancia a un typo de teclado de celular ('mares',
    'wikdguru', 'mareaa'). El limite de palabras es lo que evita que una pregunta
    de verdad ('como va a estar el agua hoy?') se coma un atajo: esa tiene que
    seguir yendo al LLM.
    """
    norm = _normalizar_texto(texto)
    if not norm:
        return None
    tabla = _sinonimos()
    if norm in tabla:
        return tabla[norm]
    if len(norm.split()) <= 2 and len(norm) >= 5:
        cerca = difflib.get_close_matches(norm, list(tabla), n=1, cutoff=0.85)
        if cerca:
            return tabla[cerca[0]]
    return None


async def unknown_command(update, context):
    """Comandos que no matchearon ningún CommandHandler.

    Va SIEMPRE último en la lista de handlers: los comandos válidos se resuelven
    antes en su CommandHandler, incluso si el usuario está dentro de un flujo.

    Antes de contestar "no existe", intenta resolver variantes acentuadas: el
    teclado del celular corrige "/hidrografia" a "/hidrografía" y "/menu" a
    "/menú", y Telegram no los toma como comando por llevar tilde.
    """
    user_id    = update.effective_user.id
    user_input = update.message.text if update.message else ""
    fn = _comandos_validos().get(_normalizar_comando(user_input))
    if fn is not None:
        return await fn(update, context)
    await tracked_reply(update, COMANDOS_MSG)
    log_tg_interaction(user_id, user_input, "social", COMANDOS_MSG)
    return ConversationHandler.END


# -- Consulta de colectivas completa en un solo mensaje ----------------------
# "jilguero vuelta" o "lineas delta ida escolar" se contestan sin los tres
# pasos, igual que el boton de repetir la ultima consulta. El filtro usa el
# mismo parser que el flujo, asi que solo dispara cuando la consulta esta
# completa: "interislena" sola sigue yendo al flujo, que pregunta la temporada.
class _FiltroColectivaCompleta(filters.MessageFilter):
    def filter(self, message):
        return bool(message.text and parsear_colectiva(message.text))


FILTRO_COLECTIVA_COMPLETA = _FiltroColectivaCompleta()


# -- Agenda: el menú o una pregunta -------------------------------------------
# "agenda" o "actividades del delta" abren el menú. "Según el pronóstico del clima,
# qué actividades me recomendás hacer este fin de semana?" (11/12, en la web) recibía
# el menú en vez de una respuesta: con signo de pregunta o más de 4 palabras va al LLM.
_AGENDA_RE = re.compile(r'(?i)\b(agenda|actividades|emprendimientos)\b')


def pide_menu_agenda(texto):
    t = (texto or '').strip()
    return bool(_AGENDA_RE.search(t)) and '?' not in t and len(t.split()) <= 4


class _FiltroAgenda(filters.MessageFilter):
    def filter(self, message):
        return pide_menu_agenda(message.text)


FILTRO_AGENDA = _FiltroAgenda()


# -- Lanchas cerca de mi: pedido escrito --------------------------------------
# "hay lanchas cerca mio?" o el texto del boton (en los clientes que no saben
# pedir la ubicacion, el boton llega como texto): se contesta con el boton para
# compartir la ubicacion. La ubicacion en si la atiende un MessageHandler de
# filters.LOCATION.
class _FiltroPideLanchasCerca(filters.MessageFilter):
    def filter(self, message):
        t = (message.text or '').strip()
        return bool(t) and (t.startswith('\U0001F4CD') or pide_lanchas_cerca(t))


FILTRO_PIDE_LANCHAS_CERCA = _FiltroPideLanchasCerca()


async def colectiva_directa(update, context):
    """Consulta de colectivas que ya viene completa: se contesta de una."""
    return await responder_colectiva(update, context,
                                     parsear_colectiva(update.message.text))


# -- Estado del agua: sube o baja ---------------------------------------------
# "esta subiendo?", "hoy va a estar alta el agua?" y "hay mas agua de la
# habitual?" son de las preguntas que mas se repiten en el log, y se contestan
# con la tabla de niveles del INA (cada 6 horas): hacia donde va el proximo punto.
# Antes las atendia el LLM, que tenia la tabla en el contexto pero podia leerla mal,
# y es un dato que la gente usa para cruzar el rio. estado_marea devuelve '' cuando
# la tabla no alcanza (vencida, sin datos, o sin puntos por delante): ahi se sigue
# al LLM, como antes.
def _flexible(frase):
    """'esta subiendo' -> 'est[aá] subiendo': tolera el acento del teclado."""
    mapa = {'a': '[a\u00e1]', 'e': '[e\u00e9]', 'i': '[i\u00ed]',
            'o': '[o\u00f3]', 'u': '[u\u00fa]'}
    return ''.join(mapa.get(c, re.escape(c)) for c in frase)


NIVEL_AGUA_FRASES = [
    'va a subir', 'va a bajar', 'va a crecer', 'empieza a subir',
    'empezar a subir', 'esta subiendo', 'esta bajando', 'sigue subiendo',
    'sigue bajando', 'sube el agua', 'baja el agua', 'sube el rio',
    'baja el rio', 'cuando sube', 'cuando baja', 'agua alta', 'agua baja', 'agua normal',
    'el agua esta', 'esta alta', 'esta baja', 'estara alta', 'estara baja',
    'como esta el agua', 'como va a estar el agua', 'como estara el agua',
    'va a estar el agua', 'nivel del agua', 'nivel del rio',
    'altura del agua', 'altura del rio', 'hay mas agua', 'hay menos agua',
    'como esta el rio', 'como esta el parana',
]
NIVEL_AGUA_RE = re.compile(r'(?i)\b(%s)' % '|'.join(_flexible(f) for f in NIVEL_AGUA_FRASES))

# "hoy va a estar alta el agua?": el adjetivo va entre el verbo y el sustantivo,
# asi que no entra como frase fija. Se exige que el mensaje nombre el agua, el
# rio o la marea, asi "va a estar alta la temperatura" no cae aca.
NIVEL_AGUA_ADJ_RE = re.compile(
    r'(?i)(?=.*\b(agua|r[ií]o|marea)\b)'
    r'.*\b(est[aá]|estar[aá]|va a estar|queda|anda)\b'
    r'.*\b(alta|alto|baja|bajo|normal|subiendo|bajando|creciendo)\b')

# Lo que la respuesta fija no cubre: dice hacia donde va el agua en las proximas
# horas, asi que un pronostico para otro dia sigue yendo al LLM, que tiene la tabla
# completa (unos 3 dias). "hoy", "ahora", "tarde" y "noche" quedan afuera a proposito,
# que eso si lo contesta la respuesta fija.
OTRO_DIA = ['manana', 'lunes', 'martes', 'miercoles', 'jueves', 'viernes',
            'sabado', 'domingo', 'semana', 'proximo', 'proxima', 'finde',
            'feriado', 'mes', 'dias']

TIP_INA = "\n\n\U0001F4C8 El gr\u00e1fico del INA y todos los niveles: /mareas"


async def nivel_agua(update, context):
    """Contesta si el agua sube o baja con la tabla; si no alcanza, pasa al LLM."""
    user_id    = update.effective_user.id
    user_input = (update.message.text if update.message else "") or ""

    if any(d in _normalizar_texto(user_input) for d in OTRO_DIA):
        return await llm_fallback(update, context)

    texto = estado_marea.resumen()
    if not texto:
        return await llm_fallback(update, context)

    texto += TIP_INA
    await tracked_reply(update, texto)
    log_tg_interaction(user_id, user_input, "mareas", texto)
    return ConversationHandler.END


async def llm_fallback(update, context):
    user_id    = update.effective_user.id
    user_input = update.message.text

    # Red de seguridad: si por algún camino llega un comando hasta acá, no mandarlo
    # al LLM (llegó a inventar comandos y a "confirmar" suscripciones falsas).
    if user_input and user_input.strip().startswith('/'):
        return await unknown_command(update, context)

    # Pedidos de menú: mostrar el menú REAL, nunca dejar que lo improvise el LLM
    # (respondía una lista de comandos incompleta). Cubre el caso de que el pedido
    # llegue acá por estar dentro de un flujo activo, donde los regex no aplican.
    if user_input and re.search(r'(?i)\b(men[uú]|opciones)\b', user_input):
        await menu(update, context)
        log_tg_interaction(user_id, user_input, "social", "[menu]")
        return ConversationHandler.END

    # Confirmaciones / ruido suelto ("no", "si", "dale", "ok"...) NO van al LLM: suelen
    # venir de taps a botones Si/No que quedan pegados en Telegram tras expirar un flujo.
    # Sin contexto el LLM respondía confundido y hasta con mala onda. Respondemos con el menú.
    _confirm_noise = {
        'si', 'sí', 'sip', 'no', 'nop', 'nope', 'ok', 'oka', 'okey', 'okay', 'dale',
        'bueno', 'listo', 'va', 'ya', 'aja', 'ajá', 'ah', 'mmm', 'mm', 'ah ok', 'ok!',
        'sisi', 'sí sí', 'obvio', 'claro', 'jaja', 'jeje', '.', '👍', '🙂', '👌',
    }
    if user_input and user_input.strip().lower() in _confirm_noise:
        msg = (
            "¿En qué te doy una mano? 🦦 Elegí una opción o escribí una palabra clave:\n\n"
            "/mareas · /windguru · /colectivas · /almaceneras · /agenda\n\n"
            "También podés escribir cosas como 'clima', 'mareas' o 'colectivas' y te ayudo."
        )
        await tracked_reply(update, msg)
        log_tg_interaction(user_id, user_input, "social", msg)
        return ConversationHandler.END

    # Ultimo rescate antes del LLM: puede ser una etiqueta de teclado o una palabra
    # clave que ningun regex matcheo por un acento, una forma corta o un typo
    # ("Mareas", "Mares", "Lanchas", "Familia Isleña", "Kayaks", "Electricista").
    # El LLM contestaba de memoria lo que el bot ya sabe contestar con datos.
    _fn = _resolver_sinonimo(user_input)
    if _fn is not None:
        return await _fn(update, context)

    # Parada escrita ("Arroyo espera", "rama negra"): qué lanchas pasan hoy, desde los
    # horarios. El LLM confundía la llegada a Tigre con la salida de la isla.
    # Y "No escolar" o "Invierno" sueltos, con la conversación ya cerrada (el bot se
    # reinició o pasaron 10 minutos): botones con la consulta completa.
    for _responder in (responder_parada_escrita, responder_paso_suelto):
        _texto = await _responder(update, context)
        if _texto:
            log_tg_interaction(user_id, user_input, "colectivas", _texto)
            return ConversationHandler.END

    # Create a task to send "Dejame pensar..." after 3 seconds
    thinking_message_task = asyncio.create_task(
        send_thinking_message_after_delay(update, context, 3)
    )

    # Pregunta de seguimiento a una respuesta de lanchas ("no hay una a las 6 am?"):
    # el LLM no sabia que le acababan de mostrar y contestaba "no tengo informacion
    # sobre horarios de lanchas". Se le pasa la ultima respuesta y los horarios.
    extra = contexto_seguimiento_lanchas(context, user_input)

    try:
        llm_response = await asyncio.to_thread(get_llm_response, user_input, user_id, extra)
        thinking_message_task.cancel()
        await tracked_reply(update, llm_response)
        # get_llm_response no levanta la excepcion: devuelve este mensaje. Antes quedaba
        # registrado como "llm" y los errores no se veian en el dashboard.
        tipo = "llm_error" if llm_response == LLM_MENSAJE_ERROR else "llm"
        log_tg_interaction(user_id, user_input, tipo, llm_response)
    except Exception as e:
        print(f"Error in LLM fallback: {e}")
        err_msg = "Lo siento, ocurrió un error al procesar tu consulta. Por favor, intentá más tarde."
        await tracked_reply(update, err_msg)
        log_tg_interaction(user_id, user_input, "llm_error", err_msg)

    return ConversationHandler.END

# Helper function to send "Dejame pensar..." after a delay
async def send_thinking_message_after_delay(update, context, delay_seconds):
    # List of possible thinking messages
    thinking_messages = [
        "Dejame pensar...",
        "...estoy pensando...",
        "...deltix pensando...",
        "Aguantame que pienso qué responderte",
        "Procesando tu consulta...",
        "Dame unos segundos para pensar...",
        "ya te pienso una respuesta...",
        "Un momento, por favor...",
        "Conectando neuronas artificiales...",
        "Buscando la mejor respuesta..."
    ]
    
    try:
        await asyncio.sleep(delay_seconds)
        thinking_message = random.choice(thinking_messages)
        
        # Send and track the thinking message
        await tracked_reply(update, thinking_message)
    except asyncio.CancelledError:
        # Task was cancelled because response arrived before timeout
        pass

# Define the wrap_handler_with_tracking function (keep only one version)
SE_REGISTRAN_SOLOS = {"unknown_command"}


def wrap_handler_with_tracking(handler):
    """Wrap a handler with message tracking (MySQL) and CSV logging."""
    if isinstance(handler, (CommandHandler, MessageHandler)):
        original_callback = handler.callback
        # Idempotencia: no volver a envolver un callback ya envuelto. Los mismos objetos
        # handler se comparten entre entry_points y fallbacks, y además el ConversationHandler
        # se re-envuelve recursivamente. Sin esta guarda, cada handler queda anidado 2-3 veces
        # y un solo mensaje del usuario se registra 3 filas en el CSV (rtype real + 2x "other").
        if getattr(original_callback, "_tracking_wrapped", False):
            return handler
        rtype = HANDLER_RESPONSE_TYPES.get(original_callback.__name__, "other")

        async def wrapped_callback(update, context):
            user_id  = update.effective_user.id if update.effective_user else "?"
            user_msg = (update.message.text or "") if update.message else ""

            # MySQL tracking (existing)
            if update.message and update.message.text:
                try:
                    store_chat_message(user_id, "user", update.message.text)
                except Exception as e:
                    print(f"Failed to store user message: {e}")

            # Add tracked_reply to context for handlers to use. Lo que se manda queda
            # en context.respuestas para el log del CSV (antes decia solo "[colectivas]")
            context.respuestas = []
            context.registro = None

            async def _reply(text, *args, **kwargs):
                context.respuestas.append(str(text))
                return await tracked_reply(update, text, *args, **kwargs)

            async def _send(chat_id, text, *args, **kwargs):
                context.respuestas.append(str(text))
                return await tracked_send(context, chat_id, text, *args, **kwargs)

            async def _photo(chat_id, photo, *args, **kwargs):
                context.respuestas.append("[imagen]")
                return await tracked_photo(context, chat_id, photo, *args, **kwargs)

            context.tracked_reply = _reply
            context.tracked_send = _send
            context.tracked_photo = _photo

            # Call original handler
            result = await original_callback(update, context)

            # CSV log. llm_fallback y unknown_command se registran solos con la respuesta
            # real. Si el handler dejo un resumen en context.registro (lanchas cerca), va
            # ese; si no, el comienzo de lo que se mando; y si no se mando nada, [rtype].
            if rtype != "llm" and original_callback.__name__ not in SE_REGISTRAN_SOLOS:
                registro = getattr(context, "registro", None)
                if not registro and context.respuestas:
                    registro = " | ".join(context.respuestas)
                log_tg_interaction(user_id, user_msg, rtype, registro or f"[{rtype}]")

            return result

        wrapped_callback._tracking_wrapped = True
        handler.callback = wrapped_callback

    elif isinstance(handler, ConversationHandler):
        # Wrap entry points
        for entry_point in handler.entry_points:
            wrap_handler_with_tracking(entry_point)

        # Wrap state handlers
        for state, state_handlers in handler.states.items():
            for state_handler in state_handlers:
                wrap_handler_with_tracking(state_handler)

        # Wrap fallbacks
        for fallback in handler.fallbacks:
            wrap_handler_with_tracking(fallback)

    return handler

nest_asyncio.apply()

if __name__ == '__main__':
    application = (
        ApplicationBuilder()
        .token(telegram_token)
        .read_timeout(30)
        .write_timeout(30)
        .connect_timeout(30)
        .build()
    )
    
    # Define command handlers and wrap them with tracking
    command_handlers = [
        wrap_handler_with_tracking(CommandHandler("start", start)),
        wrap_handler_with_tracking(CommandHandler("menu", menu)),
        wrap_handler_with_tracking(CommandHandler("cancel", cancel)),
        wrap_handler_with_tracking(CommandHandler('charlar', charlar)),
        wrap_handler_with_tracking(CommandHandler('mareas', mareas)),
        wrap_handler_with_tracking(CommandHandler('mareaa', mareas)),
        wrap_handler_with_tracking(CommandHandler('windguru', windguru)),
        wrap_handler_with_tracking(CommandHandler('memes', memes)),
        wrap_handler_with_tracking(CommandHandler('colaborar', colaborar)),
        wrap_handler_with_tracking(CommandHandler('mensajear', mensaje_trigger)),
        wrap_handler_with_tracking(CommandHandler('colectivas', colectivas)),
        wrap_handler_with_tracking(CommandHandler('cerca', lanchas_pedir_ubicacion)),
        wrap_handler_with_tracking(CommandHandler('muelles', mis_muelles)),
        wrap_handler_with_tracking(CommandHandler(['tarifas', 'tarifa'], tarifas_colectivas)),
        wrap_handler_with_tracking(CommandHandler('agenda', agenda_rio)),
        wrap_handler_with_tracking(CommandHandler('almaceneras', almaceneras)),
        wrap_handler_with_tracking(CommandHandler('hidrografia', hidrografia)),
        wrap_handler_with_tracking(CommandHandler('informacion', informacion)),
        wrap_handler_with_tracking(CommandHandler('suscribirme', suscribirme)),
        wrap_handler_with_tracking(CommandHandler('desuscribirme', desuscribirme)),
        wrap_handler_with_tracking(CommandHandler('amanita', amanita)),
        wrap_handler_with_tracking(CommandHandler('alfareria', alfareria)),
        wrap_handler_with_tracking(CommandHandler('labusqueda', labusqueda)),
        wrap_handler_with_tracking(CommandHandler('canaveralkayaks', canaveralkayaks)),
        wrap_handler_with_tracking(CommandHandler('charco_masajes', charco_masajes)),
        wrap_handler_with_tracking(CommandHandler('familia_islena', familia_islena)),
        wrap_handler_with_tracking(CommandHandler('mimbre', mimbre_del_chiricote)),
    ]
    
    # Other handlers for message text with tracking
    message_handlers = [
        # Lanchas cerca de mi. La ubicacion compartida: solo mensajes nuevos, porque
        # una ubicacion en tiempo real manda una edicion por minuto y cada una
        # dispararia otra respuesta. Despues, los botones "📏 Ampliar a 1 km" y
        # "🗺️ Mapa" y el pedido escrito ("hay lanchas cerca mio?"), antes de que los
        # tome el handler generico de "colectivas".
        wrap_handler_with_tracking(MessageHandler(filters.LOCATION & filters.UpdateType.MESSAGE, lanchas_cerca)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex('^\U0001F4CF'), lanchas_radio)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex('^\U0001F5FA'), lanchas_mapa)),
        # "🏝️ De Tigre a la isla" / "🏙️ De la isla a Tigre": el sentido del cálculo
        wrap_handler_with_tracking(MessageHandler(filters.Regex('^(\U0001F3DD|\U0001F3D9)'), lanchas_sentido)),
        wrap_handler_with_tracking(MessageHandler(FILTRO_PIDE_LANCHAS_CERCA, lanchas_pedir_ubicacion)),
        # Muelles favoritos: "📌 <nombre>", "⭐ Mis muelles", "⭐ Guardar como mi muelle"
        # y "🗑️ Borrar ...". Antes que los regex genéricos, para que un muelle llamado
        # "Mareas" o "Casa de la agenda" no dispare otra cosa.
        wrap_handler_with_tracking(MessageHandler(filters.Regex('^\U0001F4CC'), lanchas_muelle)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex('^\u2B50\uFE0F? ?Mis muelles$'), mis_muelles)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex('^\u2B50\uFE0F? ?Guardar'), guardar_muelle_pedir_nombre)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex('^\U0001F5D1\uFE0F? ?Borrar'), borrar_muelle)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex('^\U0001F50E'), buscar_muelle_en_mapa)),
        # Menú: va PRIMERO para que pedirlo dispare el menú real y no el LLM,
        # que improvisaba una lista de comandos incompleta.
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)^[\s¿¡]*(men[uú]|opciones|comandos|ayuda|help)[\s!?.¿¡]*$'), menu)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i).*\b(men[uú]|opciones)\b.*'), menu)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i).*\b(qu[eé]|cu[aá]les)\b.*\b(comandos|opciones|pod[eé]s\s+hacer|sab[eé]s\s+hacer|puedo\s+(pedir|preguntar|consultar))\b.*'), menu)),
        # San Fernando: es justamente la estacion del INA, asi que "mareas en san
        # fernando" va a /mareas (grafico + niveles en texto).
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(?=.*\bsan fernando\b)(?=.*\b(mareas?|pleamar|bajamar|altura|nivel)\b).*'), mareas)),
        # Estado del agua: respuesta fija de la tabla de niveles del INA. Va antes de
        # los handlers de mareas, que mandan el grafico y la tabla completa. Si la
        # tabla no alcanza, nivel_agua va al LLM.
        wrap_handler_with_tracking(MessageHandler(filters.Regex(NIVEL_AGUA_RE) | filters.Regex(NIVEL_AGUA_ADJ_RE), nivel_agua)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Mareas|mareas|MAREAS|Marea|marea|MAREA)$'), mareas)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)^windgur[uú]$'), windguru)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Desuscribirme|desuscribirme|DESUSCRIBIRME)$'), desuscribirme)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Memes|memes|MEMES|Meme|meme|MEME)$'), memes)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Colaborar|colaborar|COLABORAR)$'), colaborar)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Mensajear|mensajear|MENSAJEAR)$'), mensaje_trigger)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Hola|hola|HOLA)[\s!,.¿?]*'), start)),
        # 'Start'/'Empezar' escritos como texto (sin barra): antes caían al LLM,
        # que llegó a inventar sintaxis de comandos. Ahora saludan y muestran el menú.
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)^(start|inicio|empezar|comenzar)[\s!,.¿?]*$'), start)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)^(colectivas?|horarios?|ida|vuelta)$'), colectivas)),
        # Tarifas: antes del handler "contiene colectiva", así "tarifa de la colectiva" va a tarifas.
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\btarifas?\b.*)'), tarifas_colectivas)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(?=.*\b(cu[aá]nto)\b)(?=.*\b(sale|cuesta|cobran|vale)\b)(?=.*\b(lanchas?|colectivas?|pasajes?|boletos?)\b).*'), tarifas_colectivas)),
        # Consulta completa en un mensaje: va despues de tarifas, asi
        # "tarifas de jilguero" sigue contestando tarifas.
        wrap_handler_with_tracking(MessageHandler(FILTRO_COLECTIVA_COMPLETA, colectiva_directa)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Agenda|agenda|AGENDA|actividades|emprendimientos)$'), agenda_rio)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Gracias|gracias|GRACIAS)$'), de_nada)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)^interisle[nñ]a$'), Interislena)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Jilguero|jilguero|JILGUERO)$'), Jilguero)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(LineasDelta|lineasdelta|LINEASDELTA)$'), LineasDelta)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Almaceneras|almaceneras|ALMACENERAS)$'), almaceneras)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)^hidrograf[ií]a$'), hidrografia)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Suscribirme|suscribirme|SUSCRIBIRME)$'), suscribirme)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Amanita|amanita|AMANITA)$'), amanita)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)^alfarer[ií]a$'), alfareria)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)^lab[uú]squeda$'), labusqueda)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(Canaveralkayaks|canaveralkayaks|CANAVERALKAYAKS)$'), canaveralkayaks)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(masajes|charco|MASAJES)$'), charco_masajes)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(familia islena|familia_islena|FAMILIA ISLENA)$'), familia_islena)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'^(mimbre|Mimbre|MIMBRE|chiricote|mimbre del chiricote)$'), mimbre_del_chiricote)),
        # Intención de suscripción por texto libre — ANTES de los contained-word handlers,
        # porque frases como "mandame diariamente el pronóstico de mareas" contienen
        # 'mareas'/'windguru' y dispararían esos handlers en lugar del flujo de suscripción.
        # (\bsuscri no matchea dentro de 'desuscribirme': no hay word boundary interna)
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bsuscri\w*\b.*)'), suscribirme)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(?=.*\b(env[ií]o|env[ií]es|mandes|mandar|mand[aá]|recib[ií]r?|llegue)\w*\b)(?=.*\b(diari[oa]s?|diariamente|autom[aá]tic[oa]s?|todos los d[ií]as)\b).*'), suscribirme)),
        # Handlers for words contained in messages
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bcharlar\b.*)'), charlar)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bmareas\b.*)'), mareas)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bmarea\b.*)'), mareas)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bhidrograf[ií]a\b.*)'), hidrografia)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bwindgur[uú]\b.*)'), windguru)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bdesuscribirme\b.*)'), desuscribirme)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bmemes\b.*)'), memes)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bmeme\b.*)'), memes)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bcolaborar\b.*)'), colaborar)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bmensajear\b.*)'), mensaje_trigger)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bhola\b.*)'), start)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bcolectivas?\b.*)'), colectivas)),
        # Agenda: solo el pedido del menú. Una pregunta que nombra las actividades va
        # al LLM, que tiene la agenda y el clima en el contexto (ver FILTRO_AGENDA).
        wrap_handler_with_tracking(MessageHandler(FILTRO_AGENDA, agenda_rio)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bgracias\b.*)'), de_nada)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bJilguero\b.*)'), Jilguero)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\binterisle[nñ]a\b.*)'), Interislena)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bLineasDelta\b.*)'), LineasDelta)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\balmaceneras\b.*)'), almaceneras)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\balmacenera\b.*)'), almaceneras)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\balmacén\b.*)'), almaceneras)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\balmacen\b.*)'), almaceneras)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bhidrograf[ií]a\b.*)'), hidrografia)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bamanita\b.*)'), amanita)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\balfarer[ií]a\b.*)'), alfareria)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\blab[uú]squeda\b.*)'), labusqueda)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bcanaveralkayaks\b.*)'), canaveralkayaks)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bmasajes\b.*)'), charco_masajes)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bfamilia islena\b.*)'), familia_islena)),
        wrap_handler_with_tracking(MessageHandler(filters.Regex(r'(?i)(.*\bchiricote\b.*)'), mimbre_del_chiricote)),
        # LLM como fallback. ~filters.COMMAND es CLAVE: filters.TEXT también matchea
        # los comandos, así que sin esto un /colectivas escrito dentro de un flujo
        # activo caía acá en vez de resolverse en su CommandHandler.
        MessageHandler(filters.TEXT & ~filters.COMMAND, llm_fallback),
        # Último recurso: comandos sin handler propio (los válidos ya matchearon antes).
        MessageHandler(filters.COMMAND, unknown_command),
    ]
    
    # Combine all handlers, with command handlers first to ensure they take priority
    handlers = command_handlers + message_handlers

    # Wrap the conversation handler with tracking
    conv_handler = wrap_handler_with_tracking(ConversationHandler(
        entry_points=handlers,
        # Todo catch-all de estado lleva ~filters.COMMAND: filters.TEXT tambien matchea
        # los comandos, asi que un /mareas escrito dentro de un flujo abierto lo atendia
        # el handler del flujo (el usuario pedia /hidrografia y recibia otro meme), y en
        # TIMEOUT se lo comia el mensaje de timeout. Sin match en el estado, el comando
        # cae en `fallbacks`, que incluye `handlers`, y se resuelve en su CommandHandler.
        states={
            ANSWER_charlar: [MessageHandler(filters.Regex(r'^(Si|si|SI|No|no|NO)$'), answer_charlar)],
            ANSWER_meme: [
                MessageHandler(filters.Regex(r'(?i)\b(s[ií]|dale|otro|m[aá]s|claro|va|quiero|mand[aá])\b'), answer_meme),
                MessageHandler(filters.TEXT & ~filters.COMMAND, answer_meme_fallback),
            ],
            ANSWER_meme2: [
                MessageHandler(filters.Regex(r'(?i)\b(s[ií]|dale|otro|m[aá]s|claro|va|quiero|mand[aá])\b'), answer_meme2),
                MessageHandler(filters.TEXT & ~filters.COMMAND, answer_meme_fallback),
            ],
            ANSWER_colaborar: [MessageHandler(filters.Regex(r'^(Mensajear|mensajear|MENSAJEAR|Aportar|aportar|APORTAR)$'), answer_colaborar)],
            ANSWER_mareas_suscribir: [MessageHandler(filters.Regex(r'^(Si|si|SI|No|no|NO)$'), mareas_suscribir)],
            ANSWER_windguru_suscribir: [MessageHandler(filters.Regex(r'^(Si|si|SI|No|no|NO)$'), windguru_suscribir)],
            ANSWER_hidrografia_suscribir: [MessageHandler(filters.Regex(r'^(Si|si|SI|No|no|NO)$'), hidrografia_suscribir)],
            ANSWER_mensajear: [MessageHandler(filters.TEXT & ~filters.COMMAND, mensajear)],
            ANSWER_desuscribir: [MessageHandler(filters.Regex(r'(?i)^(mareas?( en texto)?|windgur[uú]|hidrograf[ií]a)$'), answer_desuscribir)],
            ANSWER_charlar_windguru: [MessageHandler(filters.Regex(r'^(Si|si|SI|No|no|NO)$'), charlar_windguru)],
            ANSWER_jilguero: [MessageHandler(filters.TEXT & ~filters.COMMAND, answer_jilguero)],
            ANSWER_interislena: [MessageHandler(filters.TEXT & ~filters.COMMAND, answer_interislena)],
            ANSWER_direction: [MessageHandler(filters.TEXT & ~filters.COMMAND, direction)],
            ANSWER_schedule: [MessageHandler(filters.TEXT & ~filters.COMMAND, schedule)],
            ANSWER_almacenera_select: [MessageHandler(filters.TEXT & ~filters.COMMAND, almacenera_selected)],
            ANSWER_colectivas: [MessageHandler(filters.TEXT & ~filters.COMMAND, answer_colectivas)],
            ANSWER_suscribirme: [MessageHandler(filters.Regex(r'(?i)^(mareas?( en texto)?|hidrograf[ií]a|windgur[uú])$'), answer_suscribirme)],
            ANSWER_agenda: [MessageHandler(filters.TEXT & ~filters.COMMAND, answer_agenda)],
            ANSWER_nombre_muelle: [MessageHandler(filters.TEXT & ~filters.COMMAND, guardar_muelle_nombre)],
            # Sin estado ConversationHandler.TIMEOUT a proposito: PTB corre esos handlers
            # 10 minutos despues con el ULTIMO update del usuario, asi que el bot le
            # mandaba "La conversacion expiro por inactividad" a alguien que no estaba
            # escribiendo (a un usuario le llego 3 veces despues de un "hola") y el
            # mensaje viejo se volvia a registrar como "other". Al vencer, la
            # conversacion termina en silencio y el proximo mensaje entra por los
            # entry_points como uno nuevo.
        },
        # `handlers` ya termina con llm_fallback y unknown_command, en ese orden, asi
        # que alcanza con pasarlo tal cual: primero los handlers especificos y el LLM
        # al final, que es lo que "fallback" quiere decir. Antes llm_fallback iba
        # adelante de la lista y se comia todo lo que el estado no matcheaba: estando
        # dentro de un flujo, "Mareas" o "Windguru" no llegaban nunca a su handler y
        # los contestaba el LLM de memoria.
        fallbacks=handlers,
        conversation_timeout=600,
    ))

    application.add_handler(conv_handler)
    application.run_polling()