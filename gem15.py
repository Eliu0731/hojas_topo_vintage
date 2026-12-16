"""DTM de 15 m de Google (GEM-15, CC BY 4.0) leído directamente del bucket público, sin descargar todo el país.

Cada celda de 1°×1° es un COG (Cloud-Optimized GeoTIFF) en UTM local: `gs://climate-and-sustainability/gem-15/<grupo>/<celda>/dtm/zall/mosaic.tif`.
Con GDAL (/vsicurl/) solo se leen las ventanas que cubren la hoja. Si la lectura remota falla, se baja la celda (~220 MB) al disco de trabajo.
Alturas ortométricas EGM96; píxeles sin dato = NaN. Catálogo: https://storage.googleapis.com/climate-and-sustainability/gem-15/stac/catalog.json
"""
import os, math, json, urllib.request

BASE = "https://storage.googleapis.com/climate-and-sustainability/gem-15"
CREDITO = "GEM-15 DTM 15 m © Google (CC BY 4.0)"


def _s(v):
    return ("m" if v < 0 else "") + str(abs(int(v)))


def _g(v):
    return ("m" if v < 0 else "p") + str(abs(int(v)))


def celdas(bbox):
    """Celdas de 1° que cubren bbox=(lon0, lat0, lon1, lat1) -> [(grupo, celda)], p. ej. ('p10_m80', 'wm72s18')."""
    lo0, la0, lo1, la1 = bbox; out = []
    for lo in range(math.floor(lo0), math.ceil(lo1 - 1e-9)):
        for la in range(math.floor(la0), math.ceil(la1 - 1e-9)):
            out.append((f"{_g(math.floor(la / 10) * 10)}_{_g(math.floor(lo / 10) * 10)}", f"w{_s(lo)}s{_s(la)}"))
    return out


def url_dtm(grupo, celda):
    """URL del COG del DTM de la celda; lee el item STAC y, si no responde, usa la ruta habitual."""
    try:
        with urllib.request.urlopen(f"{BASE}/stac/gem-15/{grupo}/{celda}/{celda}.json", timeout=60) as r:
            return json.load(r)["assets"]["dtm"]["href"]
    except Exception:
        return f"{BASE}/{grupo}/{celda}/dtm/zall/mosaic.tif"


def fuentes(bbox):
    """URLs de los DTM que cubren la hoja."""
    return [url_dtm(g, c) for g, c in celdas(bbox)]


def descargar(url, carpeta):
    """Baja un COG al disco (reanuda no; ~220 MB por celda). Devuelve la ruta local."""
    os.makedirs(carpeta, exist_ok=True); ruta = os.path.join(carpeta, url.split("/gem-15/")[1].replace("/", "_"))
    if os.path.exists(ruta) and os.path.getsize(ruta) > 1e6: return ruta
    print(f"  bajando {url.split('/gem-15/')[1]} …")
    tmp = ruta + ".part"
    with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as f:
        while True:
            b = r.read(8 << 20)
            if not b: break
            f.write(b)
    os.replace(tmp, ruta)
    return ruta
