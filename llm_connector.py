import os
import re
from niveles_agua import ESCALA_PARA_LLM
from prompt_deltix import prompt_telegram
from tarifas_colectivas import texto_tarifas
import json
import time
from openai import OpenAI
import mysql.connector
from mysql.connector import Error


# Load environment variables or tokens
try:
    from tokens import openrouter_key, mysql_password, mysql_database
except ImportError:
    openrouter_key = os.getenv('OPENROUTER_API_KEY')
    mysql_password = os.getenv('MYSQL_PASSWORD')
    mysql_database = os.getenv('MYSQL_DATABASE')

# Database connection function with reconnect capability
def get_db_connection():
    """Create or refresh a database connection and return it"""
    try:
        # Check if there's a global connection that's still active
        global db
        if 'db' in globals() and db is not None and db.is_connected():
            return db

        # Create a new connection
        db = mysql.connector.connect(
            host="facundol.mysql.pythonanywhere-services.com",
            user="facundol",
            password=mysql_password,
            database=mysql_database,
            use_pure=True,  # Use pure Python implementation for better compatibility
            connection_timeout=30
        )
        print("Database connection established")
        return db
    except Error as err:
        print(f"Error connecting to database: {err}")
        raise

# Initial database connection — optional, bot works without it
try:
    db = get_db_connection()
except Exception as err:
    print(f"Initial database connection failed (non-fatal): {err}")
    db = None

# Validate environment variables
if not openrouter_key:
    raise ValueError("OpenRouter API Key must be set in environment variables")

# Initialize OpenAI client
openai_client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=openrouter_key)

# Keywords for context generation
KEYWORDS = {
    "weather": ['clima', 'temperatura', 'pronostico', 'tiempo', 'lluvia', 'viento', 'llover', 'soleado', 'ventoso', 'humedad', 'tormenta', 'nublado', 'calor', 'frio'],
    "almacen": ['almacen', 'almacén', 'almacenera', 'almaceneras'],
    "jilguero": ['jilguero', 'carapachay', 'angostura'],
    "interislena": ['interisleña', 'interislena', 'sarmiento', 'san antonio', 'capitan', 'capitán',
                    'paso del toro', 'rama negra', 'antequera', 'cruz colorada', 'felicaria',
                    'arroyo toro', 'abra vieja', 'fredes', 'estudiantes', 'puy carabi', 'canal 5',
                    # paradas del RAG que faltaban acá (sin esto el LLM inventaba horarios)
                    'torito', 'toro y torito', 'urion', 'canal honda', 'arroyo dorado', 'borasso'],
    "lineasdelta": ['lineasdelta', 'caraguatá', 'caraguata', 'canal arias', 'paraná miní', 'parana mini', 'lineas delta'],
    "activities": ['actividades', 'emprendimientos', 'hacer', 'visitar', 'conocer', 'experiencias', 'atracciones', 'paseos', 'canoa', 'kayak', 'arcilla', 'barro', 'alfareria', 'hospedaje'],
    "tides": ['mareas', 'marea', 'pleamar', 'bajamar', 'altura', 'agua', 'alta', 'baja', 'subir'],
    # Emergencias y escuelas estaban solo en la web: por Telegram el LLM contestaba
    # sobre una urgencia sin ningun dato cargado. Misma lista que web_app.py.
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
    # Lo que contaban /charlar e /informacion (quién es Deltix, qué envíos hace, quién
    # lo hizo, cómo colaborar), que salieron del menú. Substring como el resto: nada
    # tipo 'bot' ('bote') ni 'te creo' ('no te creo').
    "deltix":      ['deltix', 'quien sos', 'quién sos', 'que sos', 'qué sos', 'sobre vos',
                    'quien te', 'quién te', 'te creó', 'te hizo', 'te hicieron',
                    'te programó', 'te programo', 'creador', 'desarrollador', 'desarrolladora',
                    'que podes hacer', 'qué podés hacer', 'que podés hacer', 'qué podes hacer',
                    'que sabes hacer', 'qué sabés hacer', 'para que servis', 'para qué servís',
                    'como funcionas', 'cómo funcionás', 'comandos',
                    'suscrib', 'subscrib', 'suscrip', 'envios', 'envíos', 'desuscrib',
                    'colaborar', 'aportar', 'aporte', 'donar', 'donacion', 'donación',
                    'cafecito', 'sugerencia', 'instagram', 'voy y vuelvo', 'voy-y-vuelvo'],
}

