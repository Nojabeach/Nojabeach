#!/usr/bin/env python3
"""Motor de reels de @nojabeach (sin Ottoo): voz Piper es_ES + plantilla «Mar y monte».

Uso: python3 reel.py diseno.json salida.mp4
El JSON lleva: {"scenes":[{"bg":"dark|cream|green|blue","kicker":"...",
  "title":[["texto","color"],...], "note":"texto pequeño opcional",
  "voice":"texto para la voz (euskera escrito como suena)",
  "subs":"texto de subtítulos con la grafía correcta"}], "footer":"aviso final"}
Extras por escena (opcionales): "number": {"value": 10, "prefix": "", "suffix": ""} cifra grande que cuenta hacia arriba;
"bullets": ["uno", "dos", ...] lista que entra al ritmo de la voz (hasta 10); "still": true para que la foto no se mueva;
"audio": "/ruta/voz.wav" voz ya grabada para esa escena (si falta o no existe, la lee Piper).
"""
import json, math, os, re, subprocess, sys, wave
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
W, H, FPS = 1080, 1920, 30
SR = 44100
PAL = {"dark": (31, 43, 39), "cream": (243, 236, 226), "green": (47, 93, 79), "blue": (63, 110, 150),
       "orange": (217, 103, 58), "white": (255, 255, 255), "ink": (31, 43, 39), "sage": (173, 196, 186)}
SERIF = os.path.join(HERE, "fonts", "DMSerifDisplay-Regular.ttf")
SANS = os.path.join(HERE, "fonts", "DMSans[opsz,wght].ttf")
VOICE_MODEL = os.environ.get("PIPER_MODEL", "/home/claude/voces_es/vits-piper-es_ES-sharvard-medium/es_ES-sharvard-medium.onnx")
SPEAKER = int(os.environ.get("PIPER_SPEAKER", "0"))  # 0 = hombre 1 (elegida por Maitane)
GAP = 0.28  # silencio entre escenas


def font(path, size, weight=None):
    f = ImageFont.truetype(path, size)
    if weight:
        try:
            f.set_variation_by_axes([14, weight])
        except Exception:
            pass
    return f


def _recorta(a, sr):
    """Quita el silencio inicial y final."""
    idx = np.where(np.abs(a) > 0.01)[0]
    if len(idx):
        a = a[max(0, idx[0] - int(0.03 * sr)): min(len(a), idx[-1] + int(0.08 * sr))]
    return a


def synth(scenes, workdir):
    """Voz de cada escena: si la escena trae "audio" (un WAV ya hecho, p. ej. la voz de Maitane generada en su Mac)
    se usa ese; si no, la lee Piper (voz de respaldo)."""
    import warnings
    warnings.filterwarnings("ignore")
    v = cfg = None
    out = []
    for i, s in enumerate(scenes):
        if s.get("audio") and os.path.exists(s["audio"]):
            raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", s["audio"], "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                                 capture_output=True, check=True).stdout
            a = _recorta(np.frombuffer(raw, dtype=np.float32).copy(), SR)
            pk = float(np.max(np.abs(a))) if len(a) else 0.0
            if pk > 0:
                a = a / pk * 0.9  # mismo nivel en todas las escenas
            out.append(a.astype(np.float32))
            continue
        if v is None:
            from piper import PiperVoice
            try:
                from piper import SynthesisConfig
            except Exception:
                from piper.config import SynthesisConfig
            v = PiperVoice.load(VOICE_MODEL)
            cfg = SynthesisConfig(speaker_id=SPEAKER, length_scale=1.04)
        p = os.path.join(workdir, f"v{i:02d}.wav")
        with wave.open(p, "wb") as w:
            v.synthesize_wav(s["voice"], w, syn_config=cfg)
        with wave.open(p) as w:
            sr = w.getframerate()
            a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        a = _recorta(a, sr)
        n = int(len(a) * SR / sr)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
        pk = float(np.max(np.abs(a))) if len(a) else 0.0
        if pk > 0:
            a = a / pk * 0.9
        out.append(a.astype(np.float32))
    return out


def word_times(text, dur):
    words = text.split()
    wts = []
    for w in words:
        core = re.sub(r"[^\wáéíóúüñÁÉÍÓÚÜÑ]", "", w)
        wt = len(core) + 1.5
        if re.search(r"[.:;?!…]$", w):
            wt += 4
        elif w.endswith(","):
            wt += 2
        wts.append(wt)
    tot = sum(wts) or 1
    t, res = 0.0, []
    for w, wt in zip(words, wts):
        d = dur * wt / tot
        res.append((w, t, t + d))
        t += d
    return res


