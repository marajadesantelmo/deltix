import pandas as pd
from telegram import Bot
import asyncio
import nest_asyncio
import datetime
from hora_local import ahora
from tokens import telegram_token
import mareas_ina
from mareas_frescura import aviso_tabla_vieja

nest_asyncio.apply()

bot = Bot(token=telegram_token)

subscribers_mareas = pd.read_csv("/home/facundol/deltix/subscribers_mareas.csv")
subscribers_windguru = pd.read_csv("/home/facundol/deltix/subscribers_windguru.csv")
subscribers_hidrografia = pd.read_csv("/home/facundol/deltix/subscribers_hidrografia.csv")
envio_diarios_log = pd.read_csv('/home/facundol/deltix/envio_diario_log.csv')

async def send_image_to_subscribers():
    global envio_diarios_log
    global subscribers_mareas, subscribers_windguru, subscribers_hidrografia
    log_entries = []

    #Envios a suscriptos para mareas
    try:
        for user_id in subscribers_mareas['User ID']:
            print(f'enviando a {user_id}')
            user_name = subscribers_mareas.loc[subscribers_mareas['User ID'] == user_id, 'First Name'].values[0]
            try:
                await asyncio.wait_for(bot.send_photo(user_id, open("/home/facundol/deltix/marea.png", "rb")), timeout=12000)
                log_entry = {'Timestamp': ahora(),
                             'User ID': user_id,
                             'user_name': user_name}
                log_entries.append(log_entry)
            except Exception as e:
                user_name = f"{str(e)}"
                print(f"Error sending image to user {user_id}: {str(e)}")
                log_entry = {'Timestamp': ahora(),
                             'User ID': user_id,
                             'user_name': user_name}
                log_entries.append(log_entry)
                # Remove user if blocked
                if "Forbidden: bot was blocked by the user" in str(e):
                    print(f"Removing user {user_id} from subscribers_mareas (blocked the bot)")
                    subscribers_mareas = subscribers_mareas[subscribers_mareas['User ID'] != user_id]
                    subscribers_mareas.to_csv("/home/facundol/deltix/subscribers_mareas.csv", index=False)
    except asyncio.TimeoutError:
        user_name = "Operation timed out"
        print("Operation timed out")
        log_entry = {'Timestamp': ahora(),
                     'User ID': user_id,
                     'user_name': user_name}
        log_entries.append(log_entry)

    #Envios a suscriptos para windguru
    try:
        for user_id in subscribers_windguru['User ID']:
            print(f'enviando a {user_id}')
            user_name = subscribers_windguru.loc[subscribers_windguru['User ID'] == user_id, 'First Name'].values[0]
            try:
                await asyncio.wait_for(bot.send_photo(user_id, open("/home/facundol/deltix/windguru.png", "rb")), timeout=12000)
                log_entry = {'Timestamp': ahora(),
                             'User ID': user_id,
                             'user_name': user_name}
                log_entries.append(log_entry)
            except Exception as e:
                user_name = f"{str(e)}"
                print(f"Error sending image to user {user_id}: {str(e)}")
                log_entry = {'Timestamp': ahora(),
                             'User ID': user_id,
                             'user_name': user_name}
                log_entries.append(log_entry)
                # Remove user if blocked
                if "Forbidden: bot was blocked by the user" in str(e):
                    print(f"Removing user {user_id} from subscribers_windguru (blocked the bot)")
                    subscribers_windguru = subscribers_windguru[subscribers_windguru['User ID'] != user_id]
                    subscribers_windguru.to_csv("/home/facundol/deltix/subscribers_windguru.csv", index=False)
    except asyncio.TimeoutError:
        user_name = "Operation timed out"
        print("Operation timed out")
        log_entry = {'Timestamp': ahora(),
                     'User ID': user_id,
                     'user_name': user_name}
        log_entries.append(log_entry)

    #Envios a suscriptos para hidrografia: el mismo pronostico en texto que da /hidrografia,
    #armado con la tabla del grafico del INA (ya no se usan datos de Hidrografia Naval)
    content = mareas_ina.texto(html=True)
    if content:
        _aviso = aviso_tabla_vieja()
        if _aviso:
            content += "\n\n" + _aviso
    else:
        content = "Lo siento, no tengo el pronóstico de mareas en texto en este momento."
    try:
        for user_id in subscribers_hidrografia['User ID']:
            print(f'enviando hidrografia a {user_id}')
            user_name = subscribers_hidrografia.loc[subscribers_hidrografia['User ID'] == user_id, 'First Name'].values[0]
            try:
                await asyncio.wait_for(bot.send_message(user_id, content, parse_mode='HTML'), timeout=12000)
                log_entry = {'Timestamp': ahora(),
                             'User ID': user_id,
                             'user_name': user_name}
                log_entries.append(log_entry)
            except Exception as e:
                user_name = f"{str(e)}"
                print(f"Error sending text to user {user_id}: {str(e)}")
                log_entry = {'Timestamp': ahora(),
                             'User ID': user_id,
                             'user_name': user_name}
                log_entries.append(log_entry)
                # Remove user if blocked
                if "Forbidden: bot was blocked by the user" in str(e):
                    print(f"Removing user {user_id} from subscribers_hidrografia (blocked the bot)")
                    subscribers_hidrografia = subscribers_hidrografia[subscribers_hidrografia['User ID'] != user_id]
                    subscribers_hidrografia.to_csv("/home/facundol/deltix/subscribers_hidrografia.csv", index=False)
    except asyncio.TimeoutError:
        user_name = "Operation timed out"
        print("Operation timed out")
        log_entry = {'Timestamp': ahora(),
                     'User ID': user_id,
                     'user_name': user_name}
        log_entries.append(log_entry)

    envio_diarios_log = pd.concat([envio_diarios_log, pd.DataFrame(log_entries)], ignore_index=True)

if __name__ == '__main__':
    loop = asyncio.get_event_loop()
    loop.run_until_complete(send_image_to_subscribers())
    envio_diarios_log.to_csv('/home/facundol/deltix/envio_diario_log.csv', index=False)