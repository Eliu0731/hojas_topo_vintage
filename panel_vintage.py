"""Panel interactivo (ipywidgets) para Colab: elegir una de las hojas topográficas del catálogo, ajustar vista, luz, relieve, capas y créditos, y generar su mapa 3D.

    import panel_vintage as pv
    pv.mostrar()
"""
import os, time, traceback
import vintage as vt

CAMPOS = [  # (clave, etiqueta, ayuda)
    ("elaboracion", "Elaboración", "Quién hizo el mapa. Ej.: @Tu Nombre"),
    ("inspirado", "Diseño inspirado en", "Opcional; vacío = se omite"),
    ("mapa", "Mapa", "Fuente de la hoja impresa"),
    ("dem", "Relieve", "Fuente del modelo de elevación"),
    ("render", "Render", "Programa de render; vacío = se omite"),
    ("nota", "Nota", "Texto final del pie; vacío = sin nota"),
]


def _nombre_gpu():
    import subprocess
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], capture_output=True, text=True, timeout=20)
        return (r.stdout.strip().splitlines() or [None])[0] if r.returncode == 0 else None
    except Exception:
        return None


def mostrar(carpeta="salidas_vintage"):
    import ipywidgets as W
    from IPython.display import display, Image as IPImage, clear_output
    gpu_nombre = _nombre_gpu(); estado = dict(blender=None); todas = vt.hojas()
    ancho = W.Layout(width="620px"); est = {"description_width": "170px"}; est2 = {"description_width": "120px"}

    # ---------------- créditos ----------------
    cw = {k: W.Text(value=vt.CREDITOS_BASE[k], description=lab, placeholder=ayuda, layout=ancho, style=est) for k, lab, ayuda in CAMPOS}
    vista = W.HTML()

    def valores(): return {k: w.value for k, w in cw.items()}

    def actualizar(_=None):
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;")
        vista.value = f"<div style='font:12px sans-serif;color:#333;border:1px solid #ccc;padding:6px;margin-top:4px;max-width:620px'><b>Vista previa:</b> {esc(vt.armar_pie(valores()))}</div>"
    for w in cw.values(): w.observe(actualizar, names="value")
    b_reset = W.Button(description="Restablecer créditos", icon="undo", layout=W.Layout(width="200px"))

    def reset(_):
        for k, w in cw.items(): w.value = vt.CREDITOS_BASE[k]
    b_reset.on_click(reset); actualizar()
    panel_cred = W.VBox([W.HTML("<h3>Créditos</h3><div style='font:12px sans-serif;color:#555'>Edita los textos; se aplican al siguiente mapa. Si activas capas, el pie añade "
                                "solo las fuentes de las que se dibujaron (GeoNames / OpenStreetMap).</div>")] + [cw[k] for k, _, _ in CAMPOS] + [vista, b_reset])

    # ---------------- generación ----------------
    t_filtro = W.Text(value="", description="Buscar hoja", placeholder="nombre o código (p. ej. Bonao, 6172)", layout=W.Layout(width="420px"), style=est2)
    opciones = lambda f: [(vt.etiqueta(h), i) for i, h in enumerate(todas) if not f or f.lower() in vt.etiqueta(h).lower() or vt.cat._norm(f) in vt.cat._norm(vt.etiqueta(h))]
    dd_hoja = W.Dropdown(options=opciones(""), description=f"Hoja ({len(todas)})", layout=W.Layout(width="520px"), style=est2)
    for i, h in enumerate(todas):
        if h["nombre"] == "Bonao": dd_hoja.value = i
    t_filtro.observe(lambda c: setattr(dd_hoja, "options", opciones(c["new"]) or opciones("")), names="value")
    dd_cal = W.Dropdown(options=list(vt.CALIDAD), value=list(vt.CALIDAD)[0], description="Calidad", layout=W.Layout(width="420px"), style=est2)
    dd_dem = W.Dropdown(options=[("GEM-15 de Google (15 m)", "gem15"), ("Copernicus GLO-30 (30 m)", "cop30")], value="gem15", description="Relieve (DEM)", layout=W.Layout(width="420px"), style=est2)
    sl_incl = W.IntSlider(value=50, min=0, max=70, step=5, description="Inclinación °", layout=W.Layout(width="420px"), style=est2)
    html_incl = W.HTML("<span style='font:12px sans-serif;color:#555'>0 = vista cenital; 50 = oblicua; 65-70 = casi de frente.</span>")
    sl_az = W.IntSlider(value=300, min=0, max=360, step=15, description="Luz (azimut °)", layout=W.Layout(width="420px"), style=est2)
    sl_el = W.IntSlider(value=40, min=10, max=70, step=5, description="Luz (altura °)", layout=W.Layout(width="420px"), style=est2)
    sl_ex = W.FloatSlider(value=0.0, min=0.0, max=8.0, step=0.5, description="Exageración", readout_format=".1f", layout=W.Layout(width="420px"), style=est2)
    html_ex = W.HTML("<span style='font:12px sans-serif;color:#555'>0 = automática según el relieve de la hoja (×1,5 a ×6).</span>")
    sl_at = W.IntSlider(value=70, min=0, max=100, step=5, description="Atenuar sombreado (%)", layout=W.Layout(width="420px"), style={"description_width": "150px"})
    html_at = W.HTML("<span style='font:12px sans-serif;color:#555'>Aplana el sombreado/tinte de relieve impreso en la hoja para que mande el 3D. 0 = hoja tal cual.</span>")
    cb_al = W.Checkbox(value=True, description="Alinear hoja y relieve con el agua impresa (ríos, embalses)", indent=False, layout=W.Layout(width="520px"))
    dd_fondo = W.Dropdown(options=list(vt.FONDOS), value="papel", description="Fondo", layout=W.Layout(width="420px"), style=est2)
    t_tit = W.Text(value="", description="Título", placeholder="vacío = nombre de la hoja", layout=W.Layout(width="520px"), style=est2)
    t_sub = W.Text(value="", description="Subtítulo", placeholder="vacío = «Hoja … · 1:50 000 · edición …»", layout=W.Layout(width="520px"), style=est2)
    cb_gpu = W.Checkbox(value=True, description="Usar GPU si hay", indent=False)
    html_gpu = W.HTML(value=(f"<span style='font:12px sans-serif;color:#2a7'>GPU detectada: {gpu_nombre}</span>" if gpu_nombre else
                             "<span style='font:12px sans-serif;color:#a60'>Sin GPU (Entorno de ejecución → Cambiar tipo de entorno → GPU T4): el render irá por CPU, más lento.</span>"))
    cb_desc = W.Checkbox(value=True, description="Descargar al terminar", indent=False)
    cb_pueblos = W.Checkbox(value=False, description="Pueblos", indent=False); cb_picos = W.Checkbox(value=False, description="Picos", indent=False)
    cb_montanas = W.Checkbox(value=False, description="Montañas", indent=False); cb_rios = W.Checkbox(value=False, description="Ríos", indent=False)
    capas_lbl = W.HTML("<span style='font:12px sans-serif;color:#555'>Capas opcionales, dibujadas sobre la hoja (GeoNames / OpenStreetMap); la hoja ya trae sus propios nombres:</span>")
    _sl = lambda d: W.IntSlider(value=100, min=40, max=250, step=10, description=d, layout=W.Layout(width="290px"), style={"description_width": "90px"})
    sl_tp, sl_tk, sl_tm = _sl("Pueblos (%)"), _sl("Picos (%)"), _sl("Montañas (%)")

    def _act(_=None): sl_tp.disabled = not cb_pueblos.value; sl_tk.disabled = not cb_picos.value; sl_tm.disabled = not cb_montanas.value
    for _cb in (cb_pueblos, cb_picos, cb_montanas): _cb.observe(_act, names="value")
    _act()
    b_gen = W.Button(description="Generar mapa", button_style="primary", icon="map", layout=W.Layout(width="200px"))
    barra = W.FloatProgress(value=0, min=0, max=1, description="Progreso", bar_style="info", layout=W.Layout(width="520px"), style=est2)
    etq = W.HTML("<span style='font:12px sans-serif;color:#555'>En espera</span>")

    def prog(f, t=""):
        barra.value = max(0.0, min(1.0, f)); etq.value = f"<span style='font:12px sans-serif;color:#333'><b>{int(barra.value * 100)} %</b> · {t}</span>"
    out = W.Output()
    hist = W.Dropdown(options=[], description="Ya generados", layout=W.Layout(width="520px"), style=est2)
    b_redesc = W.Button(description="Descargar", icon="download", layout=W.Layout(width="130px"))

    def descargar(arch):
        try:
            from google.colab import files
            for a in arch:
                if os.path.exists(a): files.download(a)
        except ImportError: print("(fuera de Colab: los archivos quedan en", os.path.abspath(carpeta), ")")

    def refrescar_hist():
        hist.options = sorted(f for f in os.listdir(carpeta) if f.endswith((".png", ".jpg"))) if os.path.isdir(carpeta) else []
    refrescar_hist()

    def al_elegir(c):
        if c["new"]:
            with out: clear_output(wait=True); display(IPImage(filename=os.path.join(carpeta, c["new"]), width=900))
    hist.observe(al_elegir, names="value")
    b_redesc.on_click(lambda _: descargar([os.path.join(carpeta, hist.value)]) if hist.value else None)

    def generar(_):
        b_gen.disabled = True; barra.bar_style = "info"; prog(0.0, "Preparando…")
        with out:
            clear_output(wait=True)
            try:
                h = todas[dd_hoja.value]; t0 = time.time()
                if estado["blender"] is None and not vt.shutil.which("blender") and not os.environ.get("BLENDER"):
                    prog(0.01, "Instalando Blender (solo la primera vez)…"); estado["blender"] = vt.instalar_blender()
                tam = dict(pueblos=sl_tp.value / 100, picos=sl_tk.value / 100, montanas=sl_tm.value / 100)
                sal = vt.generar_hoja(h, os.path.join(carpeta, vt._slug(h) + ".jpg"), dd_cal.value, sl_incl.value, sl_az.value, sl_el.value, sl_ex.value or None, sl_at.value / 100,
                                      dd_dem.value, cb_al.value, dd_fondo.value, t_tit.value or None, t_sub.value or None, valores(),
                                      pueblos=8 if cb_pueblos.value else 0, picos=8 if cb_picos.value else 0, montanas=3 if cb_montanas.value else 0, rios=cb_rios.value,
                                      tam_rotulos=tam, gpu=cb_gpu.value and bool(gpu_nombre), blender=estado["blender"], progreso=prog)
                barra.bar_style = "success"; prog(1.0, f"Listo en {time.time() - t0:.0f} s: {sal}")
                refrescar_hist(); display(IPImage(filename=sal, width=900))
                if cb_desc.value: descargar([sal])
            except SystemExit as e:
                barra.bar_style = "danger"; print(e)
            except Exception:
                barra.bar_style = "danger"; traceback.print_exc()
            finally:
                b_gen.disabled = False

    b_gen.on_click(generar)
    panel_gen = W.VBox([t_filtro, dd_hoja, dd_cal, dd_dem, sl_incl, html_incl, sl_az, sl_el, sl_ex, html_ex, sl_at, html_at, cb_al, dd_fondo, t_tit, t_sub,
                        capas_lbl, W.HBox([cb_pueblos, cb_picos, cb_montanas, cb_rios]), W.HBox([sl_tp, sl_tk]), sl_tm, W.HBox([cb_gpu, cb_desc]), html_gpu,
                        b_gen, barra, etq, W.HBox([hist, b_redesc]), out])
    tab = W.Tab(children=[panel_gen, panel_cred]); tab.set_title(0, "Generar"); tab.set_title(1, "Créditos")
    display(tab); return tab
