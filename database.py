import sqlite3
import hashlib
import os
import hmac

NOMBRE_BD = "calidad_aire.db"

def obtener_conexion():
    """Abre conexión a SQLite con llaves foráneas activadas."""
    conexion = sqlite3.connect(NOMBRE_BD)
    conexion.execute("PRAGMA foreign_keys = ON;")
    conexion.row_factory = sqlite3.Row
    return conexion

# ================= SEGURIDAD DE CONTRASEÑAS =================
def cifrar_password(password: str) -> str:
    """Genera un hash seguro PBKDF2-SHA256 con salt aleatorio de 16 bytes."""
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 100000).hex()
    return f"{salt}${dk}"

def verificar_password(password: str, hash_guardado: str) -> bool:
    """Compara una contraseña escrita contra el hash guardado en SQLite."""
    try:
        salt, dk = hash_guardado.split("$")
        nuevo_dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 100000).hex()
        return hmac.compare_digest(dk, nuevo_dk)
    except Exception:
        return False

# ================= INICIALIZACIÓN Y MIGRACIONES =================
def inicializar_bd():
    conexion = obtener_conexion()
    cursor = conexion.cursor()

    # 1. Tabla de dispositivos (módulos ESP32)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS dispositivos (
        id TEXT PRIMARY KEY,
        nombre TEXT NOT NULL,
        ubicacion TEXT,
        descripcion TEXT DEFAULT '',
        fecha_registro TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # Migración segura: agregar 'descripcion' si la tabla ya existía antes
    cursor.execute("PRAGMA table_info(dispositivos);")
    cols_dev = [col[1] for col in cursor.fetchall()]
    if "descripcion" not in cols_dev:
        cursor.execute("ALTER TABLE dispositivos ADD COLUMN descripcion TEXT DEFAULT '';")
        print("Columna 'descripcion' agregada a 'dispositivos'.")

    # 2. Tabla de mediciones
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mediciones (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dispositivo_id TEXT NOT NULL,
        fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        temperatura REAL,
        humedad REAL,
        presion REAL,
        pm25 REAL,
        pm10 REAL,
        FOREIGN KEY (dispositivo_id) REFERENCES dispositivos(id) ON DELETE CASCADE
    );
    """)

    # 3. Tabla de usuarios administradores
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS usuarios_admin (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        nombre_completo TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # 4. Tabla de configuración remota por ESP32 (Piggybacking)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS configuracion_dispositivo (
        dispositivo_id TEXT PRIMARY KEY,
        intervalo_s INTEGER NOT NULL DEFAULT 30,
        temp_max REAL NOT NULL DEFAULT 38.0,
        hum_min REAL NOT NULL DEFAULT 30.0,
        hum_max REAL NOT NULL DEFAULT 75.0,
        pm25_max REAL NOT NULL DEFAULT 35.0,
        pendiente_sync INTEGER NOT NULL DEFAULT 0,
        ultima_actualizacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (dispositivo_id) REFERENCES dispositivos(id) ON DELETE CASCADE
    );
    """)

    # 5. Tabla de bitácora de auditoría
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS bitacora_cambios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        usuario_id INTEGER NOT NULL,
        accion TEXT NOT NULL,
        detalle TEXT NOT NULL,
        fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (usuario_id) REFERENCES usuarios_admin(id) ON DELETE CASCADE
    );
    """)

    # Datos iniciales por defecto para la ESP32 actual
    cursor.execute("""
    INSERT OR IGNORE INTO dispositivos (id, nombre, ubicacion, descripcion)
    VALUES ('esp32_01', 'ESP32 Prototipo', 'Laboratorio Interior', 'Nodo principal con AHT20, BMP280, PMS5003 y OLED.');
    """)

    cursor.execute("""
    INSERT OR IGNORE INTO configuracion_dispositivo (dispositivo_id)
    VALUES ('esp32_01');
    """)

    conexion.commit()
    conexion.close()
    print("Base de datos actualizada correctamente con tablas de administración.")

def crear_usuario_admin(username: str, nombre_completo: str, password: str):
    """Registra un nuevo administrador con contraseña cifrada."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("""
        INSERT INTO usuarios_admin (username, nombre_completo, password_hash)
        VALUES (?, ?, ?);
        """, (username.strip().lower(), nombre_completo.strip(), cifrar_password(password)))
        conexion.commit()
        print(f"Usuario '{username}' creado exitosamente.")
    except sqlite3.IntegrityError:
        print(f"El usuario '{username}' ya existe.")
    finally:
        conexion.close()

if __name__ == "__main__":
    inicializar_bd()