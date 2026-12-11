"""
app.py — Dashboard de métricas del Bot Deltix.

Uso:
    streamlit run dashboard/app.py
    (desde la raíz del proyecto deltix/)
"""

import os
import json
import requests
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from io import StringIO
from pathlib import Path
from datetime import datetime, timedelta, date, timezone

# ── Configuración de página ───────────────────────────────────────────────────

st.set_page_config(
    page_title="Deltix — Métricas",
    page_icon="🦫",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Control de acceso ─────────────────────────────────────────────────────────

if not st.session_state.get("authenticated"):
    # Formulario: se envía tocando "Acceder" (cómodo en celular) o con Enter.
    # Además el código sólo se valida al enviar, así no aparece "incorrecto"
    # mientras se está escribiendo.
    with st.form("login_form"):
        _pwd = st.text_input("🔒 Código de acceso", type="password")
        _entrar = st.form_submit_button("Acceder", type="primary", use_container_width=True)

    if _entrar:
        if _pwd == "nomellamescapibara":
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            st.error("Código incorrecto.")
    st.stop()

# ── Paleta y estilos ──────────────────────────────────────────────────────────

# Colores distintos para cada funcionalidad
FEATURE_COLORS = {
    "🚢 Colectivas":    "#5a9e47",
    "🌤️ Clima":         "#3b9dc4",
    "🌊 Mareas":        "#1a6fa0",
    "📡 Hidrografía":   "#2eb8b8",
    "🌬️ WindGurú":      "#6baed6",
    "⚡ Clima/Mareas":  "#3b9dc4",   # histórico (tipo "quick" sin clasificar)
    "📅 Agenda":        "#e0a020",
    "😂 Memes":         "#c45a8a",
    "🤖 LLM":           "#9b5fc0",
    "🛒 Almaceneras":   "#3bbdaa",
    "💬 Social":        "#6b9e6b",
    "⚠️ LLM bloqueado": "#e07a30",
    "❌ LLM error":     "#c44040",
}

# Transparente para charts en dark mode
TRANSP = "rgba(0,0,0,0)"
GRID   = "rgba(255,255,255,0.07)"
TEXT   = "#c8e6c0"

# Estilos propios: viven en dashboard/estilos.css
st.markdown(
    f"<style>{(Path(__file__).parent / 'estilos.css').read_text(encoding='utf-8')}</style>",
    unsafe_allow_html=True,
)

# ── Rutas ─────────────────────────────────────────────────────────────────────

ROOT             = Path(__file__).parent.parent
CSV_PATH         = ROOT / "web_interactions.csv"
TG_CSV_PATH      = ROOT / "tg_interactions.csv"
CHAT_HIST_CSV    = ROOT / "chat_history_export.csv"
TIMESTAMP_FILE   = Path(__file__).parent / ".last_sync"
SYNC_LOG         = Path(__file__).parent / "sync.log"

# ── Carga de datos ────────────────────────────────────────────────────────────

IS_CLOUD = not CSV_PATH.exists()

# Los CSV de interacciones (web y Telegram) se escriben en hora argentina desde el
# 26/09/2026 (commit 5ad777a, hora_local.ahora()). Antes se escribian con la hora
# del server, que esta en UTC. Restarle 3 horas a todo corria tres horas los datos
# nuevos: solo se corrigen las filas viejas.
CSV_EN_HORA_ARGENTINA_DESDE = pd.Timestamp("2026-09-27")


def a_hora_argentina(ts):
    ts = pd.to_datetime(ts, errors="coerce")
    viejas = ts < CSV_EN_HORA_ARGENTINA_DESDE
    return ts.where(~viejas, ts - pd.Timedelta(hours=3))


@st.cache_data(ttl=3600)
def load_data(pa_token: str = "", pa_user: str = "facundol") -> pd.DataFrame:
    """Carga datos web. Puro: no llama a st.* para compatibilidad con st.cache_data."""
    if pa_token:
        url = (
            f"https://www.pythonanywhere.com/api/v0/user/{pa_user}"
            f"/files/path/home/{pa_user}/deltix/web_interactions.csv"
        )
        resp = requests.get(url, headers={"Authorization": f"Token {pa_token}"}, timeout=30)
        resp.raise_for_status()
        df = pd.read_csv(StringIO(resp.text), parse_dates=["timestamp"])
    else:
        df = pd.read_csv(str(CSV_PATH), parse_dates=["timestamp"])
    df["timestamp"] = a_hora_argentina(df["timestamp"])
    df["date"]    = df["timestamp"].dt.date
    df["hour"]    = df["timestamp"].dt.hour
    df["weekday"] = df["timestamp"].dt.day_name()
    df["source"]  = "web"
    return df

@st.cache_data(ttl=3600)
def load_user_experience(pa_token: str = "", pa_user: str = "facundol") -> pd.DataFrame:
    """Carga user_experience.csv con nombres de usuarios de Telegram."""
    try:
        if pa_token:
            url = (
                f"https://www.pythonanywhere.com/api/v0/user/{pa_user}"
                f"/files/path/home/{pa_user}/deltix/user_experience.csv"
            )
            resp = requests.get(url, headers={"Authorization": f"Token {pa_token}"}, timeout=30)
            if resp.status_code == 404:
                return pd.DataFrame(columns=["User ID", "Username", "First Name", "Last Name"])
            resp.raise_for_status()
            df = pd.read_csv(StringIO(resp.text))
        else:
            ue_path = ROOT / "user_experience.csv"
            if not ue_path.exists():
                return pd.DataFrame(columns=["User ID", "Username", "First Name", "Last Name"])
            df = pd.read_csv(str(ue_path))
        df["User ID"] = df["User ID"].astype(str)
        return df[["User ID", "Username", "First Name", "Last Name"]]
    except Exception as e:
        print(f"user_experience load error: {e}")
        return pd.DataFrame(columns=["User ID", "Username", "First Name", "Last Name"])

def _dedup_tg_logging(df: pd.DataFrame) -> pd.DataFrame:
    """Colapsa el triple-logging del bot de Telegram.

    Por un bug en main2.py (handlers envueltos varias veces), un mismo mensaje del
    usuario quedaba registrado 2-3 veces casi simultáneamente: el response_type real
    + filas "other". Agrupamos por usuario+mensaje+segundo y conservamos una sola fila,
    priorizando la del response_type más específico (no "other")."""
    if df.empty or "response_type" not in df.columns or "session_id" not in df.columns:
        return df
    df = df.copy()
    df["_sec"]  = pd.to_datetime(df["timestamp"]).dt.floor("s")
    df["_prio"] = (df["response_type"].astype(str) == "other").astype(int)  # 0=específico, 1=other
    df = (df.sort_values(["_sec", "_prio"])
            .drop_duplicates(subset=["session_id", "user_message", "_sec"], keep="first")
            .drop(columns=["_sec", "_prio"])
            .sort_values("timestamp")
            .reset_index(drop=True))
    return df


@st.cache_data(ttl=3600)
def load_tg_data(pa_token: str = "", pa_user: str = "facundol") -> pd.DataFrame:
    """Carga datos de Telegram. Devuelve DataFrame vacío si el archivo no existe aún."""
    try:
        if pa_token:
            url = (
                f"https://www.pythonanywhere.com/api/v0/user/{pa_user}"
                f"/files/path/home/{pa_user}/deltix/tg_interactions.csv"
            )
            resp = requests.get(url, headers={"Authorization": f"Token {pa_token}"}, timeout=30)
            if resp.status_code == 404:
                return pd.DataFrame(columns=["timestamp","user_id","user_message","response_type","bot_reply","date","hour","weekday","source"])
            resp.raise_for_status()
            df = pd.read_csv(StringIO(resp.text), parse_dates=["timestamp"])
        else:
            if not TG_CSV_PATH.exists():
                return pd.DataFrame(columns=["timestamp","user_id","user_message","response_type","bot_reply","date","hour","weekday","source"])
            df = pd.read_csv(str(TG_CSV_PATH), parse_dates=["timestamp"])
        df["timestamp"] = a_hora_argentina(df["timestamp"])
        df["date"]    = df["timestamp"].dt.date
        df["hour"]    = df["timestamp"].dt.hour
        df["weekday"] = df["timestamp"].dt.day_name()
        df["source"]  = "telegram"
        # Normalizar: renombrar user_id → session_id para compatibilidad
        if "user_id" in df.columns:
            df = df.rename(columns={"user_id": "session_id"})
        # Colapsar el triple-logging del bot (datos históricos previos al fix de main2.py)
        df = _dedup_tg_logging(df)
        return df
    except Exception as e:
        print(f"TG data load error: {e}")
        return pd.DataFrame(columns=["timestamp","user_id","user_message","response_type","bot_reply","date","hour","weekday","source"])

@st.cache_data(ttl=3600)
def load_chat_history(pa_token: str = "", pa_user: str = "facundol") -> pd.DataFrame:
    """Carga chat_history_export.csv: hilos completos user/assistant de Telegram,
    exportados de MySQL (chat_history/conversations) por export_chat_history.py
    vía una tarea programada en PythonAnywhere (la conexión directa a MySQL está
    bloqueada desde fuera del servidor en el plan free). Devuelve DataFrame vacío
    si todavía no corrió la tarea."""
    cols = ["user_id", "role", "content", "created_at", "date"]
    try:
        if pa_token:
            url = (
                f"https://www.pythonanywhere.com/api/v0/user/{pa_user}"
                f"/files/path/home/{pa_user}/deltix/chat_history_export.csv"
            )
            resp = requests.get(url, headers={"Authorization": f"Token {pa_token}"}, timeout=30)
            if resp.status_code == 404:
                return pd.DataFrame(columns=cols)
            resp.raise_for_status()
            df = pd.read_csv(StringIO(resp.text), parse_dates=["created_at"])
        else:
            if not CHAT_HIST_CSV.exists():
                return pd.DataFrame(columns=cols)
            df = pd.read_csv(str(CHAT_HIST_CSV), parse_dates=["created_at"])
        if df.empty:
            return pd.DataFrame(columns=cols)
        df["created_at"] = df["created_at"] - pd.Timedelta(hours=3)  # UTC → ARG
        df["date"] = df["created_at"].dt.date
        df["user_id"] = df["user_id"].astype(str)
        return df
    except Exception as e:
        print(f"chat_history load error: {e}")
        return pd.DataFrame(columns=cols)

@st.cache_data(ttl=1800)
def load_weather(pa_token: str = "", pa_user: str = "facundol") -> dict:
    """Carga el pronóstico (rag/weather_data.json). Cloud→API de PA, local→archivo.
    Se actualiza por get_weather.py en PythonAnywhere (OpenWeatherMap)."""
    try:
        if pa_token:
            url = (
                f"https://www.pythonanywhere.com/api/v0/user/{pa_user}"
                f"/files/path/home/{pa_user}/deltix/rag/weather_data.json"
            )
            resp = requests.get(url, headers={"Authorization": f"Token {pa_token}"}, timeout=30)
            if resp.status_code == 404:
                return {}
            resp.raise_for_status()
            return resp.json()
        wpath = ROOT / "rag" / "weather_data.json"
        if not wpath.exists():
            return {}
        with open(wpath, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"weather load error: {e}")
        return {}

# Validar secretos y cargar datos
if IS_CLOUD:
    _pa_token = st.secrets.get("PA_API_TOKEN", "")
    _pa_user  = st.secrets.get("PA_USERNAME", "facundol")
    if not _pa_token:
        st.error("⚠️ Configurá `PA_API_TOKEN` en Streamlit Secrets (Settings → Secrets).")
        st.stop()
    df_full       = load_data(_pa_token, _pa_user)
    df_tg_full    = load_tg_data(_pa_token, _pa_user)
    df_user_exp   = load_user_experience(_pa_token, _pa_user)
    weather_data  = load_weather(_pa_token, _pa_user)
    df_chat_full  = load_chat_history(_pa_token, _pa_user)
else:
    df_full       = load_data()
    df_tg_full    = load_tg_data()
    df_user_exp   = load_user_experience()
    weather_data  = load_weather()
    df_chat_full  = load_chat_history()

CHAT_HIST_AVAILABLE = len(df_chat_full) > 0

TG_AVAILABLE = len(df_tg_full) > 0


def tg_display_name(uid):
    """Nombre legible de un usuario de Telegram desde user_experience.csv.
    Usa First/Last Name, luego @Username, y como último recurso ···+últimos 6 dígitos."""
    uid = str(uid)
    row = df_user_exp[df_user_exp["User ID"] == uid]
    if row.empty:
        return "···" + uid[-6:]
    fn = str(row["First Name"].values[0]).strip()
    ln = str(row["Last Name"].values[0]).strip()
    un = str(row["Username"].values[0]).strip()
    if fn and fn != "nan":
        name = fn
        if ln and ln != "nan":
            name += " " + ln
    elif un and un != "nan":
        name = "@" + un
    else:
        name = "···" + uid[-6:]
    return name


# ── Barra superior ────────────────────────────────────────────────────────────

min_date = df_full["date"].min()
max_date = df_full["date"].max()

_col_brand, _col_empty, _col_controls = st.columns([3, 5, 2])

with _col_brand:
    _sub_img, _sub_txt = st.columns([1, 3])
    with _sub_img:
        if (ROOT / "bot_icon.png").exists():
            st.image(str(ROOT / "bot_icon.png"), width=54)
    with _sub_txt:
        st.markdown("""
        <div class="marca-bloque">
          <div class="brand-title">Bot Deltix</div>
          <div class="brand-subtitle">Dashboard de Métricas</div>
        </div>""", unsafe_allow_html=True)

with _col_controls:
    _sub_date, _sub_btn = st.columns([4, 1])
    with _sub_date:
        _default_start = max(min_date, date(2026, 5, 26))
        date_range = st.date_input(
            "Período",
            value=(_default_start, max_date),
            min_value=min_date,
            max_value=max_date,
            label_visibility="collapsed",
        )
    with _sub_btn:
        st.markdown("<div class='margen-superior'>", unsafe_allow_html=True)
        if IS_CLOUD:
            if st.button("🔄", use_container_width=True, help="Actualizar datos"):
                st.cache_data.clear()
                st.rerun()
        else:
            if st.button("🔄", use_container_width=True, help="Sincronizar desde PythonAnywhere"):
                sync_script = Path(__file__).parent / "sync_csv.py"
                with st.spinner("Descargando..."):
                    ret = os.system(f'"{sync_script}" 2>&1')
                st.cache_data.clear()
                st.rerun()
            if SYNC_LOG.exists():
                with st.expander("Log"):
                    lines = SYNC_LOG.read_text(encoding="utf-8", errors="replace").strip().splitlines()
                    st.code("\n".join(lines[-15:]), language=None)
        st.markdown("</div>", unsafe_allow_html=True)

st.markdown('<hr class="separador">', unsafe_allow_html=True)

# ── Monitor de actualización ──────────────────────────────────────────────────

def _monitor_fetch(rel_path, binary=False):
    """Lee un archivo desde disco (local) o desde la API de PythonAnywhere (cloud)."""
    if IS_CLOUD:
        url = (f"https://www.pythonanywhere.com/api/v0/user/{_pa_user}"
               f"/files/path/home/{_pa_user}/deltix/{rel_path}")
        try:
            r = requests.get(url, headers={"Authorization": f"Token {_pa_token}"}, timeout=20)
            if r.status_code != 200:
                return None
            return r.content if binary else r.text
        except Exception:
            return None
    else:
        p = ROOT / rel_path
        if not p.exists():
            return None
        return p.read_bytes() if binary else p.read_text(encoding="utf-8", errors="replace")

with st.expander("🔍 Monitor de actualización", expanded=True):
    _mc1, _mc2, _mc3 = st.columns(3)

    with _mc1:
        st.markdown("<p class='monitor-titulo'>🌊 Marea INA</p>",
                    unsafe_allow_html=True)
        _img = _monitor_fetch("marea.png", binary=True)
        if _img:
            st.image(_img, use_container_width=True)
        else:
            st.warning("No disponible", icon="⚠️")

    with _mc2:
        st.markdown("<p class='monitor-titulo'>🌬️ WindGurú</p>",
                    unsafe_allow_html=True)
        _wg = _monitor_fetch("windguru.png", binary=True)
        if _wg:
            st.image(_wg, use_container_width=True)
        else:
            st.warning("No disponible", icon="⚠️")

    with _mc3:
        st.markdown("<p class='monitor-titulo'>🌤️ Clima</p>",
                    unsafe_allow_html=True)
        _wtxt = _monitor_fetch("rag/current_weather.json")
        if _wtxt:
            try:
                _wj   = json.loads(_wtxt)
                _ts   = _wj.get("timestamp", "?")
                _main = _wj.get("data", {}).get("main", {})
                _desc = (_wj.get("data", {}).get("weather") or [{}])[0].get("description", "?")
                _wind = _wj.get("data", {}).get("wind", {}).get("speed", "?")
                st.markdown(
                    f"<p class='clima-hora'>🕐 {_ts}</p>"
                    f"<p class='clima-actual'>🌡 <b>{_main.get('temp','?')}°C</b>"
                    f" · {str(_desc).capitalize()}</p>"
                    f"<p class='clima-humedad'>💧 {_main.get('humidity','?')}% humedad"
                    f" · 💨 {_wind} m/s</p>",
                    unsafe_allow_html=True,
                )
            except Exception:
                st.code(_wtxt[:300], language=None)
        else:
            st.warning("No disponible", icon="⚠️")

        # Pronóstico extendido resumido — próximos 3 días (OpenWeatherMap)
        _fc_m = (weather_data.get("forecast", {}) or {}).get("list", []) if weather_data else []
        if _fc_m:
            _ICON_EMOJI = {"01": "☀️", "02": "🌤️", "03": "⛅", "04": "☁️",
                           "09": "🌧️", "10": "🌦️", "11": "⛈️", "13": "❄️", "50": "🌫️"}
            _DOW_ES = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
            _by_day = {}
            for _it in _fc_m:
                _dt = datetime.utcfromtimestamp(_it["dt"]) - timedelta(hours=3)  # ARG (UTC-3)
                _e = _by_day.setdefault(_dt.date(),
                                        {"tmax": -99.0, "tmin": 99.0, "pop": 0.0, "icon": "", "dist": 99})
                _e["tmax"] = max(_e["tmax"], _it["main"]["temp_max"])
                _e["tmin"] = min(_e["tmin"], _it["main"]["temp_min"])
                _e["pop"]  = max(_e["pop"], _it.get("pop", 0) * 100)
                _dist = abs(_dt.hour - 15)   # ícono ~media tarde
                if _dist < _e["dist"]:
                    _e["dist"], _e["icon"] = _dist, (_it["weather"][0]["icon"] or "")[:2]
            _html = ["<p class='monitor-titulo monitor-titulo--proximos'>🔮 Próximos días</p>"]
            for _d in sorted(_by_day)[:3]:
                _e = _by_day[_d]
                _html.append(
                    f"<p class='clima-dia'>{_ICON_EMOJI.get(_e['icon'], '🌡')} "
                    f"{_DOW_ES[_d.weekday()]} {_d.strftime('%d/%m')} · "
                    f"<b>{round(_e['tmax'])}°</b>/{round(_e['tmin'])}° · 💧{round(_e['pop'])}%</p>"
                )
            st.markdown("".join(_html), unsafe_allow_html=True)

        st.markdown("<p class='monitor-titulo monitor-titulo--seccion'>🌊 Hidrografía PNA</p>",
                    unsafe_allow_html=True)
        _htxt = _monitor_fetch("table_data.txt")
        if _htxt and _htxt.strip():
            st.code(_htxt.strip()[:500], language=None)
        else:
            st.warning("No disponible", icon="⚠️")

# ── Filtrar datos ─────────────────────────────────────────────────────────────

if len(date_range) == 2:
    start, end = date_range
    df = df_full[(df_full["date"] >= start) & (df_full["date"] <= end)].copy()
else:
    df = df_full.copy()
    start, end = min_date, max_date

# Filtro Telegram con el mismo período
if TG_AVAILABLE and len(df_tg_full):
    df_tg = df_tg_full[(df_tg_full["date"] >= start) & (df_tg_full["date"] <= end)].copy()
else:
    df_tg = df_tg_full.copy() if TG_AVAILABLE else pd.DataFrame()

# Período anterior (misma duración, para tendencias)
n_days = max((end - start).days, 1)
prev_end   = start - timedelta(days=1)
prev_start = prev_end - timedelta(days=n_days - 1)
df_prev = df_full[
    (df_full["date"] >= prev_start) & (df_full["date"] <= prev_end)
].copy()
if TG_AVAILABLE and len(df_tg_full):
    df_tg_prev = df_tg_full[
        (df_tg_full["date"] >= prev_start) & (df_tg_full["date"] <= prev_end)
    ].copy()
else:
    df_tg_prev = pd.DataFrame()

# ── DataFrames combinados (web + Telegram) ───────────────────────────────────
df_combined      = pd.concat([df, df_tg], ignore_index=True)           if TG_AVAILABLE and not df_tg.empty      else df.copy()
df_combined_prev = pd.concat([df_prev, df_tg_prev], ignore_index=True) if not df_tg_prev.empty                  else df_prev.copy()
df_combined_full = pd.concat([df_full, df_tg_full], ignore_index=True) if TG_AVAILABLE and not df_tg_full.empty else df_full.copy()

# ── Período activo ────────────────────────────────────────────────────────────

period_str = f"{start.strftime('%d/%m/%Y')} → {end.strftime('%d/%m/%Y')}" if not df.empty else "sin datos"

# ── Helpers trend ─────────────────────────────────────────────────────────────

def trend_html(current, previous, fmt=".0f", suffix=""):
    if previous == 0:
        return ""
    delta = current - previous
    pct   = delta / previous * 100
    arrow = "▲" if delta > 0 else "▼"
    cls   = "kpi-trend-up" if delta >= 0 else "kpi-trend-down"
    return f'<span class="{cls}">{arrow} {abs(pct):.1f}%</span>'

def kpi(col, label, value_str, sub="", trend_html_str="", icon="", accent="#5a9e47"):
    icon_html  = f'<div class="kpi-icon">{icon}</div>' if icon else ""
    trend_html = (f'<div class="kpi-sep"></div><div class="kpi-tendencia">{trend_html_str}</div>'
                  if trend_html_str else "")
    col.markdown(f"""
    <div class="kpi-card" style="--kpi-accent:{accent}">
        {icon_html}
        <div class="kpi-label">{label}</div>
        <div class="kpi-value">{value_str}</div>
        <div class="kpi-sub">{sub}</div>
        {trend_html}
    </div>""", unsafe_allow_html=True)

# ── Métricas ─────────────────────────────────────────────────────────────────
# Totales por fuente (para KPIs con desglose)
total_web  = len(df)
total_tg_n = len(df_tg) if TG_AVAILABLE and not df_tg.empty else 0
total      = total_web + total_tg_n
prev_total = len(df_combined_prev)

n_sess_web = df["session_id"].nunique()
n_sess_tg  = df_tg["session_id"].nunique() if TG_AVAILABLE and not df_tg.empty else 0
n_sess     = n_sess_web + n_sess_tg
prev_sess  = df_combined_prev["session_id"].nunique() if not df_combined_prev.empty else 0

type_counts = df_combined["response_type"].value_counts()
llm_ok      = int(type_counts.get("llm", 0))
llm_blocked = int(type_counts.get("llm_blocked", 0))
llm_error   = int(type_counts.get("llm_error", 0))
total_llm   = llm_ok + llm_blocked + llm_error
pct_llm     = total_llm / total * 100 if total else 0
error_rate  = (llm_blocked + llm_error) / total * 100 if total else 0

sess_lens    = df_combined.groupby("session_id").size()
avg_len      = sess_lens.mean() if len(sess_lens) else 0
power_users  = int((sess_lens >= 10).sum())
bounces      = int((sess_lens == 1).sum())
bounce_pct   = bounces / n_sess * 100 if n_sess else 0

# Usuarios activos únicos por día (session_id distintos por día) — combinado
dau          = df_combined.groupby("date")["session_id"].nunique()
avg_dau      = dau.mean() if len(dau) else 0
max_dau      = int(dau.max()) if len(dau) else 0
prev_dau     = df_combined_prev.groupby("date")["session_id"].nunique().mean() if not df_combined_prev.empty else 0

prev_pct_llm = (df_combined_prev["response_type"].isin(["llm","llm_blocked","llm_error"]).sum()
                / len(df_combined_prev) * 100) if not df_combined_prev.empty else 0

# ── Métricas hoy / este mes (sobre datos completos, independiente del filtro) ─
# "Hoy" es la fecha real en hora Argentina (UTC-3), no la última fecha con datos:
# si hoy todavía no hubo interacciones, los contadores muestran 0 en vez de etiquetar
# como "hoy" los datos de ayer. Independiente del timezone del server (Streamlit Cloud = UTC).
_today       = (datetime.now(timezone.utc) - timedelta(hours=3)).date()
_dau_full    = df_combined_full.groupby("date")["session_id"].nunique()
_msgs_daily  = df_combined_full.groupby("date").size()
users_today  = int(_dau_full.get(_today, 0))
msgs_today   = int(_msgs_daily.get(_today, 0))
# desglose hoy: web + TG
_msgs_daily_web = df_full.groupby("date").size()
_msgs_daily_tg  = df_tg_full.groupby("date").size() if TG_AVAILABLE else pd.Series(dtype=int)
msgs_today_web  = int(_msgs_daily_web.get(_today, 0))
msgs_today_tg   = int(_msgs_daily_tg.get(_today, 0)) if len(_msgs_daily_tg) else 0
avg_dau_full    = _dau_full.mean() if len(_dau_full) else 0
avg_msgs_daily  = _msgs_daily.mean() if len(_msgs_daily) else 0

_this_month  = _today.replace(day=1)
df_month_combined = df_combined_full[df_combined_full["date"] >= _this_month]
df_month_web = df_full[df_full["date"] >= _this_month]
df_month_tg  = df_tg_full[df_tg_full["date"] >= _this_month] if TG_AVAILABLE else pd.DataFrame()
users_month  = int(df_month_combined["session_id"].nunique())
msgs_month   = int(len(df_month_combined))
msgs_month_web = int(len(df_month_web))
msgs_month_tg  = int(len(df_month_tg)) if not df_month_tg.empty else 0

# Promedio mensual histórico (combinado)
_monthly = (
    df_combined_full.assign(month=df_combined_full["date"].apply(lambda d: d.replace(day=1)))
           .groupby("month")["session_id"].nunique()
)
avg_monthly  = _monthly.mean() if len(_monthly) else 0
_msgs_monthly = (
    df_combined_full.assign(month=df_combined_full["date"].apply(lambda d: d.replace(day=1)))
           .groupby("month").size()
)
avg_msgs_monthly = _msgs_monthly.mean() if len(_msgs_monthly) else 0

# ── Labels de los dos grupos de KPIs ─────────────────────────────────────────

_lbl_l, _lbl_r = st.columns([6, 5])
with _lbl_l:
    st.markdown(
        f'<p class="periodo-etiqueta">📅 {period_str}</p>',
        unsafe_allow_html=True,
    )
with _lbl_r:
    st.markdown(
        f'<p class="periodo-etiqueta periodo-etiqueta--fijos">'
        f'📌 Datos fijos — '
        f'Hoy: <b>{_today.strftime("%d/%m/%Y")}</b> · '
        f'Mes: <b>{_today.strftime("%B %Y")}</b></p>',
        unsafe_allow_html=True,
    )

# ── KPI row única ─────────────────────────────────────────────────────────────

c1, c2, c3, c4, c5, c6, c7, _sep, k1, k2, k3, k4 = st.columns(
    [1, 1, 1, 1, 1, 1, 1, 0.06, 1, 1, 1, 1]
)
# Separador visual
_sep.markdown(
    '<div class="kpi-separador-vertical"></div>',
    unsafe_allow_html=True,
)

kpi(c1, "Interacciones",
    f"{total:,}".replace(",", "."),
    f"💻 {total_web:,} · ✈️ {total_tg_n:,}".replace(",", "."),
    trend_html(total, prev_total),
    icon="💬", accent="#5a9e47")
kpi(c2, "Sesiones únicas",
    str(n_sess),
    f"💻 {n_sess_web} · ✈️ {n_sess_tg}",
    trend_html(n_sess, prev_sess),
    icon="🗂️", accent="#5a9e47")
kpi(c3, "Usuarios/día (DAU)",
    f"{avg_dau:.1f}",
    f"pico: {max_dau} usuarios",
    trend_html(avg_dau, prev_dau),
    icon="👥", accent="#3b9dc4")
kpi(c4, "Msgs / sesión",
    f"{avg_len:.1f}",
    f"{power_users} conversadores (10+)",
    icon="📈", accent="#5a9e47")
kpi(c5, "Ratio LLM",
    f"{pct_llm:.1f}%",
    trend_html(pct_llm, prev_pct_llm),
    icon="🤖", accent="#9b5fc0")
kpi(c6, "Tasa de error",
    f"{error_rate:.2f}%",
    f"{llm_blocked} blocked + {llm_error} err.",
    icon="⚠️", accent="#e07a30")
pct_tg_msgs = total_tg_n / total * 100 if total else 0
kpi(c7, "% Telegram",
    f"{pct_tg_msgs:.0f}%",
    f"💬 {total_tg_n} msgs · 👥 {n_sess_tg} ses.",
    icon="✈️", accent="#5a9e47")
kpi(k1, "Usuarios hoy",
    str(users_today),
    f"prom. diario: {avg_dau_full:.1f}",
    icon="🟢", accent="#3b9dc4")
kpi(k2, "Mensajes hoy",
    str(msgs_today),
    f"💻 {msgs_today_web} · ✈️ {msgs_today_tg}",
    icon="💬", accent="#3b9dc4")
kpi(k3, "Usuarios este mes",
    str(users_month),
    f"prom. mensual: {avg_monthly:.0f}",
    icon="📅", accent="#5a9e47")
kpi(k4, "Mensajes este mes",
    str(msgs_month),
    f"💻 {msgs_month_web:,} · ✈️ {msgs_month_tg:,}".replace(",", "."),
    icon="📊", accent="#5a9e47")

st.markdown("<br>", unsafe_allow_html=True)

# ── Fila 1: barras + tablas ──────────────────────────────────────────────────

col_l, col_tabs = st.columns([3, 2])

with col_l:
    st.markdown("### Usuarios únicos por día")
    _web_daily = df.groupby("date").size().reset_index(name="web")
    _tg_daily  = (df_tg.groupby("date").size().reset_index(name="telegram")
                  if TG_AVAILABLE and not df_tg.empty
                  else pd.DataFrame(columns=["date", "telegram"]))
    daily = (_web_daily
             .merge(_tg_daily, on="date", how="outer")
             .fillna(0)
             .sort_values("date"))
    daily["web"]      = daily["web"].astype(int)
    daily["telegram"] = daily["telegram"].astype(int)
    daily["interacciones"] = daily["web"] + daily["telegram"]
    daily_dau = dau.reset_index()
    daily_dau.columns = ["date", "usuarios"]
    daily = daily.merge(daily_dau, on="date", how="left").fillna(0)
    # Sesiones únicas por canal
    _sess_web = df.groupby("date")["session_id"].nunique().reset_index(name="sess_web")
    _sess_tg  = (df_tg.groupby("date")["session_id"].nunique().reset_index(name="sess_tg")
                 if TG_AVAILABLE and not df_tg.empty
                 else pd.DataFrame(columns=["date", "sess_tg"]))
    daily = (daily
             .merge(_sess_web, on="date", how="left")
             .merge(_sess_tg,  on="date", how="left")
             .fillna(0))
    daily["sess_web"] = daily["sess_web"].astype(int)
    daily["sess_tg"]  = daily["sess_tg"].astype(int)
    _total_sess = (daily["sess_web"] + daily["sess_tg"]).replace(0, 1)
    daily["pct_tg"] = (daily["sess_tg"] / _total_sess * 100).round(1)
    daily["date_str"] = daily["date"].astype(str)

    fig = go.Figure()

    # Barra Web — sesiones únicas web
    fig.add_trace(go.Bar(
        x=daily["date_str"], y=daily["sess_web"],
        name="💻 Web",
        marker=dict(color="#5a9e47", line=dict(width=0)),
        hovertemplate="<b>%{x}</b><br>💻 Web: %{y} usuarios<extra></extra>",
    ))

    # Barra Telegram — sesiones únicas Telegram
    if TG_AVAILABLE:
        fig.add_trace(go.Bar(
            x=daily["date_str"], y=daily["sess_tg"],
            name="✈️ Telegram",
            marker=dict(color="#2b9fc4", line=dict(width=0)),
            hovertemplate="<b>%{x}</b><br>✈️ Telegram: %{y} usuarios<extra></extra>",
        ))

    # Línea — total usuarios únicos (suma de ambos canales)
    daily["sess_total"] = daily["sess_web"] + daily["sess_tg"]
    fig.add_trace(go.Scatter(
        x=daily["date_str"], y=daily["sess_total"],
        name="Total",
        mode="lines+markers",
        line=dict(color="#e0a020", width=2.5, shape="spline", dash="dot"),
        marker=dict(color="#e0a020", size=7, line=dict(color="#0e1a0e", width=1.5)),
        hovertemplate="<b>%{x}</b><br>Total: %{y} usuarios<extra></extra>",
    ))

    fig.update_layout(
        barmode="group",
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=10, t=10, b=0), height=430,
        xaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
        yaxis=dict(
            title="Usuarios únicos", title_font=dict(color="#7ed957", size=11),
            showgrid=True, gridcolor=GRID, color="#7ed957", zeroline=False, rangemode="tozero",
        ),
        legend=dict(
            orientation="h", x=0, y=1.08,
            font=dict(color=TEXT, size=11),
            bgcolor=TRANSP,
        ),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig, use_container_width=True)

