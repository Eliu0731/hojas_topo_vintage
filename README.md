# Hojas topográficas antiguas en 3D · República Dominicana

[![Abrir en Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Eliu0731/hojas_topo_vintage/blob/main/hojas_topo_vintage_colab.ipynb)

Las **121 hojas topográficas 1:50 000** de la serie E733 (NIMA/DMA, Biblioteca PCL de la Universidad de Texas) montadas sobre el relieve en 3D con Blender (Cycles), con cámara inclinada, sombras y fondo de papel. Diseño inspirado en [3d-vintage-topo-maps](https://github.com/milos-agathon/3d-vintage-topo-maps) de Milos Popovic.

| Bonao (6172 IV) | Jarabacoa (6073 II) |
|---|---|
| ![Bonao](ejemplos/bonao.jpg) | ![Jarabacoa](ejemplos/jarabacoa.jpg) |

## Cómo se usa

**Colab (panel):** botón de arriba, ejecutar las dos celdas. El panel trae la lista de las 121 hojas (con buscador), calidad, inclinación, luz, exageración del relieve, atenuación del sombreado impreso, fondo, título/subtítulo y una pestaña de **créditos** editables. Capas opcionales: **pueblos, picos, montañas y ríos** (cada una con su tamaño de rótulo).

**Python / terminal:**
```bash
pip install -r requirements.txt
python vintage.py --listar                         # las 121 hojas
python vintage.py Bonao --calidad buena            # por nombre
python vintage.py "6172 IV" --inclinacion 62 --azimut 285 --elevacion 24
python vintage.py Jarabacoa --pueblos 8 --picos 8 --montanas 3 --rios
```
```python
import vintage
vintage.generar_hoja("Bonao", calidad="borrador (1400 px, 12 muestras)", inclinacion=50, atenuar=0.7)
```
Necesita Blender 4.2 (en Colab el panel lo descarga solo; en local: variable `BLENDER`, `blender` en el PATH o `vintage.instalar_blender()`).

## Qué hace, paso a paso
1. Baja el GeoPDF de la hoja y lo georreferencia con los puntos de registro del propio PDF. **El datum se lee del PDF**: `NAS` = NAD27 (se aplica +towgs84=-3,142,183); cualquier otro código (`WGE`, `WE`, `NAR`…) se trata como WGS84. *(Bonao, ed. 2-NIMA, declara `WE` y se imprime «NAD 83 / WGS 84».)*
2. Lee el DEM **GEM-15 de Google** (15 m) de la zona; si no está disponible usa Copernicus GLO-30 (30 m).
3. **Alinea hoja y DEM**: busca el desplazamiento (±300 m) que deja el agua impresa (ríos, embalses azules) en los valles del DEM; solo se aplica si mejora de forma clara. Si la hoja casi no tiene agua azul, no se aplica ningún desfase.
4. **Atenúa el sombreado impreso** (la variación de luminosidad de media escala de la hoja) para que mande el sombreado del 3D, conservando el trazo fino, textos y curvas.
5. Construye la malla (15 m), la cubre con la hoja y renderiza en Blender; añade título, subtítulo y créditos.

## Límites conocidos
- En hojas de 1988 (datum NAD27) la transformación nominal puede dejar un desfase de decenas de metros respecto al DEM; el paso 3 lo corrige solo cuando hay agua impresa suficiente.
- Las capas de **ríos** usan OpenStreetMap (Overpass) y se omiten solas si no hay respuesta; pueblos, picos y montañas vienen de GeoNames. La hoja ya trae sus propios nombres, por eso las capas están apagadas por defecto.
- Las hojas llevan la marca «Limited distribution»: revisa los términos de la Biblioteca PCL antes de publicar los mapas.
- El render en CPU tarda unos 1-3 minutos en calidad borrador; con GPU (T4 en Colab) mucho menos.

## Créditos y datos
Hojas: Biblioteca PCL (Univ. de Texas), serie E733 NIMA/DMA · Relieve: GEM-15 DTM © Google (CC BY 4.0), Copernicus GLO-30 · Pueblos/picos/montañas: GeoNames · Ríos: © OpenStreetMap · Fuente Fira Sans (OFL).
