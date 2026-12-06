"""The trial-recruitment search as a local web page.

    streamlit run app.py -- --db <data>/trial_recruitment/pancreaticcancer/recruitment.db \
        --contacts <data>/trial_recruitment/contacts.db   (from studies/trial_recruitment)
"""
import argparse
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import contacts  # noqa: E402
import invitation  # noqa: E402
from search import SEVERITIES, SEXES, Criteria, Person, load_people, search  # noqa: E402
from utilities.db import open_db  # noqa: E402

ROLE_LABELS = {"patient": "Patients", "carer": "Carers", "unclear": "Role unclear"}
FIELD_LABELS = {
    "role": "Role", "relation": "Patient is the author's", "deceased": "Patient has died", "age": "Age",
    "sex": "Sex", "country": "Country", "state": "State", "city": "City", "condition": "Condition",
    "treatment": "Treatment tried", "keyword": "Keyword",
}


def day(seconds: int | None) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%d %b %Y") if seconds else "?"


@st.cache_resource(show_spinner="Loading the database", max_entries=2)
def load_study(db_path: Path, modified: float) -> tuple[list[Person], str]:
    """(people, corpus summary) for a database, loaded again when the file changes."""
    with closing(open_db(db_path)) as conn:
        posts, first, last = conn.execute("SELECT COUNT(*), MIN(post_date), MAX(post_date) FROM posts").fetchone()
        model = conn.execute("SELECT json_extract(config, '$.model') FROM extraction_runs "
                             "WHERE extraction_type = 'demographics' ORDER BY run_id DESC").fetchone()
        summary = f"{posts:,} posts and comments, {day(first)} to {day(last)}, read by {model[0] if model and model[0] else 'no model yet'}"
        return load_people(conn), summary


def role_label(person: Person) -> str:
    return "Unclear" if person.role == "unclear" else ROLE_LABELS[person.role][:-1]


def common(people: list[Person], kind: str, top: int = 60) -> list[str]:
    """The names most people have, to offer as suggestions."""
    counts = Counter(fact.value for person in people for fact in person.facts if fact.field == kind)
    return [name for name, _ in counts.most_common(top)]


def terms_box(label: str, options: list[str], join: str, examples: tuple[str, str], explain: str) -> tuple[list[str], bool, list[str]]:
    """The names a person must have, AND or OR between them, and the names that leave a person out.

    Returns (names, whether one is enough, names to leave out). Call it inside a bordered container.
    """
    names = st.multiselect(label, options, accept_new_options=True, help=explain,
                           placeholder=f"Pick or type, for example {examples[0]}")
    join = st.segmented_control(f"{label}: AND or OR", ["AND", "OR"], default=join, label_visibility="collapsed",
                                format_func={"AND": "AND: every one", "OR": "OR: at least one"}.get) or join
    excluded = st.multiselect(f"NOT: leave out anyone with any of these {label.lower()}", options,
                              accept_new_options=True, placeholder=f"Pick or type, for example {examples[1]}")
    shown = [f" {join} ".join(names), "NOT " + " OR ".join(excluded) if excluded else ""]
    if names or excluded:
        st.caption("Matches: " + ", ".join(part for part in shown if part))
    return names, join == "OR", excluded