with col_tabs:
    # ── Tabla: Últimas conversaciones ─────────────────────────────────────────
    st.markdown("### Últimas conversaciones")
    _src_icon = {"web": "💻", "telegram": "✈️"}
    ultimas = (
        df_combined.groupby("session_id")
          .agg(
              fecha=("timestamp", "min"),
              mensajes=("user_message", "count"),
              source=("source", "first"),
          )
          .sort_values("fecha", ascending=False)
          .head(15)
          .reset_index(drop=True)
    )
    ultimas["Fecha"]  = ultimas["fecha"].dt.strftime("%d/%m %H:%M")
    ultimas["Canal"]  = ultimas["source"].map(_src_icon).fillna("❓")
    ultimas = ultimas.rename(columns={"mensajes": "Msgs"})[["Fecha", "Canal", "Msgs"]]
    st.dataframe(ultimas, use_container_width=True, hide_index=True, height=175)

    # ── Tabla: Interacciones diarias ──────────────────────────────────────────
    st.markdown("### Interacciones diarias")
    daily_tbl = (
        daily[["date", "web", "telegram", "interacciones", "sess_web", "sess_tg", "pct_tg"]]
        .sort_values("date", ascending=False)
        .copy()
    )
    daily_tbl["Fecha"] = daily_tbl["date"].apply(
        lambda d: d.strftime("%d/%m/%Y") if hasattr(d, "strftime") else str(d)
    )
    daily_tbl["% ✈️"] = daily_tbl["pct_tg"].apply(lambda x: f"{x:.0f}%")
    daily_tbl = daily_tbl.rename(columns={
        "interacciones": "Msgs total",
        "web":           "Msgs 💻",
        "telegram":      "Msgs ✈️",
        "sess_web":      "Ses. 💻",
        "sess_tg":       "Ses. ✈️",
    })[["Fecha", "Msgs 💻", "Msgs ✈️", "Msgs total", "Ses. 💻", "Ses. ✈️", "% ✈️"]]
    st.dataframe(daily_tbl, use_container_width=True, hide_index=True, height=175)

