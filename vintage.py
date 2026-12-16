"""Hojas topográficas antiguas (1:50 000, serie E733 de la República Dominicana) montadas sobre el relieve en 3D.

    import vintage
    vintage.generar_hoja("Bonao", calidad="borrador")            # nombre o código de hoja: "6172 IV"
    vintage.hojas()                                               # las 121 hojas del catálogo

Flujo: GeoPDF de la Biblioteca PCL (U. Texas) -> georreferencia (datum leído del PDF) -> DEM GEM-15 de Google (15 m; respaldo Copernicus 30 m) ->
alineación automática hoja/DEM con el agua impresa -> sombreado impreso atenuado -> malla 3D en Blender (Cycles) con cámara inclinada -> título y créditos.
Diseño inspirado en 3d-vintage-topo-maps de Milos Popovic.
"""
import os, sys, re, json, math, time, shutil, subprocess, tarfile
import numpy as np, cv2, rasterio
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter, map_coordinates, label, distance_transform_edt
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.transform import from_origin

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path: sys.path.insert(0, AQUI)
import catalogo_utexas as cat, georef_hoja as geo, gem15, capas_geo

UTM = 32619
BLENDER_URL = "https://download.blender.org/release/Blender4.2/blender-4.2.3-linux-x64.tar.xz"
# calidad -> (ancho del render px, muestras Cycles, resolución de la textura en m/px)
CALIDAD = {"borrador (1400 px, 12 muestras)": (1400, 12, 10.0), "buena (2400 px, 32 muestras)": (2400, 32, 5.0), "alta (3200 px, 64 muestras)": (3200, 64, 5.0)}
FONDOS = {"papel": (233, 227, 215), "gris claro": (226, 226, 226), "blanco": (250, 250, 250), "pizarra": (44, 48, 54), "negro": (20, 20, 20)}
CREDITOS_BASE = dict(elaboracion="@elisaurysuárez", inspirado="Milos Popovic", mapa="Hoja topográfica 1:50 000, serie E733 (NIMA/DMA), Biblioteca PCL, Univ. de Texas",
                     dem="GEM-15 DTM 15 m © Google (CC BY 4.0)", render="Blender (Cycles)", nota="")


# ------------------------------------------------------------------ catálogo
def hojas(actualizar=False):
    """Lista de hojas (dict con nombre, hoja, anio, mb, url), por nombre. Con actualizar=True lee el índice vivo de la Biblioteca PCL."""
    return sorted(cat.cargar_catalogo(actualizar=actualizar), key=lambda h: (cat._norm(h["nombre"]), h["anio"] or 0))


def etiqueta(h):
    return f'{h["nombre"]} · {h["hoja"]} ({h["anio"]})'


def _hoja(q):
    if isinstance(q, dict): return q
    return cat.buscar(q, cat.cargar_catalogo(actualizar=False))


def _slug(h):
    return cat._norm(h["nombre"]).replace(" ", "_") + "_" + h["hoja"].replace(" ", "").lower()


# ------------------------------------------------------------------ utilidades de imagen y DEM
def rel_dem(z, cs, sigma_m=400):
    return z - gaussian_filter(z, sigma_m / cs)


