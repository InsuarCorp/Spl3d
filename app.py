import io
import json
import math

import cv2
import manifold3d as m3d
import numpy as np
import shapely
import trimesh
from flask import Flask, jsonify, render_template, request, Response
from shapely.affinity import scale as sh_scale, translate
from shapely.geometry import Polygon, MultiPolygon, LineString, box, Point
from shapely.geometry.polygon import orient
from shapely.ops import unary_union, nearest_points, polylabel

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 120 * 1024 * 1024
VERSION = "2.3"   # sube 0,1 en cada corrección (1.1, 1.2, 1.3 ...)

SHAPES = ["cuadrado", "circulo", "hexagono", "triangulo", "corazon", "estrella", "rect_redondeado"]
# repeticiones del dibujo alrededor de la lámpara cuando el usuario deja "auto"
AUTO_REPEATS = {"cuadrado": 4, "circulo": 3, "hexagono": 6, "triangulo": 3,
                "corazon": 2, "estrella": 5, "rect_redondeado": 2}
SHARP_DEG = 25.0  # esquinas más cerradas que esto no llevan dibujo cerca
OV = 0.6          # cuánto sobresale el cortador por fuera de la pared (mm)


# ================================================================ utilidades
def polys_of(geom):
    if geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    return [g for g in getattr(geom, "geoms", []) if isinstance(g, Polygon) and not g.is_empty]


def clean(geom):
    """Redondea a 1 micra (evita vértices casi duplicados) y repara."""
    if geom.is_empty:
        return geom
    return shapely.set_precision(geom, 0.001).buffer(0)


def to_man(mesh: trimesh.Trimesh) -> m3d.Manifold:
    m = mesh.copy()
    m.merge_vertices()
    return m3d.Manifold(m3d.Mesh(
        vert_properties=np.asarray(m.vertices, np.float32),
        tri_verts=np.asarray(m.faces, np.uint32)))


def from_man(man: m3d.Manifold) -> trimesh.Trimesh:
    o = man.to_mesh()
    mesh = trimesh.Trimesh(np.asarray(o.vert_properties)[:, :3].astype(np.float64),
                           np.asarray(o.tri_verts), process=True)
    mesh.merge_vertices()
    return mesh


def extrude(geom, height, z0=0.0):
    """Extruye una geometría shapely (Polygon/MultiPolygon) -> trimesh (puede ser vacío)."""
    meshes = []
    for pg in polys_of(clean(geom)):
        if pg.area < 0.01:
            continue
        m = trimesh.creation.extrude_polygon(pg, height)
        if z0:
            m.apply_translation([0, 0, z0])
        meshes.append(m)
    if not meshes:
        raise ValueError("No quedó geometría. Revisá detalle, marco o tamaño.")
    m = trimesh.util.concatenate(meshes)
    m.merge_vertices()
    return m


