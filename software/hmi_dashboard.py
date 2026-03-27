"""
FBPU Recycle Compressor — HMI Dashboard
Run: venv/bin/python3 hmi_dashboard.py  →  http://localhost:8050
"""

import time, random
from collections import deque

import dash
from dash import dcc, html, Input, Output, State, ctx
import dash_bootstrap_components as dbc
import plotly.graph_objects as go

# ── Colour tokens ─────────────────────────────────────────────────────────────
BG      = "#07111f"
SURFACE = "#0c1825"
CARD    = "#0e1e30"
BORDER  = "#1d2f44"
BLUE    = "#3b82f6"
GREEN   = "#10b981"
AMBER   = "#f59e0b"
RED     = "#ef4444"
PURPLE  = "#a78bfa"
MUTED   = "#4a6380"
DIM     = "#7090a8"
TEXT    = "#c9d8e8"
ORANGE  = "#fb923c"

# rgba helper — use everywhere Plotly receives colour strings
def rgba(h, a):
    h = h.lstrip("#")
    r, g, b = int(h[0:2],16), int(h[2:4],16), int(h[4:6],16)
    return f"rgba({r},{g},{b},{a})"

def pcol(v, w, c):
    return RED if v >= c else AMBER if v >= w else GREEN

LEVEL_CLR = {"INFO": BLUE, "WARNING": AMBER, "CRITICAL": ORANGE, "FAULT": RED}

# ── Scenario definitions ──────────────────────────────────────────────────────
SCENARIOS = {
    "step_up":      {"n":1,"icon":"↑","label":"Step Flow Up",    "col":BLUE,   "dur":90,
                     "desc":"Flow spikes 500 → 760 scmh. Feed-forward pre-empts the PID.",
                     "watch":["VFD responds in 1–2 s","Pressure stays within ±13 psi","Settles < 30 s"]},
    "step_down":    {"n":2,"icon":"↓","label":"Step Flow Down",   "col":BLUE,   "dur":90,
                     "desc":"Flow drops 500 → 220 scmh. PID reduces VFD to prevent overshoot.",
                     "watch":["VFD ramps down smoothly","No overshoot above 143 psi","Settles < 30 s"]},
    "startup":      {"n":3,"icon":"▶","label":"Startup",          "col":GREEN,  "dur":60,
                     "desc":"Cold start — VFD ramps 0 → 75 % over 12 s while PID acquires setpoint.",
                     "watch":["Smooth VFD ramp","Pressure 0 → 130 without overshoot"]},
    "shutdown":     {"n":4,"icon":"■","label":"Shutdown",          "col":AMBER,  "dur":60,
                     "desc":"Graceful stop — VFD ramps to zero, no spurious alarms.",
                     "watch":["−8 %/s VFD ramp","No false trips","Smooth pressure decay"]},
    "overpressure": {"n":5,"icon":"⚠","label":"Overpressure",     "col":RED,    "dur":70,
                     "desc":"Tank pressure rises to test 3-layer protection.",
                     "watch":["Alarm at 6.5 psi(g)","Auto-unload at 7.0","Shutdown at 7.5"]},
    "sensor_fault": {"n":6,"icon":"✕","label":"Sensor Fault",     "col":RED,    "dur":70,
                     "desc":"PT_DISCHARGE lost — PID disabled, VFD holds last safe speed.",
                     "watch":["FAULT alarm fires","Trend line breaks","VFD holds steady"]},
}

# ── Plant simulation ──────────────────────────────────────────────────────────
class PlantSim:
    def __init__(self):
        self.reset()

    def reset(self):
        self.t=0; self.dp=130.0; self.rp=2.5; self.bp=1.8
        self.vfd=75.0; self.flow=500.0; self.running=True
        self.sf=False; self.scenario=None; self.st=0
        self.state="RUNNING"; self.alarms=[]
        self.peak_dev=0.0; self.settled_at=None; self.log=[]
        self.t_h=deque(maxlen=120); self.dp_h=deque(maxlen=120)
        self.rp_h=deque(maxlen=120); self.bp_h=deque(maxlen=120)
        self.vfd_h=deque(maxlen=120)

    def alarm(self, msg, lvl):
        if any(a["msg"]==msg for a in self.alarms): return
        self.alarms.insert(0, {"ts": time.strftime("%H:%M:%S"), "msg": msg, "lvl": lvl})
        if len(self.alarms) > 12: self.alarms.pop()

    def set_scenario(self, key):
        self.scenario=key; self.st=0; self.sf=False
        self.peak_dev=0.0; self.settled_at=None
        if self.state=="FAULT": self.state="RUNNING"; self.running=True
        d=SCENARIOS[key]
        self.alarm(f"Scenario {d['n']}: {d['label']} — started", "INFO")

    def step(self, sp=130.0, manual=False, mvfd=75.0, finj=0.0):
        if not self.running:
            self.vfd=max(0.0, self.vfd-3.0)
            self.dp =max(0.0, self.dp -2.0)
            self._rec(); return

        self.t+=1; self.st+=1
        fd=0.0
        sc=self.scenario

        if sc=="step_up":
            if self.st<=6: self.flow=min(760, self.flow+43); fd=18
        elif sc=="step_down":
            if self.st<=6: self.flow=max(220, self.flow-47); fd=-12
        elif sc=="startup":
            self.running=True
            if self.st<=12: self.vfd=min(75, self.vfd+6.3)
        elif sc=="shutdown":
            self.vfd=max(0, self.vfd-8)
            if self.vfd<=0: self.running=False; self.alarm("Shutdown complete","WARNING")
        elif sc=="overpressure":
            self.rp=min(9, self.rp+1.2); self.bp=min(9, self.bp+0.7)
        elif sc=="sensor_fault":
            if not self.sf:
                self.sf=True; self.state="FAULT"
                self.alarm("SENSOR FAULT — PT_DISCHARGE signal lost","FAULT")

        if manual:
            self.vfd=mvfd
        elif not self.sf and sc not in ("startup","shutdown"):
            err=sp-self.dp
            self.vfd=max(0, min(100, self.vfd+err*0.06+(fd+finj*0.02)*0.05))

        tgt=self.vfd*(sp/130)*1.73
        self.dp=max(0, self.dp+(tgt-self.dp)*0.12+random.gauss(0,0.35))

        if sc!="overpressure":
            self.rp=max(0.3, min(9, self.rp+(2.5-self.rp)*0.05+random.gauss(0,0.04)))
            self.bp=max(0.3, min(9, self.bp+(1.8-self.bp)*0.05+random.gauss(0,0.03)))

        if not self.sf:
            dev=abs(self.dp-sp)
            if dev>self.peak_dev: self.peak_dev=dev
            if dev<=5 and self.settled_at is None and self.st>5: self.settled_at=self.st

        if   self.rp>=7.5: self.alarm("SAFE SHUTDOWN — Tank ≥ 7.5 psi(g)","FAULT"); self.state="FAULT"; self.running=False
        elif self.rp>=7.0: self.alarm("AUTO-UNLOAD — Tank ≥ 7.0 psi(g)","CRITICAL"); self.vfd=max(0,self.vfd-25); self.state="ALARM"
        elif self.rp>=6.5: self.alarm("HIGH PRESSURE — Tank ≥ 6.5 psi(g)","WARNING"); self.state="ALARM"
        elif self.state=="ALARM": self.state="RUNNING"
        self._rec()

    def _rec(self):
        self.t_h.append(self.t); self.rp_h.append(self.rp)
        self.bp_h.append(self.bp); self.vfd_h.append(self.vfd)
        self.dp_h.append(None if self.sf else round(self.dp,2))

    @property
    def health(self):
        if self.state=="FAULT":   return 0
        if self.state=="ALARM":   return 40
        if not self.running:      return 20
        dev=abs(self.dp-130)
        if dev>13: return 55
        if dev>6:  return 78
        return 100

