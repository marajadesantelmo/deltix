import pandas as pd
import random
import time
import asyncio
from datetime import datetime
from telegram import Update, ReplyKeyboardRemove, KeyboardButton
from telegram import ReplyKeyboardMarkup as _ReplyKeyboardMarkup


def ReplyKeyboardMarkup(keyboard, **opciones):
    """Teclado de respuestas con resize_keyboard=True por defecto. Sin eso Telegram
    lo estira al alto de un teclado común: con pocas filas cada botón queda enorme
    y tapa la conversación en el celular."""
    opciones.setdefault('resize_keyboard', True)
    return _ReplyKeyboardMarkup(keyboard, **opciones)
from telegram.ext import ContextTypes, ConversationHandler
import os
import re
import unicodedata
import smtplib 
from email.message import EmailMessage
from tokens import gmail_token
from interislena_museo import texto_museo
from tarifas_colectivas import texto_tarifas
from paradas_lanchas import parada_en_texto, texto_parada
import aviso_envios
from proximas_lanchas import (RADIO_M as RADIO_LANCHAS, VIGENCIA_UBICACION_MIN, aviso_precision,
                              botones_radio, pide_lanchas_cerca, proximas_lanchas, radio_en_texto,
                              radio_texto, texto_de_resultado, RADIO_MUELLE_M,
                              BOTON_IDA, BOTON_VUELTA, PREGUNTA_SENTIDO, boton_otro_sentido,
                              sentido_del_boton,
                              hay_recorridos_cerca, BOTON_BUSCAR_EN_MAPA,
                              proximas_lanchas_ampliando, resumen_para_registro,
                              texto_vuelta_interislena)
from mapa_lanchas import png as mapa_png
import muelles_telegram as muelles_db
from hora_local import ahora
import mareas_ina
from mareas_frescura import aviso_tabla_vieja, aviso_png_viejo

# Defino paths segun donde se ejecute el bot
if os.path.exists('/home/facundol/deltix/'):
    base_path = '/home/facundol/deltix/'
else:
        base_path = ''

ANSWER_charlar, ANSWER_meme, ANSWER_colaborar, ANSWER_mensajear, ANSWER_informacion, ANSWER_mareas_suscribir, ANSWER_windguru_suscribir, ANSWER_desuscribir, ANSWER_meme2, ANSWER_charlar_windguru, ANSWER_colectivas, ANSWER_jilguero, ANSWER_interislena, ANSWER_lineasdelta, ANSWER_direction, ANSWER_schedule, ANSWER_almacenera_select, ANSWER_hidrografia_suscribir, ANSWER_suscribirme, ANSWER_agenda, ANSWER_nombre_muelle = range(21)


# Paths
user_experience_path = base_path + 'user_experience.csv'
subscribers_mareas_path = base_path + 'subscribers_mareas.csv'
subscribers_windguru_path = base_path + 'subscribers_windguru.csv'
subscribers_hidrografia_path = base_path + 'subscribers_hidrografia.csv' 
marea_image_path = base_path + 'marea.png'
windguru_image_path = base_path + 'windguru.png'
memes_path = base_path + 'memes/'
jilguero_ida_path = base_path + 'colectivas/jilguero_ida.png'
jilguero_vuelta_path = base_path + 'colectivas/jilguero_vuelta.png'
interislena_ida_invierno_path = base_path + 'colectivas/interislena_ida_invierno.png'
interislena_ida_verano_path = base_path + 'colectivas/interislena_ida_verano.png'
interislena_vuelta_invierno_path = base_path + 'colectivas/interislena_vuelta_invierno.png'
interislena_vuelta_verano_path = base_path + 'colectivas/interislena_vuelta_verano.png'
lineas_delta_ida_no_escolar_path = base_path + 'colectivas/lineas_delta_ida_no_escolar.png'
lineas_delta_ida_escolar_path = base_path + 'colectivas/lineas_delta_ida_escolar.png'
lineas_delta_vuelta_no_escolar_path = base_path + 'colectivas/lineas_delta_vuelta_no_escolar.png'
lineas_delta_vuelta_escolar_path = base_path + 'colectivas/lineas_delta_vuelta_escolar.png'
carpinchix_trabajando_path = base_path + 'carpinchix_trabajando.png'
almaceneras_path = base_path + 'rag/almaceneras.txt'
amanita_path = base_path + 'actividades_productos/amanita.png'
alfareria_path = base_path + 'actividades_productos/alfareria.png'
labusqueda_path = base_path + 'actividades_productos/labusqueda.png'    
canaveral_path = base_path + 'actividades_productos/canaveralkayaks.png'
charco_masajes_path = base_path + 'actividades_productos/charco_masajes.png'
familia_islena_path = base_path + 'actividades_productos/familia_islena_flyer.jpg'
mimbre_chiricote_path = base_path + 'actividades_productos/mimbre.png'
familia_islena_path1 = base_path + 'actividades_productos/familia_islena.jpg'
familia_islena_path2 = base_path + 'actividades_productos/familia_islena2.jpg'
frutales_path       = base_path + 'actividades_productos/frutales.png'
dulceras_path       = base_path + 'actividades_productos/dulceras1.jpeg'
vivero_path         = base_path + 'actividades_productos/vivero_isleno.jpeg'
nahuel_path         = base_path + 'actividades_productos/nahuel.jpeg'
aguariba_path       = base_path + 'actividades_productos/aguariba.png'
yoga_path           = base_path + 'actividades_productos/yoga_con_lau.png'
fletes_path         = base_path + 'actividades_productos/flete1.jpeg'
vita_path           = base_path + 'actividades_productos/viajes.jpeg'
oscart_path         = base_path + 'actividades_productos/viajes2.jpeg'
lena_path           = base_path + 'actividades_productos/gabi_lena.jpeg'

user_experience = pd.read_csv(user_experience_path)

def update_user_experience(user_id, option):
    global user_experience
    timestamp_col = f'timestamp_{option}'
    q_col = f'q_{option}'

    if user_id in user_experience['User ID'].values:
        user_experience.loc[user_experience['User ID'] == user_id, timestamp_col] = ahora().strftime('%d-%m-%Y %H:%M')
        current = user_experience.loc[user_experience['User ID'] == user_id, q_col].values[0]
        current = 0 if pd.isna(current) else int(current)
        user_experience.loc[user_experience['User ID'] == user_id, q_col] = current + 1
        user_experience.to_csv(user_experience_path, index=False)

def generate_main_menu():
    '''
    Genera el menu principal
    Ese menu se ejecuta desde las funciones /start, /start2 y /menu

    /charlar e /informacion siguen andando pero no se ofrecen: lo que contaban
    (quién es Deltix, qué envíos hace, quién lo hizo) lo responde la IA con
    rag/deltix.txt.
    '''
    return ("- <b>/mareas </b>   <i> pronóstico de mareas del INA: gráfico y niveles ⚓</i>\n"
            "- <b>/windguru </b>   <i> clima y vientos por windgurú</i>\n"
            "- <b>/colectivas </b>   <i> info de lanchas colectivas 🕑</i>\n"
            "- <b>/agenda </b>   <i> agenda del río 🌿</i>\n"
            "- <b>/almaceneras </b>   <i> lanchas almaceneras 🚤</i>\n"
            "- <b>/memes </b>   <i> los memes más divertidos de la isla 🤣</i>\n"
            "- <b>/suscribirme </b>   <i> suscribirte a mis envíos 🦉</i>\n"
            "- <b>/desuscribirme </b>   <i> darte de baja de mis envíos 🦉</i>\n"
            "- <b>/colaborar </b>   <i> hacer sugerencias o aportar</i>\n")

main_menu_keyboard = ReplyKeyboardMarkup([["/windguru", "/mareas", "/agenda"],
                                          ["/colectivas", "/almaceneras", "/memes"],
                                          ["/colaborar", "/suscribirme", "/desuscribirme"]])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario comienza por /start
    '''
    global user_experience
    chat_id = update.effective_chat.id
    user = update.effective_user

    if user.id not in user_experience['User ID'].values:
        user_info = {
            "User ID": update.message.from_user.id,
            "Username": update.message.from_user.username,
            "First Name": update.message.from_user.first_name,
            "Last Name": update.message.from_user.last_name,
            "first_interaction": ahora().strftime('%d-%m-%Y %H:%M'),
            "suscr_windguru_ofrecida": None,
            "suscr_marea_ofrecida": None,
            "q_mareas": 0,
            "timestamp_mareas": None,
            "q_windguru": 0,
            "timestamp_windguru": None,
            "q_colectivas": 0,
            "timestamp_colectivas": None,
            "q_memes": 0,
            "timestamp_memes": None,
            "q_charlar": 0,
            "timestamp_charlar": None,
            "q_informacion": 0,
            "timestamp_informacion": None,
            "q_colaborar": 0,
            "timestamp_colaborar": None,
            "q_desuscribirme": 0,
            "timestamp_desuscribirme": None,
            "q_mensajear": 0,
            "timestamp_mensajear": None
        }
        user_experience = pd.concat([user_experience, pd.DataFrame([user_info])], ignore_index=True)
        user_experience.to_csv(user_experience_path, index=False)

    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=(f"Hola {update.effective_user.first_name}! soy Deltix, el bot del humedal &#128057"),
        parse_mode='HTML')
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=("En qué te puedo ayudar? Elegí alguna actividad para continuar:\n "),
        parse_mode='HTML')
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=generate_main_menu(),
        parse_mode='HTML',
        reply_markup=main_menu_keyboard)

async def start2(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el bot no entiende respuesta del usuario
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    responses = [
        "upss.. perdón! estaba distraído chapoteando en el pantanix &#129439 No entendí lo que dijiste",
        "upsss... no entendí eso",
        "Hmm... eso no lo entendí bien",
        "Perdón, no capté eso. Itentemos de vuelta"
    ]
    response = random.choice(responses)
    time.sleep(2)
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=response,
        parse_mode='HTML'
    )
    time.sleep(2)
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=("En qué te puedo ayudar? Elegí alguna actividad para continuar:\n "),
        parse_mode='HTML'
    )
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=generate_main_menu(),
        parse_mode='HTML',
        reply_markup=main_menu_keyboard
    )

async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario pide el menu
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=generate_main_menu(),
        parse_mode='HTML',
        reply_markup=main_menu_keyboard)

AGENDA_KEYBOARD = ReplyKeyboardMarkup([
    ["Amanita", "Alfarería"],
    ["La Búsqueda", "Kayaks"],
    ["Masajes", "Familia Isleña"],
    ["Mimbre", "Frutales"],
    ["Dulceras", "Vivero"],
    ["Nahuel", "Aguariba"],
    ["Leña", "Agua"],
    ["Sublinor", "Yoga"],
    ["Igarapé Delta", "Fletes"],
    ["Viajes Vita", "Óscar T"],
    ["Electricista", "Globo Rojo"],
], one_time_keyboard=True, resize_keyboard=True)

async def agenda_rio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''Muestra el menú de la Agenda del Río con teclado de selección.'''
    await context.tracked_reply(
        "🌿 <b>Agenda del Río</b>\n\n¿Qué actividad o servicio te interesa?",
        parse_mode='HTML',
        reply_markup=AGENDA_KEYBOARD,
    )
    return ANSWER_agenda

