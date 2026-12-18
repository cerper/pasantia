import os
import json
import uuid
from io import BytesIO
from flask import Flask, render_template, render_template_string, redirect, request, url_for, flash, send_file
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from functools import wraps
from flask_migrate import Migrate
from sqlalchemy_utils import database_exists, create_database 
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt
from dotenv import load_dotenv
from PIL import Image
from datetime import datetime, timezone

from models.models import (
    CampanaImagen,
    EscenarioAccion,
    EscenarioCategoria,
    EstadoReporte,
    ReporteCompetencia,
    Role,
    SeguimientoCampana,
    User,
    db,
)

# 1. Cargar dotenv de primero
load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = '1234'

# Conexión a MariaDB
app.config['SQLALCHEMY_DATABASE_URI'] = 'mariadb+mariadbconnector://david:1234@localhost:3306/proyecto_movilnet'

app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'clave_por_defecto_desarrollo')
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = os.path.join('static', 'uploads')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'jfif', 'webp'}
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

db.init_app(app)
migrate = Migrate(app, db)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

with app.app_context():
    if not database_exists(app.config['SQLALCHEMY_DATABASE_URI']):
        create_database(app.config['SQLALCHEMY_DATABASE_URI'])
    db.create_all()

    # Insertar roles por defecto si no existen
    roles_iniciales = ['Admin', 'Usuario']
    for r in roles_iniciales:
        if not Role.query.filter_by(nombre=r).first():
            db.session.add(Role(nombre=r))
    db.session.commit()
def allowed_file(filename):
    """Return True if filename has an allowed extension."""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def guardar_imagen(archivo):
    """Guarda una imagen y devuelve la ruta relativa que se persiste en la DB."""
    if not archivo or not archivo.filename or not allowed_file(archivo.filename):
        return None

    nombre_original = secure_filename(archivo.filename)
    extension = os.path.splitext(nombre_original)[1].lower()
    nombre_unico = f"{uuid.uuid4().hex}{extension}"
    archivo.save(os.path.join(app.config['UPLOAD_FOLDER'], nombre_unico))
    return os.path.join('uploads', nombre_unico), nombre_original


def guardar_metrica(archivo):
    """Guarda la primera métrica seleccionada y rechaza archivos no válidos."""
    if not archivo or not archivo.filename:
        return None
    resultado = guardar_imagen(archivo)
    if not resultado:
        raise ValueError(
            f"La imagen de métricas '{archivo.filename}' no tiene un formato permitido."
        )
    return resultado


def hay_datos_campana(analisis, comentarios, imagenes, imagen_metrica, no_hubo):
    return bool(
        no_hubo
        or (analisis and analisis.strip())
        or (comentarios and comentarios.strip())
        or any(archivo and archivo.filename for archivo in imagenes)
        or any(archivo and archivo.filename for archivo in imagen_metrica)
    )



# --- DECORADOR PERSONALIZADO PARA CONTROL DE ROLES ---
def requiere_rol(nombre_rol):
    def decorator(f):
        @wraps(f)
        @login_required
        def decorated_function(*args, **kwargs):
            if not current_user.tiene_rol(nombre_rol):
                return "Acceso denegado: No tienes el rol necesario.", 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator

# --- RUTAS ---
@app.route('/', methods=["GET", "POST"])
def index():
    if request.method == "POST":
        email = request.form.get("correo")
        contraseña = request.form.get("contraseña")
        usuario = User.query.filter_by(email=email).first()
        if usuario and check_password_hash(usuario.contraseña, contraseña):
            login_user(usuario)
            flash('¡Inicio de sesión exitoso!', 'success')
            return redirect(url_for('reportes'))
        else:
            flash('Correo o contraseña incorrectos.', 'error')
            return redirect(url_for('index'))
    return render_template("index.html")

@app.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    return redirect(url_for('index'))

@app.route("/registro", methods=["GET", "POST"])
def registro():
    if request.method == "POST":
        nombre = request.form.get("nombre")
        apellido = request.form.get("apellido")
        email = request.form.get("correo")
        contraseña = request.form.get("contraseña")
        rol = request.form.get("rol")

        if not nombre or not email or not contraseña or not rol:
            flash('Por favor completa todos los campos.', 'error')
            return redirect(url_for('registro'))

        rol_obj = Role.query.filter_by(nombre=rol).first()
       

        try:
            password_hashed = generate_password_hash(contraseña)
            nuevo_usuario = User(
                nombre=nombre,
                apellido=apellido,
                email=email,
                contraseña=password_hashed,
                roles=[rol_obj]
            )
            
            # Persistencia en base de datos
            db.session.add(nuevo_usuario)
            db.session.commit()  
            flash('¡Registro exitoso! Ahora puedes iniciar sesión.', 'success')
            return redirect(url_for('index'))

        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"Error de Base de Datos: {e}")
            flash('Ocurrió un error al guardar el usuario.', 'error')
            return redirect(url_for('registro'))

    return render_template("registro.html")