sim = PlantSim()

# ── App ───────────────────────────────────────────────────────────────────────
app = dash.Dash(
    __name__,
    external_stylesheets=[dbc.themes.BOOTSTRAP],
    title="FBPU Control System",
    suppress_callback_exceptions=True,
)

# ── Layout ────────────────────────────────────────────────────────────────────
app.layout = html.Div(className="app-shell", children=[

    # Header
    html.Div(className="hdr", children=[
        html.Div(className="hdr-logo", children=[
            html.Div("F", className="hdr-icon"),
            html.Div([
                html.Div("FBPU", className="hdr-title"),
                html.Div("Recycle Compressor Control System", className="hdr-sub"),
            ]),
            html.Span(id="state-badge"),
        ]),
        html.Div(className="hdr-right", children=[
            html.Div(className="health-bar-wrap", children=[
                html.Div(id="health-label", className="label muted"),
                html.Div(className="health-bar-track", children=[
                    html.Div(id="health-bar", className="health-bar-fill"),
                ]),
            ]),
            html.Div(id="clock", className="mono dim"),
        ]),
    ]),

    # KPI strip
    html.Div(id="kpi-strip", className="kpi-strip"),

    # Control bar
    html.Div(className="ctrl-bar", children=[
        html.Div(className="ctrl-group", children=[
            html.Div("Setpoint", className="ctrl-label"),
            html.Div(style={"display":"flex","alignItems":"center","gap":"8px"}, children=[
                html.Div(style={"width":"140px"}, children=dcc.Slider(
                    id="sp-slider", min=100, max=160, step=1, value=130,
                    marks={100:{"label":"100","style":{"color":MUTED,"fontSize":"9px"}},
                           130:{"label":"130","style":{"color":GREEN,"fontSize":"9px"}},
                           160:{"label":"160","style":{"color":MUTED,"fontSize":"9px"}}},
                    tooltip={"placement":"top","always_visible":False})),
                html.Span(id="sp-val", className="ctrl-val", style={"color":"#34d399","minWidth":"52px"}),
            ]),
        ]),
        html.Div(className="ctrl-group", children=[
            html.Div("Flow Inject", className="ctrl-label"),
            html.Div(style={"display":"flex","alignItems":"center","gap":"8px"}, children=[
                html.Div(style={"width":"140px"}, children=dcc.Slider(
                    id="flow-inject", min=-200, max=200, step=10, value=0,
                    marks={-200:{"label":"−200","style":{"color":RED,"fontSize":"9px"}},
                           0:{"label":"0","style":{"color":MUTED,"fontSize":"9px"}},
                           200:{"label":"+200","style":{"color":ORANGE,"fontSize":"9px"}}},
                    tooltip={"placement":"top","always_visible":False})),
                html.Span(id="finj-val", className="ctrl-val", style={"color":"#fb923c","minWidth":"60px"}),
            ]),
        ]),
        html.Div(className="ctrl-group", children=[
            html.Div("Manual VFD", className="ctrl-label"),
            html.Div(style={"display":"flex","alignItems":"center","gap":"8px"}, children=[
                dbc.Checklist(id="manual-tog", options=[{"label":"","value":"on"}], value=[], switch=True,
                              style={"marginBottom":"0"}),
                html.Div(style={"width":"120px"}, children=dcc.Slider(
                    id="mvfd-slider", min=0, max=100, step=1, value=75,
                    marks={0:{"label":"0","style":{"color":MUTED,"fontSize":"9px"}},
                           100:{"label":"100","style":{"color":MUTED,"fontSize":"9px"}}},
                    tooltip={"placement":"top","always_visible":False})),
                html.Span(id="mvfd-val", className="ctrl-val", style={"color":"#a78bfa","minWidth":"36px"}),
            ]),
        ]),
        html.Div(className="ctrl-group", children=[
            html.Div("Sim Speed", className="ctrl-label"),
            html.Div(className="speed-pills", children=[
                html.Button("1×", id="spd-1", className="speed-pill active", n_clicks=0),
                html.Button("2×", id="spd-2", className="speed-pill", n_clicks=0),
                html.Button("5×", id="spd-5", className="speed-pill", n_clicks=0),
            ]),
        ]),
        html.Div(className="ctrl-group", children=[
            html.Button(id="pause-btn", children="⏸  Pause", className="ctrl-btn",
                        n_clicks=0, style={"marginRight":"6px"}),
            html.Button(id="reset-sys", children="↺  Reset", className="ctrl-btn danger", n_clicks=0),
        ]),
    ]),

    # Tab nav
    html.Div(className="tabs-wrap", children=[
        html.Div(className="tab-nav", children=[
            html.Button("Live Dashboard", id="tab-0", className="tab-btn active", n_clicks=0),
            html.Button("Scenario Lab",   id="tab-1", className="tab-btn", n_clicks=0),
            html.Button("Performance",    id="tab-2", className="tab-btn", n_clicks=0),
            html.Button("Data & Export",  id="tab-3", className="tab-btn", n_clicks=0),
        ]),
    ]),

    # Tab content
    html.Div(className="tab-content-wrap", children=[
        html.Div(id="tab-content", className="tab-panel"),
    ]),

    # Hidden
    dcc.Interval(id="tick", interval=1000),
    dcc.Store(id="store",     data={"t":0}),
    dcc.Store(id="paused",    data=False),
    dcc.Store(id="active-tab",data=0),
    dcc.Store(id="speed-val", data=1000),
    dcc.Download(id="download"),
])

