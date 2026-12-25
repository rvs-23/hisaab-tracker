"""Streamlit presentation helpers: data loading, formatting, and styling.

Colours and labels come from ``config``; this module re-exports the names that
views use so a view imports everything it needs from one place.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from contextlib import contextmanager

import pandas as pd
import streamlit as st

import storage
from audit import last_entry
from models import Profile
from config import (  # re-exported for views
    CARD_BG, CARD_BORDER, CATEGORY_LABELS, CHART_TEXT, DEFAULT_ACCENTS,
    GRID, HOUSEHOLD_KEY, INK, MUTED, NEEDS, ON_TRACK_PCT, PROFILE_ACCENTS, SAND,
    STRIP_BORDER, STRIP_BG, STRIP_TEXT,
)


class Data:
    """A snapshot of every data file for one page render.

    Nothing is cached: each view re-reads from disk, so edits show up on the
    next refresh.
    """

    def __init__(self, root, config, profiles, income, targets, contributions, adjustments):
        self.root = root
        self.config = config
        self.profiles = profiles
        self.income = income
        self.targets = targets
        self.contributions = contributions
        self.adjustments = adjustments


def load_all() -> Data:
    """Loads and validates the whole data folder, or stops the page on error.

    Returns:
        A populated ``Data`` instance.
    """
    try:
        root = storage.data_dir()
        config = storage.load_config(root)
        profiles = storage.load_profiles(root, config)
        income = storage.load_income(root, profiles)
        targets = storage.load_targets(root, config, profiles)
        contributions = storage.load_contributions(root, config, profiles)
        adjustments = storage.load_adjustments(root, profiles)
    except Exception as exc:
        st.error(f"Could not load data: {exc}")
        st.stop()
    return Data(root, config, profiles, income, targets, contributions, adjustments)


# Type scale: the only font sizes custom HTML may use, smallest to largest.
# One hierarchy level = one size (Material-style), instead of per-spot one-offs.
FS_LABEL = ".72rem"    # uppercase micro-labels: tile captions, section labels
FS_CAPTION = ".78rem"  # muted supporting lines under values
FS_BODY = ".85rem"     # running text, table cells
FS_TITLE = ".95rem"    # section / chart / card titles
FS_VALUE = "1.35rem"   # standard KPI value
FS_HERO = "1.9rem"     # hero KPI value


# Formatting helpers.

def inr(value: float) -> str:
    """Formats rupees with Indian digit grouping, e.g. ``₹12,34,567``."""
    value = round(value)
    sign = "-" if value < 0 else ""
    digits = str(abs(value))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while head:
            groups.insert(0, head[-2:])
            head = head[:-2]
        digits = ",".join(groups + [tail])
    return f"{sign}₹{digits}"


def inr_short(value: float) -> str:
    """Formats rupees compactly for metric cards, e.g. ``₹55.8L`` or ``₹3.40Cr``."""
    value = round(value)
    magnitude = abs(value)
    sign = "-" if value < 0 else ""
    if magnitude >= 1_00_00_000:
        return f"{sign}₹{magnitude / 1_00_00_000:.2f}Cr"
    if magnitude >= 1_00_000:
        return f"{sign}₹{magnitude / 1_00_000:.1f}L"
    return inr(value)


def _nice_step(rough_step: float) -> float:
    """Rounds a raw step up to the nearest 1/2/5×10ⁿ "nice" value."""
    rough_step = max(rough_step, 1.0)
    exp = math.floor(math.log10(rough_step))
    base = rough_step / 10**exp
    nice = 1 if base <= 1 else 2 if base <= 2 else 5 if base <= 5 else 10
    return nice * 10**exp


def inr_axis(fig, max_value: float, axis: str = "y", step: float | None = None,
             min_value: float = 0.0, min_step: float | None = None, minor: int = 0) -> None:
    """Sets compact lakh/crore ₹ tick labels on a Plotly axis.

    Plotly's ``tickformat="~s"`` renders ₹ amounts as "2M" — the wrong idiom for
    Indian rupees. This computes 4–6 round tick values sized to ``max_value``
    (steps in thousands, lakhs, or crores as the magnitude demands) and sets
    ``tickvals``/``ticktext`` using ``inr_short`` for the labels.

    Args:
        fig: The Plotly figure to update in place.
        max_value: The largest ₹ value the axis needs to cover.
        axis: Which axis to format, ``"x"`` or ``"y"``.
        step: Optional fixed tick spacing in rupees (e.g. 10_00_000 for 10L
            gridlines); ``None`` picks a nice step automatically.
        min_value: The lowest value the axis must cover — pass the data's
            minimum when a series goes negative, else the axis shows only ₹0
            and nothing below.
        min_step: Floor for the automatic step (e.g. 1_00_00_000 to never draw
            gridlines closer than 1Cr). The step still grows past it as the data
            demands, so a large scenario doesn't end up with thirty lines.
            Ignored when ``step`` is given.
        minor: Unlabelled gridlines between labelled ones, as subdivisions of
            each step (4 puts a faint line every quarter step). 0 for none.
    """
    max_value = max(float(max_value), 1.0)
    min_value = min(float(min_value), 0.0)
    step = step or _nice_step((max_value - min_value) / 5)
    if min_step:
        step = max(step, min_step)
    lo = math.floor(min_value / step) * step
    tickvals = [lo]
    while tickvals[-1] < max_value:
        tickvals.append(tickvals[-1] + step)
    # Round ticks read better bare: ₹10L, not ₹10.0L.
    ticktext = [re.sub(r"\.0+(?=L|Cr)", "", inr_short(v)) for v in tickvals]
    # hoverformat stops Plotly's default SI hover ("2.5M"); full rupees with
    # separators is the best d3 can do (no lakh grouping in its locale).
    kwargs = dict(tickvals=tickvals, ticktext=ticktext, hoverformat=",.0f")
    if minor:
        kwargs["minor"] = dict(tick0=lo, dtick=step / minor, showgrid=True,
                               gridcolor=STRIP_BORDER, griddash="dot")
    if axis == "y":
        fig.update_yaxes(**kwargs)
    else:
        fig.update_xaxes(**kwargs)


def tint(hex_color: str, fraction: float) -> str:
    """Lightens a hex colour by mixing it toward white.

    Used to build a same-hue family for chart fills (e.g. one bar segment per
    year, oldest lightest) — never for text, which must keep its own
    contrast-checked colour.

    Args:
        hex_color: A ``#rrggbb`` colour.
        fraction: How far toward white to mix, 0–1. 0 returns the colour
            unchanged; 1 returns white. E.g. 0.55 is much lighter.

    Returns:
        The mixed colour as ``#rrggbb``.
    """
    hex_color = hex_color.lstrip("#")
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (0, 2, 4))
    mix = lambda c: round(c + (255 - c) * fraction)
    return f"#{mix(r):02x}{mix(g):02x}{mix(b):02x}"


def pretty_category(category: str) -> str:
    """Returns the display label for an asset-class category key."""
    return CATEGORY_LABELS.get(category, category.replace("_", " ").capitalize())


# Per-profile accents.

def accent_primary() -> str:
    """The active person's primary accent (actuals / current year)."""
    return st.session_state.get("_accent_primary", DEFAULT_ACCENTS[0])


