from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify
import psycopg2
import psycopg2.extras
import json
from functools import wraps
from datetime import date
from dotenv import load_dotenv
import os


app = Flask(__name__)
app.secret_key = 'emaverde_lapaz_2026'

# =============================================================
# CONFIGURACIÓN DE CONEXIÓN A POSTGRESQL
# Cambia "TU_CONTRASEÑA" por tu contraseña real de PostgreSQL
# =============================================================
load_dotenv()
DB_CONFIG = {
    "host":     os.getenv("DB_HOST", "localhost"),
    "port":     int(os.getenv("DB_PORT", 5432)),
    "database": os.getenv("DB_NAME", "Emaverde"),
    "user":     os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}
app.secret_key = os.getenv("SECRET_KEY", "clave_por_defecto")

def get_db_connection():
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        return conn
    except psycopg2.Error as e:
        raise Exception(f"Error de conexión a PostgreSQL: {e}")


# =============================================================
# DECORADOR DE PROTECCIÓN DE RUTAS
# =============================================================
def login_requerido(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('logged_in'):
            flash('Debes iniciar sesión primero.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


# =============================================================
# LOGIN / LOGOUT  (autenticación contra tabla usuario_base)
# =============================================================
@app.route('/', methods=['GET'])
def root():
    return redirect(url_for('login'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('logged_in'):
        return redirect(url_for('index'))
    if request.method == 'POST':
        uid  = request.form['usuario'].strip()
        pwd  = request.form['password'].strip()
        try:
            conn   = get_db_connection()
            cur    = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
            cur.execute(
                "SELECT id_usuario, nombre, paterno, tipo_usuario, contrasenia "
                "FROM usuario_base WHERE id_usuario = %s",
                (uid,)
            )
            user = cur.fetchone()
            conn.close()
            if user and user['contrasenia'] == pwd:
                session['logged_in']  = True
                session['id_usuario'] = user['id_usuario']
                session['nombre']     = f"{user['nombre']} {user['paterno']}"
                session['tipo']       = user['tipo_usuario']
                session['es_admin']   = (user['tipo_usuario'] == 'Administrador')
                flash(f"Bienvenido, {session['nombre']}.", 'success')
                return redirect(url_for('index'))
            else:
                flash('ID o contraseña incorrectos.', 'danger')
        except Exception as e:
            flash(f'Error de conexión: {e}', 'danger')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('Sesión cerrada correctamente.', 'info')
    return redirect(url_for('login'))


# =============================================================
# DASHBOARD / INDEX
# =============================================================
@app.route('/dashboard')
@login_requerido
def index():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM parque")
        total_parques = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM equipamiento_urbano WHERE estado_operativo = 'Operativo'")
        equip_ok = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM orden_trabajo WHERE estado_orden IN ('Pendiente','En Progreso')")
        ordenes_activas = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM registro_inspeccion WHERE requiere_intervencion_urgente = 1")
        urgencias = cur.fetchone()[0]
        # Últimas inspecciones
        cur.execute("""
            SELECT ri.id_inspeccion, p.nombre, ri.fecha_inspeccion,
                   ri.observaciones, ri.requiere_intervencion_urgente,
                   ub.nombre || ' ' || ub.paterno AS inspector
            FROM registro_inspeccion ri
            JOIN parque p ON ri.id_parque = p.id_parque
            JOIN usuario_base ub ON ri.id_inspector = ub.id_usuario
            ORDER BY ri.fecha_inspeccion DESC LIMIT 5
        """)
        ultimas_inspecciones = cur.fetchall()
        conn.close()
        return render_template('index.html',
            total_parques=total_parques,
            equip_ok=equip_ok,
            ordenes_activas=ordenes_activas,
            urgencias=urgencias,
            ultimas_inspecciones=ultimas_inspecciones,
            now=date.today().strftime('%d/%m/%Y')
        )
    except Exception as e:
        flash(f'Error al cargar dashboard: {e}', 'danger')
        return render_template('index.html',
            total_parques=0, equip_ok=0,
            ordenes_activas=0, urgencias=0,
            ultimas_inspecciones=[],
            now=date.today().strftime('%d/%m/%Y')
        )


# =============================================================
# MAPA ESPACIAL — Parques con geometría GeoJSON
# =============================================================
@app.route('/mapa')
@login_requerido
def mapa():
    return render_template('mapa.html')


@app.route('/api/parques_geojson')
@login_requerido
def api_parques_geojson():
    """Devuelve los parques como GeoJSON para Leaflet."""
    try:
        conn = get_db_connection()
        cur  = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        cur.execute("""
            SELECT
                p.id_parque,
                p.nombre,
                p.estado_conservacion,
                cp.tipo_parque,
                dm.nro_distrito,
                md.nombre AS macrodistrito,
                ROUND(ST_Area(ST_Transform(p.geom, 32719))::numeric, 2) AS area_m2,
                ST_AsGeoJSON(p.geom) AS geojson
            FROM parque p
            JOIN clasificacion_parque cp ON p.id_clasificacion = cp.id_clasificacion
            JOIN distrito_municipal dm  ON p.id_distrito = dm.id_distrito
            JOIN macrodistrito md       ON dm.id_macrodistrito = md.id_macrodistrito
        """)
        rows = cur.fetchall()
        conn.close()
        features = []
        for r in rows:
            geom = json.loads(r['geojson'])
            features.append({
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "id":              r['id_parque'],
                    "nombre":          r['nombre'],
                    "estado":          r['estado_conservacion'],
                    "tipo":            r['tipo_parque'],
                    "distrito":        r['nro_distrito'],
                    "macrodistrito":   r['macrodistrito'],
                    "area_m2":         float(r['area_m2']) if r['area_m2'] else 0,
                }
            })
        return jsonify({"type": "FeatureCollection", "features": features})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/equipamiento_geojson')
@login_requerido
def api_equipamiento_geojson():
    """Devuelve el equipamiento urbano como GeoJSON (puntos)."""
    try:
        conn = get_db_connection()
        cur  = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        cur.execute("""
            SELECT eq.id_equipamiento,
                   te.nombre_tipo,
                   eq.estado_operativo,
                   p.nombre AS parque,
                   ST_AsGeoJSON(eq.geom) AS geojson
            FROM equipamiento_urbano eq
            JOIN tipo_equipamiento te ON eq.id_tipo_equipamiento = te.id_tipo_equipamiento
            JOIN parque p             ON eq.id_parque = p.id_parque
        """)
        rows = cur.fetchall()
        conn.close()
        features = []
        for r in rows:
            geom = json.loads(r['geojson'])
            features.append({
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "id":      r['id_equipamiento'],
                    "tipo":    r['nombre_tipo'],
                    "estado":  r['estado_operativo'],
                    "parque":  r['parque'],
                }
            })
        return jsonify({"type": "FeatureCollection", "features": features})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# =============================================================
# PARQUES
# =============================================================
@app.route('/parques')
@login_requerido
def listar_parques():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            SELECT p.id_parque, p.nombre, p.estado_conservacion,
                   p.fecha_creacion, cp.tipo_parque,
                   md.nombre AS macrodistrito,
                   ROUND(ST_Area(ST_Transform(p.geom, 32719))::numeric, 2) AS area_m2
            FROM parque p
            JOIN clasificacion_parque cp ON p.id_clasificacion = cp.id_clasificacion
            JOIN distrito_municipal dm   ON p.id_distrito = dm.id_distrito
            JOIN macrodistrito md        ON dm.id_macrodistrito = md.id_macrodistrito
            ORDER BY p.nombre
        """)
        parques = cur.fetchall()
        cur.execute("SELECT id_clasificacion, tipo_parque FROM clasificacion_parque")
        clasificaciones = cur.fetchall()
        cur.execute("SELECT id_distrito, nro_distrito FROM distrito_municipal ORDER BY nro_distrito")
        distritos = cur.fetchall()
        conn.close()
        return render_template('parques.html', parques=parques,
                               clasificaciones=clasificaciones, distritos=distritos)
    except Exception as e:
        flash(f'Error: {e}', 'danger')
        return render_template('parques.html', parques=[], clasificaciones=[], distritos=[])


@app.route('/add_parque', methods=['POST'])
@login_requerido
def add_parque():
    try:
        d = request.form
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            INSERT INTO parque (id_parque, nombre, id_distrito, id_clasificacion,
                                fecha_creacion, estado_conservacion, geom)
            VALUES (%s, %s, %s, %s, CURRENT_DATE, %s,
                    ST_GeomFromText(%s, 4326))
        """, (d['id_parque'], d['nombre'], d['id_distrito'], d['id_clasificacion'],
              d['estado_conservacion'], d['wkt_geom']))
        conn.commit()
        flash('Parque registrado exitosamente.', 'success')
    except Exception as e:
        flash(f'Error al registrar parque: {e}', 'danger')
    finally:
        if 'conn' in locals(): conn.close()
    return redirect(url_for('listar_parques'))


# =============================================================
# DISTRITOS Y MACRODISTRITOS
# =============================================================
@app.route('/territorios')
@login_requerido
def listar_territorios():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            SELECT md.id_macrodistrito, md.nombre,
                   COUNT(dm.id_distrito) AS total_distritos,
                   COUNT(p.id_parque)    AS total_parques
            FROM macrodistrito md
            LEFT JOIN distrito_municipal dm ON dm.id_macrodistrito = md.id_macrodistrito
            LEFT JOIN parque p              ON p.id_distrito = dm.id_distrito
            GROUP BY md.id_macrodistrito, md.nombre
            ORDER BY md.nombre
        """)
        macrodistritos = cur.fetchall()
        cur.execute("""
            SELECT dm.id_distrito, dm.nro_distrito,
                   md.nombre AS macrodistrito,
                   COUNT(p.id_parque) AS total_parques
            FROM distrito_municipal dm
            JOIN macrodistrito md ON dm.id_macrodistrito = md.id_macrodistrito
            LEFT JOIN parque p   ON p.id_distrito = dm.id_distrito
            GROUP BY dm.id_distrito, dm.nro_distrito, md.nombre
            ORDER BY dm.nro_distrito
        """)
        distritos = cur.fetchall()
        conn.close()
        return render_template('territorios.html',
                               macrodistritos=macrodistritos, distritos=distritos)
    except Exception as e:
        flash(f'Error: {e}', 'danger')
        return render_template('territorios.html', macrodistritos=[], distritos=[])


# =============================================================
# EQUIPAMIENTO URBANO
# =============================================================
@app.route('/equipamiento')
@login_requerido
def listar_equipamiento():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            SELECT eq.id_equipamiento, te.nombre_tipo, eq.estado_operativo,
                   eq.fecha_instalacion, p.nombre AS parque
            FROM equipamiento_urbano eq
            JOIN tipo_equipamiento te ON eq.id_tipo_equipamiento = te.id_tipo_equipamiento
            JOIN parque p             ON eq.id_parque = p.id_parque
            ORDER BY eq.estado_operativo, p.nombre
        """)
        equipamiento = cur.fetchall()
        cur.execute("SELECT id_tipo_equipamiento, nombre_tipo FROM tipo_equipamiento")
        tipos = cur.fetchall()
        cur.execute("SELECT id_parque, nombre FROM parque ORDER BY nombre")
        parques = cur.fetchall()
        conn.close()
        return render_template('equipamiento.html', equipamiento=equipamiento,
                               tipos=tipos, parques=parques)
    except Exception as e:
        flash(f'Error: {e}', 'danger')
        return render_template('equipamiento.html', equipamiento=[], tipos=[], parques=[])


