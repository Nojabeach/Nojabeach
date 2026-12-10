# Comentarios de Instagram para Claude

Servicio pequeño que corre en el Mac, al lado de Postiz, para que Claude pueda leer y responder los comentarios de @nojabeach.

- **No hay claves que copiar:** usa el permiso de Instagram que Postiz ya tiene guardado.
- **Qué puede hacer:** ver el estado, listar comentarios sin responder, responder un comentario (sin enlaces, una sola vez) y listar los hilos donde alguien ha contestado a una respuesta, que se contestan a mano.
- **Qué no puede hacer:** borrar, ocultar ni editar nada.

## Instalar (una vez, en el Mac, con Docker y Postiz en marcha)

    curl -fsSL https://raw.githubusercontent.com/Nojabeach/Nojabeach/main/instagram-motor/comentarios/instalar.sh -o instalar.sh
    bash instalar.sh

Al final enseña una dirección con un secreto. Se añade en Claude como conector personalizado, igual que Postiz. No se comparte ni se pega en ningún chat.

## Quitar

    docker rm -f ig-comentarios
    tailscale funnel --https=443 --set-path /igc off