def accent_secondary() -> str:
    """The active person's secondary accent (planned / projected / target)."""
    return st.session_state.get("_accent_secondary", DEFAULT_ACCENTS[1])


def planned_fill() -> str:
    """Bar fill for planned money: the secondary accent, lightened so the plan
    recedes behind the actual bar beside it. Fills only, never text."""
    return tint(accent_secondary(), 0.45)


def _set_accents(profile_key: str) -> None:
    """Stores the active person's accent pair so views and helpers can read it."""
    primary, secondary = PROFILE_ACCENTS.get(profile_key, DEFAULT_ACCENTS)
    st.session_state["_accent_primary"] = primary
    st.session_state["_accent_secondary"] = secondary


# Styling.

_ROOT_VARS = (
    f"--text:{INK};--muted:{MUTED};--card-bg:{CARD_BG};--card-border:{CARD_BORDER};"
    f"--strip-bg:{STRIP_BG};--strip-border:{STRIP_BORDER};--strip-text:{STRIP_TEXT};"
)


def inject_theme() -> None:
    """Defines the CSS variables and classes our custom HTML uses (the font is
    set by ``.streamlit/config.toml``)."""
    st.markdown(
        f"<style>"
        f":root{{{_ROOT_VARS}}}"
        # Streamlit leaves 6rem above the title; 1.5rem still clears its toolbar.
        f"[data-testid='stMainBlockContainer']{{padding-top:1.5rem;padding-bottom:4rem}}"
        f"h1,h2,h3{{letter-spacing:-0.01em;}}"
        f".ht{{border-collapse:collapse;width:100%;font-size:{FS_BODY}}}"
        f".ht th{{text-align:right;color:var(--muted);font-weight:600;padding:6px 10px;border-bottom:1px solid var(--card-border)}}"
        f".ht td{{text-align:right;padding:6px 10px;border-bottom:1px solid var(--card-border);color:var(--text)}}"
        f".ht th:first-child,.ht td:first-child{{text-align:left}}"
        f".ht tr.cur td{{background:var(--strip-bg);font-weight:600}}"
        f".ht tr.proj td{{color:var(--muted);font-style:italic}}"
        # metric tiles: one shared class so a row of tiles reads as one clean
        # header — uniform min-height regardless of how many sub-lines each has
        f".tile{{border:1px solid var(--card-border);border-radius:12px;padding:14px 16px;"
        f"background:var(--card-bg);height:100%;min-height:8rem;display:flex;flex-direction:column;"
        # cancels the -1rem Streamlit puts under every markdown block, which
        # otherwise butts tiles against whatever comes next
        f"margin-bottom:1rem}}"
        # the (?) of a tile sits inside its corner instead of beside it, so every
        # tile in a row is the same width; a chart title's sits right after its text
        f".stMarkdown:has(.tile),.stMarkdown:has(.tile)>div{{position:relative;width:100%}}"
        f".stMarkdown:has(.tile):has(label) .lbl{{padding-right:1.4rem}}"
        f".stMarkdown:has(.tile) label{{position:absolute;top:12px;right:12px;margin:0}}"
        f".stMarkdown:has(.ct)>div{{justify-content:flex-start;align-items:center;gap:.4rem}}"
        f".stMarkdown:has(.ct) [data-testid='stMarkdownContainer']{{width:auto;flex:0 1 auto;margin-bottom:0}}"
        f".tile .lbl{{font-size:{FS_LABEL};color:var(--muted);text-transform:uppercase;"
        f"letter-spacing:.05em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}"
        f".tile .val{{font-weight:700;margin-top:3px;line-height:1.1}}"
        f".tile .sub{{font-size:{FS_CAPTION};color:var(--muted);margin-top:3px}}"
        # bigger brand: st.logo caps the height; let it grow (stacked logo fits the slim rail)
        f"[data-testid='stLogo'],[data-testid='stSidebarLogo']{{height:3rem!important;width:auto!important}}"
        f"</style>",
        unsafe_allow_html=True,
    )


