#!/bin/bash
# Instala en este Mac el servicio de comentarios de Instagram para Claude.
# Qué hace: (1) localiza tu Postiz en Docker, (2) arranca al lado un contenedor pequeño
# («ig-comentarios») que lee el permiso de Instagram que Postiz ya tiene, (3) lo publica
# por Tailscale en una dirección con un secreto que solo ves tú, y (4) te enseña esa
# dirección para que la añadas en Claude como conector. No toca Postiz ni sus datos.
set -euo pipefail
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin"
DIR="$HOME/ig-comentarios"
BASE="https://raw.githubusercontent.com/Nojabeach/Nojabeach/main/instagram-motor/comentarios"
PUERTO=8765
mkdir -p "$DIR"; chmod 700 "$DIR"

command -v docker >/dev/null || { echo "No encuentro Docker. Abre Docker Desktop y vuelve a lanzar esto."; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker no está arrancado. Abre Docker Desktop y vuelve a lanzar esto."; exit 1; }

echo "1/5 Buscando Postiz en Docker…"
PZ=$(docker ps --format '{{.Names}}|{{.Image}}' | awk -F'|' 'tolower($2) ~ /postiz/ && tolower($2) !~ /postgres|redis|temporal|elastic/ {print $1; exit}')
[ -n "$PZ" ] || PZ=$(docker ps --format '{{.Names}}' | grep -ix 'postiz' | head -1 || true)
[ -n "$PZ" ] || { echo "No veo el contenedor de Postiz en marcha (docker ps). Arráncalo y repite."; exit 1; }
DBURL=$(docker inspect "$PZ" --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^DATABASE_URL=//p' | head -1 | sed -e 's/^"//' -e 's/"$//')
RED=$(docker inspect "$PZ" --format '{{range $k,$v := .NetworkSettings.Networks}}{{println $k}}{{end}}' | head -1)
[ -n "$DBURL" ] && [ -n "$RED" ] || { echo "No he podido leer la configuración de Postiz ($PZ)."; exit 1; }
echo "    Postiz: $PZ · red: $RED"

echo "2/5 Descargando el servicio…"
if [ -f "$(dirname "$0")/servidor.py" ] && [ -f "$(dirname "$0")/Dockerfile" ]; then
  cp "$(dirname "$0")/servidor.py" "$(dirname "$0")/Dockerfile" "$DIR/"
else
  curl -fsSL "$BASE/servidor.py?t=$(date +%s)" -o "$DIR/servidor.py"
  curl -fsSL "$BASE/Dockerfile?t=$(date +%s)" -o "$DIR/Dockerfile"
fi

# El secreto se crea aquí y se queda aquí (si ya existía, se conserva para no cambiar la dirección)
if [ -f "$DIR/.env" ] && grep -q '^IG_SECRETO=' "$DIR/.env"; then
  SECRETO=$(sed -n 's/^IG_SECRETO=//p' "$DIR/.env" | head -1)
else
  SECRETO=$(openssl rand -hex 24)
fi
umask 077
printf 'DATABASE_URL=%s\nIG_SECRETO=%s\nIG_INTEGRATION_ID=%s\n' "$DBURL" "$SECRETO" "${IG_INTEGRATION_ID:-}" > "$DIR/.env"

echo "3/5 Arrancando el contenedor ig-comentarios…"
docker build -q -t ig-comentarios "$DIR" >/dev/null
docker rm -f ig-comentarios >/dev/null 2>&1 || true
docker run -d --name ig-comentarios --restart unless-stopped --env-file "$DIR/.env" --network "$RED" \
  -p 127.0.0.1:$PUERTO:8765 -v ig-comentarios-datos:/data ig-comentarios >/dev/null
for i in 1 2 3 4 5 6 7 8 9 10; do
  curl -fs "http://127.0.0.1:$PUERTO/salud" >/dev/null 2>&1 && break; sleep 1
done
curl -fs "http://127.0.0.1:$PUERTO/salud" >/dev/null || { echo "El servicio no arranca. Mira: docker logs ig-comentarios"; exit 1; }

echo "4/5 Comprobando Instagram (cuenta y permiso de comentarios)…"
curl -s -X POST "http://127.0.0.1:$PUERTO/$SECRETO/mcp" -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"estado","arguments":{}}}' \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["result"]["content"][0]["text"])' 2>/dev/null \
  || echo "    (no he podido mostrar el estado; mira: docker logs ig-comentarios)"

echo "5/5 Publicando por Tailscale…"
TS=$(command -v tailscale || true)
[ -n "$TS" ] || TS="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
HOST="EL-NOMBRE-DE-TU-MAC.ts.net"
if [ -x "$TS" ]; then
  H=$("$TS" status --json 2>/dev/null | python3 -c 'import sys,json; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)
  [ -n "$H" ] && HOST="$H"
  if "$TS" funnel --bg --set-path /igc "http://127.0.0.1:$PUERTO" >/dev/null 2>&1; then
    echo "    Hecho: https://$HOST/igc/ apunta al servicio (Postiz sigue igual en https://$HOST/)."
  else
    echo "    No he podido añadir la ruta sola. Lanza tú:"
    echo "      \"$TS\" funnel --bg --set-path /igc http://127.0.0.1:$PUERTO"
  fi
else
  echo "    No encuentro Tailscale. Cuando lo tengas a mano, lanza:"
  echo "      tailscale funnel --bg --set-path /igc http://127.0.0.1:$PUERTO"
fi

echo
echo "=================================================================="
echo "LISTO. Añade esta dirección en Claude como conector personalizado"
echo "(igual que hiciste con Postiz), con el nombre «Instagram comentarios»:"
echo
echo "  https://$HOST/igc/$SECRETO/mcp"
echo
echo "No la pegues en ningún chat ni la compartas: quien la tenga puede"
echo "responder comentarios en tu cuenta. Se guarda en $DIR/.env"
echo "Para quitarlo todo: docker rm -f ig-comentarios; tailscale funnel --https=443 --set-path /igc off"
echo "=================================================================="
