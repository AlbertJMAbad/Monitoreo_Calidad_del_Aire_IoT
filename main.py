import os
import hmac
import hashlib
import base64
import json
import time
from typing import Optional
from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.responses import HTMLResponse, StreamingResponse, RedirectResponse, JSONResponse
from pydantic import BaseModel
from dotenv import load_dotenv
from database import obtener_conexion, verificar_password
from reportes import generar_excel_estilizado, generar_pdf_estilizado

load_dotenv()
SECRET_KEY = os.getenv("ADMIN_SECRET_KEY", "clave_temporal_cambiar_en_env")
COOKIE_NOMBRE = "admin_session"

app = FastAPI(title="Monitor de Calidad de Aire")

# ================= MODELOS DE ENTRADA (PYDANTIC) =================
class MedicionEntrada(BaseModel):
    dispositivo_id: str
    temperatura: Optional[float] = None
    humedad: Optional[float] = None
    presion: Optional[float] = None
    pm25: Optional[float] = None
    pm10: Optional[float] = None
    co2: Optional[float] = None

class LoginEntrada(BaseModel):
    username: str
    password: str

class DispositivoEntrada(BaseModel):
    id: str
    nombre: str
    ubicacion: Optional[str] = ""
    descripcion: Optional[str] = ""

class ConfigEntrada(BaseModel):
    dispositivo_id: str
    intervalo_s: int
    temp_max: float
    hum_min: float
    hum_max: float
    pm25_max: float