# ── Fila 2: Conversaciones recientes + usuarios Telegram ─────────────────────

col_conv, col_tgusers = st.columns([3, 2])

with col_conv:
    # ── Sesiones y mensajes, por semana y por mes (web + Telegram) ──
    # Antes eran dos graficos apilados con el mismo eje X y los mismos filtros.
    # Van juntos: las barras son el volumen de mensajes y la linea las sesiones
    # unicas, cada una en su eje, porque las sesiones son un orden de magnitud
    # mas chicas y compartir escala las aplastaba contra el piso.
    _wk = df_combined.copy()
    # Clave por canal para no fusionar ids de web (hex) y Telegram (numéricos)
    _wk["sess_key"] = _wk["source"].astype(str) + ":" + _wk["session_id"].astype(str)

    _MESES_ES = ["ene", "feb", "mar", "abr", "may", "jun",
                 "jul", "ago", "sep", "oct", "nov", "dic"]

    def _agrupar_periodo(df, periodo):
        """Sesiones únicas y mensajes por período ('W' semanal, 'M' mensual), con
        el desglose por canal que usa el hover.

        Devuelve sólo períodos ya terminados. El que está corriendo siempre se ve
        como una caída y no es una caída: es que todavía no pasó."""
        g = df.assign(_per=df["timestamp"].dt.to_period(periodo))
        out = (g.groupby("_per")
                .agg(sesiones=("sess_key", "nunique"), mensajes=("sess_key", "size"))
                .reset_index())
        _por_canal = g.groupby(["_per", "source"]).size().unstack(fill_value=0)
        for _canal in ("web", "telegram"):
            out[_canal] = (out["_per"].map(_por_canal[_canal]).fillna(0).astype(int)
                           if _canal in _por_canal.columns else 0)
        out = out[out["_per"].apply(lambda per: per.end_time.date() < _today)]
        return out.sort_values("_per")

    def _fig_sesiones_mensajes(datos, etiquetas, alto=300):
        """Barras de mensajes + línea de sesiones únicas, cada una en su eje."""
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=etiquetas, y=datos["mensajes"], name="Mensajes",
            marker=dict(color="#5a9e47", line=dict(width=0)),
            customdata=datos[["web", "telegram"]].values,
            hovertemplate="Mensajes: <b>%{y}</b>"
                          " · 💻 %{customdata[0]} · ✈️ %{customdata[1]}<extra></extra>",
        ))
        fig.add_trace(go.Scatter(
            x=etiquetas, y=datos["sesiones"], name="Sesiones únicas",
            mode="lines+markers", yaxis="y2",
            line=dict(color="#e0a020", width=2.5, shape="spline"),
            marker=dict(color="#e0a020", size=8, line=dict(color="#0e1a0e", width=1.5)),
            hovertemplate="Sesiones únicas: <b>%{y}</b><extra></extra>",
        ))
        fig.update_layout(
            paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
            margin=dict(l=0, r=10, t=28, b=0), height=alto,
            xaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
            yaxis=dict(
                title="Mensajes", title_font=dict(color="#7ed957", size=11),
                showgrid=True, gridcolor=GRID, color="#7ed957",
                zeroline=False, rangemode="tozero",
            ),
            yaxis2=dict(
                title="Sesiones únicas", title_font=dict(color="#e0a020", size=11),
                overlaying="y", side="right", showgrid=False, color="#e0a020",
                zeroline=False, rangemode="tozero",
            ),
            legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0,
                        font=dict(color=TEXT, size=11), bgcolor=TRANSP),
            hovermode="x unified",
            hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
        )
        return fig

    st.markdown("### Sesiones y mensajes por semana")
    _semanal = _agrupar_periodo(_wk, "W")
    st.plotly_chart(
        _fig_sesiones_mensajes(
            _semanal,
            _semanal["_per"].apply(lambda per: f"Sem {per.start_time.strftime('%d/%m')}")),
        use_container_width=True)

    # La vista semanal sirve para el pulso; la mensual para ver si el bot crece
    # o se apaga, sin que el ruido de cada semana tape la tendencia.
    st.markdown("### Sesiones y mensajes por mes")
    _mensual = _agrupar_periodo(_wk, "M")
    st.plotly_chart(
        _fig_sesiones_mensajes(
            _mensual,
            _mensual["_per"].apply(lambda per: f"{_MESES_ES[per.month - 1]} {per.year}")),
        use_container_width=True)

    # ── Detalle de conversaciones (últimas 200) ──
    st.markdown("### Detalle de conversaciones")
    df_conv = (
        df_combined[["timestamp", "source", "session_id", "response_type", "user_message", "bot_reply"]]
        .sort_values("timestamp", ascending=False)
        .head(200)
        .copy()
    )
    # Usuario: nombre del usuario si es Telegram, user_id (session_id) si es web
    df_conv["usuario"] = df_conv.apply(
        lambda r: tg_display_name(r["session_id"]) if r["source"] == "telegram"
                  else str(r["session_id"]),
        axis=1,
    )
    df_conv["source"] = df_conv["source"].map({"web": "💻", "telegram": "✈️"}).fillna("❓")
    df_conv["timestamp"] = df_conv["timestamp"].dt.strftime("%d/%m %H:%M")
    # Etiqueta legible del tipo de respuesta — destaca las que dispararon el LLM
    _conv_type_map = {
        "llm":          "🤖 LLM",
        "llm_blocked":  "⚠️ LLM bloqueado",
        "llm_error":    "❌ LLM error",
        "colectivas":   "🚢 Colectivas",
        "almaceneras":  "🛒 Almaceneras",
        "agenda":       "📅 Agenda",
        "memes":        "😂 Memes",
        "mareas":       "🌊 Mareas",
        "hidrografia":  "📡 Hidrografía",
        "clima":        "🌤️ Clima",
        "windguru":     "🌬️ WindGurú",
        "quick":        "⚡ Quick",
        "social":       "💬 Social",
    }
    df_conv["tipo_label"] = df_conv["response_type"].map(_conv_type_map).fillna(df_conv["response_type"])
    # Si bot_reply está vacío, mostrar el tipo de respuesta como indicador
    df_conv["bot_reply"] = df_conv.apply(
        lambda r: r["bot_reply"] if (r["bot_reply"] and r["bot_reply"] not in ("", "nan"))
                  else f"({r['response_type']})",
        axis=1,
    )
    df_conv = df_conv[["timestamp", "source", "tipo_label", "usuario", "user_message", "bot_reply"]]
    df_conv.columns = ["Fecha", "Canal", "Tipo", "Usuario", "Mensaje", "Bot"]
    st.dataframe(df_conv, use_container_width=True, hide_index=True, height=520)

