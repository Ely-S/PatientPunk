"""The trial-recruitment search as a local web page.

    streamlit run recruitment/app.py -- pancreaticcancer     (from studies/trial_recruitment)
"""
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from recruitment import DATABASE, invitation, study_dir
from recruitment.search import Criteria, Person, load_people, search

ROLE_LABELS = {"patient": "Patients", "carer": "Carers", "unclear": "Role unclear"}
FIELD_LABELS = {
    "role": "Role", "relation": "Patient is the author's", "deceased": "Patient has died", "age": "Age",
    "sex": "Sex", "country": "Country", "state": "State", "city": "City", "condition": "Condition",
    "treatment": "Treatment tried", "keyword": "Keyword",
}


@st.cache_resource(show_spinner="Loading the database", max_entries=2)
def load_study(db_path: Path, modified: float) -> tuple[list[Person], str]:
    """(people, corpus summary) for a database, loaded again when the file changes."""
    with closing(sqlite3.connect(db_path)) as conn:
        posts, first, last = conn.execute("SELECT COUNT(*), MIN(post_date), MAX(post_date) FROM posts").fetchone()
        model = conn.execute("SELECT json_extract(config, '$.model') FROM extraction_runs "
                             "WHERE extraction_type = 'demographics' ORDER BY run_id DESC").fetchone()
        day = lambda seconds: datetime.fromtimestamp(seconds, UTC).strftime("%d %b %Y") if seconds else "?"
        summary = f"{posts:,} posts and comments, {day(first)} to {day(last)}, read by {model[0] if model else 'no model yet'}"
        return load_people(conn), summary


def common(people: list[Person], kind: str, top: int = 60) -> list[str]:
    """The names most people have, to offer as suggestions."""
    counts = Counter(f.value for p in people for f in p.facts if f.field == kind)
    return [name for name, _ in counts.most_common(top)]


def bars(counts: dict[str, int], height_per_bar: int = 34) -> go.Figure:
    """Horizontal bars in one hue with the value at each tip, in the order given."""
    color = "#338ced" if st.context.theme.type == "dark" else "#257de0"
    figure = go.Figure(go.Bar(
        x=list(counts.values()), y=list(counts), orientation="h", width=0.55,
        marker={"color": color, "cornerradius": 4}, text=[f"{n:,}" for n in counts.values()],
        textposition="outside", cliponaxis=False, hovertemplate="%{y}: %{x:,} people<extra></extra>"))
    figure.update_layout(
        height=height_per_bar * len(counts) + 24, margin={"l": 0, "r": 48, "t": 4, "b": 4}, showlegend=False,
        xaxis={"visible": False}, yaxis={"autorange": "reversed", "ticks": "", "automargin": True})
    return figure


def criteria_form(people: list[Person]) -> Criteria:
    with st.sidebar:
        st.header("Eligibility criteria")
        st.caption("Each criterion describes the patient. Location is the author's.")
        roles = st.pills("The author is", list(ROLE_LABELS), default=["patient", "carer"], selection_mode="multi",
                         format_func={"patient": "The patient", "carer": "A carer", "unclear": "Unclear"}.get)

        st.subheader("Patient")
        limit_age = st.toggle("Limit age")
        age_min, age_max = st.slider("Age", 0, 100, (50, 80), disabled=not limit_age)
        sexes = st.pills("Sex", ["female", "male", "non-binary"], selection_mode="multi", format_func=str.capitalize)
        conditions = st.multiselect("Conditions", common(people, "condition"), accept_new_options=True,
                                    placeholder="Pick or type, for example pancrea",
                                    help="Matches the start of any word in a condition's name.")
        any_condition = st.segmented_control("Conditions needed", ["All", "Any"], default="All") == "Any"
        severities = st.pills("Severity, when stated", ["mild", "moderate", "severe"], selection_mode="multi",
                              format_func=str.capitalize)
        treatments = st.multiselect("Treatments tried", common(people, "treatment"), accept_new_options=True,
                                    placeholder="Pick or type, for example folfirinox",
                                    help="A treatment counts when one of the person's posts names it. "
                                         "Turn on the switch below to count only the author's own reported use.")
        any_treatment = st.segmented_control("Treatments needed", ["All", "Any"], default="Any") != "All"
        reported_use_only = st.toggle("Only the author's own reported use",
                                      help="Leave out treatments a person's posts only name. Carers write about "
                                           "the patient's treatment, so theirs are always counted as named.")

        st.subheader("Author's location")
        country = st.text_input("Country", placeholder="United States")
        state = st.text_input("State or province", placeholder="Texas")
        city = st.text_input("City")

        st.subheader("Posts")
        keywords = st.multiselect("Any of these phrases", [], accept_new_options=True,
                                  placeholder="Type a phrase, for example stage IV")
        active = st.selectbox("Posted within", [None, 30, 90, 180],
                              format_func=lambda days: "Any time" if days is None else f"The last {days} days of the data")

        st.subheader("Include")
        include_unknown = st.toggle("People whose age, sex or location is unknown",
                                    help="Most authors never state all three. Off: a filter on one keeps only "
                                         "people who stated it.")
        include_deceased = st.toggle("Patients reported to have died")
        include_minor_authors = st.toggle("Authors who may be under 18")
    return Criteria(
        roles=roles, age_min=age_min if limit_age else None, age_max=age_max if limit_age else None, sexes=sexes,
        country=country, state=state, city=city, conditions=conditions, any_condition=any_condition,
        severities=severities, treatments=treatments, any_treatment=any_treatment,
        reported_use_only=reported_use_only, keywords=keywords, active_within_days=active,
        include_unknown=include_unknown, include_deceased=include_deceased,
        include_minor_authors=include_minor_authors)