# ── Callbacks ─────────────────────────────────────────────────────────────────

@app.callback(Output("tick","interval"), Input("speed-val","data"))
def set_speed(v): return v or 1000

@app.callback(Output("sp-val","children"),   Input("sp-slider","value"))
def sp_disp(v):   return f"{v} psi"
@app.callback(Output("finj-val","children"), Input("flow-inject","value"))
def fi_disp(v):   return f"{int(v):+d} scmh"
@app.callback(Output("mvfd-val","children"), Input("mvfd-slider","value"))
def mv_disp(v):   return f"{int(v)}%"

@app.callback(
    Output("speed-val","data"),
    Output("spd-1","className"), Output("spd-2","className"), Output("spd-5","className"),
    Input("spd-1","n_clicks"), Input("spd-2","n_clicks"), Input("spd-5","n_clicks"),
    prevent_initial_call=True,
)
def set_speed_btn(*_):
    tid = ctx.triggered_id or "spd-1"
    speeds = {"spd-1":1000,"spd-2":500,"spd-5":200}
    v = speeds.get(tid, 1000)
    cls = {k: "speed-pill active" if k==tid else "speed-pill" for k in speeds}
    return v, cls["spd-1"], cls["spd-2"], cls["spd-5"]

@app.callback(
    Output("paused","data"), Output("pause-btn","children"),
    Input("pause-btn","n_clicks"), State("paused","data"),
    prevent_initial_call=True,
)
def toggle_pause(_, p):
    new = not p
    return new, ("▶  Resume" if new else "⏸  Pause")

@app.callback(
    Output("active-tab","data"),
    Output("tab-0","className"), Output("tab-1","className"),
    Output("tab-2","className"), Output("tab-3","className"),
    Input("tab-0","n_clicks"), Input("tab-1","n_clicks"),
    Input("tab-2","n_clicks"), Input("tab-3","n_clicks"),
    prevent_initial_call=True,
)
def switch_tab(*_):
    tid = ctx.triggered_id or "tab-0"
    n = int(tid.split("-")[1])
    return n, *["tab-btn active" if i==n else "tab-btn" for i in range(4)]

@app.callback(
    Output("store","data"),
    Input("tick","n_intervals"),
    Input("s1","n_clicks"), Input("s2","n_clicks"), Input("s3","n_clicks"),
    Input("s4","n_clicks"), Input("s5","n_clicks"), Input("s6","n_clicks"),
    Input("clear-alarms","n_clicks"),
    State("paused","data"), State("sp-slider","value"),
    State("manual-tog","value"), State("mvfd-slider","value"),
    State("flow-inject","value"),
    prevent_initial_call=True,
)
def engine(*args):
    _t,_s1,_s2,_s3,_s4,_s5,_s6,_clr,paused,sp,mtog,mvfd,finj = args
    t = ctx.triggered_id or "tick"
    sm = {"s1":"step_up","s2":"step_down","s3":"startup",
          "s4":"shutdown","s5":"overpressure","s6":"sensor_fault"}
    if t in sm:              sim.set_scenario(sm[t])
    elif t=="clear-alarms":  sim.alarms.clear()
    elif t=="tick" and not paused:
        sim.step(sp or 130, bool(mtog), mvfd or 75, finj or 0)
    return {"t": sim.t}

@app.callback(Output("download","data"), Input("download-btn","n_clicks"), prevent_initial_call=True)
def export(_):
    rows=["Time_s,PT_DISCHARGE_psi,PT_RECYCLE_TANK_psi,PT_BUFFER_TANK_psi,VFD_SPEED_pct"]
    for row in zip(sim.t_h, sim.dp_h, sim.rp_h, sim.bp_h, sim.vfd_h):
        rows.append(",".join("" if v is None else str(v) for v in row))
    return dcc.send_string("\n".join(rows), "fbpu_data.csv")

