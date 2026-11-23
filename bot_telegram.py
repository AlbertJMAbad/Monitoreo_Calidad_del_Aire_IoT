import os
import sqlite3
import telebot
from telebot import types
from dotenv import load_dotenv
import reportes

# Carga las variables del archivo .env
load_dotenv()

TOKEN = os.getenv("TELEGRAM_TOKEN")
if not TOKEN:
    raise ValueError("No se encontró TELEGRAM_TOKEN en las variables de entorno o archivo .env")

bot = telebot.TeleBot(TOKEN)
DB_PATH = "calidad_aire.db"

def obtener_ultima_lectura():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("""
        SELECT dispositivo_id, temperatura, humedad, presion, pm25, pm10, 
               datetime(fecha_hora, 'localtime') as fecha_local
        FROM mediciones 
        ORDER BY id DESC LIMIT 1
    """)
    fila = cursor.fetchone()
    conn.close()
    return fila

def obtener_datos_agrupados():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    cursor.execute("SELECT id, nombre, ubicacion FROM dispositivos")
    dispositivos = cursor.fetchall()
    
    datos = {}
    for dev in dispositivos:
        dev_id = dev["id"]
        cursor.execute("""
            SELECT datetime(fecha_hora, 'localtime') as fecha_hora,
                   temperatura, humedad, presion, pm25, pm10
            FROM mediciones
            WHERE dispositivo_id = ?
            ORDER BY id DESC LIMIT 50
        """, (dev_id,))
        filas = [dict(f) for f in cursor.fetchall()]
        datos[dev_id] = {
            "nombre": dev["nombre"],
            "ubicacion": dev["ubicacion"],
            "filas": filas
        }
    conn.close()
    return datos

@bot.message_handler(commands=['start', 'help'])
def enviar_bienvenida(message):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    btn_estado = types.KeyboardButton('📊 Estado Actual')
    btn_pdf = types.KeyboardButton('📄 Reporte PDF')
    btn_excel = types.KeyboardButton('📗 Reporte Excel')
    markup.add(btn_estado, btn_pdf, btn_excel)

    texto = (
        "🌬️ *Sistema de Monitoreo de Calidad del Aire*\n\n"
        "Selecciona una opción del menú o usa los comandos:\n"
        "• /estado - Ver última medición registrada\n"
        "• /pdf - Descargar reporte ejecutivo en PDF\n"
        "• /excel - Descargar historial de nodos en Excel"
    )
    bot.send_message(message.chat.id, texto, parse_mode="Markdown", reply_markup=markup)

@bot.message_handler(func=lambda m: m.text in ['/estado', '📊 Estado Actual'])
def comando_estado(message):
    dato = obtener_ultima_lectura()
    if not dato:
        bot.reply_to(message, "⚠️ Aún no hay mediciones registradas en la base de datos.")
        return

    resumen = (
        f"📡 *Nodo:* `{dato['dispositivo_id']}`\n"
        f"🕒 *Hora:* {dato['fecha_local']}\n\n"
        f"🌡️ *Temperatura:* {dato['temperatura']} °C\n"
        f"💧 *Humedad:* {dato['humedad']} %\n"
        f"⏲️ *Presión:* {dato['presion']} hPa\n"
        f"🌫️ *PM2.5:* {dato['pm25']} µg/m³\n"
        f"💨 *PM10:* {dato['pm10']} µg/m³"
    )
    bot.send_message(message.chat.id, resumen, parse_mode="Markdown")

@bot.message_handler(func=lambda m: m.text in ['/pdf', '📄 Reporte PDF'])
def comando_pdf(message):
    msg_espera = bot.reply_to(message, "⏳ Generando reporte ejecutivo en PDF...")
    try:
        datos = obtener_datos_agrupados()
        pdf_buffer = reportes.generar_pdf_estilizado(datos)
        bot.send_document(message.chat.id, pdf_buffer, visible_file_name="reporte_calidad_aire.pdf")
        bot.delete_message(message.chat.id, msg_espera.message_id)
    except Exception as e:
        bot.edit_message_text(f"❌ Error al generar PDF: {e}", message.chat.id, msg_espera.message_id)

@bot.message_handler(func=lambda m: m.text in ['/excel', '📗 Reporte Excel'])
def comando_excel(message):
    msg_espera = bot.reply_to(message, "⏳ Generando libro de Excel por nodos...")
    try:
        datos = obtener_datos_agrupados()
        excel_buffer = reportes.generar_excel_estilizado(datos)
        bot.send_document(message.chat.id, excel_buffer, visible_file_name="reporte_calidad_aire.xlsx")
        bot.delete_message(message.chat.id, msg_espera.message_id)
    except Exception as e:
        bot.edit_message_text(f"❌ Error al generar Excel: {e}", message.chat.id, msg_espera.message_id)

if __name__ == '__main__':
    print("Bot de Telegram iniciado...")
    bot.infinity_polling(timeout=10, long_polling_timeout=5)