# ================= GESTIÓN DE SESIONES Y AUDITORÍA =================
def crear_token_sesion(user_id: int, username: str, nombre: str) -> str:
    payload = {
        "uid": user_id,
        "usr": username,
        "nom": nombre,
        "exp": int(time.time()) + (86400 * 7)
    }
    data_b64 = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
    firma = hmac.new(SECRET_KEY.encode("utf-8"), data_b64.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{data_b64}.{firma}"

def leer_token_sesion(token: str):
    try:
        data_b64, firma = token.split(".")
        firma_esperada = hmac.new(SECRET_KEY.encode("utf-8"), data_b64.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(firma, firma_esperada):
            return None
        payload = json.loads(base64.urlsafe_b64decode(data_b64.encode("utf-8")).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None

def obtener_usuario_actual(request: Request):
    token = request.cookies.get(COOKIE_NOMBRE)
    if not token:
        return None
    return leer_token_sesion(token)

def exigir_admin(request: Request):
    usuario = obtener_usuario_actual(request)
    if not usuario:
        raise HTTPException(status_code=401, detail="No autorizado. Inicia sesión primero.")
    return usuario

def registrar_bitacora(usuario_id: int, accion: str, detalle: str):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
    INSERT INTO bitacora_cambios (usuario_id, accion, detalle)
    VALUES (?, ?, ?);
    """, (usuario_id, accion, detalle))
    conexion.commit()
    conexion.close()

# ================= RUTAS PÚBLICAS (DASHBOARD Y ESP32) =================
@app.get("/", response_class=HTMLResponse)
def dashboard():
    with open("index.html", "r", encoding="utf-8") as archivo:
        return archivo.read()

@app.post("/api/mediciones")
def guardar_medicion(datos: MedicionEntrada):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        consulta = """
        INSERT INTO mediciones (dispositivo_id, temperatura, humedad, presion, pm25, pm10)
        VALUES (?, ?, ?, ?, ?, ?);
        """
        cursor.execute(consulta, (
            datos.dispositivo_id, datos.temperatura, datos.humedad,
            datos.presion, datos.pm25, datos.pm10
        ))
        id_medicion = cursor.lastrowid

        cursor.execute("""
        SELECT intervalo_s, temp_max, hum_min, hum_max, pm25_max, pendiente_sync
        FROM configuracion_dispositivo
        WHERE dispositivo_id = ?;
        """, (datos.dispositivo_id,))
        cfg = cursor.fetchone()

        config_respuesta = None
        if cfg:
            config_respuesta = {
                "intervalo_s": cfg["intervalo_s"],
                "temp_max": cfg["temp_max"],
                "hum_min": cfg["hum_min"],
                "hum_max": cfg["hum_max"],
                "pm25_max": cfg["pm25_max"]
            }
            if cfg["pendiente_sync"] == 1:
                cursor.execute("""
                UPDATE configuracion_dispositivo
                SET pendiente_sync = 0, ultima_actualizacion = CURRENT_TIMESTAMP
                WHERE dispositivo_id = ?;
                """, (datos.dispositivo_id,))

        conexion.commit()
        respuesta = {"estado": "exito", "id_medicion": id_medicion}
        if config_respuesta:
            respuesta["config"] = config_respuesta
        return respuesta
    except Exception as error:
        conexion.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    finally:
        conexion.close()

@app.get("/api/dispositivos")
def listar_dispositivos():
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
    SELECT d.id, d.nombre, d.ubicacion, d.descripcion,
           COALESCE(c.temp_max, 38.0) as temp_max,
           COALESCE(c.hum_min, 30.0) as hum_min,
           COALESCE(c.hum_max, 75.0) as hum_max,
           COALESCE(c.pm25_max, 35.0) as pm25_max
    FROM dispositivos d
    LEFT JOIN configuracion_dispositivo c ON d.id = c.dispositivo_id
    ORDER BY d.id ASC;
    """)
    filas = [dict(f) for f in cursor.fetchall()]
    conexion.close()
    return filas

@app.get("/api/mediciones")
def obtener_mediciones(dispositivo_id: Optional[str] = None, limite: int = 50):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    if dispositivo_id:
        cursor.execute("""
        SELECT id, dispositivo_id, datetime(fecha_hora, 'localtime') as fecha_hora,
               temperatura, humedad, presion, pm25, pm10
        FROM mediciones
        WHERE dispositivo_id = ?
        ORDER BY id DESC LIMIT ?;
        """, (dispositivo_id, limite))
    else:
        cursor.execute("""
        SELECT id, dispositivo_id, datetime(fecha_hora, 'localtime') as fecha_hora,
               temperatura, humedad, presion, pm25, pm10
        FROM mediciones
        ORDER BY id DESC LIMIT ?;
        """, (limite,))
    filas = [dict(f) for f in cursor.fetchall()]
    conexion.close()
    return filas

# ================= UTILIDADES DE CONSULTA POR RANGO DE TIEMPO =================
def consultar_datos_reporte(dispositivo_id: Optional[str] = None, rango: str = "50", inicio: Optional[str] = None, fin: Optional[str] = None):
    conexion = obtener_conexion()
    cursor = conexion.cursor()

    if dispositivo_id:
        cursor.execute("SELECT id, nombre, ubicacion, descripcion FROM dispositivos WHERE id = ?;", (dispositivo_id,))
    else:
        cursor.execute("SELECT id, nombre, ubicacion, descripcion FROM dispositivos ORDER BY id ASC;")
    dispositivos = cursor.fetchall()

    filtro_sql = ""
    params_extra = []
    titulo_rango = "Últimas 50 mediciones"

    if rango == "1h":
        filtro_sql = "AND datetime(fecha_hora, 'localtime') >= datetime('now', 'localtime', '-1 hour')"
        titulo_rango = "Última hora"
    elif rango == "24h":
        filtro_sql = "AND datetime(fecha_hora, 'localtime') >= datetime('now', 'localtime', '-24 hours')"
        titulo_rango = "Últimas 24 horas"
    elif rango == "7d":
        filtro_sql = "AND datetime(fecha_hora, 'localtime') >= datetime('now', 'localtime', '-7 days')"
        titulo_rango = "Últimos 7 días"
    elif rango == "custom" and inicio and fin:
        inicio_fmt = inicio.replace("T", " ") + (":00" if len(inicio) == 16 else "")
        fin_fmt = fin.replace("T", " ") + (":59" if len(fin) == 16 else "")
        filtro_sql = "AND datetime(fecha_hora, 'localtime') BETWEEN ? AND ?"
        params_extra = [inicio_fmt, fin_fmt]
        titulo_rango = f"Del {inicio_fmt} al {fin_fmt}"

    datos_por_dev = {}
    total_registros = 0

    for dev in dispositivos:
        dev_id = dev["id"]
        if rango == "50":
            cursor.execute("""
            SELECT id, datetime(fecha_hora, 'localtime') as fecha_hora,
                   temperatura, humedad, presion, pm25, pm10
            FROM mediciones
            WHERE dispositivo_id = ?
            ORDER BY id DESC LIMIT 50;
            """, (dev_id,))
            filas = list(reversed([dict(f) for f in cursor.fetchall()]))
        else:
            query = f"""
            SELECT id, datetime(fecha_hora, 'localtime') as fecha_hora,
                   temperatura, humedad, presion, pm25, pm10
            FROM mediciones
            WHERE dispositivo_id = ? {filtro_sql}
            ORDER BY id ASC;
            """
            cursor.execute(query, [dev_id] + params_extra)
            filas = [dict(f) for f in cursor.fetchall()]

        if filas:
            total_registros += len(filas)
            datos_por_dev[dev_id] = {
                "nombre": dev["nombre"] or "Prototipo",
                "ubicacion": dev["ubicacion"] or "General",
                "descripcion": dev["descripcion"] or "",
                "filas": filas
            }

    conexion.close()
    return datos_por_dev, titulo_rango, total_registros

@app.get("/api/exportar-excel")
def exportar_excel():
    datos, titulo, _ = consultar_datos_reporte(rango="50")
    buffer = generar_excel_estilizado(datos, titulo)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=reporte_ultimas_50_mediciones.xlsx"}
    )

@app.get("/api/exportar-pdf")
def exportar_pdf():
    datos, titulo, _ = consultar_datos_reporte(rango="50")
    buffer = generar_pdf_estilizado(datos, titulo)
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=reporte_ultimas_50_mediciones.pdf"}
    )

