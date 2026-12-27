# rambot

Bot de Telegram que vigila la sección «Turno de riego» de la
[Real Acequia de Moncada](https://realacequiamoncada.com/web#turno) y avisa cuando cambia.
Solo necesita Python 3.8 o superior, sin dependencias.

> **Aviso:** este bot no es oficial ni tiene relación con la Real Acequia de Moncada.
> Los horarios válidos son los que publica la comunidad de regantes en
> [su web](https://realacequiamoncada.com/web#turno).

- `/start`: da la bienvenida, activa los avisos y envía el turno actual.
- `/stop`: los desactiva y lo confirma con un mensaje.

En chats privados aparecen también como dos botones fijos, «Start» y «Stop», bajo el cuadro de texto.

## Instalación en Ubuntu

```bash
git clone https://github.com/adrianca88/RealAcequiaMoncadaBot.git
cd RealAcequiaMoncadaBot
sudo ./install.sh
sudo nano /etc/rambot/config.json      # token de @BotFather e intervalo
sudo systemctl restart rambot
journalctl -u rambot -f                # registro
```

Para actualizar el código, vuelve a ejecutar `sudo ./install.sh`: conserva configuración y suscriptores.

## Configuración

| Clave | Significado |
|---|---|
| `telegram_token` | Token del bot |
| `check_interval_minutes` | Minutos entre comprobaciones (mínimo 1, por defecto 30) |
| `url` | Página que se vigila |
| `github_url` | Enlace al proyecto en la bienvenida; vacío, no se muestra |

Tras cambiarla hay que reiniciar el servicio. Los suscriptores se guardan en `/var/lib/rambot/state.json`.

## Desarrollo

```bash
python3 rambot.py --print              # muestra el turno actual, sin token
cp config.example.json config.json     # ejecución local: python3 rambot.py
python3 -m unittest
```
