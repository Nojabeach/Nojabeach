#!/usr/bin/env python3
"""Imágenes generadas en local para Claude (@nojabeach).

Servidor MCP pequeño que corre en el Mac (fuera de Docker, para usar la gráfica) y genera
imágenes con mflux (modelo Z-Image Turbo). Claude pide una imagen, el Mac la genera y
devuelve una dirección pública de la que Postiz o Claude pueden descargarla.

Solo genera imágenes y las sirve. Una cada vez, para no ahogar el Mac.
"""
import hmac, html, json, os, queue, random, re, secrets, shutil, subprocess, sys, threading, time
import urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "1.4"
SECRETO = os.environ.get("IMG_SECRETO", "")
PUERTO = int(os.environ.get("IMG_PUERTO", "8766"))
DIR = os.path.expanduser(os.environ.get("IMG_DIR", "~/ig-imagenes/salida"))
BASE = os.environ.get("IMG_BASE", "").rstrip("/")          # dirección pública del servicio
CMD = os.environ.get("IMG_CMD", "mflux-generate-z-image-turbo")
PASOS = int(os.environ.get("IMG_PASOS", "9"))
# Pesos ya comprimidos (5,9 GB). Sin --model, mflux bajaba los originales (31 GB) y necesitaba ~26 GB de memoria.
MODELO = os.environ.get("IMG_MODELO", "mflux-community/z-image-turbo-mflux-q4")
MODELO_BASE = os.environ.get("IMG_MODELO_BASE", "z-image-turbo")
ESPERA = float(os.environ.get("IMG_ESPERA", "45"))         # cuánto espera una llamada antes de decir «en curso»
LIMITE_S = int(os.environ.get("IMG_LIMITE_S", "900"))      # tope por imagen
VOZ_CMD = os.environ.get("IMG_VOZ_CMD", "mlx_audio.tts.generate")
VOZ_DIR = os.path.expanduser(os.environ.get("IMG_VOZ_DIR", "~/ig-imagenes/voz"))   # muestra.wav + muestra.txt (la voz de Maitane)
VOZ_MODELO = os.environ.get("IMG_VOZ_MODELO", "mlx-community/chatterbox-multilingual-v3")
VOZ_ORGS = ("mlx-community/", "software-mansion/", "nativ-community/")
DIAS = float(os.environ.get("IMG_DIAS", "1"))               # las imágenes se borran solas al cabo de 1 día
MAX_COLA = 4

trabajos, cola, _lock = {}, queue.Queue(), threading.Lock()


