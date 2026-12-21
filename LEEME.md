# Rastreador de ofertas (Falabella Perú)

Revisa tecnología y electrohogar y te avisa por Telegram de ofertas y posibles errores de precio.
El token de tu bot es como una contraseña: no lo escribas en ningún archivo ni lo compartas en chats.

## 1. Crear el bot de Telegram
1. En Telegram busca **@BotFather**, envía `/newbot` y sigue los pasos. Copia el token.
2. Abre tu bot nuevo y envíale `hola`.
3. En PowerShell, dentro de esta carpeta, obtén tu chat id:

```powershell
$env:TELEGRAM_TOKEN = "PEGA_AQUI_TU_TOKEN"
```

```powershell
python tracker.py --chat-id
```

4. Comprueba que te llega un mensaje:

```powershell
$env:TELEGRAM_CHAT_ID = "TU_CHAT_ID"
```

```powershell
python tracker.py --probar
```

## 2. Dejarlo encendido 24/7 (GitHub, gratis)
1. Crea una cuenta en github.com y un repositorio nuevo **público** (en uno privado, los minutos gratis no alcanzan).
2. Con **Add file > Upload files** sube `tracker.py`, `config.json`, `test_tracker.py` y `LEEME.md`.
3. Con **Add file > Create new file** escribe como nombre `.github/workflows/rastreador.yml` y pega el contenido de ese archivo.
4. En **Settings > Secrets and variables > Actions** crea dos secretos: `TELEGRAM_TOKEN` y `TELEGRAM_CHAT_ID`.
5. En la pestaña **Actions**, abre "Rastreador de ofertas" y pulsa **Run workflow**. Si sale en verde, ya funciona solo.

## Ajustes (`config.json`)
| Campo | Qué hace |
|---|---|
| `busquedas` | Productos a vigilar |
| `avisar_bajada_pct` | Avisa si baja este % respecto al precio más bajo ya visto |
| `avisar_descuento_nuevo_pct` | Descuento mínimo para avisar de un producto visto por primera vez |
| `error_bajada_pct`, `error_descuento_pct` | A partir de aquí lo marca como posible error |
| `max_avisos_por_vuelta` | Tope de mensajes por revisión; el resto sale en la siguiente |

## Límites
- GitHub programa la revisión cada 5 minutos como mínimo y a veces se retrasa. Los errores de precio pueden durar menos.
- Solo mira las primeras 2 páginas de cada búsqueda, no todo el catálogo.
- El precio "tachado" lo pone la tienda y puede estar inflado. Las bajadas respecto al historial son más fiables.
- Las condiciones de GitHub limitan Actions a tareas relacionadas con el software del repositorio; un rastreador es zona gris y podrían desactivarlo. En ese caso se pasa a un servidor propio (unos US$5 al mes).
- Falabella podría bloquear las consultas desde los servidores de GitHub. Se sabrá en la primera ejecución.
- Una tienda puede anular un pedido hecho sobre un precio erróneo.