def chunks(wt, maxw=4, maxc=24):
    out, cur = [], []
    for item in wt:
        cur.append(item)
        txt = " ".join(x[0] for x in cur)
        if len(cur) >= maxw or len(txt) >= maxc or re.search(r"[.:;?!…]$", item[0]):
            out.append(cur); cur = []
    if cur:
        out.append(cur)
    return out


def wrap_runs(draw, runs, fnt, maxw):
    """runs: [[texto,color],...] -> líneas de [(palabra,color)]"""
    lines = []
    for text, color in runs:
        cur = []
        for w in text.split():
            trial = cur + [(w, color)]
            if draw.textlength(" ".join(t[0] for t in trial), font=fnt) <= maxw or not cur:
                cur = trial
            else:
                lines.append(cur); cur = [(w, color)]
        if cur:
            lines.append(cur)
    return lines


def draw_runs(img, lines, fnt, cy_top, lh, alpha=1.0, dy=0, colors=None):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    sp = d.textlength(" ", font=fnt)
    y = cy_top + dy
    for line in lines:
        total = sum(d.textlength(w, font=fnt) for w, _ in line) + sp * (len(line) - 1)
        x = (W - total) / 2
        for w, c in line:
            col = colors[c] if colors and c in colors else PAL.get(c, PAL["white"])
            d.text((x, y), w, font=fnt, fill=col + (int(255 * alpha),))
            x += d.textlength(w, font=fnt) + sp
        y += lh
    img.alpha_composite(layer)


_PH = {}
def photo(path, w, h, r=36, cache=True):
    """Foto real recortada a w x h con esquinas redondeadas."""
    k = (path, w, h)
    if not cache or k not in _PH:
        im = Image.open(path).convert("RGB")
        sc = max(w / im.width, h / im.height)
        im = im.resize((math.ceil(im.width * sc), math.ceil(im.height * sc)))
        x, y = (im.width - w) // 2, (im.height - h) // 2
        im = im.crop((x, y, x + w, y + h)).convert("RGBA")
        m = Image.new("L", (w, h), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], r, fill=255)
        im.putalpha(m)
        if not cache:
            return im
        _PH[k] = im
    return _PH[k]


_KB, _MASK, _FONDO = {}, {}, {}


def kenburns(path, w, h, r, prog, quieto=False):
    """Foto recortada a w x h que se acerca muy despacio (prog de 0 a 1). Da vida a una imagen fija."""
    k = (path, w, h)
    if k not in _KB:
        im = Image.open(path).convert("RGB")
        bw, bh = math.ceil(w * 1.08), math.ceil(h * 1.08)
        sc = max(bw / im.width, bh / im.height)
        im = im.resize((math.ceil(im.width * sc), math.ceil(im.height * sc)), Image.LANCZOS)
        x, y = (im.width - bw) // 2, (im.height - bh) // 2
        _KB[k] = im.crop((x, y, x + bw, y + bh))
    base = _KB[k]
    z = 1.0 if quieto else 1.0 + 0.08 * max(0.0, min(1.0, prog))
    cw, ch = base.width / z, base.height / z
    x0, y0 = (base.width - cw) / 2, (base.height - ch) * 0.45
    im = base.resize((w, h), Image.BILINEAR, box=(x0, y0, x0 + cw, y0 + ch)).convert("RGBA")
    if r:
        if (w, h, r) not in _MASK:
            m = Image.new("L", (w, h), 0)
            ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], r, fill=255)
            _MASK[(w, h, r)] = m
        im.putalpha(_MASK[(w, h, r)])
    return im


def fondo(nombre):
    """Fondo de la marca con un degradado suave (más luz arriba a la izquierda) en vez de color plano."""
    if nombre not in _FONDO:
        c = np.array(PAL[nombre], dtype=np.float32)
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        d = np.sqrt(((xx - W * 0.2) / W) ** 2 + ((yy - H * 0.18) / H) ** 2)
        luz = np.clip(1.0 - d / 0.95, 0, 1)[..., None]
        sube = 26 if nombre != "cream" else 10
        baja = 0.90 if nombre != "cream" else 0.965
        arr = np.clip(c * (baja + (1 - baja) * luz) + sube * luz ** 2, 0, 255).astype(np.uint8)
        _FONDO[nombre] = Image.fromarray(arr, "RGB").convert("RGBA")
    return _FONDO[nombre]


def ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def render(design, out_path):
    scenes = design["scenes"]
    work = out_path + ".work"
    os.makedirs(work, exist_ok=True)
    audio = synth(scenes, work)
    gap = np.zeros(int(GAP * SR), dtype=np.float32)
    lead = np.zeros(int(0.25 * SR), dtype=np.float32)
    starts, track, t = [], [lead], len(lead) / SR
    for a in audio:
        starts.append(t)
        track += [a, gap]
        t += (len(a) + len(gap)) / SR
    tail = np.zeros(int(0.9 * SR), dtype=np.float32)
    track.append(tail)
    full = np.concatenate(track)
    peak = float(np.max(np.abs(full))) or 1.0
    full = full / peak * 0.89
    total = len(full) / SR
    wav = os.path.join(work, "voz.wav")
    with wave.open(wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((full * 32767).astype(np.int16).tobytes())

    f_title = font(SERIF, 124)
    f_title_s = font(SERIF, 96)
    f_kick = font(SANS, 50, 400)
    f_note = font(SANS, 44, 500)
    f_sub = font(SANS, 54, 700)
    f_handle = font(SANS, 30, 600)
    f_foot = font(SANS, 30, 400)
    f_pill = font(SANS, 36, 700)
    f_num = font(SERIF, 300)
    f_bul = font(SANS, 60, 600)
    scratch = ImageDraw.Draw(Image.new("RGB", (10, 10)))

    prepared = []
    for i, s in enumerate(scenes):
        dur = len(audio[i]) / SR
        wt = [(w, a + starts[i], b + starts[i]) for w, a, b in word_times(s.get("subs") or s["voice"], dur)]
        runs = s.get("title", [])
        ft = f_title_s if (s.get("image") or s.get("video")) else f_title
        lines = wrap_runs(scratch, runs, ft, 900)
        if len(lines) > 3:
            ft = f_title_s
            lines = wrap_runs(scratch, runs, ft, 900)
        end = starts[i + 1] if i + 1 < len(scenes) else total
        prepared.append(dict(s=s, start=starts[i] - 0.12 if i else 0.0, end=end, lines=lines, ft=ft, chunks=chunks(wt)))
    for i in range(len(prepared) - 1):
        prepared[i]["end"] = prepared[i + 1]["start"]
    for i, p in enumerate(prepared):  # clips de vídeo real: se trocean en fotogramas
        if p["s"].get("video"):
            cd = os.path.join(work, f"clip{i:02d}")
            os.makedirs(cd, exist_ok=True)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-stream_loop", "-1", "-i", p["s"]["video"],
                            "-t", f"{p['end'] - p['start'] + 0.5:.2f}", "-an",
                            "-vf", f"fps={FPS},scale=880:720:force_original_aspect_ratio=increase,crop=880:720",
                            "-q:v", "4", os.path.join(cd, "f%05d.jpg")], check=True)
            p["clip"] = sorted(os.path.join(cd, f) for f in os.listdir(cd))

    def frame(t):
        k = max(i for i, p in enumerate(prepared) if p["start"] <= t or i == 0)
        p = prepared[k]; s = p["s"]
        bgname = s.get("bg", "dark")
        bg = PAL[bgname]
        light = bgname == "cream"
        img = fondo(bgname).copy()
        prog = (t - p["start"]) / max(0.1, p["end"] - p["start"])
        if s.get("bg_image"):  # foto a sangre, oscurecida para que se lea el título
            light = False
            img.alpha_composite(kenburns(s["bg_image"], W, H, 0, prog, s.get("still")))
            img.alpha_composite(Image.new("RGBA", (W, H), PAL["dark"] + (178,)))
        d = ImageDraw.Draw(img)
        fg = PAL["ink"] if light else PAL["cream"]
        colmap = {"main": PAL["green"] if light else PAL["cream"], "accent": PAL["orange"], "soft": PAL["sage"] if not light else PAL["green"]}
        lt = t - p["start"]
        if k == 0:
            lt += 5.0  # la primera escena sale ya completa: el primer fotograma es la portada del reel
        # arroba
        hw = d.textlength("@nojabeach", font=f_handle)
        ov = Image.new("RGBA", img.size, (0, 0, 0, 0)); od = ImageDraw.Draw(ov)
        od.rounded_rectangle([(W - hw) / 2 - 22, 176, (W + hw) / 2 + 22, 232], 28, fill=(110, 110, 110, 150) if light else (255, 255, 255, 34))
        od.text(((W - hw) / 2, 184), "@nojabeach", font=f_handle, fill=(255, 255, 255, 235))
        img.alpha_composite(ov); d = ImageDraw.Draw(img)
        # bloque central
        lh = int(p["ft"].size * 1.12)
        block_h = lh * len(p["lines"])
        kicker = s.get("kicker")
        note = s.get("note")
        top = 760 - block_h // 2
        sub_y = 1370
        if s.get("image") or p.get("clip"):  # foto o vídeo real arriba; título (máx. 2 líneas) debajo
            if p.get("clip"):
                ph = photo(p["clip"][min(len(p["clip"]) - 1, max(0, int((t - p["start"]) * FPS)))], 880, 720, cache=False)
            else:
                ph = kenburns(s["image"], 880, 720, 36, prog, s.get("still"))
            lay = Image.new("RGBA", img.size, (0, 0, 0, 0)); lay.paste(ph, (100, 290), ph)
            a0 = ease(lt / 0.4)
            if a0 < 1:
                lay.putalpha(lay.getchannel("A").point(lambda v: int(v * a0)))
            img.alpha_composite(lay); d = ImageDraw.Draw(img)
            if s.get("credit"):
                d.text((110, 1022), s["credit"], font=f_foot, fill=fg + (255,))
            top = 1200 if kicker else 1110
            note = None
            sub_y = max(1540, top + block_h + 40)  # con 3 líneas de título, los subtítulos bajan
        numero, vinetas = s.get("number"), s.get("bullets")
        if not (s.get("image") or p.get("clip")):
            if numero:
                top = 930 - block_h // 2
            elif vinetas:
                top = 470
        if kicker:
            a = ease(lt / 0.3)
            kt = kicker.upper()
            kw = d.textlength(kt, font=f_pill)
            ky = top - 120 if not (numero and not (s.get("image") or p.get("clip"))) else top - 60 - 300 - 96
            lay = Image.new("RGBA", img.size, (0, 0, 0, 0)); ld = ImageDraw.Draw(lay)
            ld.rounded_rectangle([(W - kw) / 2 - 34, ky, (W + kw) / 2 + 34, ky + 66], 33, fill=(PAL["green"] if light else PAL["cream"]) + (int(255 * a),))
            ld.text(((W - kw) / 2, ky + 13), kt, font=f_pill, fill=(PAL["cream"] if light else PAL["ink"]) + (int(255 * a),))
            img.alpha_composite(lay); d = ImageDraw.Draw(img)
        if numero and not (s.get("image") or p.get("clip")):  # cifra grande que cuenta hacia arriba
            val = numero.get("value", 0) if isinstance(numero, dict) else numero
            pre = numero.get("prefix", "") if isinstance(numero, dict) else ""
            suf = numero.get("suffix", "") if isinstance(numero, dict) else ""
            e = ease(lt / 1.0)
            cur_v = val * e if abs(val) < 1000 else val * (0.9 + 0.1 * e)  # las cifras grandes (y los años) no arrancan de cero
            if not float(val).is_integer():
                num = f"{cur_v:.1f}".replace(".", ",")
            elif abs(val) >= 10000:
                num = f"{cur_v:,.0f}".replace(",", ".")  # en castellano, punto de millar solo a partir de cinco cifras
            else:
                num = f"{cur_v:.0f}"
            txt = pre + num + suf
            nw = d.textlength(txt, font=f_num)
            fn = f_num if nw <= 960 else font(SERIF, int(300 * 960 / nw))
            nw = d.textlength(txt, font=fn)
            d.text(((W - nw) / 2, top - 60 - fn.size), txt, font=fn, fill=PAL["orange"] + (255,))
        a = ease((lt - 0.08) / 0.45)
        if s.get("bg_image") and p["lines"]:  # caja oscura detrás del título, como en las portadas de siempre
            wmax = max(d.textlength(" ".join(w for w, _ in l), font=p["ft"]) for l in p["lines"])
            lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(lay).rounded_rectangle([(W - wmax) / 2 - 44, top - 14, (W + wmax) / 2 + 44, top + block_h + 34], 34,
                                                  fill=PAL["dark"] + (int(205 * a),))
            img.alpha_composite(lay)
        draw_runs(img, p["lines"], p["ft"], top, lh, alpha=a, dy=int((1 - a) * 46), colors=colmap)
        if note:
            a2 = ease((lt - 0.45) / 0.4)
            nl = wrap_runs(scratch, [[note, "n"]], f_note, 860)
            ny = top + block_h + 70
            layer = Image.new("RGBA", img.size, (0, 0, 0, 0)); ld = ImageDraw.Draw(layer)
            wmax = max(ld.textlength(" ".join(w for w, _ in l), font=f_note) for l in nl)
            ld.rounded_rectangle([(W - wmax) / 2 - 36, ny - 20, (W + wmax) / 2 + 36, ny + 62 * len(nl) + 14], 30,
                                 fill=(PAL["cream"] if not light else PAL["green"]) + (int(255 * a2),))
            img.alpha_composite(layer)
            draw_runs(img, nl, f_note, ny, 62, alpha=a2, colors={"n": PAL["green"] if not light else PAL["cream"]})
        if vinetas and not (s.get("image") or p.get("clip")):
            n = len(vinetas)
            cols = 2 if n > 5 else 1
            filas = math.ceil(n / cols)
            dur_v = max(0.6, p["end"] - p["start"] - 0.4)
            y0v = top + block_h + 70
            paso = min(104, (1290 - y0v) // max(1, filas))
            fv = f_bul if paso >= 90 else font(SANS, 46, 600)
            anchos = [d.textlength(str(v), font=fv) for v in vinetas]
            colw = (max(anchos) + 70) if cols == 1 else 450
            x_ini = (W - colw * cols) / 2 + (0 if cols == 1 else 10)
            lay = Image.new("RGBA", img.size, (0, 0, 0, 0)); ld = ImageDraw.Draw(lay)
            for i, v in enumerate(vinetas):
                av = ease((lt - 0.25 - dur_v * 0.82 * i / n) / 0.25)
                if av <= 0:
                    continue
                cx, fy = x_ini + (i // filas) * colw, y0v + (i % filas) * paso
                ld.ellipse([cx, fy + fv.size * 0.42, cx + 22, fy + fv.size * 0.42 + 22], fill=PAL["orange"] + (int(255 * av),))
                ld.text((cx + 46, fy + int((1 - av) * 14)), str(v), font=fv, fill=fg + (int(255 * av),))
            img.alpha_composite(lay); d = ImageDraw.Draw(img)
        # subtítulos con resaltado
        cur = None
        for ch in p["chunks"]:
            if ch[0][1] - 0.05 <= t < ch[-1][2] + 0.18:
                cur = ch
        if cur:
            sp = d.textlength(" ", font=f_sub)
            widths = [d.textlength(w, font=f_sub) for w, _, _ in cur]
            tw = sum(widths) + sp * (len(cur) - 1)
            x0, y0 = (W - tw) / 2, sub_y
            ov = Image.new("RGBA", img.size, (0, 0, 0, 0)); od = ImageDraw.Draw(ov)
            od.rounded_rectangle([x0 - 30, y0 - 16, x0 + tw + 30, y0 + 78], 22, fill=(31, 43, 39, 240) if light else (0, 0, 0, 80))
            img.alpha_composite(ov); d = ImageDraw.Draw(img)
            x = x0
            for (w, a_, b_), wd in zip(cur, widths):
                if t >= b_:
                    col = PAL["cream"]
                elif t >= a_:
                    col = PAL["orange"]
                else:
                    col = (150, 160, 155)
                d.text((x, y0), w, font=f_sub, fill=col + (255,))
                x += wd + sp
        if k == len(prepared) - 1 and design.get("footer"):
            a3 = ease((t - p["start"] - 0.6) / 0.5)
            fl = wrap_runs(scratch, [[design["footer"], "f"]], f_foot, 900)
            draw_runs(img, fl, f_foot, 1560, 42, alpha=a3 * 0.8, colors={"f": fg})
        # barra de progreso (cuánto queda del reel)
        ov = Image.new("RGBA", img.size, (0, 0, 0, 0)); od = ImageDraw.Draw(ov)
        od.rounded_rectangle([90, 128, W - 90, 136], 4, fill=(110, 110, 110, 90) if light else (255, 255, 255, 46))
        od.rounded_rectangle([90, 128, 90 + max(8, (W - 180) * min(1.0, t / total)), 136], 4, fill=PAL["orange"] + (235,))
        img.alpha_composite(ov)
        # fundido corto entre escenas
        fade = min(1.0, lt / 0.16) if k else 1.0
        if fade < 1.0:
            prev = PAL[prepared[k - 1]["s"].get("bg", "dark")]
            img = Image.blend(Image.new("RGBA", (W, H), prev + (255,)), img, fade)
        return img.convert("RGB")

    n = int(math.ceil(total * FPS))
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", wav, "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
           "-ar", "44100", "-ac", "2", "-movflags", "+faststart", "-shortest", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(n):
        proc.stdin.write(frame(i / FPS).tobytes())
    proc.stdin.close(); proc.wait()
    # portada: el primer fotograma, ya completo (se sube aparte y va como «thumbnail» del reel)
    frame(0.0).save(out_path.replace(".mp4", "_portada.jpg"), quality=93)
    # hoja de contacto para revisar
    pts = [min(total - 0.05, p["start"] + min(1.6, (p["end"] - p["start"]) * 0.7)) for p in prepared]
    thumbs = [frame(t).resize((270, 480)) for t in pts]
    cols = min(5, len(thumbs)); rows = math.ceil(len(thumbs) / cols)
    sheet = Image.new("RGB", (270 * cols, 480 * rows), (0, 0, 0))
    for i, th in enumerate(thumbs):
        sheet.paste(th, (270 * (i % cols), 480 * (i // cols)))
    sheet.save(out_path.replace(".mp4", "_hoja.jpg"), quality=88)
    print(f"OK {out_path} {total:.1f}s {n} fotogramas")


def carousel(design, outdir):
    """Carrusel 1080x1350: {"footer":"Fuentes: … (en pequeño, en la última)","slides":[{"bg","kicker","title":[[t,color]],"body":["línea",...],"image","credit","sources"}]}"""
    os.makedirs(outdir, exist_ok=True)
    CH = 1350
    f_t, f_k, f_b, f_h, f_c = font(SERIF, 118), font(SANS, 52, 500), font(SANS, 54, 400), font(SANS, 32, 600), font(SANS, 26, 400)
    scratch = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    slides = design["slides"]
    for i, sl in enumerate(slides):
        bgname = sl.get("bg", "cream"); light = bgname == "cream"
        img = Image.new("RGBA", (W, CH), PAL[bgname] + (255,))
        d = ImageDraw.Draw(img)
        fg = PAL["ink"] if light else PAL["cream"]
        colmap = {"main": PAL["green"] if light else PAL["cream"], "accent": PAL["orange"], "b": fg}
        hw = d.textlength("@nojabeach", font=f_h)
        d.text(((W - hw) / 2, 64), "@nojabeach", font=f_h, fill=fg + (255,))
        y = 170
        if sl.get("image"):
            ph = photo(sl["image"], 900, 520)
            img.alpha_composite(ph, (90, 150)); d = ImageDraw.Draw(img)
            if sl.get("credit"):
                d.text((96, 678), sl["credit"], font=f_c, fill=fg + (255,))
            y = 740
        tl = wrap_runs(scratch, sl.get("title", []), f_t, 900)
        bl = []
        for b in sl.get("body", []):
            bl += wrap_runs(scratch, [[b, "b"]], f_b, 880) + [[]]
        total = (86 if sl.get("kicker") else 0) + len(tl) * 130 + (56 if bl else 0) + len(bl) * 72
        y = max(y, y + (1230 - y - total) // 2)
        if sl.get("kicker"):
            draw_runs(img, [[(w, "b") for w in sl["kicker"].split()]], f_k, y, 66, colors=colmap); y += 86
        draw_runs(img, tl, f_t, y, 130, colors=colmap); y += len(tl) * 130 + 56
        draw_runs(img, bl, f_b, y, 72, colors=colmap)
        src = sl.get("sources") or (design.get("footer") if i == len(slides) - 1 else None)
        if src:  # fuentes en pequeño, encima del número de página
            sl_ = wrap_runs(scratch, [[src, "b"]], f_c, 900)
            draw_runs(img, sl_, f_c, 1250 - 34 * len(sl_), 34, alpha=0.85, colors=colmap)
        foot = f"{i + 1}/{len(slides)}" + ("   ·   Desliza →" if i == 0 else "")
        fw = d.textlength(foot, font=f_h)
        ImageDraw.Draw(img).text(((W - fw) / 2, 1268), foot, font=f_h, fill=fg + (255,))
        img.convert("RGB").save(os.path.join(outdir, f"{i + 1:02d}.jpg"), quality=93)
    print(f"OK carrusel {len(slides)} diapositivas en {outdir}")


if __name__ == "__main__":
    if sys.argv[1] == "--carrusel":
        carousel(json.load(open(sys.argv[2], encoding="utf-8")), sys.argv[3])
    else:
        render(json.load(open(sys.argv[1], encoding="utf-8")), sys.argv[2])