@app.route("/reportes",  methods=["GET", "POST"])
@login_required
def reportes():
    if request.method == "POST":
        archivos_guardados = []
        try:
            escenarios = json.loads(request.form.get("escenarios_json", "[]"))
            if not isinstance(escenarios, list):
                raise ValueError("El formato de escenarios no es válido.")

            situacion_movistar = request.form.get("situacion_movistar", "").strip()
            situacion_digitel = request.form.get("situacion_digitel", "").strip()
            escenarios_validos = []
            for escenario in escenarios:
                if not isinstance(escenario, dict):
                    raise ValueError("Uno de los escenarios no es válido.")

                categoria = str(escenario.get("categoria", "")).strip().upper()
                analisis = str(escenario.get("analisis", "")).strip()
                curso_accion = str(escenario.get("curso_accion", "")).strip()
                if categoria not in EscenarioCategoria.__members__:
                    raise ValueError(f"Categoría de escenario inválida: {categoria}")
                if not analisis or not curso_accion:
                    raise ValueError("Cada escenario debe tener análisis y curso de acción.")
                escenarios_validos.append((categoria, analisis, curso_accion))

            hay_datos_campanas = False
            for _, clave in (("Movistar", "movistar"), ("Digitel", "digitel")):
                hay_datos_campanas = hay_datos_campanas or hay_datos_campana(
                    request.form.get(f"campana_{clave}_analisis", "").strip(),
                    request.form.get(f"campana_{clave}_comentarios", "").strip(),
                    request.files.getlist(f"campana_{clave}_imagenes"),
                    request.files.getlist(f"campana_{clave}_metrica_imagen"),
                    request.form.get(f"no_campana_{clave}") == "1",
                )

            if not (situacion_movistar and situacion_digitel):
                raise ValueError("Debes completar la situación actual de Movistar y Digitel.")

            if not escenarios_validos:
                raise ValueError("Debes agregar al menos un escenario con análisis y curso de acción.")

            for operadora, clave in (("Movistar", "movistar"), ("Digitel", "digitel")):
                no_hubo = request.form.get(f"no_campana_{clave}") == "1"
                analisis = request.form.get(f"campana_{clave}_analisis", "").strip()
                comentarios = request.form.get(f"campana_{clave}_comentarios", "").strip()

                if no_hubo:
                    continue

                if not analisis or not comentarios:
                    raise ValueError(f"Debes completar el análisis y comentarios de la campaña de {operadora} o marcar que no hubo campaña.")

            reporte = ReporteCompetencia(
                estado=EstadoReporte.PENDIENTE,
                tipo_reporte=request.form.get("tipo_reporte") or "competencia",
                situacion_movistar=situacion_movistar,
                situacion_digitel=situacion_digitel,
            )
            db.session.add(reporte)

            for categoria, analisis, curso_accion in escenarios_validos:
                reporte.escenarios.append(EscenarioAccion(
                    categoria=EscenarioCategoria[categoria],
                    analisis=analisis,
                    curso_accion=curso_accion,
                ))

            campanas = (
                ("Movistar", "movistar"),
                ("Digitel", "digitel"),
            )
            for operadora, clave in campanas:
                no_hubo = request.form.get(f"no_campana_{clave}") == "1"
                imagenes = request.files.getlist(f"campana_{clave}_imagenes")
                imagen_metrica = request.files.getlist(f"campana_{clave}_metrica_imagen")
                analisis = request.form.get(f"campana_{clave}_analisis", "").strip()
                comentarios = request.form.get(f"campana_{clave}_comentarios", "").strip()

                if not hay_datos_campana(analisis, comentarios, imagenes, imagen_metrica, no_hubo):
                    continue

                seguimiento = SeguimientoCampana(
                    operadora=operadora,
                    analisis=analisis,
                    comentarios=comentarios,
                )
                reporte.seguimientos.append(seguimiento)

                for archivo in imagenes:
                    resultado = guardar_imagen(archivo)
                    if resultado:
                        ruta, nombre_original = resultado
                        archivos_guardados.append(os.path.join(app.config['UPLOAD_FOLDER'], os.path.basename(ruta)))
                        seguimiento.imagenes.append(CampanaImagen(
                            ruta_imagen=ruta,
                            nombre_original=nombre_original,
                        ))

                for archivo in imagen_metrica:
                    resultado = guardar_metrica(archivo)
                    if resultado:
                        ruta, _ = resultado
                        archivos_guardados.append(os.path.join(app.config['UPLOAD_FOLDER'], os.path.basename(ruta)))
                        seguimiento.imagen_metrica = ruta
                        break

            db.session.commit()
            flash("Reporte guardado y enviado a revisión.", "success")
        except (ValueError, json.JSONDecodeError) as error:
            db.session.rollback()
            for ruta in archivos_guardados:
                if os.path.exists(ruta):
                    os.remove(ruta)
            flash(str(error), "error")
        except (SQLAlchemyError, OSError):
            db.session.rollback()
            for ruta in archivos_guardados:
                if os.path.exists(ruta):
                    os.remove(ruta)
            flash("No se pudo guardar el reporte.", "error")

        return redirect(url_for("gestion_reportes"))

    return render_template("reportes.html")