# Header + KPIs
@app.callback(
    Output("state-badge","children"), Output("clock","children"),
    Output("health-label","children"), Output("health-bar","style"),
    Output("kpi-strip","children"),
    Input("store","data"),
)
def render_header(_):
    sc_map = {"RUNNING":"badge-running","ALARM":"badge-alarm","FAULT":"badge-fault","STOPPED":"badge-stopped"}
    badge = html.Span([html.Span("●",style={"marginRight":"5px"}), sim.state],
                      className=f"badge {sc_map.get(sim.state,'badge-stopped')}")

    hs  = sim.health
    hcol = GREEN if hs>=80 else AMBER if hs>=40 else RED
    hbar_style = {"height":"3px","borderRadius":"2px","background":hcol,
                  "width":f"{hs}%","transition":"width .8s,background .4s"}

    dp=sim.dp; rp=sim.rp; bp=sim.bp; vfd=sim.vfd; fl=sim.flow; sf=sim.sf

    def kpi(label, val, unit, col, sub):
        return html.Div(className="kpi-card", children=[
            html.Div(className="kpi-accent", style={"background":col}),
            html.Div(className="kpi-body", children=[
                html.Div(label, className="label"),
                html.Div([
                    html.Span(val, className="kpi-val", style={"color":col}),
                    html.Span(unit, className="kpi-unit"),
                ]),
                html.Div(sub, className="kpi-sub"),
            ]),
        ])

    dp_col = RED if sf else (GREEN if 117<=dp<=143 else AMBER if 90<=dp<=155 else RED)
    dp_val = "FAULT" if sf else f"{dp:.1f}"
    dp_sub = "Sensor lost" if sf else f"SP 130  ·  Δ {dp-130:+.1f} psi"

    kpis = [
        kpi("Discharge Pressure", dp_val,      "psi(g)", dp_col, dp_sub),
        kpi("Recycle Tank",  f"{rp:.2f}",      "psi(g)", pcol(rp,6.5,7.0), "Alarm ≥6.5  ·  Trip ≥7.5"),
        kpi("Buffer Tank",   f"{bp:.2f}",      "psi(g)", pcol(bp,6.5,7.0), "Normal: ~1.8 psi"),
        kpi("VFD Speed",     f"{vfd:.1f}",     "%",      GREEN if vfd<85 else AMBER,
            f"{'MANUAL' if sf else 'AUTO PID'}  ·  {'⚠ High' if vfd>=85 else 'Normal'}"),
        kpi("Recycle Flow",  f"{fl:.0f}",      "scmh",   BLUE,
            f"Scenario: {SCENARIOS[sim.scenario]['label'] if sim.scenario else 'None'}"),
    ]
    return badge, time.strftime("%H:%M:%S"), f"Health  {hs}%", hbar_style, kpis

# Tab renderer
@app.callback(
    Output("tab-content","children"),
    Input("store","data"),
    Input("active-tab","data"),
)
def render_tab(_, tab):
    if tab==0: return live_tab()
    if tab==1: return scenario_tab()
    if tab==2: return perf_tab()
    if tab==3: return data_tab()
    return html.Div()

# ── Figure builders ───────────────────────────────────────────────────────────
PLOTLY_BASE = dict(
    paper_bgcolor=CARD, plot_bgcolor=BG,
    font={"family":"Inter,-apple-system,sans-serif","color":DIM,"size":11},
    margin={"l":52,"r":20,"t":16,"b":36},
    xaxis={"gridcolor":BORDER,"tickfont":{"size":10},"title_font":{"size":10},"zeroline":False},
    yaxis={"gridcolor":BORDER,"tickfont":{"size":10},"title_font":{"size":10},"zeroline":False},
    legend={"font":{"size":10},"bgcolor":"rgba(0,0,0,0)","orientation":"h","y":1.08,"x":0},
    hovermode="x unified",
)

def trend_fig():
    t=list(sim.t_h); dp=list(sim.dp_h)
    rp=list(sim.rp_h); bp=list(sim.bp_h); vf=list(sim.vfd_h)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=t, y=vf, name="VFD %", yaxis="y2",
        line={"color":PURPLE,"width":1.5,"dash":"dot"},
        fill="tozeroy", fillcolor=rgba(PURPLE,0.07), opacity=0.8))
    fig.add_trace(go.Scatter(x=t, y=dp, name="Discharge (psi)",
        line={"color":BLUE,"width":2.5}, connectgaps=False))
    fig.add_trace(go.Scatter(x=t, y=rp, name="Recycle Tank",
        line={"color":GREEN,"width":1.8}))
    fig.add_trace(go.Scatter(x=t, y=bp, name="Buffer Tank",
        line={"color":ORANGE,"width":1.8}))

    for y,col,lbl,pos in [
        (130,BLUE,"SP 130","top left"),
        (143,AMBER,"+10%","top right"),
        (117,AMBER,"−10%","bottom right"),
        (7.0,RED,"Trip 7.0","top left"),
        (6.5,AMBER,"Alarm 6.5","top left"),
    ]:
        fig.add_hline(y=y, line={"dash":"dash","color":col,"width":1},
            annotation_text=lbl, annotation_font={"color":col,"size":9},
            annotation_position=pos)

    lay = {**PLOTLY_BASE,
        "height":230, "margin":{"l":52,"r":55,"t":30,"b":36},
        "xaxis":{"gridcolor":BORDER,"tickfont":{"size":10},"title":"Time (s)","zeroline":False},
        "yaxis":{"gridcolor":BORDER,"tickfont":{"size":10},"title":"Pressure (psi)","zeroline":False},
        "yaxis2":{"overlaying":"y","side":"right","range":[0,115],
                  "tickfont":{"size":10,"color":PURPLE},
                  "title":"VFD %","title_font":{"size":10,"color":PURPLE},
                  "gridcolor":"rgba(0,0,0,0)","zeroline":False},
    }
    fig.update_layout(**lay)
    return fig