def mascara_agua_azul(rgb, tmin=900):
    r, g, b = [rgb[..., i].astype(int) for i in range(3)]
    m = (((b - r) > 35) & (b > 140)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    lab, n = label(m); tam = np.bincount(lab.ravel()); ok = np.nonzero(tam > tmin)[0]; ok = ok[ok > 0]
    return np.isin(lab, ok)


def solo_rios(m, tmax=30000):
    """Quita las masas grandes de agua (lagos, embalses: son planas y no informan del desfase)."""
    lab, n = label(m); tam = np.bincount(lab.ravel())
    return np.isin(lab, [i for i in range(1, n + 1) if tam[i] < tmax])


def buscar_desfase(mask, x0, y1, cs_c, dem, x0d, y1d, cs_d, rango=300, paso=15, n=60000, seed=1):
    """Desfase (dE, dN) del DEM respecto a la hoja: el agua dibujada debe caer en altura relativa mínima (valles)."""
    rel = rel_dem(dem, cs_d)
    ys, xs = np.nonzero(mask); k = np.random.default_rng(seed).choice(len(xs), min(n, len(xs)), replace=False); xs, ys = xs[k], ys[k]
    E = x0 + (xs + .5) * cs_c; N = y1 - (ys + .5) * cs_c
    def f(dE, dN): return float(map_coordinates(rel, [(y1d - (N + dN)) / cs_d - .5, ((E + dE) - x0d) / cs_d - .5], order=1, mode="nearest").mean())
    res = sorted((f(a, b), a, b) for a in range(-rango, rango + 1, paso) for b in range(-rango, rango + 1, paso))
    _, a0, b0 = res[0]
    fin = sorted((f(a, b), a, b) for a in range(a0 - paso, a0 + paso + 1, 5) for b in range(b0 - paso, b0 + paso + 1, 5))
    return fin[0][1], fin[0][2], fin[0][0], f(0, 0)


def rellenar_nan(z):
    m = np.isnan(z)
    if m.any():
        i = distance_transform_edt(m, return_distances=False, return_indices=True); z = z[tuple(i)]
    return z


def atenuar_sombreado(rgb, alfa=0.7, cs=5.0, sig_bajo_m=60, sig_base_m=600):
    """Quita parte del sombreado / tinte de relieve impreso (variación de luminosidad de media escala) y conserva el trazo fino."""
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32); L = lab[..., 0]
    bajo = cv2.GaussianBlur(L, (0, 0), sig_bajo_m / cs); base = cv2.GaussianBlur(L, (0, 0), sig_base_m / cs)
    lab[..., 0] = np.clip(L - alfa * (bajo - base), 0, 255)
    return cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2RGB)


def dem_hoja(bbox, carpeta, dem="gem15", cs=15.0):
    """DEM sobre la rejilla UTM 19N (WGS84) de `bbox`=(x0, y0, x1, y1), a `cs` m. gem15 = Google (lee solo la ventana por GDAL; si falla, baja la celda de ~200 MB);
    cop30 = Copernicus GLO-30. Devuelve (array, x0, y1, nombre del modelo). nan = sin dato."""
    x0, y0, x1, y1 = bbox; w, h = int(round((x1 - x0) / cs)), int(round((y1 - y0) / cs)); tr = from_origin(x0, y1, cs, cs)
    lo0, la0, lo1, la1 = transform_bounds(f"EPSG:{UTM}", "EPSG:4326", *bbox); z = np.full((h, w), np.nan, np.float32)
    def pegar(src):
        tmp = np.full((h, w), np.nan, np.float32)
        reproject(rasterio.band(src, 1), tmp, dst_transform=tr, dst_crs=f"EPSG:{UTM}", resampling=Resampling.bilinear, dst_nodata=np.nan)
        mk = np.isnan(z) & ~np.isnan(tmp); z[mk] = tmp[mk]
    if dem == "gem15":
        try:
            for u in gem15.fuentes((lo0, la0, lo1, la1)):
                try:
                    with rasterio.open("/vsicurl/" + u) as s: pegar(s)
                except Exception:
                    with rasterio.open(gem15.descargar(u, os.path.join(carpeta, "gem15"))) as s: pegar(s)
            if np.isnan(z).mean() < 0.5: return z, x0, y1, "GEM-15 (Google, 15 m)"
        except Exception as e:
            print("  (GEM-15 no disponible:", repr(e)[:100], "); uso Copernicus GLO-30)")
    import httpx
    os.makedirs(os.path.join(carpeta, "copernicus"), exist_ok=True); z[:] = np.nan
    for lat in range(math.floor(la0), math.floor(la1) + 1):
        for lon in range(math.floor(lo0), math.floor(lo1) + 1):
            n = f"Copernicus_DSM_COG_10_{'N' if lat >= 0 else 'S'}{abs(lat):02d}_00_{'E' if lon >= 0 else 'W'}{abs(lon):03d}_00_DEM"; f = os.path.join(carpeta, "copernicus", n + ".tif")
            if not os.path.exists(f):
                r = httpx.get(f"https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif", timeout=300, follow_redirects=True)
                if r.status_code != 200: continue
                open(f, "wb").write(r.content)
            with rasterio.open(f) as s: pegar(s)
    return z, x0, y1, "Copernicus GLO-30 (30 m)"