with col_tgusers:
    st.markdown("### Usuarios más activos en Telegram")
    if TG_AVAILABLE and not df_tg.empty:
        tg_user_counts = (
            df_tg.groupby("session_id").size()
            .sort_values(ascending=False).head(25)
            .reset_index()
        )
        tg_user_counts.columns = ["user_id", "mensajes"]
        tg_user_counts["user_id"] = tg_user_counts["user_id"].astype(str)

        # Enriquecer con nombres desde user_experience.csv
        tg_user_counts["nombre"] = tg_user_counts["user_id"].apply(tg_display_name)

        fig_tgusers = go.Figure(go.Bar(
            x=tg_user_counts["mensajes"][::-1],
            y=tg_user_counts["nombre"][::-1],
            orientation="h",
            marker=dict(
                color=tg_user_counts["mensajes"][::-1],
                colorscale=[[0, "#1a4a5c"], [0.5, "#2b7fa0"], [1, "#4dc4e8"]],
                line=dict(width=0),
            ),
            text=tg_user_counts["mensajes"][::-1], textposition="outside",
            textfont=dict(color=TEXT, size=11),
            hovertemplate="%{y}: %{x} mensajes<extra></extra>",
        ))
        fig_tgusers.update_layout(
            paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
            margin=dict(l=0, r=40, t=10, b=0), height=820,
            xaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT),
            yaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
            hoverlabel=dict(bgcolor="#1a2e3a", font_color="#e8f5e2"),
        )
        st.plotly_chart(fig_tgusers, use_container_width=True)
    else:
        st.info("Aún no hay datos del bot de Telegram.")