def people_table(people: list[Person]) -> pd.DataFrame:
    def named(person: Person, kind: str) -> str:
        return ", ".join(f.value for f in person.facts if f.field == kind)

    return pd.DataFrame([{
        "Username": p.username or f"#{p.person_id[:10]}", "Role": ROLE_LABELS[p.role][:-1] if p.role != "unclear" else "Unclear",
        "Patient": "the author" if p.role == "patient" else p.relation or "", "Sex": p.sex or "",
        "Age": "" if p.age is None else f"{p.age:.0f}", "Lives in": ", ".join(filter(None, (p.city, p.location))),
        "Conditions": named(p, "condition"), "Treatments tried": named(p, "treatment"), "Posts": p.posts,
        "Last active": p.last_active, "Newest post": p.url,
    } for p in people])


def invitation_form() -> tuple[str, str]:
    """(subject, message) for the Message button, from invitation.txt, editable here for this session."""
    subject, message = invitation.split(invitation.TEMPLATE)
    with st.sidebar.expander("Invitation message"):
        st.caption("Sent by you, one person at a time, from Reddit's own message page. {username} becomes the "
                   "person's username. Use the trial's approved wording, and never mention what they posted.")
        return st.text_input("Subject", subject), st.text_area("Message", message, height=260)


def show_person(person: Person, subject: str, message: str) -> None:
    who = {"patient": " The patient is the author.",
           "carer": f" The patient is the author's {person.relation or 'relative'}."}.get(person.role, "")
    if person.username:  # an underscore pair would turn part of the name italic
        st.subheader(f"[u/{person.username.replace('_', chr(92) + '_')}](https://www.reddit.com/user/{person.username})")
    else:
        st.subheader(f"Person #{person.person_id[:10]}")
    st.caption(f"{ROLE_LABELS[person.role][:-1] if person.role != 'unclear' else 'Role unclear'}.{who} "
               f"{person.posts} post{'' if person.posts == 1 else 's'}, last active {person.last_active}.")
    if person.username:
        draft = invitation.PLACEHOLDER in subject + message
        st.link_button(f"Message u/{person.username.replace('_', chr(92) + '_')} on Reddit",
                       invitation.compose_link(person.username, subject, message),
                       icon=":material/mail:", disabled=draft)
        st.caption("Replace the placeholder invitation in the sidebar first." if draft else
                   "Opens Reddit's message page with this invitation filled in. Nothing is sent until you press Send there.")
    facts = pd.DataFrame([{
        "What": FIELD_LABELS.get(f.field, f.field), "Value": f.value, "Detail": f.detail or "",
        "In the author's words": f.quote or "", "Post": f.url,
    } for f in sorted(person.facts, key=lambda f: list(FIELD_LABELS).index(f.field) if f.field in FIELD_LABELS else 99)])
    st.dataframe(facts, hide_index=True, width="stretch", column_config={
        "Post": st.column_config.LinkColumn(display_text="Open post"),
        "Detail": st.column_config.TextColumn(width="medium"),
        "In the author's words": st.column_config.TextColumn(width="large")})


