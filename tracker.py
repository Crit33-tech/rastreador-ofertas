"""Rastreador de ofertas y posibles errores de precio en tiendas de Perú:
Falabella, Plaza Vea, Promart, Oechsle, Coolbox, Shopstar, Claro, Metro y Tottus.

Uso:
  python tracker.py             una vuelta y avisa por Telegram
  python tracker.py --simular   una vuelta mostrando los avisos en pantalla, sin guardar nada
  python tracker.py --chat-id   muestra tu chat id (antes escríbele algo a tu bot)
  python tracker.py --probar    envía un mensaje de prueba
"""
import datetime
import functools
import gzip
import html
import json
import os
import re
import statistics
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CARPETA = Path(__file__).parent
ESTADO = CARPETA / "estado.json"
BUSCAR = "https://www.falabella.com.pe/falabella-pe/search?"
# Estas tiendas usan la misma plataforma (VTEX): nombre, dirección y prefijo para sus productos
VTEX = {
    "plazavea": ("Plaza Vea", "https://www.plazavea.com.pe", "pv"),
    "promart": ("Promart", "https://www.promart.pe", "pm"),
    "oechsle": ("Oechsle", "https://www.oechsle.pe", "oe"),
    "coolbox": ("Coolbox", "https://www.coolbox.pe", "cb"),
    "shopstar": ("Shopstar", "https://shopstar.pe", "ss"),
    "metro": ("Metro", "https://www.metro.pe", "mt"),
}
CATEGORIA_AIRES = "https://www.falabella.com.pe/falabella-pe/category/cat6370580/Aire-Acondicionado?"
PAGINAS_CATEGORIA_AIRES = 12
CATEGORIA_PERFUMES = "https://www.falabella.com.pe/falabella-pe/category/cat40727/Perfumes?"  # solo Falabella
# De la categoría de perfumes solo pasan estas marcas, de diseñador y de alta perfumería
# (quedan fuera las de catálogo, las árabes y las de famosos). config.json puede cambiarlas con "marcas_perfume"
MARCAS_PERFUME = (
    "abercrombie & fitch", "acqua di parma", "adolfo dominguez", "agatha ruiz de la prada", "azzaro",
    "banana republic", "benetton", "boss", "burberry", "bvlgari", "cacharel", "calvin klein", "carolina herrera",
    "cartier", "carven", "chanel", "chloe", "coach", "creed", "davidoff", "derek lam", "diesel", "dior", "diptyque",
    "dkny", "dolce&gabbana", "donna karan", "dsquared2", "elie saab", "escada", "estee lauder", "ferragamo",
    "giorgio armani", "givenchy", "gucci", "guerlain", "guess", "halston", "hermes", "hugo boss", "issey miyake",
    "j del pozo", "jean paul gaultier", "jimmy choo", "jo malone", "joop", "juliette has a gun", "karl lagerfeld",
    "kate spade", "kenzo", "kilian", "lacoste", "lancome", "lanvin", "mancera", "maison margiela", "marc jacobs",
    "michael kors", "miu miu", "montale", "montblanc", "moschino", "mugler", "narciso rodriguez", "nina ricci",
    "nishane", "oscar de la renta", "parfums chloe", "parfums de marly", "perry ellis", "prada", "rabanne",
    "ralph lauren", "rochas", "tom ford", "tommy hilfiger", "tous", "trussardi", "tumi", "valentino", "vera wang",
    "versace", "victorio & lucchino", "viktor & rolf", "vince camuto", "xerjoff", "yves saint laurent",
)
# Perfumes que no son el frasco original completo
PERFUME_ALTERADO = r"decant|inspirad|tester|probador|imitacion|alternativ|equivalen|feromon|recargad"
# No se avisa de lo que contenga estas palabras (config.json puede cambiarlas con "excluir")
EXCLUIR = ("generic", "aspirador")
TOTTUS = "https://tottus.falabella.com.pe/tottus-pe/search?"  # misma plataforma que Falabella
AGENTE = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) price-watcher"


