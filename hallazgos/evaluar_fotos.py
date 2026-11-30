"""Evaluación ampliada de Hallazgos.

Calcula los indicadores del informe (primera sugerencia, tres primeras, falsas
alertas y referencia por palabras) y repite la prueba publicando los objetos
que tienen fotografía de cuatro maneras: como en evaluar.py, solo con foto
(fondo blanco y fondo negro) y con foto más texto.

Uso, con los modelos ya descargados (python hallazgos/modelos.py):
    python hallazgos/evaluar_fotos.py [resultados.json]
Si el script está fuera del repositorio, indica primero su carpeta:
    python evaluar_fotos.py RUTA_DEL_REPO [resultados.json]
"""
import base64
import gc
import io
import json
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

import numpy as np
from PIL import Image

sys.stdout.reconfigure(encoding="utf-8")
ARGUMENTOS = sys.argv[1:]
if ARGUMENTOS and Path(ARGUMENTOS[0]).is_dir():
    RAIZ = Path(ARGUMENTOS.pop(0)).resolve()
else:
    RAIZ = Path(__file__).resolve().parent.parent
SALIDA = Path(ARGUMENTOS[0]) if ARGUMENTOS else None
sys.path.insert(0, str(RAIZ / "hallazgos"))
import servidor as s  # noqa: E402

# Los mismos ocho hallazgos de evaluar.py. La tercera columna es la foto disponible.
OBJETOS = [
    ("taza", "", "hallazgos/taza-prueba.jpg"),
    ("mochila", "Mochila verde de tela", None),
    ("llaves", "Juego de llaves con aro metálico", None),
    ("audífonos", "Audífonos negros de diadema", "app/img/audifonos.webp"),
    ("botella", "Botella térmica azul de acero", None),
    ("bolso", "Bolso negro con dos asas", "app/img/bolso.webp"),
    ("lentes", "Lentes oscuros de marco redondo", "app/img/gafas.webp"),
    ("reloj", "Reloj de pulsera con correa café", "app/img/reloj.webp"),
]
# Las doce consultas de evaluar.py, sin cambios. El número es el objeto correcto.
CONSULTAS = [
    ("Perdí una taza de café", 0),
    ("Mi morral verde de tela", 1),
    ("Se me perdió mi llavero de metal", 2),
    ("Unos auriculares negros grandes", 3),
    ("Mi termo azul para el agua", 4),
    ("Una cartera negra con asas", 5),
    ("Mis gafas de sol redondas", 6),
    ("Mi reloj de cuero marrón", 7),
    ("Un paraguas amarillo plegable", None),
    ("Un libro de álgebra", None),
    ("Mi pelota de fútbol", None),
    ("Una bufanda roja de lana", None),
]
# Consultas mínimas con plantilla fija: «Perdí» + el título que la web da a cada foto.
PLANTILLA = [
    ("Perdí una taza de café", 0),
    ("Perdí unos audífonos de diadema", 3),
    ("Perdí un bolso negro", 5),
    ("Perdí unas gafas de sol", 6),
    ("Perdí un reloj de cuero", 7),
]
CON_FOTO = [3, 5, 6, 7]
VACIAS = set("a de del mi me con el los se una un para unos en".split())


def foto_b64(ruta, fondo):
    """JPEG en base64. El fondo sustituye a la transparencia del archivo original."""
    with Image.open(RAIZ / ruta) as im:
        if im.mode == "RGBA":
            im = Image.alpha_composite(Image.new("RGBA", im.size, fondo), im)
        salida = io.BytesIO()
        im.convert("RGB").save(salida, format="JPEG", quality=80)
    return base64.b64encode(salida.getvalue()).decode()


def publicar(tipo, descripcion, foto=""):
    return s.accion("/api/publicar", dict(tipo=tipo, descripcion=descripcion, foto=foto,
                                          zona="Centro", fecha="2026-11-20"))


def fila(uid):
    with s.conectar() as c:
        r = c.execute("SELECT pie, vector FROM reporte WHERE id=?", (uid,)).fetchone()
    return r["pie"], np.frombuffer(r["vector"], np.float32)


def palabras(texto):
    """La misma normalización que define evaluar.py en words()."""
    plano = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
    return set(re.findall(r"[a-z]+", plano)) - VACIAS