def _dim(v, por_defecto):
    try:
        v = int(v)
    except Exception:
        v = por_defecto
    return max(512, min(1536, (v // 16) * 16))


def _limpiar():
    try:
        for f in os.listdir(DIR):
            p = os.path.join(DIR, f)
            if time.time() - os.path.getmtime(p) > DIAS * 86400:
                os.remove(p)
    except Exception:
        pass


def _obrero():
    while True:
        tid = cola.get()
        t = trabajos[tid]
        t["estado"], t["inicio"] = "generando", time.time()
        salida = os.path.join(DIR, t["archivo"])
        t["log"] = os.path.join(DIR, tid + ".log")  # lo que va diciendo mflux (pasos, errores)
        if t.get("tipo") == "voz":
            _hacer_voz(tid, t)
            t["segundos"] = round(time.time() - t["inicio"], 1)
            t["fin"].set()
            _limpiar()
            continue
        try:
            with open(t["log"], "w") as lg:
                extra = ["--low-ram", "--mlx-cache-limit-gb", "2"] if t.get("ahorro") else []
                r = subprocess.run([CMD, "--model", MODELO, "--base-model", MODELO_BASE, "--prompt", t["prompt"],
                                    "--width", str(t["ancho"]), "--height", str(t["alto"]),
                                    "--seed", str(t["seed"]), "--steps", str(PASOS), "--output", salida] + extra,
                                   stdout=lg, stderr=subprocess.STDOUT, timeout=LIMITE_S)
            if r.returncode == 0 and os.path.exists(salida) and os.path.getsize(salida) > 1000:
                t["estado"] = "lista"
            else:
                t["estado"], t["error"] = "error", (_cola_log(t) or "sin salida")
        except subprocess.TimeoutExpired:
            t["estado"], t["error"] = "error", f"Tardó más de {LIMITE_S} s. Último aviso de mflux: {_cola_log(t)}"
        except FileNotFoundError:
            t["estado"], t["error"] = "error", "No encuentro mflux en este Mac (vuelve a lanzar instalar.sh)"
        except Exception as e:
            t["estado"], t["error"] = "error", type(e).__name__
        t["segundos"] = round(time.time() - t["inicio"], 1)
        t["fin"].set()
        _limpiar()


def _cola_log(t, n=300):
    try:
        with open(t["log"], "rb") as f:
            txt = f.read()[-4000:].decode("utf-8", "replace")
        return re.sub(r"\s+", " ", txt.replace("\r", "\n").strip().split("\n")[-1])[-n:] if txt.strip() else ""
    except Exception:
        return ""


def _hacer_voz(tid, t):
    """Lee un texto con la voz de la muestra (clonada en local con mlx-audio)."""
    pref = t["archivo"][:-4]
    cmd = [VOZ_CMD, "--model", t["modelo"], "--text", t["prompt"], "--ref_audio", os.path.join(VOZ_DIR, "muestra.wav"),
           "--lang_code", t["idioma"], "--output_path", DIR, "--file_prefix", pref, "--audio_format", "wav", "--join_audio"]
    try:
        with open(os.path.join(VOZ_DIR, "muestra.txt"), encoding="utf-8") as f:
            ref = f.read().strip()
        if ref:
            cmd += ["--ref_text", ref]
    except Exception:
        pass
    if t.get("velocidad"):
        cmd += ["--speed", str(t["velocidad"])]
    try:
        with open(t["log"], "w") as lg:
            r = subprocess.run(cmd, stdout=lg, stderr=subprocess.STDOUT, timeout=LIMITE_S)
        hechos = sorted(f for f in os.listdir(DIR) if f.startswith(pref) and f.endswith(".wav"))
        if r.returncode == 0 and hechos:
            if hechos[0] != t["archivo"]:
                os.replace(os.path.join(DIR, hechos[0]), os.path.join(DIR, t["archivo"]))
            t["estado"] = "lista"
        else:
            t["estado"], t["error"] = "error", (_cola_log(t, 500) or "sin salida")
    except subprocess.TimeoutExpired:
        t["estado"], t["error"] = "error", f"Tardó más de {LIMITE_S} s. Último aviso: {_cola_log(t)}"
    except FileNotFoundError:
        t["estado"], t["error"] = "error", "No encuentro mlx-audio en este Mac (vuelve a lanzar instalar.sh)"
    except Exception as e:
        t["estado"], t["error"] = "error", type(e).__name__


def generar_voz(texto, modelo=None, idioma="es", velocidad=None, texto_muestra=None):
    texto = re.sub(r"\s+", " ", str(texto or "")).strip()
    if not 2 <= len(texto) <= 900:
        raise ValueError("El texto tiene que tener entre 2 y 900 caracteres (una escena cada vez).")
    modelo = str(modelo or VOZ_MODELO)
    if not (re.fullmatch(r"[\w.-]+/[\w.-]+", modelo) and modelo.startswith(VOZ_ORGS)):
        raise ValueError("Modelo de voz no permitido.")
    idioma = str(idioma or "es")
    if not re.fullmatch(r"[A-Za-z_-]{2,12}", idioma):
        raise ValueError("Idioma no válido.")
    if texto_muestra:
        os.makedirs(VOZ_DIR, exist_ok=True)
        with open(os.path.join(VOZ_DIR, "muestra.txt"), "w", encoding="utf-8") as f:
            f.write(str(texto_muestra).strip()[:1000])
    if not os.path.exists(os.path.join(VOZ_DIR, "muestra.wav")):
        raise ValueError("Falta la muestra de voz (~/ig-imagenes/voz/muestra.wav). Vuelve a lanzar instalar.sh.")
    try:
        velocidad = float(velocidad) if velocidad else None
        if velocidad and not 0.6 <= velocidad <= 1.6:
            velocidad = None
    except Exception:
        velocidad = None
    with _lock:
        if sum(1 for t in trabajos.values() if t["estado"] in ("en_cola", "generando")) >= MAX_COLA:
            raise ValueError("Hay demasiados trabajos en cola. Espera a que terminen.")
        tid = secrets.token_hex(6)
        trabajos[tid] = {"tipo": "voz", "prompt": texto, "modelo": modelo, "idioma": idioma, "velocidad": velocidad,
                         "ancho": 0, "alto": 0, "seed": 0, "archivo": secrets.token_hex(16) + ".wav",
                         "estado": "en_cola", "fin": threading.Event()}
        cola.put(tid)
    trabajos[tid]["fin"].wait(ESPERA)
    return _vista(tid)


def _vista(tid):
    t = trabajos.get(tid)
    if not t:
        return {"error": "No conozco ese trabajo (se olvidan al reiniciar el servicio)."}
    out = {"trabajo": tid, "estado": t["estado"], "seed": t["seed"], "ancho": t["ancho"], "alto": t["alto"]}
    if t["estado"] == "lista":
        out["url"] = f"{BASE}/f/{t['archivo']}"
        out["segundos"] = t.get("segundos")
        out["nota"] = ("Voz de Maitane generada con IA en su Mac. Dilo en el pie." if t.get("tipo") == "voz"
                       else "Imagen generada con IA en el Mac de Maitane. Mírala antes de usarla y dilo en el pie.")
    elif t["estado"] == "error":
        out["error"] = t.get("error")
    else:
        if t.get("inicio"):
            out["lleva_segundos"] = round(time.time() - t["inicio"])
            out["progreso"] = _cola_log(t, 160)
        out["nota"] = "Sigue generándose: llama a consultar_imagen con este trabajo."
    return out


def generar(prompt, ancho=896, alto=720, seed=None, ahorro=False):
    prompt = re.sub(r"\s+", " ", str(prompt or "")).strip()
    if len(prompt) < 5:
        raise ValueError("Falta la descripción de la imagen.")
    if len(prompt) > 1500:
        raise ValueError("La descripción es demasiado larga (máximo 1.500 caracteres).")
    with _lock:
        if sum(1 for t in trabajos.values() if t["estado"] in ("en_cola", "generando")) >= MAX_COLA:
            raise ValueError("Hay demasiadas imágenes en cola. Espera a que terminen.")
        tid = secrets.token_hex(6)
        try:
            seed = int(seed)
        except Exception:
            seed = random.randint(1, 2_000_000_000)
        trabajos[tid] = {"prompt": prompt, "ancho": _dim(ancho, 896), "alto": _dim(alto, 720), "seed": seed, "ahorro": bool(ahorro),
                         "archivo": secrets.token_hex(16) + ".png", "estado": "en_cola", "fin": threading.Event()}
        cola.put(tid)
    trabajos[tid]["fin"].wait(ESPERA)
    return _vista(tid)


def consultar(trabajo):
    t = trabajos.get(str(trabajo))
    if t:
        t["fin"].wait(ESPERA)
    return _vista(str(trabajo))


def _sh(cmd, n=400):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=8).stdout.strip()[-n:]
    except Exception:
        return ""


def _mac():
    """Datos para saber por qué una imagen va lenta: memoria, intercambio, pantalla, temperatura y quién ocupa memoria."""
    d = {}
    try:
        d["memoria_total_GB"] = round(int(_sh("sysctl -n hw.memsize")) / 1e9, 1)
    except Exception:
        pass
    d["intercambio"] = _sh("sysctl -n vm.swapusage", 120)
    d["presion_memoria"] = _sh("memory_pressure | tail -1", 120)
    d["tapa_cerrada"] = "Yes" in _sh("ioreg -r -k AppleClamshellState -d 4 | grep AppleClamshellState | head -1", 80)
    d["pantalla"] = _sh("pmset -g powerstate IODisplayWrangler | tail -1", 120)
    d["temperatura"] = re.sub(r"\s+", " ", _sh("pmset -g therm", 200))
    d["mas_memoria"] = [re.sub(r"\s+", " ", l).strip()[:70] for l in _sh("ps -axo rss=,comm= | sort -nr | head -6", 900).split("\n") if l.strip()]
    ult = next((t for t in reversed(list(trabajos.values())) if t.get("log")), None)
    if ult:
        try:
            with open(ult["log"], "rb") as f:
                txt = f.read()[:6000].decode("utf-8", "replace")
            d["pesos_del_modelo"] = next((l.strip()[:200] for l in txt.replace("\r", "\n").split("\n") if "Weights" in l), None)
        except Exception:
            pass
    return d


# ---------- fotos reales con licencia libre (Wikimedia Commons) ----------
UA = "nojabeach-instagram-motor/1.0 (https://github.com/Nojabeach/Nojabeach)"
COMMONS = os.environ.get("IMG_COMMONS", "https://commons.wikimedia.org/w/api.php")
NO_LIBRE = re.compile(r"fair use|non-free|copyrighted|all rights", re.I)


_CTX = None


def _ctx():
    """Certificados para HTTPS: el Python de mflux no siempre trae los del sistema."""
    global _CTX
    if _CTX is None:
        import ssl
        try:
            import certifi
            _CTX = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            _CTX = ssl.create_default_context(cafile="/etc/ssl/cert.pem") if os.path.exists("/etc/ssl/cert.pem") else ssl.create_default_context()
    return _CTX


def _http(url, tope=12_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25, context=_ctx()) as r:
        return r.read(tope + 1)


def _limpio(v, n=200):
    txt = html.unescape(re.sub(r"<[^>]+>", " ", str(v or "")))
    return re.sub(r"\s+", " ", txt).strip()[:n]


def buscar_fotos(consulta, cuantas=4):
    consulta = re.sub(r"\s+", " ", str(consulta or "")).strip()
    if not 3 <= len(consulta) <= 120:
        raise ValueError("La búsqueda tiene que tener entre 3 y 120 caracteres.")
    cuantas = max(1, min(int(cuantas or 4), 6))
    q = {"action": "query", "format": "json", "generator": "search", "gsrnamespace": "6", "gsrlimit": "15",
         "gsrsearch": consulta + " filetype:bitmap", "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
         "iiurlwidth": "1280", "iiextmetadatafilter": "LicenseShortName|Artist|ImageDescription|Credit"}
    try:
        data = json.loads(_http(COMMONS + "?" + urllib.parse.urlencode(q)).decode("utf-8"))
    except Exception as e:
        raise ValueError(f"No se pudo consultar Wikimedia Commons ({type(e).__name__}: {str(getattr(e, 'reason', e))[:140]}).")
    pags = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 999))
    fotos = []
    for p in pags:
        if len(fotos) >= cuantas:
            break
        ii = (p.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata") or {}
        lic = _limpio((meta.get("LicenseShortName") or {}).get("value"), 60)
        if ii.get("mime") not in ("image/jpeg", "image/png") or (ii.get("width") or 0) < 800 or not lic or NO_LIBRE.search(lic):
            continue
        origen = ii.get("thumburl") or ii.get("url")
        try:
            datos = _http(origen)
        except Exception:
            continue
        if len(datos) < 5000 or len(datos) > 12_000_000:
            continue
        nombre = secrets.token_hex(16) + (".png" if origen.lower().split("?")[0].endswith(".png") else ".jpg")
        with open(os.path.join(DIR, nombre), "wb") as f:
            f.write(datos)
        fotos.append({"url": f"{BASE}/f/{nombre}", "titulo": _limpio(p.get("title", "").replace("File:", ""), 120),
                      "descripcion": _limpio((meta.get("ImageDescription") or {}).get("value"), 220),
                      "autor": _limpio((meta.get("Artist") or {}).get("value"), 100) or "autor no indicado",
                      "licencia": lic, "ancho": ii.get("thumbwidth") or ii.get("width"), "alto": ii.get("thumbheight") or ii.get("height"),
                      "pagina": ii.get("descriptionurl")})
    _limpiar()
    return {"consulta": consulta, "fotos": fotos,
            "nota": "Fotos de Wikimedia Commons con licencia libre. Mira cada una antes de usarla (que muestre justo lo que dices) "
                    "y pon el crédito: autor · licencia · Wikimedia Commons. Si no hay resultados, prueba en inglés o con otro nombre."}


def estado():
    ruta = shutil.which(CMD) or (CMD if os.path.exists(CMD) else None)
    return {"version": VERSION, "mac": _mac(),"servicio": "ok", "generador": "mflux · " + MODELO, "instalado": bool(ruta),
            "en_cola_o_generando": sum(1 for t in trabajos.values() if t["estado"] in ("en_cola", "generando")),
            "hechas_desde_el_arranque": sum(1 for t in trabajos.values() if t["estado"] == "lista"),
            "ultimo_error": next((t.get("error") for t in reversed(list(trabajos.values())) if t["estado"] == "error"), None),
            "direccion_publica": bool(BASE)}


HERRAMIENTAS = [
    {"name": "estado", "description": "Dice si el generador local de imágenes está instalado y libre. No cambia nada.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "generar_imagen",
     "description": "Genera una imagen con IA en el Mac de Maitane (Z-Image Turbo) y devuelve su dirección para descargarla. Tarda entre 30 s y 2 min: si no ha terminado devuelve estado «en_cola» o «generando» y un trabajo para consultar_imagen. La descripción, mejor en inglés y detallada (sujeto, estilo, luz, encuadre).",
     "inputSchema": {"type": "object", "properties": {
         "prompt": {"type": "string", "description": "Descripción de la imagen"},
         "ancho": {"type": "integer", "description": "Ancho en píxeles, de 512 a 1536 (por defecto 896)"},
         "alto": {"type": "integer", "description": "Alto en píxeles, de 512 a 1536 (por defecto 720)"},
         "ahorro": {"type": "boolean", "description": "true = gastar menos memoria del Mac (puede ir más lento por paso, pero evita atascos si el Mac va justo)"},
         "seed": {"type": "integer", "description": "Número para repetir o variar el resultado (opcional)"}},
         "required": ["prompt"], "additionalProperties": False}},
    {"name": "buscar_fotos",
     "description": "Busca FOTOS REALES con licencia libre en Wikimedia Commons y las deja listas para descargar: devuelve para cada una su dirección, título, descripción, autor y licencia. Úsala para lugares, objetos, animales, personajes históricos, monumentos. Prueba el nombre en castellano, euskera e inglés.",
     "inputSchema": {"type": "object", "properties": {
         "consulta": {"type": "string", "description": "Qué buscar, corto y concreto (p. ej. «Puente Bizkaia Portugalete», «txalaparta»)"},
         "cuantas": {"type": "integer", "description": "Cuántas fotos traer, de 1 a 6 (por defecto 4)"}},
         "required": ["consulta"], "additionalProperties": False}},
    {"name": "generar_voz",
     "description": "Lee un texto con la voz de Maitane (clonada en su Mac a partir de su muestra) y devuelve la dirección de un WAV. Una escena cada vez (hasta 900 caracteres). Si no ha terminado devuelve un trabajo para consultar_imagen, que también sirve para la voz.",
     "inputSchema": {"type": "object", "properties": {
         "texto": {"type": "string", "description": "Lo que tiene que decir, escrito como suena"},
         "modelo": {"type": "string", "description": "Modelo de voz (opcional; por defecto el elegido por Maitane)"},
         "idioma": {"type": "string", "description": "Código de idioma para el modelo (por defecto es)"},
         "velocidad": {"type": "number", "description": "Velocidad, de 0.6 a 1.6 (opcional)"},
         "texto_muestra": {"type": "string", "description": "Solo la primera vez: lo que dice la grabación de muestra, palabra por palabra"}},
         "required": ["texto"], "additionalProperties": False}},
    {"name": "consultar_imagen", "description": "Consulta un trabajo de generar_imagen que seguía en curso; cuando está lista devuelve su dirección.",
     "inputSchema": {"type": "object", "properties": {"trabajo": {"type": "string"}}, "required": ["trabajo"], "additionalProperties": False}},
]


def llamar(nombre, a):
    a = a or {}
    if nombre == "estado":
        return estado()
    if nombre == "generar_imagen":
        return generar(a.get("prompt"), a.get("ancho", 896), a.get("alto", 720), a.get("seed"), a.get("ahorro", False))
    if nombre == "buscar_fotos":
        return buscar_fotos(a.get("consulta"), a.get("cuantas", 4))
    if nombre == "generar_voz":
        return generar_voz(a.get("texto"), a.get("modelo"), a.get("idioma", "es"), a.get("velocidad"), a.get("texto_muestra"))
    if nombre == "consultar_imagen":
        return consultar(a.get("trabajo", ""))
    raise ValueError(f"Herramienta desconocida: {nombre}")


def rpc(msg):
    mid, metodo, params = msg.get("id"), msg.get("method", ""), msg.get("params") or {}
    if mid is None:
        return None
    if metodo == "initialize":
        res = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {"listChanged": False}},
               "serverInfo": {"name": "imagenes-locales", "version": "1.1.0"},
               "instructions": "Genera imágenes con IA en el Mac de Maitane. Revisa siempre el resultado antes de publicarlo."}
    elif metodo == "ping":
        res = {}
    elif metodo == "tools/list":
        res = {"tools": HERRAMIENTAS}
    elif metodo == "tools/call":
        try:
            out, err = llamar(params.get("name", ""), params.get("arguments")), False
            err = "error" in out and "estado" not in out
        except ValueError as e:
            out, err = {"error": str(e)}, True
        except Exception as e:
            out, err = {"error": f"Fallo interno: {type(e).__name__}"}, True
        res = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=1)}], "isError": bool(err)}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Método no disponible"}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}