def inject_accent(primary: str) -> None:
    """Paints Streamlit's own widgets in the active person's accent.

    ``.streamlit/config.toml`` sets a single static ``primaryColor`` for the
    whole app and can't vary per person, so the native Save button, links, and
    focus accents would stay neutral while charts/tiles turn to the profile
    colour. This re-applies the accent every render (page_header calls it), so
    the colour carries everywhere and survives Streamlit's CSS teardown on nav.
    """
    st.markdown(
        f"<style>"
        f":root, .stApp {{--primary-color:{primary};}}"
        f"[data-testid='stBaseButton-primary']:not(:disabled){{background-color:{primary}!important;"
        f"border-color:{primary}!important}}"
        f"[data-testid='stBaseButton-primary']:hover{{filter:brightness(.93)}}"
        f"a,a:visited{{color:{primary}}}"
        f"[data-baseweb='checkbox'] [data-testid='stWidgetLabel']~div [aria-checked='true']"
        f"{{background-color:{primary}!important;border-color:{primary}!important}}"
        f"</style>",
        unsafe_allow_html=True,
    )


def metric_tile(col, label: str, value: str, sub: str = "", color: str | None = None,
                big: bool = False, help: str = "") -> None:
    """Renders a bordered KPI tile (uppercase label, bold value, muted sub).

    Args:
        col: The Streamlit container to render into.
        label: Small uppercase caption above the value.
        value: The headline figure.
        sub: Muted supporting line below the value.
        color: Value colour; defaults to the body text colour. Pass an accent
            (``accent_primary()``/``accent_secondary()``) to highlight.
        big: Use the larger value size for hero tiles.
        help: Plain-language explanation shown as an (i) hover tooltip.
    """
    size = FS_HERO if big else FS_VALUE
    col.markdown(
        f"<div class='tile'>"
        f"<div class='lbl'>{label}</div>"
        f"<div class='val' style='font-size:{size};color:{color or 'var(--text)'}'>{value}</div>"
        f"<div class='sub'>{sub}</div></div>",
        unsafe_allow_html=True,
        help=help or None,
    )