# ── Fila 3: actividad horaria + dona ─────────────────────────────────────────

col_h, col_pie = st.columns([3, 2])

with col_h:
    st.markdown("### Actividad por hora del día")
    hourly_web = df.groupby("hour").size().reindex(range(24), fill_value=0).reset_index()
    hourly_web.columns = ["hour", "count"]
    hourly_tg  = (df_tg.groupby("hour").size().reindex(range(24), fill_value=0).reset_index()
                  if TG_AVAILABLE and not df_tg.empty
                  else pd.DataFrame({"hour": range(24), "count": [0]*24}))
    hourly_tg.columns = ["hour", "count"]
    # Peak sobre datos combinados
    hourly_comb = hourly_web.copy()
    hourly_comb["count"] = hourly_web["count"] + hourly_tg["count"]
    peak_h = int(hourly_comb.loc[hourly_comb["count"].idxmax(), "hour"])

    fig3 = go.Figure()
    # Área web (verde, fondo)
    fig3.add_trace(go.Scatter(
        x=hourly_web["hour"], y=hourly_web["count"],
        name="💻 Web",
        mode="lines+markers",
        fill="tozeroy",
        fillcolor="rgba(90,158,71,0.18)",
        line=dict(color="#7ed957", width=2.5, shape="spline"),
        marker=dict(color="#5a9e47", size=5),
        hovertemplate="<b>%{x}h</b> Web: %{y}<extra></extra>",
    ))
    # Línea Telegram (azul, encima)
    if TG_AVAILABLE:
        fig3.add_trace(go.Scatter(
            x=hourly_tg["hour"], y=hourly_tg["count"],
            name="✈️ Telegram",
            mode="lines+markers",
            fill="tozeroy",
            fillcolor="rgba(43,159,196,0.13)",
            line=dict(color="#4dc4e8", width=2, shape="spline", dash="dot"),
            marker=dict(color="#2b9fc4", size=5),
            hovertemplate="<b>%{x}h</b> Telegram: %{y}<extra></extra>",
        ))
    fig3.add_annotation(
        x=peak_h, y=int(hourly_comb.loc[hourly_comb["hour"]==peak_h, "count"].values[0]),
        text=f"Pico: {peak_h}h",
        showarrow=True, arrowhead=2,
        font=dict(color="#e07a30", size=12),
        arrowcolor="#e07a30",
        bgcolor="#1a2e1a", bordercolor="#e07a30",
        ay=-30,
    )
    fig3.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=0, t=10, b=0), height=280,
        xaxis=dict(showgrid=False, color=TEXT, tickmode="linear", tick0=0, dtick=1),
        yaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT, zeroline=False),
        legend=dict(orientation="h", x=0, y=1.1, font=dict(color=TEXT, size=11), bgcolor=TRANSP),
        hoverlabel=dict(bgcolor="#1a2e1a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig3, use_container_width=True)

with col_pie:
    st.markdown("### Funcionalidades usadas")

    _CLIMA_KW      = ['clima', 'temperatura', 'pronostico', 'pronóstico', 'lluvia',
                      'tormenta', 'calor', 'frio', 'frío', 'nublado', 'el tiempo',
                      'qué tiempo', 'que tiempo']
    _MAREAS_KW     = ['mareas', 'marea', 'pleamar', 'bajamar', 'crecida',
                      'inundacion', 'inundación', 'nivel del rio', 'nivel del río',
                      'subio el rio', 'subió el río', 'bajo el rio', 'bajó el río']
    _HIDRO_KW      = ['hidrografia', 'hidrografía']
    _WINDGURU_KW   = ['windguru', 'viento']

    def _reclassify_quick(row):
        if row["response_type"] != "quick":
            return row["response_type"]
        msg = str(row["user_message"]).lower()
        if any(k in msg for k in _HIDRO_KW):
            return "hidrografia"
        if any(k in msg for k in _MAREAS_KW):
            return "mareas"
        if any(k in msg for k in _CLIMA_KW):
            return "clima"
        if any(k in msg for k in _WINDGURU_KW):
            return "windguru"
        return "quick"

    df_pie = df_combined.copy()
    df_pie["response_type"] = df_pie.apply(_reclassify_quick, axis=1)
    pie_counts = (
        df_pie.drop_duplicates(subset=["session_id", "response_type"])
              ["response_type"]
              .value_counts()
    )
    type_map = {
        "colectivas":   "🚢 Colectivas",
        "clima":        "🌤️ Clima",
        "mareas":       "🌊 Mareas",
        "hidrografia":  "📡 Hidrografía",
        "windguru":     "🌬️ WindGurú",
        "quick":        "⚡ Clima/Mareas",
        "agenda":       "📅 Agenda",
        "memes":        "😂 Memes",
        "llm":          "🤖 LLM",
        "almaceneras":  "🛒 Almaceneras",
        "social":       "💬 Social",
        "llm_blocked":  "⚠️ LLM bloqueado",
        "llm_error":    "❌ LLM error",
    }
    tc = (pie_counts
          .rename(index=type_map)
          .loc[lambda s: s.index.isin(type_map.values())]
          .reset_index())
    tc.columns = ["label", "count"]

    # Agrupar categorías con menos de 2.5% en "Otros"
    _total_pie = tc["count"].sum()
    if _total_pie > 0:
        _mask_otros = (tc["count"] / _total_pie * 100) < 2.5
        _otros_sum  = int(tc.loc[_mask_otros, "count"].sum())
        tc = tc.loc[~_mask_otros].copy()
        if _otros_sum > 0:
            tc = pd.concat(
                [tc, pd.DataFrame([{"label": "⬜ Otros", "count": _otros_sum}])],
                ignore_index=True,
            )

    colors = [FEATURE_COLORS.get(l, "#888888") for l in tc["label"]]

    fig2 = go.Figure(go.Pie(
        labels=tc["label"], values=tc["count"],
        marker=dict(colors=colors, line=dict(color="#0e1a0e", width=2)),
        hole=0.45,
        textinfo="percent",
        textfont=dict(size=12, color="white"),
        hovertemplate="<b>%{label}</b><br>%{value} sesiones (%{percent})<extra></extra>",
    ))
    fig2.update_layout(
        paper_bgcolor=TRANSP,
        margin=dict(l=0, r=0, t=10, b=0), height=280,
        legend=dict(font=dict(size=11, color=TEXT), bgcolor=TRANSP,
                    orientation="v", x=1, y=0.5),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig2, use_container_width=True)

# ── Fila 3b: Top 10 mensajes web + Telegram ──────────────────────────────────

col_topweb, col_toptg = st.columns(2)

with col_topweb:
    st.markdown("### Top 10 mensajes (web)")
    top_msgs = (
        df["user_message"].str.strip().str.lower()
        .value_counts().head(10)
        .reset_index()
    )
    top_msgs.columns = ["Mensaje", "Veces"]

    fig5 = go.Figure(go.Bar(
        x=top_msgs["Veces"][::-1],
        y=top_msgs["Mensaje"][::-1],
        orientation="h",
        marker=dict(
            color=top_msgs["Veces"][::-1],
            colorscale=[[0, "#2a5c1e"], [0.5, "#4a9e30"], [1, "#7ed957"]],
            line=dict(width=0),
        ),
        text=top_msgs["Veces"][::-1],
        textposition="outside",
        textfont=dict(color=TEXT, size=11),
        hovertemplate="%{y}: %{x} veces<extra></extra>",
    ))
    fig5.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=40, t=10, b=0), height=300,
        xaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT),
        yaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig5, use_container_width=True)