def bars(counts: dict[str, int], height_per_bar: int = 34) -> go.Figure:
    """Horizontal bars in one hue with the value at each tip, in the order given."""
    color = "#338ced" if st.context.theme.type == "dark" else "#257de0"
    labels = [label if len(label) <= 48 else f"{label[:47]}…" for label in counts]  # each step's start differs
    figure = go.Figure(go.Bar(  # a long label is cut, and shown whole on hover
        x=list(counts.values()), y=labels, customdata=list(counts), orientation="h", width=0.55,
        marker={"color": color, "cornerradius": 4}, text=[f"{count:,}" for count in counts.values()],
        textposition="outside", cliponaxis=False, hovertemplate="%{customdata}: %{x:,} people<extra></extra>"))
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
        sexes = st.pills("Sex", SEXES, selection_mode="multi", format_func=str.capitalize)
        with st.container(border=True):
            conditions, any_condition, exclude_conditions = terms_box(
                "Conditions", common(people, "condition"), "AND", ("PDAC", "diabetes"),
                explain="Matches whole words of a condition's name, or of its canonical name, as the pipeline's "
                     "condition filter does. NOT also leaves out conditions stated as resolved.")
            severities = st.pills("Severity, when stated", SEVERITIES, selection_mode="multi",
                                  format_func=str.capitalize)
        with st.container(border=True):
            treatments, any_treatment, exclude_treatments = terms_box(
                "Treatments tried", common(people, "treatment"), "OR", ("folfirinox", "gemcitabine"),
                explain="A treatment counts when one of the person's posts names it. Turn on the switch below to "
                     "count only the author's own reported use; NOT always leaves out anyone whose posts name it.")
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
        # A year by default: the corpus also holds the older posts that start its comments' threads, some from 2016
        active = st.selectbox("Posted within", [None, 30, 90, 180, 365], index=4,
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
        exclude_conditions=exclude_conditions, severities=severities, treatments=treatments,
        any_treatment=any_treatment, exclude_treatments=exclude_treatments,
        reported_use_only=reported_use_only, keywords=keywords, active_within_days=active,
        include_unknown=include_unknown, include_deceased=include_deceased,
        include_minor_authors=include_minor_authors)


def contact_note(person: Person, contacted: dict[str, tuple[str, int]]) -> str:
    status, when = contacted.get((person.username or "").lower(), ("", 0))
    return f"{status.capitalize()} {day(when)}" if status else ""


def reddit_name(username: str) -> str:
    return "u/" + username.replace("_", "\\_")  # an underscore pair would turn part of the name italic


def people_table(people: list[Person], contacted: dict[str, tuple[str, int]]) -> pd.DataFrame:
    return pd.DataFrame([{
        "Username": person.label, "Contacted": contact_note(person, contacted), "Role": role_label(person),
        "Patient": "the author" if person.role == "patient" else person.relation or "", "Sex": person.sex or "",
        "Age": "" if person.age is None else f"{person.age:.0f}",
        "Lives in": ", ".join(filter(None, (person.city, person.location))),
        "Conditions": person.named("condition"), "Treatments tried": person.named("treatment"), "Posts": person.posts,
        "Last posted": person.last_active, "Newest post": person.url,
    } for person in people])


def invitation_form() -> tuple[str, str]:
    """(subject, message) for the Message button, from invitation.txt, editable here for this session."""
    subject, message = invitation.split(invitation.template())
    with st.sidebar.expander("Invitation message"):
        st.caption("Sent by you, one person at a time, from Reddit's own message page. {username} becomes the "
                   "person's username. Use the trial's approved wording, and never mention what they posted.")
        return st.text_input("Subject", subject), st.text_area("Message", message, height=260)


def save(contacts_path: Path, username: str, status: str) -> None:
    try:
        contacts.record(contacts_path, username, status)
    except (sqlite3.Error, OSError) as error:
        st.error(f"Nothing was recorded: {error}")
        st.stop()
    st.rerun()