def gauge_fig():
    dp=sim.dp; rp=sim.rp; bp=sim.bp; sf=sim.sf
    dc = RED if sf else (GREEN if 117<=dp<=143 else AMBER if 90<=dp<=155 else RED)
    rc = pcol(rp,6.5,7.0)
    bc = pcol(bp,6.5,7.0)

    def ind(val, title, rng, sp_v, col, dom, zones, fault=False):
        return go.Indicator(
            mode="gauge+number",
            value=None if fault else round(val,2),
            title={"text": f"<span style='font-size:10px;color:{DIM}'>{title}</span>",
                   "font": {"size":10}},
            number={"font":{"color":col,"size":20,
                            "family":"JetBrains Mono,monospace"},"valueformat":".1f","suffix":" psi"},
            gauge={
                "axis":{"range":rng,"tickfont":{"color":MUTED,"size":8},"tickcolor":BORDER,"nticks":5},
                "bar":{"color":col,"thickness":0.22},
                "bgcolor":BG, "bordercolor":BORDER, "borderwidth":1,
                "threshold":{"line":{"color":TEXT,"width":2},"thickness":0.72,"value":sp_v},
                "steps":[{"range":z[0],"color":z[1]} for z in zones],
            },
            domain={"x":dom,"y":[0,1]},
        )

    fig = go.Figure()
    fig.add_trace(ind(dp,"Discharge (psi(g))",[0,200],130,dc,[0,0.30],[
        ([0,117],  rgba("#0a2040",1)),
        ([117,143],rgba("#0a3020",1)),
        ([143,200],rgba("#2a0a0a",1)),
    ], sf))
    fig.add_trace(ind(rp,"Recycle Tank (psi(g))",[0,10],6.5,rc,[0.35,0.65],[
        ([0,6.5],  rgba("#0a3020",1)),
        ([6.5,7.0],rgba("#2a1800",1)),
        ([7.0,10], rgba("#2a0a0a",1)),
    ]))
    fig.add_trace(ind(bp,"Buffer Tank (psi(g))",[0,10],6.5,bc,[0.70,1.0],[
        ([0,6.5],  rgba("#0a3020",1)),
        ([6.5,7.0],rgba("#2a1800",1)),
        ([7.0,10], rgba("#2a0a0a",1)),
    ]))
    fig.update_layout(
        paper_bgcolor=CARD, plot_bgcolor=CARD, height=210,
        margin={"l":8,"r":8,"t":16,"b":5},
        font={"family":"Inter,sans-serif","color":DIM},
    )
    return fig

def process_fig():
    dp=sim.dp; rp=sim.rp; bp=sim.bp; vfd=sim.vfd; sf=sim.sf
    cc   = GREEN if sim.running else RED
    rc   = pcol(rp,6.5,7.0)
    bpc  = pcol(bp,6.5,7.0)
    # pipe colour — use rgba() NOT hex+alpha
    pipe = rgba(GREEN,0.9) if (not sf and 117<=dp<=143) else rgba(AMBER,0.9) if (not sf and 90<=dp<=160) else rgba(RED,0.9)
    dpstr= "NO SIGNAL" if sf else f"{dp:.1f} psi"
    dpc  = RED if sf else BLUE

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=[], y=[], showlegend=False, hoverinfo="skip"))
    fig.update_layout(
        paper_bgcolor=CARD, plot_bgcolor=CARD,
        height=260, margin={"l":8,"r":8,"t":8,"b":8},
        xaxis={"visible":False,"range":[0,11]},
        yaxis={"visible":False,"range":[0,6]},
        shapes=[
            # PSA box
            dict(type="rect",x0=0.1,x1=1.9,y0=2.1,y1=3.9,
                 fillcolor=rgba("#0c1f38",1), line={"color":rgba(BLUE,0.4),"width":1.5}),
            # Pipe PSA → Recycle
            dict(type="line",x0=1.9,x1=3.1,y0=3.0,y1=3.0, line={"color":BORDER,"width":3}),
            # Arrow head
            dict(type="line",x0=2.85,x1=3.1,y0=2.78,y1=3.0, line={"color":BORDER,"width":2}),
            dict(type="line",x0=2.85,x1=3.1,y0=3.22,y1=3.0, line={"color":BORDER,"width":2}),
            # Recycle tank
            dict(type="rect",x0=3.1,x1=4.8,y0=2.1,y1=3.9,
                 fillcolor=rgba("#0c1f38",1), line={"color":rgba(rc,0.7),"width":2}),
            # Pipe Recycle → Comp
            dict(type="line",x0=4.8,x1=5.55,y0=3.0,y1=3.0, line={"color":BORDER,"width":3}),
            dict(type="line",x0=5.3,x1=5.55,y0=2.78,y1=3.0, line={"color":BORDER,"width":2}),
            dict(type="line",x0=5.3,x1=5.55,y0=3.22,y1=3.0, line={"color":BORDER,"width":2}),
            # Compressor
            dict(type="circle",x0=5.55,x1=7.15,y0=2.0,y1=4.0,
                 fillcolor=rgba("#0c1f38",1), line={"color":rgba(cc,0.7),"width":2}),
            # Discharge pipe (coloured by pressure)
            dict(type="rect",x0=7.15,x1=7.95,y0=2.87,y1=3.13,
                 fillcolor=rgba(GREEN if (not sf and 117<=dp<=143) else AMBER if (not sf and 90<=dp<=160) else RED, 0.15),
                 line={"color":pipe,"width":2}),
            # Buffer tank
            dict(type="rect",x0=7.95,x1=9.65,y0=2.1,y1=3.9,
                 fillcolor=rgba("#0c1f38",1), line={"color":rgba(bpc,0.7),"width":2}),
            # Outlet
            dict(type="line",x0=9.65,x1=10.5,y0=3.0,y1=3.0,
                 line={"color":BORDER,"width":2,"dash":"dot"}),
        ],
        annotations=[
            _a(1.0,3.6,"PSA SYSTEM",BLUE,10), _a(1.0,2.85,"4 vessels",DIM,9),
            _a(3.95,3.62,"RECYCLE TANK",rc,10), _a(3.95,3.0,f"{rp:.2f}",rc,18), _a(3.95,2.45,"psi(g)",DIM,8),
            _a(6.35,3.65,"COMPRESSOR",cc,10), _a(6.35,3.05,"VFD",DIM,9), _a(6.35,2.5,f"{vfd:.0f}%",cc,20),
            _a(7.55,3.55,dpstr,dpc,10), _a(7.55,3.2,"SP: 130",DIM,8),
            _a(8.8,3.62,"BUFFER TANK",bpc,10), _a(8.8,3.0,f"{bp:.2f}",bpc,18), _a(8.8,2.45,"psi(g)",DIM,8),
            _a(10.2,3.3,"→ New PSA",DIM,8),
            _a(2.45,3.25,"→",DIM,16), _a(5.16,3.25,"→",DIM,16),
            _a(0.15,0.55,
               f"Scenario: {SCENARIOS[sim.scenario]['label'] if sim.scenario else 'None'}"
               f"   ·   T+{sim.st}s   ·   Flow: {sim.flow:.0f} scmh",
               MUTED, 9, anchor="left"),
        ],
    )
    return fig

