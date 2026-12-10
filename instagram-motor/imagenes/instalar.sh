#!/bin/bash
# Instala en este Mac el generador local de imágenes para Claude (mflux + Z-Image Turbo).
# Qué hace: (1) instala uv y mflux en tu usuario, (2) genera una imagen de prueba (la primera
# vez descarga el modelo, varios GB), (3) deja un servicio pequeño que arranca solo al iniciar
# sesión, (4) lo publica por Tailscale con un secreto que solo ves tú y (5) te enseña la
# dirección para añadirla en Claude como conector. No toca Postiz ni Docker.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH:/usr/local/bin:/opt/homebrew/bin"
DIR="$HOME/ig-imagenes"
BASE="https://raw.githubusercontent.com/Nojabeach/Nojabeach/${IG_REF:-main}/instagram-motor/imagenes"
PUERTO=8766
ETIQUETA="com.nojabeach.ig-imagenes"
PLIST="$HOME/Library/LaunchAgents/$ETIQUETA.plist"
mkdir -p "$DIR/salida" "$HOME/Library/LaunchAgents"; chmod 700 "$DIR"

[ "$(uname -m)" = "arm64" ] || { echo "Este generador necesita un Mac con chip de Apple."; exit 1; }

echo "1/6 Instalando uv y mflux (en tu usuario, sin tocar el sistema)…"
if ! command -v uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
uv tool install --upgrade mflux
CMD="$(command -v mflux-generate-z-image-turbo || true)"
[ -n "$CMD" ] || CMD="$HOME/.local/bin/mflux-generate-z-image-turbo"
[ -x "$CMD" ] || { echo "mflux no ha quedado instalado. Copia el error de arriba y pásaselo a Claude."; exit 1; }
PY="$(uv tool dir)/mflux/bin/python"
[ -x "$PY" ] || { echo "No encuentro el Python de mflux en $(uv tool dir)."; exit 1; }

MODELO="mflux-community/z-image-turbo-mflux-q4"
HUB="$HOME/.cache/huggingface/hub"
# Si el servicio está en marcha, se para mientras se cambia el modelo
launchctl bootout "gui/$(id -u)/$ETIQUETA" >/dev/null 2>&1 || true

# La primera instalación bajó los pesos ORIGINALES (31 GB), que además piden ~26 GB de memoria.
# Ya no se usan: se cambia a los comprimidos (5,9 GB).
if [ -d "$HUB/models--Tongyi-MAI--Z-Image-Turbo" ]; then
  OTROS=$(ls -d "$HUB"/models--* 2>/dev/null | grep -v 'models--Tongyi-MAI--Z-Image-Turbo' | grep -v 'models--mflux-community--z-image-turbo-mflux-q4' || true)
  if [ -z "$OTROS" ] && [ ! -d "$HUB/models--mflux-community--z-image-turbo-mflux-q4" ]; then
    echo
    echo "Hay un modelo grande que ya no hace falta:"; du -sh "$HUB" 2>/dev/null || true
    read -r -p "¿Borrarlo para recuperar ese espacio? No se recupera, pero tampoco se va a usar (s/n): " R
    case "$R" in s|S|si|sí|SI|Sí) rm -rf "$HUB/models--Tongyi-MAI--Z-Image-Turbo" "$HUB/blobs"; echo "Borrado.";; *) echo "No se ha borrado.";; esac
  else
    echo "Aviso: en $HUB hay más modelos; no borro nada por mi cuenta. El grande es models--Tongyi-MAI--Z-Image-Turbo."
  fi
fi

if [ -f "$DIR/.modelo-q4" ]; then
  echo "2/6 El modelo comprimido ya está descargado y probado: me salto la prueba."
else
  echo "2/6 Imagen de prueba con el modelo comprimido (descarga 5,9 GB la primera vez)…"
  time "$CMD" --model "$MODELO" --base-model z-image-turbo \
    --prompt "storybook gouache illustration of a Basque farmhouse on green hills with a few sheep, warm evening light, soft textures" \
    --width 896 --height 720 --seed 7 --steps 9 --output "$DIR/prueba.png"
  [ -s "$DIR/prueba.png" ] || { echo "La prueba no ha generado imagen."; exit 1; }
  touch "$DIR/.modelo-q4"
  open "$DIR/prueba.png" || true
fi