# ------------------------------------------------------------------ capas opcionales sobre la textura
def _fuente(tam, negrita=False):
    for c in (os.path.join(AQUI, "fuentes", "FiraSans-Bold.ttf" if negrita else "FiraSans-Regular.ttf"), "DejaVuSans-Bold.ttf" if negrita else "DejaVuSans.ttf"):
        try: return ImageFont.truetype(c, int(tam))
        except Exception: pass
    return ImageFont.load_default()


def _rotulo(d, xy, txt, tam, color, halo=(246, 240, 226), negrita=False, cursiva_azul=False):
    f = _fuente(tam, negrita); d.text(xy, txt, font=f, fill=color, anchor="mm", stroke_width=max(2, int(tam / 7)), stroke_fill=halo)


def dibujar_capas(rgb, x0, y1, cs, carpeta_datos, codigo, pueblos=0, picos=0, montanas=0, rios=False, tam=None):
    """Dibuja sobre la textura (RGB, rejilla UTM x0,y1,cs) pueblos, picos (con altura), montañas y ríos. Devuelve (rgb, lista de fuentes usadas)."""
    from shapely.geometry import box
    tam = dict(pueblos=1.0, picos=1.0, montanas=1.0) | (tam or {})
    H, W = rgb.shape[:2]; geom = box(x0, y1 - H * cs, x0 + W * cs, y1); usadas = []
    im = Image.fromarray(rgb); d = ImageDraw.Draw(im)
    px = lambda x, y: ((x - x0) / cs, (y1 - y) / cs)
    base = 260.0 / cs                                       # un rótulo estándar mide ~260 m de alto sobre el terreno
    if rios:
        ln = capas_geo.rios(geom, carpeta_datos, codigo.replace(" ", ""))
        if ln:
            usadas.append("OpenStreetMap")
            for a in ln: d.line([px(x, y) for x, y in a], fill=(60, 120, 190), width=max(2, int(base / 9)))
    if montanas:
        cs_ = capas_geo.montanas(geom, carpeta_datos, int(montanas))
        if cs_: usadas.append("GeoNames")
        for nom, x, y in cs_: _rotulo(d, px(x, y), nom.upper(), base * 1.5 * tam["montanas"], (96, 70, 40), negrita=True)
    if pueblos:
        ps = capas_geo.pueblos(geom, carpeta_datos, int(pueblos))
        if ps: usadas.append("GeoNames")
        for nom, _, x, y in ps:
            p = px(x, y); r = base * .22; d.rectangle([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=(150, 40, 30), outline=(250, 245, 235))
            _rotulo(d, (p[0], p[1] - base * 1.05 * tam["pueblos"]), nom, base * 1.15 * tam["pueblos"], (120, 30, 25), negrita=True)
    if picos:
        ks = capas_geo.cimas(geom, carpeta_datos, int(picos))
        if ks: usadas.append("GeoNames")
        for nom, alt, x, y in ks:
            p = px(x, y); r = base * .32; d.polygon([(p[0], p[1] - r), (p[0] - r, p[1] + r * .7), (p[0] + r, p[1] + r * .7)], fill=(70, 50, 30), outline=(250, 245, 235))
            _rotulo(d, (p[0], p[1] + base * .95 * tam["picos"]), f"{nom}" + (f" {alt} m" if alt else ""), base * 1.0 * tam["picos"], (70, 50, 30))
    return np.array(im), sorted(set(usadas))


# ------------------------------------------------------------------ preparación (georreferencia + DEM + malla)
def preparar(hoja, trabajo="trabajo_vintage", datos="datos_vintage", res_textura=5.0, cs_malla=15.0, dem="gem15", alinear=True, atenuar=0.7,
             pueblos=0, picos=0, montanas=0, rios=False, tam_rotulos=None, progreso=None):
    P = progreso or (lambda f, t="": None); h = _hoja(hoja); slug = _slug(h)
    carp = os.path.abspath(os.path.join(trabajo, slug)); os.makedirs(carp, exist_ok=True); os.makedirs(datos, exist_ok=True)
    pdf = os.path.join(datos, os.path.basename(h["url"]))
    if not os.path.exists(pdf):
        import httpx
        P(0.02, f'Bajando la hoja {h["nombre"]} ({h["mb"]} MB)…')
        r = httpx.get(h["url"], timeout=300, follow_redirects=True, headers={"User-Agent": cat.UA}); r.raise_for_status(); open(pdf, "wb").write(r.content)
    P(0.08, "Georreferenciando la hoja…")
    tif = os.path.join(carp, "hoja.tif"); dat = geo.datum_hoja(pdf)
    bbox = geo.georef(pdf, tif, dpi=300 if res_textura <= 5 else 150, res=res_textura)
    with rasterio.open(tif) as s: a = s.read(); t = s.transform
    rgb = np.ascontiguousarray(np.moveaxis(a[:3], 0, 2)); valido = a[3] > 0; x0, y1 = t.c, t.f; cs = res_textura
    P(0.20, "Leyendo el relieve (DEM)…")
    z, x0d, y1d, nom_dem = dem_hoja(bbox, datos, dem, cs=cs_malla); z = rellenar_nan(z)
    dE = dN = 0
    if alinear:
        m = solo_rios(mascara_agua_azul(rgb, tmin=150))
        if m.sum() > 2000:
            dE, dN, fmin, f0 = buscar_desfase(m, x0, y1, cs, z, x0d, y1d, cs_malla)
            if f0 - fmin < 1.5: dE = dN = 0                       # ganancia dentro del ruido: la hoja ya encaja
            print(f"alineación con el agua impresa: desfase ({dE}, {dN}) m; altura relativa bajo el agua {fmin:.1f} (sin desfase {f0:.1f})")
        else: print("alineación: poca agua impresa en la hoja; sin desfase")
    P(0.30, "Preparando textura y malla…")
    usadas = []
    if pueblos or picos or montanas or rios:
        rgb, usadas = dibujar_capas(rgb, x0, y1, cs, datos, h["hoja"], pueblos, picos, montanas, rios, tam_rotulos)
    if atenuar > 0:
        n_capa = rgb.copy(); rgb = atenuar_sombreado(rgb, atenuar, cs=cs)
    H, W = rgb.shape[:2]; Wext, Hext = W * cs, H * cs
    w, hh = int(round(Wext / cs_malla)) + 1, int(round(Hext / cs_malla)) + 1; csx, csy = Wext / (w - 1), Hext / (hh - 1)
    EE, NN = np.meshgrid(x0 + np.arange(w) * csx, y1 - np.arange(hh) * csy)
    zz = map_coordinates(gaussian_filter(z, 0.6), [(y1d - (NN + dN)) / cs_malla - .5, ((EE + dE) - x0d) / cs_malla - .5], order=1, mode="nearest").astype(np.float32)
    cv2.imwrite(os.path.join(carp, "color.png"), cv2.cvtColor(np.dstack([rgb, (valido * 255).astype(np.uint8)]), cv2.COLOR_RGBA2BGRA))
    np.save(os.path.join(carp, "height.npy"), zz); json.dump({"w": w, "h": hh, "cs": csx}, open(os.path.join(carp, "meta.json"), "w"))
    p99 = float(np.percentile(zz, 99) - np.percentile(zz, 1))
    return dict(hoja=h, carpeta=carp, w=w, h=hh, cs=csx, zmin=float(zz.min()), zmax=float(zz.max()), relieve=p99, datum=dat, desfase=(dE, dN), dem=nom_dem, fuentes_capas=usadas)


# ------------------------------------------------------------------ Blender
def instalar_blender(destino="blender_portable"):
    """Descarga Blender 4.2 LTS portable (Linux) y devuelve la ruta al ejecutable. Útil en Google Colab."""
    exe = os.path.join(destino, "blender-4.2.3-linux-x64", "blender")
    if os.path.exists(exe): return os.path.abspath(exe)
    os.makedirs(destino, exist_ok=True); tar = os.path.join(destino, "b.tar.xz")
    subprocess.run(["curl", "-sL", "-o", tar, BLENDER_URL], check=True)
    with tarfile.open(tar) as t: t.extractall(destino)
    os.remove(tar); return os.path.abspath(exe)


def _comando_blender(params, blender):
    script = os.path.join(AQUI, "render_bl.py"); blender = blender or os.environ.get("BLENDER") or shutil.which("blender")
    if blender: return [blender, "-b", "--python", script, "--", params]
    try:
        import bpy  # noqa: F401
        return [sys.executable, script, params]
    except ImportError:
        raise SystemExit("No encuentro Blender. En Colab:  blender = vintage.instalar_blender()  y  generar_hoja(..., blender=blender).")


def _correr(cmd, P):
    pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT); rx = re.compile(r"Sample (\d+)/(\d+)"); buf = b""; cola = ""; ult = 0.0
    while True:
        tr = pr.stdout.read1(4096) if hasattr(pr.stdout, "read1") else pr.stdout.read(4096)
        if not tr: break
        buf += tr; partes = re.split(rb"[\r\n]", buf); buf = partes.pop()
        for ln in partes:
            t = ln.decode("utf-8", "replace"); cola = (cola + t + "\n")[-3000:]; m = rx.search(t)
            if m and (time.time() - ult > 0.4 or int(m.group(1)) >= int(m.group(2))):
                a, b = int(m.group(1)), max(int(m.group(2)), 1); ult = time.time(); P(0.45 + 0.45 * a / b, f"Render Cycles: muestra {a}/{b}")
    pr.wait(); return pr.returncode, cola


