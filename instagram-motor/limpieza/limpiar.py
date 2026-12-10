#!/usr/bin/env python3
"""Limpieza de la biblioteca de Postiz (@nojabeach).

Borra del disco los archivos que Postiz ya no necesita:
  - los de publicaciones YA PUBLICADAS hace más de DIAS_PUBLICADO días (por defecto 1);
  - los sueltos que no usa ninguna publicación y tienen más de DIAS_SUELTOS días (por defecto 2).
Nunca borra nada que use una publicación en cola o en borrador, ni una en error reciente.
Si no puede leer las publicaciones de Postiz, no borra nada.

Uso:  limpiar.py --simular   (solo cuenta)      limpiar.py --una-vez      limpiar.py   (cada 24 h)
"""
import json, os, re, sys, time, urllib.parse
from datetime import datetime, timedelta, timezone

RAIZ = os.path.realpath(os.environ.get("UPLOAD_DIRECTORY", "/uploads"))
DIAS_PUBLICADO = float(os.environ.get("DIAS_PUBLICADO", "1"))
DIAS_SUELTOS = float(os.environ.get("DIAS_SUELTOS", "2"))
DIAS_ERROR = float(os.environ.get("DIAS_ERROR", "7"))
REF = re.compile(r"/uploads/([A-Za-z0-9_.\-/]+)")


def _db():
    import pg8000.dbapi
    u = urllib.parse.urlparse(os.environ["DATABASE_URL"])
    return pg8000.dbapi.connect(user=urllib.parse.unquote(u.username or ""), password=urllib.parse.unquote(u.password or ""),
                                host=u.hostname, port=u.port or 5432, database=(u.path or "/").lstrip("/"), timeout=20)


def plan():
    """Devuelve (lista de (ruta relativa, bytes, motivo), resumen)."""
    ahora = datetime.now(timezone.utc)
    con = _db()
    try:
        cur = con.cursor()
        cur.execute('SELECT state::text, "publishDate", image, content FROM "Post" WHERE "deletedAt" IS NULL')
        posts = cur.fetchall()
    finally:
        con.close()
    guardar, publicados = set(), set()
    for estado, fecha, image, content in posts:
        refs = set(REF.findall((image or "") + " " + (content or "")))
        if not refs:
            continue
        if fecha is not None and fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=timezone.utc)
        if estado == "PUBLISHED" and fecha and fecha < ahora - timedelta(days=DIAS_PUBLICADO):
            publicados |= refs
        elif estado == "ERROR" and fecha and fecha < ahora - timedelta(days=DIAS_ERROR):
            pass  # error viejo: sus archivos pasan a ser sueltos
        else:
            guardar |= refs  # en cola, borrador, publicado hace poco o error reciente
    borrar, total, nfich = [], 0, 0
    for carpeta, _, ficheros in os.walk(RAIZ):
        for f in ficheros:
            p = os.path.join(carpeta, f)
            rel = os.path.relpath(p, RAIZ).replace(os.sep, "/")
            nfich += 1
            try:
                st = os.stat(p)
            except OSError:
                continue
            total += st.st_size
            if rel in guardar:
                continue
            if rel in publicados:
                borrar.append((rel, st.st_size, "ya publicado"))
            elif time.time() - st.st_mtime > DIAS_SUELTOS * 86400:
                borrar.append((rel, st.st_size, "suelto (no lo usa ninguna publicación)"))
    resumen = {"publicaciones_leidas": len(posts), "archivos_en_disco": nfich, "MB_en_disco": round(total / 1e6, 1),
               "archivos_a_borrar": len(borrar), "MB_a_liberar": round(sum(b for _, b, _ in borrar) / 1e6, 1),
               "ya_publicados": sum(1 for x in borrar if x[2] == "ya publicado"),
               "sueltos": sum(1 for x in borrar if x[2] != "ya publicado"), "se_conservan_por_estar_en_cola_o_recientes": len(guardar)}
    if nfich and not posts:  # algo va mal (base de datos vacía o equivocada): mejor no tocar
        raise RuntimeError("Postiz no devuelve ninguna publicación: no borro nada.")
    return borrar, resumen


def ejecutar(simular):
    borrar, resumen = plan()
    if simular:
        resumen["modo"] = "simulación: no se ha borrado nada"
        return resumen
    hechos = []
    for rel, _, _ in borrar:
        p = os.path.realpath(os.path.join(RAIZ, rel))
        if not p.startswith(RAIZ + os.sep):
            continue
        try:
            os.remove(p)
            hechos.append(rel)
        except OSError:
            pass
    for carpeta, dirs, ficheros in os.walk(RAIZ, topdown=False):  # carpetas vacías
        if carpeta != RAIZ and not dirs and not ficheros:
            try:
                os.rmdir(carpeta)
            except OSError:
                pass
    if hechos:  # que la biblioteca de Postiz no enseñe archivos que ya no existen
        try:
            con = _db()
            cur = con.cursor()
            for rel in hechos:
                cur.execute('UPDATE "Media" SET "deletedAt" = now() WHERE "deletedAt" IS NULL AND path LIKE %s', ("%/uploads/" + rel,))
            con.commit()
            con.close()
        except Exception as e:
            resumen["aviso"] = f"Archivos borrados, pero no pude actualizar la biblioteca: {type(e).__name__}"
    resumen["borrados"] = len(hechos)
    resumen["modo"] = "borrado hecho"
    return resumen


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--simular" in args or "--una-vez" in args:
        try:
            print(json.dumps(ejecutar("--simular" in args), ensure_ascii=False, indent=1))
        except Exception as e:
            print(f"No se ha borrado nada: {e}")
            sys.exit(1)
    else:
        while True:
            try:
                print(datetime.now().isoformat(timespec="seconds"), json.dumps(ejecutar(False), ensure_ascii=False), flush=True)
            except Exception as e:
                print(datetime.now().isoformat(timespec="seconds"), f"No se ha borrado nada: {e}", flush=True)
            time.sleep(24 * 3600)
