"""Dashboard de observabilidad del agente MicroLogist.   Uso: streamlit run dashboard/app.py

Lee datos/logs/eventos.jsonl (trazas) y datos/logs/resultados.jsonl (evaluación por escenario).
"""
import json
import os
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

LOGS = Path(os.environ.get("AGENTE_DATOS", "datos")) / "logs"
# paleta categórica validada (orden fijo) y colores de estado
SERIE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
BIEN, ALERTA, GRAVE, CRITICO = "#0aac23", "#fbb315", "#f18a59", "#dc3c3d"
COLOR_NODO = dict(zip(["recuperar", "planificar", "ejecutar", "herramientas", "revisar"], SERIE))
COLOR_TIPO = {"nodo": SERIE[0], "llm": SERIE[1], "herramienta": SERIE[2]}

st.set_page_config(page_title="Observabilidad · Agente MicroLogist", layout="wide")


@st.cache_data(ttl=10)
def leer(nombre):
    ruta = LOGS / nombre
    if not ruta.exists():
        return pd.DataFrame()
    with ruta.open(encoding="utf-8") as f:
        return pd.DataFrame([json.loads(l) for l in f if l.strip()])


def grafico(fig, alto=340):
    fig.update_layout(template="plotly_white", height=alto, margin=dict(l=10, r=10, t=40, b=10),
                      legend=dict(orientation="h", y=-0.2), font=dict(size=13))
    st.plotly_chart(fig, use_container_width=True)


def p95(s):
    return s.quantile(0.95)


eventos, resultados = leer("eventos.jsonl"), leer("resultados.jsonl")
if eventos.empty:
    st.error(f"No hay trazas en {LOGS}. Ejecuta `python -m evaluacion.correr` o usa `python main.py`.")
    st.stop()

# ---------------------------------------------------------------- filtros
st.sidebar.title("Filtros")
corridas = sorted(eventos["corrida"].unique(), reverse=True)
elegidas = st.sidebar.multiselect("Corrida", corridas, default=corridas[:1])
escenarios = sorted(eventos["escenario"].unique())
esc_elegidos = st.sidebar.multiselect("Escenario", escenarios, default=escenarios)
solo_principal = st.sidebar.checkbox("Excluir turnos de preparación (previos)", value=True)
st.sidebar.markdown("**Costo estimado (USD por millón de tokens)**")
precio_in = st.sidebar.number_input("Entrada", value=0.30, step=0.05)
precio_out = st.sidebar.number_input("Salida", value=2.50, step=0.10)
slo_ms = st.sidebar.number_input("Objetivo de latencia por turno (ms)", value=15000, step=1000)

ev = eventos[eventos["corrida"].isin(elegidas) & eventos["escenario"].isin(esc_elegidos)]
if solo_principal and "paso_previo" in ev:
    ev = ev[ev["paso_previo"] != True]  # noqa: E712
res = resultados[resultados["corrida"].isin(elegidas) & resultados["escenario"].isin(esc_elegidos)] \
    if not resultados.empty else resultados
turnos, nodos = ev[ev.tipo == "turno"], ev[ev.tipo == "nodo"]
llms, tools = ev[ev.tipo == "llm"], ev[ev.tipo == "herramienta"]

st.title("Observabilidad del agente MicroLogist")
if any(str(c).startswith("sim-") for c in elegidas):
    st.warning("Incluye corridas con **modelo simulado**: datos sintéticos para probar la instrumentación, "
               "no el desempeño real del agente.")
st.caption(f"{len(turnos)} turnos · {len(llms)} llamadas al LLM · {len(tools)} herramientas · "
           f"corridas: {', '.join(elegidas)}")
if turnos.empty:
    st.info("Sin datos para los filtros elegidos.")
    st.stop()

# ---------------------------------------------------------------- KPIs
k = st.columns(4) + st.columns(4)
if not res.empty:
    k[0].metric("Éxito de tarea", f"{res.exito.mean():.0%}", help="Ejecuciones con acciones, informe y "
                "respuesta exactamente como lo esperado")
    k[1].metric("Precisión", f"{res.precision.mean():.2f}", help="Acciones correctas / acciones hechas")
    k[2].metric("Recall", f"{res.recall.mean():.2f}", help="Acciones correctas / acciones esperadas")
    consist = res.groupby("escenario")["firma"].agg(lambda s: s.value_counts(normalize=True).iloc[0])
    k[3].metric("Consistencia", f"{consist.mean():.0%}", help="Promedio por escenario de la proporción de "
                "ejecuciones con el mismo conjunto de acciones (la más frecuente)")
