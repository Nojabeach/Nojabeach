#!/bin/bash
# Limpieza diaria de la biblioteca de Postiz: borra del disco los archivos de lo YA publicado
# (hace más de 1 día) y los sueltos que no usa ninguna publicación (más de 2 días).
# Nunca toca lo que está en cola. Primero te enseña cuánto borraría y te pregunta.
set -euo pipefail
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin"
DIR="$HOME/ig-limpieza"
BASE="https://raw.githubusercontent.com/Nojabeach/Nojabeach/main/instagram-motor/limpieza"
mkdir -p "$DIR"; chmod 700 "$DIR"
docker info >/dev/null 2>&1 || { echo "Docker no está arrancado."; exit 1; }

PZ=$(docker ps --format '{{.Names}}|{{.Image}}' | awk -F'|' 'tolower($2) ~ /postiz/ && tolower($2) !~ /postgres|redis|temporal|elastic/ {print $1; exit}')
[ -n "$PZ" ] || PZ=$(docker ps --format '{{.Names}}' | grep -ix 'postiz' | head -1 || true)
[ -n "$PZ" ] || { echo "No veo el contenedor de Postiz en marcha."; exit 1; }
ENVS=$(docker inspect "$PZ" --format '{{range .Config.Env}}{{println .}}{{end}}')
DBURL=$(echo "$ENVS" | sed -n 's/^DATABASE_URL=//p' | head -1 | sed -e 's/^"//' -e 's/"$//')
SUBIDAS=$(echo "$ENVS" | sed -n 's/^UPLOAD_DIRECTORY=//p' | head -1 | sed -e 's/^"//' -e 's/"$//')
[ -n "$SUBIDAS" ] || SUBIDAS="/uploads"
RED=$(docker inspect "$PZ" --format '{{range $k,$v := .NetworkSettings.Networks}}{{println $k}}{{end}}' | head -1)
[ -n "$DBURL" ] && [ -n "$RED" ] || { echo "No he podido leer la configuración de Postiz."; exit 1; }
echo "Postiz: $PZ · carpeta de archivos: $SUBIDAS"

if [ -f "$(dirname "$0")/limpiar.py" ]; then cp "$(dirname "$0")/limpiar.py" "$DIR/"; else curl -fsSL "$BASE/limpiar.py?t=$(date +%s)" -o "$DIR/limpiar.py"; fi
cat > "$DIR/Dockerfile" <<'EOF'
FROM python:3.12-alpine
RUN pip install --no-cache-dir "pg8000>=1.30,<2"
WORKDIR /app
COPY limpiar.py .
CMD ["python", "-u", "limpiar.py"]
EOF
umask 077
printf 'DATABASE_URL=%s\nUPLOAD_DIRECTORY=%s\n' "$DBURL" "$SUBIDAS" > "$DIR/.env"
docker build -q -t ig-limpieza "$DIR" >/dev/null

echo
echo "Esto es lo que se borraría AHORA (simulación, aún no se borra nada):"
docker run --rm --env-file "$DIR/.env" --network "$RED" --volumes-from "$PZ" ig-limpieza python -u limpiar.py --simular
echo
read -r -p "¿Borrar eso ahora y dejar la limpieza diaria en marcha? Los archivos borrados no se recuperan (s/n): " R
case "$R" in
  s|S|si|sí|SI|Sí)
    docker rm -f ig-limpieza >/dev/null 2>&1 || true
    docker run -d --name ig-limpieza --restart unless-stopped --env-file "$DIR/.env" --network "$RED" --volumes-from "$PZ" ig-limpieza >/dev/null
    sleep 5; docker logs ig-limpieza 2>&1 | tail -2
    echo "Hecho. Limpia una vez al día. Para ver qué hace: docker logs ig-limpieza · Para quitarlo: docker rm -f ig-limpieza" ;;
  *) echo "No se ha borrado nada ni se ha dejado nada en marcha." ;;
esac