# ------------------------------------------------------------------ título y créditos
def armar_pie(c, extra=None):
    p = []
    if c.get("elaboracion"): p.append("Elaboración: " + c["elaboracion"] + (f" | Inspirado en {c['inspirado']}" if c.get("inspirado") else ""))
    elif c.get("inspirado"): p.append("Inspirado en " + c["inspirado"])
    for k, pre in (("mapa", "Mapa: "), ("dem", "Relieve: "), ("render", "Render: ")):
        if c.get(k): p.append(pre + c[k])
    if extra: p.append("Capas: " + ", ".join(extra))
    if c.get("nota"): p.append(c["nota"])
    return " · ".join(p)


def _componer(png, salida, h, fondo, titulo, subtitulo, pie, ancho_max=None):
    im = Image.open(png).convert("RGBA"); w, hh = im.size; bg = np.array(FONDOS.get(fondo, fondo) if isinstance(fondo, str) else fondo, float)
    oscuro = bg.mean() < 110; tinta = (236, 230, 218) if oscuro else (52, 44, 36)
    top, bot = int(hh * 0.13), int(hh * 0.075); Hc = hh + top + bot
    yy, xx = np.mgrid[0:Hc, 0:w]; d = np.hypot((xx - w / 2) / (w / 2), (yy - Hc / 2) / (Hc / 2)); f = np.clip(1.06 - 0.20 * d ** 2, 0.78, 1.06)[..., None]
    canvas = Image.fromarray((bg[None, None, :] * f).clip(0, 255).astype(np.uint8)).convert("RGBA")
    canvas.alpha_composite(im, (0, top)); dr = ImageDraw.Draw(canvas)
    dr.text((w * 0.035, top * 0.42), titulo, font=_fuente(top * 0.40, True), fill=tinta, anchor="lm")
    if subtitulo: dr.text((w * 0.036, top * 0.80), subtitulo, font=_fuente(top * 0.17), fill=tinta, anchor="lm")
    tam = bot * 0.26
    while pie and _fuente(tam).getlength(pie) > w * 0.94 and tam > 8: tam -= 1
    if pie: dr.text((w / 2, Hc - bot * 0.5), pie, font=_fuente(tam), fill=tinta, anchor="mm")
    canvas.convert("RGB").save(salida, quality=93)


