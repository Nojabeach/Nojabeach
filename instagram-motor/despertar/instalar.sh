#!/bin/bash
# Despierta el Mac dos veces al día para @nojabeach: 08:25 y 18:20.
# macOS solo deja un despertar fijo, así que un pequeño servicio del sistema programa
# cada día los despertares de hoy y de mañana. No duerme el Mac por su cuenta:
# eso lo decide Amphetamine (o el reposo normal) fuera de las ventanas.
set -euo pipefail
DIR="/Library/Application Support/ig-despertar"
ETIQUETA="com.nojabeach.ig-despertar"
PLIST="/Library/LaunchDaemons/$ETIQUETA.plist"
HORAS="${IG_HORAS:-08:25 18:20}"

echo "Te pedirá tu contraseña de administradora (para programar despertares hace falta)."
sudo mkdir -p "$DIR"
sudo tee "$DIR/despertar.sh" >/dev/null <<SCRIPT
#!/bin/bash
# Programa los despertares de hoy y mañana que aún no han pasado.
ahora=\$(date +%s)
for d in 0 1; do
  dia=\$(date -v+\${d}d +%m/%d/%y)
  for h in $HORAS; do
    t="\$dia \$h:00"
    ts=\$(date -j -f "%m/%d/%y %H:%M:%S" "\$t" +%s)
    [ "\$ts" -gt "\$ahora" ] || continue
    largo=\$(date -j -f "%m/%d/%y %H:%M:%S" "\$t" +"%m/%d/%Y %H:%M:%S")
    pmset -g sched | grep -q "\$largo" && continue
    pmset schedule wakeorpoweron "\$t"
  done
done
SCRIPT
sudo chmod 755 "$DIR/despertar.sh"
sudo chown -R root:wheel "$DIR"

sudo tee "$PLIST" >/dev/null <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$ETIQUETA</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/despertar.sh</string></array>
  <key>RunAtLoad</key><true/>
  <key>StartCalendarInterval</key><array>
    <dict><key>Hour</key><integer>0</integer><key>Minute</key><integer>5</integer></dict>
    <dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>35</integer></dict>
    <dict><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
  </array>
</dict></plist>
PL
sudo chown root:wheel "$PLIST"; sudo chmod 644 "$PLIST"
sudo launchctl bootout system/$ETIQUETA >/dev/null 2>&1 || true
sudo launchctl bootstrap system "$PLIST"
sleep 2
echo
echo "Despertares programados ahora mismo:"
pmset -g sched
echo
echo "LISTO. El Mac se despertará a las ${HORAS// / y } todos los días."
echo "Para quitarlo: sudo launchctl bootout system/$ETIQUETA; sudo rm \"$PLIST\"; sudo rm -rf \"$DIR\"; sudo pmset schedule cancelall"