@app.route('/add_equipamiento', methods=['POST'])
@login_requerido
def add_equipamiento():
    try:
        d = request.form
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            INSERT INTO equipamiento_urbano
                (id_equipamiento, id_parque, id_tipo_equipamiento,
                 estado_operativo, fecha_instalacion, geom)
            VALUES (%s, %s, %s, %s, CURRENT_DATE,
                    ST_GeomFromText('POINT(' || %s || ' ' || %s || ')', 4326))
        """, (d['id_equipamiento'], d['id_parque'], d['id_tipo_equipamiento'],
              d['estado_operativo'], d['longitud'], d['latitud']))
        conn.commit()
        flash('Equipamiento registrado exitosamente.', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'danger')
    finally:
        if 'conn' in locals(): conn.close()
    return redirect(url_for('listar_equipamiento'))


# =============================================================
# INSPECCIONES
# =============================================================
@app.route('/inspecciones')
@login_requerido
def listar_inspecciones():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            SELECT ri.id_inspeccion, p.nombre AS parque,
                   ub.nombre || ' ' || ub.paterno AS inspector,
                   ri.fecha_inspeccion, ri.observaciones,
                   ri.requiere_intervencion_urgente
            FROM registro_inspeccion ri
            JOIN parque p       ON ri.id_parque = p.id_parque
            JOIN usuario_base ub ON ri.id_inspector = ub.id_usuario
            ORDER BY ri.fecha_inspeccion DESC
        """)
        inspecciones = cur.fetchall()
        cur.execute("SELECT id_parque, nombre FROM parque ORDER BY nombre")
        parques = cur.fetchall()
        cur.execute("""
            SELECT ub.id_usuario, ub.nombre || ' ' || ub.paterno AS nombre_completo
            FROM inspector_emaverde ie
            JOIN usuario_base ub ON ie.id_inspector = ub.id_usuario
        """)
        inspectores = cur.fetchall()
        conn.close()
        return render_template('inspecciones.html', inspecciones=inspecciones,
                               parques=parques, inspectores=inspectores)
    except Exception as e:
        flash(f'Error: {e}', 'danger')
        return render_template('inspecciones.html', inspecciones=[], parques=[], inspectores=[])


