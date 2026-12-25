import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import compute
import storage
from config import INCOME_COMPONENTS as COMPONENTS
from ui import (
    CHART_TEXT, FS_CAPTION, accent_primary, edit_card, has_edits,
    inr_axis, inr_short, load_all, page_header, reopen, resync, save_failed, saved,
    section, slice_sig, style_fig, track_disk, version_key, year_picker,
)

d = load_all()
active = page_header("Income", d.profiles, d.root)
PRIMARY = accent_primary()  # per-person colour

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
ss = st.session_state

# Income over time, on top.
visible = d.income[d.income["profile"] == active.key]
if not visible.empty:
    section("Income over time")
    totals = visible.assign(total=visible[COMPONENTS].sum(axis=1)).groupby("year")["total"].sum()
    yr = totals.index.astype(int).astype(str)
    f = go.Figure()
    f.add_bar(x=yr, y=totals, name="Income", marker_color=PRIMARY)
    # YoY income growth above each bar, so the raise is visible at a glance.
    growth = ["" if pd.isna(v) else f"{v:+.0f}%" for v in totals.pct_change() * 100]
    # A job change is named next to the raise it explains.
    jc = visible.groupby("year")["job_change"].max()
    growth = [" · ".join(filter(None, [g, "job change" if jc.loc[y] > 0 else ""]))
              for g, y in zip(growth, totals.index)]
    f.add_trace(go.Scatter(
        x=yr, y=totals, mode="text", text=growth, textposition="top center",
        textfont=dict(size=11, color=CHART_TEXT), showlegend=False, hoverinfo="skip",
        cliponaxis=False))
    f.update_layout(xaxis=dict(type="category"), showlegend=False)
    inr_axis(f, totals.max())
    style_fig(f, height=280)
    st.plotly_chart(f, width="stretch", config={"displayModeBar": False})

section("Enter income")
st.caption("Pick a year and fill the 12 months. Salary, bonus, and anything else (RSU vesting, an FD or RD maturing) under Other.")

year = year_picker(compute.selectable_years(d.income, d.contributions, active.key))


def disk_rows(yr):
    return d.income[(d.income["profile"] == active.key) & (d.income["year"] == yr)]


def annual(yr):
    return disk_rows(yr)[COMPONENTS].sum().sum()


def saved_job_change(yr):
    rows = disk_rows(yr)
    return bool(rows["job_change"].max()) if not rows.empty else False


def rows_sig(rows):
    """An order-independent fingerprint of a year's income rows, for detecting
    whether the on-disk data changed (or whether a save would be a no-op)."""
    return slice_sig(rows, ["month", *COMPONENTS, "job_change"])


def grid_sig(grid):
    """What's typed in a grid, for telling an edited one from an untouched one."""
    return slice_sig(grid, ["Month", *COMPONENTS])


def fresh_grid(yr):
    grid = pd.DataFrame({"Month": MONTHS})
    for component in COMPONENTS:
        grid[component] = 0.0  # not 0: pandas won't put paise in a whole-number column
    mine = disk_rows(yr)
    if not mine.empty:
        for _, r in mine.iterrows():
            grid.loc[int(r["month"]) - 1, COMPONENTS] = [r[c] for c in COMPONENTS]
    else:
        # New year: carry only the latest salary — a bonus or one-off "other"
        # isn't a recurring monthly amount.
        grid["salary"] = round(compute.current_salary(d.income, active.key, yr - 1))
    grid["Total"] = grid[COMPONENTS].sum(axis=1)
    return grid