# Señales de que el mensaje pregunta por horarios de lanchas, aunque no nombre la línea.
# Word boundary a propósito: con substring, 'ida' matchearía "comida"/"salida".
HORARIOS_RE = re.compile(
    r'\b(colectivas?|lanchas?|horarios?|sale|salen|salida|zarpa|zarpan|frecuencia|'
    r'muelle|embarcadero|ida|vuelta|primera|ultima|proxima)\b'
    r'|\ba que hora\b|\bque hora\b',
    re.IGNORECASE
)


class ContextManager:
    """Manages context generation based on user input."""
    def __init__(self):
        self.base_dir = os.path.dirname(os.path.abspath(__file__))

    def load_file(self, filename):
        """Load content from a file in the 'rag' directory."""
        try:
            file_path = os.path.join(self.base_dir, "rag", filename)
            with open(file_path, 'r', encoding='utf-8') as file:
                return file.read()
        except FileNotFoundError:
            print(f"File not found: {filename}")
            return ""
        except Exception as e:
            print(f"Error loading file {filename}: {e}")
            return ""

    def load_weather_data(self):
        """Load weather data from a JSON file."""
        try:
            weather_file = os.path.join(self.base_dir, "rag", "weather_data.json")
            with open(weather_file, 'r') as file:
                return json.load(file)
        except FileNotFoundError:
            print("Weather data file not found.")
            return None
        except Exception as e:
            print(f"Error loading weather data: {e}")
            return None

    def load_tides_data(self):
        """Load and format tide data from table_data.txt for context."""
        try:
            tides_file = os.path.join(self.base_dir, "table_data.txt")
            with open(tides_file, 'r', encoding='utf-8') as file:
                lines = file.readlines()
            if not lines:
                return "No hay datos de mareas de hidrografía en este momento."
            formatted_message = "📊 PRONÓSTICO DE MAREAS - HIDROGRAFÍA NAVAL\n\n"
            if len(lines) > 0:
                port_name = lines[0].strip()
                formatted_message += f"🚢 {port_name}\n\n"
            if len(lines) > 2:
                for line in lines[2:]:
                    data = line.strip().split('\t')
                    if len(data) >= 4:
                        tide_type = data[0]
                        time_ = data[1]
                        height = data[2]
                        date = data[3]
                        emoji = "🌊" if tide_type.upper() == "PLEAMAR" else "⬇️"
                        formatted_message += f"{emoji} {tide_type}: {time_} hs - {height} m ({date})\n"
            return formatted_message
        except Exception as e:
            print(f"Error loading tides data: {e}")
            return "No se pudo cargar la información de mareas en este momento."

    def generate_context(self, user_input, colectivas=False):
        """Generate context based on user input.

        colectivas=True carga los horarios de las tres lineas aunque el mensaje no
        nombre ninguna (preguntas de seguimiento a una respuesta de lanchas).
        """
        context = []

        # Add weather data if applicable
        if any(keyword in user_input.lower() for keyword in KEYWORDS["weather"]):
            weather_data = self.load_weather_data()
            if (weather_data):
                context.append(self.format_weather_data(weather_data))
            else:
                context.append("No se pudo cargar la información del clima en este momento.")

        # Add tides/mareas context if applicable
        if any(keyword in user_input.lower() for keyword in KEYWORDS.get("tides", [])):
            context.append(self.load_tides_data())
            context.append(ESCALA_PARA_LLM)

        # Emergencias: policia.txt va junto con emergencias.txt porque 'policia' ya
        # es keyword de emergencias, y el archivo no lo cargaba nadie en ningun lado.
        if any(keyword in user_input.lower() for keyword in KEYWORDS["emergencias"]):
            context.append(self.load_file("emergencias.txt"))
            context.append(self.load_file("policia.txt"))
        if any(keyword in user_input.lower() for keyword in KEYWORDS["escuelas"]):
            context.append(self.load_file("escuelas.txt"))

        # Add other context files based on keywords
        if any(keyword in user_input.lower() for keyword in KEYWORDS["almacen"]):
            context.append(self.load_file("almaceneras.txt"))
        _colectivas_cargadas = False
        if any(keyword in user_input.lower() for keyword in KEYWORDS["jilguero"]):
            context.append(self.load_file("jilguero.txt"));    _colectivas_cargadas = True
        if any(keyword in user_input.lower() for keyword in KEYWORDS["interislena"]):
            context.append(self.load_file("interislena.txt")); _colectivas_cargadas = True
        if any(keyword in user_input.lower() for keyword in KEYWORDS["lineasdelta"]):
            context.append(self.load_file("lineasdelta.txt")); _colectivas_cargadas = True
        # Si pregunta por horarios pero no nombró ninguna línea, cargar las tres:
        # sin datos el LLM los inventa (pasó con "la colectiva de toro y torito").
        if not _colectivas_cargadas and (colectivas or HORARIOS_RE.search(user_input)):
            for _archivo in ("jilguero.txt", "interislena.txt", "lineasdelta.txt"):
                context.append(self.load_file(_archivo))
        # Tarifas: siempre que se hable de colectivas (se ofrecen) o se pregunte por precios.
        if (_colectivas_cargadas or HORARIOS_RE.search(user_input)
                or re.search(r'\b(tarifas?|precios?|pasajes?|boletos?|colectivas?|lanchas?)\b', user_input.lower())):
            context.append(texto_tarifas())
            context.append("INSTRUCCIÓN: cuando el usuario consulte por lanchas colectivas, mencionale que "
                           "también tenés las tarifas (en /colectivas → «💲 Tarifas»). Si pregunta por precios, usá "
                           "SOLO la tabla de tarifas de arriba e indicá que es la actualización de "
                           "noviembre 2026.")
        if any(keyword in user_input.lower() for keyword in KEYWORDS["activities"]):
            context.append(self.load_file("actividades.txt"))
        if any(keyword in user_input.lower() for keyword in KEYWORDS["deltix"]):
            context.append(self.load_file("deltix.txt"))

        return "\n\n".join(context) if context else "No hay contexto disponible."

    def format_weather_data(self, weather_data):
        """Format weather data into a readable string."""
        try:
            current = weather_data.get('current_weather', {})
            location = current.get('name', 'Desconocido')
            temp = current.get('main', {}).get('temp', 'N/A')
            description = current.get('weather', [{}])[0].get('description', 'N/A')
            return f"Clima actual en {location}: {temp}°C, {description}"
        except Exception as e:
            print(f"Error formatting weather data: {e}")
            return "Información del clima no disponible."

