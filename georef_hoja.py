"""Georreferencia una hoja GeoPDF (LGIDict) de la serie E733 -> GeoTIFF WGS84/UTM19N recortado al marco."""
import sys, re, numpy as np, pymupdf as fitz, cv2, rasterio
from rasterio.transform import from_origin
from pyproj import Transformer, CRS
from PIL import Image
Image.MAX_IMAGE_PIXELS = None

NAD27 = ("NAS", "NAN", "NAD27")   # cualquier otro código (WGE, WE, NAR, ...) se trata como WGS84; Bonao (ed. 2-NIMA) declara «WE» y se imprime «NAD 83 / WGS 84»


def _lgis(pdf):
    """Todos los LGIDict de la página -> lista de dict(datum, reg (n×4: x, y, E, N), nl (m×2 en puntos del PDF)). Las hojas con recuadros
    (insets) traen varios; el mapa principal es el de neatline más grande (ver `leer_lgi`)."""
    d = fitz.open(pdf); p = d[0]; o = d.xref_object(p.xref)
    nums = lambda t: [float(x) for x in re.findall(r"\(([-0-9.eE+]+)\)", t)]
    trozos = re.split(r"(?=/CTM\s*\[)", o[o.index("/LGIDict"):])[1:]
    out = []
    for t in trozos:
        if "/Registration" not in t or "/Neatline" not in t: continue
        m = re.search(r"/Datum\s*\((\w+)\)", t)
        ri = t.index("/Registration"); ni = t.index("/Neatline")
        reg_txt = t[ri:ni] if ri < ni else t[ri:]
        a = np.array(nums(reg_txt)); a = a[:len(a) // 4 * 4].reshape(-1, 4)
        nt = t[ni:]; nt = nt[nt.index("["):nt.index("]") + 1]
        nl = np.array(nums(nt)); nl = nl[:len(nl) // 2 * 2].reshape(-1, 2)
        if len(a) >= 3 and len(nl) >= 3: out.append(dict(datum=m.group(1) if m else "NAS", reg=a, nl=nl))
    if not out: raise RuntimeError("El PDF no trae LGIDict legible (¿no es un GeoPDF?)")
    return d, p, out


def _principal(pdf):
    d, p, L = _lgis(pdf)
    area = lambda n: 0.5 * abs(np.dot(n[:, 0], np.roll(n[:, 1], 1)) - np.dot(n[:, 1], np.roll(n[:, 0], 1)))
    return d, p, max(L, key=lambda l: area(l["nl"]))


def leer_lgi(pdf):
    d, p, l = _principal(pdf)
    return d, p, l["reg"], l["nl"]


def datum_hoja(pdf):
    """Datum declarado en el GeoPDF: 'NAS' (NAD27, ediciones 1980s), "NAR" (NAD83≈WGS84, p. ej. Polo 1989) o "WGE" (WGS84, ediciones ~1999)."""
    return _principal(pdf)[2]["datum"]


def georef(pdf, salida, dpi=300, res=5.0, datum=None):
    d, p, reg, nl = leer_lgi(pdf)
    s = dpi / 72.0; H = p.rect.height
    pix = p.get_pixmap(dpi=dpi, alpha=False)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    # ajuste afín px -> UTM (NAD27) por mínimos cuadrados con los 8 puntos de registro
    px = np.c_[reg[:, 0] * s, (H - reg[:, 1]) * s, np.ones(len(reg))]
    A, *_ = np.linalg.lstsq(px, reg[:, 2:4], rcond=None)           # [x,y,1] @ A = (E,N)
    res_m = np.hypot(*(px @ A - reg[:, 2:4]).T); print("residuo registro: máx %.1f m, medio %.1f m" % (res_m.max(), res_m.mean()))
    dat = datum or datum_hoja(pdf); print("datum de la hoja:", dat)
    wgs = CRS.from_epsg(32619)
    nad27 = CRS.from_proj4("+proj=utm +zone=19 +ellps=clrk66 +towgs84=-3,142,183 +units=m +no_defs") if dat in NAD27 else wgs
    T = Transformer.from_crs(wgs, nad27, always_xy=True)
    # marco (neatline) en UTM WGS84
    nlpx = np.c_[nl[:, 0] * s, (H - nl[:, 1]) * s, np.ones(len(nl))]; nlE = nlpx @ A
    Tinv = Transformer.from_crs(nad27, wgs, always_xy=True); wx, wy = Tinv.transform(nlE[:, 0], nlE[:, 1])
    x0, x1, y0, y1 = np.floor(min(wx) / res) * res, np.ceil(max(wx) / res) * res, np.floor(min(wy) / res) * res, np.ceil(max(wy) / res) * res
    w, h = int((x1 - x0) / res), int((y1 - y0) / res)
    gx, gy = np.meshgrid(x0 + (np.arange(w) + .5) * res, y1 - (np.arange(h) + .5) * res)
    ex, ny = T.transform(gx, gy)
    M = np.linalg.pinv(A[:2, :]).T                                  # (E,N) - t = [x,y] @ A[:2]  ->  [x,y] = (E,N - t) @ inv
    inv = np.linalg.inv(A[:2, :]); t = A[2, :]
    sx = (ex - t[0]) * inv[0, 0] + (ny - t[1]) * inv[1, 0]; sy = (ex - t[0]) * inv[0, 1] + (ny - t[1]) * inv[1, 1]
    out = cv2.remap(img, sx.astype(np.float32), sy.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    # máscara del marco
    mk = np.zeros((h, w), np.uint8); cv2.fillPoly(mk, [np.c_[(np.array(wx) - x0) / res, (y1 - np.array(wy)) / res].astype(np.int32)], 255)
    rgba = np.dstack([out, mk])
    with rasterio.open(salida, "w", driver="GTiff", width=w, height=h, count=4, dtype="uint8", crs=wgs, transform=from_origin(x0, y1, res, res), compress="deflate", photometric="RGB", alpha="YES") as dst:
        dst.write(np.moveaxis(rgba, 2, 0))
    print("ok", salida, w, h, "bbox UTM19 WGS84:", x0, y0, x1, y1)
    return (x0, y0, x1, y1)

if __name__ == "__main__":
    georef(sys.argv[1], sys.argv[2])
