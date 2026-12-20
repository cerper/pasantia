import io

from werkzeug.security import generate_password_hash

from app import (
    allowed_file,
    hay_datos_campana,
    _paginar_texto,
)
from models.models import Role, ReporteCompetencia, EstadoReporte, User, db


def login_user(client, email="prueba@example.com", password="secreto123", is_admin=False):
    from app import app

    with app.app_context():
        role_name = "Admin" if is_admin else "Usuario"
        role = Role.query.filter_by(nombre=role_name).first()
        user = User(
            nombre="Prueba",
            apellido="Usuario",
            email=email,
            contraseña=generate_password_hash(password),
            roles=[role],
        )
        db.session.add(user)
        db.session.commit()

    return client.post(
        "/",
        data={"correo": email, "contraseña": password},
        follow_redirects=True,
    )


def test_allowed_file_accepts_supported_extensions():
    assert allowed_file("foto.jpg")
    assert allowed_file("foto.JPEG")
    assert allowed_file("foto.webp")
    assert not allowed_file("documento.pdf")
    assert not allowed_file("sin_extension")


def test_hay_datos_campana_detecta_texto_imagen_y_marca_sin_campana():
    empty_image = io.BytesIO(b"")
    empty_image.filename = ""

    assert hay_datos_campana("Analisis", "", [empty_image], [], False)
    assert hay_datos_campana("", "Comentarios", [], [], False)
    assert hay_datos_campana("", "", [], [], True)
    assert not hay_datos_campana("", "", [], [], False)


def test_index_get_muestra_inicio_de_sesion(client):
    response = client.get("/")

    assert response.status_code == 200
    assert b"Iniciar" in response.data or b"Inicio" in response.data


def test_registro_sin_campos_muestra_error(client):
    response = client.post("/registro", data={})

    assert response.status_code == 302
    assert response.headers["Location"] == "/registro"
    with client.session_transaction() as session:
        assert ("error", "Por favor completa todos los campos.") in session["_flashes"]


def test_registro_y_login_crean_sesion(client):
    response = client.post(
        "/registro",
        data={
            "nombre": "Ana",
            "apellido": "Perez",
            "correo": "ana@example.com",
            "contraseña": "clave123",
            "rol": "Usuario",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200

    login_response = client.post(
        "/",
        data={"correo": "ana@example.com", "contraseña": "clave123"},
        follow_redirects=True,
    )

    assert login_response.status_code == 200


def test_login_incorrecto_no_inicia_sesion(client):
    response = client.post(
        "/",
        data={"correo": "nadie@example.com", "contraseña": "incorrecta"},
    )

    assert response.status_code == 302
    assert response.headers["Location"] == "/"
    with client.session_transaction() as session:
        assert ("error", "Correo o contraseña incorrectos.") in session["_flashes"]


def test_ruta_protegida_redirige_al_login(client):
    response = client.get("/gestion_reportes")

    assert response.status_code == 302
    assert "/?" in response.headers["Location"] or response.headers["Location"] == "/"


def test_usuario_sin_rol_admin_recibe_acceso_denegado(client):
    login_user(client, is_admin=False)

    response = client.get("/reportes/1/editar")

    assert response.status_code == 403
    assert b"Acceso denegado" in response.data


def test_creacion_de_reporte_sin_campanas(client):
    login_user(client, is_admin=True)

    response = client.post(
        "/reportes",
        data={
            "tipo_reporte": "competencia",
            "situacion_movistar": "Situacion actual Movistar",
            "situacion_digitel": "Situacion actual Digitel",
            "escenarios_json": '[{"categoria":"FAVORABLE","analisis":"Demanda creciente","curso_accion":"Mantener cobertura"}]',
            "no_campana_movistar": "1",
            "no_campana_digitel": "1",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200

    from app import app

    with app.app_context():
        reporte = ReporteCompetencia.query.first()
        assert reporte is not None
        assert reporte.estado == EstadoReporte.PENDIENTE
        assert reporte.situacion_movistar == "Situacion actual Movistar"


def test_paginar_texto_no_descarte_caracteres():
    texto = "A" * 35 + " " + "B" * 35

    paginas = _paginar_texto(texto, max_caracteres=40, caracteres_por_linea=20, max_lineas=2)

    assert "".join(paginas).replace(" ", "")
    assert "".join(paginas).strip() == texto.strip()