with edit_card(f"Enter {year}"):
    base = f"inc_{active.key}_{year}"
    gkey, skey, jkey = f"{base}_grid", f"{base}_seed", f"{base}_jc"
    okey, vkey = f"{base}_opened", version_key(skey)  # the grid as it opened, before any typing
    start, start_jc = fresh_grid(year), saved_job_change(year)
    touched = gkey in ss and (
        has_edits(f"{base}_{ss.get(vkey, 0)}") or grid_sig(ss[gkey]) != grid_sig(ss[okey][0])
        or ss.get(jkey, start_jc) != ss[okey][1])
    track_disk(skey, rows_sig(disk_rows(year)), f"{year}'s income", touched, reset_keys=(gkey, jkey))
    # An untouched new year follows the salary it's pre-filled from.
    if gkey in ss and not touched and grid_sig(start) != grid_sig(ss[okey][0]):
        reopen(skey, reset_keys=(gkey,))
        ss[skey] = rows_sig(disk_rows(year))
    if gkey not in ss:
        ss[gkey], ss[okey] = start, (start, start_jc)
        ss.setdefault(vkey, 0)

    edited = st.data_editor(
        ss[gkey], num_rows="fixed", hide_index=True, width="stretch", height="content",
        key=f"{base}_{ss[vkey]}",
        column_config={
            "Month": st.column_config.TextColumn("Month", disabled=True),
            "salary": st.column_config.NumberColumn("Salary (₹)", required=True, format="localized"),
            "bonus": st.column_config.NumberColumn("Bonus (₹)", required=True, format="localized"),
            "other": st.column_config.NumberColumn("Other (₹)", required=True, format="localized"),
            "Total": st.column_config.NumberColumn("Total (₹)", disabled=True, format="localized"),
        },
    )
    # Recompute the (disabled) Total live as the user types.
    resync(gkey, vkey, edited.assign(Total=edited[COMPONENTS].sum(axis=1)), ["Total"])

    job_change = st.checkbox("Job change this year?", value=start_jc, key=jkey)
    filled = int((edited[COMPONENTS].fillna(0) != 0).any(axis=1).sum())
    total = edited[COMPONENTS].sum().sum()
    prev_total = annual(year - 1)
    delta = f"{100 * (total - prev_total) / prev_total:+.0f}% vs {year - 1}" if prev_total else "first year"

    # Does the grid (only its *committed* cells) differ from what's on disk? This
    # is the honest signal: if you typed a value but the cell hasn't committed
    # yet, it isn't here, and this reads "in sync" — telling you the edit hasn't
    # registered before you hit Save.
    preview = edited[COMPONENTS].assign(month=range(1, 13), job_change=int(job_change))
    # An untouched, all-zero grid for a year with nothing saved isn't a change.
    blank_new = disk_rows(year).empty and not edited[COMPONENTS].fillna(0).to_numpy().any()
    pending = not blank_new and rows_sig(preview) != rows_sig(disk_rows(year))
    prefilled = pending and disk_rows(year).empty
    if prefilled:
        st.markdown(f"<div style='color:{PRIMARY};font-weight:600;font-size:{FS_CAPTION}'>"
                    f"● {year} isn't saved yet. Salary is pre-filled from {year - 1}'s last month; "
                    "adjust it, then Save.</div>", unsafe_allow_html=True)
    elif pending:
        st.markdown(f"<div style='color:{PRIMARY};font-weight:600;font-size:{FS_CAPTION}'>"
                    "● Unsaved changes. Press Enter to commit the cell, then Save.</div>",
                    unsafe_allow_html=True)
    else:
        st.markdown(f"<div style='color:var(--muted);font-size:{FS_CAPTION}'>"
                    "✓ In sync with saved data. Nothing to save.</div>",
                    unsafe_allow_html=True)

    b2, b3 = st.columns([1, 3])
    if b2.button("Save", key=f"{base}_save", type="primary"):
        current = rows_sig(disk_rows(year))
        new = edited[COMPONENTS].copy()
        new["profile"], new["year"], new["month"] = active.key, year, range(1, 13)
        new["job_change"] = int(job_change)
        new = new[storage.INCOME_COLUMNS]
        if blank_new or rows_sig(new) == current:
            # Nothing to write. Most often the last-typed cell never committed:
            # Streamlit's editor only captures a cell once it loses focus.
            st.toast("Nothing saved: your last edit hasn't committed.", icon=":material/warning:")
            st.warning("**No changes to save.** If you just typed a value, press **Enter** "
                       "(or click another cell) to commit it. The number turns from an "
                       "editing box into plain text. Then Save. Nothing was written.")
        else:
            others = d.income[~((d.income["profile"] == active.key) & (d.income["year"] == year))]
            merged = pd.concat([others, new], ignore_index=True)
            try:
                storage.validate_income(merged, d.profiles)
                storage.save_income(d.root, merged)
                reopen(skey, reset_keys=(gkey,))
                saved(f"Saved: {inr_short(total)} across {filled} month{'s' if filled != 1 else ''} of {year}.")
            except Exception as exc:
                save_failed(exc, skey, reset_keys=(gkey,))
    b3.markdown(
        f"<div style='padding-top:.4rem;color:var(--muted)'>{filled} of 12 months {'filled in' if pending else 'entered'} &nbsp;·&nbsp; "
        f"<b style='color:var(--text)'>{inr_short(total)}</b> for {year} ({delta})</div>",
        unsafe_allow_html=True,
    )