@app.route('/add_inspeccion', methods=['POST'])
@login_requerido
def add_inspeccion():
    try:
        d = request.form
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            INSERT INTO registro_inspeccion
                (id_inspeccion, id_parque, id_inspector, fecha_inspeccion,
                 observaciones, requiere_intervencion_urgente)
            VALUES (%s, %s, %s, CURRENT_DATE, %s, %s)
        """, (d['id_inspeccion'], d['id_parque'], d['id_inspector'],
              d['observaciones'], 1 if d.get('urgente') else 0))
        conn.commit()
        flash('Inspección registrada correctamente.', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'danger')
    finally:
        if 'conn' in locals(): conn.close()
    return redirect(url_for('listar_inspecciones'))


# =============================================================
# ÓRDENES DE TRABAJO
# =============================================================
@app.route('/ordenes')
@login_requerido
def listar_ordenes():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            SELECT ot.id_orden, p.nombre AS parque,
                   ub.nombre || ' ' || ub.paterno AS obrero,
                   ot.fecha_programada, ot.fecha_ejecucion,
                   ot.estado_orden,
                   dom.descripcion_tarea
            FROM orden_trabajo ot
            JOIN parque p           ON ot.id_parque = p.id_parque
            JOIN usuario_base ub    ON ot.id_obrero = ub.id_usuario
            LEFT JOIN detalle_orden_mantenimiento dom ON dom.id_orden = ot.id_orden
            ORDER BY ot.fecha_programada DESC
        """)
        ordenes = cur.fetchall()
        cur.execute("SELECT id_parque, nombre FROM parque ORDER BY nombre")
        parques = cur.fetchall()
        cur.execute("""
            SELECT ub.id_usuario, ub.nombre || ' ' || ub.paterno AS nombre,
                   em.especialidad
            FROM equipo_mantenimiento em
            JOIN usuario_base ub ON em.id_obrero = ub.id_usuario
        """)
        obreros = cur.fetchall()
        conn.close()
        return render_template('ordenes.html', ordenes=ordenes,
                               parques=parques, obreros=obreros)
    except Exception as e:
        flash(f'Error: {e}', 'danger')
        return render_template('ordenes.html', ordenes=[], parques=[], obreros=[])