def _a(x, y, text, color, size, bold=False, anchor="center"):
    return dict(x=x, y=y, text=text, showarrow=False,
                font={"color":color,"size":size,
                      "family":"JetBrains Mono,monospace" if size>=14 else "Inter,sans-serif"},
                xanchor=anchor)

# ── Tab content builders ──────────────────────────────────────────────────────

def _section(txt):
    return html.Div(txt, className="card-title")

def alarm_list():
    if not sim.alarms:
        return html.Div(className="no-alarms", children=[
            html.Div("✓", className="no-alarms-icon"),
            html.Div("No active alarms"),
        ])
    items = []
    for a in sim.alarms:
        col = LEVEL_CLR.get(a["lvl"], MUTED)
        items.append(html.Div(className="alarm-item", style={"borderLeftColor":col}, children=[
            html.Div(className="alarm-meta", children=[
                html.Span(a["ts"], className="alarm-ts"),
                html.Span(a["lvl"], className="alarm-lvl",
                          style={"color":col,"background":rgba(col,0.1),"borderRadius":"3px","padding":"1px 5px"}),
            ]),
            html.Div(a["msg"], className="alarm-msg"),
        ]))
    return items


def live_tab():
    vfd = sim.vfd
    vc  = GREEN if vfd < 85 else AMBER

    return html.Div([
        dbc.Row([
            # Left: process + trend
            dbc.Col(width=8, children=[
                html.Div(className="card", style={"marginBottom":"12px"}, children=[
                    _section("Process Flow"),
                    dcc.Graph(figure=process_fig(), config={"displayModeBar":False},
                              style={"margin":"-4px"}),
                ]),
                html.Div(className="card", children=[
                    _section("Pressure & VFD Trend  —  120 s rolling window"),
                    dcc.Graph(figure=trend_fig(),
                              config={"displayModeBar":True,
                                      "modeBarButtonsToRemove":["select2d","lasso2d","toImage"]},
                              style={"margin":"-4px"}),
                ]),
            ]),
            # Right: gauges + VFD bar + alarms
            dbc.Col(width=4, children=[
                html.Div(className="card", style={"marginBottom":"12px"}, children=[
                    _section("Pressure Gauges"),
                    dcc.Graph(figure=gauge_fig(), config={"displayModeBar":False},
                              style={"margin":"-4px"}),
                ]),
                html.Div(className="card", style={"marginBottom":"12px"}, children=[
                    html.Div(className="vfd-bar-outer", children=[
                        html.Span("VFD Speed", className="label"),
                        html.Span(f"{vfd:.1f}%", className="vfd-bar-val", style={"color":vc}),
                    ]),
                    html.Div(className="vfd-track", children=[
                        html.Div(className="vfd-fill", style={
                            "width":f"{vfd:.1f}%",
                            "background":f"linear-gradient(90deg,{GREEN},{vc})",
                        }),
                    ]),
                    html.Div(className="vfd-ticks", children=[
                        html.Span("0%",  className="vfd-tick"),
                        html.Span("85% warn", className="vfd-tick", style={"color":AMBER}),
                        html.Span("100%",className="vfd-tick"),
                    ]),
                ]),
                html.Div(className="card", children=[
                    _section("Active Alarms"),
                    html.Div(className="alarm-list", children=alarm_list()),
                    html.Div(style={"borderTop":f"1px solid {BORDER}","paddingTop":"10px","marginTop":"10px"},
                             children=[
                        html.Button("↺  Clear Alarms", id="clear-alarms",
                                    className="ctrl-btn", style={"width":"100%"}),
                    ]),
                ]),
            ]),
        ]),
        # Scenario quick-launch strip
        html.Div(className="inject-strip", children=[
            html.Span("Inject Scenario:", className="inject-label"),
            *[html.Button(
                f"{d['icon']} {d['label']}", id=f"s{d['n']}",
                className=f"inject-btn {'active-scen' if sim.scenario==k else ''}",
                n_clicks=0,
            ) for k,d in SCENARIOS.items()],
        ]),
    ])