async def answer_agenda(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''Responde con info + flyer según la actividad elegida.'''
    chat_id = update.effective_chat.id
    t = update.message.text.lower()

    async def _photo_msg(path, text):
        await context.tracked_photo(chat_id, open(path, "rb"))
        await context.tracked_send(chat_id, text=text, parse_mode='HTML')

    if 'amanita' in t:
        await _photo_msg(amanita_path,
            "<b>Amanita — Canoa Isleña</b>\n\n"
            "<i>Paseos por el Delta del Paraná</i>\n"
            "<i>Con Guía Bilingüe (opcional)</i>\n"
            "<i>Servicio puerta a puerta (opcional)</i>\n\n"
            "instagram.com/amanitaturismodelta\n"
            "📞 1169959272")
    elif 'alfarería' in t or 'alfareria' in t:
        await _photo_msg(alfareria_path,
            "<b>Kutral Alfarería</b>\n\n"
            "<i>Encuentros con el barro</i>\n"
            "<i>Talleres de alfarería</i>\n"
            "<i>Experimentación y creación con arcilla</i>\n\n"
            "instagram.com/kutralalfareria")
    elif 'búsqueda' in t or 'busqueda' in t:
        await _photo_msg(labusqueda_path,
            "<b>La Búsqueda</b>\n\n"
            "<i>Espacio para encuentros y ceremonias</i>\n"
            "<i>Hostal en el Delta</i>\n"
            "<i>Conexión con la naturaleza</i>\n\n"
            "instagram.com/labusqueda_cabanadelta\n"
            "📞 1150459556")
    elif 'kayak' in t:
        await _photo_msg(canaveral_path,
            "<b>Cañaveral Kayaks</b>\n\n"
            "<i>Excursiones en Kayak</i>\n"
            "<i>Paseos con guía</i>\n"
            "<i>Remadas nocturnas</i>\n\n"
            "linktr.ee/canaveralkayaks\n"
            "📞 1126961274")
    elif 'masaje' in t:
        await _photo_msg(charco_masajes_path,
            "<b>Masaje Thai</b>\n\n"
            "<i>en el Tres Bocas</i>\n"
            "@estecharco\n"
            "📞 1122541171")
    elif 'familia' in t:
        await _photo_msg(familia_islena_path,
            "<b>La Familia Isleña</b>\n\n"
            "<i>Alimentos dietéticos, nutritivos y a buen precio</i>\n"
            "Harinas, arroces, lentejas, porotos, frutos secos y más\n"
            "Repartos a tu muelle con envíos gratis todas las semanas\n\n"
            "Pedidos al WhatsApp de Jorge (Piojo): 📞 11 3046-6301")
    elif 'mimbre' in t:
        await _photo_msg(mimbre_chiricote_path,
            "<b>Mimbre del Chiricote</b>\n\n"
            "<i>Cestería botánica</i>\n"
            "<i>Canastas, objetos y obras tejidas con plantas</i>\n\n"
            "Clases individuales y grupales · Asesorías · Residencias\n\n"
            "@mimbre.del.chiricote · 📞 1159749127")
    elif 'frutal' in t:
        await _photo_msg(frutales_path,
            "<b>Planta Frutales</b>\n\n"
            "Venta de plantas cítricas para islas y amarras\n"
            "Limoneros, Mandarinas, Naranjas, Kinotos, Pomelos y más\n\n"
            "📞 116 369 0177")
    elif 'dulcera' in t:
        await _photo_msg(dulceras_path,
            "<b>Dulceras del Río</b>\n\n"
            "Productos dulces y repostería artesanal\n"
            "Entregas los jueves en Amarras Hugo del Carril\n\n"
            "@dulcerasdelrio · 📞 11 5525 3829")
    elif 'vivero' in t:
        await _photo_msg(vivero_path,
            "<b>Vivero Isleño — Cooperativa Igarapé Delta</b>\n\n"
            "\"Hacer huerta es terapia\"\n"
            "Tierra Fértil y Compost Orgánico\n"
            "Entrega en tu muelle — Zona Correa y San Antonio\n\n"
            "📞 1159233663")
    elif 'nahuel' in t:
        await _photo_msg(nahuel_path,
            "<b>Nahuel Servicios</b>\n\n"
            "Trabajos para tu hogar y terreno en el Delta\n"
            "· Poda en altura · Zanjas y movimiento de tierra\n"
            "· Carpintería: decks, torres de agua, estructuras\n"
            "· Limpieza de terrenos\n\n"
            "📞 11 5349 2653")
    elif 'aguariba' in t:
        await _photo_msg(aguariba_path,
            "<b>Aguariba Anfibia</b>\n\n"
            "Producción agroecológica del Delta\n"
            "Pedidos hasta el lunes 22hs para entrega el miércoles\n"
            "40% de reintegro con CUENTA DNI 💳\n\n"
            "aguaribaanfibia.com.ar · @aguaribaanfibia")
    elif 'leña' in t or 'lena' in t:
        await _photo_msg(lena_path,
            "<b>Leña a tu Muelle — Gabriel</b>\n\n"
            "Bolsas tamaño salamandra (10-12 kg)\n"
            "· Quebracho Colorado · Ligustro · Sauce\n"
            "· Maderitas para prender\n"
            "Compra mínima: 5 bolsas\n\n"
            "📞 1564584445")
    elif 'agua' in t:
        await context.tracked_send(chat_id,
            "<b>Agua a tu Muelle</b>\n\n"
            "Reparto de agua potable en bidones de 10 litros a tu muelle\n\n"
            "@gabygallo_gil · 📞 1164584445",
            parse_mode='HTML')
    elif 'sublinor' in t:
        await context.tracked_send(chat_id,
            "<b>Sublinor Gráfica</b>\n\n"
            "Imprenta en Acassuso y en el Delta del Tigre\n"
            "Rompecabezas, posavasos, papelería, merchandising\n\n"
            "@sublinorgrafica · sublinorgrafica@gmail.com",
            parse_mode='HTML')
    elif 'yoga' in t:
        await _photo_msg(yoga_path,
            "<b>Yoga con Lau</b>\n\n"
            "Clases de Yoga Iyengar en la isla para adultxs\n"
            "No se necesita experiencia previa\n\n"
            "📅 Lunes 10 a 11:30hs\n"
            "📅 Jueves 16:30 a 18hs\n"
            "📍 Cabañas Mayuwausi — Arroyo Reyes\n\n"
            "@lau_g_yoga · 📞 1130614215")
    elif 'igarapé' in t or 'igarape' in t:
        await context.tracked_send(chat_id,
            "<b>Igarapé Delta</b>\n\n"
            "Excursiones de Navegación, Senderismo, Canotaje y Turismo Rural\n"
            "Naturaleza · Cultura · Aventura — Delta Salvaje\n"
            "Guía Local Isleño Naturalista\n\n"
            "@igarapedelta · 📞 1159233663",
            parse_mode='HTML')
    elif 'flete' in t:
        await _photo_msg(fletes_path,
            "<b>Fletes Marea Express</b>\n\n"
            "Fletes en lancha, transporte seguro por agua\n"
            "Cargas de todo tipo: materiales, herramientas, mercadería\n"
            "Zonas rurales, islas y barrios ribereños\n\n"
            "📞 1168803724")
    elif 'vita' in t:
        await _photo_msg(vita_path,
            "<b>Viajes y Fletes Vita</b>\n\n"
            "Viajes y fletes en lancha por el Delta del Paraná\n\n"
            "Claudio: 📞 1162564547\n"
            "Valeria: 📞 1163044895")
    elif 'óscar' in t or 'oscar' in t:
        await _photo_msg(oscart_path,
            "<b>Óscar T — Traslados y Paseos</b>\n\n"
            "Viajes, traslados y paseos las 24 horas\n"
            "Base en Arroyo Espera, Delta del Paraná\n\n"
            "📞 1165012823 / 1131761412")
    elif 'globo rojo' in t:
        await context.tracked_send(chat_id,
            "🛒 <b>Proveeduría Globo Rojo</b>\n\n"
            "Almacén de ramos generales en el Río Carapachay\n"
            "Venta de carbón, leña, nafta y gas YPF\n\n"
            "📍 Río Carapachay km 1200 — Muelle Globo Rojo\n\n"
            "📞 1125512762 / 1125773931",
            parse_mode='HTML')
    elif 'electricista' in t:
        await context.tracked_send(chat_id,
            "⚡ <b>Electricista — Gonzalo</b>\n\n"
            "Trabajos eléctricos monofásicos y trifásicos\n"
            "Venta e instalación de kits fotovoltaicos\n"
            "Electricidad naval · Mantenimiento eléctrico\n"
            "🕐 Urgencias 24hs\n\n"
            "📞 +54 9 11 3642-5680",
            parse_mode='HTML')
    else:
        await context.tracked_reply(
            "No encontré esa actividad. Usá el teclado para elegir 👇",
            reply_markup=AGENDA_KEYBOARD,
        )
        return ANSWER_agenda

    return ConversationHandler.END

async def amanita(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario pide información de Amanita
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    
    await context.tracked_photo(chat_id, open(amanita_path, "rb"))
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=(
            "<b>Experiencias en Canoa Isleña</b>\n\n"
            "<i>Paseos por el Delta del Paraná</i>\n"
            "<i>Con Guía Bilingüe (opcional)</i>\n"
            "<i>Servicio puerta a puerta (opcional)</i>\n\n"
            "instagram.com/amanitaturismodelta\n"
            "Contacto: 1169959272"
        ),
        parse_mode='HTML')
    return ConversationHandler.END

async def alfareria(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario pide información de Kutral alfarería
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user    
    await context.tracked_photo(chat_id, open(alfareria_path, "rb"))
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=(
            "<b>Kutral Alfarería</b>\n\n"
            "<i>Encuentros con el barro</i>\n"
            "<i>Talleres de alfarería</i>\n"
            "<i>Experimentación y creación con arcilla</i>\n\n"
            "instagram.com/kutralalfareria\n"
        ),
        parse_mode='HTML')
    return ConversationHandler.END

async def labusqueda(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario pide información de La Búsqueda
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    await context.tracked_photo(chat_id, open(labusqueda_path, "rb"))
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=(
            "<b>La Búsqueda</b>\n\n"
            "<i>Espacio para encuentros y ceremonias</i>\n"
            "<i>Hostal en el Delta</i>\n"
            "<i>Conexión con la naturaleza</i>\n\n"
            "instagram.com/labusqueda_cabanadelta\n"
            "Contacto: 1150459556"
        ),
        parse_mode='HTML')
    return ConversationHandler.END

async def canaveralkayaks(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario pide información de Cañanveral Kayaks
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    await context.tracked_photo(chat_id, open(canaveral_path, "rb"))
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=(
            "<b>Cañaveral Kayaks</b>\n\n"
            "<i>Excursiones en Kayak</i>\n"
            "<i>Paseos con guía</i>\n"
            "<i>Remadas nocturnas</i>\n\n"
            "linktr.ee/canaveralkayaks\n"
            "Contacto: 1126961274"
        ),
        parse_mode='HTML')
    return ConversationHandler.END

async def charco_masajes(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario pide información de Charco Masajes
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    await context.tracked_photo(chat_id, open(charco_masajes_path, "rb"))
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=(
            "<b>Masaje Thai</b>\n\n"
            "<i>en el Tres Bocas</i>\n"
            "@estecharco\n"
            "Contacto: 1122541171"
        ),
        parse_mode='HTML')
    return ConversationHandler.END

async def familia_islena(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario pide información de Familia Isleña
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    await context.tracked_photo(chat_id, open(familia_islena_path, "rb"))
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=(
            "<b>La Familia Isleña</b>\n\n"
            "<i>Alimentos dietética, nutritivos y a buen precio</i>\n"
            "Harinas, arroces, lentejas, porotos, frutos secos y más!\n"
            "Repartos a tu muelle con envíos gratis todas las semanas\n"
            "Pedidos al WhatsApp de Jorge (Piojo): 11 3046-6301"
        ),
        parse_mode='HTML')
    time.sleep(3)
    await context.tracked_photo(chat_id, open(familia_islena_path1, "rb"))
    await context.tracked_photo(chat_id, open(familia_islena_path2, "rb"))
    return ConversationHandler.END

async def mimbre_del_chiricote(update: Update, context: ContextTypes.DEFAULT_TYPE)-> None:
    '''
    Respuesta cuando el usuario pide información de Mimbre del Chiricote
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    await context.tracked_photo(chat_id, open(mimbre_chiricote_path, "rb"))
    await context.tracked_send(
        chat_id=update.effective_chat.id,
        text=(
            "<b>Mimbre del Chiricote</b>\n\n"
            "<i>Cestería botánica</i>\n"
            "<i>Canastas, objetos y obras tejidas con plantas</i>\n\n"
            "Clases individuales y grupales\n"
            "Asesorías · Residencias\n\n"
            "@mimbre.del.chiricote\n"
            "Contacto: 1159749127"
        ),
        parse_mode='HTML')
    return ConversationHandler.END

async def charlar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    '''
    1era respuesta para el comando /charlar
    La idea de esta respuesta es que el bot vaya llevando al usuario por todas
    sus funcionalidades (falta mejorarlo)
    '''
    chat_id = update.effective_chat.id
    user = update.effective_user
    update_user_experience(user.id, 'charlar')
    await context.tracked_reply("Soy un bot en desarrollo. Puedo mandarte una vez por día el pronóstico de mareas del INA y del clima de WindGurú. ¿Querés recibir el pronóstico de mareas de San Fernando todos los días?",
    reply_markup=ReplyKeyboardMarkup([["Si", "No"]], one_time_keyboard=True, input_field_placeholder="Si o No?"))
    return ANSWER_charlar

async def answer_charlar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    2da respuesta para el comando /charlar
    Suscribe al usuario a pronostico de mareas y luego le pregunta si quiere
    ver memes
    '''
    user_response = update.message.text.lower()
    chat_id=update.effective_chat.id
    subscribers_mareas = pd.read_csv(subscribers_mareas_path)
    if user_response == 'si':
        chat_id = update.effective_chat.id
        user = update.effective_user
        #Chequeo si ya está suscrito
        user_id = update.message.from_user.id
        if user_id in subscribers_mareas['User ID'].values:
            await context.tracked_reply(
                "Me parece que ya estabas suscriptx vos! Igual te voy a estar enviando los reportes todos los días. Ahí te mando el reporte actual"
            )
            await context.tracked_photo(chat_id, open(marea_image_path, "rb"))
            time.sleep(5)
            await context.tracked_reply(
                "También te puedo mandar todos los días una captura de pantalla del pronóstico de Windgurú para la zona de las islas. Querés?",
                reply_markup=ReplyKeyboardMarkup([["Si", "No"]], one_time_keyboard=True, input_field_placeholder="Si o No?"))
            return ANSWER_charlar_windguru

        #Si no está suscrito lo subo a la lista
        else:
            user_info = {"User ID": [update.message.from_user.id],
                        "Username": [update.message.from_user.username],
                        "First Name": [update.message.from_user.first_name],
                        "Last Name": [update.message.from_user.last_name],}
            user_df = pd.DataFrame(user_info)
            subscribers_mareas = pd.concat([subscribers_mareas, user_df], ignore_index=True)
            subscribers_mareas.to_csv(subscribers_mareas_path, index=False)
            await context.tracked_reply(
                "¡Gracias por suscribirte! Voy a intentar mandarte el pronóstico de mareas una vez al día. A veces fallo porque dependo de que me ande la internet isleña")
            await context.tracked_reply(
                "Te mando ahora el último pronóstico que tengo...",
            )
            await context.tracked_photo(chat_id, open(marea_image_path, "rb"))
            time.sleep(5)
            await context.tracked_reply(
                "También te puedo mandar todos los días una captura de pantalla del pronóstico de Windgurú para la zona de las islas. Querés?",
                reply_markup=ReplyKeyboardMarkup([["Si", "No"]], one_time_keyboard=True, input_field_placeholder="Si o No?"))
            return ANSWER_charlar_windguru

    if user_response == 'no':
        await context.tracked_reply(
            "Bueno... otra cosa que puedo ofrecerte es mandarte todos los días una captura de pantalla del pronóstico de Windgurú para la zona de las islas. Querés?",
        reply_markup=ReplyKeyboardMarkup([["Si", "No"]], one_time_keyboard=True, input_field_placeholder="Si o No?"))
        return ANSWER_charlar_windguru

async def charlar_windguru(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_response = update.message.text.lower()
    if user_response == 'si':
        subscribers_windguru = pd.read_csv(subscribers_windguru_path)
        chat_id = update.effective_chat.id
        user = update.effective_user

        # Check if the user is already subscribed
        user_id = update.message.from_user.id
        if user_id in subscribers_windguru['User ID'].values:
            await context.tracked_reply("Creo que ya estabas suscritx a los pronósticos de Windguru... ¡Te los seguiré enviando todos los días! Siemmpre y cuando wired.com me lo permita &#129315 ",
                                            parse_mode='HTML')
        else:
            user_info = {"User ID": [update.message.from_user.id],
                        "Username": [update.message.from_user.username],
                        "First Name": [update.message.from_user.first_name],
                        "Last Name": [update.message.from_user.last_name],}
            user_df = pd.DataFrame(user_info)
            subscribers_windguru = pd.concat([subscribers_windguru, user_df], ignore_index=True)
            subscribers_windguru.to_csv(subscribers_windguru_path, index=False)
            await context.tracked_reply("Ya te anoté!!! aiiii... tengo unas ganas de verme unos memes &#128057 Vemos uno?", parse_mode='HTML')
            return ANSWER_meme
    elif user_response == 'no':
        await context.tracked_reply("Bueno... otra cosa que puedo ofrecerte es un meme de la isla.. querés?")
        return ANSWER_meme

async def mareas(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        '''
        Envia el pronostico de mareas cuando el usuario elige /mareas
        Luego le ofrece suscripcion
        '''
        global user_experience
        user = update.effective_user
        chat_id=update.effective_chat.id
        update_user_experience(user.id, 'mareas')
        if random.random() < 1/3:
            await context.tracked_reply(f"Ya te busco el informe del INA {update.effective_user.first_name}")
            await context.tracked_photo(chat_id, open(carpinchix_trabajando_path, "rb"))
            time.sleep(3)
        await context.tracked_reply("Acá tenés el informe de mareas")
        await context.tracked_photo(chat_id, open(marea_image_path, "rb"))
        # El gráfico trae la curva; el texto, los niveles de la tabla que el INA
        # dibuja al costado (ver mareas_ina.py), con la referencia baja/normal/alta.
        _texto = mareas_ina.texto(html=True)
        if _texto:
            await context.tracked_reply(_texto, parse_mode='HTML')
        _aviso_tabla = aviso_tabla_vieja()
        if _aviso_tabla:
            await context.tracked_reply(_aviso_tabla)
        _aviso_png = aviso_png_viejo()
        if _aviso_png:
            await context.tracked_reply("⚠️ Ojo: " + _aviso_png)
        time.sleep(4)
        if user.id in user_experience['User ID'][user_experience['suscr_marea_ofrecida'].isna()].values:
            await context.tracked_reply("Querés suscribirte para recibir esto todos los días?",
            reply_markup=ReplyKeyboardMarkup(
                [["Si", "No"]], one_time_keyboard=True, input_field_placeholder="Si o No?"
            ),)
            user_experience.loc[user_experience['User ID'] == user.id, 'suscr_marea_ofrecida'] =  ahora().strftime('%d-%m-%Y %H:%M')
            user_experience.to_csv(user_experience_path, index=False)
            return ANSWER_mareas_suscribir
        else:
            await avisar_envio_mareas(update, context)
            return ConversationHandler.END


def _dias_que_pidio_mareas(user_id):
    """Días en que el usuario pidió /mareas, según tg_interactions.csv (sobrevive a
    los reinicios del bot, a diferencia de user_data)."""
    try:
        log = pd.read_csv(base_path + 'tg_interactions.csv', usecols=['timestamp', 'user_id', 'response_type'],
                          dtype={'user_id': str}, on_bad_lines='skip')
    except Exception:
        return []
    log = log[(log['user_id'] == str(user_id)) & (log['response_type'] == 'mareas')]
    return [pd.Timestamp(t).date() for t in pd.to_datetime(log['timestamp'], errors='coerce', format='mixed').dropna()]


def _suscripto_a_mareas(user_id):
    for ruta in (subscribers_mareas_path, subscribers_hidrografia_path):
        try:
            if user_id in pd.read_csv(ruta)['User ID'].values:
                return True
        except Exception:
            pass
    return False


async def avisar_envio_mareas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A quien pide mucho /mareas sin estar suscripto: que existe el envío diario.
    Una vez por día como mucho. Ver aviso_envios.py."""
    user_id = update.effective_user.id
    hoy = ahora().date()
    if context.user_data.get('aviso_envio_mareas') == hoy.isoformat():
        return False
    # El pedido de ahora todavía no está en el log: se suma a mano
    dias = _dias_que_pidio_mareas(user_id) + [hoy]
    if not aviso_envios.pide_mucho(dias, hoy) or _suscripto_a_mareas(user_id):
        return False
    context.user_data['aviso_envio_mareas'] = hoy.isoformat()
    await context.tracked_reply(aviso_envios.TEXTO_TELEGRAM)
    return True


async def windguru(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        '''
        Envia el pronostico de windguru cuando el usuario elige /windguru
        Luego le ofrece suscripcion
        '''
        global user_experience
        user = update.effective_user
        chat_id=update.effective_chat.id
        update_user_experience(user.id, 'windguru')
        await context.tracked_reply("Ahí te mando el pronóstico de windguru")
        await context.tracked_photo(chat_id, open(windguru_image_path, "rb"))
        time.sleep(4)
        if user.id in user_experience['User ID'][user_experience['suscr_windguru_ofrecida'].isna()].values:
            await context.tracked_reply("Querés suscribirte para recibir esto todos los días?",
            reply_markup=ReplyKeyboardMarkup(
                [["Si", "No"]], one_time_keyboard=True, input_field_placeholder="Si o No?"
            ),)
            user_experience.loc[user_experience['User ID'] == user.id, 'suscr_windguru_ofrecida'] =  ahora().strftime('%d-%m-%Y %H:%M')
            user_experience.to_csv(user_experience_path, index=False)
            return ANSWER_windguru_suscribir
        else:
            return ConversationHandler.END

async def hidrografia_suscribir_directo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Suscripcion directa
    '''
    subscribers_hidrografia = pd.read_csv(subscribers_hidrografia_path)
    chat_id = update.effective_chat.id
    user = update.effective_user

    #Chequeo si ya está suscrito
    user_id = update.message.from_user.id
    if user_id in subscribers_hidrografia['User ID'].values:
        await context.tracked_reply("Me parece que ya estabas suscriptx vos! Igual te voy a estar enviando el pronóstico de mareas en texto todos los días")
    #Si no está suscrito lo subo a la lista
    else:
        user_info = {"User ID": [update.message.from_user.id],
                    "Username": [update.message.from_user.username],
                    "First Name": [update.message.from_user.first_name],
                    "Last Name": [update.message.from_user.last_name],}
        user_df = pd.DataFrame(user_info)
        subscribers_hidrografia = pd.concat([subscribers_hidrografia, user_df], ignore_index=True)
        subscribers_hidrografia.to_csv(subscribers_hidrografia_path, index=False)
        await context.tracked_reply("¡Gracias por suscribirte! Voy a intentar mandarte el pronóstico de mareas en texto (con los niveles del agua) una vez al día.")
    return ConversationHandler.END

async def mareas_suscribir_directo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Funcion para obtener respuesta si/no de suscripcion a mareas y realizar
    la suscripción
    '''
    subscribers_mareas = pd.read_csv(subscribers_mareas_path)
    chat_id = update.effective_chat.id
    user = update.effective_user
    #Chequeo si ya está suscrito
    user_id = update.message.from_user.id
    if user_id in subscribers_mareas['User ID'].values:
        await context.tracked_reply("Me parece que ya estabas suscriptx vos! Igual te voy a estar enviando los reportes todos los días")
    #Si no está suscrito lo subo a la lista
    else:
        user_info = {"User ID": [update.message.from_user.id],
                    "Username": [update.message.from_user.username],
                    "First Name": [update.message.from_user.first_name],
                    "Last Name": [update.message.from_user.last_name],}
        user_df = pd.DataFrame(user_info)
        subscribers_mareas = pd.concat([subscribers_mareas, user_df], ignore_index=True)
        subscribers_mareas.to_csv(subscribers_mareas_path, index=False)
        await context.tracked_reply("¡Gracias por suscribirte! Voy a intentar mandarte el pronóstico de mareas una vez al día. A veces fallo porque dependende de que me ande la internet isleña")
    return ConversationHandler.END


async def windguru_suscribir_directo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    subscribers_windguru = pd.read_csv(subscribers_windguru_path)
    chat_id = update.effective_chat.id
    user = update.effective_user

    # Check if the user is already subscribed
    user_id = update.message.from_user.id
    if user_id in subscribers_windguru['User ID'].values:
        await context.tracked_reply("Ya estás suscrito a los pronósticos de Windguru. ¡Te los seguiré enviando todos los días!")
    else:
        user_info = {"User ID": [update.message.from_user.id],
                    "Username": [update.message.from_user.username],
                    "First Name": [update.message.from_user.first_name],
                    "Last Name": [update.message.from_user.last_name],}
        user_df = pd.DataFrame(user_info)
        subscribers_windguru = pd.concat([subscribers_windguru, user_df], ignore_index=True)
        subscribers_windguru.to_csv(subscribers_windguru_path, index=False)
        await context.tracked_reply("¡Gracias por suscribirte! Te enviaré el pronóstico de Windguru una vez al día.")
    return ConversationHandler.END


async def mareas_suscribir(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Funcion para obtener respuesta si/no de suscripcion a mareas y realizar
    la suscripción
    '''
    user_response = update.message.text.lower()
    if user_response == 'si':
        subscribers_mareas = pd.read_csv(subscribers_mareas_path)
        chat_id = update.effective_chat.id
        user = update.effective_user
        #Chequeo si ya está suscrito
        user_id = update.message.from_user.id
        if user_id in subscribers_mareas['User ID'].values:
            await context.tracked_reply("Me parece que ya estabas suscriptx vos! Igual te voy a estar enviando los reportes todos los días")
        #Si no está suscrito lo subo a la lista
        else:
            user_info = {"User ID": [update.message.from_user.id],
                        "Username": [update.message.from_user.username],
                        "First Name": [update.message.from_user.first_name],
                        "Last Name": [update.message.from_user.last_name],}
            user_df = pd.DataFrame(user_info)
            subscribers_mareas = pd.concat([subscribers_mareas, user_df], ignore_index=True)
            subscribers_mareas.to_csv(subscribers_mareas_path, index=False)
            await context.tracked_reply("¡Gracias por suscribirte! Voy a intentar mandarte el pronóstico de mareas una vez al día. A veces fallo porque dependende de que me ande la internet isleña")
        return ConversationHandler.END
    if user_response == 'no':
        await context.tracked_reply("Bueno dale! avisame si necesitás algo más")
        await context.tracked_send(
            chat_id=update.effective_chat.id,
            text=generate_main_menu(),
            parse_mode='HTML',
            reply_markup=main_menu_keyboard)

async def windguru_suscribir(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_response = update.message.text.lower()
    if user_response == 'si':
        subscribers_windguru = pd.read_csv(subscribers_windguru_path)
        chat_id = update.effective_chat.id
        user = update.effective_user

        # Check if the user is already subscribed
        user_id = update.message.from_user.id
        if user_id in subscribers_windguru['User ID'].values:
            await context.tracked_reply("Ya estás suscrito a los pronósticos de Windguru. ¡Te los seguiré enviando todos los días!")
        else:
            user_info = {"User ID": [update.message.from_user.id],
                        "Username": [update.message.from_user.username],
                        "First Name": [update.message.from_user.first_name],
                        "Last Name": [update.message.from_user.last_name],}
            user_df = pd.DataFrame(user_info)
            subscribers_windguru = pd.concat([subscribers_windguru, user_df], ignore_index=True)
            subscribers_windguru.to_csv(subscribers_windguru_path, index=False)
            await context.tracked_reply("¡Gracias por suscribirte! Te enviaré el pronóstico de Windguru una vez al día.")
        return ConversationHandler.END
    elif user_response == 'no':
        await context.tracked_reply("Entendido. Si cambias de opinión, siempre puedes suscribirte más tarde. ¿Hay algo más en lo que te pueda ayudar?")
        return ConversationHandler.END

async def memes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        '''
        Respuesta cuando el usuario pide directamente memes por comando /memes
        '''
        user = update.effective_user
        chat_id=update.effective_chat.id
        #update_user_experience(user.id, 'memes')
        await context.tracked_send(chat_id, "...me encantan los memes islenials &#128514 Te mando uno.",
                                        parse_mode='HTML')
        numero = random.randint(1, 56)
        await context.tracked_photo(chat_id, open(f"{memes_path}{numero}.png", "rb"))
        time.sleep(6)
        await context.tracked_send(chat_id, "Buenísimo, no? Son de la página Memes Islenials. Te recomiendo que la sigas en las redes",)
        await context.tracked_send(chat_id, "Querés otro meme?")
        return ANSWER_meme

async def answer_meme(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        '''Envía otro meme tras el primero (respuesta afirmativa).'''
        chat_id = update.effective_chat.id
        numero = random.randint(1, 56)
        await context.tracked_photo(chat_id, open(f"{memes_path}{numero}.png", "rb"))
        await context.tracked_send(chat_id, "Uno más?")
        return ANSWER_meme2

async def answer_meme2(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        '''Envía otro meme (respuesta afirmativa en ronda 2+).'''
        chat_id = update.effective_chat.id
        numero = random.randint(1, 56)
        await context.tracked_photo(chat_id, open(f"{memes_path}{numero}.png", "rb"))
        time.sleep(5)
        await context.tracked_send(chat_id, "Te mando otro?")
        return ANSWER_meme

async def answer_meme_fallback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        '''Salida amigable del flujo de memes para cualquier respuesta no afirmativa.'''
        await context.tracked_reply(
            "Ok! 🦦 Si necesitás algo del Delta, preguntame cuando quieras.",
            reply_markup=main_menu_keyboard)
        return ConversationHandler.END

async def desuscribirme(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    chat_id = update.effective_chat.id
    update_user_experience(user.id, 'desuscribirme')

    reply_markup = ReplyKeyboardMarkup([["Mareas", "Mareas en texto", "Windguru"]], one_time_keyboard=True, input_field_placeholder="¿A cuál envío quieres desuscribirte?")
    await context.tracked_reply("¿A cuál envío quieres desuscribirte: Mareas (el gráfico), Mareas en texto o Windguru?", reply_markup=reply_markup)

    return ANSWER_desuscribir

# El envío "Hidrografía" se llama "Mareas en texto" desde el 24/12: ya no trae datos
# de Hidrografía Naval sino el texto de la tabla del INA. Los suscriptos siguen en
# subscribers_hidrografia.csv, y "hidrografia" escrito a mano sigue valiendo.
ENVIO_TEXTO = "Mareas en texto"


def eleccion_envio(texto):
    """'Mareas en texto' / 'hidrografía' -> 'texto'; 'Mareas' -> 'mareas'; 'Windguru' -> 'windguru'."""
    t = normalizar_colectiva(texto)
    if t in ('mareas en texto', 'marea en texto', 'texto', 'hidrografia'):
        return 'texto'
    if t in ('mareas', 'marea', 'mareas grafico', 'grafico'):
        return 'mareas'
    if t == 'windguru':
        return 'windguru'
    return None


async def answer_desuscribir(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_response = eleccion_envio(update.message.text)
    if user_response == "mareas":
        subscribers_mareas = pd.read_csv(subscribers_mareas_path)
        user_id = update.message.from_user.id

        if user_id in subscribers_mareas['User ID'].values:
            subscribers_mareas = subscribers_mareas[~subscribers_mareas['User ID'].eq(user_id)]
            subscribers_mareas.to_csv(subscribers_mareas_path, index=False)
            await context.tracked_reply("Te has desuscrito con éxito del pronóstico de mareas. Si deseas desuscribirte de otro servicio o realizar otra acción, decime nomas")
        else:
            await context.tracked_reply("No estabas suscrito previamente al pronóstico de mareas. Si deseas desuscribirte de otro servicio o realizar otra acción, decime nomas")
    elif user_response == "windguru":
        subscribers_windguru = pd.read_csv(subscribers_windguru_path)
        user_id = update.message.from_user.id

        if user_id in subscribers_windguru['User ID'].values:
            subscribers_windguru = subscribers_windguru[~subscribers_windguru['User ID'].eq(user_id)]
            subscribers_windguru.to_csv(subscribers_windguru_path, index=False)
            await context.tracked_reply("Te has desuscrito con éxito del pronóstico de Windguru. Si deseas desuscribirte de otro servicio o realizar otra acción, decime nomas")
        else:
            await context.tracked_reply("No estabas suscrito previamente al pronóstico de Windguru. Si deseas desuscribirte de otro servicio o realizar otra acción, decime nomas")
    elif user_response == "texto":
        subscribers_hidrografia = pd.read_csv(subscribers_hidrografia_path)
        user_id = update.message.from_user.id

        if user_id in subscribers_hidrografia['User ID'].values:
            subscribers_hidrografia = subscribers_hidrografia[~subscribers_hidrografia['User ID'].eq(user_id)]
            subscribers_hidrografia.to_csv(subscribers_hidrografia_path, index=False)
            await context.tracked_reply("Te has desuscrito con éxito del pronóstico de mareas en texto. Si deseas desuscribirte de otro servicio o realizar otra acción, decime nomas")
        else:
            await context.tracked_reply("No estabas suscrito previamente al pronóstico de mareas en texto. Si deseas desuscribirte de otro servicio o realizar otra acción, decime nomas")
    else:
        await context.tracked_reply("No comprendí tu elección. Por favor, selecciona 'Mareas', 'Mareas en texto' o 'Windguru' para desuscribirte.")
        return ANSWER_desuscribir

    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Cierra la conversación cuando el usuario usa /cancel
    '''
    await context.tracked_reply(
        "Chauuu! Hablamos!", reply_markup=ReplyKeyboardRemove()
    )
    return ConversationHandler.END


async def colaborar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Respuesta para cuando se usa el comando /colaborar
    '''
    await context.tracked_reply("Qué bueno que quieras colaborar con Deltix &#128149",
                                    parse_mode='HTML')
    time.sleep(1)
    await context.tracked_reply("Podés ayudar mandando algún comentario o sugerencia a Facu, que es mi desarrollador. O también podés darnos una ayudita monetaria para posteriores desarrollos y poder pagar un servidor. Si llegamos a juntar suficiente dinero voy a poder funcionar las 24hs todos los días durante todo el año",
                                    parse_mode='HTML')
    await context.tracked_reply("Qué querés hacer?",
    reply_markup=ReplyKeyboardMarkup(
        [["Mensajear", "Aportar"]], one_time_keyboard=True, input_field_placeholder="Mensajear o Aportar??"
    ),)
    return ANSWER_colaborar


async def mensaje_trigger(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Respuesta cuando el usuario quiere mandar un mensaje al desarrollador
    Luego hay que dirigirlo a la funcion mensajear para que el mensaje se mande
    '''
    await context.tracked_reply(
        "Escribí el mensaje y yo se lo reenvío al equipo Deltix\n"
        "(escribí /cancel para cancelar)",
        parse_mode='HTML')
    return ANSWER_mensajear

def _send_email_sync(body):
    """Synchronous helper to send email — called via asyncio.to_thread."""
    message = EmailMessage()
    message['From'] = "marajadesantelmo@gmail.com"
    message['To'] = "marajadesantelmo@gmail.com"
    message['Subject'] = "Mensaje de deltix"
    message.set_content(body)
    server = smtplib.SMTP("smtp.gmail.com", 587)
    server.starttls()
    server.login("marajadesantelmo@gmail.com", gmail_token)
    server.send_message(message)
    server.quit()

async def mensajear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Envia mensaje por mail a Facu
    '''
    user = update.message.from_user
    message_text = update.message.text
    body = f'Mensaje de {user.first_name}: {message_text}'
    try:
        update_user_experience(user.id, 'mensajear')
        await asyncio.to_thread(_send_email_sync, body)
        await context.tracked_reply('Mensaje enviado con éxito. ¡Gracias!')
    except Exception as e:
        print(f"Error en mensajear(): {e}")
        await context.tracked_reply(
            'Ups, hubo un problema al enviar tu mensaje. '
            'Por favor intentá de nuevo más tarde o contactanos por instagram.com/deltix_bot'
        )
    return ConversationHandler.END

async def answer_colaborar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Respuesta a interacción por medio de /colaborar que dirige al usuario a
    mensajear o a colaborar economicamente
    '''
    user_response = update.message.text.lower()
    if user_response == 'mensajear':
        await context.tracked_reply("Escribí el mensaje y yo se lo reenvío al desarrollador", parse_mode='HTML')
        return ANSWER_mensajear
    if user_response == 'aportar':
        user = update.effective_user
        chat_id=update.effective_chat.id
        await context.tracked_reply("Muchas gracias por pensar en aportar &#128591 Nos viene muy bien para poder seguir dedicándole tiempo a Deltix y hacer que crezca este proyecto", parse_mode='HTML')
        await context.tracked_reply("Podés aportar por medio de la página cafecito:", parse_mode='HTML')
        await context.tracked_reply("<a href='https://cafecito.app/deltix' rel='noopener' target='_blank' > 'Entrá a este enlace para hacer tu aporte'  </a>",
                                        parse_mode='HTML')
        return ConversationHandler.END

async def informacion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Respuesta al comando /informacion
    '''
    await context.tracked_reply('Te cuento un poco de mí! Soy un bot en desarrollo que tiene como objetivo ayudar a quienes habitamos en la isla, principalmente en la 1era sección')
    await context.tracked_reply('Mis primeras funcionalidades son mandar el reporte de mareas del Instituto Nacional del Agua y el pronóstico del clima de WindGurú. Si te suscribís, lo vas a recibir todos los días. Hace poquito que también mando horarios de lanchas colectivas')
    time.sleep(3)
    await context.tracked_reply('En el futuro espero sumar más funcionalidades, como enviar info con notas de interés y eventos de la isla a quienes quieran, o armar un sistema automático de avisos de voy-y-vuelvo para compartir viajes en botes desde y hacia la isla')
    await context.tracked_reply('Pero bueno, vamos de a poquito. Soy un proyecto que recién empieza y hacemos todo a pulmón... querés saber más?',
    reply_markup=ReplyKeyboardMarkup(
        [["Si", "No"]], one_time_keyboard=True, input_field_placeholder="Si o No?"
    ),)
    return ANSWER_informacion

async def answer_informacion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Respuesta a si quiere saber más el usuario en /informacion
    '''
    user_response = update.message.text.lower()
    if user_response == 'si':
        await context.tracked_reply("Estoy desarrollado en código python por Facu, vecino de 1era sección de la isla, y Felipe. Los diseños tan lindos están hechos por Eli. Si querés decirles algo los podés mensajear. Se aceptan mensajitos de aliento, sugerencias o cualquier comentario :) También les podés pedir que te desarrollen un bot para tu emprendimiento...",
                                        parse_mode='HTML',
                                        reply_markup=ReplyKeyboardMarkup(
                                            [["/mensajear", "/colaborar", "/menu"], ["/charlar", "/mareas", "/memes"]],
                                            one_time_keyboard=True,
                                            input_field_placeholder="querés hacer otra cosa?")
                                        )
        return ConversationHandler.END
    if user_response == 'no':
        await context.tracked_reply("okisss... igual no había mucho más para contar tampocoo",
                                        parse_mode='HTML',
                                        reply_markup=ReplyKeyboardMarkup(
                                            [["/mensajear", "/colaborar", "/menu"], ["/charlar", "/mareas", "/memes"]],
                                            one_time_keyboard=True,
                                            input_field_placeholder="qué querés hacer?")
                                        )
        return ConversationHandler.END


async def timeout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Se ejecuta cuando una conversación expira por inactividad (10 minutos).
    Resetea el estado del usuario al menú principal.
    '''
    if update.message:
        await context.tracked_reply(
            "La conversación expiró por inactividad. Escribí /menu para continuar.",
            reply_markup=main_menu_keyboard
        )
    return ConversationHandler.END

async def de_nada(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Respuesta a agradecimiento por parte del usuario
    '''
    await context.tracked_reply("De nada! es un placer a ayudar a lxs humanos que visitan el humedal  &#128057\n",
                                     parse_mode='HTML')
    return ConversationHandler.END


TIP_TARIFAS = "💲 Las tarifas de las lanchas colectivas están en /colectivas → «💲 Tarifas»"


# ── Atajo a la última consulta de colectivas ─────────────────────────────────
# El que viaja siempre por el mismo lado repetía los tres pasos (/colectivas →
# empresa → ida/vuelta) cada vez que quería ver el horario. Ahora la última
# consulta vuelve como primer botón del teclado y el horario queda a un tap,
# igual que en la web.
#
# Se guarda en un CSV propio y no en context.user_data porque eso se pierde
# cuando el bot reinicia, y la gente vuelve a consultar días después.
colectivas_ultima_path = base_path + 'colectivas_ultima.csv'
# Quiénes ya vieron la explicación del cálculo por muelle (un user_id por línea,
# sin ubicaciones): la primera vez el bot cuenta qué va a hacer, como en la web.
colectivas_intro_path = base_path + 'colectivas_intro_vista.txt'

# Las consultas que se pueden contestar completas. La clave es la etiqueta: lo
# que dice el botón y lo que queda guardado. Son las combinaciones que ofrece el
# flujo de Telegram, que no son las mismas que las de la web: de Interisleña acá
# hay ida de verano, ida de invierno, la vuelta a Tigre (de invierno, en texto: ver
# texto_vuelta_interislena en proximas_lanchas.py) y el Museo.
CONSULTAS_COLECTIVAS = {
    'Jilguero ida':                   {'linea': 'jilguero', 'direccion': 'ida'},
    'Jilguero vuelta':                {'linea': 'jilguero', 'direccion': 'vuelta'},
    'Interisleña verano':             {'linea': 'interislena', 'temporada': 'verano'},
    'Interisleña invierno':           {'linea': 'interislena', 'temporada': 'invierno'},
    'Interisleña vuelta':             {'linea': 'interislena', 'vuelta': True},
    'Museo Sarmiento':                {'linea': 'interislena', 'museo': True},
    'Lineas Delta ida escolar':       {'linea': 'lineasdelta', 'direccion': 'ida', 'epoca': 'escolar'},
    'Lineas Delta ida no escolar':    {'linea': 'lineasdelta', 'direccion': 'ida', 'epoca': 'no escolar'},
    'Lineas Delta vuelta escolar':    {'linea': 'lineasdelta', 'direccion': 'vuelta', 'epoca': 'escolar'},
    'Lineas Delta vuelta no escolar': {'linea': 'lineasdelta', 'direccion': 'vuelta', 'epoca': 'no escolar'},
}

LINEAS_DELTA_FOTOS = {
    ('ida', 'escolar'):       lineas_delta_ida_escolar_path,
    ('ida', 'no escolar'):    lineas_delta_ida_no_escolar_path,
    ('vuelta', 'escolar'):    lineas_delta_vuelta_escolar_path,
    ('vuelta', 'no escolar'): lineas_delta_vuelta_no_escolar_path,
}


def normalizar_colectiva(texto):
    """'🔁 Interisleña invierno' -> 'interislena invierno'.

    Minúsculas, sin acentos, sin emojis ni signos: así el botón de repetir, que
    lleva el 🔁 adelante, y lo mismo escrito a mano caen en el mismo lugar.
    """
    t = unicodedata.normalize('NFD', (texto or '').lower())
    t = t.encode('ascii', 'ignore').decode('ascii')
    return ' '.join(re.sub('[^a-z0-9 ]+', ' ', t).split())


ETIQUETAS_COLECTIVAS = {normalizar_colectiva(e): e for e in CONSULTAS_COLECTIVAS}
# Cómo pide la gente la vuelta ("horario interisleña hacia continente", "regreso a Tigre")
# ('tigre' no: "interisleña desde tigre" es la ida)
PALABRAS_VUELTA = {'vuelta', 'volver', 'regreso', 'regresar', 'continente'}


def parsear_colectiva(texto):
    """Consulta completa en un solo mensaje -> etiqueta, o None si falta un dato.

    Cubre el botón de repetir y también lo escrito a mano ("jilguero vuelta",
    "lineas delta ida escolar"). Se exige la combinación completa: "interisleña"
    sola devuelve None y el flujo pregunta verano o invierno como siempre, en vez
    de adivinar por el usuario.

    Las palabras se buscan enteras y no como substring, que 'ida' aparece adentro
    de "comida" y de "salida".
    """
    t = normalizar_colectiva(texto)
    if t in ETIQUETAS_COLECTIVAS:
        return ETIQUETAS_COLECTIVAS[t]
    palabras = t.split()

    # El Museo primero: su cartel trae ida y vuelta, así que "interisleña museo
    # vuelta" es el Museo. "Sarmiento" solo va después de la vuelta porque también es
    # el río: "interisleña hacia continente por el sarmiento" pide la vuelta.
    if 'museo' in palabras:
        return 'Museo Sarmiento'

    if 'interislena' in palabras and (set(palabras) & PALABRAS_VUELTA):
        return 'Interisleña vuelta'

    if 'sarmiento' in palabras:
        return 'Museo Sarmiento'

    if 'jilguero' in palabras:
        if 'ida' in palabras or 'isla' in palabras:
            return 'Jilguero ida'
        if 'vuelta' in palabras or 'tigre' in palabras:
            return 'Jilguero vuelta'
        return None

    if 'interislena' in palabras:
        if 'invierno' in palabras:
            return 'Interisleña invierno'
        if 'verano' in palabras:
            return 'Interisleña verano'
        return None

    if 'lineas delta' in t or 'lineasdelta' in palabras:
        if 'ida' in palabras:
            direccion = 'ida'
        elif 'vuelta' in palabras:
            direccion = 'vuelta'
        else:
            return None
        if 'no escolar' in t:
            return 'Lineas Delta %s no escolar' % direccion
        if 'escolar' in palabras:
            return 'Lineas Delta %s escolar' % direccion
        return None

    return None


def ultima_colectiva(user_id):
    """Etiqueta de la última consulta del usuario, o None si no hay.

    Si la etiqueta guardada ya no existe (porque cambiaron las opciones) se
    ignora: mejor no ofrecer el atajo que ofrecer un botón que no contesta nada.
    """
    try:
        if not os.path.exists(colectivas_ultima_path):
            return None
        df = pd.read_csv(colectivas_ultima_path)
        filas = df[df['user_id'].astype(str) == str(user_id)]
        if filas.empty:
            return None
        etiqueta = str(filas.iloc[-1]['consulta'])
        return etiqueta if etiqueta in CONSULTAS_COLECTIVAS else None
    except Exception as e:
        print(f"No se pudo leer la ultima consulta de colectivas: {e}")
        return None


def guardar_ultima_colectiva(user_id, etiqueta):
    """Deja una sola fila por usuario, con su última consulta."""
    try:
        if os.path.exists(colectivas_ultima_path):
            df = pd.read_csv(colectivas_ultima_path)
            df = df[df['user_id'].astype(str) != str(user_id)]
        else:
            df = pd.DataFrame(columns=['user_id', 'consulta', 'timestamp'])
        fila = pd.DataFrame([{'user_id': user_id, 'consulta': etiqueta,
                              'timestamp': ahora().strftime('%d-%m-%Y %H:%M')}])
        pd.concat([df, fila], ignore_index=True).to_csv(colectivas_ultima_path, index=False)
    except Exception as e:
        print(f"No se pudo guardar la ultima consulta de colectivas: {e}")


def _teclado_fin_colectiva():
    """Después de una tabla: el cálculo por muelle a un toque, y volver.

    Antes las tablas cerraban con el menú principal y el cálculo por muelle quedaba
    escondido en /colectivas: la gente que veía una tabla y quería saber a qué hora
    pasaba por su muelle escribía "calcular horario interisleña" y no lo encontraba.
    """
    return ReplyKeyboardMarkup([[KeyboardButton(BOTON_LANCHAS_CERCA, request_location=True)],
                                ["/colectivas", "/menu"]], one_time_keyboard=True)


async def responder_parada_escrita(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"Arroyo espera", "rama negra": qué lanchas pasan hoy por ahí. None si no es una parada.

    En el historial del 9 al 23/12 alguien escribió "Arroyo espera" con el menú de
    Interisleña abierto, recibió "Perdón, no entendí" y recorrió el menú cuatro veces
    sin encontrarlo. Ver paradas_lanchas.py.
    """
    parada = parada_en_texto(update.message.text if update.message else '')
    if not parada:
        return None
    texto = texto_parada(parada, html=True)
    await context.tracked_reply(texto, parse_mode='HTML', reply_markup=_teclado_fin_colectiva())
    return texto


# Respuesta suelta a un paso del menú, con la conversación ya cerrada (se reinició
# el bot o pasaron los 10 minutos): "No escolar" solo puede ser Líneas Delta e
# "Invierno" solo Interisleña. Se ofrecen las consultas completas, que contesta
# FILTRO_COLECTIVA_COMPLETA sin depender del estado.
_SUELTAS_TELEGRAM = {
    'escolar': ('Líneas Delta, época escolar 📚 ¿Ida o vuelta?',
                ['Lineas Delta ida escolar', 'Lineas Delta vuelta escolar']),
    'no escolar': ('Líneas Delta, época no escolar 🏖️ ¿Ida o vuelta?',
                   ['Lineas Delta ida no escolar', 'Lineas Delta vuelta no escolar']),
    'invierno': ('Interisleña ⛵ ¿Ida (invierno) o vuelta a Tigre?',
                 ['Interisleña invierno', 'Interisleña vuelta']),
    'verano': ('Interisleña ⛵ ¿Ida (verano) o vuelta a Tigre?',
               ['Interisleña verano', 'Interisleña vuelta']),
}


async def responder_paso_suelto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"No escolar" o "Invierno" sin el paso anterior: botones con la consulta completa."""
    t = normalizar_colectiva(update.message.text if update.message else '')
    t = re.sub(r'^(epoca|periodo|temporada) ', '', t)
    if t not in _SUELTAS_TELEGRAM:
        return None
    texto, botones = _SUELTAS_TELEGRAM[t]
    await context.tracked_reply(texto, reply_markup=ReplyKeyboardMarkup(
        [botones], one_time_keyboard=True, input_field_placeholder="Ida o vuelta"))
    return texto


TIP_CALCULAR = "📍 ¿A qué hora pasa por tu muelle? Tocá «%s» y te lo calculo."


def recordar_respuesta_lanchas(context, texto):
    """Guarda la última respuesta de lanchas, para las preguntas de seguimiento al LLM."""
    try:
        context.user_data['ultimo_lanchas'] = {'cuando': time.time(), 'texto': texto}
    except Exception:
        pass


# Preguntas de seguimiento a una respuesta de lanchas: "no hay una a las 6 am?",
# "y más tarde?", "la siguiente?". Sobre el texto normalizado.
_SEGUIMIENTO_RE = re.compile(
    r'\b(hay|otra|otro|antes|despues|tarde|temprano|siguiente|proxima|ultima|primera|'
    r'sale|pasa|llega|horario|hora|vuelta|ida)\b|\ba las\b|\b\d{1,2}(:\d\d)?\s*(am|pm|hs|h)?\b')
SEGUIMIENTO_MIN = 30


def contexto_seguimiento_lanchas(context, texto):
    """Contexto extra para el LLM si el mensaje sigue a una respuesta de lanchas, o None."""
    try:
        u = context.user_data.get('ultimo_lanchas')
    except Exception:
        return None
    if not u or time.time() - u['cuando'] > SEGUIMIENTO_MIN * 60:
        return None
    if not _SEGUIMIENTO_RE.search(normalizar_colectiva(texto)):
        return None
    return ("ÚLTIMA RESPUESTA DE LANCHAS QUE LE DIO DELTIX A ESTA PERSONA (hace "
            f"{int((time.time() - u['cuando']) // 60)} min). Su mensaje es probablemente una pregunta "
            "sobre esto; contestá con los horarios de abajo, sin inventar ninguno:\n" + u['texto'])


async def responder_colectiva(update: Update, context: ContextTypes.DEFAULT_TYPE, etiqueta) -> int:
    """Respuesta final de una consulta de colectivas, y la guarda para la próxima.

    Es el único lugar donde se arma, así que los tres pasos del flujo, el botón
    de repetir y el mensaje escrito de una dan exactamente lo mismo.
    """
    chat_id = update.effective_chat.id
    consulta = CONSULTAS_COLECTIVAS[etiqueta]
    guardar_ultima_colectiva(update.effective_user.id, etiqueta)

    if consulta.get('museo'):
        await context.tracked_send(chat_id, texto_museo(html=True), parse_mode='HTML')
        time.sleep(1)
        await context.tracked_send(
            chat_id,
            "Si ves que hay algún horario incorrecto o información a corregir, no dudes en mandarle un mensajito al equipo Deltix\n\n"
            + TIP_TARIFAS + "\n\n" + TIP_CALCULAR % BOTON_LANCHAS_CERCA,
            reply_markup=_teclado_fin_colectiva())
        recordar_respuesta_lanchas(context, texto_museo())
        return ConversationHandler.END

    if consulta.get('vuelta'):
        texto = texto_vuelta_interislena(html=True)
        await context.tracked_send(chat_id, texto, parse_mode='HTML')
        await context.tracked_send(
            chat_id, f"Siempre recomiendo llamar antes a la empresa porque los horarios suelen cambiar. "
            f"El teléfono es 4749-0900\n\n{TIP_TARIFAS}\n\n" + TIP_CALCULAR % BOTON_LANCHAS_CERCA,
            reply_markup=_teclado_fin_colectiva())
        recordar_respuesta_lanchas(context, texto_vuelta_interislena())
        return ConversationHandler.END

    if consulta['linea'] == 'jilguero':
        sentido = 'ida a la isla' if consulta['direccion'] == 'ida' else 'vuelta a Tigre'
        foto = jilguero_ida_path if consulta['direccion'] == 'ida' else jilguero_vuelta_path
        await context.tracked_send(chat_id, f"Estos son los horarios de {sentido} de Jilguero. Si ves que hay algún horario incorrecto o información a corregir, no dudes en mandarle un mensajito al equipo Deltix")
        await context.tracked_photo(chat_id, open(foto, "rb"))
        time.sleep(1)
        await context.tracked_send(chat_id, f"Siempre recomiendo llamar antes a la empresa porque los horarios suelen cambiar. El teléfono es 4749-0987\n\n{TIP_TARIFAS}\n\n" + TIP_CALCULAR % BOTON_LANCHAS_CERCA,
                           reply_markup=_teclado_fin_colectiva())
        recordar_respuesta_lanchas(context, f"Le mostré la tabla (imagen) de {sentido} de Jilguero.")
        return ConversationHandler.END

    if consulta['linea'] == 'interislena':
        temporada = consulta['temporada']
        foto = interislena_ida_invierno_path if temporada == 'invierno' else interislena_ida_verano_path
        await context.tracked_photo(chat_id, open(foto, "rb"))
        await context.tracked_send(chat_id, f"Estos son los horarios de {temporada} de Interisleña. Si ves que hay algún horario incorrecto o información a corregir, no dudes en mandarle un mensajito al equipo Deltix")
        time.sleep(1)
        await context.tracked_send(chat_id, f"Siempre recomiendo llamar antes a la empresa porque los horarios suelen cambiar. El teléfono es 4749-0900\n\n{TIP_TARIFAS}\n\n" + TIP_CALCULAR % BOTON_LANCHAS_CERCA,
                           reply_markup=_teclado_fin_colectiva())
        recordar_respuesta_lanchas(context, f"Le mostré la tabla (imagen) de ida a la isla de {temporada} de Interisleña.")
        return ConversationHandler.END

    # Lineas Delta
    sentido = 'ida a la isla' if consulta['direccion'] == 'ida' else 'vuelta a tigre'
    await context.tracked_reply(f"Estos son los horarios de {sentido} en época {consulta['epoca']}.")
    await context.tracked_photo(
        chat_id, open(LINEAS_DELTA_FOTOS[(consulta['direccion'], consulta['epoca'])], "rb"))
    await context.tracked_send(chat_id, TIP_TARIFAS + "\n\n" + TIP_CALCULAR % BOTON_LANCHAS_CERCA,
                               reply_markup=_teclado_fin_colectiva())
    recordar_respuesta_lanchas(context, f"Le mostré la tabla (imagen) de Líneas Delta, {sentido}, época {consulta['epoca']}.")
    return ConversationHandler.END


# ── Calcular horario en que pasa por mi muelle (antes "Lanchas cerca de mí") ──
# Con el botón "📍 Calcular horario en que pasa por mi muelle" la persona comparte su ubicación (Telegram
# la pide con un botón propio) y el bot contesta qué lanchas pasan cerca y a qué
# hora más o menos, según el día y la temporada (ver proximas_lanchas.py).
# Los botones "📏 Ampliar a 1 km" recalculan con un radio más grande usando la
# última ubicación, si no tiene más de 10 minutos. La respuesta son los horarios;
# el mapa sale solo si se toca "🗺️ Mapa".
#
# Las coordenadas de la ubicación quedan solo en memoria (context.user_data). La
# respuesta, como todas las del bot, va con tracked_reply y queda en el historial
# de chats de MySQL (con el río y el nombre del muelle, no las coordenadas).
# Mismo texto que en la web. Empieza con 📍 porque así lo reconoce FILTRO_PIDE_LANCHAS_CERCA
# en los clientes que mandan el botón como texto.
BOTON_LANCHAS_CERCA = "📍 Calcular horario en que pasa por mi muelle"
BOTON_COMPARTIR_UBICACION = "📍 Compartir mi ubicación"
BOTON_LANCHAS_ACTUALIZAR = "📍 Actualizar ubicación"
# Antes de calcular, Deltix pregunta para dónde va: cada respuesta muestra un solo
# sentido. El sentido elegido vale VIGENCIA_UBICACION_MIN minutos desde la última
# respuesta; entrar de nuevo por el menú o por /colectivas lo vuelve a preguntar.
BOTON_LANCHAS_MAPA = "🗺️ Mapa"
BOTON_MIS_MUELLES = "⭐ Mis muelles"
BOTON_GUARDAR_MUELLE = "⭐ Guardar como mi muelle"
PREFIJO_BORRAR_MUELLE = "🗑️ Borrar "
BOTON_BORRAR_TODOS = "🗑️ Borrar todos mis muelles"
TITULO_TABLAS_FLUVIAL = "Horarios de salida y llegada a la Fluvial de Tigre"
INTRO_CALCULAR = "Te voy a calcular a qué horario aproximadamente debería pasar alguna lancha por tu muelle 🚤"


def _primera_vez_calcular(user_id):
    """True la primera vez que este usuario usa el cálculo por muelle, y lo anota."""
    if user_id is None:
        return False
    try:
        vistos = set()
        if os.path.exists(colectivas_intro_path):
            with open(colectivas_intro_path, encoding='utf-8') as f:
                vistos = {linea.strip() for linea in f}
        if str(user_id) in vistos:
            return False
        with open(colectivas_intro_path, 'a', encoding='utf-8') as f:
            f.write(f"{user_id}\n")
        return True
    except Exception as e:
        print(f"No se pudo leer o anotar la explicación del cálculo por muelle: {e}")
        return False


def _teclado_pedir_ubicacion(guardados=None):
    """Botón para compartir la ubicación y, si hay, los muelles guardados. Sin muelles,
    la alternativa de marcarlo en el mapa: hubo quien eligió el sentido, no estaba en
    el muelle y nunca mandó la ubicación."""
    filas = [[KeyboardButton(BOTON_COMPARTIR_UBICACION, request_location=True)]]
    filas += _filas_muelles(guardados or []) or [[BOTON_BUSCAR_EN_MAPA]]
    filas.append(["/colectivas", "/menu"])
    return ReplyKeyboardMarkup(filas, one_time_keyboard=True, input_field_placeholder="Compartí tu ubicación")


def _teclado_sentido():
    return ReplyKeyboardMarkup([[BOTON_IDA, BOTON_VUELTA], ["/colectivas", "/menu"]],
                               one_time_keyboard=True, input_field_placeholder="Para dónde vas")


def _sentido_vigente(context):
    """'ida' o 'vuelta' si se eligió hace poco; si no, None."""
    s = context.user_data.get('lanchas_sentido')
    if s and time.time() - s['cuando'] <= VIGENCIA_UBICACION_MIN * 60:
        return s['sentido']
    return None


def _ubicacion_vigente(context):
    """La última ubicación si sirve todavía: la de un muelle guardado no vence."""
    u = context.user_data.get('lanchas_ubicacion')
    if u and (u.get('muelle') or time.time() - u['cuando'] <= VIGENCIA_UBICACION_MIN * 60):
        return u
    return None


def _teclado_lanchas(r, con_mapa, desde_muelle=False, ofrecer_guardar=False, ofrecer_buscar=False):
    """Botones después de una respuesta: guardar muelle o buscarlo en el mapa (si se
    ofrece), mapa (si hay lanchas), radio, actualizar y volver."""
    filas = [[BOTON_GUARDAR_MUELLE]] if ofrecer_guardar else []
    filas += [[BOTON_BUSCAR_EN_MAPA]] if ofrecer_buscar else []
    # Mapa y radios son botones cortos: van juntos en una fila para que el teclado
    # no tape la respuesta en el celular
    base = RADIO_MUELLE_M if desde_muelle else RADIO_LANCHAS
    if r.get('ampliado_desde'):
        base = r['radio_m']     # a 200 m no había nada: "Volver a 200 m" no sirve
    cortos = [BOTON_LANCHAS_MAPA] if con_mapa and r['pasadas'] else []
    cortos += botones_radio(r['radio_m'], r['rio'] is not None, base=base)
    if cortos:
        filas.append(cortos)
    # Desde un muelle la alternativa es el GPS; desde el GPS, volver a tomarlo
    filas.append([KeyboardButton(BOTON_COMPARTIR_UBICACION if desde_muelle else BOTON_LANCHAS_ACTUALIZAR,
                                 request_location=True)])
    # El otro sentido, en la misma fila que volver
    filas.append(boton_otro_sentido(r.get('sentido')) + ["/colectivas", "/menu"])
    return ReplyKeyboardMarkup(filas, one_time_keyboard=True,
                               input_field_placeholder="Mapa, ampliar, actualizar o volver")


async def lanchas_pedir_ubicacion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Entrada al cálculo por muelle escrita (/cerca, "hay lanchas cerca mío?") o el
    botón del menú cuando llega como texto: pide la ubicación. Para dónde va se
    pregunta después, cuando llega la ubicación (ver lanchas_cerca).

    En /colectivas el botón pide la ubicación de una (request_location): en el
    celular no pasa por acá. En Telegram de computadora los botones de ubicación
    llegan como texto: ahí se explica cómo mandarla.
    '''
    texto = (update.message.text or '').strip()
    if texto in (BOTON_COMPARTIR_UBICACION, BOTON_LANCHAS_ACTUALIZAR):
        return await _pedir_ubicacion(update, context)
    context.user_data.pop('lanchas_sentido', None)
    context.user_data.pop('lanchas_ubicacion', None)
    usuario = update.effective_user.id if update.effective_user else None
    intro = INTRO_CALCULAR + "\n\n" if _primera_vez_calcular(usuario) else ""
    return await _pedir_ubicacion(update, context, intro)


async def _pedir_ubicacion(update: Update, context: ContextTypes.DEFAULT_TYPE, intro="") -> int:
    guardados = (await asyncio.to_thread(muelles_db.listar, update.effective_user.id)
                 if update.effective_user else None) or []
    o_muelle = " o elegí uno de tus muelles 📌" if guardados else ""
    await context.tracked_reply(
        intro + f"📍 Tocá «{BOTON_COMPARTIR_UBICACION}» y aceptá compartirla{o_muelle}. La uso para esta "
        f"respuesta y no la guardo, salvo que después me pidas guardarla en «{BOTON_MIS_MUELLES}».\n\n"
        "Si no estás en el muelle, o el botón no aparece (en Telegram de computadora, por "
        "ejemplo), mandá la ubicación con el clip 📎 → Ubicación y mové el alfiler hasta el muelle.",
        reply_markup=_teclado_pedir_ubicacion(guardados))
    return ConversationHandler.END


async def lanchas_sentido(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Botones "🏝️ De Tigre a la isla" / "🏙️ De la isla a Tigre": calcula si ya hay
    ubicación (o muelle), y si no la pide
    '''
    sentido = sentido_del_boton(update.message.text) or 'ida'
    context.user_data['lanchas_sentido'] = {'sentido': sentido, 'cuando': time.time()}
    if _ubicacion_vigente(context):
        return await _responder_lanchas_cerca(update, context)
    context.user_data.pop('lanchas_ubicacion', None)
    return await _pedir_ubicacion(update, context)


async def _responder_lanchas_cerca(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    u = context.user_data['lanchas_ubicacion']
    muelle = u.get('muelle')          # nombre del muelle favorito, o None si es el GPS
    # Desde un muelle el radio arranca más chico (como en la web) y se recuerda aparte
    # del que se eligió para el GPS.
    clave_radio = 'lanchas_radio_muelle' if muelle else 'lanchas_radio'
    # Si la persona no eligió un radio, desde un muelle se amplía solo cuando a 200 m
    # no aparece ningún recorrido (ver proximas_lanchas_ampliando)
    ampliar = bool(muelle) and clave_radio not in context.user_data
    radio = context.user_data.get(clave_radio, RADIO_MUELLE_M if muelle else RADIO_LANCHAS)
    # El cálculo recorre unos miles de puntos: en otro hilo, para no frenar al bot.
    sentido = (context.user_data.get('lanchas_sentido') or {}).get('sentido')
    if sentido:      # el sentido sigue valiendo mientras la persona consulta
        context.user_data['lanchas_sentido']['cuando'] = time.time()
    calcular = proximas_lanchas_ampliando if ampliar else proximas_lanchas
    r = await asyncio.to_thread(calcular, u['lat'], u['lon'],
                                momento=update.message.date, radio_m=radio, sentido=sentido)
    texto = texto_de_resultado(r, muelle=muelle) + aviso_precision(u['precision'])
    context.user_data['lanchas_resultado'] = r       # para dibujar el mapa si lo pide
    recordar_respuesta_lanchas(context, texto)
    # Para el log: separa "no hay recorrido cerca" de "no pasan lanchas"
    context.registro = (f"[lanchas cerca · {'muelle favorito · ' if muelle else ''}"
                        f"{sentido or 'ida y vuelta'} · {resumen_para_registro(r)}]")

    # Después de un cálculo con el GPS: si ese lugar no es ya uno de sus muelles,
    # se ofrece guardarlo para la próxima. Si la base no responde, no se ofrece.
    ofrecer = buscar = False
    if not muelle and update.effective_user:
        guardados = await asyncio.to_thread(muelles_db.listar, update.effective_user.id)
        ofrecer = (guardados is not None and len(guardados) < muelles_db.MAX_MUELLES
                   and not muelles_db.cerca_de_alguno(guardados, u['lat'], u['lon'], RADIO_MUELLE_M))
        # Sin recorridos de colectivas a menos de 1 km no tiene sentido guardar este
        # lugar: se ofrece marcar el muelle a mano en el mapa de Telegram.
        if ofrecer and not await asyncio.to_thread(hay_recorridos_cerca, u['lat'], u['lon']):
            ofrecer, buscar = False, True
    if buscar:
        context.user_data.pop('muelle_para_guardar', None)
        texto += ("\n\n🤔 Por donde estás no pasa ninguna lancha colectiva a menos de 1 km. "
                  f"¿Tu muelle está en otro lado? Tocá «{BOTON_BUSCAR_EN_MAPA}» y te explico cómo marcarlo.")
    elif ofrecer:
        context.user_data['muelle_para_guardar'] = {'lat': u['lat'], 'lon': u['lon']}
        texto += (f"\n\n⭐ ¿Querés guardar esta ubicación en «{BOTON_MIS_MUELLES}»? Así la próxima "
                  f"vez lo calculo directo para tu muelle, sin compartir la ubicación. "
                  f"Tocá «{BOTON_GUARDAR_MUELLE}».")
    else:
        context.user_data.pop('muelle_para_guardar', None)
    await context.tracked_reply(texto, reply_markup=_teclado_lanchas(
        r, con_mapa=True, desde_muelle=bool(muelle), ofrecer_guardar=ofrecer, ofrecer_buscar=buscar))
    return ConversationHandler.END


async def lanchas_mapa(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Botón "🗺️ Mapa": el mapa de la última respuesta de lanchas cerca
    '''
    r = context.user_data.get('lanchas_resultado')
    u = context.user_data.get('lanchas_ubicacion')
    if not r or not u:
        await context.tracked_reply(
            f"No tengo una consulta para dibujar. Tocá «{BOTON_LANCHAS_CERCA}» en /colectivas.",
            reply_markup=ReplyKeyboardMarkup([[BOTON_LANCHAS_CERCA], ["/colectivas", "/menu"]],
                                             one_time_keyboard=True))
        return ConversationHandler.END
    try:
        imagen = await asyncio.to_thread(mapa_png, r, u['lat'], u['lon'])
    except Exception as e:
        print(f"[lanchas cerca] no se pudo dibujar el mapa: {e}")
        imagen = None
    # Sin Pillow (o si el dibujo falla) no hay imagen: se avisa con los mismos botones.
    teclado = _teclado_lanchas(r, con_mapa=False, desde_muelle=bool(u.get('muelle')),
                               ofrecer_guardar='muelle_para_guardar' in context.user_data)
    if imagen:
        await context.tracked_photo(update.effective_chat.id, imagen, reply_markup=teclado)
    else:
        await context.tracked_reply("No pude dibujar el mapa esta vez.", reply_markup=teclado)
    return ConversationHandler.END


async def lanchas_cerca(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    La persona compartió su ubicación: próximas lanchas que pasan cerca
    '''
    loc = update.message.location
    context.user_data['lanchas_ubicacion'] = {
        'lat': loc.latitude, 'lon': loc.longitude,
        'precision': loc.horizontal_accuracy, 'cuando': time.time()}
    # El botón de Telegram manda la ubicación sin pasar antes por el bot: la
    # explicación de la primera vez sale acá, antes del resultado.
    if _primera_vez_calcular(update.effective_user.id if update.effective_user else None):
        await context.tracked_reply(INTRO_CALCULAR)
    if not _sentido_vigente(context):
        await context.tracked_reply(PREGUNTA_SENTIDO, reply_markup=_teclado_sentido())
        return ConversationHandler.END
    return await _responder_lanchas_cerca(update, context)


async def lanchas_radio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Botones "📏 Ampliar a 1 km" / "📏 Volver a 600 m": recalcula con otro radio
    '''
    u = context.user_data.get('lanchas_ubicacion')
    desde_muelle = bool(u and u.get('muelle'))
    radio = radio_en_texto(update.message.text) or (RADIO_MUELLE_M if desde_muelle else RADIO_LANCHAS)
    context.user_data['lanchas_radio_muelle' if desde_muelle else 'lanchas_radio'] = radio
    # La ubicación del GPS vence; la de un muelle guardado no (el muelle no se mueve)
    if not u or (not desde_muelle and time.time() - u['cuando'] > VIGENCIA_UBICACION_MIN * 60):
        context.user_data.pop('lanchas_ubicacion', None)
        await context.tracked_reply(
            f"Listo, busco hasta {radio_texto(radio)}. Mandame de nuevo tu ubicación con el botón "
            f"«{BOTON_COMPARTIR_UBICACION}» (la anterior tiene más de {VIGENCIA_UBICACION_MIN} minutos).",
            reply_markup=_teclado_pedir_ubicacion())
        return ConversationHandler.END
    return await _responder_lanchas_cerca(update, context)


# ── Muelles favoritos (en MySQL, ver muelles_telegram.py) ─────────────────────
# Igual que en la web: después de calcular con el GPS, el bot ofrece guardar ese
# lugar con un nombre; después, "📌 <nombre>" calcula para ese muelle sin compartir
# la ubicación. "⭐ Mis muelles" (o /muelles) los lista y deja borrarlos.
def _filas_muelles(guardados):
    """Botones "📌 <nombre>", de a dos por fila."""
    botones = [muelles_db.boton(m['nombre']) for m in guardados]
    return [botones[i:i + 2] for i in range(0, len(botones), 2)]


def _teclado_mis_muelles(guardados):
    botones = [PREFIJO_BORRAR_MUELLE + m['nombre'] for m in guardados]
    filas = [botones[i:i + 2] for i in range(0, len(botones), 2)]       # de a dos por fila
    if len(guardados) > 1:
        filas.append([BOTON_BORRAR_TODOS])
    filas.append(["/colectivas", "/menu"])
    return ReplyKeyboardMarkup(filas, one_time_keyboard=True, input_field_placeholder="Borrar o volver")


async def lanchas_muelle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Botón "📌 <nombre>": próximas lanchas que pasan por ese muelle favorito
    '''
    guardados = await asyncio.to_thread(muelles_db.listar, update.effective_user.id)
    m = muelles_db.buscar(guardados, update.message.text)
    if not m:
        await context.tracked_reply(
            "No encuentro ese muelle entre los tuyos. Tocá el botón de abajo y compartí la ubicación "
            "de tu muelle: después te ofrezco guardarlo.",
            reply_markup=_teclado_pedir_ubicacion())
        return ConversationHandler.END
    context.user_data['lanchas_ubicacion'] = {
        'lat': m['lat'], 'lon': m['lon'], 'precision': None, 'cuando': time.time(), 'muelle': m['nombre']}
    context.user_data.pop('lanchas_radio_muelle', None)     # cada muelle arranca en 200 m
    if not _sentido_vigente(context):
        await context.tracked_reply(PREGUNTA_SENTIDO, reply_markup=_teclado_sentido())
        return ConversationHandler.END
    return await _responder_lanchas_cerca(update, context)


async def buscar_muelle_en_mapa(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Botón "🔎 Buscar mi muelle en el mapa": cómo mandar la ubicación del muelle sin estar ahí
    '''
    await context.tracked_reply(
        "🔎 Para marcar tu muelle sin estar ahí:\n"
        "1. Tocá el clip 📎 de abajo y elegí «Ubicación».\n"
        "2. Mové el mapa hasta tu muelle (podés buscar el río o arroyo con la lupa) y "
        "tocá «Enviar la ubicación seleccionada».\n"
        f"3. Te calculo las lanchas para ese lugar y te ofrezco guardarlo en «{BOTON_MIS_MUELLES}».",
        reply_markup=ReplyKeyboardMarkup([["/colectivas", "/menu"]], one_time_keyboard=True))
    return ConversationHandler.END


async def guardar_muelle_pedir_nombre(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Botón "⭐ Guardar como mi muelle": pide el nombre
    '''
    if 'muelle_para_guardar' not in context.user_data:
        await context.tracked_reply(
            "Primero compartí la ubicación de tu muelle con el botón de abajo; después te ofrezco guardarla.",
            reply_markup=_teclado_pedir_ubicacion())
        return ConversationHandler.END
    await context.tracked_reply(
        "¿Qué nombre le ponemos a este muelle? Por ejemplo: Casa, Lo de Ana, Recreo.",
        reply_markup=ReplyKeyboardRemove())
    return ANSWER_nombre_muelle


async def guardar_muelle_nombre(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Nombre del muelle escrito por la persona: lo guarda
    '''
    lugar = context.user_data.get('muelle_para_guardar')
    if not lugar:
        return ConversationHandler.END
    usuario = update.effective_user.id
    guardados = await asyncio.to_thread(muelles_db.listar, usuario)
    if guardados is None:
        await context.tracked_reply("No pude guardar el muelle ahora. Probá de nuevo en un rato.",
                                        reply_markup=_teclado_pedir_ubicacion())
        return ConversationHandler.END
    if len(guardados) >= muelles_db.MAX_MUELLES:
        await context.tracked_reply(
            f"Ya tenés {muelles_db.MAX_MUELLES} muelles: borrá alguno en «{BOTON_MIS_MUELLES}» para guardar otro.",
            reply_markup=ReplyKeyboardMarkup([[BOTON_MIS_MUELLES], ["/colectivas", "/menu"]], one_time_keyboard=True))
        return ConversationHandler.END
    nombre, motivo = muelles_db.validar_nombre(guardados, update.message.text)
    if motivo:
        await context.tracked_reply(motivo + " ¿Cómo lo llamamos?")
        return ANSWER_nombre_muelle          # sigue esperando el nombre
    if not await asyncio.to_thread(muelles_db.guardar, usuario, nombre, lugar['lat'], lugar['lon']):
        await context.tracked_reply("No pude guardar el muelle ahora. Probá de nuevo en un rato.",
                                        reply_markup=_teclado_pedir_ubicacion())
        return ConversationHandler.END
    context.user_data.pop('muelle_para_guardar', None)
    guardados.append({'nombre': nombre, 'lat': lugar['lat'], 'lon': lugar['lon']})
    await context.tracked_reply(
        f"Listo ⭐ Guardé «{nombre}». La próxima vez tocá «{muelles_db.boton(nombre)}» en /colectivas "
        "y te calculo las lanchas para ese muelle, sin compartir la ubicación.\n\n"
        f"Para verlos o borrarlos: «{BOTON_MIS_MUELLES}» en /colectivas.",
        reply_markup=ReplyKeyboardMarkup(_filas_muelles(guardados) + [["/colectivas", "/menu"]],
                                         one_time_keyboard=True))
    return ConversationHandler.END


async def mis_muelles(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    "⭐ Mis muelles" o /muelles: lista los muelles guardados con botones para borrarlos
    '''
    guardados = await asyncio.to_thread(muelles_db.listar, update.effective_user.id)
    if guardados is None:
        await context.tracked_reply("No pude leer tus muelles ahora. Probá de nuevo en un rato.")
        return ConversationHandler.END
    como_sumar = ("Para sumar uno, compartí la ubicación del muelle (si no estás ahí, con el clip 📎 → "
                  f"Ubicación, moviendo el alfiler) y después tocá «{BOTON_GUARDAR_MUELLE}».")
    if not guardados:
        await context.tracked_reply("Todavía no guardaste ningún muelle.\n\n" + como_sumar,
                                        reply_markup=_teclado_pedir_ubicacion())
        return ConversationHandler.END
    lista = "\n".join(f"• {m['nombre']}" for m in guardados)
    await context.tracked_reply(
        f"⭐ Tus muelles:\n{lista}\n\nQuedan guardados en el servidor de Deltix, solo para calcularte "
        "las lanchas. Tocá «🗑️ Borrar …» para sacar uno.\n\n" + como_sumar,
        reply_markup=_teclado_mis_muelles(guardados))
    return ConversationHandler.END


async def borrar_muelle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Botones "🗑️ Borrar <nombre>" y "🗑️ Borrar todos mis muelles"
    '''
    usuario = update.effective_user.id
    texto = update.message.text.strip()
    if texto == BOTON_BORRAR_TODOS:
        borrados = await asyncio.to_thread(muelles_db.borrar, usuario)
        respuesta = "Listo, borré todos tus muelles." if borrados else "No tenías muelles guardados."
    else:
        guardados = await asyncio.to_thread(muelles_db.listar, usuario) or []
        m = muelles_db.buscar(guardados, texto[len(PREFIJO_BORRAR_MUELLE):] if texto.startswith(PREFIJO_BORRAR_MUELLE) else texto)
        borrados = await asyncio.to_thread(muelles_db.borrar, usuario, m['nombre']) if m else 0
        respuesta = f"Listo, borré «{m['nombre']}»." if borrados else "No encontré ese muelle."
    if borrados is None:
        respuesta = "No pude borrar ahora. Probá de nuevo en un rato."
    restantes = await asyncio.to_thread(muelles_db.listar, usuario) or []
    teclado = (_teclado_mis_muelles(restantes) if restantes
               else ReplyKeyboardMarkup([["/colectivas", "/menu"]], one_time_keyboard=True))
    await context.tracked_reply(respuesta, reply_markup=teclado)
    return ConversationHandler.END


async def colectivas(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Seleccion de empresas de colectiva para pedir horario
    '''
    #user = update.effective_user
    #update_user_experience(user.id, 'colectivas')
    # Dos grupos, como en la web: arriba las tablas de cada empresa (salidas y
    # llegadas a la Fluvial de Tigre) y, en su propia fila al final, el cálculo para
    # el muelle. Telegram no deja darle color a un botón: lo separa el texto.
    # El botón del muelle pide la ubicación de una; para dónde va se pregunta cuando
    # llega (el sentido de una consulta anterior se olvida al entrar acá)
    context.user_data.pop('lanchas_sentido', None)
    teclado = [["Jilguero", "Interisleña", "Lineas Delta"], ["💲 Tarifas"],
               [KeyboardButton(BOTON_LANCHAS_CERCA, request_location=True)]]
    # Los muelles guardados y "⭐ Mis muelles" aparecen solo si hay alguno
    guardados = (await asyncio.to_thread(muelles_db.listar, update.effective_user.id)
                 if update.effective_user else None) or []
    if guardados:
        teclado += _filas_muelles(guardados) + [[BOTON_MIS_MUELLES]]
    # El atajo a la última consulta va en la primera fila: para el que viaja
    # siempre por el mismo lado, el horario queda a un tap en vez de tres.
    ultima = ultima_colectiva(update.effective_user.id) if update.effective_user else None
    if ultima:
        teclado.insert(0, ["🔁 " + ultima])
    await context.tracked_reply(f"""🚢 <b>{TITULO_TABLAS_FLUVIAL}</b>
Elegí la empresa:
            - <b>Jilguero</b>   <i> va por el Carapachay-Angostura</i>
            - <b>Interisleña</b>   <i> Sarmiento, San Antonio y muchos más</i>
            - <b>Lineas Delta</b>   <i> Caraguatá, Canal Arias, Paraná Miní</i>

━━━━━━━━━━━━━━━
📍 <b>¿A qué hora pasa una lancha por tu muelle?</b>
Tocá <b>{BOTON_LANCHAS_CERCA}</b> y te lo calculo{" o elegí uno de tus muelles 📌" if guardados else ""}.""",
                                    parse_mode='HTML',
                                    reply_markup=ReplyKeyboardMarkup(
                                        teclado,
                                        one_time_keyboard=True,
                                        input_field_placeholder="Empresa de lanchas"))

    # Return to ANSWER_colectivas state to handle the selection
    return ANSWER_colectivas
async def answer_colectivas(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Maneja la selección de la empresa de lancha colectiva
    '''
    user_response = update.message.text.lower()

    if "tarifa" in user_response:
        return await tarifas_colectivas(update, context)

    # Botones de muelles favoritos, tocados con el menú de colectivas abierto
    texto_boton = update.message.text.strip()
    if texto_boton.startswith(muelles_db.PREFIJO):
        return await lanchas_muelle(update, context)
    if texto_boton == BOTON_MIS_MUELLES:
        return await mis_muelles(update, context)

    # El botón de lanchas cerca llega como texto en los clientes que no pueden
    # pedir la ubicación (y alguien puede escribirlo): se le explica cómo mandarla.
    if update.message.text.strip().startswith("📍") or pide_lanchas_cerca(update.message.text):
        return await lanchas_pedir_ubicacion(update, context)

    # El botón de repetir ("🔁 Jilguero vuelta") y cualquier mensaje que ya traiga
    # la consulta completa se contestan de una, sin volver a preguntar.
    etiqueta = parsear_colectiva(update.message.text)
    if etiqueta:
        return await responder_colectiva(update, context, etiqueta)

    if "jilguero" in user_response:
        return await Jilguero(update, context)
    elif "interisleña" in user_response or "interislena" in user_response:
        return await Interislena(update, context)
    elif "lineas delta" in user_response or "lineasdelta" in user_response:
        return await LineasDelta(update, context)
    else:
        # Una parada escrita ("Arroyo espera") o un paso suelto ("No escolar")
        # se contestan en vez del "no entendí"
        if await responder_parada_escrita(update, context) or await responder_paso_suelto(update, context):
            return ConversationHandler.END
        await context.tracked_reply(
            "Perdón, no entendí 🤔 Elegí una opción de /colectivas, o tocá el botón de abajo "
            "si querés saber a qué hora pasa una lancha por tu muelle.",
            reply_markup=_teclado_fin_colectiva()
        )
        return ConversationHandler.END
async def tarifas_colectivas(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Tarifas vigentes de las lanchas colectivas
    '''
    await context.tracked_reply(texto_tarifas(html=True), parse_mode='HTML',
                                    reply_markup=main_menu_keyboard)
    return ConversationHandler.END

async def Interislena(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await context.tracked_reply(
        "De Interisleña tengo la ida hacia la isla (verano e invierno), la vuelta a Tigre "
        "y el recorrido del Museo Sarmiento, que es el más pedido porque pasan todas las "
        "lanchas. ¿Cuál querés?",
        reply_markup=ReplyKeyboardMarkup(
            [["Ida verano", "Ida invierno"], ["Vuelta a Tigre", "Museo"],
             [KeyboardButton(BOTON_LANCHAS_CERCA, request_location=True)]],
            one_time_keyboard=True,
            input_field_placeholder="Ida, vuelta o museo"))
    return ANSWER_interislena

async def answer_interislena(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_response = update.message.text.lower()
    # El Museo va primero: es el recorrido mas pedido y no depende de temporada,
    # el cartel del muelle es uno solo para todo el año.
    if update.message.text.strip().startswith("📍") or pide_lanchas_cerca(update.message.text):
        return await lanchas_pedir_ubicacion(update, context)
    if 'museo' in user_response or 'sarmiento' in user_response:
        return await responder_colectiva(update, context, 'Museo Sarmiento')
    if set(normalizar_colectiva(user_response).split()) & PALABRAS_VUELTA:
        return await responder_colectiva(update, context, 'Interisleña vuelta')
    if 'invierno' in user_response:
        return await responder_colectiva(update, context, 'Interisleña invierno')
    elif 'verano' in user_response:
        return await responder_colectiva(update, context, 'Interisleña verano')
    else:
        # Una parada escrita ("Arroyo espera") o un paso suelto ("No escolar")
        # se contestan en vez del "no entendí"
        if await responder_parada_escrita(update, context) or await responder_paso_suelto(update, context):
            return ConversationHandler.END
        await context.tracked_reply(
            "Perdón, no entendí 🤔 Elegí una opción de /colectivas, o tocá el botón de abajo "
            "si querés saber a qué hora pasa una lancha por tu muelle.",
            reply_markup=_teclado_fin_colectiva()
        )
        return ConversationHandler.END
async def Jilguero(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await context.tracked_reply("En qué sentido querés viajar? Ida a la isla o vuelta a Tigre?",
                                    reply_markup=ReplyKeyboardMarkup(
                                        [["Ida a la isla", "Vuelta a Tigre"],
                                         [KeyboardButton(BOTON_LANCHAS_CERCA, request_location=True)]],
                                        one_time_keyboard=True,
                                        input_field_placeholder="Ida a la isla o Vuelta a Tigre"))
    return ANSWER_jilguero

async def answer_jilguero(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_response = update.message.text.lower()
    if update.message.text.strip().startswith("📍") or pide_lanchas_cerca(update.message.text):
        return await lanchas_pedir_ubicacion(update, context)
    if 'ida' in user_response or 'isla' in user_response:
        return await responder_colectiva(update, context, 'Jilguero ida')
    elif 'vuelta' in user_response or 'tigre' in user_response:
        return await responder_colectiva(update, context, 'Jilguero vuelta')
    else:
        # Una parada escrita ("Arroyo espera") o un paso suelto ("No escolar")
        # se contestan en vez del "no entendí"
        if await responder_parada_escrita(update, context) or await responder_paso_suelto(update, context):
            return ConversationHandler.END
        await context.tracked_reply(
            "Perdón, no entendí 🤔 Elegí una opción de /colectivas, o tocá el botón de abajo "
            "si querés saber a qué hora pasa una lancha por tu muelle.",
            reply_markup=_teclado_fin_colectiva()
        )
        return ConversationHandler.END
async def LineasDelta(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    # Ask user for direction (Ida or Vuelta)
    await context.tracked_reply(
        "Qué recorrido necesitás? Ida a la isla o vuelta a Tigre?",
        reply_markup=ReplyKeyboardMarkup(
            [["Ida", "Vuelta"]],
            one_time_keyboard=True,
            input_field_placeholder="Ida o Vuelta?"
        )
    )
    return ANSWER_direction

async def direction(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_choice = update.message.text.lower()

    # Match flexible inputs for "Ida" or "Vuelta"
    if "ida" in user_choice:
        context.user_data['direction'] = 'ida a la isla'
    elif "vuelta" in user_choice:
        context.user_data['direction'] = 'vuelta a tigre'
    else:
        await context.tracked_reply("Por favor, elegí 'Ida' o 'Vuelta'.")
        return ANSWER_direction

    # Ask if it's during the school period or not
    await context.tracked_reply(
        "En época escolar o no escolar?",
        reply_markup=ReplyKeyboardMarkup(
            [["Escolar", "No escolar"]],
            one_time_keyboard=True,
            input_field_placeholder="Escolar o No escolar?"
        )
    )
    return ANSWER_schedule

async def schedule(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_choice = update.message.text.lower()

    if "escolar" in user_choice and "no" not in user_choice:
        context.user_data['epoca'] = 'escolar'
    elif "no escolar" in user_choice:
        context.user_data['epoca'] = 'no escolar'
    else:
        await context.tracked_reply("Por favor, elegí 'Escolar' o 'No escolar'.")
        return ANSWER_schedule

    direccion = 'ida' if context.user_data['direction'] == 'ida a la isla' else 'vuelta'
    etiqueta = 'Lineas Delta %s %s' % (direccion, context.user_data['epoca'])
    return await responder_colectiva(update, context, etiqueta)
async def suscribirme(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Permite al usuario elegir a qué suscribirse: mareas, hidrografia o windguru
    '''
    await context.tracked_reply(
        "¿A qué te gustaría suscribirte?\n\n"
        "• Mareas: el gráfico del INA todos los días\n"
        "• Mareas en texto: el pronóstico del INA en texto, con los niveles del agua\n"
        "• Windguru: la captura del pronóstico de viento",
        reply_markup=ReplyKeyboardMarkup(
            [["Mareas", ENVIO_TEXTO, "Windguru"]],
            one_time_keyboard=True,
            input_field_placeholder="Selecciona una opción"
        )
    )
    return ANSWER_suscribirme

async def answer_suscribirme(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_response = eleccion_envio(update.message.text)
    if user_response == "mareas":
        return await mareas_suscribir_directo(update, context)
    elif user_response == "texto":
        return await hidrografia_suscribir_directo(update, context)
    elif user_response == "windguru":
        return await windguru_suscribir_directo(update, context)
    else:
        await context.tracked_reply("No comprendí tu elección. Por favor, selecciona 'Mareas', 'Mareas en texto' o 'Windguru'.")
        return ANSWER_suscribirme

# Almaceneras data organized as a dictionary with title case keys
ALMACENERAS_DATA = {
    "Nilda Alicia (Anita)": {
        "propietario": "Miguel Machado",
        "recorridos": "MARTES, VIERNES: Río Sarmiento / Río San Antonio\nMIÉRCOLES, SABADO: Río Capitán / Rama Negra / Arroyo Toro hasta Antequera primer tramo",
        "telefono": "1557490961"
    },
    "Cachito": {
        "propietario": "Aníbal Isea",
        "recorridos": "LUNES, MIÉRCOLES, VIERNES y SABADO: Río Carapachay hasta el 500\nDOMINGO: Río Carapachay hasta Angostura",
        "telefono": "11 6572-1030"
    },
    "Elsa María": {
        "propietario": "MAYORISTA",
        "recorridos": "",
        "telefono": "1565548280"
    },
    "Santa Teresita (ex Negrita)": {
        "propietario": "Ángel Ojeda",
        "recorridos": "MARTES Y SÁBADO: Río Carapachay hasta Río Paraná\nMIÉRCOLES y VIERNES: Arroyo Espera hasta Cruz Colorada",
        "telefono": "1532661770"
    },
    "Juan Y Juan": {
        "propietario": "Tito Hendenreich",
        "recorridos": "MAYORISTA",
        "telefono": "15 5095771/15 31905299"
    },
    "Santa Teresita": {
        "propietario": "Ricardo Ojeda",
        "recorridos": "MARTES, JUEVES, SÁBADO Y DOMINGO: Río Luján / Canal Arias hasta el Paraná",
        "telefono": ""
    },
    "Adriana": {
        "propietario": "Leo Rinaldi",
        "recorridos": "MIÉRCOLES, DOMINGO: Arroyo Abra vieja\nJUEVES, SÁBADO: Toro / Antequera / Arroyo Banco / Arroyo Andresito",
        "telefono": "1569789983"
    },
    "Buena Vida": {
        "propietario": "Cristian Lara",
        "recorridos": "LUNES: Arroyo Dorado /Arroyo Sábalos /Arroyo Arroyon/ Arroyo Boraso\nVIERNES: Arroyo Tiburón / Canal del Este y Aguajes",
        "telefono": "1553395931"
    },
    "Esperanza R": {
        "propietario": "Oscar Suárez",
        "recorridos": "MARTES, JUEVES y SÁBADO: Río Carapachay hasta muelle Sienará, retoma Río Luján / Arroyo Caraguatà hasta el 400",
        "telefono": "1565098174"
    },
    "Gardenia": {
        "propietario": "Lancha Mayorista",
        "recorridos": "",
        "telefono": "1540554422/1531882922"
    },
    "Gloria I": {
        "propietario": "Jorge Rinaldi",
        "recorridos": "MIÉRCOLES: Río San Antonio / Canal Honda/Aguaje del Durazno / Canal 2/Punta del Arroyo Caracoles /Bajos del Temor hasta Arroyo Chaná\nJUEVES: Chaná / la otra punta del Arroyo Caracoles / Paraná Mini / Tuyú Paré / Canal 3 / Arroyo Largo\nVIERNES: Arroyo Correntoso / Arroyo La Barca / Arroyo La Barquita/Arroyo Largo",
        "telefono": "1531298913"
    },
    "Ignacio Franco": {
        "propietario": "Familia Bettiga",
        "recorridos": "MIÉRCOLES: Río Sarmiento / Río Capitán hasta Club Imos / Arroyo Fredes\nJUEVES: Río Capitán / Arroyo Fredes\nVIERNES: Arroyo Estudiante / Arroyo Felicaria / Río Paraná Mini/Canal Arana\nSÁBADO: Arroyo Fredes / Río Paraná Miní / Tuyú Paré / Chaná / Felicaria abajo hasta Fredes",
        "telefono": "1562828206"
    },
    "Madreselva": {
        "propietario": "Familia Bettiga",
        "recorridos": "MIÉRCOLES: Tramo de Capitán arriba / Arroyo Estudiante / Arroyo Paicarabí/Felicaria abajo\nJUEVES: Río Sarmiento / arroyo Espera / Cruz Colorada/tramo de Paraná\nVIERNES: Paicarabí/Canal La Serna / Canal 4 / tramo de Paraná Mini",
        "telefono": "1554709382"
    },
    "Nelida G": {
        "propietario": "José Olivera",
        "recorridos": "LUNES: Arroyo Caraguata / Cruz Colorada / Canal Arias\nMIÉRCOLES: Río Luján / Canal Arias / Río Paraná / Cruz Colorada/Arroyo Caraguatá\nVIERNES: Río Luján / Canal Arias / Río Paraná / Cruz Colorada/ Arroyo Caraguatá\nSÁBADO: Río Luján / Canal Arias / Río Paraná / Cruz Colorada/ Arroyo Caraguatá",
        "telefono": "155644466"
    },
    "Raquel N": {
        "propietario": "Roberto Baraldo",
        "recorridos": "LUNES: Río Sarmiento / Río Capitán / Arroyo La Horca / Paraná hasta Cruz Alta\nMARTES: Río Paraná hasta Carabelas / Canal 5 / Arroyo Las Casillas del Delta\nMIÉRCOLES: Río Paraná hasta Carabelas / Canal 5/ Arroyo Las Casillas\nSÁBADO: Río Sarmiento / Río Capitán / Arroyo La Horca / Paraná hasta Cruz Alta",
        "telefono": "1544981064"
    },
    "Stella Maris": {
        "propietario": "Manuel Compagnucci",
        "recorridos": "VIERNES: Río Paraná zona Escobar hasta el hospital de Carabelas de ahi vuelve hasta el Paycaraby, Estudiantes, Las Cañas Fredes, Mini y La Serna\nSÁBADOS: Puerto de Escobar / Río Paraná / Canal de La Serna / tramo de Arroyo Paycarabí volviendo por Canal 4 / Rio Paraná Mini hasta Arroyo Chana / Bajos del Temor/ Arroyo Felicaria abajo / Arroyo Felicaria hasta la Escuela",
        "telefono": "1562771474"
    }
}

async def almaceneras(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Muestra la lista de lanchas almaceneras disponibles para que el usuario elija
    '''
    user = update.effective_user
    chat_id = update.effective_chat.id
    
    try:
        # Crear un mensaje con la lista de almaceneras disponibles
        await context.tracked_send(
            chat_id=update.effective_chat.id,
            text="📋 Acá te muestro las lanchas almaceneras disponibles. ¿Sobre cuál querés información?",
            parse_mode='HTML')
        
        # Crear teclado con opciones de almaceneras
        # Agrupar en filas de 2 para mejor visualización
        almaceneras_list = list(ALMACENERAS_DATA.keys())
        keyboard = []
        for i in range(0, len(almaceneras_list), 2):
            row = almaceneras_list[i:i+2]
            keyboard.append(row)
        
        # Agregar un botón "Ver todas" al final
        keyboard.append(["Ver todas"])
        
        reply_markup = ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            input_field_placeholder="Selecciona una almacenera"
        )
        
        await context.tracked_send(
            chat_id=update.effective_chat.id,
            text="Seleccioná una lancha almacenera para ver sus detalles:",
            reply_markup=reply_markup)
        
        return ANSWER_almacenera_select
        
    except Exception as e:
        await context.tracked_send(
            chat_id=update.effective_chat.id,
            text="Lo siento, tuve un problema al obtener la información de las almaceneras. Por favor, intentá más tarde.",
            parse_mode='HTML')
        return ConversationHandler.END

async def almacenera_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Maneja la selección de una almacenera específica y muestra su información
    '''
    selected = update.message.text
    chat_id = update.effective_chat.id
    
    try:
        if selected == "Ver todas":
            # Si el usuario quiere ver todas las almaceneras
            await context.tracked_send(
                chat_id=update.effective_chat.id,
                text="Acá te muestro la información de todas las lanchas almaceneras:")
            
            for nombre, info in ALMACENERAS_DATA.items():
                message = f"<b>{nombre}</b> de {info['propietario']}\n"
                if info['recorridos']:
                    message += f"{info['recorridos']}\n"
                if info['telefono']:
                    message += f"📞 {info['telefono']}"
                
                await context.tracked_send(
                    chat_id=update.effective_chat.id,
                    text=message,
                    parse_mode='HTML')
                time.sleep(0.3)  # Pequeña pausa entre mensajes
        
        else:
            # Buscar la almacenera con coincidencia case-insensitive
            found = False
            for nombre in ALMACENERAS_DATA.keys():
                if nombre.lower() == selected.lower():
                    info = ALMACENERAS_DATA[nombre]
                    
                    message = f"<b>{nombre}</b> de {info['propietario']}\n"
                    if info['recorridos']:
                        message += f"\n{info['recorridos']}\n"
                    if info['telefono']:
                        message += f"\n📞 Teléfono: {info['telefono']}"
                    
                    await context.tracked_send(
                        chat_id=update.effective_chat.id,
                        text=message,
                        parse_mode='HTML')
                    found = True
                    break
            
            if not found:
                await context.tracked_send(
                    chat_id=update.effective_chat.id,
                    text="No encontré información sobre esa almacenera. Por favor, elegí una de la lista.")
                return ANSWER_almacenera_select
        
        # Mensaje final con recomendación
        await context.tracked_send(
            chat_id=update.effective_chat.id,
            text="Los horarios y recorridos de las almaceneras pueden variar, te recomiendo escribir o llamar para confirmar.",
            reply_markup=main_menu_keyboard)
        
        return ConversationHandler.END
        
    except Exception as e:
        await context.tracked_send(
            chat_id=update.effective_chat.id,
            text="Lo siento, tuve un problema al mostrar la información. Por favor, intentá más tarde.",
            parse_mode='HTML',
            reply_markup=main_menu_keyboard)
        return ConversationHandler.END

async def hidrografia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Atajo: quien escribe /hidrografia (o "hidrografía") por costumbre recibe lo mismo que
    con /mareas. Ya no hay un pronóstico de Hidrografía Naval aparte: el único
    pronóstico es el del INA, y se ve bajo "Mareas" (gráfico + niveles en texto).
    Lo que se mantiene es la suscripción al envío diario del texto, que ahora se
    llama "Mareas en texto" (ENVIO_TEXTO).
    '''
    return await mareas(update, context)

async def hidrografia_suscribir(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    '''
    Función para obtener respuesta si/no de suscripción a hidrografia y realizar
    la suscripción
    '''
    user_response = update.message.text.lower()
    if user_response == 'si':
        subscribers_hidrografia = pd.read_csv(subscribers_hidrografia_path)
        chat_id = update.effective_chat.id
        user = update.effective_user
        #Chequeo si ya está suscrito
        user_id = update.message.from_user.id
        if user_id in subscribers_hidrografia['User ID'].values:
            await context.tracked_reply("Me parece que ya estabas suscriptx vos! Igual te voy a estar enviando el pronóstico de mareas en texto todos los días")
        #Si no está suscrito lo subo a la lista
        else:
            user_info = {"User ID": [update.message.from_user.id],
                        "Username": [update.message.from_user.username],
                        "First Name": [update.message.from_user.first_name],
                        "Last Name": [update.message.from_user.last_name],}
            user_df = pd.DataFrame(user_info)
            subscribers_hidrografia = pd.concat([subscribers_hidrografia, user_df], ignore_index=True)
            subscribers_hidrografia.to_csv(subscribers_hidrografia_path, index=False)
            await context.tracked_reply("¡Gracias por suscribirte! Voy a intentar mandarte el pronóstico de mareas en texto (con los niveles del agua) una vez al día.")
        return ConversationHandler.END
    if user_response == 'no':
        await context.tracked_reply("Bueno dale! avisame si necesitás algo más")
        await context.tracked_send(
            chat_id=update.effective_chat.id,
            text=generate_main_menu(),
            parse_mode='HTML',
            reply_markup=main_menu_keyboard)
        return ConversationHandler.END