@app.route('/add_orden', methods=['POST'])
@login_requerido
def add_orden():
    try:
        d = request.form
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            INSERT INTO orden_trabajo
                (id_orden, id_parque, id_obrero, fecha_programada, estado_orden)
            VALUES (%s, %s, %s, %s, 'Pendiente')
        """, (d['id_orden'], d['id_parque'], d['id_obrero'], d['fecha_programada']))
        cur.execute("""
            INSERT INTO detalle_orden_mantenimiento (id_detalle, id_orden, descripcion_tarea)
            VALUES (%s, %s, %s)
        """, (d['id_detalle'], d['id_orden'], d['descripcion_tarea']))
        conn.commit()
        flash('Orden de trabajo creada exitosamente.', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'danger')
    finally:
        if 'conn' in locals(): conn.close()
    return redirect(url_for('listar_ordenes'))


# =============================================================
# MONITOREO NDVI (RASTER)
# =============================================================
@app.route('/ndvi')
@login_requerido
def listar_ndvi():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            SELECT p.nombre AS parque,
                   mrv.fecha_imagen,
                   mrv.indice_ndvi_promedio,
                   CASE
                       WHEN mrv.indice_ndvi_promedio >= 0.600 THEN 'Muy Saludable'
                       WHEN mrv.indice_ndvi_promedio BETWEEN 0.400 AND 0.599 THEN 'Moderada'
                       ELSE 'Estrés Crítico'
                   END AS estado_salud,
                   mrv.id_parque
            FROM monitoreo_raster_vegetal mrv
            JOIN parque p ON mrv.id_parque = p.id_parque
            ORDER BY mrv.indice_ndvi_promedio DESC
        """)
        registros = cur.fetchall()
        cur.execute("SELECT id_parque, nombre FROM parque ORDER BY nombre")
        parques = cur.fetchall()
        conn.close()
        return render_template('ndvi.html', registros=registros, parques=parques)
    except Exception as e:
        flash(f'Error: {e}', 'danger')
        return render_template('ndvi.html', registros=[], parques=[])