def html_table(df: pd.DataFrame, headers: dict, formats: dict | None = None,
               row_class=None) -> None:
    """Renders a read-only DataFrame as a styled HTML table.

    Args:
        df: Rows to render.
        headers: Maps column name to display header; only these columns show.
        formats: Optional map of column name to a value-formatting function.
        row_class: Optional callable mapping a row to a CSS class
            (``"cur"`` highlights, ``"proj"`` mutes).
    """
    formats = formats or {}
    head = "".join(f"<th>{h}</th>" for h in headers.values())
    body = ""
    for _, row in df.iterrows():
        cls = row_class(row) if row_class else ""
        cells = "".join(f"<td>{formats.get(c, str)(row[c])}</td>" for c in headers)
        body += f"<tr class='{cls}'>{cells}</tr>"
    # Wide tables scroll inside their own box instead of spilling past the page.
    st.markdown(f"<div style='overflow-x:auto'><table class='ht'><thead><tr>{head}</tr></thead>"
                f"<tbody>{body}</tbody></table></div>", unsafe_allow_html=True)


def style_fig(fig, height: int = 320):
    """Applies the shared Plotly look (Inter font, transparent bg, soft grid)."""
    fig.update_layout(
        font=dict(family="Inter, sans-serif", size=13, color=INK),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=8, r=8, t=34, b=8), height=height,
        legend=dict(orientation="h", yanchor="bottom", y=1.04, x=0),
        hoverlabel=dict(font_family="Inter", bgcolor="white"),
        bargap=0.35,
    )
    fig.update_xaxes(showgrid=False, zeroline=False, showline=False)
    fig.update_yaxes(showgrid=True, gridcolor=GRID, zeroline=False, showline=False)
    return fig


def section(label: str) -> None:
    """Renders a small uppercase section label to give a page rhythm."""
    st.markdown(
        f"<div style='color:var(--muted);font-size:{FS_LABEL};text-transform:uppercase;"
        f"letter-spacing:.06em;font-weight:600;margin:.9rem 0 .2rem'>{label}</div>",
        unsafe_allow_html=True,
    )


def chart_title(text: str, help: str = "") -> None:
    """The one style for chart/section headings inside a page.

    Every view uses this instead of hand-rolled ``st.markdown`` titles, so the
    same hierarchy level always looks the same.

    Args:
        text: The heading.
        help: Optional plain-language note shown as an (i) hover tooltip.
    """
    # Streamlit's native ``help`` rather than a hand-rolled ``title`` attribute:
    # the HTML sanitizer strips ``title``, so the old (i) glyph never showed
    # anything on hover.
    st.markdown(
        f"<div class='ct' style='font-weight:600;font-size:{FS_TITLE};color:var(--text);"
        f"margin:.5rem 0 .4rem'>{text}</div>",
        unsafe_allow_html=True,
        help=help or None,
    )