# Historial que se le pasa al modelo. Mismos numeros que la web (web_app.py),
# para que las dos versiones del bot se comporten igual.
HISTORY_MAX_MSGS  = 6    # ultimos 3 intercambios (user+assistant x 3)
HISTORY_MAX_CHARS = 250  # truncar cada mensaje para no inflar el prompt


class LLMClient:
    """Handles interactions with the LLM."""
    def __init__(self, client, retries=3, delay=2):
        self.client = client
        self.retries = retries
        self.delay = delay

    def get_response(self, user_input, context, phone_number):
        """Get a response from the LLM."""
        # Try to load chat history from MySQL — optional, continues without it if it fails
        chat_history = []
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM conversations WHERE name = %s", (phone_number,))
            conversation_id = cursor.fetchone()

            if conversation_id is None:
                print(f"No conversation found for phone: {phone_number}. Creating a new one.")
                conversation_id = create_conversation(phone_number)

            if isinstance(conversation_id, (tuple, list)):
                conversation_id_value = conversation_id[0]
            else:
                conversation_id_value = conversation_id

            # Se pide `role` ademas de `content`, y se devuelve en orden cronologico.
            # Antes traia solo el texto con ORDER BY created_at DESC, asi que el
            # modelo recibia el historial al reves y sin saber que linea era del
            # usuario y cual suya.
            # El desempate por `id` es necesario: created_at tiene resolucion de
            # un segundo y la pregunta y su respuesta suelen caer en el mismo.
            # Se pide una fila extra porque el mensaje que estamos contestando ya
            # quedo guardado y se descarta mas abajo.
            cursor.execute(
                "SELECT role, content FROM chat_history WHERE conversation_id = %s "
                f"ORDER BY created_at DESC, id DESC LIMIT {HISTORY_MAX_MSGS + 1}",
                (conversation_id_value,)
            )
            chat_history = list(reversed(cursor.fetchall()))
        except Exception as e:
            print(f"MySQL unavailable, proceeding without chat history: {e}")

        # El mismo system prompt que la web, más lo propio de Telegram: ver prompt_deltix.py
        system_prompt = prompt_telegram()
        # El historial va como mensajes con su propio rol, no embutido en el prompt,
        # que es como ya lo hace la web. Con el formato anterior ("[('si',),
        # ('/memes',)]") los seguimientos del estilo "y domingos?", "e invierno?" o
        # "eso es alto?" llegaban sin nada que los anclara.
        historial = []
        for role, content in chat_history:
            if not content:
                continue
            historial.append({
                "role": "assistant" if role == "assistant" else "user",
                "content": str(content)[:HISTORY_MAX_CHARS],
            })

        # main2.py guarda el mensaje del usuario al entrar al handler, antes de que
        # llegue hasta aca, asi que la ultima fila del historial es la pregunta que
        # estamos contestando: se saca para no mandarsela dos veces al modelo.
        if (historial and historial[-1]["role"] == "user"
                and historial[-1]["content"] == str(user_input or "")[:HISTORY_MAX_CHARS]):
            historial.pop()

        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(historial[-HISTORY_MAX_MSGS:])
        messages.append({
            "role": "user",
            "content": f"Ultimo mensaje del usuario: {user_input}\n\nContexto:\n{context}",
        })

        for attempt in range(self.retries):
            try:
                response = self.client.chat.completions.create(
                    model="deepseek/deepseek-chat",
                    messages=messages
                )
                return response.choices[0].message.content
            except Exception as e:
                print(f"Attempt {attempt + 1} failed: {e}")
                if attempt == self.retries - 1:
                    raise
                time.sleep(self.delay)