err_turno = (turnos.n_llm_error > 0) | turnos.error.notna()
k[4].metric("Turnos con error de LLM", f"{err_turno.mean():.0%}")
k[5].metric("Latencia p50 / p95", f"{turnos.dur_ms.median() / 1000:.1f} / {p95(turnos.dur_ms) / 1000:.1f} s")
k[6].metric("Tokens por turno", f"{(turnos.tokens_in + turnos.tokens_out).mean():,.0f}")
k[7].metric("Turnos con respaldo", f"{turnos.respaldo.mean():.0%}")

t_cal, t_lat, t_err, t_rec, t_tra = st.tabs(
    ["Precisión y consistencia", "Latencia", "Errores", "Recursos", "Explorador de trazas"])

# ---------------------------------------------------------------- calidad
with t_cal:
    if res.empty:
        st.info("Corre `python -m evaluacion.correr` para medir precisión y consistencia.")
    else:
        por_esc = res.groupby(["escenario", "nombre"]).agg(
            exito=("exito", "mean"), precision=("precision", "mean"), recall=("recall", "mean"),
            n=("exito", "size")).reset_index()
        por_esc["consistencia"] = por_esc.escenario.map(consist)
        largo = por_esc.melt(id_vars=["escenario", "nombre"], value_vars=["exito", "precision", "recall",
                                                                         "consistencia"], var_name="métrica")
        c1, c2 = st.columns([3, 2])
        with c1:
            fig = px.bar(largo, x="escenario", y="value", color="métrica", barmode="group",
                         color_discrete_sequence=SERIE, hover_data=["nombre"],
                         labels={"value": "proporción", "escenario": ""},
                         title="Calidad por escenario")
            fig.update_yaxes(range=[0, 1.05], tickformat=".0%")
            grafico(fig, 380)
        with c2:
            mapa = res.pivot_table(index=["escenario", "variante"], columns="repeticion", values="exito",
                                   aggfunc="mean").astype(float)
            fig = go.Figure(go.Heatmap(
                z=mapa.values, x=[f"rep {c}" for c in mapa.columns],
                y=[f"{e} · v{v}" for e, v in mapa.index], zmin=0, zmax=1,
                colorscale=[[0, CRITICO], [1, BIEN]], showscale=False, xgap=2, ygap=2,
                hovertemplate="%{y} %{x}: %{z:.0%}<extra></extra>"))
            fig.update_yaxes(autorange="reversed")
            fig.update_layout(title="Éxito por variante y repetición (verde = OK)")
            grafico(fig, 380)
        st.markdown("**Ejecuciones que no lograron el resultado esperado**")
        fallas = res[~res.exito][["escenario", "variante", "repeticion", "texto", "precision", "recall",
                                  "respuesta_ok", "planes", "acciones", "error"]]
        st.dataframe(fallas, use_container_width=True, hide_index=True)
        st.markdown("**Firmas de acciones por escenario** (cada fila distinta = un comportamiento distinto)")
        firmas = res.groupby(["escenario", "firma"]).size().reset_index(name="veces")
        st.dataframe(firmas, use_container_width=True, hide_index=True)