def resync(grid_key: str, version_key: str, recomputed, derived_cols: list[str]) -> None:
    """Keeps a data_editor's disabled/derived columns live.

    A disabled column shows the value from the editor's data argument, which lags
    a user's edit by one rerun. Call this right after the editor with the grid
    whose derived columns you've recomputed from the edits; if any changed, it
    stores the new grid and bumps the widget key so the editor re-renders with
    the fresh values immediately.

    Args:
        grid_key: Session key holding the editor's data grid.
        version_key: Session key holding the editor's version (suffix its key).
        recomputed: The edited grid with derived columns recomputed.
        derived_cols: Columns to compare to detect a change.
    """
    # Series.equals treats NaNs in the same spot as equal — a plain != would see
    # NaN != NaN and rerun forever.
    if grid_key in st.session_state and any(
        not recomputed[c].equals(st.session_state[grid_key][c]) for c in derived_cols
    ):
        st.session_state[grid_key] = recomputed
        st.session_state[version_key] += 1
        st.rerun()
    st.session_state[grid_key] = recomputed


def slice_sig(df: pd.DataFrame, columns: list[str]) -> tuple:
    """An order-independent fingerprint of a dataframe slice.

    Used to tell whether the on-disk rows behind an editor changed while it was
    open. Every value is canonicalised to a string (floats to 2 dp, NaN to an
    empty string) so the tuple is hashable, comparable, and free of the
    int-vs-float and NaN-vs-NaN noise that a naive compare trips on.

    Args:
        df: The slice to fingerprint (a single profile/year, say).
        columns: Columns to include, in a fixed order.
    """
    if df is None or df.empty:
        return ()

    def norm(v) -> str:
        if isinstance(v, bool):
            return str(v)
        if isinstance(v, (int, float)):
            return "" if v != v else f"{float(v):.2f}"  # v != v is the NaN test
        return str(v)

    return tuple(sorted(
        tuple(norm(v) for v in row)
        for row in df[columns].itertuples(index=False, name=None)
    ))


def version_key(seed_key: str) -> str:
    """The session key holding an editor's version; suffix its widget key with it."""
    return f"{seed_key}__ver"


def has_edits(widget_key: str) -> bool:
    """Whether a ``data_editor`` holds typed changes (edited, added or deleted rows)."""
    return any((st.session_state.get(widget_key) or {}).values())


def reopen(seed_key: str, reset_keys: tuple[str, ...] = ()) -> None:
    """Makes an editor start over from disk on its next draw.

    Bumping the version gives the widget a new key, so edits the browser still
    holds for the old one can't be applied on top of the new rows.

    Args:
        seed_key: Session key of the editor's opening fingerprint.
        reset_keys: Session keys holding the editor's own copy of the data.
    """
    for key in (seed_key, *reset_keys):
        st.session_state.pop(key, None)
    st.session_state[version_key(seed_key)] = st.session_state.get(version_key(seed_key), 0) + 1


def track_disk(seed_key: str, sig, label: str, touched: bool,
               reset_keys: tuple[str, ...] = ()) -> None:
    """Keeps an open editor level with the data on disk. Call before drawing it.

    Records the fingerprint of what the editor opened on. If the disk has
    changed since (another tab, an import), an editor nobody has typed in
    refreshes quietly; one with edits warns and reloads (``stale_since_open``).

    Args:
        seed_key: Session key for the fingerprint.
        sig: Fingerprint of the rows on disk now (``slice_sig``, or a value).
        label: Human name of what changed, for the warning.
        touched: Whether the editor holds unsaved edits.
        reset_keys: Session keys holding the editor's own copy of the data.
    """
    if st.session_state.get(seed_key, sig) != sig:
        if touched:
            stale_since_open(seed_key, sig, label, reset_keys)
        reopen(seed_key, reset_keys)
    st.session_state[seed_key] = sig