with col_toptg:
    st.markdown("### Top 10 mensajes en Telegram")
    if TG_AVAILABLE and not df_tg.empty:
        tg_top = (
            df_tg["user_message"].str.strip().str.lower()
            .value_counts().head(10).reset_index()
        )
        tg_top.columns = ["Mensaje", "Veces"]
        fig_tgtop = go.Figure(go.Bar(
            x=tg_top["Veces"][::-1], y=tg_top["Mensaje"][::-1],
            orientation="h",
            marker=dict(
                color=tg_top["Veces"][::-1],
                colorscale=[[0, "#1a4a5c"], [0.5, "#2b7fa0"], [1, "#4dc4e8"]],
                line=dict(width=0),
            ),
            text=tg_top["Veces"][::-1], textposition="outside",
            textfont=dict(color=TEXT, size=11),
            hovertemplate="%{y}: %{x} veces<extra></extra>",
        ))
        fig_tgtop.update_layout(
            paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
            margin=dict(l=0, r=40, t=10, b=0), height=300,
            xaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT),
            yaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
            hoverlabel=dict(bgcolor="#1a2e3a", font_color="#e8f5e2"),
        )
        st.plotly_chart(fig_tgtop, use_container_width=True)
    else:
        st.info("Aún no hay datos del bot de Telegram.")

# ── Fila 4: engagement + ratio LLM diario ────────────────────────────────────

col3, col_llmr = st.columns([2, 3])

with col3:
    st.markdown("### Engagement por sesión")
    ranges_labels = ["1-2 msgs", "3-5 msgs", "6-10 msgs", "10+ msgs"]
    ranges_vals   = [0, 0, 0, 0]
    for l in sess_lens:
        if l <= 2:    ranges_vals[0] += 1
        elif l <= 5:  ranges_vals[1] += 1
        elif l <= 10: ranges_vals[2] += 1
        else:         ranges_vals[3] += 1
    fig4 = go.Figure(go.Bar(
        x=ranges_vals, y=ranges_labels,
        orientation="h",
        marker=dict(
            color=["#3b6e2e","#4a9e30","#6abf50","#7ed957"],
            line=dict(width=0),
        ),
        text=[f"{v}  ({v/n_sess*100:.0f}%)" for v in ranges_vals],
        textposition="outside",
        textfont=dict(color=TEXT, size=11),
        hovertemplate="%{y}: %{x} sesiones<extra></extra>",
    ))
    fig4.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=60, t=10, b=0), height=220,
        xaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT),
        yaxis=dict(showgrid=False, color=TEXT),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig4, use_container_width=True)

with col_llmr:
    st.markdown("### Evolución del ratio LLM por día")
    _all_dates_llm = sorted(df_combined["date"].unique())

    def _llm_ratio_series(source_df):
        if source_df.empty:
            return pd.DataFrame(columns=["date", "pct"])
        g = (source_df.groupby("date")
               .apply(lambda g: pd.Series({
                   "total": len(g),
                   "llm":   g["response_type"].isin(["llm", "llm_blocked", "llm_error"]).sum(),
               }))
               .reindex(_all_dates_llm).fillna(0).reset_index())
        g["pct"] = (g["llm"] / g["total"].replace(0, pd.NA) * 100).fillna(0).round(1)
        g["date_str"] = g["date"].astype(str)
        return g

    daily_llm_web = _llm_ratio_series(df)
    daily_llm_tg  = _llm_ratio_series(df_tg) if TG_AVAILABLE and not df_tg.empty else pd.DataFrame()
    daily_llm_comb = _llm_ratio_series(df_combined)

    fig_llmr = go.Figure()
    # Área combinada (fondo semitransparente)
    fig_llmr.add_trace(go.Scatter(
        x=daily_llm_comb["date_str"], y=daily_llm_comb["pct"],
        mode="lines",
        fill="tozeroy",
        fillcolor="rgba(155,95,192,0.10)",
        line=dict(color="rgba(155,95,192,0.0)", width=0),
        showlegend=False,
        hoverinfo="skip",
    ))
    # Línea Web
    fig_llmr.add_trace(go.Scatter(
        x=daily_llm_web["date_str"], y=daily_llm_web["pct"],
        mode="lines+markers",
        line=dict(color="#7ed957", width=2, shape="spline"),
        marker=dict(color="#7ed957", size=6, line=dict(color="#0e1a0e", width=1)),
        hovertemplate="<b>%{x}</b><br>💻 Web: %{y:.1f}%<extra></extra>",
        name="💻 Web",
    ))
    # Línea Telegram
    if TG_AVAILABLE and not daily_llm_tg.empty:
        fig_llmr.add_trace(go.Scatter(
            x=daily_llm_tg["date_str"], y=daily_llm_tg["pct"],
            mode="lines+markers",
            line=dict(color="#4dc4e8", width=2, shape="spline", dash="dot"),
            marker=dict(color="#4dc4e8", size=6, line=dict(color="#0e1a0e", width=1)),
            hovertemplate="<b>%{x}</b><br>✈️ Telegram: %{y:.1f}%<extra></extra>",
            name="✈️ Telegram",
        ))
    # Umbral 15 %
    fig_llmr.add_hline(
        y=15,
        line=dict(color="#e07a30", width=1.5, dash="dot"),
        annotation_text="umbral 15%",
        annotation_position="top right",
        annotation_font=dict(color="#e07a30", size=11),
    )
    fig_llmr.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=0, t=10, b=0), height=220,
        xaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
        yaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT, zeroline=False, ticksuffix="%"),
        legend=dict(orientation="h", x=0, y=1.15, font=dict(color=TEXT, size=11), bgcolor=TRANSP),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig_llmr, use_container_width=True)