# ---------------------------------------------------------------- latencia
with t_lat:
    c1, c2 = st.columns(2)
    with c1:
        fig = px.box(nodos, x="nodo", y="dur_ms", color="nodo", color_discrete_map=COLOR_NODO, points="outliers",
                     category_orders={"nodo": list(COLOR_NODO)}, title="Duración por nodo del grafo (ms)",
                     labels={"dur_ms": "ms", "nodo": ""})
        fig.update_layout(showlegend=False)
        grafico(fig)
    with c2:
        fig = px.box(llms[llms.error.isna()], x="rol", y="dur_ms", color="modelo", color_discrete_sequence=SERIE,
                     title="Latencia de cada llamada al LLM por rol y modelo (ms)",
                     labels={"dur_ms": "ms", "rol": ""})
        grafico(fig)
    c1, c2 = st.columns(2)
    with c1:
        # desglose: tiempo en LLM vs herramientas vs resto, por escenario
        def desglose(g):
            trazas = g.traza.unique()
            total = turnos[turnos.traza.isin(trazas)].dur_ms.sum()
            llm = llms[llms.traza.isin(trazas)].dur_ms.sum()
            her = tools[tools.traza.isin(trazas)].dur_ms.sum()
            n = len(trazas)
            return pd.Series({"LLM (incluye reintentos)": llm / n, "Herramientas": her / n,
                              "Orquestación y esperas": max(total - llm - her, 0) / n})
        d = turnos.groupby("escenario").apply(desglose, include_groups=False).reset_index().melt(
            id_vars="escenario", var_name="componente", value_name="ms")
        fig = px.bar(d, x="escenario", y="ms", color="componente", color_discrete_sequence=SERIE,
                     title="¿Dónde se va el tiempo? Promedio por turno (ms)", labels={"escenario": ""})
        grafico(fig)
    with c2:
        fig = px.scatter(turnos, x="tokens_in", y="dur_ms", color="escenario", color_discrete_sequence=SERIE,
                         hover_data=["traza", "planes", "n_llm"], title="Latencia del turno vs. tokens de entrada",
                         labels={"dur_ms": "ms", "tokens_in": "tokens de entrada"})
        fig.add_hline(y=slo_ms, line_dash="dot", line_color=CRITICO, annotation_text="objetivo")
        grafico(fig)
    lat = turnos.groupby("escenario").dur_ms.agg(["count", "median", p95, "max"]).round(0)
    lat.columns = ["turnos", "p50 ms", "p95 ms", "máx ms"]
    lat["sobre objetivo"] = turnos.groupby("escenario").dur_ms.apply(lambda s: (s > slo_ms).mean()).map("{:.0%}".format)
    st.dataframe(lat, use_container_width=True)

# ---------------------------------------------------------------- errores
with t_err:
    errores_llm = llms[llms.error.notna()].copy()
    errores_llm["clase"] = errores_llm.error.astype(str).str.extract(r"(\b4\d\d\b|\b5\d\d\b)")[0].map(
        {"429": "LLM: límite de cuota (429)", "503": "LLM: proveedor no disponible (503)"}).fillna("LLM: otro")
    t = tools[tools.resultado != "ok"].copy()
    t["clase"] = "Herramienta: " + t.resultado
    conteo = pd.concat([errores_llm[["clase", "escenario"]], t[["clase", "escenario"]]])
    replan = turnos[turnos.planes > 1]
    c1, c2 = st.columns(2)
    with c1:
        resumen = conteo.clase.value_counts().rename_axis("clase").reset_index(name="eventos")
        resumen = pd.concat([resumen, pd.DataFrame([
            {"clase": "Replanificación", "eventos": int((turnos.planes - 1).clip(lower=0).sum())},
            {"clase": "Cambio a modelo de respaldo", "eventos": int(turnos.respaldo.sum())},
            {"clase": "Alerta de inyección (turno en solo lectura)",
             "eventos": int(turnos.get("alerta_inyeccion", pd.Series(dtype=bool)).fillna(False).sum())}])])
        fig = px.bar(resumen.sort_values("eventos"), x="eventos", y="clase", orientation="h",
                     title="Eventos anómalos (conteo)", color_discrete_sequence=[SERIE[0]], labels={"clase": ""})
        grafico(fig)
    with c2:
        if not conteo.empty:
            fig = px.histogram(conteo, x="escenario", color="clase", color_discrete_sequence=SERIE,
                               title="Errores y rechazos por escenario", labels={"escenario": ""})
            grafico(fig)
    st.markdown("**Rechazos de herramientas** (la herramienta o el control de permisos impidió la acción)")
    st.dataframe(t[["ts", "escenario", "traza", "herramienta", "resultado", "detalle"]],
                 use_container_width=True, hide_index=True)
    st.markdown("**Errores del LLM**")
    st.dataframe(errores_llm[["ts", "escenario", "traza", "rol", "modelo", "dur_ms", "error"]],
                 use_container_width=True, hide_index=True)

