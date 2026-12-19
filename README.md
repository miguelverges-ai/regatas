# Descartes de regatas

App web (también instalable en el móvil) para ver el ranking de regatas de vela con los descartes que quieras.

**Dirección:** https://miguelverges-ai.github.io/regatas/

## Cómo funciona
1. El inventario de regatas está en la hoja de Google (columna A: nombre; B, C y D: hasta 3 enlaces de resultados de la Federación Balear de Vela).
2. Cada 15 minutos, GitHub Actions (`.github/workflows/actualizar.yml`) ejecuta `tools/update.py`: lee la hoja, descarga los resultados y genera una página por regata y flota en `r/`, y la lista en `index.html`.
3. Si una regata tiene varios enlaces, se suman todas las pruebas en un único ranking (quien falta en una regata recibe DNC = inscritos + 1 en sus pruebas).

Para actualizar al momento: pestaña **Actions** > **Actualizar regatas** > **Run workflow**.

La hoja tiene que estar compartida como "Cualquier persona con el enlace: Lector".

## Ajustes
`config.json`: club a resaltar, id de la hoja y datos extra por regata (categorías de otro año, plazas de clasificación).
