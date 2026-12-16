"""Capas opcionales para el mapa de batimetría: pueblos, picos, montañas (cordilleras/sierras con nombre) y ríos. Cada función es
independiente y nunca interrumpe el mapa si falla (sin red, sin datos para esa provincia…): devuelve una lista vacía y el mapa sigue sin esa capa.

Pueblos/picos/montañas: GeoNames (DO.txt, se descarga una vez y se cachea en `carpeta_datos`).
Ríos: OpenStreetMap (Overpass), `waterway=river`, cacheados por provincia.
Todas las coordenadas van en EPSG:32619 (UTM 19N), como la rejilla del mapa.
"""
import io, os, csv, math, pickle, zipfile
import numpy as np
import httpx
from pyproj import Transformer

UTM = 32619
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]

# ------------------------------------------------------------------ GeoNames: pueblos, picos, montañas
def _geonames(carpeta_datos):
    f = os.path.join(carpeta_datos, "DO.txt")
    if not os.path.exists(f):
        try:
            z = zipfile.ZipFile(io.BytesIO(httpx.get("https://download.geonames.org/export/dump/DO.zip", timeout=120, follow_redirects=True).content))
            os.makedirs(carpeta_datos, exist_ok=True); open(f, "wb").write(z.read("DO.txt"))
        except Exception as e:
            print("  (GeoNames no disponible, sin pueblos/picos/montañas:", repr(e)[:90], ")"); return []
    return [r for r in csv.reader(open(f, encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE) if len(r) > 16]


def _a_utm(gn_rows):
    """(nombre, fcode, poblacion, elevacion_o_None, x, y) en EPSG:32619, para cada fila de GeoNames dada."""
    if not gn_rows: return []
    T = Transformer.from_crs(4326, UTM, always_xy=True)
    lon = [float(r[5]) for r in gn_rows]; lat = [float(r[4]) for r in gn_rows]
    xs, ys = T.transform(lon, lat); out = []
    for r, x, y in zip(gn_rows, xs, ys):
        elev = None
        for idx in (15, 16):
            try:
                v = int(r[idx])
                if v: elev = v; break
            except (ValueError, IndexError): pass
        out.append((r[1], r[7], int(r[14] or 0), elev, x, y))
    return out


def _min_sep(cands, geom, n, sep_m):
    """De `cands` (ordenados del mejor al peor), hasta n puntos dentro de `geom` separados al menos `sep_m` entre sí."""
    sel = []
    for c in cands:
        x, y = c[4], c[5]
        if not geom.contains(_punto(x, y)): continue
        if all(math.hypot(x - s[4], y - s[5]) > sep_m for s in sel): sel.append(c)
        if len(sel) >= n: break
    return sel


def _punto(x, y):
    from shapely.geometry import Point
    return Point(x, y)


def pueblos(geom, carpeta_datos, n=6):
    """Hasta n poblados (nombre, poblacion, x, y) dentro de geom, los de más población primero (GeoNames fcode 'P')."""
    try:
        gn = _a_utm([r for r in _geonames(carpeta_datos) if r[6] == "P"])
        gn.sort(key=lambda c: (not c[1].startswith("PPLA"), -c[2]))
        sep = 15000 if n <= 4 else 9000 if n <= 8 else 5000
        return [(c[0], c[2], c[4], c[5]) for c in _min_sep(gn, geom, n, sep)]
    except Exception as e:
        print("  (pueblos no disponibles:", repr(e)[:90], ")"); return []


def cimas(geom, carpeta_datos, n=4):
    """Hasta n picos (nombre, altitud_o_None, x, y) dentro de geom (GeoNames 'PK'/'MT'/'HLL'), los más altos primero."""
    try:
        gn = _a_utm([r for r in _geonames(carpeta_datos) if r[7] in ("PK", "MT", "HLL")])
        gn.sort(key=lambda c: -(c[3] or 0))
        return [(c[0], c[3], c[4], c[5]) for c in _min_sep(gn, geom, n, 6000)]
    except Exception as e:
        print("  (picos no disponibles:", repr(e)[:90], ")"); return []


def montanas(geom, carpeta_datos, n=3):
    """Hasta n cordilleras/sierras con nombre (nombre, x, y) dentro de geom (GeoNames 'MTS')."""
    try:
        gn = _a_utm([r for r in _geonames(carpeta_datos) if r[7] == "MTS"])
        gn.sort(key=lambda c: -c[2])                                                  # sin altitud propia: por "población" asociada (desempate estable)
        return [(c[0], c[4], c[5]) for c in _min_sep(gn, geom, n, 12000)]
    except Exception as e:
        print("  (montañas no disponibles:", repr(e)[:90], ")"); return []


def _recortar_lineas(lineas, geom):
    """Recorta cada línea (array Nx2) al polígono de la provincia; una línea puede partirse en varios tramos."""
    from shapely.geometry import LineString
    from shapely import get_parts
    out = []
    for ln in lineas:
        if len(ln) < 2: continue
        rec = LineString(ln).intersection(geom)
        partes = get_parts(rec) if rec.geom_type.startswith("Multi") or rec.geom_type == "GeometryCollection" else [rec]
        for p in partes:
            if p.geom_type == "LineString" and len(p.coords) >= 2: out.append(np.array(p.coords))
    return out


# ------------------------------------------------------------------ ríos (OpenStreetMap)
def rios(geom, carpeta_datos, etiqueta):
    """Líneas (array Nx2 en EPSG:32619) de los ríos (`waterway=river`) que cruzan geom. Se cachean por provincia."""
    cache = os.path.join(carpeta_datos, f"rios_{etiqueta}.pkl".replace(" ", "_"))
    try:
        if os.path.exists(cache): lineas = pickle.load(open(cache, "rb"))
        else:
            s, w, n, e = geom.bounds[1], geom.bounds[0], geom.bounds[3], geom.bounds[2]
            T = Transformer.from_crs(UTM, 4326, always_xy=True)
            (w, s), (e, n) = T.transform([w, e], [s, n])
            q = '[out:json][timeout:180];way["waterway"="river"](%.5f,%.5f,%.5f,%.5f);out geom;' % (s, w, n, e)
            d, ok = None, False
            for url in OVERPASS:
                try:
                    r = httpx.post(url, data={"data": q}, timeout=240, headers={"User-Agent": "mapa-geologia/1.0"}); r.raise_for_status(); d = r.json(); ok = True; break
                except Exception as ex:
                    print(f"    (Overpass {url.split('/')[2]}: {type(ex).__name__})")
            if not ok: raise RuntimeError("Overpass no respondió")
            Ti = Transformer.from_crs(4326, UTM, always_xy=True); lineas = []
            for el in d.get("elements", []):
                if el.get("type") != "way" or len(el.get("geometry", [])) < 2: continue
                lon = [p["lon"] for p in el["geometry"]]; lat = [p["lat"] for p in el["geometry"]]
                x, y = Ti.transform(lon, lat); lineas.append(np.column_stack([x, y]))
            os.makedirs(carpeta_datos, exist_ok=True); pickle.dump(lineas, open(cache, "wb"))
        return _recortar_lineas(lineas, geom)
    except Exception as e:
        print("  (ríos no disponibles:", repr(e)[:90], ")"); return []


def factor_tam(tam, clave):
    """Escala del rótulo de `clave` ("pueblos", "picos" o "montanas"). `tam`: None (1,0 = tamaño estándar), un número (para todos) o un dict por tipo."""
    if tam is None: return 1.0
    if isinstance(tam, (int, float)): return max(0.2, float(tam))
    return max(0.2, float(tam.get(clave, 1.0)))