@app.route('/add_ndvi', methods=['POST'])
@login_requerido
def add_ndvi():
    try:
        d = request.form
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            INSERT INTO monitoreo_raster_vegetal
                (id_raster, id_parque, fecha_imagen, indice_ndvi_promedio, capa_raster)
            VALUES (%s, %s, %s, %s, NULL)
        """, (d['id_raster'], d['id_parque'], d['fecha_imagen'], d['ndvi']))
        conn.commit()
        flash('Registro NDVI añadido correctamente.', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'danger')
    finally:
        if 'conn' in locals(): conn.close()
    return redirect(url_for('listar_ndvi'))


# =============================================================
# USUARIOS
# =============================================================
@app.route('/usuarios')
@login_requerido
def listar_usuarios():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            SELECT id_usuario, ci,
                   nombre || ' ' || paterno || ' ' || COALESCE(materno,'') AS nombre_completo,
                   tipo_usuario, fecha_registro
            FROM usuario_base
            ORDER BY tipo_usuario, nombre
        """)
        usuarios = cur.fetchall()
        conn.close()
        return render_template('usuarios.html', usuarios=usuarios)
    except Exception as e:
        flash(f'Error: {e}', 'danger')
        return render_template('usuarios.html', usuarios=[])


@app.route('/add_usuario', methods=['POST'])
@login_requerido
def add_usuario():
    try:
        d = request.form
        conn = get_db_connection()
        cur  = conn.cursor()
        cur.execute("""
            INSERT INTO usuario_base
                (id_usuario, ci, nombre, paterno, materno,
                 contrasenia, tipo_usuario, fecha_registro)
            VALUES (%s, %s, %s, %s, %s, %s, %s, CURRENT_DATE)
        """, (d['id'], d['ci'], d['nombre'], d['paterno'],
              d.get('materno',''), d['pass'], d['tipo']))
        if d['tipo'] == 'Inspector':
            cur.execute("INSERT INTO inspector_emaverde (id_inspector) VALUES (%s)", (d['id'],))
        elif d['tipo'] == 'Obrero':
            cur.execute(
                "INSERT INTO equipo_mantenimiento (id_obrero, especialidad) VALUES (%s, %s)",
                (d['id'], d.get('especialidad', 'General'))
            )
        elif d['tipo'] == 'Administrador':
            cur.execute("INSERT INTO administrador (id_admin) VALUES (%s)", (d['id'],))
        conn.commit()
        flash('Usuario registrado en el sistema.', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'danger')
    finally:
        if 'conn' in locals(): conn.close()
    return redirect(url_for('listar_usuarios'))