# Public API
def conversation_exists(phone_number):
    """Check if a conversation exists in the database."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id FROM conversations WHERE name = %s", (phone_number,))
        result = cursor.fetchone()
        cursor.close()
        return result[0]
    except Error as err:
        print(f"Error checking conversation: {err}")
        return False

def create_conversation(phone_number="Nueva conversacion"):
    """Create a new conversation in MySQL."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("INSERT INTO conversations (name, created_at) VALUES (%s, NOW())", (phone_number,))
        conn.commit()
        conversation_id = cursor.lastrowid
        cursor.close()
        print(f"Created new conversation with ID: {conversation_id} for phone: {phone_number}")
        return conversation_id
    except Error as err:
        print(f"Error creating conversation: {err}")
        if conn:
            conn.rollback()
        raise

def get_or_create_conversation(phone_number=None):
    """Get an existing conversation or create a new one if invalid."""
    try:
        # If we have a valid conversation_id, use it
        conversation_id = conversation_exists(phone_number)
        if conversation_id: 
            print(f"Using existing conversation ID: {conversation_id} for phone: {phone_number}")
            return conversation_id
    
        else:
            print(f"No existing conversation found for phone: {phone_number}. Creating a new one.")
            conversation_id = create_conversation(phone_number)
            return conversation_id
    except Error as err:
        print(f"Error getting or creating conversation: {err}")
        return None
        
# Lo que contesta get_llm_response cuando falla. main2.py lo compara para
# registrar la interaccion como "llm_error" y no como una respuesta normal.
LLM_MENSAJE_ERROR = "Lo siento, tuve un problema técnico. Por favor, intentá nuevamente en unos momentos."


def get_llm_response(user_input, phone_number=None, extra_context=None):
    """Main function to get a response from the LLM.

    extra_context: texto que va antes del contexto de siempre (por ejemplo, la
    ultima respuesta de lanchas que le dio el bot). Si viene, tambien se cargan
    los horarios de colectivas.
    """
    try:
        context_manager = ContextManager()
        llm_client = LLMClient(openai_client)
        context = context_manager.generate_context(user_input, colectivas=bool(extra_context))
        if extra_context:
            context = extra_context + "\n\n" + context
        response = llm_client.get_response(user_input, context, phone_number)
        return response
    except Exception as e:
        print(f"Error in get_llm_response: {e}")
        return LLM_MENSAJE_ERROR