def scenario_tab():
    active = sim.scenario
    cards  = []
    for k, d in SCENARIOS.items():
        is_active = k == active
        col = d["col"]
        pct = min(100, int(sim.st/d["dur"]*100)) if is_active else 0

        cards.append(html.Div(
            className=f"sc-card {'active' if is_active else ''}",
            style={"borderColor": rgba(col,0.5) if is_active else BORDER},
            children=[
                html.Div(style={"display":"flex","justifyContent":"space-between",
                                "alignItems":"flex-start","marginBottom":"8px"}, children=[
                    html.Div([
                        html.Div(f"SCENARIO {d['n']}", className="sc-num"),
                        html.Div([
                            html.Span(d["icon"], style={"marginRight":"6px","color":col}),
                            d["label"],
                        ], className="sc-title"),
                    ]),
                    html.Span("● ACTIVE" if is_active else "",
                              style={"color":GREEN,"fontSize":"9px","fontWeight":"700",
                                     "letterSpacing":"1px","marginTop":"2px"}),
                ]),
                html.Div(d["desc"], className="sc-desc"),
                html.Div("What to watch", className="sc-watch-label"),
                html.Ul([html.Li(w) for w in d["watch"]], className="sc-watch-list"),
                html.Div(className="sc-prog-wrap", children=[
                    html.Div(className="sc-prog-meta", children=[
                        html.Span("Progress" if is_active else "Duration",
                                  style={"fontSize":"9px","color":MUTED}),
                        html.Span(f"T+{sim.st}s / {d['dur']}s" if is_active else f"~{d['dur']}s",
                                  style={"fontSize":"9px","color":DIM,
                                         "fontFamily":"'JetBrains Mono',monospace"}),
                    ]),
                    html.Div(className="prog-track", children=[
                        html.Div(className="prog-fill",
                                 style={"width":f"{pct}%","background":col}),
                    ]),
                ]),
                html.Button(
                    "● Running…" if is_active else f"▶  Launch Scenario {d['n']}",
                    id=f"s{d['n']}", n_clicks=0,
                    className="sc-launch",
                    style={"borderColor":rgba(col,0.4),"color":col,
                           "background":rgba(col,0.08) if is_active else rgba(col,0.05)},
                ),
            ],
        ))

    # Live guidance
    guidance = html.Div()
    if active:
        d=SCENARIOS[active]
        dev=abs(sim.dp-130) if not sim.sf else 0
        guidance=html.Div(className="guidance", children=[
            html.Div(style={"display":"flex","justifyContent":"space-between",
                            "alignItems":"center","marginBottom":"12px"}, children=[
                html.Div("Live Guidance", className="card-title", style={"marginBottom":"0"}),
                html.Span(d["label"], style={"fontSize":"13px","fontWeight":"600","color":TEXT}),
            ]),
            html.Div(style={"display":"flex","gap":"10px"}, children=[
                _metric("Peak Dev",      f"{sim.peak_dev:.1f} psi",  GREEN if sim.peak_dev<=13 else RED, "≤ 13 psi"),
                _metric("Settling",      f"{sim.settled_at}s" if sim.settled_at else "—",
                                         GREEN if (sim.settled_at or 999)<=30 else RED, "≤ 30 s"),
                _metric("T Elapsed",     f"{sim.st}s",               BLUE,   f"/ {d['dur']}s"),
                _metric("Deviation",     f"{dev:.1f} psi",           GREEN if dev<=13 else RED, "from SP 130"),
            ]),
        ])

    return html.Div([
        html.Div(style={"marginBottom":"14px"}, children=[
            html.Div("Scenario Lab", style={"fontSize":"16px","fontWeight":"600","color":TEXT}),
            html.Div("Launch any scenario and watch the system respond in real time.",
                     style={"fontSize":"12px","color":DIM,"marginTop":"3px"}),
        ]),
        html.Div(className="scenario-grid", children=cards),
        guidance,
    ])


def _metric(label, val, col, sub):
    return html.Div(className="metric-card", children=[
        html.Div(label, className="metric-label"),
        html.Div(val,   className="metric-val",   style={"color":col}),
        html.Div(sub,   className="metric-sub"),
    ])


def perf_tab():
    dp=sim.dp; rp=sim.rp; bp=sim.bp; vfd=sim.vfd; sf=sim.sf
    hs=sim.health
    dev=abs(dp-130) if not sf else 0

    checks=[
        ("Discharge within ±13 psi", dev<=13,  f"Δ {dev:.1f} psi"),
        ("Recycle tank < 6.5 psi",   rp<6.5,   f"{rp:.2f} psi"),
        ("Recycle tank < 7.0 psi",   rp<7.0,   f"{rp:.2f} psi"),
        ("VFD in range (< 85%)",      vfd<85,   f"{vfd:.1f}%"),
        ("No sensor faults",          not sf,   "OK" if not sf else "FAULT"),
        ("Compressor running",        sim.running, "Yes" if sim.running else "No"),
    ]
    passed = sum(1 for _,ok,_ in checks if ok)
    score  = int(passed/len(checks)*100)
    scol   = GREEN if score>=80 else AMBER if score>=50 else RED

    spec_rows = [html.Div(className="spec-row",
                          style={"background":rgba(RED,0.05) if not ok else "transparent"},
                          children=[
        html.Span("✓" if ok else "✗", className="spec-icon", style={"color":GREEN if ok else RED}),
        html.Span(lbl, className="spec-label"),
        html.Span(val, className="spec-val",  style={"color":GREEN if ok else RED}),
    ]) for lbl,ok,val in checks]

    hist_rows = []
    for r in sim.log[:8]:
        d=SCENARIOS.get(r.get("scenario",""),{})
        ok=r["passed"]
        hist_rows.append(html.Tr([
            html.Td(d.get("label",r.get("scenario","")), style={"color":TEXT}),
            html.Td(f"{r['peak_dev']:.1f} psi",
                    style={"color":GREEN if r["peak_dev"]<=13 else RED,"textAlign":"right","fontFamily":"'JetBrains Mono',monospace"}),
            html.Td(f"{r['settling_time']}s" if r.get("settling_time") else "—",
                    style={"color":GREEN if (r.get("settling_time") or 999)<=30 else RED,"textAlign":"right","fontFamily":"'JetBrains Mono',monospace"}),
            html.Td("PASS" if ok else "FAIL",
                    style={"color":GREEN if ok else RED,"fontWeight":"600","textAlign":"center"}),
        ]))
    if not hist_rows:
        hist_rows=[html.Tr([html.Td("Run scenarios in Scenario Lab to populate this table",
                                    colSpan=4, style={"color":MUTED,"padding":"16px","textAlign":"center"})])]

    return html.Div([
        dbc.Row([
            dbc.Col(width=5, children=[
                html.Div(className="card", children=[
                    html.Div(style={"display":"flex","justifyContent":"space-between",
                                    "alignItems":"center","marginBottom":"12px"}, children=[
                        html.Div(className="card-title", style={"marginBottom":"0"}, children="Spec Compliance"),
                        html.Div([
                            html.Span(f"{score}%", style={"fontSize":"28px","fontWeight":"700",
                                                          "color":scol,"fontFamily":"'JetBrains Mono',monospace"}),
                            html.Span(f"  {passed}/{len(checks)}", style={"color":DIM,"fontSize":"12px"}),
                        ]),
                    ]),
                    html.Div(className="prog-track", style={"marginBottom":"12px"}, children=[
                        html.Div(className="prog-fill", style={"width":f"{score}%","background":scol,"height":"4px"}),
                    ]),
                    html.Div(className="spec-table", style={
                        "background":SURFACE,"borderRadius":"8px","overflow":"hidden",
                        "border":f"1px solid {BORDER}",
                    }, children=spec_rows),
                ]),
            ]),
            dbc.Col(width=7, children=[
                html.Div(className="card", style={"marginBottom":"12px"}, children=[
                    _section("Current Scenario Metrics"),
                    html.Div(style={"display":"flex","gap":"10px"}, children=[
                        _metric("Peak Deviation",  f"{sim.peak_dev:.1f} psi", GREEN if sim.peak_dev<=13 else RED, "limit 13 psi"),
                        _metric("Settling Time",   f"{sim.settled_at}s" if sim.settled_at else "—",
                                                   GREEN if (sim.settled_at or 999)<=30 else RED, "limit 30 s"),
                        _metric("Scenario T+",     f"{sim.st}s", BLUE, SCENARIOS[sim.scenario]["label"][:14] if sim.scenario else "None"),
                        _metric("System Health",   f"{hs}%", scol, "> 80% target"),
                    ]),
                ]),
                html.Div(className="card", children=[
                    _section("Scenario History"),
                    html.Div(style={"background":SURFACE,"borderRadius":"8px","overflow":"hidden",
                                   "border":f"1px solid {BORDER}"}, children=[
                        html.Table(className="hist-table", children=[
                            html.Thead(html.Tr([
                                html.Th("Scenario"), html.Th("Peak Dev",style={"textAlign":"right"}),
                                html.Th("Settling",style={"textAlign":"right"}), html.Th("Result",style={"textAlign":"center"}),
                            ])),
                            html.Tbody(hist_rows),
                        ]),
                    ]),
                ]),
            ]),
        ]),
    ])