# Voz: mlx-audio y la muestra de Maitane convertida a WAV (si la hay)
if [ -f "$DIR/voz/muestra.m4a" ] || [ -f "$DIR/voz/muestra.wav" ]; then
  echo "    Preparando la voz (mlx-audio)…"
  uv tool install --upgrade mlx-audio >/dev/null 2>&1 || uv tool install --upgrade mlx-audio
  if [ -f "$DIR/voz/muestra.m4a" ]; then
    afconvert -f WAVE -d LEI16@24000 -c 1 "$DIR/voz/muestra.m4a" "$DIR/voz/muestra.wav" && echo "    Muestra de voz lista."
  fi
fi
VOZ_CMD="$(command -v mlx_audio.tts.generate || true)"
[ -n "$VOZ_CMD" ] || VOZ_CMD="$HOME/.local/bin/mlx_audio.tts.generate"

echo "3/6 Descargando el servicio…"
curl -fsSL "$BASE/servidor.py?t=$(date +%s)" -o "$DIR/servidor.py.nuevo" && mv -f "$DIR/servidor.py.nuevo" "$DIR/servidor.py"
echo "    Versión del servicio: $(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$DIR/servidor.py")"

if [ -f "$DIR/.env" ] && grep -q '^IMG_SECRETO=' "$DIR/.env"; then
  SECRETO=$(sed -n 's/^IMG_SECRETO=//p' "$DIR/.env" | head -1)
else
  SECRETO=$(openssl rand -hex 24)
fi
umask 077
printf 'IMG_SECRETO=%s\n' "$SECRETO" > "$DIR/.env"

TS=$(command -v tailscale || true)
[ -n "$TS" ] || TS="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
HOST=""
if [ -x "$TS" ]; then
  H=$("$TS" status --json 2>/dev/null | /usr/bin/python3 -c 'import sys,json; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)
  [ -n "$H" ] && HOST="$H"
fi

[ -n "$HOST" ] || { echo "No he podido saber el nombre de este Mac en Tailscale. Abre Tailscale y repite."; exit 1; }
echo "4/6 Dejando el servicio en marcha (arranca solo al iniciar sesión)…"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$ETIQUETA</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>-u</string><string>$DIR/servidor.py</string></array>
  <key>EnvironmentVariables</key><dict>
    <key>IMG_SECRETO</key><string>$SECRETO</string>
    <key>IMG_PUERTO</key><string>$PUERTO</string>
    <key>IMG_DIR</key><string>$DIR/salida</string>
    <key>IMG_CMD</key><string>$CMD</string>
    <key>IMG_VOZ_CMD</key><string>$VOZ_CMD</string>
    <key>IMG_VOZ_DIR</key><string>$DIR/voz</string>
    <key>IMG_BASE</key><string>https://$HOST/img</string>
    <key>PATH</key><string>$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin</string>
    <key>HOME</key><string>$HOME</string>
  </dict>
  <key>ProcessType</key><string>Interactive</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$DIR/servicio.log</string>
  <key>StandardErrorPath</key><string>$DIR/servicio.log</string>
</dict></plist>
EOF
chmod 600 "$PLIST"
launchctl bootout "gui/$(id -u)/$ETIQUETA" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
for i in 1 2 3 4 5 6 7 8 9 10; do curl -fs "http://127.0.0.1:$PUERTO/salud" >/dev/null 2>&1 && break; sleep 1; done
curl -fs "http://127.0.0.1:$PUERTO/salud" >/dev/null || { echo "El servicio no arranca. Mira: $DIR/servicio.log"; exit 1; }

echo "5/6 Publicando por Tailscale…"
if [ -x "$TS" ] && "$TS" funnel --bg --set-path /img "http://127.0.0.1:$PUERTO" >/dev/null 2>&1; then
  echo "    Hecho: https://$HOST/img/ apunta al generador (Postiz sigue igual)."
else
  echo "    No he podido añadir la ruta sola. Lanza tú:"
  echo "      tailscale funnel --bg --set-path /img http://127.0.0.1:$PUERTO"
fi

echo "6/6 Comprobando desde fuera…"
curl -fs -m 20 "https://$HOST/img/salud" >/dev/null && echo "    Se llega desde internet: OK" || echo "    Aún no se llega desde internet (revisa el paso 5)."

echo
echo "=================================================================="
echo "LISTO. La imagen de prueba se ha abierto en pantalla."
echo "Añade esta dirección en Claude como conector personalizado,"
echo "con el nombre «Imagenes locales»:"
echo
echo "  https://$HOST/img/$SECRETO/mcp"
echo
echo "NO la pegues en el chat ni la compartas. Se guarda en $DIR/.env"
echo "A Claude dile solo: «hecho»."
echo "Para quitarlo: launchctl bootout gui/$(id -u)/$ETIQUETA; rm \"$PLIST\"; tailscale funnel --https=443 --set-path /img off"
echo "=================================================================="