# ================= RUTAS PRIVADAS (LOGIN Y PANEL ADMIN) =================
@app.get("/login", response_class=HTMLResponse)
def pagina_login(request: Request):
    if obtener_usuario_actual(request):
        return RedirectResponse(url="/admin", status_code=302)
    with open("login.html", "r", encoding="utf-8") as archivo:
        return archivo.read()

@app.post("/api/login")
def iniciar_sesion(datos: LoginEntrada):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
    SELECT id, username, nombre_completo, password_hash
    FROM usuarios_admin WHERE username = ?;
    """, (datos.username.strip().lower(),))
    user = cursor.fetchone()
    conexion.close()

    if not user or not verificar_password(datos.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos.")

    token = crear_token_sesion(user["id"], user["username"], user["nombre_completo"])
    registrar_bitacora(user["id"], "INICIO_SESION", f"{user['nombre_completo']} inició sesión en el panel.")

    resp = JSONResponse({"estado": "ok", "nombre": user["nombre_completo"]})
    resp.set_cookie(key=COOKIE_NOMBRE, value=token, httponly=True, max_age=86400 * 7, samesite="lax")
    return resp

@app.post("/api/logout")
def cerrar_sesion():
    resp = JSONResponse({"estado": "ok"})
    resp.delete_cookie(COOKIE_NOMBRE)
    return resp

@app.get("/admin", response_class=HTMLResponse)
def pagina_admin(request: Request):
    if not obtener_usuario_actual(request):
        return RedirectResponse(url="/login", status_code=302)
    with open("admin.html", "r", encoding="utf-8") as archivo:
        return archivo.read()

@app.get("/api/admin/perfil")
def admin_perfil(usuario: dict = Depends(exigir_admin)):
    return {"username": usuario["usr"], "nombre": usuario["nom"]}

@app.get("/api/admin/mediciones")
def admin_obtener_mediciones(
    dispositivo_id: Optional[str] = None,
    rango: str = "50",
    inicio: Optional[str] = None,
    fin: Optional[str] = None,
    usuario: dict = Depends(exigir_admin)
):
    datos_por_dev, titulo, total = consultar_datos_reporte(dispositivo_id or None, rango, inicio, fin)
    lista_combinada = []
    for dev_id, info in datos_por_dev.items():
        for f in info["filas"]:
            fila = dict(f)
            fila["dispositivo_id"] = dev_id
            lista_combinada.append(fila)
    lista_combinada.sort(key=lambda x: x["id"], reverse=True)
    return {"total": total, "titulo": titulo, "mediciones": lista_combinada}

@app.get("/api/admin/bitacora")
def admin_bitacora(limite: int = 40, usuario: dict = Depends(exigir_admin)):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
    SELECT b.id, u.nombre_completo as usuario, u.username, b.accion, b.detalle,
           datetime(b.fecha_hora, 'localtime') as fecha_hora
    FROM bitacora_cambios b
    JOIN usuarios_admin u ON b.usuario_id = u.id
    ORDER BY b.id DESC LIMIT ?;
    """, (limite,))
    filas = [dict(f) for f in cursor.fetchall()]
    conexion.close()
    return filas

