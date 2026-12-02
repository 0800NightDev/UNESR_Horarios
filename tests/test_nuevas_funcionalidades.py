"""Pruebas automatizadas para las nuevas funcionalidades:
- Registro e inicio de sesión para múltiples usuarios
- Validación de contraseña del usuario logeado al vaciar datos
- Reporte de ambientes y su capacidad
- Campos opcionales teléfono y título del docente en nueva carga y edición
"""
from __future__ import annotations

import os
import shutil
import tempfile
from unittest.mock import patch
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="unesr_nuevas_tests_"))
os.environ["DB_BACKEND"] = "sqlite"
os.environ["DATABASE_PATH"] = str(TMP / "test_nuevas.db")
shutil.copy2(ROOT / "data" / "universidad_horarios.db", os.environ["DATABASE_PATH"])

from app import carga_multiple, constantes, db, importers, queries, reports  # noqa: E402
from app.web import app  # noqa: E402


class TestNuevasFuncionalidades(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        importers.importar_plan_estudio()
        cls.carreras = queries.carreras_con_pensum()

    def setUp(self):
        self.client = app.test_client()

    def _registrar_y_loguear(self, usuario: str, password: str, nombre: str):
        if not db.buscar_usuario(usuario):
            r_reg = self.client.post("/registro", data={
                "usuario": usuario,
                "nombre_completo": nombre,
                "email": f"{usuario}@unesr.edu.ve",
                "password": password,
                "confirm_password": password,
            }, follow_redirects=False)
            self.assertEqual(r_reg.status_code, 302)
        r_log = self.client.post("/login", data={
            "usuario": usuario,
            "password": password,
        }, follow_redirects=False)
        self.assertEqual(r_log.status_code, 302)

    # ── 1. Autenticación y registro de distintos usuarios ──────────────

    def test_rutas_protegidas_redirigen_sin_sesion(self):
        for ruta in ("/", "/nueva-carga", "/ambientes", "/docentes", "/reporte-ambientes"):
            with self.subTest(ruta=ruta):
                r = self.client.get(ruta, follow_redirects=False)
                self.assertEqual(r.status_code, 302)
                self.assertIn("/login", r.headers["Location"])

        r_api = self.client.get("/api/estadisticas")
        self.assertEqual(r_api.status_code, 401)

    def test_registro_validaciones_y_multiples_usuarios(self):
        # Contraseñas no coinciden
        r_bad = self.client.post("/registro", data={
            "usuario": "user_bad",
            "nombre_completo": "Usuario Prueba",
            "password": "clave123",
            "confirm_password": "otra",
        })
        self.assertEqual(r_bad.status_code, 200)
        self.assertIsNone(db.buscar_usuario("user_bad"))

        # Registrar dos usuarios distintos y verificar acceso independiente
        self._registrar_y_loguear("coord_uno", "clave111", "Coordinador Uno")
        r_dash1 = self.client.get("/")
        self.assertEqual(r_dash1.status_code, 200)
        self.assertIn(b"Coordinador Uno", r_dash1.data)

        u1 = db.buscar_usuario("coord_uno")
        self.assertIsNotNone(u1)
        self.assertNotEqual(u1["password_hash"], "clave111")

        # Cerrar sesión y entrar con segundo usuario
        r_out = self.client.get("/logout", follow_redirects=False)
        self.assertEqual(r_out.status_code, 302)
        self.assertEqual(self.client.get("/", follow_redirects=False).status_code, 302)

        self._registrar_y_loguear("coord_dos", "clave222", "Coordinador Dos")
        r_dash2 = self.client.get("/")
        self.assertEqual(r_dash2.status_code, 200)
        self.assertIn(b"Coordinador Dos", r_dash2.data)

        # Rechazar usuario duplicado
        r_dup = self.client.post("/registro", data={
            "usuario": "coord_uno",
            "nombre_completo": "Otro",
            "password": "clave999",
            "confirm_password": "clave999",
        })
        self.assertIn("ya está registrado".encode(), r_dup.data)

    # ── 2. Validación de clave del usuario logeado al eliminar datos ───

    def test_vaciar_valida_clave_del_usuario_logeado(self):
        self._registrar_y_loguear("usuario_a", "claveA123", "Usuario A")
        self._registrar_y_loguear("usuario_b", "claveB123", "Usuario B")
        # Queda logeado usuario_b

        # Crear una carga de prueba para asegurar que hay datos que vaciar
        carrera = self.carreras[0]["nombre"]
        r_carga = self.client.post("/nueva-carga", data={
            "profesor": "DOCENTE PARA VACIAR",
            "carrera": carrera,
            "materia": "Materia Vaciar Test",
            "bloque_dias_0": "Lunes",
            "bloque_inicio_0": "07:00",
            "bloque_fin_0": "07:45",
        }, follow_redirects=False)
        self.assertEqual(r_carga.status_code, 302)
        self.assertGreater(len(db.query("SELECT id FROM carga_academica")), 0)

        # Intentar vaciar sin clave -> rechazado, datos conservados
        self.client.post("/vaciar", data={"password": ""}, follow_redirects=True)
        self.assertGreater(len(db.query("SELECT id FROM carga_academica")), 0)

        # Intentar vaciar con la clave del OTRO usuario (usuario_a) -> rechazado
        r_otra = self.client.post("/vaciar", data={"password": "claveA123"}, follow_redirects=True)
        self.assertIn("Contraseña incorrecta".encode(), r_otra.data)
        self.assertGreater(len(db.query("SELECT id FROM carga_academica")), 0)

        # Intentar vaciar con la clave correcta del usuario logeado (usuario_b) -> éxito
        r_ok = self.client.post("/vaciar", data={"password": "claveB123"}, follow_redirects=True)
        self.assertIn("eliminadas".encode(), r_ok.data)
        self.assertEqual(db.query("SELECT id FROM carga_academica"), [])
        self.assertEqual(db.query("SELECT id FROM asignaciones_horario"), [])
        # Los usuarios se conservan intactos
        self.assertIsNotNone(db.buscar_usuario("usuario_a"))
        self.assertIsNotNone(db.buscar_usuario("usuario_b"))

    # ── 3. Reporte de ambientes y su capacidad ─────────────────────────

    def test_reporte_ambientes_y_capacidad(self):
        self._registrar_y_loguear("rep_user", "rep1234", "Usuario Reportes")

        r_page = self.client.get("/ambientes")
        self.assertEqual(r_page.status_code, 200)
        self.assertIn(b"/reporte-ambientes", r_page.data)
        self.assertIn("Reporte de ambientes y capacidad".encode(), r_page.data)

        r_rep = self.client.get("/reporte-ambientes")
        self.assertEqual(r_rep.status_code, 200)
        html = r_rep.data.decode("utf-8")
        self.assertIn("Reporte de Ambientes y Capacidad", html)
        self.assertIn("P1-01", html)
        self.assertIn("Capacidad total", html)
        self.assertIn("Subtotal", html)

        r_dl = self.client.get("/reporte-ambientes?descargar=1")
        self.assertEqual(r_dl.status_code, 200)
        self.assertIn("Reporte_Ambientes_Capacidad.html", r_dl.headers.get("Content-Disposition", ""))

    # ── 4. Campos opcionales teléfono y título del docente ─────────────

    def test_normalizar_telefono_y_titulo(self):
        self.assertEqual(db.normalizar_telefono(""), "")
        self.assertEqual(db.normalizar_telefono(None), "")
        self.assertEqual(db.normalizar_telefono("0414-1234567"), "0414-1234567")
        self.assertEqual(db.normalizar_telefono("+58 412 123 4567"), "+58 412 123 4567")
        with self.assertRaises(ValueError):
            db.normalizar_telefono("abc123")
        with self.assertRaises(ValueError):
            db.normalizar_telefono("123")

        self.assertEqual(db.normalizar_titulo(""), "")
        self.assertEqual(db.normalizar_titulo("  MSc.  en   Educación "), "MSc. en Educación")

    def test_telefono_y_titulo_en_nueva_carga_individual_y_multiple(self):
        self._registrar_y_loguear("carga_user", "carga123", "Usuario Carga")
        carrera = self.carreras[0]["nombre"]

        # Verificar que formulario contiene los nuevos campos opcionales
        html_nc = self.client.get("/nueva-carga").data.decode("utf-8")
        self.assertIn('name="telefono"', html_nc)
        self.assertIn('name="titulo"', html_nc)
        self.assertIn('data-campo="telefono"', html_nc)
        self.assertIn('data-campo="titulo"', html_nc)
        self.assertIn(constantes.TITULOS_DOCENTE[0], html_nc)

        # 1) Ficha individual CON teléfono y título
        r1 = self.client.post("/nueva-carga", data={
            "profesor": "DOCENTE CON TELEFONO Y TITULO",
            "cedula": "V-20123456",
            "telefono": "0414-5551234",
            "titulo": "MSc.",
            "email": "doc@unesr.edu.ve",
            "condicion": "Ordinario",
            "carrera": carrera,
            "materia": "Materia Tel Titulo Individual",
            "bloque_dias_0": "Lunes",
            "bloque_inicio_0": "07:00",
            "bloque_fin_0": "07:45",
        }, follow_redirects=False)
        self.assertEqual(r1.status_code, 302)

        prof1 = db.query(
            "SELECT telefono, titulo FROM profesores WHERE nombre=?",
            ("DOCENTE CON TELEFONO Y TITULO",),
        )[0]
        self.assertEqual(prof1["telefono"], "0414-5551234")
        self.assertEqual(prof1["titulo"], "MSc.")

        # 2) Ficha individual SIN teléfono ni título (deben ser opcionales)
        r2 = self.client.post("/nueva-carga", data={
            "profesor": "DOCENTE SIN OPCIONALES",
            "carrera": carrera,
            "materia": "Materia Sin Opcionales",
            "bloque_dias_0": "Martes",
            "bloque_inicio_0": "07:00",
            "bloque_fin_0": "07:45",
        }, follow_redirects=False)
        self.assertEqual(r2.status_code, 302)

        prof2 = db.query(
            "SELECT telefono, titulo FROM profesores WHERE nombre=?",
            ("DOCENTE SIN OPCIONALES",),
        )[0]
        self.assertEqual(prof2["telefono"], "")
        self.assertEqual(prof2["titulo"], "")

        # 3) Carga múltiple JSON (/api/carga-multiple) con teléfono y título
        r3 = self.client.post("/api/carga-multiple", json={
            "filas": [{
                "indice_ui": 0,
                "profesor": "DOCENTE MULTIPLE TEL TITULO",
                "telefono": "+58 412 9876543",
                "titulo": "Dr.",
                "carrera": carrera,
                "materia": "Materia Multiple Tel Tit",
                "horarios": [{"dias": ["Miércoles"], "hora_inicio": "07:00", "hora_fin": "07:45"}],
            }]
        })
        self.assertEqual(r3.status_code, 200)
        self.assertTrue(r3.get_json()["ok"])
        prof3 = db.query(
            "SELECT id, telefono, titulo FROM profesores WHERE nombre=?",
            ("DOCENTE MULTIPLE TEL TITULO",),
        )[0]
        self.assertEqual(prof3["telefono"], "+58 412 9876543")
        self.assertEqual(prof3["titulo"], "Dr.")

        # 4) Edición desde /docentes y visualización en /docente/<id> y opciones_carga
        r_edit = self.client.post("/docentes", data={
            "accion": "editar",
            "id": str(prof3["id"]),
            "nombre": "DOCENTE MULTIPLE TEL TITULO",
            "cedula": "V-12345678",
            "telefono": "0424-1112233",
            "titulo": "PhD.",
            "email": "dr@unesr.edu.ve",
            "condicion": "Titular",
            "mencion": "Educación",
        })
        self.assertEqual(r_edit.status_code, 200)
        self.assertIn(b"0424-1112233", r_edit.data)
        self.assertIn(b"PhD.", r_edit.data)

        r_det = self.client.get(f"/docente/{prof3['id']}")
        self.assertEqual(r_det.status_code, 200)
        self.assertIn(b"0424-1112233", r_det.data)
        self.assertIn(b"PhD.", r_det.data)

        opc = queries.opciones_carga()
        info = opc["profesores_info"][db.normalizar("DOCENTE MULTIPLE TEL TITULO")]
        self.assertEqual(info["telefono"], "0424-1112233")
        self.assertEqual(info["titulo"], "PhD.")

    def test_backend_auto_cae_a_sqlite_si_supabase_no_responde(self):
        with patch.dict(os.environ, {
            "DB_BACKEND": "auto",
            "SUPABASE_URL": "https://no-existe-test.invalid",
            "SUPABASE_KEY": "clave-prueba",
        }):
            with patch.object(db, "_supabase_disponible", return_value=False):
                self.assertEqual(db.backend_activo(), "sqlite")
            with patch.object(db, "_supabase_disponible", return_value=True):
                self.assertEqual(db.backend_activo(), "supabase")


if __name__ == "__main__":
    unittest.main(verbosity=2)