def pedir(url, datos=None, tipo=None):
    cabeceras = {"User-Agent": AGENTE, "Accept-Language": "es-PE"}
    if tipo:
        cabeceras["Content-Type"] = tipo
    req = urllib.request.Request(url, data=datos, headers=cabeceras)
    with urllib.request.urlopen(req, timeout=30) as r:
        cuerpo = r.read()
    if cuerpo[:2] == b"\x1f\x8b":  # algunas tiendas envían la página comprimida
        cuerpo = gzip.decompress(cuerpo)
    return cuerpo.decode("utf-8", "replace")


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
        "marca": r.get("brand", ""),
        "nombre": f"{r.get('brand', '')} {r.get('displayName', '')}".strip(),
        "url": r.get("url", ""),
        "vendedor": r.get("sellerName", ""),
        "precio": min(general) if general else None,
        "tarjeta": min(tarjeta) if tarjeta else None,
        "normal": max(normal) if normal else None,
        "foto": next(iter(r.get("mediaUrls") or []), None),
    }


def leer_pagina(busqueda, pagina):
    return leer_listado(BUSCAR + urllib.parse.urlencode({"Ntt": busqueda, "page": pagina}))


def leer_pagina_tottus(busqueda, pagina):
    if pagina > 1:
        return []  # su buscador redirige a una categoría y repite la primera página
    productos = leer_listado(TOTTUS + urllib.parse.urlencode({"Ntt": busqueda}))
    # solo lo que vende Tottus: el resto son productos de Falabella que ya se leen allí
    return [{**p, "id": f"tt:{p['id']}"} for p in productos if p["vendedor"].strip().lower() == "tottus"]


def leer_listado(url):
    cuerpo = pedir(url)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', cuerpo, re.S)
    if not m:
        raise ValueError("la página no trae los datos de productos (¿cambió o bloqueó el acceso?)")
    resultados = json.loads(m.group(1))["props"]["pageProps"].get("results", [])
    return [p for p in map(leer_producto, resultados) if p]


def leer_producto_vtex(r, prefijo):
    """Toma la oferta disponible más barata; los productos agotados se ignoran."""
    ofertas = []
    for item in r.get("items", []):
        for vendedor in item.get("sellers", []):
            o = vendedor.get("commertialOffer", {})
            if o.get("AvailableQuantity", 0) > 0 and o.get("Price", 0) > 0:
                foto = next((i.get("imageUrl") for i in item.get("images", [])), None)
                ofertas.append((o["Price"], o.get("ListPrice") or 0, vendedor.get("sellerName", ""), foto or "",
                                str(item.get("itemId", "")), str(vendedor.get("sellerId", ""))))
    if not ofertas:
        return None
    precio, lista, vendedor, foto, sku, vendedor_id = min(ofertas)
    return {
        "id": f"{prefijo}:{r['productId']}",
        "nombre": r.get("productName", ""),
        "marca": r.get("brand", ""),
        "url": r.get("link", ""),
        "vendedor": vendedor,
        "precio": precio,
        "tarjeta": None,
        "normal": lista if lista > precio else None,
        "foto": foto or None,
        "sku": sku,
        "vendedor_id": vendedor_id,
    }


def leer_pagina_vtex(base, prefijo, busqueda, pagina):
    desde = (pagina - 1) * 50
    consulta = urllib.parse.urlencode(
        {"ft": busqueda, "_from": desde, "_to": desde + 49}, quote_via=urllib.parse.quote)
    datos = json.loads(pedir(f"{base}/api/catalog_system/pub/products/search?{consulta}"))
    return [p for p in (leer_producto_vtex(r, prefijo) for r in datos) if p]


TIENDAS = {"falabella": ("Falabella", leer_pagina)}
TIENDAS.update({clave: (nombre, functools.partial(leer_pagina_vtex, base, prefijo))
                for clave, (nombre, base, prefijo) in VTEX.items()})
# Claro no permite consultar su buscador: se leen sus páginas de categoría
TIENDAS["claro"] = ("Claro", None)
TIENDAS["tottus"] = ("Tottus", leer_pagina_tottus)