def data_tab():
    t=list(sim.t_h); dp=list(sim.dp_h); rp=list(sim.rp_h)
    bp=list(sim.bp_h); vfd=list(sim.vfd_h); n=len(t)

    preview=[]
    for i in range(max(0,n-12),n):
        preview.append(html.Tr([
            html.Td(str(t[i]),  style={"color":DIM}),
            html.Td(str(dp[i]) if dp[i] is not None else "—", style={"color":BLUE,"textAlign":"right"}),
            html.Td(f"{rp[i]:.2f}",  style={"color":GREEN,"textAlign":"right"}),
            html.Td(f"{bp[i]:.2f}",  style={"color":ORANGE,"textAlign":"right"}),
            html.Td(f"{vfd[i]:.1f}", style={"color":PURPLE,"textAlign":"right"}),
        ]))
    if not preview:
        preview=[html.Tr([html.Td("No data — simulation not started", colSpan=5,
                                  style={"color":MUTED,"padding":"20px","textAlign":"center"})])]

    return html.Div([
        dbc.Row([
            dbc.Col(width=3, children=[
                html.Div(className="card", children=[
                    _section("Export"),
                    html.Div(style={"display":"flex","flexDirection":"column","gap":"6px","marginBottom":"14px"}, children=[
                        _stat("Records",  str(n)),
                        _stat("Duration", f"{t[-1] if t else 0} s"),
                        _stat("Scenario", SCENARIOS[sim.scenario]["label"] if sim.scenario else "None"),
                        _stat("State",    sim.state),
                    ]),
                    html.Button(
                        ["💾  Download CSV  ", html.Span(f"({n} rows)", style={"color":DIM,"fontSize":"10px"})],
                        id="download-btn", className="ctrl-btn",
                        style={"width":"100%","background":rgba(BLUE,0.08),
                               "borderColor":rgba(BLUE,0.3),"color":"#60a5fa"},
                    ),
                    html.Div(style={"marginTop":"14px","borderTop":f"1px solid {BORDER}","paddingTop":"14px"}, children=[
                        html.Div("Columns", className="card-title"),
                        *[html.Div(style={"display":"flex","alignItems":"center","gap":"7px","marginBottom":"5px"},children=[
                            html.Div(style={"width":"8px","height":"8px","borderRadius":"2px",
                                            "background":c,"flexShrink":"0"}),
                            html.Span(lbl, style={"fontSize":"11px","color":DIM}),
                          ]) for lbl,c in [("Time_s",MUTED),("PT_DISCHARGE_psi",BLUE),
                                            ("PT_RECYCLE_TANK_psi",GREEN),("PT_BUFFER_TANK_psi",ORANGE),
                                            ("VFD_SPEED_pct",PURPLE)]],
                    ]),
                ]),
            ]),
            dbc.Col(width=9, children=[
                html.Div(className="card", children=[
                    _section("Data Preview — last 12 rows"),
                    html.Div(className="data-preview", children=[
                        html.Table([
                            html.Thead(html.Tr([
                                html.Th("Time (s)"),
                                html.Th("PT_DISCHARGE",    style={"color":BLUE,"textAlign":"right"}),
                                html.Th("PT_RECYCLE_TANK", style={"color":GREEN,"textAlign":"right"}),
                                html.Th("PT_BUFFER_TANK",  style={"color":ORANGE,"textAlign":"right"}),
                                html.Th("VFD_SPEED_%",     style={"color":PURPLE,"textAlign":"right"}),
                            ])),
                            html.Tbody(preview),
                        ]),
                    ]),
                ]),
            ]),
        ]),
    ])

def _stat(label, val):
    return html.Div(style={"display":"flex","justifyContent":"space-between"}, children=[
        html.Span(label, style={"fontSize":"11px","color":MUTED}),
        html.Span(val,   style={"fontSize":"11px","color":TEXT,
                                "fontFamily":"'JetBrains Mono',monospace"}),
    ])

# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("\n" + "─"*44)
    print("  FBPU HMI  →  http://localhost:8050")
    print("─"*44 + "\n")
    app.run(debug=False, host="localhost", port=8050)