# ── Patrones de uso ───────────────────────────────────────────────────────────

st.markdown("---")
st.markdown("## Patrones de uso")

col_wd, col_br, col_errt = st.columns(3)

with col_wd:
    st.markdown("### Actividad por día de semana")
    WEEKDAY_ORDER = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
    WEEKDAY_ES    = ["Lun","Mar","Mié","Jue","Vie","Sáb","Dom"]
    wd = (df_combined["weekday"].value_counts()
          .reindex(WEEKDAY_ORDER, fill_value=0)
          .reset_index())
    wd.columns = ["weekday", "count"]
    wd["label"] = WEEKDAY_ES
    fig_wd = go.Figure(go.Bar(
        x=wd["label"], y=wd["count"],
        marker=dict(
            color=wd["count"],
            colorscale=[[0, "#2a5c1e"], [0.5, "#4a9e30"], [1, "#7ed957"]],
            line=dict(width=0),
        ),
        text=wd["count"],
        textposition="outside",
        textfont=dict(color=TEXT, size=11),
        hovertemplate="<b>%{x}</b>: %{y} msgs<extra></extra>",
    ))
    fig_wd.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=0, t=10, b=0), height=240,
        xaxis=dict(showgrid=False, color=TEXT),
        yaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT, zeroline=False),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig_wd, use_container_width=True)

with col_br:
    st.markdown("### % de interacciones de un sólo mensaje")
    daily_bounces = (
        df_combined.groupby(["date", "session_id"]).size()
          .reset_index(name="n")
          .assign(bounced=lambda x: (x["n"] == 1).astype(int))
          .groupby("date")
          .agg(total_sess=("session_id", "count"), bounced=("bounced", "sum"))
          .reset_index()
    )
    daily_bounces["bounce_pct"] = (
        daily_bounces["bounced"] / daily_bounces["total_sess"] * 100
    ).round(1)
    daily_bounces["date_str"] = daily_bounces["date"].astype(str)
    fig_br = go.Figure(go.Scatter(
        x=daily_bounces["date_str"], y=daily_bounces["bounce_pct"],
        mode="lines+markers",
        line=dict(color="#3b9dc4", width=2.5, shape="spline"),
        marker=dict(color="#3b9dc4", size=8, line=dict(color="#0e1a0e", width=1.5)),
        fill="tozeroy",
        fillcolor="rgba(59,157,196,0.12)",
        hovertemplate="<b>%{x}</b><br>%{y:.1f}% bounce<extra></extra>",
    ))
    fig_br.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=0, t=10, b=0), height=240,
        xaxis=dict(showgrid=False, color=TEXT),
        yaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT,
                   zeroline=False, ticksuffix="%"),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig_br, use_container_width=True)

with col_errt:
    st.markdown("### Tendencia de errores diaria")
    _all_dates = sorted(df_combined["date"].unique())
    daily_err = (
        df_combined[df_combined["response_type"].isin(["llm_blocked", "llm_error"])]
        .groupby("date").size()
        .reindex(_all_dates, fill_value=0)
        .reset_index()
    )
    daily_err.columns = ["date", "errors"]
    daily_err["date_str"] = daily_err["date"].astype(str)
    fig_errt = go.Figure(go.Scatter(
        x=daily_err["date_str"], y=daily_err["errors"],
        mode="lines+markers",
        line=dict(color="#c44040", width=2.5, shape="spline"),
        marker=dict(color="#c44040", size=8, line=dict(color="#0e1a0e", width=1.5)),
        fill="tozeroy",
        fillcolor="rgba(196,64,64,0.12)",
        hovertemplate="<b>%{x}</b><br>%{y} errores<extra></extra>",
    ))
    fig_errt.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=0, t=10, b=0), height=240,
        xaxis=dict(showgrid=False, color=TEXT),
        yaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT, zeroline=False, rangemode="tozero"),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig_errt, use_container_width=True)

# ── Análisis de flujos ────────────────────────────────────────────────────────

st.markdown("---")
st.markdown("## Análisis de flujos")

col_col, col_div, col_comp = st.columns(3)

with col_col:
    st.markdown("### Desglose de colectivas")
    col_msgs = df_combined[df_combined["response_type"] == "colectivas"]["user_message"].str.lower()
    line_counts = pd.Series({
        "Jilguero":     int(col_msgs.str.contains("jilguero", na=False).sum()),
        "Interisleña":  int(col_msgs.str.contains("interisle", na=False).sum()),
        "Líneas Delta": int(col_msgs.str.contains(r"l.neas delta|lineas delta",
                                                   regex=True, na=False).sum()),
        "Ida":          int(col_msgs.str.contains(r"\bida\b", regex=True, na=False).sum()),
        "Vuelta":       int(col_msgs.str.contains(r"\bvuelta\b", regex=True, na=False).sum()),
        "Escolar":      int(col_msgs.str.contains("escolar", na=False).sum()),
    }).sort_values()
    lc_df = line_counts.reset_index()
    lc_df.columns = ["consulta", "count"]
    fig_col2 = go.Figure(go.Bar(
        x=lc_df["count"], y=lc_df["consulta"],
        orientation="h",
        marker=dict(
            color=lc_df["count"],
            colorscale=[[0, "#2a5c1e"], [0.5, "#4a9e30"], [1, "#7ed957"]],
            line=dict(width=0),
        ),
        text=lc_df["count"],
        textposition="outside",
        textfont=dict(color=TEXT, size=11),
        hovertemplate="%{y}: %{x} consultas<extra></extra>",
    ))
    fig_col2.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=40, t=10, b=0), height=280,
        xaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT),
        yaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig_col2, use_container_width=True)

with col_div:
    st.markdown("### Diversidad de features")
    feat_div = (df_combined.groupby("session_id")["response_type"]
                  .nunique().reset_index(name="n_types"))
    feat_div["bucket"] = feat_div["n_types"].apply(
        lambda x: "1 tipo" if x == 1 else ("2 tipos" if x == 2 else "3+ tipos")
    )
    div_counts = (feat_div["bucket"].value_counts()
                  .reindex(["1 tipo", "2 tipos", "3+ tipos"], fill_value=0)
                  .reset_index())
    div_counts.columns = ["bucket", "count"]
    fig_div = go.Figure(go.Bar(
        x=div_counts["bucket"], y=div_counts["count"],
        marker=dict(
            color=["#3b6e2e", "#4a9e30", "#7ed957"],
            line=dict(width=0),
        ),
        text=[f"{v} ({v/n_sess*100:.0f}%)" if n_sess else str(v)
              for v in div_counts["count"]],
        textposition="outside",
        textfont=dict(color=TEXT, size=11),
        hovertemplate="<b>%{x}</b>: %{y} sesiones<extra></extra>",
    ))
    fig_div.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=0, t=10, b=30), height=280,
        xaxis=dict(showgrid=False, color=TEXT),
        yaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT, zeroline=False),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig_div, use_container_width=True)

with col_comp:
    st.markdown("### Completitud de flujos")
    _flow_rows = []
    for ft in ["colectivas", "almaceneras", "agenda"]:
        s = df_combined[df_combined["response_type"] == ft].groupby("session_id").size()
        _flow_rows.append({
            "tipo": ft.capitalize(),
            "1 interacción": int((s == 1).sum()),
            "2+": int((s >= 2).sum()),
        })
    df_flow = pd.DataFrame(_flow_rows)
    fig_flow = go.Figure()
    fig_flow.add_trace(go.Bar(
        name="1 paso (inicio)",
        x=df_flow["tipo"], y=df_flow["1 interacción"],
        marker=dict(color="#3b6e2e", line=dict(width=0)),
        hovertemplate="<b>%{x}</b><br>1 paso: %{y}<extra></extra>",
    ))
    fig_flow.add_trace(go.Bar(
        name="2+ pasos (completado)",
        x=df_flow["tipo"], y=df_flow["2+"],
        marker=dict(color="#7ed957", line=dict(width=0)),
        hovertemplate="<b>%{x}</b><br>2+ pasos: %{y}<extra></extra>",
    ))
    fig_flow.update_layout(
        barmode="stack",
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=0, t=10, b=0), height=280,
        xaxis=dict(showgrid=False, color=TEXT),
        yaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT, zeroline=False),
        legend=dict(orientation="h", x=0, y=1.12,
                    font=dict(color=TEXT, size=10), bgcolor=TRANSP),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig_flow, use_container_width=True)