@app.route("/gestion_reportes")
@login_required
def gestion_reportes():
    reportes = ReporteCompetencia.query.order_by(ReporteCompetencia.updated_at.desc()).all()
    return render_template("dashboard.html", reportes=reportes)


@app.route("/reportes/<int:reporte_id>/editar", methods=["GET", "POST"])
@requiere_rol("Admin")
def editar_reporte(reporte_id):
    reporte = ReporteCompetencia.query.get_or_404(reporte_id)
    if reporte.estado not in (EstadoReporte.BORRADOR, EstadoReporte.PENDIENTE, EstadoReporte.APROBADO):
        flash("Este reporte no puede editarse en su estado actual.", "error")
        return redirect(url_for("gestion_reportes"))

    if request.method == "POST":
        try:
            escenarios = json.loads(request.form.get("escenarios_json", "[]"))
            if not isinstance(escenarios, list):
                raise ValueError("El formato de escenarios no es válido.")

            imagenes_eliminadas = []
            ids_imagenes = request.form.getlist("eliminar_imagenes")
            if ids_imagenes:
                imagenes = CampanaImagen.query.filter(
                    CampanaImagen.id.in_(ids_imagenes)
                ).all()
                if len(imagenes) != len(set(ids_imagenes)) or any(
                    imagen.campana.reporte_id != reporte.id for imagen in imagenes
                ):
                    raise ValueError("Una de las imágenes seleccionadas no pertenece al reporte.")
                for imagen in imagenes:
                    imagenes_eliminadas.append(imagen.ruta_imagen)
                    db.session.delete(imagen)

            reporte.tipo_reporte = request.form.get("tipo_reporte", "competencia").strip()
            reporte.situacion_movistar = request.form.get("situacion_movistar", "").strip()
            reporte.situacion_digitel = request.form.get("situacion_digitel", "").strip()
            reporte.escenarios.clear()

            for escenario in escenarios:
                categoria = str(escenario.get("categoria", "")).strip().upper()
                if categoria not in EscenarioCategoria.__members__:
                    raise ValueError(f"Categoría de escenario inválida: {categoria}")
                reporte.escenarios.append(EscenarioAccion(
                    categoria=EscenarioCategoria[categoria],
                    analisis=str(escenario.get("analisis", "")).strip(),
                    curso_accion=str(escenario.get("curso_accion", "")).strip(),
                ))

            for operadora, clave in (("Movistar", "movistar"), ("Digitel", "digitel")):
                seguimiento = next((item for item in reporte.seguimientos if item.operadora == operadora), None)
                if seguimiento is None:
                    seguimiento = SeguimientoCampana(operadora=operadora)
                    reporte.seguimientos.append(seguimiento)

                if request.form.get(f"eliminar_metrica_{clave}") == "1":
                    if seguimiento.imagen_metrica:
                        imagenes_eliminadas.append(seguimiento.imagen_metrica)
                    seguimiento.imagen_metrica = None

                seguimiento.analisis = request.form.get(f"campana_{clave}_analisis", "").strip()
                seguimiento.comentarios = request.form.get(f"campana_{clave}_comentarios", "").strip()

                for archivo in request.files.getlist(f"campana_{clave}_imagenes"):
                    resultado = guardar_imagen(archivo)
                    if resultado:
                        ruta, nombre_original = resultado
                        seguimiento.imagenes.append(CampanaImagen(
                            ruta_imagen=ruta,
                            nombre_original=nombre_original,
                        ))
                for archivo in request.files.getlist(f"campana_{clave}_metrica_imagen"):
                    resultado = guardar_metrica(archivo)
                    if resultado:
                        seguimiento.imagen_metrica = resultado[0]
                        break

            reporte.estado = EstadoReporte.APROBADO
            reporte.updated_at = datetime.now(timezone.utc)
            db.session.commit()
            for ruta in imagenes_eliminadas:
                ruta_archivo = os.path.join(app.config["UPLOAD_FOLDER"], os.path.basename(ruta))
                if os.path.exists(ruta_archivo):
                    os.remove(ruta_archivo)
            flash("Los cambios del borrador se guardaron correctamente.", "success")
            return redirect(url_for("gestion_reportes"))
        except (ValueError, json.JSONDecodeError, SQLAlchemyError, OSError) as error:
            db.session.rollback()
            flash(str(error) if isinstance(error, ValueError) else "No se pudo guardar la edición del reporte.", "error")

    seguimientos = {item.operadora.lower(): item for item in reporte.seguimientos}
    return render_template("editar_reporte.html", reporte=reporte, seguimientos=seguimientos, guardado=request.args.get("guardado") == "1")