def main() -> None:
    st.set_page_config(page_title="Trial recruitment search", page_icon=":material/person_search:", layout="wide")
    if st.get_option("server.address") not in ("localhost", "127.0.0.1", "::1"):  # it names people
        st.error("This page shows usernames beside health details, so it runs for this computer only. Start it from "
                 "studies/trial_recruitment, which sets that, or add --server.address localhost.")
        st.stop()
    subreddit = sys.argv[1] if len(sys.argv) > 1 else "pancreaticcancer"
    try:
        db_path = study_dir(subreddit) / DATABASE
    except ValueError as error:
        st.error(str(error))
        st.stop()
    if not db_path.exists():
        st.error(f"No database for r/{subreddit} at {db_path}. Build it with the main pipeline: see the study's README.md.")
        st.stop()
    people, summary = load_study(db_path, db_path.stat().st_mtime)
    with closing(sqlite3.connect(db_path)) as conn:
        result = search(conn, people, criteria_form(people))
    subject, message = invitation_form()

    st.title("Trial recruitment search")
    st.caption(f"r/{subreddit}: {summary}.")
    roles = result.breakdowns["Role"]
    tiles = st.columns(4)
    tiles[0].metric("People matching", f"{result.matched:,}")
    tiles[1].metric("Of all authors", f"{result.matched / max(len(people), 1):.1%}", help=f"{len(people):,} authors in the database")
    tiles[2].metric("Patients writing themselves", f"{roles.get('patient', 0):,}")
    tiles[3].metric("Patients written about by a carer", f"{roles.get('carer', 0):,}")
    st.info("Every value here was read from public Reddit posts by a language model (LLM) and can be wrong. "
            "Open the linked post and check the quote before contacting anyone.",
            icon=":material/info:")

    funnel, breakdown = st.columns([3, 2], gap="large")
    with funnel:
        st.subheader("Who is left after each criterion")
        st.plotly_chart(bars(dict(result.funnel), 38), config={"displayModeBar": False})
        with st.expander("Show as a table"):
            st.dataframe(pd.DataFrame(result.funnel, columns=["Criterion", "People left"]), hide_index=True)
    with breakdown:
        st.subheader("The people who match")
        for tab, (name, counts) in zip(st.tabs(list(result.breakdowns)), result.breakdowns.items()):
            order = sorted(counts.items(), key=lambda item: int(item[0][:-1]) if item[0] != "unknown" else 999) if name == "Age" else Counter(counts).most_common(8)
            with tab:
                if order:
                    st.plotly_chart(bars({label[:1].upper() + label[1:]: n for label, n in order}), config={"displayModeBar": False}, key=f"breakdown-{name}")
                else:
                    st.caption("Nobody matches.")

    st.subheader(f"{result.matched:,} people")
    if not result.people:
        st.caption("Nobody matches. Loosen a criterion, or include people whose details are unknown.")
        return
    table = people_table(result.people)
    st.caption("Select a row to see the author's own words for each value.")
    chosen = st.dataframe(
        table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
        key=f"people-{hash(tuple(p.person_id for p in result.people))}",  # a new result starts with no row picked
        column_config={"Newest post": st.column_config.LinkColumn(display_text="Open post"),
                       "Conditions": st.column_config.TextColumn(width="medium"),
                       "Treatments tried": st.column_config.TextColumn(width="medium")})
    left, right, _ = st.columns([2, 2, 5])
    # Post text can start like a formula; quoted, a spreadsheet shows the cell instead of running it.
    safe = table.map(lambda cell: f"'{cell}" if isinstance(cell, str) and cell.startswith(("=", "+", "-", "@", "\t", "\r")) else cell)
    left.download_button("Download list (CSV)", safe.to_csv(index=False), f"{subreddit}_matches.csv", "text/csv")
    right.download_button("Download quotes (JSON)", result.model_dump_json(indent=2), f"{subreddit}_matches.json",
                          "application/json")
    if chosen.selection.rows:
        show_person(result.people[chosen.selection.rows[0]], subject, message)


main()