@app.get("/api/admin/dispositivos")
def admin_listar_dispositivos(usuario: dict = Depends(exigir_admin)):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
    SELECT d.id, d.nombre, d.ubicacion, d.descripcion,
           datetime(d.fecha_registro, 'localtime') as fecha_registro,
           c.intervalo_s, c.temp_max, c.hum_min, c.hum_max, c.pm25_max, c.pendiente_sync,
           (SELECT datetime(MAX(m.fecha_hora), 'localtime') FROM mediciones m WHERE m.dispositivo_id = d.id) as ultima_medicion
    FROM dispositivos d
    LEFT JOIN configuracion_dispositivo c ON d.id = c.dispositivo_id
    ORDER BY d.id ASC;
    """)
    filas = [dict(f) for f in cursor.fetchall()]
    conexion.close()
    return filas

@app.post("/api/admin/dispositivos")
def admin_guardar_dispositivo(datos: DispositivoEntrada, usuario: dict = Depends(exigir_admin)):
    dev_id = datos.id.strip()
    if not dev_id:
        raise HTTPException(status_code=400, detail="El ID del módulo no puede estar vacío.")

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("SELECT id FROM dispositivos WHERE id = ?;", (dev_id,))
    existe = cursor.fetchone()

    if existe:
        cursor.execute("""
        UPDATE dispositivos SET nombre = ?, ubicacion = ?, descripcion = ?
        WHERE id = ?;
        """, (datos.nombre.strip(), datos.ubicacion.strip(), datos.descripcion.strip(), dev_id))
        accion = "EDITAR_MODULO"
        detalle = f"Actualizó el módulo '{dev_id}' ({datos.nombre})."
    else:
        cursor.execute("""
        INSERT INTO dispositivos (id, nombre, ubicacion, descripcion)
        VALUES (?, ?, ?, ?);
        """, (dev_id, datos.nombre.strip(), datos.ubicacion.strip(), datos.descripcion.strip()))
        cursor.execute("INSERT OR IGNORE INTO configuracion_dispositivo (dispositivo_id) VALUES (?);", (dev_id,))
        accion = "ALTA_MODULO"
        detalle = f"Registró el nuevo módulo '{dev_id}' ({datos.nombre}) en {datos.ubicacion}."

    conexion.commit()
    conexion.close()
    registrar_bitacora(usuario["uid"], accion, detalle)
    return {"estado": "ok", "mensaje": detalle}

@app.post("/api/admin/configuracion")
def admin_guardar_configuracion(datos: ConfigEntrada, usuario: dict = Depends(exigir_admin)):
    if datos.intervalo_s < 5:
        raise HTTPException(status_code=400, detail="El intervalo mínimo permitido es de 5 segundos.")

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
    INSERT INTO configuracion_dispositivo (dispositivo_id, intervalo_s, temp_max, hum_min, hum_max, pm25_max, pendiente_sync)
    VALUES (?, ?, ?, ?, ?, ?, 1)
    ON CONFLICT(dispositivo_id) DO UPDATE SET
        intervalo_s = excluded.intervalo_s,
        temp_max = excluded.temp_max,
        hum_min = excluded.hum_min,
        hum_max = excluded.hum_max,
        pm25_max = excluded.pm25_max,
        pendiente_sync = 1,
        ultima_actualizacion = CURRENT_TIMESTAMP;
    """, (datos.dispositivo_id, datos.intervalo_s, datos.temp_max, datos.hum_min, datos.hum_max, datos.pm25_max))
    conexion.commit()
    conexion.close()

    detalle = f"Configuró '{datos.dispositivo_id}': intervalo={datos.intervalo_s}s, TempMax={datos.temp_max}°C, PM2.5Max={datos.pm25_max}."
    registrar_bitacora(usuario["uid"], "CONFIG_ESP32", detalle)
    return {"estado": "ok", "mensaje": "Configuración guardada y en cola para enviarse a la ESP32."}

@app.get("/api/admin/exportar-conteo")
def admin_conteo_reporte(dispositivo_id: Optional[str] = None, rango: str = "24h", inicio: Optional[str] = None, fin: Optional[str] = None, usuario: dict = Depends(exigir_admin)):
    _, titulo, total = consultar_datos_reporte(dispositivo_id or None, rango, inicio, fin)
    return {"total": total, "titulo": titulo}

@app.get("/api/admin/exportar-excel")
def admin_exportar_excel(dispositivo_id: Optional[str] = None, rango: str = "24h", inicio: Optional[str] = None, fin: Optional[str] = None, usuario: dict = Depends(exigir_admin)):
    datos, titulo, total = consultar_datos_reporte(dispositivo_id or None, rango, inicio, fin)
    registrar_bitacora(usuario["uid"], "EXPORTAR_EXCEL", f"Descargó Excel ({titulo}, {total} registros).")
    buffer = generar_excel_estilizado(datos, titulo)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=reporte_admin_{rango}.xlsx"}
    )

@app.get("/api/admin/exportar-pdf")
def admin_exportar_pdf(dispositivo_id: Optional[str] = None, rango: str = "24h", inicio: Optional[str] = None, fin: Optional[str] = None, usuario: dict = Depends(exigir_admin)):
    datos, titulo, total = consultar_datos_reporte(dispositivo_id or None, rango, inicio, fin)
    registrar_bitacora(usuario["uid"], "EXPORTAR_PDF", f"Descargó PDF ({titulo}, {total} registros).")
    buffer = generar_pdf_estilizado(datos, titulo)
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=reporte_admin_{rango}.pdf"}
    )