# ── Análisis del LLM ──────────────────────────────────────────────────────────

st.markdown("---")
st.markdown("## Análisis del LLM")

col_words, col_rlen = st.columns(2)

with col_words:
    st.markdown("### Temas frecuentes en LLM")
    STOPWORDS_ES = frozenset([
        "de","la","el","en","y","a","que","los","las","un","una","con",
        "por","para","del","se","es","al","lo","le","más","su","como",
        "me","qué","no","si","hay","tiene","tenés","te","mi","pero",
        "o","e","ni","ya","yo","tu","él","también","sobre","cuando",
        "desde","hasta","todo","puede","esto","esta","eso","ese","esos",
        "estas","todos","todas","muy","bien","hola","gracias","favor",
        "necesito","quiero","sabe","saben","donde","cuándo","cuando",
        "cómo","como","cuál","cual","cuánto","cuanto",
    ])
    _word_freq: dict = {}
    for _msg in df_combined[df_combined["response_type"] == "llm"]["user_message"].dropna():
        for _w in _msg.lower().split():
            _w = _w.strip("¿?!.,;:()")
            if len(_w) > 2 and _w not in STOPWORDS_ES:
                _word_freq[_w] = _word_freq.get(_w, 0) + 1
    _top_words = sorted(_word_freq.items(), key=lambda x: x[1], reverse=True)[:15]
    if _top_words:
        tw_df = pd.DataFrame(_top_words, columns=["palabra", "count"])
        tw_df = tw_df.sort_values("count")
        fig_tw = go.Figure(go.Bar(
            x=tw_df["count"], y=tw_df["palabra"],
            orientation="h",
            marker=dict(
                color=tw_df["count"],
                colorscale=[[0, "#2a5c1e"], [0.5, "#4a9e30"], [1, "#7ed957"]],
                line=dict(width=0),
            ),
            text=tw_df["count"],
            textposition="outside",
            textfont=dict(color=TEXT, size=11),
            hovertemplate="%{y}: %{x} veces<extra></extra>",
        ))
        fig_tw.update_layout(
            paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
            margin=dict(l=0, r=40, t=10, b=0), height=340,
            xaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT),
            yaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
            hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
        )
        st.plotly_chart(fig_tw, use_container_width=True)
    else:
        st.info("Sin datos LLM en el período seleccionado.")

with col_rlen:
    st.markdown("### Longitud de respuesta por tipo")
    avg_rlen = (
        df_combined.assign(reply_len=df_combined["bot_reply"].str.len().fillna(0))
          .groupby("response_type")["reply_len"]
          .mean().round(0).astype(int)
          .sort_values()
          .reset_index()
    )
    avg_rlen.columns = ["tipo", "avg_len"]
    fig_rlen = go.Figure(go.Bar(
        x=avg_rlen["avg_len"], y=avg_rlen["tipo"],
        orientation="h",
        marker=dict(
            color=avg_rlen["avg_len"],
            colorscale=[[0, "#2a5c1e"], [0.5, "#4a9e30"], [1, "#7ed957"]],
            line=dict(width=0),
        ),
        text=avg_rlen["avg_len"].apply(lambda v: f"{v} chars"),
        textposition="outside",
        textfont=dict(color=TEXT, size=11),
        hovertemplate="<b>%{y}</b>: prom. %{x} chars<extra></extra>",
    ))
    fig_rlen.update_layout(
        paper_bgcolor=TRANSP, plot_bgcolor=TRANSP,
        margin=dict(l=0, r=80, t=10, b=0), height=340,
        xaxis=dict(showgrid=True, gridcolor=GRID, color=TEXT),
        yaxis=dict(showgrid=False, color=TEXT, tickfont=dict(size=11)),
        hoverlabel=dict(bgcolor="#2a4a2a", font_color="#e8f5e2"),
    )
    st.plotly_chart(fig_rlen, use_container_width=True)

# ── Expanders de detalle ──────────────────────────────────────────────────────

def detail_table(response_type: str, col_name: str):
    sub = df_combined[df_combined["response_type"] == response_type]
    if sub.empty:
        st.info("Sin datos en el período seleccionado.")
        return
    msgs = (sub["user_message"].str.strip().str.lower()
            .value_counts().head(15).reset_index())
    msgs.columns = [col_name, "Veces"]
    st.dataframe(msgs, use_container_width=True, hide_index=True)

col_exp1, col_exp2, col_exp3 = st.columns(3)
with col_exp1:
    with st.expander("Detalle Colectivas"):
        detail_table("colectivas", "Consulta")
with col_exp2:
    with st.expander("Detalle Almaceneras"):
        detail_table("almaceneras", "Almacenera / Consulta")
with col_exp3:
    with st.expander("Detalle Agenda del Río"):
        detail_table("agenda", "Emprendimiento / Consulta")

# ── Conversaciones ────────────────────────────────────────────────────────────

st.markdown("---")
st.markdown("## Conversaciones")

col_llm, col_err = st.columns(2)

with col_llm:
    st.markdown("### LLM")
    df_llm = (
        df_combined[df_combined["response_type"] == "llm"]
        [["timestamp", "source", "user_message", "bot_reply"]]
        .sort_values("timestamp", ascending=False)
        .copy()
    )
    df_llm["timestamp"] = df_llm["timestamp"].dt.strftime("%d/%m %H:%M")
    df_llm["source"]    = df_llm["source"].map({"web": "💻", "telegram": "✈️"}).fillna("❓")
    df_llm.columns = ["Fecha", "Canal", "Usuario", "Bot"]
    st.dataframe(df_llm, use_container_width=True, height=420, hide_index=True)

with col_err:
    st.markdown("### Errores")
    df_err = (
        df_combined[df_combined["response_type"].isin(["llm_blocked", "llm_error"])]
        [["timestamp", "source", "user_message", "bot_reply", "response_type"]]
        .sort_values("timestamp", ascending=False)
        .copy()
    )
    if df_err.empty:
        st.success("Sin errores en el período seleccionado.")
    else:
        df_err["timestamp"] = df_err["timestamp"].dt.strftime("%d/%m %H:%M")
        df_err["source"]    = df_err["source"].map({"web": "💻", "telegram": "✈️"}).fillna("❓")
        df_err.columns = ["Fecha", "Canal", "Usuario", "Bot", "Tipo"]
        st.dataframe(df_err, use_container_width=True, height=420, hide_index=True)

# ── Hilos completos (MySQL chat_history) ─────────────────────────────────────
# Los CSV de arriba logean un evento por interacción (mensaje + respuesta), sin
# el ida-y-vuelta completo con el LLM. chat_history_export.csv sí lo tiene
# (viene de MySQL, exportado por una tarea programada en PythonAnywhere), así
# que esta sección permite ver la conversación real, turno por turno.

st.markdown("---")
st.markdown("## Conversaciones completas (hilo real, Telegram)")

if not CHAT_HIST_AVAILABLE:
    st.info(
        "Todavía no hay datos de `chat_history_export.csv`. Se genera con una tarea "
        "programada diaria en PythonAnywhere (`export_chat_history.py`, lee MySQL "
        "`chat_history`/`conversations`) — esperá a la próxima corrida o sincronizá con 🔄."
    )
else:
    df_chat = df_chat_full[
        (df_chat_full["date"] >= start) & (df_chat_full["date"] <= end)
    ].copy()

    _cc1, _cc2, _cc3 = st.columns(3)
    with _cc1:
        st.metric("Mensajes (período)", len(df_chat))
    with _cc2:
        st.metric("Usuarios únicos", df_chat["user_id"].nunique())
    with _cc3:
        st.metric("Conversaciones totales (histórico)", df_chat_full["user_id"].nunique())

    if df_chat.empty:
        st.info("Sin hilos de MySQL en el período seleccionado.")
    else:
        _conv_counts = (
            df_chat.groupby("user_id").size().sort_values(ascending=False)
        )
        _options = [
            f"{tg_display_name(uid)} ({uid}) — {n} msgs"
            for uid, n in _conv_counts.items()
        ]
        _uid_by_label = dict(zip(_options, _conv_counts.index))
        _sel = st.selectbox("Elegí una conversación", _options)
        _sel_uid = _uid_by_label[_sel]

        _thread = (
            df_chat[df_chat["user_id"] == _sel_uid]
            .sort_values("created_at")
        )
        for _, _row in _thread.iterrows():
            _is_user = _row["role"] == "user"
            with st.chat_message("user" if _is_user else "assistant"):
                st.markdown(
                    f"<span style='font-size:0.7rem;color:#7ab87a'>"
                    f"{_row['created_at'].strftime('%d/%m %H:%M')}</span><br>"
                    f"{_row['content']}",
                    unsafe_allow_html=True,
                )

# ── Footer ────────────────────────────────────────────────────────────────────

st.markdown("---")
st.caption(
    f"Deltix Dashboard &nbsp;•&nbsp; "
    f"datos: `{CSV_PATH.name}` &nbsp;•&nbsp; "
    f"generado: {datetime.now().strftime('%d/%m/%Y %H:%M')}"
)