# =============================================================
# ANÁLISIS ESPACIAL (CONSULTAS AVANZADAS PostGIS)
# =============================================================
@app.route('/analisis')
@login_requerido
def analisis():
    try:
        conn = get_db_connection()
        cur  = conn.cursor()

        # 1. Área total y por macrodistrito
        cur.execute("""
            SELECT
                ROUND(SUM(ST_Area(ST_Transform(geom, 32719)))::numeric, 2) AS area_total_m2,
                ROUND(SUM(ST_Area(ST_Transform(geom, 32719)) / 10000)::numeric, 4) AS area_ha
            FROM parque
        """)
        area_total = cur.fetchone()

        # 2. Por macrodistrito
        cur.execute("""
            SELECT
                m.nombre AS macrodistrito,
                COUNT(p.id_parque) AS total_parques,
                ROUND(SUM(ST_Area(ST_Transform(p.geom, 32719)))::numeric, 2) AS area_m2,
                ROUND(SUM(ST_Area(ST_Transform(p.geom, 32719)) / 10000)::numeric, 4) AS area_ha
            FROM parque p
            JOIN distrito_municipal d ON p.id_distrito = d.id_distrito
            JOIN macrodistrito m       ON d.id_macrodistrito = m.id_macrodistrito
            GROUP BY m.nombre
            ORDER BY area_m2 DESC
        """)
        por_macrodistrito = cur.fetchall()

        # 3. Equipos dañados por macrodistrito (ST_Contains)
        cur.execute("""
            SELECT
                m.nombre AS macrodistrito,
                COUNT(e.id_equipamiento) AS equipos_danados
            FROM macrodistrito m
            JOIN equipamiento_urbano e ON ST_Contains(m.geom, e.geom)
            WHERE e.estado_operativo = 'Dañado'
            GROUP BY m.nombre
            ORDER BY equipos_danados DESC
        """)
        equipos_danados = cur.fetchall()

        # 4. Vista diagnóstico ambiental (NDVI)
        cur.execute("SELECT * FROM vista_diagnostico_ambiental")
        diagnostico = cur.fetchall()

        # 5. Vista alerta forestal (NDVI crítico)
        cur.execute("""
            SELECT p.nombre, m.indice_ndvi_promedio, m.fecha_imagen
            FROM parque p
            JOIN monitoreo_raster_vegetal m ON p.id_parque = m.id_parque
            WHERE m.indice_ndvi_promedio < 0.55
        """)
        alertas_ndvi = cur.fetchall()

        conn.close()
        return render_template('analisis.html',
            area_total=area_total,
            por_macrodistrito=por_macrodistrito,
            equipos_danados=equipos_danados,
            diagnostico=diagnostico,
            alertas_ndvi=alertas_ndvi
        )
    except Exception as e:
        flash(f'Error en análisis espacial: {e}', 'danger')
        return render_template('analisis.html',
            area_total=None, por_macrodistrito=[],
            equipos_danados=[], diagnostico=[], alertas_ndvi=[]
        )


# =============================================================
if __name__ == '__main__':
    app.run(debug=True)