def _agregar_texto(slide, texto, left, top, width, height, font_size=18, color=(31, 31, 31), bold=False):
    caja = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    marco = caja.text_frame
    marco.clear()
    marco.word_wrap = True
    for indice, parrafo_texto in enumerate(str(texto or "Sin información.").split("\n")):
        if indice == 0:
            parrafo = marco.paragraphs[0]
            parrafo.text = parrafo_texto
        else:
            parrafo = marco.paragraphs[0]
            parrafo.add_line_break()
            parrafo.add_run().text = parrafo_texto
    parrafo = marco.paragraphs[0]
    for run in parrafo.runs:
        run.font.name = "Aptos"
        run.font.size = Pt(font_size)
        run.font.bold = bold
        run.font.color.rgb = RGBColor(*color)
    parrafo.space_after = Pt(6)
    return caja


def _paginar_texto(texto, max_caracteres, caracteres_por_linea, max_lineas):
    """Divide el texto en partes consecutivas sin descartar caracteres."""
    texto = str(texto or "Sin información.")
    paginas = []

    def contar_lineas(contenido):
        lineas = 1
        caracteres_linea = 0
        for caracter in contenido:
            if caracter == "\n":
                lineas += 1
                caracteres_linea = 0
            else:
                if caracteres_linea == caracteres_por_linea:
                    lineas += 1
                    caracteres_linea = 0
                caracteres_linea += 1
        return lineas

    while len(texto) > max_caracteres or contar_lineas(texto) > max_lineas:
        corte = min(len(texto), max_caracteres)
        if contar_lineas(texto[:corte]) > max_lineas:
            lineas = 1
            caracteres_linea = 0
            for indice, caracter in enumerate(texto[:corte]):
                if caracter == "\n":
                    lineas += 1
                    caracteres_linea = 0
                else:
                    if caracteres_linea == caracteres_por_linea:
                        lineas += 1
                        caracteres_linea = 0
                    caracteres_linea += 1
                if lineas > max_lineas:
                    corte = indice
                    break

        espacio = texto.rfind(" ", 0, corte)
        if espacio > 0:
            corte = espacio + 1
        if corte <= 0:
            corte = min(len(texto), max_caracteres)
        paginas.append(texto[:corte])
        texto = texto[corte:]

    if texto or not paginas:
        paginas.append(texto)
    return paginas


def _estilo_slide(slide, titulo, subtitulo=None):
    fondo = slide.background.fill
    fondo.solid()
    fondo.fore_color.rgb = RGBColor(244, 244, 244)
    banda = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(13.333), Inches(0.22))
    banda.fill.solid()
    banda.fill.fore_color.rgb = RGBColor(201, 59, 59)
    banda.line.fill.background()
    _agregar_texto(slide, titulo, 0.65, 0.55, 12, 0.55, 26, (201, 59, 59), True)
    if subtitulo:
        _agregar_texto(slide, subtitulo, 0.65, 1.12, 12, 0.3, 10, (115, 115, 115))


