"""Rastreador de ofertas y posibles errores de precio en Falabella y Plaza Vea (Perú).

Uso:
  python tracker.py             una vuelta y avisa por Telegram
  python tracker.py --simular   una vuelta mostrando los avisos en pantalla, sin guardar nada
  python tracker.py --chat-id   muestra tu chat id (antes escríbele algo a tu bot)
  python tracker.py --probar    envía un mensaje de prueba
"""
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

CARPETA = Path(__file__).parent
ESTADO = CARPETA / "estado.json"
BUSCAR = "https://www.falabella.com.pe/falabella-pe/search?"
PLAZAVEA = "https://www.plazavea.com.pe/api/catalog_system/pub/products/search?"
AGENTE = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) price-watcher"


def pedir(url, datos=None):
    req = urllib.request.Request(url, data=datos, headers={"User-Agent": AGENTE, "Accept-Language": "es-PE"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def numero(texto):
    return float(str(texto).replace(",", ""))


def leer_producto(r):
    """Separa el precio para todos, el precio con tarjeta CMR y el precio tachado."""
    general, tarjeta, normal = [], [], []
    for p in r.get("prices", []):
        valores = [numero(v) for v in p.get("price", [])]
        if p.get("crossed"):
            normal += valores
        elif p.get("type") == "cmrPrice":
            tarjeta += valores
        else:
            general += valores
    if not (general or tarjeta):
        return None
    return {
        "id": str(r["skuId"]),
        "nombre": f"{r.get('brand', '')} {r.get('displayName', '')}".strip(),
        "url": r.get("url", ""),
        "vendedor": r.get("sellerName", ""),
        "precio": min(general) if general else None,
        "tarjeta": min(tarjeta) if tarjeta else None,
        "normal": max(normal) if normal else None,
    }


def leer_pagina(busqueda, pagina):
    cuerpo = pedir(BUSCAR + urllib.parse.urlencode({"Ntt": busqueda, "page": pagina}))
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', cuerpo, re.S)
    if not m:
        raise ValueError("la página no trae los datos de productos (¿cambió o bloqueó el acceso?)")
    resultados = json.loads(m.group(1))["props"]["pageProps"].get("results", [])
    return [p for p in map(leer_producto, resultados) if p]


def leer_producto_plazavea(r):
    """Toma la oferta disponible más barata; los productos agotados se ignoran."""
    ofertas = []
    for item in r.get("items", []):
        for vendedor in item.get("sellers", []):
            o = vendedor.get("commertialOffer", {})
            if o.get("AvailableQuantity", 0) > 0 and o.get("Price", 0) > 0:
                ofertas.append((o["Price"], o.get("ListPrice") or 0, vendedor.get("sellerName", "")))
    if not ofertas:
        return None
    precio, lista, vendedor = min(ofertas)
    return {
        "id": "pv:" + str(r["productId"]),
        "nombre": r.get("productName", ""),
        "url": r.get("link", ""),
        "vendedor": vendedor,
        "precio": precio,
        "tarjeta": None,
        "normal": lista if lista > precio else None,
    }


def leer_pagina_plazavea(busqueda, pagina):
    desde = (pagina - 1) * 50
    consulta = urllib.parse.urlencode(
        {"ft": busqueda, "_from": desde, "_to": desde + 49}, quote_via=urllib.parse.quote)
    return [p for p in map(leer_producto_plazavea, json.loads(pedir(PLAZAVEA + consulta))) if p]


TIENDAS = {"falabella": ("Falabella", leer_pagina), "plazavea": ("Plaza Vea", leer_pagina_plazavea)}


def evaluar(p, previo, cfg):
    """Devuelve (es_error, motivo) si el producto merece aviso, o None.

    previo guarda el precio más bajo visto antes; así una oferta que se va y vuelve no avisa otra vez.
    """
    mejores = []
    for clave, etiqueta in (("precio", "precio"), ("tarjeta", "precio con tarjeta CMR")):
        actual = p[clave]
        if actual is None or actual < cfg["precio_minimo"]:
            continue
        minimo = previo.get(clave) if previo else None
        if minimo:
            pct = (1 - actual / minimo) * 100
            if pct >= cfg["avisar_bajada_pct"]:
                error = pct >= cfg["error_bajada_pct"]
                mejores.append((error, pct, f"El {etiqueta} bajó {pct:.0f}%: antes S/ {minimo:,.2f}, ahora S/ {actual:,.2f}"))
        elif p["normal"] and not previo:
            pct = (1 - actual / p["normal"]) * 100
            if pct >= cfg["avisar_descuento_nuevo_pct"]:
                error = pct >= cfg["error_descuento_pct"]
                mejores.append((error, pct, f"{pct:.0f}% de descuento: S/ {actual:,.2f} ({etiqueta}), tachado S/ {p['normal']:,.2f}"))
    if not mejores:
        return None
    error, _, motivo = max(mejores)
    return error, motivo


def actualizar(previo, p, hoy):
    nuevo = dict(previo or {})
    for clave in ("precio", "tarjeta"):
        if p[clave] is not None:
            nuevo[clave] = min(p[clave], nuevo.get(clave) or p[clave])
    nuevo["visto"] = hoy
    return nuevo


def telegram(metodo, **datos):
    token = os.environ.get("TELEGRAM_TOKEN")
    if not token:
        sys.exit("Falta la variable TELEGRAM_TOKEN")
    cuerpo = urllib.parse.urlencode(datos).encode() if datos else None
    try:
        return json.loads(pedir(f"https://api.telegram.org/bot{token}/{metodo}", cuerpo))
    except urllib.error.HTTPError as e:
        # sin encadenar la excepción, para que la URL con el token no salga en los registros
        raise RuntimeError(f"Telegram respondió {e.code}") from None


def enviar(texto):
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not chat:
        sys.exit("Falta la variable TELEGRAM_CHAT_ID")
    telegram("sendMessage", chat_id=chat, text=texto, parse_mode="HTML")


def mensaje(p, error, motivo):
    titulo = "🚨 POSIBLE ERROR DE PRECIO" if error else "🔥 OFERTA"
    return (f"<b>{titulo}</b>\n{html.escape(p['nombre'])}\n{motivo}\n"
            f"Tienda: {p['tienda']} | Vende: {html.escape(p['vendedor'])}\n{html.escape(p['url'])}")


def vuelta(simular):
    cfg = json.loads((CARPETA / "config.json").read_text(encoding="utf-8"))
    estado = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
    if not simular and not (os.environ.get("TELEGRAM_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
        sys.exit("Faltan TELEGRAM_TOKEN o TELEGRAM_CHAT_ID")

    productos, fallos = {}, 0
    for clave in cfg.get("tiendas", list(TIENDAS)):
        tienda, leer = TIENDAS[clave]
        leidos = 0
        for busqueda in cfg["busquedas"]:
            for pagina in range(1, cfg["paginas_por_busqueda"] + 1):
                try:
                    for p in leer(busqueda, pagina):
                        productos[p["id"]] = {**p, "tienda": tienda}
                        leidos += 1
                except Exception as e:
                    fallos += 1
                    print(f"Error en {tienda}, '{busqueda}' página {pagina}: {e}", file=sys.stderr)
                time.sleep(cfg["segundos_entre_paginas"])
        print(f"{tienda}: {leidos} resultados leídos")
        if not leidos:
            print(f"::warning::No se pudo leer nada de {tienda}")
    if not productos:
        sys.exit("No se pudo leer ningún producto")

    avisos = []
    for pid, p in productos.items():
        resultado = evaluar(p, estado.get(pid), cfg)
        if resultado:
            avisos.append((p, *resultado))
    avisos.sort(key=lambda a: not a[1])  # primero los posibles errores

    # Lo que no quepa en esta vuelta o falle al enviarse no se guarda, así se reintenta en la siguiente.
    pendientes = {p["id"] for p, _, _ in avisos}
    for p, error, motivo in avisos[: cfg["max_avisos_por_vuelta"]]:
        if simular:
            print("\n" + mensaje(p, error, motivo))
        else:
            try:
                enviar(mensaje(p, error, motivo))
                time.sleep(1.2)
            except Exception as e:
                print(f"No se pudo avisar: {e}", file=sys.stderr)
                continue
        pendientes.discard(p["id"])

    hoy = datetime.date.today()
    for pid, p in productos.items():
        if pid not in pendientes:
            estado[pid] = actualizar(estado.get(pid), p, hoy.isoformat())
    limite = (hoy - datetime.timedelta(days=45)).isoformat()
    estado = {k: v for k, v in estado.items() if v["visto"] >= limite}
    if not simular:
        ESTADO.write_text(json.dumps(estado, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    print(f"\nProductos leídos: {len(productos)} | avisos: {len(avisos)} | páginas con error: {fallos}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if "--chat-id" in sys.argv:
        chats = {m["message"]["chat"]["id"] for m in telegram("getUpdates")["result"] if "message" in m}
        print("Tu chat id:", ", ".join(map(str, chats)) if chats else "no hay mensajes; escríbele 'hola' a tu bot y repite")
    elif "--probar" in sys.argv:
        enviar("✅ El rastreador de ofertas está conectado.")
        print("Mensaje enviado")
    else:
        vuelta("--simular" in sys.argv)


if __name__ == "__main__":
    main()