def stale_since_open(seed_key: str, current_sig, label: str,
                     reset_keys: tuple[str, ...] = ()) -> bool:
    """Returns True if the on-disk slice changed since the editor opened.

    The guard every multi-tab save needs: two tabs (or two people) editing the
    same slice would otherwise silently overwrite each other. On a conflict it
    warns, reopens the editor, and reruns so the page reloads the newer data;
    the caller should stop before writing.

    Args:
        seed_key: The key ``track_disk`` stored the opening fingerprint under.
        current_sig: Fingerprint of the same slice read fresh from disk now.
        label: Human name of what changed, for the warning ("2025's contributions").
        reset_keys: Session keys holding the editor's own copy of the data.
    """
    seeded = st.session_state.get(seed_key)
    if seeded is not None and seeded != current_sig:
        flash("warning", f"{label} changed on disk since you opened this. Reloaded with "
                         "the newer data, so please redo your edit.")
        reopen(seed_key, reset_keys)
        st.rerun()
        return True
    return False


def flash(kind: str, message: str) -> None:
    """Queues a message to show at the top of the page on the next run.

    A message rendered right before ``st.rerun()`` is wiped by the rerun, so a
    save confirmation or a "reloaded" warning would never be seen. Queue it
    here instead; ``page_header`` renders and clears it.

    Args:
        kind: ``"success"``, ``"warning"`` or ``"error"`` — the ``st`` call used.
        message: Markdown text to show.
    """
    st.session_state["_flash"] = (kind, message)


def saved(message: str = "Saved.") -> None:
    """Confirms a successful save and reruns so the page shows the new data."""
    flash("success", message)
    st.rerun()


def save_failed(exc: Exception, seed_key: str, reset_keys: tuple[str, ...] = ()) -> None:
    """Reports a failed save honestly.

    ``storage.AuditLogError`` means the CSV *was* written and only its audit
    record failed, so it must not read as "Not saved" — the page reloads with
    the new data and says the change went through unaudited. The editor is
    reopened in that case, as after any save, so the next save doesn't see a
    false conflict.
    """
    if isinstance(exc, storage.AuditLogError):
        reopen(seed_key, reset_keys)
        flash("warning", f"Saved, but the audit log (changes.jsonl) could not be written: {exc}")
        st.rerun()
    st.error(f"Not saved: {exc}")


@contextmanager
def edit_card(title: str):
    """A bordered card, headed in the active accent, that marks a 'fill here' zone.

    Use as a context manager; everything in the body renders inside the card::

        with edit_card("Record contributions"):
            edited = st.data_editor(...)
            st.button("Save", ...)
    """
    with st.container(border=True):
        st.markdown(
            f"<div style='font-weight:700;color:{accent_primary()};font-size:{FS_TITLE};margin-bottom:.4rem'>"
            f"{title}</div>",
            unsafe_allow_html=True,
        )
        yield


# Where each data file is edited, for the "last entry" line.
FILE_PAGES = {"income.csv": "Income", "contributions.csv": "Investments",
              "targets.csv": "Budget", "adjustments.csv": "Investments"}


def last_entry_text(root, profile_keys: list[str], today=None) -> str:
    """Says when any of these people last saved data, e.g.
    ``Last entry 27 Oct 2026 (Investments), 3 days ago``.

    Empty when nothing has been logged for them yet.
    """
    found = [e for e in (last_entry(root, k) for k in profile_keys) if e is not None]
    if not found:
        return ""
    ts, filename = max(found)
    days = ((today or dt.date.today()) - ts.date()).days
    ago = "today" if days <= 0 else "yesterday" if days == 1 else f"{days} days ago"
    return f"Last entry {ts:%-d %b %Y} ({FILE_PAGES.get(filename, filename)}), {ago}"


def household_profile(profiles: list[Profile]) -> Profile:
    """The combined view of everyone, shaped like a Profile so pages can take it.

    Built with ``model_construct`` because it has no allocation of its own;
    pages check ``is_household`` and aggregate the real people instead.
    """
    return Profile.model_construct(
        key=HOUSEHOLD_KEY, name="Household",
        birth_year=min(p.birth_year for p in profiles),
        forward_increment_pct=sum(p.forward_increment_pct for p in profiles) / len(profiles),
        default_target={},
    )


def is_household(profile: Profile) -> bool:
    return profile.key == HOUSEHOLD_KEY


def active_profile_key() -> str | None:
    """The profile the URL (or this session) asks for, before any page validates it.

    ``app.py`` uses it to pick the nav; ``page_header`` does the real resolving.
    """
    return st.query_params.get("profile") or st.session_state.get("active_profile")