def show_person(person: Person, subject: str, message: str, contacts_path: Path,
                contacted: dict[str, tuple[str, int]]) -> None:
    who = {"patient": " The patient is the author.",
           "carer": f" The patient is the author's {person.relation or 'relative'}."}.get(person.role, "")
    if person.username:
        st.subheader(f"[{reddit_name(person.username)}](https://www.reddit.com/user/{person.username})")
    else:
        st.subheader(f"Person {person.label}")
    st.caption(f"{role_label(person)}.{who} "
               f"{person.posts} post{'' if person.posts == 1 else 's'}, last posted {person.last_active}.")
    if person.username:
        status, when = contacted.get(person.username.lower(), (None, 0))
        draft = invitation.PLACEHOLDER in subject + message
        buttons = st.container(horizontal=True)
        buttons.link_button(f"Message {reddit_name(person.username)} on Reddit",
                            invitation.compose_link(person.username, subject, message),
                            icon=":material/mail:", disabled=draft or status is not None)
        if buttons.button("I sent it", icon=":material/done:", disabled=draft or status is not None,
                          help="Record that you sent the invitation, so nobody sends it again."):
            save(contacts_path, person.username, contacts.MESSAGED)
        if buttons.button("They opted out", icon=":material/block:", disabled=status == contacts.OPTED_OUT,
                          help="Record that they'd rather not hear from us. Nobody can message them again."):
            save(contacts_path, person.username, contacts.OPTED_OUT)
        st.caption({
            contacts.OPTED_OUT: f"Opted out on {day(when)}. Don't contact them again.",
            contacts.MESSAGED: f"Messaged on {day(when)}. If they reply that they'd rather not hear from us, "
                               "press They opted out.",
        }.get(status, "Replace the placeholder invitation in the sidebar first." if draft else
              "Opens Reddit's message page with this invitation filled in. Nothing is sent until you press Send "
              "there; then press I sent it."))
    def order(fact) -> int:  # as FIELD_LABELS lists the fields
        return list(FIELD_LABELS).index(fact.field) if fact.field in FIELD_LABELS else len(FIELD_LABELS)

    facts = pd.DataFrame([{
        "What": FIELD_LABELS.get(fact.field, fact.field), "Value": fact.value, "Detail": fact.detail or "",
        "In the author's words": fact.quote or "", "Post": fact.url,
    } for fact in sorted(person.facts, key=order)])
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
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", type=Path, help="a recruitment database the main pipeline built")
    parser.add_argument("--contacts", type=Path, help="who was messaged or opted out; one for every community")
    args = parser.parse_args()
    db_path, contacts_path = args.db, args.contacts
    if (db_path is None or not db_path.exists() or contacts_path is None or not contacts_path.exists()
            or not contacts.is_record(contacts_path)):
        st.error(f"No database at {db_path}, or no contact record at {contacts_path}. Start the page with -- --db "
                 "<path> --contacts <path>; the study's README.md says how to build the one and create the other.")
        st.stop()
    wal = db_path.with_name(f"{db_path.name}-wal")  # a run still writing changes this, not the database file
    people, summary = load_study(db_path, max(path.stat().st_mtime for path in (db_path, wal) if path.exists()))
    with closing(open_db(db_path)) as conn:
        result = search(conn, people, criteria_form(people))
    subject, message = invitation_form()

    st.title("Trial recruitment search")
    st.caption(f"{db_path.parent.name}: {summary}.")
    roles = result.breakdowns["Role"]
    tiles = st.columns(4)
    tiles[0].metric("People matching", f"{result.matched:,}")
    tiles[1].metric("Of all authors", f"{result.matched / max(len(people), 1):.1%}", help=f"{len(people):,} authors in the database")
    tiles[2].metric("Patients writing themselves", f"{roles.get('patient', 0):,}")
    tiles[3].metric("Patients written about by a carer", f"{roles.get('carer', 0):,}")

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
    try:
        contacted = contacts.statuses(contacts_path)
    except (sqlite3.Error, OSError) as error:  # unread, an opt-out could be messaged
        st.error(str(error))
        st.stop()
    table = people_table(result.people, contacted)
    st.caption("Select a row to see the author's own words for each value.")
    chosen = st.dataframe(
        table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
        key=f"people-{hash(tuple(person.person_id for person in result.people))}",  # a new result starts with no row picked
        column_config={"Newest post": st.column_config.LinkColumn(display_text="Open post"),
                       "Conditions": st.column_config.TextColumn(width="medium"),
                       "Treatments tried": st.column_config.TextColumn(width="medium")})
    left, right, _ = st.columns([2, 2, 5])
    # Post text can start like a formula; quoted, a spreadsheet shows the cell instead of running it.
    safe = table.map(lambda cell: f"'{cell}" if isinstance(cell, str) and cell.startswith(("=", "+", "-", "@", "\t", "\r")) else cell)
    left.download_button("Download list (CSV)", safe.to_csv(index=False), f"{db_path.parent.name}_matches.csv", "text/csv")
    right.download_button("Download quotes (JSON)", result.model_dump_json(indent=2), f"{db_path.parent.name}_matches.json",
                          "application/json")
    if chosen.selection.rows:
        show_person(result.people[chosen.selection.rows[0]], subject, message, contacts_path, contacted)


main()