def condicion(nombre, modo, fondo, consultas):
    """Publica los ocho hallazgos según el modo y ejecuta las consultas."""
    carpeta = tempfile.TemporaryDirectory()
    s.DB = str(Path(carpeta.name) / "prueba.sqlite")
    s.iniciar()
    ids, pies, vectores = [], [], []
    for i, (_, texto, ruta) in enumerate(OBJETOS):
        usar_foto = i == 0 or (i in CON_FOTO and modo != "texto")
        usar_texto = texto if (i not in CON_FOTO or modo != "foto") else ""
        r = publicar("encontrado", usar_texto, foto_b64(ruta, fondo) if usar_foto else "")
        pie, vector = fila(r["id"])
        ids.append(r["id"]); pies.append(pie); vectores.append(vector)
    filas = []
    for texto, correcto in consultas:
        r = publicar("perdido", texto)
        orden = [ids.index(c["id"]) for c in s.accion("/api/ver", r)["candidatos"]]
        _, v = fila(r["id"])
        sims = [float(v @ u) for u in vectores]
        otros = [x for i, x in enumerate(sims) if i != correcto]
        filas.append(dict(
            consulta=texto,
            correcto=None if correcto is None else OBJETOS[correcto][0],
            puesto=(orden.index(correcto) + 1) if correcto in orden else None,
            sugerencias=[OBJETOS[i][0] for i in orden],
            similitud_correcto=None if correcto is None else round(sims[correcto], 3),
            mejor_similitud_ajena=round(max(otros), 3),
        ))
    # En Windows, SQLite mantiene abierto el archivo hasta que se recogen las conexiones.
    gc.collect()
    carpeta.cleanup()
    return dict(condicion=nombre, pies={OBJETOS[i][0]: pies[i] for i in [0] + CON_FOTO if pies[i]}, filas=filas)


def resumen(res):
    con = [f for f in res["filas"] if f["correcto"]]
    sin = [f for f in res["filas"] if not f["correcto"]]
    return dict(
        primera=sum(f["puesto"] == 1 for f in con),
        tres_primeras=sum(f["puesto"] is not None and f["puesto"] <= 3 for f in con),
        no_aparece=sum(f["puesto"] is None for f in con),
        de=len(con),
        sugerencias_con_pareja=sum(len(f["sugerencias"]) for f in con),
        sin_pareja_vacias=sum(not f["sugerencias"] for f in sin),
        sin_pareja=len(sin),
        sugerencias_sin_pareja=sum(len(f["sugerencias"]) for f in sin),
    )


def referencia_literal():
    """Ordena los hallazgos por palabras compartidas con la consulta, como describe el informe."""
    avisos = [palabras(texto) for _, texto, _ in OBJETOS]
    filas = []
    for texto, correcto in CONSULTAS:
        q = palabras(texto)
        puntos = sorted(((len(q & a), -i) for i, a in enumerate(avisos) if q & a), reverse=True)
        orden = [-i for _, i in puntos]
        filas.append(dict(consulta=texto, correcto=None if correcto is None else OBJETOS[correcto][0],
                          puesto=(orden.index(correcto) + 1) if correcto in orden else None,
                          sugerencias=[OBJETOS[i][0] for i in orden]))
    return dict(condicion="Referencia por palabras", pies={}, filas=filas)


if __name__ == "__main__":
    s.modelos = s.Modelos()
    blanco, negro = (255, 255, 255, 255), (0, 0, 0, 255)
    pruebas = [
        ("A. Como evaluar.py (taza en foto, siete en texto)", "texto", blanco),
        ("B. Solo foto, fondo blanco", "foto", blanco),
        ("C. Solo foto, fondo negro", "foto", negro),
        ("D. Foto y texto, fondo blanco", "ambos", blanco),
        ("E. Foto y texto, fondo negro", "ambos", negro),
    ]
    todo = dict(consultas_originales=[], consultas_plantilla=[])
    for nombre, modo, fondo in pruebas:
        todo["consultas_originales"].append(condicion(nombre, modo, fondo, CONSULTAS))
        todo["consultas_plantilla"].append(condicion(nombre, modo, fondo, PLANTILLA))
    todo["consultas_originales"].append(referencia_literal())
    for grupo, lista in todo.items():
        print("\n=====", grupo)
        for res in lista:
            res["resumen"] = resumen(res)
            print("\n" + res["condicion"], json.dumps(res["resumen"], ensure_ascii=False))
            for objeto, pie in res["pies"].items():
                print(f"   pie de {objeto}: {pie}")
            for f in res["filas"]:
                print(f"   {f['consulta']:<34} correcto={str(f['correcto']):<10} puesto={str(f['puesto']):<5}"
                      f" sim={f.get('similitud_correcto')} ajena={f.get('mejor_similitud_ajena')} -> {f['sugerencias']}")
    if SALIDA:
        SALIDA.write_text(json.dumps(todo, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\nResultados guardados en", SALIDA)