def decode_image(data):
    """bytes -> uint8 gris / BGR / BGRA. Respeta la rotación EXIF del celular; acepta GIF, TIFF, BMP, WebP..."""
    raw = None
    try:
        from PIL import Image, ImageOps
        Image.MAX_IMAGE_PIXELS = 250_000_000
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        if im.mode in ("I;16", "I;16L", "I;16B", "I", "F"):
            a = np.asarray(im, dtype=np.float32)
            raw = (a / max(float(a.max()), 1.0) * 255.0).astype(np.uint8)
        elif im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
            raw = cv2.cvtColor(np.asarray(im.convert("RGBA")), cv2.COLOR_RGBA2BGRA)
        elif im.mode == "L":
            raw = np.asarray(im)
        else:
            raw = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
    except Exception:
        raw = decode_image(data)
    if raw is None:
        raise ValueError("No pude leer la imagen (probá con JPG o PNG)")
    if raw.dtype == np.uint16:
        raw = (raw // 257).astype(np.uint8)
    return raw


# ================================================================ formas
def make_shape(name: str, size: float) -> Polygon:
    """Contorno exterior centrado en (0,0), cabe en un cuadrado de `size` mm."""
    r = size / 2
    if name == "cuadrado":
        return box(-r, -r, r, r)
    if name == "circulo":
        return Point(0, 0).buffer(r, 64)  # 256 lados
    if name == "hexagono":
        return Polygon([(r * math.cos(math.radians(60 * i)), r * math.sin(math.radians(60 * i))) for i in range(6)])
    if name == "triangulo":
        return Polygon([(r * math.cos(math.radians(90 + 120 * i)), r * math.sin(math.radians(90 + 120 * i))) for i in range(3)])
    if name == "estrella":
        pts = []
        for i in range(10):
            rad = r if i % 2 == 0 else r * 0.45
            a = math.radians(90 + 36 * i)
            pts.append((rad * math.cos(a), rad * math.sin(a)))
        return Polygon(pts)
    if name == "corazon":
        t = np.linspace(0, 2 * math.pi, 120, endpoint=False)
        x = 16 * np.sin(t) ** 3
        y = 13 * np.cos(t) - 5 * np.cos(2 * t) - 2 * np.cos(3 * t) - np.cos(4 * t)
        poly = Polygon(np.column_stack([x, y]))
        minx, miny, maxx, maxy = poly.bounds
        k = size / max(maxx - minx, maxy - miny)
        poly = sh_scale(poly, k, k, origin=(0, 0))
        # la fórmula del corazón termina en una punta de ~6°: imposible de imprimir y la
        # pared queda demasiado fina. Se redondea (apertura morfológica, conserva la hendidura).
        poly = poly.buffer(-3.0, quad_segs=8).buffer(3.0, quad_segs=8)
        minx, miny, maxx, maxy = poly.bounds
        return translate(poly, -(minx + maxx) / 2, -(miny + maxy) / 2)
    if name == "rect_redondeado":
        return box(-r, -r * 0.7, r, r * 0.7).buffer(-r * 0.15).buffer(r * 0.15, 8)
    raise ValueError("forma desconocida")


# ================================================================ imagen -> dibujo
def lineart_mask(data: bytes, detail: float, blur: int, max_px: int = 1000):
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError("No pude leer la imagen")
    h, w = img.shape
    scale = max_px / max(h, w)
    if scale < 1:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    img = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(img)

    # Difference of Gaussians: líneas más continuas que Canny
    k = max(1, blur) * 2 + 1
    g1 = cv2.GaussianBlur(img, (k, k), 0).astype(np.float32)
    g2 = cv2.GaussianBlur(img, (k * 3 | 1, k * 3 | 1), 0).astype(np.float32)
    thr = np.interp(detail, [0, 100], [8.0, 0.6])
    lines = ((g1 - g2) < -thr).astype(np.uint8) * 255

    lines = cv2.morphologyEx(lines, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(lines, 8)
    keep = np.zeros(n, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= 25
    return (keep[labels].astype(np.uint8)) * 255


def mask_to_geometry(mask: np.ndarray, size_mm: float, simplify_mm: float):
    """Máscara -> shapely en mm, centrada en (0,0), Y hacia arriba, lado mayor = size_mm."""
    h, w = mask.shape
    padded = cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    contours, hier = cv2.findContours(padded, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if hier is None:
        return Polygon()
    hier = hier[0]
    px = size_mm / max(h, w)

    def conv(c):
        return [((p[0][0] - 1 - w / 2) * px, -(p[0][1] - 1 - h / 2) * px) for p in c]

    out = []
    for i, c in enumerate(contours):
        if hier[i][3] != -1 or len(c) < 4:
            continue
        holes, child = [], hier[i][2]
        while child != -1:
            if len(contours[child]) >= 4:
                holes.append(conv(contours[child]))
            child = hier[child][0]
        pg = Polygon(conv(c), holes)
        if not pg.is_valid:
            pg = pg.buffer(0)
        if not pg.is_empty:
            out.append(pg)
    geom = unary_union(out) if out else Polygon()
    if simplify_mm > 0 and not geom.is_empty:
        geom = geom.simplify(simplify_mm).buffer(0)
    return geom


def fill_small_islands(geom, min_area):
    """Las islas de material más chicas que min_area (mm²) se rellenan de dibujo."""
    out = []
    for pg in polys_of(geom):
        holes = [r for r in pg.interiors if Polygon(r).area >= min_area]
        out.append(Polygon(pg.exterior, holes))
    return unary_union(out) if out else Polygon()


def add_bridges(geom, width):
    """Plantilla (stencil): une cada isla de material (el centro de una "O") con el material
    exterior mediante un puente, para que nada quede flotando."""
    cuts = []
    for pg in polys_of(geom):
        ext = LineString(pg.exterior.coords)
        for ring in pg.interiors:
            p1, p2 = nearest_points(LineString(ring.coords), ext)
            v = np.array([p2.x - p1.x, p2.y - p1.y])
            n = float(np.hypot(*v))
            if n < 1e-9:
                continue
            u = v / n
            e = 0.4
            a = (p1.x - u[0] * e, p1.y - u[1] * e)
            b = (p2.x + u[0] * e, p2.y + u[1] * e)
            cuts.append(LineString([a, b]).buffer(width / 2, cap_style=2))
    if not cuts:
        return geom
    return geom.difference(unary_union(cuts))


def prepare_art(art, line_mm, bridge_mm=1.0):
    """Limpia el dibujo para imprimirlo: sin motas, ancho mínimo de línea, islas puenteadas."""
    if art.is_empty:
        raise ValueError("No se detectaron líneas. Subí el nivel de detalle o probá otra imagen.")
    art = unary_union([pg for pg in polys_of(art) if pg.area >= 0.3])
    if art.is_empty:
        raise ValueError("No se detectaron líneas. Subí el nivel de detalle o probá otra imagen.")
    if line_mm > 0:
        art = art.buffer(line_mm / 2, quad_segs=3).simplify(0.03)
    art = fill_small_islands(art, 1.5)
    art = add_bridges(art, bridge_mm)
    return clean(art)


# ================================================================ litofanía
#
# Una litofanía es una placa de espesor variable: con luz detrás, el plástico blanco deja pasar
# menos luz cuanto más grueso es. Zonas oscuras de la foto = gruesas, zonas claras = finas.
#       espesor = t_min + (1 - brillo) * (t_max - t_min)

def litho_brightness(data, p, w_mm, h_mm, nx, ny, ret_bg=False):
    """Foto -> matriz de brillo 0..1 de ny x nx muestras que cubren w_mm x h_mm (fila 0 = arriba)."""
    raw = decode_image(data)
    if raw is None:
        raise ValueError("No pude leer la imagen")
    if raw.dtype == np.uint16:
        raw = (raw // 257).astype(np.uint8)
    alpha = None
    if raw.ndim == 2:
        gray = raw.astype(np.float32)
    else:
        if raw.shape[2] == 4:
            alpha = raw[..., 3].astype(np.float32) / 255.0
        ch = p.get("lt_chan", "lum")   # tinte: se usa un solo canal de color en vez de la luminosidad
        if ch in ("rojo", "verde", "azul"):
            gray = raw[..., {"rojo": 2, "verde": 1, "azul": 0}[ch]].astype(np.float32)
        else:
            gray = cv2.cvtColor(np.ascontiguousarray(raw[..., :3]), cv2.COLOR_BGR2GRAY).astype(np.float32)
    if alpha is not None:
        gray = gray * alpha + 255.0 * (1 - alpha)  # lo transparente cuenta como blanco

    # canal 0 = brillo, canal 1 = fondo (255 = fondo de la foto: transparente o color liso del borde)
    bgm = np.zeros(gray.shape, np.uint8)
    if alpha is not None and (alpha < 0.5).mean() > 0.01:
        bgm[alpha < 0.5] = 255
    else:
        g8 = np.clip(gray, 0, 255).astype(np.uint8)
        edge = np.concatenate([g8[0], g8[-1], g8[:, 0], g8[:, -1]])
        med = float(np.median(edge))
        near = (np.abs(g8.astype(np.float32) - med) <= 16).astype(np.uint8)
        n, lab = cv2.connectedComponents(near, connectivity=4)
        border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
        if border:
            bgm[np.isin(lab, list(border))] = 255
    # canales: 0 = brillo, 1 = fondo de la foto (255), 2 = fuera de la foto (255)
    img = np.dstack([gray, bgm.astype(np.float32), np.zeros_like(gray)]).astype(np.float32)

    rot = int(p.get("lt_rot", 0)) % 360
    if rot:
        if rot % 90 == 0:
            img = np.rot90(img, k=-(rot // 90))
        else:
            hh, ww = img.shape[:2]
            c, s_ = abs(math.cos(math.radians(rot))), abs(math.sin(math.radians(rot)))
            nw, nh = int(round(ww * c + hh * s_)), int(round(hh * c + ww * s_))
            M = cv2.getRotationMatrix2D((ww / 2, hh / 2), -rot, 1.0)
            M[0, 2] += nw / 2 - ww / 2
            M[1, 2] += nh / 2 - hh / 2
            img = cv2.warpAffine(np.ascontiguousarray(img), M, (nw, nh), flags=cv2.INTER_LINEAR,
                                 borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
        img = np.ascontiguousarray(img)

    # Ventana (rectángulo) de la foto ORIGINAL que se ve en el cuerpo: según el ajuste, el zoom y el desplazamiento.
    # Lo que la ventana toca fuera de la foto se rellena con el borde elegido, así se puede mover sin perder nada.
    h, w = img.shape[:2]
    ar = w_mm / h_mm
    fit = p["lt_fit"]
    if fit == "estirar":
        rw, rh = float(w), float(h)
    elif (fit == "cubrir") == (w / h > ar):
        rh, rw = float(h), h * ar
    else:
        rw, rh = float(w), w / ar
    z = p["lt_zoom"] / 100.0
    rw, rh = rw / z, rh / z
    dx = p.get("lt_dx", 0) * (-1 if p["lt_mirror"] else 1)
    cx = w / 2 - dx / 100.0 * rw
    cy = h / 2 - p.get("lt_dy", 0) / 100.0 * rh
    x0, y0 = cx - rw / 2, cy - rh / 2
    f = min(1.0, 2.0 * nx / rw, 2.0 * ny / rh)   # reduce antes (promedio de áreas) para no perder detalle al achicar
    if f < 1.0:
        img = cv2.resize(img, (max(2, int(round(w * f))), max(2, int(round(h * f)))), interpolation=cv2.INTER_AREA)
        fx, fy = img.shape[1] / w, img.shape[0] / h
    else:
        fx = fy = 1.0
    sx, sy = nx / (rw * fx), ny / (rh * fy)
    M = np.array([[sx, 0, -x0 * fx * sx], [0, sy, -y0 * fy * sy]], np.float64)
    pad_g = 255.0 if (fit == "entera" and z <= 1.0 and not (p.get("lt_dx") or p.get("lt_dy"))) else 0.0
    out = cv2.warpAffine(np.ascontiguousarray(img), M, (nx, ny), flags=cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=(255.0, 255.0, 255.0))
    g, bg, outside = out[..., 0], out[..., 1] > 200, out[..., 2] > 127
    if fit == "entera" and pad_g:        # foto entera sin mover: el sobrante es claro, como antes
        outside = np.zeros_like(outside)
    if p.get("lt_bg") == "opaco" and bg.any():   # el fondo de la foto se vuelve pared gruesa: solo se ve la figura
        bg = cv2.erode(bg.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    if p["lt_blur"] > 0:
        k = 2 * p["lt_blur"] + 1
        g = cv2.GaussianBlur(g, (k, k), 0)
    inside = g[~outside] if outside.any() and (~outside).any() else g
    if p["lt_auto"]:  # estira el contraste: usa todo el rango de espesores
        lo, hi = np.percentile(inside, [1, 99])
        v = np.clip((g - lo) / max(hi - lo, 1.0), 0, 1)
    else:
        v = g / 255.0
    v = np.clip((v - 0.5) * (1 + p["lt_contrast"] / 100.0) + 0.5 + p["lt_bright"] / 100.0, 0, 1)
    if p["lt_inv"]:
        v = 1.0 - v
    v = v ** p["lt_gamma"]
    if p.get("lt_bg") == "opaco" and bg.any():
        v = np.where(bg, 0.0, v)
    if outside.any():   # fuera de la foto: borde oscuro (grueso) o claro (fino)
        v = np.where(outside, 1.0 if p["lt_pad"] == "claro" else 0.0, v)
    bgf = bg | outside
    if p["lt_mirror"]:
        v = v[:, ::-1]
        bgf = bgf[:, ::-1]
    if ret_bg:
        return np.ascontiguousarray(v, dtype=np.float64), np.ascontiguousarray(bgf)
    return np.ascontiguousarray(v, dtype=np.float64)


def relief_depth(v, bg, p):
    """Brillo (0..1) -> profundidad (0..1, 1 = más alto): volúmenes suaves + detalle fino, con el fondo plano si se pide."""
    m = min(v.shape)
    vol, det = p.get("rl_vol", 40) / 100.0, p.get("rl_det", 40) / 100.0
    v32 = v.astype(np.float32)
    low = cv2.GaussianBlur(v32, (0, 0), max(1.5, 0.07 * m))
    d = (1 - vol) * v32 + vol * low
    d = d + det * 1.2 * (v32 - cv2.GaussianBlur(v32, (0, 0), max(1.0, 0.015 * m)))
    fig = ~bg if (p.get("lt_bg") == "opaco" and bg.any() and (~bg).any()) else None
    ref = d[fig] if fig is not None else d
    lo, hi = np.percentile(ref, [1, 99])
    dn = np.clip((d - lo) / max(hi - lo, 1e-6), 0, 1)
    if fig is not None:   # figura despegada de un fondo plano
        dn = np.where(fig, 0.2 + 0.8 * dn, 0.0)
    return dn.astype(np.float64)


def litho_v(data, p, w_mm, h_mm, nx, ny):
    """Matriz 'v' (0..1) que define el espesor: t = min + (1-v)(max-min).
    Litofanía: v = brillo. Bajorrelieve: v = 1 - profundidad (lo más alto es lo más grueso)."""
    if p.get("lt_mode") != "relieve":
        return litho_brightness(data, p, w_mm, h_mm, nx, ny)
    v, bg = litho_brightness(data, p, w_mm, h_mm, nx, ny, ret_bg=True)
    ext = p.get("_depth")
    if ext:   # mapa de profundidad propio (blanco = más cerca)
        v = litho_brightness(ext, dict(p, lt_bg="foto", lt_chan="lum"), w_mm, h_mm, nx, ny)
        bg = np.zeros(v.shape, bool)
        p = dict(p, lt_bg="foto")
    return 1.0 - relief_depth(v, bg, p)


def shade_relief(t, p, pitch=None):
    """Vista previa del bajorrelieve: luz rasante desde arriba a la izquierda."""
    pitch = pitch or max(0.3, p["lt_res"])
    gy, gx = np.gradient(t.astype(np.float32), pitch)
    n = np.dstack([-gx, -gy, np.ones_like(gx)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    L = np.array([-0.55, -0.55, 0.65], np.float32); L /= np.linalg.norm(L)
    sh = np.clip(n @ L, 0, 1) * 0.8 + 0.2
    return sh


def litho_inscribed(data, p, inner, bbox, nx, ny):
    """Foto entera (sin recortar): el rectángulo más grande con su proporción que entra en la forma; resto claro."""
    x0, y0, x1, y1 = bbox
    a = photo_aspect(data)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    grown = inner.buffer(0.02)

    def fits(w):
        h = w / a
        return grown.contains(box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))

    hi = min(x1 - x0, (y1 - y0) * a)
    if fits(hi):
        w = hi
    else:
        lo = 0.0
        for _ in range(30):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if fits(mid) else (lo, mid)
        w = lo
    h = w / a
    dx, dy = (x1 - x0) / (nx - 1), (y1 - y0) / (ny - 1)
    rx, ry = max(4, int(round(w / dx)) + 1), max(4, int(round(h / dy)) + 1)
    vr = litho_v(data, p, w, h, rx, ry)
    v = np.ones((ny, nx))
    ix, iy = int(round((cx - w / 2 - x0) / dx)), int(round((y1 - (cy + h / 2)) / dy))
    ix, iy = max(0, min(ix, nx - rx)), max(0, min(iy, ny - ry))
    v[iy:iy + ry, ix:ix + rx] = vr[:ny - iy, :nx - ix]
    return v


def litho_field(data, p, pitch):
    """Espesores (mm) de la zona de relieve y su caja (x0, y0, x1, y1). La foto llena esa caja."""
    shape = make_shape(p["shape"], p["size"])
    inner = shape.buffer(-p["frame"], join_style=2)
    if inner.is_empty or not isinstance(inner, Polygon):
        raise ValueError("El marco es demasiado grande para este tamaño.")
    x0, y0, x1, y1 = inner.bounds
    w, h = x1 - x0, y1 - y0
    nx, ny = int(round(w / pitch)) + 1, int(round(h / pitch)) + 1
    if nx * ny > 420_000:
        raise ValueError("Demasiados puntos: subí el paso (mm por píxel) o achicá el tamaño.")
    if p["lt_fit"] == "entera":
        v = litho_inscribed(data, p, inner, (x0, y0, x1, y1), nx, ny)
    else:
        v = litho_v(data, p, w, h, nx, ny)
    t = p["lt_min"] + (1.0 - v) * (p["lt_max"] - p["lt_min"])
    return t, (x0, y0, x1, y1), shape, inner


def heightfield_mesh(t, x0, y0, x1, y1):
    """Sólido cerrado: base plana en z=0 y cara superior con el espesor t (fila 0 = y1)."""
    ny, nx = t.shape
    X, Y = np.meshgrid(np.linspace(x0, x1, nx), np.linspace(y1, y0, ny))
    n = nx * ny
    idx = np.arange(n).reshape(ny, nx)
    # contorno de la rejilla, una vuelta completa sin repetir esquinas
    per = np.concatenate([idx[0, :], idx[1:, -1], idx[-1, -2::-1], idx[-2:0:-1, 0]])
    P = len(per)
    top_v = np.column_stack([X.ravel(), Y.ravel(), t.ravel()])
    bot_v = top_v[per].copy()
    bot_v[:, 2] = 0.0                                    # copia del contorno, apoyada en z=0
    center = np.array([[(x0 + x1) / 2, (y0 + y1) / 2, 0.0]])
    V = np.vstack([top_v, bot_v, center])
    q = np.arange(P)
    q1 = (q + 1) % P
    Tq, Tq1, Bq, Bq1 = per[q], per[q1], n + q, n + q1

    a, b, c, d = idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel(), idx[1:, 1:].ravel(), idx[1:, :-1].ravel()
    top = np.concatenate([np.stack([a, d, c], 1), np.stack([a, c, b], 1)])
    walls = np.concatenate([np.stack([Tq, Tq1, Bq1], 1), np.stack([Tq, Bq1, Bq], 1)])  # tira entre borde y su copia
    floor = np.stack([np.full(P, n + P), Bq, Bq1], 1)                                  # abanico desde el centro

    def nrm(F):
        return np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])

    def orient(F, ref):  # da vuelta los triángulos cuya normal no apunta hacia `ref` (una fila por triángulo)
        F = F.copy()
        flip = np.einsum("ij,ij->i", nrm(F), ref) < 0
        F[flip] = F[flip][:, ::-1]
        return F

    up = np.tile([0.0, 0.0, 1.0], (len(top), 1))
    down = np.tile([0.0, 0.0, -1.0], (len(floor), 1))
    cen = V[walls].mean(1)
    outward = np.column_stack([cen[:, 0] - center[0, 0], cen[:, 1] - center[0, 1], np.zeros(len(walls))])
    faces = np.vstack([orient(top, up), orient(floor, down), orient(walls, outward)])
    return trimesh.Trimesh(V, faces, process=False)


def build_plano(data, p):
    stand = p["lt_stand"]
    inside = stand and p["lt_side"] == "adentro"
    q = dict(p, lt_mirror=(p["lt_mirror"] != inside))  # relieve adentro: se mira desde el lado liso, se invierte
    t, (x0, y0, x1, y1), shape, inner = litho_field(data, q, p["lt_res"])
    # rejilla extendida una celda con el espesor del borde: evita huecos al recortar a la forma
    te = np.pad(t, 1, mode="edge")
    dx, dy = (x1 - x0) / (t.shape[1] - 1), (y1 - y0) / (t.shape[0] - 1)
    hf = to_man(heightfield_mesh(te, x0 - dx, y0 - dy, x1 + dx, y1 + dy))
    tmax = float(p["lt_max"])
    clip = to_man(extrude(inner.buffer(0.05, join_style=2), tmax + 2.0, z0=-1.0))
    relief = hf ^ clip  # intersección: la placa recortada a la forma
    ring = shape.difference(inner)
    if p["lt_hang"]:
        ear, hole = ear_geom(shape, p)
        ring = unary_union([ring, ear]).difference(hole)
    mesh = from_man(relief + to_man(extrude(ring, tmax))) if not ring.is_empty else from_man(relief)
    if stand:
        mesh = stand_plano(mesh, shape, p)
    info = dict(t_min=round(float(t.min()), 2), t_max=round(float(t.max()), 2), px=int(t.size))
    return mesh, None, info


def litho_preview_plano(data, p):
    """Simulación aproximada: la litofanía con una luz LED detrás, vista desde el lado con relieve."""
    shape = make_shape(p["shape"], p["size"])
    minx, miny, maxx, maxy = shape.bounds
    s = 640.0 / max(maxx - minx, maxy - miny)  # píxeles por mm
    t, (x0, y0, x1, y1), shape, inner = litho_field(data, p, 1.0 / s)
    k = math.log(1 / 0.06) / (p["lt_max"] - p["lt_min"])  # el más grueso deja pasar ~6 %
    light = np.exp(-k * (t - p["lt_min"]))
    if p.get("lt_mode") == "relieve":
        light = shade_relief(t, p, 1.0 / s)
    W, H = int(round((maxx - minx) * s)) + 1, int(round((maxy - miny) * s)) + 1

    def px(pts):
        return np.round(np.column_stack([(pts[:, 0] - minx) * s, (maxy - pts[:, 1]) * s])).astype(np.int32)

    warm = np.array([200, 232, 255], np.float32)  # BGR: luz cálida
    img = np.zeros((H, W, 3), np.uint8)
    img[:] = (28, 24, 22)
    shape_mask = np.zeros((H, W), np.uint8)
    cv2.fillPoly(shape_mask, [px(np.asarray(shape.exterior.coords))], 255)
    frame_col = (warm * np.exp(-k * (p["lt_max"] - p["lt_min"]))).astype(np.uint8)
    img[shape_mask > 0] = frame_col
    # zona de relieve
    ox, oy = int(round((x0 - minx) * s)), int(round((maxy - y1) * s))
    ph, pw = light.shape
    ph, pw = min(ph, H - oy), min(pw, W - ox)
    rel = (light[:ph, :pw, None] * warm[None, None, :]).clip(0, 255).astype(np.uint8)
    inner_mask = np.zeros((H, W), np.uint8)
    cv2.fillPoly(inner_mask, [px(np.asarray(inner.exterior.coords))], 255)
    region = np.zeros((H, W), bool)
    region[oy:oy + ph, ox:ox + pw] = True
    full = np.zeros_like(img)
    full[oy:oy + ph, ox:ox + pw] = rel
    sel = (inner_mask > 0) & region
    img[sel] = full[sel]
    ok, png = cv2.imencode(".png", img)
    return png.tobytes()


# ---------------------------------------------------------------- litofanía: soporte, colgar, curvas, cubo
LIT_SB = 4.0  # espesor de la base (mm) en cilindro / esfera / cubo


def union_all(parts):
    parts = [x for x in parts if x is not None]
    return parts[0] if len(parts) == 1 else m3d.Manifold.batch_boolean(parts, m3d.OpType.Add)


def photo_aspect(data):
    if isinstance(data, (list, tuple)):
        data = data[0]
    raw = decode_image(data)
    if raw is None:
        raise ValueError("No pude leer la imagen")
    return raw.shape[1] / raw.shape[0]


def ear_geom(shape, p):
    """Orejita con agujero para colgar, arriba de la placa. Devuelve (disco, agujero)."""
    minx, miny, maxx, maxy = shape.bounds
    h = maxy - miny
    line = LineString([(0, miny - 1), (0, maxy + 1)]).intersection(shape)
    ytop0 = line.bounds[3] if not line.is_empty else miny
    if ytop0 >= maxy - 0.08 * h:   # arriba del centro hay material: la orejita va en x = 0
        xh, yh = 0.0, ytop0
    else:                          # hendidura (corazón): usar el punto más alto
        cs = np.asarray(shape.exterior.coords)
        i = int(np.argmax(cs[:, 1]))
        xh, yh = float(cs[i, 0]), float(cs[i, 1])
    rh = p["lt_hole"] / 2
    re = rh + 2.5
    ov = min(2.0, 0.9 * p["frame"])
    c = (xh, yh + re - ov)
    return Point(c).buffer(re, quad_segs=24), Point(c).buffer(rh, quad_segs=24)


def led_post(x, y, z_top, base, led_d, cable=0.0):
    """Poste con una copa para el LED (copa abierta hacia arriba, borde a z_top). Con cable>0 el poste es hueco."""
    rc = led_d / 2 + 1.6
    zb = max(z_top - 10.0, base)
    if z_top - zb < 6:
        raise ValueError("El soporte de luz queda muy bajo: agrandá el tamaño.")

    def cyl(r, z0, z1):
        m = trimesh.creation.cylinder(radius=r, height=z1 - z0, sections=48)
        m.apply_translation([x, y, (z0 + z1) / 2])
        return to_man(m)

    parts = [cyl(rc, zb, z_top)]
    if zb > base + 0.1:
        parts.append(cyl(max(4.0, cable / 2 + 1.6), base - 0.5, zb + 0.5))
    post = union_all(parts)
    return post - cyl(led_d / 2 + 0.3, max(zb + 2.0, z_top - 8.0), z_top + 1.0)


def led_bore(x, y, z_top, base, led_d, cable, z_low=-3.0, groove=True):
    """Canal para el cable: agujero vertical desde abajo de la base hasta la copa + ranura de salida hacia +Y."""
    if cable <= 0:
        return None
    zb = max(z_top - 10.0, base)
    floor_z = max(zb + 2.0, z_top - 8.0)
    m = trimesh.creation.cylinder(radius=cable / 2, height=floor_z + 0.6 - z_low, sections=32)
    m.apply_translation([x, y, (floor_z + 0.6 + z_low) / 2])
    cut = to_man(m)
    if not groove:
        return cut
    w = cable + 1.0
    groove = to_man(extrude(box(x - w / 2, y, x + w / 2, y + 200.0), 1.8 - z_low, z0=z_low))
    return cut + groove


def cut_bore(man, bore):
    return man if bore is None else man - bore


def stand_plano(mesh, shape, p):
    """Para la placa plana: la para en vertical (lado liso al frente) y le suma base + poste de luz."""
    tmax = float(p["lt_max"])
    b = mesh.bounds
    sink = min(8.0, 0.25 * (shape.bounds[3] - shape.bounds[1]))
    hs = sink + 2.0
    V = mesh.vertices
    out = p["lt_side"] == "afuera"
    nv = np.column_stack([V[:, 0], -V[:, 2], V[:, 1] - b[0][1] + (hs - sink)]) if out else \
        np.column_stack([-V[:, 0], V[:, 2], V[:, 1] - b[0][1] + (hs - sink)])
    plate = trimesh.Trimesh(nv, mesh.faces, process=False)
    zc = (0.0 - b[0][1]) + (hs - sink)         # altura del centro de la forma
    rc = p["lt_led"] / 2 + 1.6
    ypost = p["lt_dist"] if out else tmax + p["lt_dist"]
    hw = (b[1][0] - b[0][0]) / 2 + 8
    slab = to_man(extrude(box(-hw, -(tmax + 8) if out else -8, hw, ypost + rc + 8), hs))
    zt = hs + p["lt_ledh"] if p["lt_ledh"] > 0 else zc - 3.0
    post = led_post(0.0, ypost, zt, hs, p["lt_led"], p["lt_cable"])
    body = union_all([to_man(plate), slab, post])
    return from_man(cut_bore(body, led_bore(0.0, ypost, zt, hs, p["lt_led"], p["lt_cable"])))


def thickness_map(data, p, W, H, pitch, sides=True):
    """Espesores de un rectángulo W x H mm: la foto adentro, marco de espesor máximo alrededor."""
    f = p["frame"]
    nx, ny = int(round(W / pitch)) + 1, int(round(H / pitch)) + 1
    fp = max(1, int(round(f / pitch)))
    fx = fp if sides else 0
    ix, iy = nx - 2 * fx, ny - 2 * fp
    if ix < 8 or iy < 8:
        raise ValueError("El marco es demasiado grande para este tamaño.")
    rep = max(1, int(p.get("lt_rep", 1)))
    Wi = W - (2 * f if sides else 0)
    if rep > 1:   # una foto por tramo alrededor (con varias fotos cada una es distinta; con una sola se repite)
        sx = max(8, (ix - 1) // rep) if not sides else max(8, ix // rep)
        ph = list(data) if isinstance(data, (list, tuple)) else [data]
        cache = {}
        cols = []
        for k in range(rep):
            j = k % len(ph)
            if j not in cache:
                cache[j] = litho_v(ph[j], p, Wi / rep, H - 2 * f, sx, iy)
            cols.append(cache[j])
        v = np.hstack(cols)
        if v.shape[1] < ix:
            extra = ix - v.shape[1]
            v = np.hstack([v, v[:, :extra] if not sides else np.repeat(v[:, -1:], extra, 1)])
    else:
        v = litho_v(data[0] if isinstance(data, (list, tuple)) else data, p, Wi, H - 2 * f, ix, iy)
    t = np.full((ny, nx), float(p["lt_max"]))
    t[fp:fp + iy, fx:fx + ix] = p["lt_min"] + (1.0 - v) * (p["lt_max"] - p["lt_min"])
    return t


def relief_out(P, N, t, p):
    """Con relieve afuera la cara lisa queda adentro y el relieve sale hacia quien mira (P es el borde exterior)."""
    if p["lt_side"] == "afuera":
        return P - N * (float(p["lt_max"]) - t)[..., None]
    return P


def shell_solid(P, N, t):
    """Cáscara cerrada: superficie lisa P (lado de la vista) y relieve hacia adentro (P - N*t)."""
    ny, nx = t.shape
    n = nx * ny
    V = np.vstack([P.reshape(-1, 3), (P - N * t[..., None]).reshape(-1, 3)])
    idx = np.arange(n).reshape(ny, nx)
    per = np.concatenate([idx[0, :], idx[1:, -1], idx[-1, -2::-1], idx[-2:0:-1, 0]])
    a, b, c, d = idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel(), idx[1:, 1:].ravel(), idx[1:, :-1].ravel()
    outer = np.concatenate([np.stack([a, d, c], 1), np.stack([a, c, b], 1)])
    inner = outer[:, ::-1] + n
    q = np.arange(len(per))
    q1 = (q + 1) % len(per)
    Oq, Oq1, Iq, Iq1 = per[q], per[q1], per[q] + n, per[q1] + n
    strip = np.concatenate([np.stack([Oq, Oq1, Iq1], 1), np.stack([Oq, Iq1, Iq], 1)])
    m = trimesh.Trimesh(V, np.vstack([outer, inner, strip]), process=False)
    if m.volume < 0:
        m.invert()
    return m


def shell_periodic(P, N, t):
    """Como shell_solid pero la última columna coincide con la primera (vuelta completa): un tubo sin costura."""
    P, N, t = P[:, :-1], N[:, :-1], t[:, :-1]
    ny, nx = t.shape
    n = nx * ny
    V = np.vstack([P.reshape(-1, 3), (P - N * t[..., None]).reshape(-1, 3)])
    idx = np.arange(n).reshape(ny, nx)
    jn = (np.arange(nx) + 1) % nx
    a, b, c, d = idx[:-1, :].ravel(), idx[:-1, jn].ravel(), idx[1:, jn].ravel(), idx[1:, :].ravel()
    outer = np.concatenate([np.stack([a, d, c], 1), np.stack([a, c, b], 1)])
    inner = outer[:, ::-1] + n
    faces = [outer, inner]
    for per in (idx[0, :], idx[-1, ::-1]):
        q1 = np.roll(per, -1)
        Oq, Oq1, Iq, Iq1 = per, q1, per + n, q1 + n
        faces.append(np.concatenate([np.stack([Oq, Oq1, Iq1], 1), np.stack([Oq, Iq1, Iq], 1)]))
    m = trimesh.Trimesh(V, np.vstack(faces), process=False)
    if m.volume < 0:
        m.invert()
    return m


def surf_cilindro(W, H, phi, nx, ny, z0):
    R = W / phi
    ang = np.linspace(-phi / 2, phi / 2, nx)
    Z = np.linspace(z0 + H, z0, ny)
    A, Zg = np.meshgrid(ang, Z)
    N = np.stack([np.sin(A), -np.cos(A), np.zeros_like(A)], -1)
    P = N * R
    P[..., 2] = Zg
    return P, N, R, z0 + H / 2


def surf_esfera(W, H, phi, nx, ny, z0):
    R = W / phi
    theta = H / R
    lam = np.linspace(-phi / 2, phi / 2, nx)
    th = np.linspace(theta / 2, -theta / 2, ny)
    L, T = np.meshgrid(lam, th)
    N = np.stack([np.cos(T) * np.sin(L), -np.cos(T) * np.cos(L), np.sin(T)], -1)
    zc = z0 + R * math.sin(theta / 2)
    P = N * R
    P[..., 2] += zc
    return P, N, R, zc


def curva_dims(p, data):
    """Ancho de arco W, alto H, ángulo phi y radio R del cilindro (pantalla) o la esfera (bola)."""
    esfera = p["lt_geom"] == "esfera"
    phi = math.radians(p["lt_arc"])
    if esfera:                      # el tamaño es el diámetro; la foto cubre arco x cobertura vertical
        R = p["size"] / 2
        return R * phi, R * math.radians(p["lt_lat"]), phi, R
    W = p["lt_diam"] / 2 * phi if p["lt_diam"] > 0 else p["size"]
    H = p["lt_h"] if p["lt_h"] > 0 else W / min(max(photo_aspect(data), 0.4), 2.5)
    return W, H, phi, W / phi


def esfera_tapa(R, tmax, zc, half, overlap_deg):
    """Casquete liso (mismo espesor que la pared) que cierra la entrada superior de la esfera."""
    sh = m3d.Manifold.sphere(R, 160) - m3d.Manifold.sphere(R - tmax, 160)
    a = math.pi / 2 - half + math.radians(overlap_deg)
    H = 2.2 * R
    cone = m3d.Manifold.cylinder(H, 0.0, H * math.tan(a), 160)
    return (sh ^ cone).translate((0.0, 0.0, zc))


def resolve_rep(p, data, W, H, closed, esfera):
    """lt_rep=0 (auto): tantas copias como entren sin deformar la foto (bola y tubo cerrado); si no, 1."""
    if p["lt_rep"] != 0:
        return p
    rep, auto = 1, False
    if isinstance(data, (list, tuple)) and len(data) > 1 and (closed or esfera):
        return dict(p, lt_rep=min(8, len(data)), lt_fit="entera" if p["lt_fit"] == "cubrir" else p["lt_fit"])
    if closed or esfera:
        a = photo_aspect(data)
        if abs(p["lt_rot"]) % 180 == 90:
            a = 1.0 / a
        fr = 0 if closed else 2 * p["frame"]
        rep = int(min(8, max(1, round((W - fr) / max(1.0, H - 2 * p["frame"]) / a))))
        auto = True
    return dict(p, lt_rep=rep, lt_fit="entera" if auto and p["lt_fit"] == "cubrir" else p["lt_fit"])


def build_curva(data, p):
    """Cilindro (pantalla de lámpara) o esfera (bola): luz en el eje / centro; hasta 360° (cerrado)."""
    esfera = p["lt_geom"] == "esfera"
    stand = p["lt_stand"]
    W, H, phi, R = curva_dims(p, data)
    closed = p["lt_arc"] >= 359.5
    flip = esfera and closed and p["lt_open"] == "abajo"
    if flip:   # entrada hacia abajo: se arma al revés (foto girada 180°) y se da vuelta toda la bola
        stand = False
        p = dict(p, lt_stand=False, lt_rot=((p["lt_rot"] + 180 + 180) % 360) - 180)
    tmax = float(p["lt_max"])
    rc = p["lt_led"] / 2 + 1.6
    if stand and R - tmax < rc + 2:
        raise ValueError("El LED no entra: agrandá el tamaño, abrí más el arco o usá un LED más chico.")
    pitch = max(p["lt_res"], math.sqrt(W * H / 160_000))
    p = resolve_rep(p, data, W, H, closed, esfera)
    t = thickness_map(data, p, W, H, pitch, sides=not closed)
    z0 = (LIT_SB - 1.5) if stand else 0.0
    P, N, R, zc = (surf_esfera if esfera else surf_cilindro)(W, H, phi, t.shape[1], t.shape[0], z0)
    P0 = P
    P = relief_out(P, N, t, p)
    shell = (shell_periodic if closed else shell_solid)(P, N, t)
    if stand:
        row = P0[-1, :, :2]
        foot = shapely.MultiPoint([tuple(r) for r in row[::max(1, len(row) // 80)]] + [(0.0, 0.0)]).convex_hull
        slab = to_man(extrude(foot.buffer(6.0), LIT_SB))
        zt = LIT_SB + p["lt_ledh"] if p["lt_ledh"] > 0 else zc - 3.0
        if p["lt_ledh"] > 0 and zt > z0 + H - 2.0:
            raise ValueError("La torre del LED queda más alta que el cuerpo: bajá la altura del LED.")
        post = led_post(0.0, 0.0, zt, LIT_SB, p["lt_led"], p["lt_cable"])
        bore = led_bore(0.0, 0.0, zt, LIT_SB, p["lt_led"], p["lt_cable"])
        parts = [to_man(shell), slab, post]
    else:
        parts = [to_man(shell)]
    pieces = 1
    lid = None
    if esfera and closed and p["lt_top"] != "abierta":
        half = H / R / 2
        if p["lt_top"] == "cerrada":
            ov = min(2.0, 0.6 * math.degrees(p["frame"] / R))
            parts.append(esfera_tapa(R, tmax, zc, half, ov))
        else:   # tapa aparte, con un aro que la centra en la entrada
            dome = esfera_tapa(R, tmax, zc, half, 0.0)
            zr = (R - tmax) * math.sin(half)
            ro = (R - tmax) * math.cos(half) - 0.4
            ring = m3d.Manifold.cylinder(zr + 3.0 - (zr - 4.0), ro, ro, 96).translate((0, 0, zc + zr - 4.0)) - \
                m3d.Manifold.cylinder(10.0, ro - 1.6, ro - 1.6, 96).translate((0, 0, zc + zr - 5.0))
            lid = union_all([dome, ring])
            lb = lid.bounding_box()
            lid = lid.translate((R + 30.0 - (lb[0] + lb[3]) / 2, -(lb[1] + lb[4]) / 2, -lb[2]))
            pieces = 2
    if len(parts) > 1:
        mesh = from_man(cut_bore(union_all(parts), bore if stand else None))
    else:
        mesh = shell
    if flip:
        vv = np.array(mesh.vertices)
        vv[:, 1] *= -1
        vv[:, 2] = -vv[:, 2]
        vv[:, 2] -= vv[:, 2].min()
        mesh = trimesh.Trimesh(vv, mesh.faces, process=False)
    if lid is not None:
        mesh = trimesh.util.concatenate([mesh, from_man(lid)])
    info = dict(t_min=round(float(t.min()), 2), t_max=round(float(t.max()), 2), px=int(t.size),
                radio=round(R, 1), alto=round(H, 1), cerrada=bool(closed), piezas=pieces)
    return mesh, None, info


def pick_photos(files, p, n=4):
    if p["lt_dup"] or len(files) == 1:
        return [files[0]] * n
    return [files[i % len(files)] for i in range(n)]


def panel_shell(t, W, H, center, right, up, normal, p):
    ny, nx = t.shape
    U, V = np.meshgrid(np.linspace(-W / 2, W / 2, nx), np.linspace(H / 2, -H / 2, ny))
    P = np.asarray(center, float) + U[..., None] * np.asarray(right, float) + V[..., None] * np.asarray(up, float)
    N = np.broadcast_to(np.asarray(normal, float), P.shape).copy()
    return shell_solid(np.round(relief_out(P, N, t, p), 4), N, t)


SIDES = [((1, 0), "frente"), ((0, 1), "derecha"), ((-1, 0), "atrás"), ((0, -1), "izquierda")]


def box_dims(p):
    S = p["size"]
    cubo = p["lt_geom"] == "cubo"
    Hh = S if cubo else (p["lt_h"] if p["lt_h"] > 0 else S)
    return S, Hh, cubo


def build_caja(files, p):
    """Cuadrado (4 caras, abierto arriba/abajo) o cubo (6 caras; la de abajo es una pieza aparte)."""
    S, Hh, cubo = box_dims(p)
    tmax = float(p["lt_max"])
    stand = p["lt_stand"]
    rc = p["lt_led"] / 2 + 1.6
    if stand and S / 2 - tmax < rc + 2:
        raise ValueError("El LED no entra: agrandá el lado o usá un LED más chico.")
    pitch = max(p["lt_res"], math.sqrt(S * Hh / 30_000))
    photos = pick_photos(files, p, 6 if cubo else 4)
    cache = {}

    def tmap(ph, W, H):
        k = (id(ph), round(W, 3), round(H, 3))
        if k not in cache:
            cache[k] = thickness_map(ph, p, W, H, pitch)
        return cache[k]

    shells = []
    t0 = None
    for k, ((c, s), _) in enumerate(SIDES):
        t = tmap(photos[k], S, Hh)
        t0 = t if t0 is None else t0
        shells.append(to_man(panel_shell(t, S, Hh, (s * S / 2, -c * S / 2, Hh / 2), (c, s, 0), (0, 0, 1), (s, -c, 0), p)))
    meshes = []
    if cubo:
        shells.append(to_man(panel_shell(tmap(photos[4], S, S), S, S, (0, 0, Hh), (1, 0, 0), (0, 1, 0), (0, 0, 1), p)))
        sb = S - 2 * tmax - 0.6                       # cara de abajo: pieza aparte que entra en el hueco
        ox = S + 20.0
        bot = to_man(panel_shell(tmap(photos[5], sb, sb), sb, sb, (ox, 0, 0), (1, 0, 0), (0, -1, 0), (0, 0, -1), p))
        if stand:
            bb = (tmax - 0.3) if p["lt_side"] == "afuera" else 1.0
            bot = cut_bore(bot + led_post(ox, 0.0, Hh / 2 - 3.0, bb, p["lt_led"], p["lt_cable"]),
                           led_bore(ox, 0.0, Hh / 2 - 3.0, bb, p["lt_led"], p["lt_cable"], z_low=-3.0, groove=False))
        body = from_man(union_all(shells))
        meshes = [body, from_man(bot)]
    else:
        parts = list(shells)
        if stand:
            si = S - 2 * tmax + 2.0
            parts.append(to_man(extrude(box(-si / 2, -si / 2, si / 2, si / 2), LIT_SB)))
            parts.append(led_post(0.0, 0.0, Hh / 2 - 3.0, LIT_SB, p["lt_led"], p["lt_cable"]))
        un = union_all(parts)
        if stand:
            un = cut_bore(un, led_bore(0.0, 0.0, Hh / 2 - 3.0, LIT_SB, p["lt_led"], p["lt_cable"]))
        meshes = [from_man(un)]
        if p["lt_lid"] == "con" or p["lt_hang"]:
            ox = S + 20.0
            lip = S - 2 * tmax - 0.6
            lid = to_man(extrude(box(ox - S / 2, -S / 2, ox + S / 2, S / 2), 3.0)) + \
                to_man(extrude(box(ox - lip / 2, -lip / 2, ox + lip / 2, lip / 2), 3.0, z0=3.0))
            if p["lt_hang"]:
                h = trimesh.creation.cylinder(radius=p["lt_hole"] / 2, height=20, sections=40)
                h.apply_translation([ox, 0, 3.0])
                lid = lid - to_man(h)
            meshes.append(from_man(lid))
    mesh = trimesh.util.concatenate(meshes) if len(meshes) > 1 else meshes[0]
    info = dict(t_min=round(float(t0.min()), 2), t_max=round(float(t0.max()), 2), px=int(t0.size) * len(photos),
                piezas=len(meshes), alto=round(Hh, 1))
    return mesh, None, info


def render_light(t, p):
    if p.get("lt_mode") == "relieve":
        sh = shade_relief(t, p)
        return (sh[..., None] * np.array([205, 222, 240], np.float32)).clip(0, 255).astype(np.uint8)
    k = math.log(1 / 0.06) / (p["lt_max"] - p["lt_min"])
    light = np.exp(-k * (t - p["lt_min"]))
    warm = np.array([200, 232, 255], np.float32)
    return (light[..., None] * warm).clip(0, 255).astype(np.uint8)


def litho_preview_png(files, p):
    g = p["lt_geom"]
    if g == "plano":
        return litho_preview_plano(files[0], p)
    if g in ("cuadrado", "cubo"):
        S, Hh, cubo = box_dims(p)
        sb = S - 2 * p["lt_max"] - 0.6
        pitch = S / 220
        tiles, cache = [], {}
        for i, ph in enumerate(pick_photos(files, p, 6 if cubo else 4)):
            W, H = (sb, sb) if i == 5 else (S, Hh if i < 4 else S)
            k = (id(ph), round(W, 3), round(H, 3))
            if k not in cache:
                cache[k] = render_light(thickness_map(ph, p, W, H, pitch), p)
            tiles.append(cache[k])
        bg = (28, 24, 22)
        hmax = max(t.shape[0] for t in tiles)
        row = []
        for t in tiles:
            pad = np.full((hmax, t.shape[1], 3), bg, np.uint8)
            pad[:t.shape[0]] = t
            row += [pad, np.full((hmax, 14, 3), bg, np.uint8)]
        img = np.hstack(row[:-1])
    else:
        W, H, phi, R = curva_dims(p, files)
        cl = p["lt_arc"] >= 359.5
        p = resolve_rep(p, files, W, H, cl, p["lt_geom"] == "esfera")
        img = render_light(thickness_map(files, p, W, H, W / 640, sides=not cl), p)
    ok, png = cv2.imencode(".png", img)
    return png.tobytes()


def build_litho(files, p):
    g = p["lt_geom"]
    if g == "plano":
        return build_plano(files[0], p)
    if g in ("cuadrado", "cubo"):
        return build_caja(files, p)
    return build_curva(files, p)


# ================================================================ lámpara de proyección
def perimeter_panels(shape: Polygon):
    """Descompone el contorno en tramos rectos (caras). Devuelve (tramos, perímetro)."""
    shape = orient(shape, 1.0)  # antihorario
    pts = [np.array(c) for c in list(shape.exterior.coords)[:-1]]
    n = len(pts)
    panels, s = [], 0.0
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        d = b - a
        L = float(np.hypot(*d))
        if L < 1e-6:
            continue
        d = d / L
        panels.append(dict(a=a, d=d, n=np.array([d[1], -d[0]]), s0=s, s1=s + L, L=L))
        s += L
    m = len(panels)
    for i, pn in enumerate(panels):
        prev, nxt = panels[i - 1], panels[(i + 1) % m]
        # giro con signo: > 0 esquina convexa (contorno antihorario), < 0 hendidura cóncava
        pn["turn0"] = math.degrees(math.atan2(prev["d"][0] * pn["d"][1] - prev["d"][1] * pn["d"][0],
                                              float(prev["d"] @ pn["d"])))
        pn["turn1"] = math.degrees(math.atan2(pn["d"][0] * nxt["d"][1] - pn["d"][1] * nxt["d"][0],
                                              float(pn["d"] @ nxt["d"])))
    return panels, s


def corner_margin(turn, t, ov, base):
    """Distancia (mm) a cada lado de una esquina donde no se talla el dibujo.
    El cortador penetra t+2*ov desde afuera; en una esquina muy cerrada atravesaría la cara
    opuesta, así que el margen crece cuanto más aguda es. 0 = esquina suave (se talla igual)."""
    a = abs(turn)
    if a <= SHARP_DEG:
        return 0.0
    half = math.radians((180 - a) / 2)
    need = (2 * t + ov + 0.4) if turn > 0 else (ov + 0.4)
    return max(base, need / (2 * math.tan(half)))


def make_projection(panels, P):
    """Tabla ángulo -> posición en el contorno para una luz en el centro (0,0).
    Devuelve (R0, delta, s, r): centrada en el punto medio de la cara que contiene s=P/2;
    R0 = distancia del centro a ese punto; para cada ángulo relativo `delta` (rad),
    s = posición sobre el contorno (continua, sin saltos) y r = distancia centro-pared."""
    target = P / 2 - 1e-6
    pc = next(pn for pn in panels if pn["s0"] <= target < pn["s1"])
    pm = pc["a"] + pc["d"] * pc["L"] / 2
    phi_c, R0 = math.atan2(pm[1], pm[0]), float(np.hypot(*pm))
    delta = np.linspace(-math.pi, math.pi, 4001)
    ang = phi_c + delta
    D = np.stack([np.cos(ang), np.sin(ang)], 1)[:, None, :]            # (n,1,2)
    A = np.array([pn["a"] for pn in panels])[None]                       # (1,m,2)
    E = np.array([pn["d"] for pn in panels])[None]
    L = np.array([pn["L"] for pn in panels])[None]
    S0 = np.array([pn["s0"] for pn in panels])

    def cr(u, v):
        return u[..., 0] * v[..., 1] - u[..., 1] * v[..., 0]

    den = cr(D, E)
    with np.errstate(divide="ignore", invalid="ignore"):
        lam = cr(A, E) / den
        u = cr(A, D) / den
    ok = (np.abs(den) > 1e-12) & (lam > 0) & (u >= -1e-9) & (u <= L + 1e-9)
    lam = np.where(ok, lam, np.inf)
    j = lam.argmin(1)
    rows = np.arange(len(delta))
    r = lam[rows, j]
    s_raw = S0[j] + u[rows, j]
    if not np.isfinite(r).all():
        raise ValueError("La luz central queda fuera de la forma.")
    s = np.unwrap(s_raw, period=P)
    mid = len(delta) // 2
    s += s_raw[mid] - s[mid]  # ancla: en delta=0 coincide con la posición real
    return R0, delta, s, r, phi_c


def project_panoramic(art_cell, proj, zmid):
    """Lleva el dibujo plano (x en mm sobre el radio R0, y en mm) al contorno desplegado (s, z)
    siguiendo los rayos de una luz central: cada punto va donde su rayo cruza la pared."""
    R0, delta, s, r, _ = proj
    art_cell = shapely.segmentize(art_cell, 1.0)

    def f(c):
        d = np.clip(c[:, 0] / R0, -math.pi, math.pi)
        return np.column_stack([np.interp(d, delta, s),
                                zmid + c[:, 1] * np.interp(d, delta, r) / R0])

    return clean(shapely.transform(art_cell, f).buffer(0))


def lamp_cell_art(data, p, avail_w, cell_h):
    """Dibujo preparado para una celda de hasta avail_w x cell_h mm, centrado en (0,0).
    Devuelve (geometría, % del ancho disponible que ocupa sin deformar)."""
    mask = lineart_mask(data, p["detail"], p["blur"], max_px=800)
    h, w = mask.shape
    natural = cell_h * w / h  # ancho (mm) a alto completo, sin deformar
    if p["span"] > 0:
        # el usuario fija el ancho: la imagen se estira (o se achata) a ese ancho
        sx, sy = avail_w * p["span"] / 100 / w, cell_h / h
    else:
        sx = sy = min(avail_w / w, cell_h / h)  # conserva proporción
    art = mask_to_geometry(mask, float(max(h, w)), 0.1 / max(sx, sy))  # 1 px = 1 unidad
    art = sh_scale(art, sx, sy, origin=(0, 0))
    art = prepare_art(art, p["line"])
    if p["mirror"]:
        # visto desde adentro (luz) la imagen se invierte; la espejamos para que
        # la proyección se lea al derecho
        art = sh_scale(art, -1, 1, origin=(0, 0))
    return art, int(round(min(natural / avail_w * 100, 999)))


def build_lamp(data, p):
    t, H, fl, rim = p["wall"], p["lamp_h"], p["floor"], p["rim"]
    ov = OV
    shape = orient(make_shape(p["shape"], p["size"]), 1.0)
    panels, P = perimeter_panels(shape)
    pano = p["layout"] == "panoramica"
    N = 1 if pano else (p["repeats"] or AUTO_REPEATS[p["shape"]])
    margin = 2.5 * t + 1.0  # distancia mínima del dibujo a una esquina marcada
    zlo, zhi = fl + rim, H - rim
    if zhi - zlo < 15:
        raise ValueError("Lámpara muy baja para el dibujo: subí el alto o bajá el borde.")
    avail_w, cell_h = P / N - 2 * margin, zhi - zlo
    zmid = (zlo + zhi) / 2
    proj = None
    if pano:
        # luz en el centro: el dibujo se reparte por ÁNGULO (no por largo de cara), así no se
        # estira hacia las esquinas. El alto se reduce donde la pared queda más lejos de la luz.
        proj = make_projection(panels, P)
        R0, _, _, r, _ = proj
        avail_w = min(P, 2 * math.pi * R0) - 2 * margin
        cell_h = cell_h * R0 / float(r.max())
    if avail_w < 10:
        raise ValueError("Demasiadas repeticiones para este tamaño.")

    art_cell, natural_span = lamp_cell_art(data, p, avail_w, cell_h)
    if pano:
        # una sola imagen, empalmada en la costura del contorno (s=0 / s=P) por si la cruza
        base_art = project_panoramic(art_cell, proj, zmid)
        art = unary_union([translate(base_art, k * P, 0) for k in (-1, 0, 1)])
    else:
        art = unary_union([translate(art_cell, (i + 0.5) * P / N, zmid) for i in range(N)])

    inner = shape.buffer(-t, join_style=2)
    if inner.is_empty or not isinstance(inner, Polygon):
        raise ValueError("La pared es demasiado gruesa para este tamaño.")
    ring = shape.difference(inner)
    base = to_man(extrude(ring, H)) + to_man(extrude(shape, fl))

    depth = t + 2 * ov
    ext = 0.15  # solape entre tramos suaves para no dejar rebabas
    cutters = []
    for pn in panels:
        m0 = corner_margin(pn["turn0"], t, ov, margin)
        m1 = corner_margin(pn["turn1"], t, ov, margin)
        lo = pn["s0"] + (m0 if m0 else -ext)
        hi = pn["s1"] - (m1 if m1 else -ext)
        if hi - lo < 0.5:
            continue
        piece = art.intersection(box(lo, zlo, hi, zhi))
        if piece.is_empty:
            continue
        piece = translate(piece, -pn["s0"], 0)
        # sistema local del tramo: x -> a lo largo, y -> arriba (z), z -> normal exterior
        T = np.eye(4)
        T[:3, 0] = [pn["d"][0], pn["d"][1], 0]
        T[:3, 1] = [0, 0, 1]
        T[:3, 2] = [pn["n"][0], pn["n"][1], 0]
        T[:3, 3] = [pn["a"][0] - pn["n"][0] * (t + ov), pn["a"][1] - pn["n"][1] * (t + ov), 0]
        for pg in polys_of(clean(piece)):
            if pg.area < 0.05:
                continue
            m = trimesh.creation.extrude_polygon(pg, depth)
            m.apply_transform(T)
            cutters.append(to_man(m))
    if not cutters:
        raise ValueError("El dibujo no quedó sobre ninguna cara de la lámpara.")
    cut = m3d.Manifold.batch_boolean(cutters, m3d.OpType.Add)
    art_az = round(math.degrees(proj[4]), 1) if proj else None  # hacia dónde mira el dibujo
    return from_man(base - cut), art_cell, dict(natural_span=natural_span, art_az=art_az)


# ================================================================ lámpara de sombra (colgada en la pared)
#
# Física: la caja se cuelga de la pared (z = 0 es la pared del cuarto). Un LED queda en el centro,
# a altura zL. Un rayo que sale del LED con azimut phi y pasa justo por encima del borde de la
# pared de la caja (a distancia R del eje, altura h) llega a la pared del cuarto a una distancia
#       rho = R * zL / (zL - h)
# Todo lo que está más cerca que rho queda a oscuras. Entonces, para que el borde de la sombra
# pase por la silueta (distancia rho_s en esa dirección) la pared debe tener altura
#       h(phi) = zL * (1 - R(phi) / rho_s(phi))
# Paredes bajas -> sombra chica; paredes altas -> la sombra llega lejos (brazos, piernas...).

def silhouette_mask(data, method, thr, invert, max_px=900, detail=None):
    """Foto -> máscara binaria de la silueta (255 = sombra), sin huecos."""
    raw = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if raw is None:
        raise ValueError("No pude leer la imagen")
    if raw.dtype == np.uint16:
        raw = (raw // 257).astype(np.uint8)
    if raw.ndim == 2:
        raw = cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR)
    alpha = raw[..., 3] if raw.shape[2] == 4 else None
    bgr = np.ascontiguousarray(raw[..., :3])
    k = max_px / max(bgr.shape[:2])
    if k < 1:
        bgr = cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        if alpha is not None:
            alpha = cv2.resize(alpha, bgr.shape[1::-1], interpolation=cv2.INTER_AREA)
    h, w = bgr.shape[:2]

    if alpha is not None and (alpha < 250).mean() > 0.02:
        m = alpha > 127  # PNG con fondo transparente: la silueta es lo opaco
    elif method == "grabcut":
        mg = max(2, int(0.04 * min(h, w)))
        gc = np.zeros((h, w), np.uint8)
        cv2.grabCut(bgr, gc, (mg, mg, w - 2 * mg, h - 2 * mg),
                    np.zeros((1, 65)), np.zeros((1, 65)), 5, cv2.GC_INIT_WITH_RECT)
        m = (gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)
    else:
        gray = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        if thr <= 0:
            _, mm = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        else:
            mm = ((gray < thr) * 255).astype(np.uint8)
        m = mm > 0
    if invert:
        m = ~m

    m8 = m.astype(np.uint8) * 255
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    m8 = cv2.morphologyEx(cv2.morphologyEx(m8, cv2.MORPH_CLOSE, kern), cv2.MORPH_OPEN, kern)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m8, 8)
    if n <= 1:
        raise ValueError("No encontré ninguna silueta. Probá 'Invertir' o mové el umbral.")
    areas = st[1:, cv2.CC_STAT_AREA]
    keep = np.where(areas >= 0.02 * areas.max())[0] + 1
    m8 = np.isin(lab, keep).astype(np.uint8) * 255
    cnts, _ = cv2.findContours(m8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    out = np.zeros_like(m8)
    cv2.drawContours(out, cnts, -1, 255, -1)  # sin huecos: la pared solo controla el contorno
    if (out > 0).mean() > 0.92:
        raise ValueError("La silueta ocupa toda la imagen. Probá " +
                         ("sin 'Invertir'." if invert else "'Invertir'."))
    if detail is None:
        return out
    # versión con huecos: lo claro que queda adentro de la silueta (cara, escudo, líneas...) deja pasar luz
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    d8 = m.astype(np.uint8) * 255
    d8 = cv2.morphologyEx(cv2.morphologyEx(d8, cv2.MORPH_CLOSE, k3), cv2.MORPH_OPEN, k3)
    d8 = cv2.bitwise_and(d8, out)
    min_area = (0.0002 + (1 - detail / 100.0) ** 2 * 0.02) * float((out > 0).sum())
    cn, hi = cv2.findContours(d8, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if hi is not None:
        for i, c in enumerate(cn):
            if hi[0][i][3] != -1 and cv2.contourArea(c) < min_area:
                cv2.drawContours(d8, [c], -1, 255, -1)
    return out, d8


def silhouette_auto(data, p):
    """Silueta de la foto. Si con los ajustes pedidos no sale, prueba invertida y con GrabCut."""
    detail = p["sm_lines"] if p["sm_holes"] else None
    tries = [(p["sm_method"], p["sm_inv"], None),
             (p["sm_method"], not p["sm_inv"],
              "La figura es clara sobre fondo oscuro: se invirtió sola." if not p["sm_inv"] else
              "Con 'Invertir' no salía: se probó sin invertir.")]
    if p["sm_method"] != "grabcut":
        tries.append(("grabcut", p["sm_inv"], "El umbral no separaba la figura: se usó GrabCut."))
    first = None
    for meth, inv, note in tries:
        try:
            res = silhouette_mask(data, meth, p["sm_thr"], inv, detail=detail)
            return res, ([note] if note else [])
        except ValueError as e:
            first = first or e
    raise first


def silhouette_geometry(mask, size_mm, dx_pct, dy_pct, detail_mask=None):
    """Máscara -> polígono en mm sobre la pared, con la luz en (0,0), Y hacia arriba.
    Con detail_mask devuelve (silueta rellena, silueta con huecos) con la misma transformación."""
    geom = mask_to_geometry(mask, float(max(mask.shape)), 0.8)  # 1 px = 1 unidad, simplifica 0,8 px
    gd = mask_to_geometry(detail_mask, float(max(mask.shape)), 0.8) if detail_mask is not None else None
    if geom.is_empty:
        raise ValueError("No encontré ninguna silueta.")
    minx, miny, maxx, maxy = geom.bounds
    k = size_mm / max(maxx - minx, maxy - miny)
    geom = sh_scale(geom, k, k, origin=(0, 0))
    c = geom.centroid
    if not geom.contains(c):
        c = polylabel(max(polys_of(geom), key=lambda g: g.area), tolerance=1.0)
    off = (-(c.x + dx_pct / 100 * size_mm), -(c.y + dy_pct / 100 * size_mm))
    geom = translate(geom, *off)
    if not geom.contains(Point(0, 0)):
        raise ValueError("La luz quedó fuera de la silueta: movela con 'Posición de la luz'.")
    if gd is not None:
        return geom, translate(sh_scale(gd, k, k, origin=(0, 0)), *off)
    return geom


def poly_edges(geom):
    """Aristas (inicio, vector) de los contornos exteriores."""
    p0, e = [], []
    for pg in polys_of(geom):
        c = np.asarray(pg.exterior.coords)
        p0.append(c[:-1])
        e.append(c[1:] - c[:-1])
    return np.vstack(p0), np.vstack(e)


def ray_extent(edges, phis, chunk=160):
    """Para rayos desde (0,0) con azimut phis: distancia al primer y al último cruce con el contorno."""
    p0, e = edges
    nl = p0[:, 0] * e[:, 1] - p0[:, 1] * e[:, 0]
    lo = np.full(len(phis), np.inf)
    hi = np.full(len(phis), -np.inf)
    for i in range(0, len(phis), chunk):
        ph = phis[i:i + chunk]
        dx, dy = np.cos(ph)[:, None], np.sin(ph)[:, None]
        den = dx * e[None, :, 1] - dy * e[None, :, 0]
        nu = p0[None, :, 0] * dy - p0[None, :, 1] * dx
        with np.errstate(divide="ignore", invalid="ignore"):
            lam, u = nl[None] / den, nu / den
        ok = (np.abs(den) > 1e-12) & (lam > 1e-9) & (u >= -1e-9) & (u <= 1 + 1e-9)
        lo[i:i + chunk] = np.where(ok, lam, np.inf).min(1)
        hi[i:i + chunk] = np.where(ok, lam, -np.inf).max(1)
    return lo, hi


def shadow_profile(data, p):
    """Calcula la altura de pared para cada azimut. No genera geometría 3D todavía."""
    t, zL = p["wall"], p["light_h"]
    shape = orient(make_shape(p["shape"], p["size"]), 1.0)
    inner = shape.buffer(-t, join_style=2)
    if inner.is_empty or not isinstance(inner, Polygon):
        raise ValueError("La pared es demasiado gruesa para este tamaño.")
    res, notes = silhouette_auto(data, p)
    mask, dmask = res if p["sm_holes"] else (res, None)

    verts = np.vstack([np.asarray(shape.exterior.coords)[:-1], np.asarray(inner.exterior.coords)[:-1]])
    phis = np.concatenate([np.linspace(0, 2 * math.pi, 1440, endpoint=False),
                           np.mod(np.arctan2(verts[:, 1], verts[:, 0]), 2 * math.pi)])
    phis = np.unique(np.round(phis, 9))
    phis = phis[np.concatenate([[True], np.diff(phis) > 1e-6])]  # sin muestras casi repetidas
    r_out, _ = ray_extent(poly_edges(shape), phis)    # borde exterior de la pared de la caja
    r_in, _ = ray_extent(poly_edges(inner), phis)
    hmin, hmax = p["plate"] + 2.0, 0.92 * zL
    if hmax < hmin + 2:
        raise ValueError("Subí la altura de la luz o bajá la base.")
    w = np.diff(np.append(phis, phis[0] + 2 * math.pi)) / (2 * math.pi)  # peso angular de cada muestra

    def make(size):
        g = silhouette_geometry(mask, size, p["sm_dx"], p["sm_dy"], dmask)
        sil, sil_d = g if dmask is not None else (g, None)
        near, far = ray_extent(poly_edges(sil), phis)
        rho_t = far if p["sm_mode"] == "envolvente" else near
        rho_t = np.where(np.isfinite(rho_t), rho_t, 0.0)
        raw = zL * (1 - r_out / np.maximum(rho_t, 1e-6))
        h = np.clip(raw, hmin, hmax)
        rho_ach = r_out * zL / (zL - h)
        stats = dict(clipped_pct=round(float(100 * w[raw < hmin].sum()), 1),
                     capped_pct=round(float(100 * w[raw > hmax].sum()), 1),
                     max_wall=round(float(h.max()), 1),
                     max_shadow=round(float(r_out.max() * zL / (zL - hmax)), 0),
                     sm_size_used=round(float(size)), notes=list(notes))
        return dict(shape=shape, inner=inner, sil=sil, sil_d=sil_d, phis=phis, r_out=r_out, r_in=r_in,
                    h=h, rho_t=rho_t, rho_ach=rho_ach, stats=stats)

    prof = make(p["sm_size"])
    st = prof["stats"]
    if p["sm_auto"] and st["clipped_pct"] > 15:
        # la caja tapa buena parte de la figura (paredes mínimas): se agranda la sombra hasta que entre
        best, size = prof, float(p["sm_size"])
        score = lambda q: q["stats"]["clipped_pct"] + 2 * q["stats"]["capped_pct"]
        for _ in range(8):
            size = min(size * 1.2, 1200.0)
            cand = make(size)
            if score(cand) < score(best):
                best = cand
            if cand["stats"]["clipped_pct"] <= 8 or size >= 1200:
                break
        if best is not prof:
            best["stats"]["notes"].append(
                f"La caja tapaba la figura: la sombra se agrandó de {int(p['sm_size'])} a {best['stats']['sm_size_used']} mm.")
        prof = best
    return prof


# ---- calados en el cuerpo de la pared (huecos y líneas por donde pasa la luz)
#   Un punto (x, y) de la pared de la habitación recibe luz por el punto de la pared de la caja que está
#   sobre el rayo LED -> (x, y, 0). Ese punto está a la altura z = zL (1 - r/rho). Si calamos ahí, la luz
#   pasa y ese punto de la sombra queda blanco. El calado es un tronco de pirámide con vértice en el LED.
SLIT_MM = 0.7     # ancho mínimo de un calado en la pared de la caja
WEB_MM = 1.0      # ancho mínimo de material entre dos calados
BRIDGE_MM = 1.6   # ancho de los puentes que sujetan islas sueltas


def shadow_cuts(prof, p):
    """Zonas de la pared de la habitación que tienen que quedar iluminadas dentro de la sombra."""
    sd = prof.get("sil_d")
    if sd is None:
        return None
    zL, b = p["light_h"], p["plate"]
    phis, r_out, rho = prof["phis"], prof["r_out"], prof["rho_ach"]
    ach = Polygon(np.column_stack([rho * np.cos(phis), rho * np.sin(phis)])).buffer(0)
    kf = zL / (zL - (b + 2.5))
    kbox = sh_scale(prof["shape"], kf, kf, origin=(0, 0)).buffer(0)   # zona de la base: no se calla
    f = float(np.median(rho / r_out))                                  # cuánto se agranda la pared -> sombra
    carved = ach.difference(sd.buffer(0)).difference(kbox)
    carved = carved.buffer(p["sm_cut"] * f / 2, join_style=1)
    carved = unary_union([g for g in polys_of(carved) if g.area >= f * f])
    # material fino entre calados no se imprime: se abre el calado
    mat = unary_union([ach.difference(carved), kbox])
    mat = mat.buffer(-WEB_MM * f / 2).buffer(WEB_MM * f / 2)
    mat = unary_union([mat, kbox])
    carved = ach.difference(mat).difference(kbox)
    carved = unary_union([g for g in polys_of(carved) if g.area >= f * f]) if not carved.is_empty else carved
    # islas de material sueltas: puentes verticales hasta la base
    bridges = 0
    for _ in range(10):
        mat = unary_union([ach.difference(carved), kbox])
        comps = polys_of(mat)
        if len(comps) <= 1:
            break
        origin = Point(0, 0)
        wedges = []
        for c in comps:
            if c.contains(origin) or c.intersects(origin):
                continue
            q = nearest_points(c, origin)[0]
            ph, r0 = math.atan2(q.y, q.x), math.hypot(q.x, q.y)
            ro = float(np.interp(np.mod(ph, 2 * math.pi), np.append(phis, 2 * math.pi), np.append(r_out, r_out[0])))
            d = BRIDGE_MM / 2 / ro
            far = r0 + 0.5 * f
            wedges.append(Polygon([(0, 0), (far * math.cos(ph - d), far * math.sin(ph - d)),
                                   (far * math.cos(ph + d), far * math.sin(ph + d))]))
        if not wedges:
            break
        bridges += len(wedges)
        carved = carved.difference(unary_union(wedges))
    carved = carved.simplify(0.1 * f)
    polys = [g for g in polys_of(carved) if g.area >= f * f]
    # para cortar: se prolongan un poco por encima del borde de la pared (evita filos que coinciden)
    ext = unary_union(polys).buffer(1.5 * f).difference(ach) if polys else Polygon()
    cut_polys = polys_of(unary_union([unary_union(polys), ext])) if polys else []
    return dict(polys=polys, cut_polys=cut_polys, bridges=bridges, n=len(polys), f=f)


def make_cutter(pg, zL, phis, r_in, r_out):
    """Calado: la forma `pg` (en la pared de la habitación) proyectada hacia el LED a través de la pared."""
    pts = np.vstack([np.asarray(shapely.segmentize(LineString(r.coords), 2.0).coords)
                     for r in [pg.exterior, *pg.interiors]])
    rho = np.hypot(pts[:, 0], pts[:, 1])
    ph = np.mod(np.arctan2(pts[:, 1], pts[:, 0]), 2 * math.pi)
    xp = np.append(phis, 2 * math.pi)
    ri = np.interp(ph, xp, np.append(r_in, r_in[0]))
    ro = np.interp(ph, xp, np.append(r_out, r_out[0]))
    t_lo, t_hi = float(np.min((ri - 1.0) / rho)), float(np.max((ro + 1.0) / rho))
    pg = orient(pg, 1.0)
    cs = m3d.CrossSection([np.asarray(r.coords)[:-1] for r in [pg.exterior, *pg.interiors]])
    prism = m3d.Manifold.extrude(cs, 1.0)

    def proj(v):  # (x, y, u) -> hacia el LED; t baja con u para conservar la orientación de las caras
        t = t_hi - v[:, 2] * (t_hi - t_lo)
        return np.column_stack([v[:, 0] * t, v[:, 1] * t, zL * (1 - t)])

    return prism.warp_batch(proj)


def keyhole_shape(yc, d_big=9.0, d_slot=4.6, slot_len=9.0):
    """Cerradura: círculo grande abajo (entra la cabeza del tornillo) y ranura hacia arriba."""
    return unary_union([Point(0, yc).buffer(d_big / 2, 32), box(-d_slot / 2, yc, d_slot / 2, yc + slot_len)])


def build_shadow_lamp(data, p):
    prof = shadow_profile(data, p)
    phis, r_out, r_in, h = prof["phis"], prof["r_out"], prof["r_in"], prof["h"]
    shape = prof["shape"]
    zL, b, K = p["light_h"], p["plate"], len(phis)

    # --- pared: anillo cerrado cuya cara superior sigue la altura h(phi) (malla propia, estanca)
    zb = b / 2  # la pared arranca dentro de la base para que se fusionen
    c, s = np.cos(phis), np.sin(phis)
    V = np.zeros((4 * K, 3))
    V[0::4] = np.column_stack([r_out * c, r_out * s, np.full(K, zb)])
    V[1::4] = np.column_stack([r_out * c, r_out * s, h])
    V[2::4] = np.column_stack([r_in * c, r_in * s, np.full(K, zb)])
    V[3::4] = np.column_stack([r_in * c, r_in * s, h])
    k0 = np.arange(K)
    k1 = (k0 + 1) % K
    Ob, Ot, Ib, It = 4 * k0, 4 * k0 + 1, 4 * k0 + 2, 4 * k0 + 3
    Ob1, Ot1, Ib1, It1 = 4 * k1, 4 * k1 + 1, 4 * k1 + 2, 4 * k1 + 3
    F = np.concatenate([np.stack(q, 1) for q in (
        (Ob, Ob1, Ot1), (Ob, Ot1, Ot),      # cara exterior
        (Ot, Ot1, It1), (Ot, It1, It),      # borde superior (la silueta)
        (Ib, It, It1), (Ib, It1, Ib1),      # cara interior
        (Ob, Ib, Ib1), (Ob, Ib1, Ob1))])    # fondo
    wall = trimesh.Trimesh(V, F, process=False)
    if wall.volume < 0:
        wall.invert()

    # --- poste del LED (copa en la punta) en el centro
    Rp = p["led_d"] / 2 + 1.6
    # El borde del soporte no debe tapar ningún rayo que pasa por encima de la pared: el rayo más
    # empinado que sigue pasando tiene pendiente s_max, y al radio Rp ya bajó Rp*s_max.
    s_max = float(np.max((zL - h) / r_out))
    zpost = zL - (Rp * s_max + 0.5)
    cup = min(12.0, zpost - b - 2.0)
    if cup < 4:
        raise ValueError("Subí la altura de la luz o achicá el diámetro del LED: no entra el soporte.")
    post = m3d.Manifold.cylinder(zpost, Rp, Rp, 64) - \
        m3d.Manifold.cylinder(cup + 1.0, p["led_d"] / 2 + 0.2, p["led_d"] / 2 + 0.2, 64).translate((0, 0, zpost - cup))

    # --- base (placa contra la pared) con cerradura para colgar
    plate_poly, hang_ok = shape, False
    if p["hang"]:
        y_top = float(ray_extent(poly_edges(prof["inner"]), np.array([math.pi / 2]))[0][0]) - 3.0
        slot = 9.0
        yc = y_top - slot
        if yc - 4.5 >= Rp + 2.5:
            plate_poly, hang_ok = shape.difference(keyhole_shape(yc, slot_len=slot)), True
    plate = to_man(extrude(plate_poly, b))
    wall_m = to_man(wall)
    cuts = shadow_cuts(prof, p)
    ncut = 0
    if cuts and cuts["polys"]:
        cutters = [make_cutter(pg, zL, phis, r_in, r_out) for pg in cuts["cut_polys"]]
        wall_m = wall_m - union_all(cutters)
        ncut = cuts["n"]
    total = plate + wall_m + post
    mesh = from_man(total)
    if ncut:  # fuera restos microscópicos que deja el corte
        allp = mesh.split(only_watertight=False)
        parts = [m for m in allp if abs(m.volume) > 30.0]  # láminas sueltas de menos de ~3 mm de lado
        if len(parts) < len(allp):
            mesh = trimesh.util.concatenate(parts) if len(parts) > 1 else parts[0]
    info = dict(prof["stats"], hang=hang_ok, cuts=ncut, bridges=(cuts["bridges"] if cuts else 0))
    return mesh, prof["sil"], info


def shadow_preview(prof, p=None):
    """Datos livianos para dibujar en la página la sombra que va a dar la lámpara."""
    def ring(coords, n):
        a = np.asarray(coords)
        if len(a) > n:
            a = a[np.linspace(0, len(a) - 1, n).astype(int)]
        return np.round(a, 1).tolist()

    ph, ra = prof["phis"], prof["rho_ach"]
    g = np.linspace(0, 2 * math.pi, 361)[:-1]
    r = np.interp(g, np.append(ph, ph[0] + 2 * math.pi), np.append(ra, ra[0]))
    cuts = shadow_cuts(prof, p) if p is not None else None
    base = prof["sil_d"] if prof.get("sil_d") is not None else prof["sil"]
    target = [ring(r.coords, 260) for pg in polys_of(base) for r in [pg.exterior, *pg.interiors]]
    holes = [[ring(r.coords, 160) for r in [pg.exterior, *pg.interiors]] for pg in (cuts["polys"] if cuts else [])]
    return dict(target=target, holes=holes,
                achieved=np.round(np.column_stack([r * np.cos(g), r * np.sin(g)]), 1).tolist(),
                box=ring(prof["shape"].exterior.coords, 200),
                cuts=(cuts["n"] if cuts else 0), bridges=(cuts["bridges"] if cuts else 0), **prof["stats"])


# ================================================================ salida
def geom_to_svg(geom):
    minx, miny, maxx, maxy = geom.bounds
    pad = 1.0
    w, h = maxx - minx + 2 * pad, maxy - miny + 2 * pad
    d = []
    for pg in polys_of(geom):
        for ring in [pg.exterior, *pg.interiors]:
            pts = " L".join(f"{x - minx + pad:.3f},{maxy - y + pad:.3f}" for x, y in ring.coords)
            d.append(f"M{pts} Z")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.2f}mm" height="{h:.2f}mm" '
            f'viewBox="0 0 {w:.3f} {h:.3f}"><path fill-rule="evenodd" fill="#000" d="{" ".join(d)}"/></svg>')


def parse_params(form):
    g = form.get

    def num(key, default, lo, hi):
        try:
            v = float(g(key, default))
        except ValueError:
            raise ValueError(f"Valor inválido en {key}")
        return min(max(v, lo), hi)

    p = dict(
        tipo=g("tipo", "sombra"),
        shape=g("shape", "circulo"),
        size=num("size", 100, 30, 300),
        frame=num("frame", 4, 1, 40),
        # litofanía
        lt_min=num("lt_min", 0.8, 0.3, 6.0),
        lt_max=num("lt_max", 3.2, 1.5, 15.0),
        lt_chan=g("lt_chan", "lum"),
        rl_vol=num("rl_vol", 40, 0, 100),
        rl_det=num("rl_det", 30, 0, 100),
        lt_gamma=num("lt_gamma", 1.0, 0.4, 2.5),
        lt_blur=int(num("lt_blur", 1, 0, 5)),
        lt_res=num("lt_res", 0.3, 0.15, 0.8),
        lt_fit=g("lt_fit", "cubrir"),
        lt_auto=g("lt_auto", "1") in ("1", "true", "on"),
        lt_mirror=g("lt_mirror", "0") in ("1", "true", "on"),
        lt_geom=g("lt_geom", "plano"),
        lt_h=num("lt_h", 0, 0, 300),
        lt_contrast=num("lt_contrast", 0, -50, 100),
        lt_bright=num("lt_bright", 0, -50, 50),
        lt_inv=g("lt_inv", "0") in ("1", "true", "on"),
        lt_arc=num("lt_arc", 180, 40, 360),
        lt_lat=num("lt_lat", 120, 40, 170),
        lt_side=g("lt_side", "afuera"),
        lt_zoom=num("lt_zoom", 100, 30, 250),
        lt_pad=g("lt_pad", "oscuro"),
        lt_rot=int(num("lt_rot", 0, -180, 180)),
        lt_diam=num("lt_diam", 0, 0, 400),
        lt_ledh=num("lt_ledh", 0, 0, 300),
        lt_cable=num("lt_cable", 5, 0, 10),
        lt_dx=num("lt_dx", 0, -100, 100),
        lt_dy=num("lt_dy", 0, -100, 100),
        lt_rep=int(num("lt_rep", 0, 0, 8)),
        lt_bg=g("lt_bg", "foto"),
        lt_open=g("lt_open", "arriba"),
        lt_top=g("lt_top", "abierta"),
        lt_hang=g("lt_hang", "0") in ("1", "true", "on"),
        lt_hole=num("lt_hole", 4, 3, 8),
        lt_stand=g("lt_stand", "1") in ("1", "true", "on"),
        lt_dist=num("lt_dist", 50, 25, 150),
        lt_dup=g("lt_dup", "0") in ("1", "true", "on"),
        lt_lid=g("lt_lid", "con"),
        lt_led=num("lt_led", 20, 8, 45),
        lamp_h=num("lamp_h", 120, 40, 300),
        wall=num("wall", 1.6, 1.0, 4.0),
        floor=num("floor", 2.0, 1.0, 6.0),
        rim=num("rim", 6.0, 2.0, 40.0),
        layout=g("layout", "panoramica"),
        span=num("span", 0, 0, 100),
        repeats=int(num("repeats", 0, 0, 12)),
        mirror=g("mirror", "1") in ("1", "true", "on"),
        line=num("line", 1.0, 0.0, 4.0),
        detail=num("detail", 60, 0, 100),
        blur=int(num("blur", 2, 1, 8)),
        # lámpara de sombra
        sm_method=g("sm_method", "umbral"),
        sm_thr=int(num("sm_thr", 0, 0, 254)),
        sm_inv=g("sm_inv", "0") in ("1", "true", "on"),
        sm_size=num("sm_size", 300, 100, 1200),
        sm_dx=num("sm_dx", 0, -45, 45),
        sm_dy=num("sm_dy", 0, -45, 45),
        sm_mode=g("sm_mode", "envolvente"),
        sm_holes=g("sm_holes", "1") in ("1", "true", "on"),
        sm_auto=g("sm_auto", "1") in ("1", "true", "on"),
        sm_lines=num("sm_lines", 60, 0, 100),
        sm_cut=num("sm_cut", 0.6, 0, 1.5),
        light_h=num("light_h", 50, 30, 150),
        led_d=num("led_d", 20, 8, 45),
        plate=num("plate", 3.0, 1.5, 6.0),
        hang=g("hang", "1") in ("1", "true", "on"),
    )
    if p["shape"] not in SHAPES:
        raise ValueError("Forma inválida")
    if p["tipo"] not in ("lampara", "litofania", "sombra", "bajorrelieve"):
        raise ValueError("Tipo inválido")
    if p["lt_chan"] not in ("lum", "rojo", "verde", "azul"):
        raise ValueError("Canal de color inválido")
    p["lt_mode"] = "luz"
    p["_depth"] = None
    if p["tipo"] == "bajorrelieve":   # mismo motor que la litofanía, pero la altura sale de la profundidad
        p["tipo"], p["lt_mode"] = "litofania", "relieve"
        df = request.files.get("depth")
        p["_depth"] = df.read() if df else None
        p["_depth"] = p["_depth"] or None
    if p["lt_geom"] not in ("plano", "cilindro", "esfera", "cuadrado", "cubo") or p["lt_lid"] not in ("con", "sin") or p["lt_side"] not in ("afuera", "adentro") or p["lt_pad"] not in ("oscuro", "claro") \
            or p["lt_top"] not in ("abierta", "tapa", "cerrada") or p["lt_bg"] not in ("foto", "opaco") \
            or p["lt_open"] not in ("arriba", "abajo"):
        raise ValueError("Opción de litofanía inválida")
    if p["lt_fit"] not in ("cubrir", "entera", "estirar"):
        raise ValueError("Ajuste de foto inválido")
    if p["lt_max"] < p["lt_min"] + 0.4:
        raise ValueError("El espesor máximo tiene que ser al menos 0,4 mm mayor que el mínimo.")
    if p["sm_method"] not in ("umbral", "grabcut") or p["sm_mode"] not in ("envolvente", "visible"):
        raise ValueError("Opción inválida")
    if p["layout"] not in ("panoramica", "repetida"):
        raise ValueError("Disposición inválida")
    p["frame"] = min(p["frame"], p["size"] / 4)
    return p


def get_files():
    fs = [f.read() for f in request.files.getlist("image")[:6]]
    fs = [x for x in fs if x]
    if not fs:
        raise ValueError("Falta la imagen")
    return fs


def get_file():
    return get_files()[0]


def files_or(data):
    return data if isinstance(data, list) else [data]


def build(data, p):
    if p["tipo"] == "sombra":
        return build_shadow_lamp(data, p)
    if p["tipo"] == "litofania":
        return build_litho(files_or(data), p)
    return build_lamp(data, p)


@app.errorhandler(413)
def too_big(_):
    return jsonify(error="Las fotos pesan demasiado en total (máximo 120 MB)."), 413


@app.route("/")
def index():
    return render_template("index.html", shapes=SHAPES, version=VERSION)


@app.route("/api/stl", methods=["POST"])
def stl():
    try:
        p = parse_params(request.form)
        mesh, _, info = build(get_files() if p["tipo"] == "litofania" else get_file(), p)
        stats = dict(tris=int(len(mesh.faces)), watertight=bool(mesh.is_watertight),
                     dims=[round(float(x), 1) for x in mesh.extents], **info)
        return Response(mesh.export(file_type="stl"), mimetype="model/stl",
                        headers={"X-Stats": json.dumps(stats)})
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.route("/api/shadow", methods=["POST"])
def shadow():
    """Vista previa rápida (sin 3D): silueta pedida vs. sombra que dará la lámpara."""
    try:
        p = parse_params(request.form)
        if p["tipo"] != "sombra":
            raise ValueError("Solo para la lámpara de sombra")
        return jsonify(shadow_preview(shadow_profile(get_file(), p), p))
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.route("/api/litho", methods=["POST"])
def litho():
    """Simulación a contraluz de la litofanía (PNG)."""
    try:
        p = parse_params(request.form)
        if p["tipo"] != "litofania":
            raise ValueError("Solo para la litofanía")
        return Response(litho_preview_png(get_files(), p), mimetype="image/png")
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.route("/api/svg", methods=["POST"])
def svg():
    """SVG del dibujo (líneas con puentes, o la silueta en modo sombra) para otros generadores."""
    try:
        p = parse_params(request.form)
        if p["tipo"] == "litofania":
            raise ValueError("La litofanía no usa SVG")
        _, art, _ = build(get_file(), p)
        return Response(geom_to_svg(art), mimetype="image/svg+xml",
                        headers={"Content-Disposition": "attachment; filename=lineart.svg"})
    except Exception as e:
        return jsonify(error=str(e)), 400


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