# ------------------------------------------------------------------ función principal
def generar_hoja(hoja, salida=None, calidad="borrador (1400 px, 12 muestras)", inclinacion=50, azimut=300, elevacion=40, exageracion=None, atenuar=0.7, dem="gem15",
                 alinear=True, fondo="papel", titulo=None, subtitulo=None, creditos=None, pueblos=0, picos=0, montanas=0, rios=False, tam_rotulos=None, gpu=False,
                 blender=None, trabajo="trabajo_vintage", datos="datos_vintage", progreso=None):
    """Genera el mapa 3D de UNA hoja y devuelve la ruta del JPG. `hoja` = nombre ('Bonao') o código ('6172 IV'). exageracion=None -> automática según el relieve.
    inclinacion: 0 = vista cenital, 50 = oblicua (por defecto), 65 = baja. atenuar: 0–1, cuánto se aplana el sombreado impreso. dem: 'gem15' o 'cop30'."""
    P = progreso or (lambda f, t="": None); ancho, muestras, res = CALIDAD[calidad] if isinstance(calidad, str) else calidad
    info = preparar(hoja, trabajo, datos, res_textura=res, dem=dem, alinear=alinear, atenuar=atenuar, pueblos=pueblos, picos=picos, montanas=montanas, rios=rios,
                    tam_rotulos=tam_rotulos, progreso=P)
    h = info["hoja"]; ex = exageracion if exageracion else float(np.clip(2.6 * (1000 / max(info["relieve"], 100)) ** 0.5, 1.5, 6.0))
    Wm, Hm = (info["w"] - 1) * info["cs"], (info["h"] - 1) * info["cs"]; T = math.radians(inclinacion); rel = (info["zmax"] - info["zmin"]) * ex
    fh = (Hm * math.cos(T) + rel * math.sin(T)) * 1.05 / Hm + 0.05 * Wm / Hm; uc = rel * math.sin(T) / 2
    out = os.path.join(info["carpeta"], "render.png")
    par = dict(carpeta=info["carpeta"], salida=out, ancho=ancho, muestras=muestras, paso=1, azimut=azimut, elevacion=elevacion, exageracion=ex, sol=3.2, ambiente=0.55, gpu=gpu,
               zmin=info["zmin"], sol_angulo=8, marco=[1.05, fh, 0.0], sombra_suelo=True, inclinacion=inclinacion, centro_u=uc)
    pj = os.path.join(info["carpeta"], "params.json"); json.dump(par, open(pj, "w"))
    print(f'{etiqueta(h)}: relieve útil {info["relieve"]:.0f} m -> exageración ×{ex:.1f}; datum {info["datum"]}; DEM {info["dem"]}')
    P(0.40, "Blender: construyendo la malla…"); rc, cola = _correr(_comando_blender(pj, blender), P)
    if rc != 0 or not os.path.exists(out): raise RuntimeError("Blender falló:\n" + cola[-1500:])
    c = dict(CREDITOS_BASE); c.update(creditos or {}); c["dem"] = c["dem"] if dem == "gem15" and "GEM-15" in info["dem"] else info["dem"]
    sal = salida or os.path.join("salidas_vintage", _slug(h) + ".jpg"); os.makedirs(os.path.dirname(os.path.abspath(sal)), exist_ok=True)
    P(0.93, "Componiendo título y créditos…")
    _componer(out, sal, h, fondo, (titulo or h["nombre"]).upper(), subtitulo if subtitulo is not None else f'Hoja {h["hoja"]} · 1:50 000 · edición {h["anio"]}', armar_pie(c, info["fuentes_capas"]))
    P(1.0, "Listo"); return sal


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Hoja topográfica antigua en 3D")
    ap.add_argument("hoja", nargs="?", help="nombre o código de hoja, p. ej. Bonao o '6172 IV'"); ap.add_argument("--listar", action="store_true")
    ap.add_argument("--calidad", default="borrador (1400 px, 12 muestras)"); ap.add_argument("--inclinacion", type=float, default=50); ap.add_argument("--azimut", type=float, default=300)
    ap.add_argument("--elevacion", type=float, default=40); ap.add_argument("--exageracion", type=float); ap.add_argument("--atenuar", type=float, default=0.7)
    ap.add_argument("--dem", default="gem15", choices=["gem15", "cop30"]); ap.add_argument("--sin-alinear", action="store_true"); ap.add_argument("--fondo", default="papel")
    ap.add_argument("--pueblos", type=int, default=0); ap.add_argument("--picos", type=int, default=0); ap.add_argument("--montanas", type=int, default=0); ap.add_argument("--rios", action="store_true")
    ap.add_argument("--gpu", action="store_true"); ap.add_argument("--blender"); ap.add_argument("--salida")
    a = ap.parse_args()
    if a.listar or not a.hoja:
        for h in hojas(): print(etiqueta(h))
        sys.exit(0)
    cal = next((k for k in CALIDAD if k.startswith(a.calidad)), a.calidad)
    print(generar_hoja(a.hoja, a.salida, cal, a.inclinacion, a.azimut, a.elevacion, a.exageracion, a.atenuar, a.dem, not a.sin_alinear, a.fondo, pueblos=a.pueblos, picos=a.picos,
                       montanas=a.montanas, rios=a.rios, gpu=a.gpu, blender=a.blender))