# ---------------------------------------------------------------- recursos
with t_rec:
    c1, c2 = st.columns(2)
    with c1:
        tok = llms.groupby("rol")[["tokens_in", "tokens_out"]].sum().reset_index().melt(
            id_vars="rol", var_name="tipo", value_name="tokens")
        fig = px.bar(tok, x="rol", y="tokens", color="tipo", color_discrete_sequence=SERIE,
                     title="Tokens totales por rol del LLM", labels={"rol": ""})
        grafico(fig)
    with c2:
        costo = turnos.assign(usd=(turnos.tokens_in * precio_in + turnos.tokens_out * precio_out) / 1e6)
        c = costo.groupby("escenario").usd.mean().reset_index()
        fig = px.bar(c, x="escenario", y="usd", title="Costo estimado promedio por turno (USD)",
                     color_discrete_sequence=[SERIE[1]], labels={"escenario": ""})
        grafico(fig)
        st.caption(f"Proyección: 1.000 turnos/día ≈ USD {costo.usd.mean() * 1000 * 30:,.2f} al mes "
                   "con los precios de la barra lateral.")
    c1, c2 = st.columns(2)
    with c1:
        fig = px.line(turnos.sort_values("ts"), x="ts", y="rss_mb", title="Memoria del proceso (RSS, MB)",
                      color_discrete_sequence=[SERIE[0]], labels={"ts": "", "rss_mb": "MB"}, markers=True)
        grafico(fig)
    with c2:
        fig = px.box(turnos, x="escenario", y="cpu_ms", title="CPU consumida por turno (ms)",
                     color_discrete_sequence=[SERIE[2]], labels={"escenario": "", "cpu_ms": "ms"})
        grafico(fig)
    fig = px.histogram(turnos, x="n_llm", color="escenario", color_discrete_sequence=SERIE, barmode="stack",
                       title="Llamadas al LLM por turno", labels={"n_llm": "llamadas"})
    grafico(fig, 300)

# ---------------------------------------------------------------- trazas
with t_tra:
    opciones = turnos.sort_values("ts", ascending=False)
    etiqueta = opciones.apply(lambda r: f"{r.traza} · {r.escenario} · {r.dur_ms / 1000:.1f}s · "
                                        f"{int(r.planes)} plan(es) · {r.mensaje[:50]}", axis=1)
    elegida = st.selectbox("Traza", opciones.traza, format_func=dict(zip(opciones.traza, etiqueta)).get)
    tr = ev[(ev.traza == elegida) & (ev.tipo != "turno")].copy()
    tr["nombre"] = tr.nodo.fillna("").where(tr.tipo == "nodo", "")
    if "rol" in tr:
        tr.loc[tr.tipo == "llm", "nombre"] = "LLM " + tr.rol + " (" + tr.modelo + ")"
    if "herramienta" in tr:
        tr.loc[tr.tipo == "herramienta", "nombre"] = tr.herramienta + " → " + tr.resultado
    tr["fin_ms"] = tr.inicio_ms + tr.dur_ms.clip(lower=1)
    tr = tr.sort_values("inicio_ms")
    tr["fila"] = tr.nombre + "  #" + tr.index.astype(str)
    fig = go.Figure()
    for tipo, g in tr.groupby("tipo"):
        fallo = g.error.notna() if "error" in g else False
        fig.add_bar(y=g.fila, x=g.dur_ms.clip(lower=1), base=g.inicio_ms,
                    orientation="h", name=tipo, marker_color=COLOR_TIPO[tipo],
                    marker_line_color=CRITICO, marker_line_width=[3 if f else 0 for f in fallo]
                    if hasattr(fallo, "__iter__") else 0,
                    hovertemplate="%{y}<br>inicio %{base:.0f} ms · dura %{x:.0f} ms<extra></extra>")
    fig.update_yaxes(categoryorder="array", categoryarray=list(tr.fila), autorange="reversed")
    fig.update_layout(title="Cascada de la traza (borde rojo = error)", xaxis_title="ms desde el inicio",
                      barmode="overlay")
    grafico(fig, max(320, 26 * len(tr)))
    resumen = turnos[turnos.traza == elegida].iloc[0]
    st.markdown(f"**Mensaje:** {resumen.mensaje}  \n**Respuesta:** {resumen.respuesta}")
    cols = [c for c in ["inicio_ms", "dur_ms", "tipo", "nodo", "rol", "modelo", "tokens_in", "tokens_out",
                        "herramienta", "args", "resultado", "detalle", "error"] if c in tr]
    st.dataframe(tr[cols], use_container_width=True, hide_index=True)