def _imagen_para_pptx(ruta_imagen):
    if os.path.splitext(ruta_imagen)[1].lower() != ".webp":
        return ruta_imagen

    imagen_convertida = BytesIO()
    with Image.open(ruta_imagen) as imagen:
        imagen.convert("RGB").save(imagen_convertida, format="PNG")
    imagen_convertida.seek(0)
    return imagen_convertida


def generar_pptx(reporte):
    presentacion = Presentation()
    presentacion.slide_width = Inches(13.333)
    presentacion.slide_height = Inches(7.5)
    layout = presentacion.slide_layouts[6]

    portada = presentacion.slides.add_slide(layout)
    _estilo_slide(portada, "Análisis de la competencia", "Movilnet Intelligence")
    _agregar_texto(portada, f"Reporte #{reporte.id}", 0.8, 2.35, 11.8, 0.8, 34, (31, 31, 31), True)
    _agregar_texto(portada, f"Tipo: {reporte.tipo_reporte.capitalize()}\nActualizado: {reporte.updated_at.strftime('%d/%m/%Y %H:%M')}", 0.85, 3.35, 5.5, 1.0, 16, (115, 115, 115))
    _agregar_texto(portada, "Inteligencia competitiva", 0.85, 6.55, 5, 0.3, 11, (201, 59, 59), True)

    paginas_situacion = (
        _paginar_texto(reporte.situacion_movistar, 400, 48, 12),
        _paginar_texto(reporte.situacion_digitel, 400, 48, 12),
    )
    for indice_pagina in range(max(map(len, paginas_situacion))):
        situacion = presentacion.slides.add_slide(layout)
        titulo = "Situación actual" if indice_pagina == 0 else "Situación actual (continuación)"
        _estilo_slide(situacion, titulo, "Lectura comparativa de operadores")
        for left, nombre, paginas in (
            (0.7, "Movistar", paginas_situacion[0]),
            (6.85, "Digitel", paginas_situacion[1]),
        ):
            panel = situacion.shapes.add_shape(5, Inches(left), Inches(1.75), Inches(5.75), Inches(4.7))
            panel.fill.solid()
            panel.fill.fore_color.rgb = RGBColor(255, 255, 255)
            panel.line.color.rgb = RGBColor(229, 229, 229)
            _agregar_texto(situacion, nombre, left + 0.3, 2.05, 5.1, 0.4, 20, (201, 59, 59), True)
            if indice_pagina < len(paginas):
                _agregar_texto(situacion, paginas[indice_pagina], left + 0.3, 2.65, 5.1, 3.3, 15)

    for indice, escenario in enumerate(reporte.escenarios, 1):
        paginas_analisis = _paginar_texto(escenario.analisis, 400, 42, 12)
        paginas_accion = _paginar_texto(escenario.curso_accion, 400, 42, 12)
        total_paginas = max(len(paginas_analisis), len(paginas_accion))
        for indice_pagina in range(total_paginas):
            slide = presentacion.slides.add_slide(layout)
            titulo = f"Escenario {indice}: {escenario.categoria.value}"
            if total_paginas > 1:
                titulo += f" (continuación {indice_pagina + 1}/{total_paginas})"
            _estilo_slide(slide, titulo, "Análisis y curso de acción estratégico")
            _agregar_texto(slide, "ANÁLISIS", 0.8, 1.85, 5.8, 0.3, 11, (201, 59, 59), True)
            if indice_pagina < len(paginas_analisis):
                _agregar_texto(slide, paginas_analisis[indice_pagina], 0.8, 2.25, 5.7, 3.8, 17)
            _agregar_texto(slide, "CURSO DE ACCIÓN", 6.95, 1.85, 5.5, 0.3, 11, (201, 59, 59), True)
            if indice_pagina < len(paginas_accion):
                _agregar_texto(slide, paginas_accion[indice_pagina], 6.95, 2.25, 5.55, 3.8, 17)

    for seguimiento in reporte.seguimientos:
        paginas_analisis = _paginar_texto(seguimiento.analisis, 180, 55, 6)
        paginas_comentarios = _paginar_texto(seguimiento.comentarios, 130, 55, 4)
        analisis_restante = "".join(paginas_analisis[1:])
        comentarios_restantes = "".join(paginas_comentarios[1:])
        continuaciones_analisis = _paginar_texto(analisis_restante, 500, 110, 6) if analisis_restante else []
        continuaciones_comentarios = _paginar_texto(comentarios_restantes, 500, 110, 6) if comentarios_restantes else []

        slide = presentacion.slides.add_slide(layout)
        _estilo_slide(slide, f"Seguimiento de campaña: {seguimiento.operadora}", "Campañas, percepción y métricas")
        _agregar_texto(slide, "ANÁLISIS DE CAMPAÑA", 0.8, 1.8, 5.7, 0.3, 11, (201, 59, 59), True)
        _agregar_texto(slide, paginas_analisis[0], 0.8, 2.2, 5.7, 1.8, 15)
        _agregar_texto(slide, "COMENTARIOS DE USUARIOS", 0.8, 4.25, 5.7, 0.3, 11, (201, 59, 59), True)
        _agregar_texto(slide, paginas_comentarios[0], 0.8, 4.65, 5.7, 1.3, 15)

        for indice_pagina in range(max(len(continuaciones_analisis), len(continuaciones_comentarios))):
            slide = presentacion.slides.add_slide(layout)
            _estilo_slide(
                slide,
                f"Seguimiento de campaña: {seguimiento.operadora} (continuación)",
                f"Contenido adicional · Lámina {indice_pagina + 1}",
            )
            if indice_pagina < len(continuaciones_analisis):
                _agregar_texto(slide, "ANÁLISIS DE CAMPAÑA", 0.8, 1.8, 11.8, 0.3, 11, (201, 59, 59), True)
                _agregar_texto(slide, continuaciones_analisis[indice_pagina], 0.8, 2.2, 11.8, 1.8, 15)
            if indice_pagina < len(continuaciones_comentarios):
                _agregar_texto(slide, "COMENTARIOS DE USUARIOS", 0.8, 4.25, 11.8, 0.3, 11, (201, 59, 59), True)
                _agregar_texto(slide, continuaciones_comentarios[indice_pagina], 0.8, 4.65, 11.8, 1.8, 15)

        rutas_imagenes = [
            os.path.join(app.config["UPLOAD_FOLDER"], os.path.basename(imagen.ruta_imagen))
            for imagen in seguimiento.imagenes
        ]
        if seguimiento.imagen_metrica:
            rutas_imagenes.append(
                os.path.join(app.config["UPLOAD_FOLDER"], os.path.basename(seguimiento.imagen_metrica))
            )
        rutas_imagenes = [ruta for ruta in rutas_imagenes if os.path.exists(ruta)]

        for inicio_grupo in range(0, len(rutas_imagenes), 4):
            grupo = rutas_imagenes[inicio_grupo:inicio_grupo + 4]
            if inicio_grupo:
                slide = presentacion.slides.add_slide(layout)
                _estilo_slide(
                    slide,
                    f"Imágenes de campaña: {seguimiento.operadora}",
                    "Imágenes adicionales del seguimiento",
                )
            for indice, ruta_imagen in enumerate(grupo):
                fila, columna = divmod(indice, 2)
                left = 7.1 + columna * 2.75 if inicio_grupo == 0 else 1.0 + columna * 6.0
                top = 2.0 + fila * 2.05 if inicio_grupo == 0 else 1.75 + fila * 2.55
                width = 2.5 if inicio_grupo == 0 else 5.4
                height = 1.8 if inicio_grupo == 0 else 2.3
                slide.shapes.add_picture(
                    _imagen_para_pptx(ruta_imagen),
                    Inches(left),
                    Inches(top),
                    width=Inches(width),
                    height=Inches(height),
                )

    salida = BytesIO()
    presentacion.save(salida)
    salida.seek(0)
    return salida


@app.route("/reportes/<int:reporte_id>/presentacion")
@login_required
def crear_presentacion(reporte_id):
    reporte = ReporteCompetencia.query.get_or_404(reporte_id)
    return render_template("presentacion.html", reporte=reporte)


@app.route("/reportes/<int:reporte_id>/presentacion/pptx")
@login_required
def descargar_presentacion(reporte_id):
    reporte = ReporteCompetencia.query.get_or_404(reporte_id)
    archivo = generar_pptx(reporte)
    return send_file(
        archivo,
        as_attachment=True,
        download_name=f"analisis_competencia_reporte_{reporte.id}.pptx",
        mimetype="application/vnd.openxmlformats-officedocument.presentationml.presentation",
    )


if __name__ == '__main__':
    app.run(debug=True)