# Los celulares de Claro van atados a un plan, así que su precio no se puede comparar: se leen los demás equipos
CLARO = "https://tienda.claro.com.pe/"
CATEGORIAS_CLARO = (
    "accesorios/audio", "accesorios/smartwatch", "accesorios/computo",
    "accesorios/electrohogar/electrodomesticos", "accesorios/electrohogar/climatizacion", "accesorios/hogar/limpieza",
)


def leer_listado_claro(cuerpo):
    """Devuelve (productos, total de páginas) de una categoría de la tienda Claro."""
    estado = re.search(r'data-varname="__STATE__">\s*<script>(.*?)</script>', cuerpo, re.S)
    estado = json.loads(estado.group(1)) if estado else {}
    productos = []
    for bloque in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', cuerpo, re.S):
        datos = json.loads(bloque)
        if datos.get("@type") != "ItemList":
            continue
        for elemento in datos.get("itemListElement", []):
            r = elemento.get("item")
            if not r:
                continue
            ofertas = [o for o in r.get("offers", {}).get("offers", [])
                       if o.get("availability", "").endswith("InStock") and o.get("price", 0) > 0]
            if not ofertas:
                continue
            oferta = min(ofertas, key=lambda o: o["price"])
            # el precio tachado solo viene en los datos internos de la página
            inicio = f"$Product:sp-{r.get('mpn')}.items("
            listas = [v.get("ListPrice") or 0 for k, v in estado.items()
                      if k.startswith(inicio) and k.endswith("commertialOffer") and v.get("Price") == oferta["price"]]
            lista = max(listas, default=0)
            marca = (r.get("brand") or {}).get("name", "")
            nombre = html.unescape(r.get("name", ""))
            if marca and marca.lower() not in nombre.lower():
                nombre = f"{marca} {nombre}"
            productos.append({
                "id": f"cl:{r.get('mpn') or r['sku']}",
                "nombre": nombre,
                "url": r.get("@id", ""),
                "vendedor": (oferta.get("seller") or {}).get("name", ""),
                "precio": float(oferta["price"]),
                "tarjeta": None,
                "normal": float(lista) if lista > oferta["price"] else None,
                "foto": r.get("image") or None,
            })
    cantidad = next((v["recordsFiltered"] for v in estado.values()
                     if isinstance(v, dict) and "recordsFiltered" in v), 0)
    return productos, max(1, -(-cantidad // 12))


POR_CATEGORIAS = {
    "claro": (CATEGORIAS_CLARO, lambda c, n: CLARO + c + (f"?page={n}" if n > 1 else ""), leer_listado_claro),
}


def paginas_rotativas(total, cuantas, turno):
    """Unas cuantas páginas después de la primera, que van rotando para recorrer toda la categoría."""
    resto = list(range(2, total + 1))
    if len(resto) <= cuantas:
        return resto
    return [resto[(turno * cuantas + i) % len(resto)] for i in range(cuantas)]


def leer_categorias(clave, cfg):
    tienda = TIENDAS[clave][0]
    categorias, direccion, leer = POR_CATEGORIAS[clave]
    productos, fallos = {}, 0
    turno = int(time.time() // 300)
    for categoria in categorias:
        pendientes = [1]
        while pendientes:
            pagina = pendientes.pop(0)
            try:
                encontrados, total = leer(pedir(direccion(categoria, pagina)))
                if pagina == 1:
                    pendientes += paginas_rotativas(total, cfg.get("paginas_rotativas", 2), turno)
                for p in encontrados:
                    productos[p["id"]] = {**p, "tienda": tienda}
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 426, 428, 429):
                    # la tienda está rechazando las consultas: no se insiste
                    print(f"::warning::{tienda} rechazó la consulta (HTTP {e.code}); se deja para otra vuelta")
                    return productos, fallos + 1
                fallos += 1
                print(f"Error en {tienda}, {categoria} página {pagina}: {e}", file=sys.stderr)
            except Exception as e:
                fallos += 1
                print(f"Error en {tienda}, {categoria} página {pagina}: {e}", file=sys.stderr)
            time.sleep(cfg["segundos_entre_paginas"])
    return productos, fallos


BUSQUEDAS_AIRES = [
    "aire acondicionado split", "aire acondicionado portatil", "aire acondicionado de ventana",
    "aire acondicionado multisplit", "aire acondicionado cassette", "aire acondicionado piso techo",
]
ACCESORIOS = (r"\b(control(es)?|soporte|funda|cubierta|forro|kit|instalacion|mantenimiento|limpiador|limpieza|"
              r"filtro|manguera|tubo|tuberia|cobre|protector|base|deflector|cooler|enfriador|climatizador|ventilador|"
              r"bomba|sellador|adaptador|capacitor|sensor)\b")


def simple(texto):
    return unicodedata.normalize("NFD", texto.lower()).encode("ascii", "ignore").decode()


def excluido(texto, cfg):
    t = simple(texto)
    return any(simple(palabra) in t for palabra in cfg.get("excluir", EXCLUIR))


def es_perfume_de_marca(p, cfg):
    marcas = {simple(m) for m in cfg.get("marcas_perfume", MARCAS_PERFUME)}
    marca = simple(p.get("marca") or "").strip()
    return marca in marcas and not re.search(PERFUME_ALTERADO, simple(p["nombre"]))


def es_accesorio(nombre):
    """Es accesorio si la palabra que lo delata aparece antes de decir que es un aire acondicionado."""
    n = simple(nombre)
    if re.search(r"\bpara (el |tu )?(aire|split)", n):
        return True
    equipo = re.search(r"aire acondicionado|split|btu", n)
    return bool(re.search(ACCESORIOS, n[: equipo.start()] if equipo else n))


def es_equipo_aire(p):
    """Solo equipos: fuera accesorios, mini enfriadores, purificadores y deshumidificadores."""
    n = simple(p["nombre"])
    if es_accesorio(p["nombre"]) or not re.search(r"aire acondicionado|split|btu", n):
        return False
    if re.search(r"\bmini\b|para auto|calentador|purificador|deshum", n):
        return False
    return "btu" in n or max(p["precio"] or 0, p["tarjeta"] or 0) >= 700


def grupo_aire(nombre):
    """(tipo, BTU, inverter) para comparar equipos parecidos, o None si no se puede saber."""
    n = simple(nombre)
    if es_accesorio(nombre) or not re.search(r"aire acondicionado|split", n):
        return None
    m = re.search(r"(\d{1,2}[.,\s]?\d{3}|\d{1,2}\s?k)\s*btu", n) or re.search(r"btu\s*(\d{1,2}[.,]?\d{3})", n)
    if not m:
        return None
    btu = int(re.sub(r"\D", "", m.group(1)))
    if "k" in m.group(1):
        btu *= 1000
    for tipo, patron in (("portátil", "portatil"), ("de ventana", "ventana"), ("multisplit", "multi"),
                         ("cassette", "cass?ette"), ("piso-techo", "piso.{0,3}techo"), ("split", "split")):
        if re.search(patron, n):
            return tipo, btu, "inverter" in n
    return None


def comparar_aires(productos, previos, cfg):
    """Avisos de equipos que cuestan mucho menos que otros del mismo tipo y capacidad."""
    grupos = {}
    for p in productos.values():
        grupo = grupo_aire(p["nombre"])
        precio = min((v for v in (p["precio"], p["tarjeta"]) if v), default=None)
        if grupo and precio and precio >= cfg["precio_minimo"]:
            grupos.setdefault(grupo, []).append((p, precio))
    avisos = {}
    for (tipo, btu, inverter), lista in grupos.items():
        if len(lista) < 4:
            continue
        habitual = statistics.median(precio for _, precio in lista)
        for p, precio in lista:
            avisado = (previos.get(p["id"]) or {}).get("comparado")
            if precio <= habitual * cfg.get("error_aire_fraccion", 0.5) and (not avisado or precio < avisado * 0.8):
                p["comparado"] = precio
                nombre = f"{tipo}{' inverter' if inverter else ''} de {btu:,} BTU"
                avisos[p["id"]] = (True, f"Cuesta S/ {precio:,.2f}; lo habitual en un {nombre} es S/ {habitual:,.2f}")
    return avisos


def stock_falabella(cuerpo, sku):
    """Lee la ficha del producto: True si se puede comprar."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', cuerpo, re.S)
    if not m:
        raise ValueError("la ficha no trae datos de stock")
    datos = json.loads(m.group(1))["props"]["pageProps"]["productData"]
    if datos.get("isOutOfStock"):
        return False
    variantes = datos.get("variants", [])
    propias = [v for v in variantes if str(v.get("id")) == sku] or variantes
    return any(v.get("isPurchaseable") for v in propias)


def hay_stock(p, cfg):
    """True si se puede comprar, False si está agotado y None si la tienda no permite comprobarlo."""
    if p["tienda"] in ("Falabella", "Tottus"):
        return stock_falabella(pedir(p["url"]), p["id"].split(":")[-1])
    if p["tienda"] == "Claro":
        return None  # su ficha no trae el stock y su robots.txt no permite consultar el carrito
    prefijo = p["id"].split(":")[0]
    if prefijo == "ss":
        return None  # el robots.txt de Shopstar no permite consultar su carrito, y su catálogo no es fiable
    base = next(b for _, b, pre in VTEX.values() if pre == prefijo)
    pedido = {"items": [{"id": p["sku"], "quantity": 1, "seller": p["vendedor_id"]}],
              "country": "PER", "postalCode": cfg.get("codigo_postal", "150101")}
    r = json.loads(pedir(f"{base}/api/checkout/pub/orderForms/simulation",
                         json.dumps(pedido).encode(), "application/json"))
    return bool(r.get("items")) and r["items"][0].get("availability") == "available"


def evaluar(p, previo, cfg):
    """Devuelve (es_error, motivo) si el producto merece aviso, o None.

    previo guarda el precio más bajo visto antes; así una oferta que se va y vuelve no avisa otra vez.
    """
    mejores = []
    umbral_perfume = cfg.get("descuento_perfumes_pct", 50) if p.get("perfume") else None
    descuento_nuevo = umbral_perfume or cfg["avisar_descuento_nuevo_pct"]
    if previo and not (previo.get("precio") or previo.get("tarjeta")):
        previo = None
    for clave, etiqueta in (("precio", "precio"), ("tarjeta", "precio con tarjeta CMR")):
        actual = p[clave]
        if actual is None or actual < cfg["precio_minimo"]:
            continue
        minimo = previo.get(clave) if previo else None
        # en perfumes, además, el descuento total (sobre el tachado o sobre lo visto antes) debe superar el umbral
        if umbral_perfume and (1 - actual / max(p["normal"] or 0, minimo or 0, actual)) * 100 <= umbral_perfume:
            continue
        if minimo:
            pct = (1 - actual / minimo) * 100
            if pct >= cfg["avisar_bajada_pct"]:
                error = pct >= cfg["error_bajada_pct"]
                mejores.append((error, pct, f"El {etiqueta} bajó {pct:.0f}%: antes S/ {minimo:,.2f}, ahora S/ {actual:,.2f}"))
        elif p["normal"] and not previo:
            pct = (1 - actual / p["normal"]) * 100
            if pct >= descuento_nuevo:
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
    if "comparado" in p:
        nuevo["comparado"] = p["comparado"]
    nuevo.pop("agotado", None)
    nuevo["visto"] = hoy
    return nuevo


def formulario(datos, foto):
    """Arma el envío de un archivo: devuelve (cuerpo, tipo de contenido)."""
    limite = "----rastreador" + uuid.uuid4().hex
    partes = [f'--{limite}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
              for k, v in datos.items()]
    partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="photo"; filename="foto.jpg"\r\n'
                  "Content-Type: application/octet-stream\r\n\r\n".encode() + foto + f"\r\n--{limite}--\r\n".encode())
    return b"".join(partes), f"multipart/form-data; boundary={limite}"


def descargar(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept": "image/jpeg,image/png"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def telegram(metodo, archivo=None, **datos):
    token = os.environ.get("TELEGRAM_TOKEN")
    if not token:
        sys.exit("Falta la variable TELEGRAM_TOKEN")
    tipo = None
    if archivo:
        cuerpo, tipo = formulario(datos, archivo)
    else:
        cuerpo = urllib.parse.urlencode(datos).encode() if datos else None
    try:
        return json.loads(pedir(f"https://api.telegram.org/bot{token}/{metodo}", cuerpo, tipo))
    except urllib.error.HTTPError as e:
        # sin encadenar la excepción, para que la URL con el token no salga en los registros
        try:
            detalle = json.loads(e.read()).get("description", "")
        except Exception:
            detalle = ""
        raise RuntimeError(f"Telegram respondió {e.code} {detalle}".strip()) from None


def enviar(texto, foto=None, boton=None):
    """boton = (texto, dirección) para el botón que va debajo del mensaje."""
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not chat:
        sys.exit("Falta la variable TELEGRAM_CHAT_ID")
    extra = {}
    if boton:
        extra["reply_markup"] = json.dumps({"inline_keyboard": [[{"text": boton[0], "url": boton[1]}]]})
    if foto:
        datos = {"chat_id": chat, "caption": texto, "parse_mode": "HTML", **extra}
        try:
            telegram("sendPhoto", photo=foto, **datos)
            return
        except RuntimeError as e:
            print(f"Telegram no pudo tomar la foto de la tienda: {e}", file=sys.stderr)
        try:
            telegram("sendPhoto", archivo=descargar(foto), **datos)
            return
        except Exception as e:
            # sin foto, el aviso sale igual como texto; el ::warning:: queda visible en GitHub
            print(f"::warning::Aviso enviado sin foto ({foto}): {e}")
    telegram("sendMessage", chat_id=chat, text=texto, parse_mode="HTML", **extra)


def mensaje(p, error, motivo):
    """Nombre, precio y precio tachado; solo se añade lo que haga falta saber antes de comprar."""
    actual = min(v for v in (p["precio"], p["tarjeta"]) if v)
    linea = f"💰 <b>S/ {actual:,.2f}</b>"
    if actual == p["tarjeta"] and actual != p["precio"]:
        linea += " con tarjeta CMR"
    if p["normal"] and p["normal"] > actual:
        linea += f"  (-{(1 - actual / p['normal']) * 100:.0f}%)\n<s>S/ {p['normal']:,.2f}</s>"
    lineas = ["<b>🚨 POSIBLE ERROR DE PRECIO</b>"] if error else []
    lineas += [f"<a href=\"{html.escape(p['url'])}\">{html.escape(p['nombre'])}</a>", linea]
    # el descuento de un producto nuevo ya se ve en el precio; las bajadas y comparaciones hay que explicarlas
    razon, *notas = motivo.split("\n")
    if "de descuento:" not in razon:
        lineas.append(razon)
    lineas += notas
    if simple(p["vendedor"]).replace(" ", "") not in ("", simple(p["tienda"]).replace(" ", "")):
        lineas.append(f"Vende: {html.escape(p['vendedor'])}")
    return "\n".join(lineas)


def leer_tienda(clave, cfg):
    tienda, leer = TIENDAS[clave]
    if clave in POR_CATEGORIAS:
        productos, fallos = leer_categorias(clave, cfg)
        print(f"{tienda}: {len(productos)} productos leídos")
        if not productos:
            print(f"::warning::No se pudo leer nada de {tienda}")
        return productos, fallos
    consultas = []
    for busqueda in dict.fromkeys(cfg["busquedas"] + BUSQUEDAS_AIRES):
        if excluido(busqueda, cfg):
            continue
        filtro = es_equipo_aire if busqueda.startswith("aire acondicionado") else None
        for pagina in range(1, cfg["paginas_por_busqueda"] + 1):
            consultas.append((f"'{busqueda}' página {pagina}", functools.partial(leer, busqueda, pagina), filtro))
    if clave == "falabella":
        # la búsqueda de Falabella muestra muy pocos aires; su categoría los trae todos
        for pagina in range(1, PAGINAS_CATEGORIA_AIRES + 1):
            url = CATEGORIA_AIRES + f"page={pagina}"
            consultas.append((f"categoría de aires página {pagina}", functools.partial(leer_listado, url), es_equipo_aire))
        # hay miles de perfumes: la primera página y otras que van rotando
        turno = int(time.time() // 300)
        rotativas = paginas_rotativas(cfg.get("total_paginas_perfumes", 208), cfg.get("paginas_perfumes", 30), turno)
        for pagina in [1] + rotativas:
            url = CATEGORIA_PERFUMES + f"page={pagina}"
            consultas.append((f"categoría de perfumes página {pagina}", functools.partial(leer_listado, url),
                              functools.partial(es_perfume_de_marca, cfg=cfg)))

    productos, fallos = {}, 0
    for descripcion, consultar, filtro in consultas:
        try:
            for p in consultar():
                if not filtro or filtro(p):
                    if descripcion.startswith("categoría de perfumes"):
                        p = {**p, "perfume": True}
                    productos[p["id"]] = {**p, "tienda": tienda}
        except Exception as e:
            fallos += 1
            print(f"Error en {tienda}, {descripcion}: {e}", file=sys.stderr)
        time.sleep(cfg["segundos_entre_paginas"])
    print(f"{tienda}: {len(productos)} productos leídos")
    if not productos:
        print(f"::warning::No se pudo leer nada de {tienda}")
    return productos, fallos


def vuelta(simular):
    cfg = json.loads((CARPETA / "config.json").read_text(encoding="utf-8"))
    estado = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
    if not simular and not (os.environ.get("TELEGRAM_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
        sys.exit("Faltan TELEGRAM_TOKEN o TELEGRAM_CHAT_ID")

    # una tienda por hilo: se leen a la vez, pero cada una recibe las consultas de una en una
    claves = cfg.get("tiendas", list(TIENDAS))
    productos, fallos = {}, 0
    with ThreadPoolExecutor(len(claves)) as hilos:
        for encontrados, errores in hilos.map(lambda clave: leer_tienda(clave, cfg), claves):
            productos.update(encontrados)
            fallos += errores
    if not productos:
        sys.exit("No se pudo leer ningún producto")
    productos = {k: p for k, p in productos.items() if not excluido(f"{p.get('marca', '')} {p['nombre']}", cfg)}

    avisos = []
    aires = comparar_aires(productos, estado, cfg)
    for pid, p in productos.items():
        resultado = aires.get(pid) or evaluar(p, estado.get(pid), cfg)
        if resultado:
            avisos.append((p, *resultado))
    avisos.sort(key=lambda a: not a[1])  # primero los posibles errores

    # Lo que no quepa en esta vuelta o falle al enviarse no se guarda, así se reintenta en la siguiente.
    # Lo agotado se anota y se vuelve a comprobar al día siguiente.
    hoy = datetime.date.today()
    pendientes = {p["id"] for p, _, _ in avisos}
    enviados = revisados = agotados = 0
    for p, error, motivo in avisos:
        if enviados >= cfg["max_avisos_por_vuelta"] or revisados >= cfg.get("max_revisiones_stock", 60):
            break
        if (estado.get(p["id"]) or {}).get("agotado") == hoy.isoformat():
            continue
        revisados += 1
        try:
            stock = hay_stock(p, cfg)
        except Exception as e:
            print(f"No se pudo comprobar el stock de {p['url']}: {e}", file=sys.stderr)
            continue
        finally:
            time.sleep(0.5)
        if stock is False:
            agotados += 1
            estado[p["id"]] = {**estado.get(p["id"], {}), "agotado": hoy.isoformat(), "visto": hoy.isoformat()}
            continue
        if stock is None:
            motivo += "\n⚠️ Stock sin comprobar"
        if simular:
            print("\n" + mensaje(p, error, motivo))
        else:
            try:
                enviar(mensaje(p, error, motivo), p.get("foto"), (f"🛒 Ver en {p['tienda']}", p["url"]))
                time.sleep(1.2)
            except Exception as e:
                print(f"No se pudo avisar: {e}", file=sys.stderr)
                continue
        enviados += 1
        pendientes.discard(p["id"])
    print(f"\nAvisos enviados: {enviados} | descartados por falta de stock: {agotados}")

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