def _keep_year() -> None:
    """Copies the picker's choice to the shared year before the page reruns."""
    st.session_state["year"] = st.session_state["year_pick"]


def year_picker(years: list[int]) -> int:
    """The one year filter, top right of the page header.

    The choice lives in session state (and the URL's ``?year=``), so picking a
    year on one page carries to every other page. Call after ``page_header``.

    Args:
        years: The years this page can show.

    Returns:
        The selected year.
    """
    year = st.session_state.get("year")
    if year is None and str(st.query_params.get("year", "")).isdigit():
        year = int(st.query_params["year"])
    if year not in years:
        this_year = dt.date.today().year
        year = this_year if this_year in years else years[-1]
    st.session_state["year"] = st.session_state["year_pick"] = year
    slot = st.session_state.get("_year_slot") or st
    slot.selectbox("Year", years, key="year_pick", on_change=_keep_year)
    st.query_params["year"] = str(year)
    return int(year)


def page_header(title: str, profiles, root=None, allow_household: bool = False):
    """Renders the page title and resolves the active person from the URL.

    Routing is per person via the ``?profile=<key>`` query param: one active
    profile at a time, so each page renders a single person's data (no overlay).
    There's deliberately **no on-page switcher** — you pick a person by setting
    the URL once (e.g. ``?profile=cheeni``) and it sticks across pages via session
    state, so the whole app follows your choice. Defaults to the alphabetically-
    first name (Brownie). No name is shown; the person is told apart by the
    page's **accent colour scheme** (a small bar in that accent sits under the
    title).

    Args:
        root: Data folder; when given, a muted line under the title says when
            this person last saved data (from the audit log).
        allow_household: Whether this page has a combined view. Pages that
            edit one person's rows don't; asked for ``household``, they fall
            back to the default person.

    Returns:
        The active Profile.
    """
    inject_theme()
    keys = [p.key for p in profiles] + ([HOUSEHOLD_KEY] if allow_household else [])
    default = min(profiles, key=lambda p: p.name).key

    if st.query_params.get("profile") == HOUSEHOLD_KEY and not allow_household:
        # A per-person page opened as the household (say, the URL's profile was
        # edited here): its overview is the household Dashboard. Switching pages
        # clears the URL's parameters, so the choice has to be remembered first.
        st.session_state["active_profile"] = HOUSEHOLD_KEY
        try:
            st.switch_page("views/dashboard.py")
        except st.errors.StreamlitAPIException:
            pass  # rendered on its own, outside the app's navigation (tests)
    if st.query_params.get("profile") in keys:
        active = st.query_params["profile"]
    else:
        active = st.session_state.get("active_profile", default)
    if active not in keys:
        active = default
    st.session_state["active_profile"] = active
    st.query_params["profile"] = active  # keep the URL shareable/bookmarkable
    _set_accents(active)
    inject_accent(accent_primary())  # native widgets follow the active person too

    if active == HOUSEHOLD_KEY:
        profile = household_profile(profiles)
        people = [p.key for p in profiles]
    else:
        profile = next(p for p in profiles if p.key == active)
        people = [active]
    left, right = st.columns([5, 1], vertical_alignment="bottom")
    left.title(title)
    st.session_state["_year_slot"] = right  # year_picker draws here, top right
    st.markdown(
        f"<div style='margin:-.6rem 0 .9rem'>"
        f"<span style='display:inline-block;width:34px;height:5px;border-radius:3px;"
        f"background:{accent_primary()}'></span></div>",
        unsafe_allow_html=True,
    )
    note = last_entry_text(root, people) if root is not None else ""
    st.markdown(f"<div style='color:var(--muted);font-size:{FS_LABEL};margin:-.5rem 0 .6rem'>"
                f"{note}</div>", unsafe_allow_html=True)
    # Always claim the slot, filled or not, so a flash never shifts the page's
    # element positions between runs.
    slot = st.empty()
    queued = st.session_state.pop("_flash", None)
    if queued:
        kind, message = queued
        getattr(slot, kind)(message)
    return profile