class Peticion(BaseHTTPRequestHandler):
    server_version = "img"

    def log_message(self, fmt, *a):
        pass

    def _fin(self, codigo, cuerpo=b"", tipo="application/json"):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        if cuerpo and self.command != "HEAD":
            self.wfile.write(cuerpo)

    def _autorizado(self):
        partes = [p for p in self.path.split("?")[0].split("/") if p]
        return len(SECRETO) >= 24 and any(hmac.compare_digest(p, SECRETO) for p in partes)

    def do_GET(self):
        ruta = self.path.split("?")[0]
        if ruta.rstrip("/").endswith("/salud"):
            return self._fin(200, b"ok", "text/plain")
        m = re.search(r"/f/([0-9a-f]{32}\.(?:png|jpg|wav))$", ruta)  # las imágenes se sirven por nombre aleatorio, sin el secreto
        if m:
            p = os.path.join(DIR, m.group(1))
            if os.path.isfile(p):
                with open(p, "rb") as f:
                    return self._fin(200, f.read(), {"png": "image/png", "jpg": "image/jpeg", "wav": "audio/wav"}[p.rsplit(".", 1)[1]])
            return self._fin(404)
        self._fin(405 if self._autorizado() else 404)

    do_HEAD = do_GET

    def do_POST(self):
        if not self._autorizado():
            return self._fin(404)
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 200_000:
            return self._fin(400)
        try:
            msg = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return self._fin(400)
        if isinstance(msg, list):
            res = [r for r in (rpc(m) for m in msg) if r is not None]
            return self._fin(200, json.dumps(res, ensure_ascii=False).encode("utf-8")) if res else self._fin(202)
        r = rpc(msg)
        if r is None:
            return self._fin(202)
        self._fin(200, json.dumps(r, ensure_ascii=False).encode("utf-8"))


def main():
    if len(SECRETO) < 24:
        sys.exit("Falta IMG_SECRETO (lo crea instalar.sh).")
    os.makedirs(DIR, exist_ok=True)
    threading.Thread(target=_obrero, daemon=True).start()
    print(f"Imágenes locales escuchando en el puerto {PUERTO}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PUERTO), Peticion).serve_forever()


if __name__ == "__main__":
    main()
