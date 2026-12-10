import html
import subprocess
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

CSV = Path(__file__).with_name("jobs.csv")
STATUS_BG = {
    "DELAYED": "#fca5a5",
    "WAITING PARTS": "#fb923c",
    "TODAY": "#93c5fd",
    "IN SHOP": "#fff3b0",
    "SENT OUT": "#fff3b0",
    "UPCOMING": "#ffffff",
}
STATUS_RANK = {"DELAYED": 0, "WAITING PARTS": 1, "TODAY": 2, "IN SHOP": 3, "SENT OUT": 4, "UPCOMING": 5}
TECHS = ["DANIEL", "ELOY", "JOSE", "TALLER"]
TH = (
    "background:#000;color:#fff;font-weight:700;text-align:center;"
    "border:1px solid #000;padding:2px 4px;line-height:1.15;font-size:12px"
)
TD = (
    "text-align:center;border:1px solid #000;padding:2px 4px;line-height:1.15;"
    "vertical-align:middle;color:#111;background:{bg};font-size:12px;font-weight:700"
)
SUM_TH = (
    "background:#fff;color:#111;font-weight:700;text-align:center;"
    "border:1px solid #ccc;padding:0 4px;line-height:1.1;font-size:10px"
)
SUM_TD = (
    "text-align:center;background:#fff;color:#111;font-weight:700;"
    "border:1px solid #ccc;padding:0 4px;line-height:1.1;font-size:10px"
)

st.set_page_config(
    page_title="Pro Dental Repair – Pending Jobs",
    page_icon="🦷",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def last_updated(path: Path) -> str:
    try:
        stamp = subprocess.check_output(
            ["git", "log", "-1", "--format=%cs", "--", path.name],
            cwd=path.parent,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if stamp:
            return stamp
    except (OSError, subprocess.CalledProcessError):
        pass
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")


def pieces(value: str) -> list[str]:
    return [part.strip() for part in str(value).split(" / ")]


def techs_of(value: str) -> list[str]:
    return [part.upper() for part in pieces(value)]


def summary_html(frame: pd.DataFrame) -> str:
    rows = {
        "DELAYED": lambda r: int(r["DAYS LATE"]) > 0,
        "WAITING PARTS": lambda r: r["STATUS"] == "WAITING PARTS",
        "IN SHOP": lambda r: r["STATUS"] in {"IN SHOP", "SENT OUT"},
    }
    head = "".join(
        f'<th style="{SUM_TH}">{html.escape(col)}</th>' for col in ["", *TECHS, "TOTAL"]
    )
    body = []
    for label, test in rows.items():
        cells = [f'<td style="{SUM_TD}">{label}</td>']
        counts = []
        for name in TECHS:
            n = sum(1 for _, r in frame.iterrows() if name in techs_of(r["TECH"]) and test(r))
            counts.append(n)
            cells.append(f'<td style="{SUM_TD}">{n}</td>')
        cells.append(f'<td style="{SUM_TD}">{sum(counts)}</td>')
        body.append("<tr>" + "".join(cells) + "</tr>")
    totals = [
        sum(1 for _, r in frame.iterrows() if name in techs_of(r["TECH"])) for name in TECHS
    ]
    foot = [f'<td style="{SUM_TD}"><b>TOTAL</b></td>']
    foot += [f'<td style="{SUM_TD}"><b>{n}</b></td>' for n in totals]
    foot.append(f'<td style="{SUM_TD}"><b>{sum(totals)}</b></td>')
    body.append("<tr>" + "".join(foot) + "</tr>")
    table = (
        '<table style="border-collapse:collapse;width:auto;margin:0">'
        f"<thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"
    )
    return (
        '<div style="display:flex;justify-content:flex-end;margin-top:0.85rem;margin-bottom:-0.85rem">'
        f"{table}</div>"
    )


def job_order(frame: pd.DataFrame) -> pd.DataFrame:
    ranked = frame.copy()
    ranked["_tech"] = ranked["TECH"].map(lambda v: TECHS.index(techs_of(v)[0]) if techs_of(v)[0] in TECHS else 9)
    ranked["_days"] = ranked["DAYS LATE"].astype(int)
    ranked["_rank"] = ranked["STATUS"].map(lambda v: STATUS_RANK.get(v, 9))
    ranked = ranked.sort_values(
        ["_tech", "_days", "_rank"], ascending=[True, False, True], kind="stable"
    )
    return ranked.drop(columns=["_tech", "_days", "_rank"])


def table_html(frame: pd.DataFrame) -> str:
    columns = list(frame.columns)
    head = "".join(f'<th style="{TH}">{html.escape(col)}</th>' for col in columns)
    rows = []
    for rec in frame.to_dict("records"):
        cells = []
        for col in columns:
            bg = "#ffffff"
            if col == "STATUS":
                bg = STATUS_BG.get(str(rec[col]).strip().upper(), "#ffffff")
            if col == "DAYS LATE":
                days = int(rec[col])
                bg = "#fca5a5" if days > 0 else "#ffffff"
                body = str(days) if days > 0 else "-"
            elif col == "JOB":
                body = "#" + html.escape(str(rec[col]))
            else:
                body = "<br>".join(html.escape(part) for part in pieces(rec[col]))
            cells.append(f'<td style="{TD.format(bg=bg)}">{body}</td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return (
        '<table style="border-collapse:collapse;width:100%;font-size:12px">'
        f"<thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )


st.html(
    """
    <style>
    header[data-testid="stHeader"] { height: 0; min-height: 0; background: transparent; }
    table th, table td, table th *, table td * { font-weight: 700; }
    .stMain,
    [data-testid="stMain"],
    .block-container,
    [data-testid="stMainBlockContainer"],
    [data-testid="stAppViewBlockContainer"] {
      padding-left: 0.5rem;
      padding-right: 0.5rem;
      max-width: 100%;
    }
    .block-container,
    [data-testid="stMainBlockContainer"],
    [data-testid="stAppViewBlockContainer"] {
      padding-top: 0.5rem; padding-bottom: 0.25rem;
    }
    [data-testid="stHeading"],
    [data-testid="stHeading"] :is(h1, h2, h3) {
      margin: 0; padding: 0; line-height: 1.15;
    }
    [data-testid="stHorizontalBlock"] { align-items: flex-start; }
    [data-testid="stHorizontalBlock"] [data-testid="stElementContainer"] { margin: 0; }
    [data-testid="stVerticalBlock"] { gap: 0.35rem; }
    </style>
    """
)


@st.fragment(run_every=300)
def show_jobs():
    frame = pd.read_csv(CSV, dtype=str, keep_default_na=False, encoding="utf-8")
    frame = frame.apply(lambda col: col.str.strip().replace("", "-"))
    title_col, summary_col = st.columns([1.5, 1], vertical_alignment="top", gap="small")
    with title_col:
        st.subheader("Pro Dental Repair – Pending Jobs")
    with summary_col:
        st.html(summary_html(frame))
    query = st.text_input("Search", placeholder="Filter rows").strip()
    if query:
        needle = query.lower()
        frame = frame[
            frame.apply(lambda row: needle in " ".join(row.astype(str)).lower(), axis=1)
        ]
    frame = job_order(frame)
    st.html(table_html(frame))
    st.caption(f"jobs.csv last updated {last_updated(CSV)}")


show_jobs()
