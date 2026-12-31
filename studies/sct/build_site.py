"""Build the public website, as plain files, from the study's aggregates and Eli's approved text.

    uv run python studies/sct/build_site.py --results results.json --codebook <codebook.toml> \
        --content content.toml --report data/sct/pilot/report.json --group group_accuracy.json --out site_out [--draft]

results.json comes from analysis.py, report.json from pilot.py score, group_accuracy.json from group_accuracy.py; site/content_example.toml shows the content
file. Nothing here reads the database. It refuses to build while the content isn't approved or complete, or when a
number would be shown for something that did not pass the pilot, unless Eli has chosen to show the medicines'
results as exploratory (medicines_exploratory = true). --draft builds anyway, marks every page DRAFT and
marks each number that isn't validated.
"""
import argparse
import html
import json
import re
import sys
import tomllib
from pathlib import Path

from analysis import MIN_COUNT, MIN_PERCENT, harm
from authors import CDS_GROUPS, DRUGS, NOT_STATED
from pilot import MIN_ALPHA, MIN_SCORE, MIN_TRUE

STYLE = Path(__file__).parent / "site" / "style.css"
ALL, EITHER = "all eligible r/SCT authors", "say they have or suspect CDS"
SCOPES = {ALL: "All eligible r/SCT authors", EITHER: "r/SCT authors who say they have or suspect CDS"}
NEAR = 0.03  # how far under the mark one of precision and recall may be for a "just missed" label
SYMPTOM_GROUPS = (*CDS_GROUPS, "other symptom")
RESEARCH = ("consistent", "in tension", "mixed or indirect evidence", "no directly relevant study found")
RARE = 0.01  # conditions named by a smaller share of authors are folded away
AGES = ("under 25", "25 to 34", "35 to 44", "45 or over")  # shown youngest first; everything else keeps its order
# Every choice made after the results were known. The methods page lists them.
CHANGES = (
    "Symptoms, themes and daily impacts are shown for one group: authors who say they have or suspect CDS. The plan was to show the two apart, but “says they have CDS” just failed our accuracy check by itself. "
    "We chose the joint group, and measured how accurate it is, after the results.",
    "“Says they do not have CDS” had too few examples to check. We use it only to leave authors out, and it no longer stops the site from being published.",
    "A symptom shows a number only if its own label passed or just missed. The plan asked only that its group of symptoms passed.",
    f"Symptoms, themes and impacts that just missed are shown with their number and marked. The rule: either precision or recall is under {MIN_SCORE:.2f} by at most {NEAR:.2f}, and everything else passes. "
    "“Says they have CDS” also fits that rule, but we don’t show it by itself.",
    "Different spellings of the same condition are counted as one. CDS itself, and words that name no condition, are left out of “other conditions”.",
    "“Low motivation” first counted as passed, because its precision of 0.7996 was rounded up to 0.80. It is now marked as just missed.",
    "The number of authors who took each medicine is shown, because those labels passed.",
    "When fewer than 10 authors say a symptom is not true of them, we say so without the count.",
    "The pages were made shorter: definitions, research and limits are folded away, and the published symptoms are in one table.",
)
CODER_KINDS = ("model", "person", "model and person")
PAGES = {"index.html": "What it’s like", "symptoms.html": "Symptoms", "how-it-unfolds.html": "How it unfolds",
         "who.html": "Who reports it", "treatments.html": "What people try", "questions.html": "Open questions", "methods.html": "Methods"}
VERDICTS = {"positive": "Said it helped", "mixed": "Mixed, or said different things at different times", "negative": "Said it didn’t help, or made things worse"}
RESULT_WORDS = {"improved": "Improved", "no change": "No change", "mixed": "Mixed", "worsened": "Worsened", "mixed or worsened": "Mixed or worsened, together"}
NEVER = {r"reddit\.com|redd\.it": "a Reddit link", r"\bu/[\w-]{3,}": "a username",
         r"\b(?:people|patients|adults|children) with (?:cds|sct)\b": 'a claim about "people with CDS" (say "r/SCT authors")'}
esc = html.escape


# ── What may be shown ────────────────────────────────────────────────────────
EXPLORED = ("What the medicines did is shown as exploratory results, although those labels failed our accuracy check, had too few examples or were never checked. "
            "The plan was to show only what passed. We decided this after seeing the results, and we also chose then how to combine each author’s overall verdicts.")
PARAPHRASED = "A few posts were read once more by the AI model, to write the paraphrases. The plan allowed two readings per post."


class Site:
    def __init__(self, results: dict, codebook: dict, content: dict, report: dict | None, draft: bool, group: dict | None = None) -> None:
        self.r, self.content, self.report, self.draft = results, content, report or {}, draft
        self.group = (group or {}).get("pilots", [])  # how the "have or suspect" group scored, the deciding pilot first
        self.published = content.get("published", {})
        self.site = content.get("site", {})
        self.labels = {l["name"]: l for l in codebook["label"]}
        self.findings = content.get("finding", [])
        self.questions = content.get("question", [])
        self.titles = {f["about"]: f["title"] for f in self.findings if f.get("about") in self.labels and f.get("title")}
        self.checked = self.report.get("fields", {})
        self.no_counts = set(content.get("without_counts", []))
        self.explore = content.get("medicines_exploratory") is True  # show what the drugs did even though those labels did not pass

    def coding(self, key: str) -> str:
        """Who did a step: from the content file, else the pilot's report."""
        return str(self.content.get("coding", {}).get(key) or self.report.get(key) or "").strip()

    def fields(self, about: str) -> list[str]:
        """The pilot's fields behind the numbers for a label or a drug."""
        return [f"took {about}", "CDS-symptom effect", "improved", "not improved"] if about in DRUGS else [about]

    def near(self, field: str) -> bool:
        """A symptom, theme or impact that just missed: precision or recall is under the mark by at most NEAR, and
        everything else passes. A status is never shown by itself, so it can't be one."""
        f = self.checked.get(field, {})
        if f.get("result") != "fails" or self.labels.get(field, {}).get("group") in (None, "status"):
            return False
        low, high = sorted((f[k] or {}).get("value", 0) for k in ("precision", "recall"))
        return (f["true_examples"] >= MIN_TRUE and (f["self_agreement"] or 0) >= MIN_ALPHA
                and high >= MIN_SCORE > low >= round(MIN_SCORE - NEAR, 3))

    def counted(self, about: str) -> bool:
        return about not in self.no_counts and (about in DRUGS or self.labels[about]["group"] not in self.no_counts)

    def unchecked(self, about: str) -> list[str]:
        return [f for f in self.fields(about) if self.checked.get(f, {}).get("result") != "passes" and not self.near(f)]

    def full_mark(self, label: str) -> str:
        score = self.content.get("full_reading", {}).get(label)
        if score is None:
            return ""
        return ("Full reading ≥ 0.80" if score == "passed" or score >= MIN_SCORE else f"Full reading {score:.3f} · below 0.80")

    def tag(self, about: str, scores: bool = True) -> str:
        if mark := self.full_mark(about):
            kind = "soft" if "≥" in mark else "tag"
            pilot = " · just missed in pilot" if self.near(about) else ""
            return f' <span class="{kind}">{mark}{pilot}</span>'
        if self.near(about):
            f = self.checked[about]
            return (' <span class="tag">just missed our accuracy mark'
                    + (f': precision {f["precision"]["value"]:.3f}, recall {f["recall"]["value"]:.3f}' if scores else "") + "</span>")
        return ' <span class="tag">not validated</span>' if self.unchecked(about) else ""

    def title(self, field: str) -> str:
        """What a label is called on every page: its finding's title, else its codebook name."""
        return capital(self.titles.get(field, field))

    def name(self, label: str) -> str:
        """For tables, where the full tag would not fit."""
        if mark := self.full_mark(label):
            return f"{self.title(label)} ({mark})"
        return self.title(label) + " (just missed)" * self.near(label)

    def codebook_name(self, label: str) -> str:
        """Said beside a definition when the page uses another title, since definitions refer to labels by name."""
        plain = lambda text: re.sub(r"\W+", " ", text).lower()  # noqa: E731
        return "" if plain(self.title(label)) == plain(label) else f" (“{label}” in our codebook)"

    def group_tag(self) -> str:
        return "" if self.group and self.group[0]["result"] == "passes" else ' <span class="tag">not validated</span>'

    def cell(self, label: str) -> dict:
        return self.r["labels"][EITHER][label]["reports"]

    def why_no_number(self, about: str) -> str:
        f = self.checked.get(about, {})
        if f.get("result") == "fails":
            return "No number: the labels for this failed our accuracy check."
        return "No number: too few examples to check the labels for this." if "too few" in f.get("result", "") else "No number: the labels for this were not checked."

    def label_names(self, groups) -> list[str]:
        """Labels in these groups, most reported first. Those without a number keep the codebook's order, at the end."""
        table = self.r["labels"][EITHER]
        names = [n for n, l in self.labels.items() if l["group"] in groups and n in table]
        return sorted(names, key=lambda n: -table[n]["reports"].get("k", -1) if self.counted(n) else 2)

    def other_groups(self) -> list[str]:
        return [g for g in dict.fromkeys(l["group"] for l in self.labels.values()) if g not in ("status", "trajectory", *SYMPTOM_GROUPS)]

    def problems(self) -> list[str]:
        """Everything that stops this from being published."""
        out = []
        if self.content.get("approved") is not True or not self.content.get("approved_by") or not self.content.get("approved_on"):
            out.append("the content file isn't approved (approved = true, approved_by, approved_on)")
        out += [f"[site] {key} is empty" for key in ("title", "data_from", "data_to", "predictions_url", "personal_stake", "removal_contact", "member_review")
                if not str(self.site.get(key) or "").strip()]
        out += [f"[coding] {key} is empty" for key in ("extracted_by", "themes_read_by", "coded_by") if not self.coding(key)]
        out += [f"[coding] {key} is {mine!r}, but the pilot's report says {self.report[key]!r}"
                for key, mine in self.content.get("coding", {}).items() if mine and self.report.get(key) not in (None, "", mine)]
        if self.coding("coder_kind") not in CODER_KINDS:
            out.append(f"[coding] coder_kind must be one of {', '.join(CODER_KINDS)}")
        if self.coding("coder_kind") == "model and person" and not self.coding("checked_by_hand"):
            out.append("[coding] checked_by_hand is empty: say what the person checked")
        known = set(self.labels) | {l["group"] for l in self.labels.values()} | set(DRUGS)
        out += [f"without_counts names {n!r}, which is not a label, group or drug" for n in sorted(self.no_counts - known)]
        failing: dict[str, list[str]] = {}
        for about in [*(n for n, l in self.labels.items() if l["group"] != "status"), *DRUGS]:
            if self.counted(about):
                for f in self.unchecked(about):
                    failing.setdefault(f, []).append(about)
        for f, users in failing.items():
            out.append(f"{f!r} would be shown with a count but the pilot says: {self.checked.get(f, {}).get('result', 'no result')}"
                       f" (fix it, or add to without_counts: {', '.join(users)})")
        if self.group_tag():
            out.append(f"the group {EITHER!r} would be shown with counts but its accuracy says: {self.group[0]['result'] if self.group else 'not measured (--group)'}")
        if cds := [n for n, l in self.labels.items() if l["group"] in CDS_GROUPS]:
            out += [f"[published] {key} is empty" for key in ("text", "citations") if not self.published.get(key)]
            out += [f"[published.adults] says nothing about {n!r}" for n in cds if not self.published.get("adults", {}).get(n)]
        out += [f"{drug} has no finding, so its page would not say how it relates to research" for drug in DRUGS
                if drug not in {f.get("about") for f in self.findings}]
        for n, f in enumerate(self.findings, 1):
            where = f"finding {n} ({f.get('about', 'no about')})"
            if f.get("about") not in self.labels and f.get("about") not in DRUGS:
                out.append(f"{where}: about is not a codebook label or a drug")
            out += [f"{where}: {key} is empty" for key in ("title", "text", "limits") if not str(f.get(key) or "").strip()]
            if f.get("research") not in RESEARCH:
                out.append(f"{where}: research must be one of {', '.join(RESEARCH)}")
            elif f["research"] == RESEARCH[-1]:
                if not all((f.get("search") or {}).get(k) for k in ("terms", "database", "date")):
                    out.append(f"{where}: give the search used (terms, database, date)")
            elif not f.get("citations"):
                out.append(f"{where}: give at least one citation")
            out += [f"{where}: paraphrase {i} has no checked date" for i, p in enumerate(f.get("paraphrases", []), 1) if not p.get("checked")]
        out += [f"question {n}: {key} is empty" for n, q in enumerate(self.questions, 1) for key in ("title", "plausible", "matters") if not q.get(key)]
        links = [c.get("url", "") for f in [*self.findings, self.published] for c in [*f.get("citations", []), *([f["safety"]] if f.get("safety") else [])]]
        out += [f"not an https link: {u!r}" for u in [*links, self.site.get("predictions_url") or "https://"] if not str(u).startswith("https://")]
        text = json.dumps(self.content, ensure_ascii=False, default=str)
        out += [f"the content file contains {what}: {m[0]!r}" for pattern, what in NEVER.items() if (m := re.search(pattern, text, re.IGNORECASE))]
        return out


# ── Numbers in words ─────────────────────────────────────────────────────────

def percent(x: float, decimals: int = 0) -> str:
    return f"{x * 100:.{decimals}f}%"


def words(cell: dict) -> str:
    """One cell of results.json as a phrase. A percentage always comes with its count and its interval, and has a decimal
    when it is under 5%, so that 10 of 5,598 is not "0%"."""
    match cell.get("shown"):
        case "percent":
            value, low, high = (percent(cell[key], int(cell["share"] < .05)) for key in ("share", "low", "high"))
            return f'{cell["k"]:,} of {cell["n"]:,} authors ({value}; 95% interval {low} to {high})'
        case "count":
            return f'{cell["k"]} of {cell["n"]} authors, too few for a percentage'
        case "too few reports":
            return "too few reports to show (fewer than 10 authors)"
        case "reported by fewer than 10":
            return "reported, by fewer than 10 authors"
        case "none reported":
            return "no reports"
        case "hidden" | "hidden: it would give away a smaller group's count":
            return "hidden, to protect a group of fewer than 10 authors"
        case "given together with worsened":
            return "counted together with worsened"
    raise ValueError(f"unknown cell in results.json: {cell}")


def bar(cell: dict, half: bool = False) -> str:
    """The share, its interval as a thin line and, where asked, the 50% mark. Decoration: words() says it all."""
    if cell.get("shown") != "percent":
        return ""
    low, high = cell["low"] * 100, cell["high"] * 100
    return (f'<span class="track" aria-hidden="true"><i style="width:{cell["share"] * 100:.1f}%"></i>'
            f'<u style="left:{low:.1f}%;width:{high - low:.1f}%"></u>{"<s></s>" if half else ""}</span>')


def figure(what: str, cell: dict, half: bool = False) -> str:
    """``what`` is HTML already."""
    return f'<div class="fig"><span class="what"><b>{what}</b></span>{bar(cell, half)}<span class="say">{esc(capital(words(cell)))}</span></div>'


def differ(a: dict, b: dict) -> bool:
    """Whether two shares disagree: either lies outside the other's interval."""
    return (a.get("shown") == b.get("shown") == "percent"
            and not (a["low"] <= b["share"] <= a["high"] and b["low"] <= a["share"] <= b["high"]))


def table(caption: str, head: list[str], rows: list[list[str]], kind: str = "") -> str:
    """Cells are HTML already."""
    body = "".join("<tr>" + "".join(f'<th scope="row">{c}</th>' if i == 0 else f"<td>{c}</td>" for i, c in enumerate(row)) + "</tr>" for row in rows)
    return (f'<p class="cap" aria-hidden="true">{esc(caption)}</p><div class="scroll" tabindex="0" role="region" aria-label="{esc(caption)}"><table{f' class="{kind}"' if kind else ''} aria-label="{esc(caption)}"><thead><tr>'
            + "".join(f'<th scope="col">{esc(h)}</th>' for h in head) + f"</tr></thead><tbody>{body}</tbody></table></div>")


def capital(text: str) -> str:
    text = text.replace("cds overall", "CDS overall")
    return text if text.startswith("r/SCT") else text[:1].upper() + text[1:]


# ── Findings ─────────────────────────────────────────────────────────────────

def fold(title: str, body: str) -> str:
    return f"<details><summary>{esc(title)}</summary>{body}</details>" if body else ""


def cited(citations: list[dict]) -> str:
    return "".join(f'<p class="soft"><a href="{esc(c.get("url", ""))}">{esc(c.get("text", ""))}</a></p>' for c in citations)


def finding_text(f: dict) -> str:
    """What is always in view: the words, the paraphrases and any safety note."""
    said = "".join(f"<li>{esc(p['text'])}</li>" for p in f.get("paraphrases", []))
    safety = f.get("safety")
    return (f"<p>{esc(f.get('text', ''))}</p>"
            + (f'<h4>What members said, paraphrased</h4><ul class="said">{said}</ul>' if said else "")
            + (f'<div class="notice"><p><b>Safety:</b> {esc(safety["text"])} <a href="{esc(safety["url"])}">Official source</a></p></div>' if safety else ""))


def finding_basis(f: dict) -> str:
    """What is folded away: the research and the limits."""
    if f.get("search"):
        s = f["search"]
        basis = f'<p class="soft">Searched {esc(str(s.get("database", "")))} for “{esc(str(s.get("terms", "")))}” on {esc(str(s.get("date", "")))}.</p>'
    else:
        basis = cited(f.get("citations", []))
    return ((f"<h4>Published research: {esc(f.get('research', 'not filled in yet'))}</h4>" + (f"<p>{esc(f['evidence'])}</p>" if f.get("evidence") else "") + basis)
            + f"<h4>Limits</h4><p>{esc(f.get('limits', 'Not filled in yet.'))}</p>")


def definition(site: Site, name: str) -> str:
    return f'<h4>Counted when{esc(site.codebook_name(name))}</h4><p>{esc(" ".join(site.labels[name]["means"].split()))}</p>'


def denials(site: Site, name: str) -> str:
    cell = site.r["labels"][EITHER][name]["denies"]
    if not site.counted(name) or cell.get("shown") == "none reported":
        return ""
    return f'<p class="soft">Say this is not true of them: {"fewer than 10 authors" if "k" not in cell else esc(words(cell))}.</p>'


def label_card(site: Site, name: str) -> str:
    about = [f for f in site.findings if f.get("about") == name]
    number = figure("Mention this" + site.tag(name) + site.group_tag(), site.cell(name)) if site.counted(name) else f'<p class="soft">{site.why_no_number(name)}</p>'
    return (f'<article class="finding"><h3>{esc(site.title(name))}</h3>{"".join(map(finding_text, about))}{number}'
            + fold("Definition, research and limits", definition(site, name) + denials(site, name) + "".join(map(finding_basis, about))) + "</article>")


def label_section(site: Site, group: str, title: str, intro: str = "") -> str:
    cards = "".join(label_card(site, name) for name in site.label_names([group]))
    return f"<h2>{esc(title)}</h2>{f'<p>{intro}</p>' if intro else ''}{cards}" if cards else ""


def whose(site: Site) -> str:
    """Said once per page, so that each figure doesn't have to."""
    n = next(iter(site.r["labels"][EITHER].values()))["reports"].get("n")
    return (f"<p>Unless a page says otherwise, the numbers are out of the {f'{n:,} ' if n else ''}r/SCT authors who say they have or suspect CDS.{site.group_tag()} "
            'An AI model read and labeled the posts. Another AI model checked its labels on a sample of them. <a href="methods.html">How we counted</a></p>')


def chart(site: Site) -> str:
    """Every label with a number, most mentioned first."""
    names = sorted((n for n, l in site.labels.items() if l["group"] not in ("status", "trajectory") and site.counted(n) and "k" in site.cell(n)), key=lambda n: -site.cell(n)["k"])
    return "".join(figure(esc(site.title(n)) + site.tag(n, scores=False), site.cell(n)) for n in names)


def repeats(site: Site, names: list[str], what: str) -> str:
    """The same counts by posting level and period, which the plan says are shown with every main result."""
    names = [n for n in names if site.counted(n)]
    if not names:
        return ""
    out = ""
    for key, caption in (("labels_by_posting_level", "by how many posts and comments the author wrote"), ("labels_by_period", "by when the author last posted")):
        parts = site.r[key]
        out += table(f"{what} {caption}", ["", *parts], [[esc(site.name(n)), *(esc(words(p[n]["reports"])) for p in parts.values())] for n in names])
    return (f"<details><summary>Does this hold for people who post a lot, or in earlier years?</summary><p>Among {esc(SCOPES[EITHER])}. "
            f"People who post more have more chances to mention something.</p>{out}</details>")


# ── Pages ────────────────────────────────────────────────────────────────────

def index_page(site: Site) -> str:
    groups = site.other_groups()
    links = []
    if topics := site.content.get("topics"):
        remaining = set(site.label_names(groups))
        sections = ""
        for title, labels in [*topics.items(), ("Other experiences", sorted(remaining))]:
            names = [n for n in labels if n in remaining]
            if not names:
                continue
            remaining.difference_update(names)
            anchor = f"topic-{len(links)+1}"
            links.append(f'<li><a href="#{anchor}">{esc(title)}</a></li>')
            sections += f'<h2 id="{anchor}">{esc(title)}</h2>' + "".join(label_card(site, n) for n in names)
    else:
        sections = "".join(label_section(site, g, capital(g if g != "theme" else "what members describe")) for g in groups)
    contents = ('<nav aria-label="On this page"><ul>' + "".join(links) + '</ul></nav>') if links else ""
    feature = ""
    if site.draft and site.site.get("personal_story"):
        talk = "taking part in conversation"
        feature = f"""<section class="finding"><h2>Keeping up with a conversation</h2>
        <p>Members describe finding it hard to respond, keep up or speak up when others are talking. The studies we found focused on children. What does joining in feel like for adults?</p>
        {figure("Mentioned by authors who say they have or suspect CDS" + site.tag(talk), site.cell(talk))}
        <p>Frequent posters had more chances to mention these experiences.</p>
        <a href="story.html">Read the short story about conversation, memory and what the counts miss →</a></section>"""
    points = "".join(f"<li>{esc(point)}</li>" for point in site.site.get("summary", []))
    shown = chart(site)
    rerun = ' Some answers changed between readings. <a href="methods.html#rerun">What changed</a>.' if site.site.get("rerun") else ""
    scores = "Full-reading scores show the lower of precision and recall. Both need to reach 0.80." if site.content.get("full_reading") else ""
    limits = ("<p>We count what people chose to write. A number here is the share of authors who mentioned something, not how common it is. "
              f"Not mentioning something doesn’t mean it is absent. Most authors don’t state their age, so some may be under 18.</p>{whose(site)}")
    return sections and f"""<p class="lead">What members of the r/SCT community on Reddit say about living with cognitive disengagement syndrome
        (CDS, formerly called sluggish cognitive tempo or SCT).</p>
        {feature}{contents}
        {f'<h2>In short</h2><ul class="short">{points}</ul>' if points else ""}
        {f'<h2>What members mention most</h2>{limits}<p>The pilot determined which counts appear. {scores} The thin line on each bar shows the 95% interval.{rerun}</p><div class="chart">{shown}</div>' if shown else ""}
        {"" if shown else limits}{sections}{repeats(site, site.label_names(groups), 'Reports')}"""


def published_table(site: Site) -> str:
    """The 15 published symptoms in one table: the share, or why there is none, and how each held up in adults."""
    names = {"daydreaming": "Daydreaming", "mental confusion": "Mental confusion", "low activity": "Low activity"}
    adults = site.published.get("adults", {})
    rows = [[esc(capital(n)) + f'<br><span class="soft">{names[g]}</span>',
             (esc(capital(words(site.cell(n)))) + site.tag(n)) if site.counted(n) else f'<span class="soft">{site.why_no_number(n)}</span>', esc(adults.get(n, "Not filled in yet"))]
            for g in CDS_GROUPS for n in site.label_names([g])]
    if not rows:
        return ""
    meanings = "<ul>" + "".join(f'<li><b>{esc(capital(n))}</b>: {esc(" ".join(l["means"].split()))}{denials(site, n)}</li>' for n, l in site.labels.items() if l["group"] in CDS_GROUPS) + "</ul>"
    return (table("Published symptoms, and how many authors mention them", ["Symptom", "r/SCT authors", "Research in adults"], rows, "wide")
            + (f"<p>{esc(site.published['text'])}</p>" if site.published.get("text") else "") + cited(site.published.get("citations", [])) + fold("What each symptom means here", meanings))


def symptoms_page(site: Site) -> str:
    listed = published_table(site)
    more = "".join(label_card(site, n) for n in site.label_names(CDS_GROUPS) if any(f.get("about") == n for f in site.findings))
    other = label_section(site, "other symptom", "Also reported", "These are not among the 15 published items. Vague terms such as “brain fog” are kept apart, because people mean different things by them.")
    pairs = [p for p in site.r["symptoms_together"] if all(site.counted(n) for n in p["pair"])][:15]
    together = table(f"Pairs reported by at least 10 {SCOPES[EITHER]}", ["Pair", "Authors who mention both, at any time", "Authors who mention both in one post or comment"],
                     [[esc(" + ".join(map(site.name, p["pair"]))), f'{p["authors_ever"]:,} authors',
                       "fewer than 10 authors" if isinstance(p["authors_same_post"], str) else f'{p["authors_same_post"]:,} authors'] for p in pairs]) if pairs else ""
    if not listed + other:
        return ""
    return f"""<p class="lead">Which symptoms r/SCT authors report, beside the 15 that an international work group found best supported by research.</p>{whose(site)}
        {f"<h2>The published symptoms</h2>{listed}{more}" if listed else ""}{other}
        {f"<h2>Reported together</h2>{fold('Which symptoms the same people mention', together)}" if together else ""}{repeats(site, site.label_names(SYMPTOM_GROUPS), 'Symptoms')}"""


def unfolds_page(site: Site) -> str:
    section = label_section(site, "trajectory", "What authors recall")
    return section and f'<p class="lead">When authors say it began and how it changed.</p><p>This is what people remember, not something measured over time.</p>{section}'


def who_page(site: Site) -> str:
    who = site.r["who"]
    parts = (("age", "Age"), ("sex", "Sex or gender, in authors’ own terms"), ("country", "Country or region"), ("conditions", "Other conditions authors say they have"))
    figures = lambda cells: "".join(figure(esc(capital(value)), cell) for value, cell in cells)  # noqa: E731
    tables = ""
    for key, title in parts:
        cells = sorted(who.get(key, {}).items(), key=lambda v: AGES.index(v[0]) if v[0] in AGES else len(AGES))
        rare = [c for c in cells if key == "conditions" and c[1].get("share", 0) < RARE]
        if cells:
            tables += (f"<h2>{title}</h2>" + (figure("State it at all", who["stated"][key]) if key in who["stated"] else "")
                       + figures(c for c in cells if c not in rare) + fold(f"Conditions named by fewer than {RARE:.0%} of authors", figures(rare)))
    status = figure("Say they have or suspect CDS" + site.group_tag(), site.r["status"][EITHER]) + figure("Do not say", site.r["status"][NOT_STATED])
    return f"""<p class="lead">Who the {site.r['authors']:,} authors behind these pages are, as far as they say.</p>
        <p>Most never state their age, sex or country, so for them it is unknown. Percentages are of all authors, including those who don’t say. Groups of fewer than
        10 authors are hidden. Age, sex, country and conditions were not part of the <a href="methods.html">accuracy check</a>.</p>
        <h2>CDS status</h2>{status}<p class="soft">From each author’s latest statement. Someone who says they had it and recovered counts as having it.
        We show the two together because “says they have CDS” just failed our accuracy check by itself, and the two together passed. That check looked at single posts, not at each author’s final status. We chose this after seeing the results.</p>{tables}
        <h2>Who is left out</h2><p>Deleted accounts and bots, authors who say they do not have CDS, everyone who ever states an age under 18,
        and authors with a post that could not be checked for an age. The label “says they do not have CDS” is used only for this. It had too few examples to check, so some people may be left out or kept in by mistake.
        Most authors state no age, so an unknown number of minors remain.</p>"""


def treatment_scope(t: dict) -> str:
    named, effects = t["no_symptom_named_of_took"], t["outcomes_of_cds_effect"]
    return (figure("Took it", t["took"]) + figure("Reported any outcome, of those who took it", t["any_outcome_of_took"])
            + figure("Reported an effect on a CDS symptom, of those who took it", t["cds_effect_of_took"])
            + "<h4>Of those reporting an effect on a CDS symptom</h4>"
            + "".join(figure(text, effects[r], half=r == "improved") for r, text in RESULT_WORDS.items() if r in effects)
            + (f'<p class="soft">Allowing for the labeling mistakes measured in the accuracy check, improved would be about {percent(t["improved_corrected"])}.</p>'
               if t.get("improved_corrected") is not None else "")
            + "<h4>Of everyone who took it</h4>" + figure("A CDS symptom improved", t["improved_of_took"], half=True) + figure("Reported a side effect", t["side_effect_of_took"])
            + "".join(figure(f"{text}, in a verdict naming no symptom", named[v]) for v, text in
                      (("helped", "Said it helped"), ("did nothing", "Said it did nothing"), ("made things worse", "Said it made things worse"), ("mixed", "Gave a mixed verdict"))))


def small(k: int) -> bool:
    return 0 < k < MIN_COUNT


def few(cell: dict) -> dict:
    """No count under 10."""
    return harm(cell["k"], cell["n"]) if cell.get("k", MIN_COUNT) < MIN_COUNT else cell


def exploratory_shares(site: Site, names: dict[str, str], whole: dict, joint: dict) -> str:
    """Every answer among all authors, then the first one among those who have or suspect CDS. Left out: what would give
    away a group of under 10, by itself or by subtraction."""
    first = next(iter(names))
    a, b = whole[first], joint[first]
    shown = [first] if any(small(whole[n].get("k", 1)) for n in names) else names
    apart = "k" in a and "k" in b and not small(a["k"] - b["k"]) and not small((a["n"] - a["k"]) - (b["n"] - b["k"]))
    return ("".join(figure(names[n], few(whole[n])) for n in shown)
            + (figure(f"{names[first]}, counting only authors who say they have or suspect CDS{site.group_tag()}", few(b)) if apart else ""))


def exploratory_section(site: Site, drug: str) -> str:
    t = site.r["treatments"][drug]
    main, said, active = t["main"], t["sentiment"], t["repeated_with"]["without low activity"]["outcomes_of_cds_effect"]
    title = {n.lower(): site.title(n) for n in site.labels} | {"cds overall": "CDS as a whole"}
    enough = sorted(((s, o) for s, o in t["by_symptom"].items() if o and o["improved"].get("n", 0) >= MIN_PERCENT), key=lambda x: -x[1]["improved"]["k"])
    helped = (table(f"Reported changes by symptom for {drug}", ["Symptom", "Improved", "Got worse"],
                    [[esc(title.get(s, capital(s))), *(esc(capital(words(few(o[r])))) for r in ("improved", "worsened"))] for s, o in enough])
              if enough else '<p class="soft">No symptom was mentioned by enough authors to show.</p>')
    before, after = main[ALL]["outcomes_of_cds_effect"]["improved"].get("n", 0), active["improved"].get("n", 0)
    left = (f" This leaves {after:,} of the {before:,} authors. For the others, the only clear outcome was about low activity, so the two results are not about the same people."
            if 10 <= after < before else "")
    return (f'<div class="finding"><h3>Exploratory results <span class="tag">not validated</span></h3><p class="soft"><a href="#exploratory">How to read these</a></p>'
            f'<h4>Overall: did it help with anything?</h4><p class="tag">Unchecked overall ratings</p><p class="soft">{esc(capital(words(said[ALL]["verdict_of_took"])))} who took it gave a verdict. The shares are of those authors.</p>'
            + exploratory_shares(site, VERDICTS, said[ALL], said[EITHER])
            + '<h4>Reported changes in CDS symptoms</h4><p class="notice">These labels failed the accuracy check. Missed reports may inflate the share who improved.</p>'
            f'<p class="soft">{esc(capital(words(main[ALL]["cds_effect_of_took"])))} who took it said what it did to a published CDS symptom, or to their CDS as a whole. The shares are of those authors.</p>'
            + exploratory_shares(site, {r: RESULT_WORDS[r] for r in ("improved", "no change", "mixed", "worsened")}, main[ALL]["outcomes_of_cds_effect"], main[EITHER]["outcomes_of_cds_effect"])
            + '<h4>How much does the definition matter?</h4><p class="notice">These estimates use the same unreliable labels. Tiredness and low energy count as CDS symptoms here, and can also be side effects. Here is what changes when we leave those symptoms out.</p>'
            + "".join(figure(f"{RESULT_WORDS[r]}, without low-activity symptoms", few(active[r])) for r in ("improved", "worsened"))
            + (f'<p><strong>{left.strip()}</strong></p>' if left else "")
            + '<h4>Changes by symptom</h4><p class="notice">These symptom ratings are unvalidated. The percentages only describe authors who reported a change or no change.</p><p class="soft">Each row is out of the authors who said what it did to that symptom. The rest said it was mixed or didn’t change.</p>' + helped + "</div>")


def exploratory_intro(site: Site) -> str:
    score = lambda f: site.checked.get(f, {}).get("recall")  # noqa: E731
    found = (f' In that check, the labels found {percent(score("CDS-symptom effect")["value"], 1)} of the posts that report such an effect.' if score("CDS-symptom effect") else "")
    lean = (" They missed reports of no improvement more often than reports of improvement, so the share improved may be too high."
            if score("improved") and score("not improved") and score("improved")["value"] > score("not improved")["value"] else "")
    return f"""<h2 id="exploratory">How to read the exploratory results</h2><div class="notice"><p><b>These numbers are not reliable enough to act on.</b> The labels behind them did not pass our accuracy check, or were never checked.
        They can suggest questions for research. They can’t show that a medicine works.</p></div>
        <ul><li><b>Overall: did it help with anything?</b> This is about any benefit, not only CDS. Someone whose ADHD improved but whose CDS didn’t can count as helped. So can someone who was helped by a combination that includes this medicine, and someone who had side effects or was only partly helped.
        “Didn’t help” and “made things worse” were labeled together. Nobody has checked these labels.</li>
        <li><b>Reported changes in CDS symptoms.</b> This counts only effects that an author credits to that medicine alone. These labels did not pass our accuracy check.{found}{lean}</li>
        <li><b>Changes by symptom.</b> People tend to mention what changed, so a high share doesn’t mean most people who take it would notice this. Symptoms that fewer than {MIN_PERCENT} authors described are left out. Of the symptoms we looked for, the ones most authors say improved come first.</li>
        <li><b>All of them.</b> Nobody was compared with a group taking nothing. We chose to show these after seeing them.</li></ul>"""


def drug_section(site: Site, drug: str) -> str:
    about = "".join(f"<h3>{esc(f.get('title') or 'About these reports')}</h3>{finding_text(f)}{fold('Research and limits', finding_basis(f))}" for f in site.findings if f.get("about") == drug)
    about = f'<div class="finding">{about}</div>' if about else ""
    t = site.r["treatments"][drug]
    main = t["main"]
    if not site.counted(drug):
        passed = site.checked.get(f"took {drug}", {}).get("result") == "passes"
        took = "".join(figure(f"Took it, of {title[:1].lower() + title[1:] if title.startswith('All') else title}{site.group_tag() * (s == EITHER)}", main[s]["took"]) for s, title in SCOPES.items()) if passed else ""
        numbers = "Side effects are named without numbers, because the labels for them were not checked at all." if site.explore else \
            "What it did is described without numbers, because the labels for that did not pass our accuracy check. The labels for side effects were not checked at all."
        return (f'<h2 id="{drug}">{capital(drug)}</h2>{took}{exploratory_section(site, drug) if site.explore else ""}<p class="soft">{numbers} '
                f'What is listed is incomplete. It can’t show how often something happens, or that the medicine caused it.</p>{about}')
    pair = "".join(f"<div><h3>{esc(title)}</h3>{treatment_scope(main[s])}</div>" for s, title in SCOPES.items())
    improved = lambda x: x["outcomes_of_cds_effect"]["improved"]  # noqa: E731
    clash = ('<div class="notice"><p><b>These two groups differ.</b> Neither is the “right” one. Read them side by side.</p></div>'
             if differ(improved(main[ALL]), improved(main[EITHER])) else "")

    def cells(x: dict) -> list[str]:
        o = x["outcomes_of_cds_effect"]
        mixed = f'mixed or worsened: {words(o["mixed or worsened"])}' if "mixed or worsened" in o else words(o["mixed"])
        return [esc(text) for text in (words(o["improved"]), words(o["no change"]), mixed, words(o["worsened"]))]

    changed = lambda x: ' <span class="tag">differs from the main result</span>' if differ(improved(main[ALL]), improved(x)) else ""  # noqa: E731
    head = ["Improved", "No change", "Mixed", "Worsened"]
    again = "".join(table(caption, ["", *head], [[esc(capital(name)) + changed(x), *cells(x)] for name, x in part.items()])
                    for caption, part in (("Counting symptoms another way", t["repeated_with"]), ("By how many posts and comments the author wrote", t["by_posting_level"]),
                                          ("By when they reported it", t["by_period"])))
    by = {s: {"outcomes_of_cds_effect": o} for s, o in t["by_symptom"].items() if o}
    silent = [s for s, o in t["by_symptom"].items() if not o]
    left = main[ALL]["not_counted"]
    harms = "".join(figure(capital(name), x) for name, x in t["side_effects"].items())
    return f"""<h2 id="{drug}">{capital(drug)}{site.tag(drug)}</h2>{clash}<div class="pair">{pair}</div>{about}
        <h3>Side effects, of all eligible authors who took it</h3>{harms or '<p class="soft">None reported.</p>'}
        <p class="soft">Only what authors blamed on this drug while taking it. One author can name several. The official label lists more, including rare ones.</p>
        <details><summary>{capital(drug)}, symptom by symptom</summary>{table('All eligible r/SCT authors, each symptom on its own', ['Symptom', *head], [[esc(capital(s)), *cells(o)] for s, o in by.items()]) if by else ''}
        {f'<p class="soft">No reports for: {esc(", ".join(silent).replace("cds overall", "CDS overall"))}.</p>' if silent else ''}</details>
        <details><summary>Does the result hold when counted differently?</summary><p>All eligible r/SCT authors.</p>{again}</details>
        <details><summary>Reports not counted above</summary>{figure('Credited only to a combination of drugs', left['combination only'])}
        {figure('Things got worse only after stopping', left['after stopping only'])}{figure('Not clear which drug did it', left['not credited'])}
        <p class="soft">Getting worse after stopping can be withdrawal, so it is not counted as a sign that the drug had helped.</p></details>"""


def predictions_section(site: Site) -> str:
    rows, unjudged = [], []
    for p, q in zip(site.r["predictions"], site.r["predictions_repeated_in_have_or_suspect"]):
        if any(d in p["prediction"] and not site.counted(d) for d in DRUGS):
            unjudged.append(p["prediction"])
            continue
        both = p.get("improved_of_both")
        note = ('<br><span class="soft">Counts only authors whose results on the two drugs differ. Of all who reported on both, '
                + "; ".join(f"improved on {drug}: {esc(words(cell))}" for drug, cell in both.items()) + ".</span>") if both else ""
        rows.append([esc(p["prediction"]) + note, esc(words(p["estimate"])), f'<b>{esc(capital(p["answer"]))}</b> (p = {p["p_holm"]:.3f})',
                     f'{esc(words(p["stricter_count"]["estimate"]))}: {esc(p["stricter_count"]["answer"])}', f'{esc(words(q["estimate"]))}: {esc(q["answer"])}'])
    url = site.site.get("predictions_url")
    stamped = f'<a href="{esc(url)}">publicly time-stamped</a>' if url else "publicly time-stamped"
    missing = (f"<p><b>Not judged:</b> we ran the planned tests, but the labels for what a drug did passed too few of our accuracy checks. So we don’t {"judge them" if site.explore else "show the results or draw a conclusion"}. That says nothing about whether they are true.{" The exploratory results above use the same labels, so they can’t settle them either." if site.explore else ""}</p><ul>"
               + "".join(f"<li>{esc(p)}</li>" for p in unjudged) + "</ul>") if unjudged else ""
    return (f"<h2>Three predictions made in advance</h2><p>These were written down and {stamped} before any of these results existed. Everything else on this site is exploratory.</p>" + missing
            + ("<p>“Inconclusive” means these reports can’t settle it either way, not that there was no effect.</p>" if rows else "")
            + (table("Results, corrected for testing three at once", ["Prediction", "Result", "Answer", "Also counting “did nothing” and “worse” that name no symptom", SCOPES[EITHER]], rows) if rows else ""))


def treatments_page(site: Site) -> str:
    jump = " · ".join(f'<a href="#{d}">{capital(d)}</a>' for d in sorted(DRUGS))
    any_result = any(map(site.counted, DRUGS))
    bars = ("""<p>The upright line on some bars marks 50%. Passing it means only that most of these reports describe improvement. It says nothing about whether the medicine caused it.
        The thin line along each bar shows the 95% interval. People who felt a strong effect may be more likely to post.</p>""" if any_result else
            """<p>We show how many authors took each medicine, because our labels for that passed. More authors taking a medicine doesn’t mean that it works better.
        The thin line along each bar shows the 95% interval. People who felt a strong effect may be more likely to post.</p>""")
    return f"""<p class="lead">What r/SCT authors report about three medicines. These are reports, not evidence that a medicine works.</p>
        <p>The medicines are in alphabetical order, and nothing here ranks them. The numbers can’t be used to choose between them: different people took them,
        for different reasons, and nobody was compared with a group taking nothing. Don’t start, stop or change a medicine because of this page. Talk to the person who prescribes it.</p>
        <p>In the United States, all three are approved for ADHD, but not for CDS.</p>
        {bars}<p>{jump}</p>{exploratory_intro(site) if site.explore and not any_result else ''}
        {''.join(drug_section(site, d) for d in sorted(DRUGS))}{predictions_section(site)}"""


def questions_page(site: Site) -> str:
    cards = "".join(f'<article class="finding"><h2>{esc(q.get("title", ""))}</h2><h3>Why it is plausible</h3><p>{esc(q.get("plausible", ""))}</p>'
                    f'<h3>Why it matters to patients</h3><p>{esc(q.get("matters", ""))}</p></article>' for q in site.questions)
    return cards and f'<p class="lead">Things members report that we found no directly relevant study of, and that may be worth a clinical one.</p>{cards}'


def todo(site: Site, key: str, what: str) -> str:
    text = str(site.site.get(key) or "").strip()
    return f"<p>{esc(text)}</p>" if text else f'<p class="todo"><b>To be filled in by Eli:</b> {what}</p>'


def who_coded(site: Site) -> tuple[str, str, str]:
    """(who did the work, how the labels were checked, the name of the agreement column), as the study was actually coded."""
    kind, maker, coder, reader = (esc(site.coding(k)) for k in ("coder_kind", "extracted_by", "coded_by", "themes_read_by"))
    made = f"<p>{maker or 'A language model'}, an AI model, read every post and labeled it. The themes came from a first reading of a sample of posts by {reader or 'a reader not filled in yet'}.</p>"
    if effects := esc(site.coding("effects_by")):
        made += f"<p>What each drug did was read by {effects}" + (", the same model that checked the labels, with other instructions. So for drug results "
                "the check compares a model with itself, which is weaker still.</p>" if effects == coder else ".</p>")
    if kind not in CODER_KINDS:
        return made, '<p class="todo"><b>To be filled in:</b> who coded the posts that the labels were checked against.</p>', "Coder’s agreement with their own earlier coding"
    if kind == "person":
        return (made + "<p>One person coded the posts used to check the labels. There was no second coder.</p>",
                f"<p>{coder}, a person, coded a sample of posts without seeing the model’s answers, then some of them again at least two weeks later. "
                "The agreement figure shows that this coding is consistent, not that someone else would agree.</p>", "Coder’s agreement with their own earlier coding")
    hand = (f"<p><b>A person checked part of it.</b> {esc(site.coding('checked_by_hand')) or 'What they checked still needs to be filled in.'}</p>" if kind == "model and person"
            else "<p><b>No person coded the posts or checked the labels.</b></p>")
    drugs = ""
    if check := site.report.get("drug_check"):
        share = lambda x: f'{x["value"]:.0%} ({x["low"]:.0%} to {x["high"]:.0%})' if x else "not measured"  # noqa: E731
        ours, theirs = check["extraction"], check["coding"]
        drugs = (f"<p>For drug results there was one more check. {esc(check['by'])}, a third model from the same company, coded {check['posts']} posts by authors who had taken one of the three "
                 f"medicines, without seeing any other answer. The published reading gave the same result for {share(ours['same result'])} of the medicines in them, and the checking model for "
                 f"{share(theirs['same result'])}. With so few posts the ranges are wide: this can show a large problem, not rule out a small one. "
                 "Reports that the published reading missed altogether are not in it.</p>")
    return (made + hand,
            f"<p><b>The labels were checked against another AI model, not against a person.</b> {coder}, from the same company as the model that made the labels, coded a sample of posts "
            "without seeing the first model’s answers. If both models make the same mistake, this check does not show it. A high score means the two models agree, which is weaker than being right.</p>"
            f"<p>The checking model also coded some posts twice. The agreement figure compares that model with itself: it shows that its answers are stable, not that they are correct.</p>"
            + drugs
            + (hand if kind == "model and person" else ""), "Checking model’s agreement with itself")


def methods_page(site: Site) -> str:
    score = lambda x: f'{x["value"]:.3f} ({x["low"]:.2f} to {x["high"]:.2f})' if x else "not measured"  # noqa: E731
    did, checked, agreement = who_coded(site)
    rows = [[esc(site.title(f)), "just missed" if site.near(f) else "too few examples" if "too few" in r["result"] else esc(r["result"]), str(r["true_examples"]), score(r["precision"]), score(r["recall"]),
             "not measured" if r["self_agreement"] is None else f'{r["self_agreement"]:.2f}'] for f, r in site.checked.items()]
    accuracy = (table("How the labels did in the accuracy check", ["What was labeled", "Result", "Examples the check found", "Precision", "Recall", agreement], rows)
                if rows else '<p class="todo">The accuracy check has not been run yet.</p>')
    joint = (table("How “say they have or suspect CDS” did as one group, worked out after the results", ["Sample of new people", "Result", "Examples the check found", "Precision", "Recall", agreement],
                   [[esc("The last one" if i == 0 else "The one before"), esc(g["result"]), str(g["true_examples"]), score(g["precision"]), score(g["recall"]),
                     "not measured" if g["self_agreement"] is None else f'{g["self_agreement"]:.2f}'] for i, g in enumerate(site.group)])
             if site.group else '<p class="todo">The accuracy of the group “say they have or suspect CDS” has not been measured.</p>')
    audited, differ_in = site.report.get("authors_audited"), len({m["author"] for m in site.report.get("author_mismatches", [])})
    authors_check = (f"<p>The figures in the tables are about single posts, but this site counts authors. For {audited} authors we also compared the answers for everything they wrote. "
                     f"For {differ_in} of them, at least one answer was different. We did not trace each difference.</p>" if audited else "")
    rerun = f'<h3 id="rerun">What changed in the full reading</h3><p>{esc(site.site["rerun"])}</p>' if site.site.get("rerun") else ""
    meanings = "".join(f'<li><b>{esc(site.title(n))}</b>{esc(site.codebook_name(n))}, {esc(l["group"])}: {esc(" ".join(l["means"].split()))}</li>' for n, l in site.labels.items())
    changes = CHANGES + ((EXPLORED,) if site.explore else ()) + ((PARAPHRASED,) if any(f.get("paraphrases") for f in site.findings) else ())
    period = f'{esc(str(site.site.get("data_from") or "?"))} to {esc(str(site.site.get("data_to") or "?"))}'
    private = site.draft and site.site.get("personal_story")
    stake = "" if private else todo(site, "personal_stake", "any personal stake, such as having CDS or taking one of the medicines studied.")
    review = "" if private else f'<h2>Member review</h2>{todo(site, "member_review", "how many members replied, what changed and what they still dispute.")}'
    removal = "" if private else ("If you posted on r/SCT and want your posts left out, you can ask, and the counts and pages will be rebuilt without them."
                                  + todo(site, "removal_contact", "how members should ask for removal. Eli needs to choose the contact."))
    return f"""<p class="lead">How the numbers were made, how they were checked and what they can’t show.</p>
        <h2>What this can and can’t show</h2><p>We count what people chose to write on r/SCT. How often authors mention brain fog can’t tell us how common it is among everyone who has CDS,
        and “most reports of a medicine are positive” does not mean it works. CDS has no official diagnosis, and authors’ statements about themselves were not verified.</p>
        <h2>Who did this</h2><p>This is a citizen science project run by one person. No clinician took part.</p>{did}
        {stake}
        <h2>Data</h2><p>Posts and comments on r/SCT from {period}, by {site.r['authors']:,} eligible authors. Reddit and the r/SCT community gave permission, and an IRB approved the study.
        Posts deleted after the data was collected were kept.</p>
        <h2>Counting</h2><ul><li>Each author counts once, however much they write.</li><li>The model labeled each post from a fixed codebook and had to give the author’s own words for every label.</li>
        <li>We did not check whether the company changed the model while it was reading the posts.</li>
        <li>For what a medicine did to a CDS symptom, only effects the author credits to it alone, while taking it, are counted. The overall verdict is broader: it can include other benefits, and combinations with other medicines. If a symptom improved at one time and not at another, the effect is “mixed”.</li>
        <li>What we show depends on how many authors a figure is out of. Under 10, no number. From 10 to 29, only the count. From 30, the count and a percentage. If fewer than 10 authors report something, we don’t give the count. The kinds of harm we looked for are always named if anyone reported one, even when rare.</li>
        {f"<li>{esc(site.site['gaps'])}</li>" if site.site.get("gaps") else ""}
        <li>“Says they do not have CDS” is used only to leave authors out. It had too few examples to check.</li>
        <li>The 95% interval shows how far a share could move by chance alone, treating these authors as a sample of people who might post. It doesn’t cover labeling mistakes or who chooses to post.</li></ul>
        <h2>How the labels were checked</h2>{checked}<p>Precision is the share of the labels that the check agreed with. Recall is the share of the check’s labels that were found.
        A label passes at 0.80 for both, and 0.67 for agreement, with at least 30 examples found by the check. The tables count posts, not authors, and their intervals are approximate. A symptom or theme shows a number only if its own label passed, or just missed and is marked.</p>{authors_check}{accuracy}{rerun}{joint}
        <h2>Changed after we saw the results</h2><p>The labels, the instructions to the model and the main counting rules were fixed before the full reading.{" " + esc(site.coding("codebook")) if site.coding("codebook") else ""} The choices below came later, so they carry more risk of bias.</p>
        <ul>{"".join(f"<li>{esc(change)}</li>" for change in changes)}</ul>
        <h2>What the labels mean</h2><details><summary>All definitions</summary><ul>{meanings}</ul></details>
        {review}
        <h2>Privacy</h2><p>This site shows totals and paraphrases only. It omits usernames, links to posts and quotes.</p>{removal}"""


# ── Building ─────────────────────────────────────────────────────────────────

BUILDERS = {"index.html": index_page, "symptoms.html": symptoms_page, "how-it-unfolds.html": unfolds_page, "who.html": who_page,
            "treatments.html": treatments_page, "questions.html": questions_page, "methods.html": methods_page}


def personal_story(site: Site) -> str:
    """Private reading copy, generated from the same aggregates as the tables."""
    talk, memory = "taking part in conversation", "keeping information available"
    levels = site.r["labels_by_posting_level"]
    drug = site.r["treatments"]["atomoxetine"]
    whole = drug["main"][ALL]["outcomes_of_cds_effect"]
    reduced = drug["repeated_with"]["without low activity"]["outcomes_of_cds_effect"]

    if not site.explore or any(not site.counted(n) for n in (talk, memory, "poor focus")):
        raise ValueError("The personal story needs the selected findings and exploratory medicine results")

    def stat(cell):
        if cell.get("shown") != "percent" or cell["k"] < MIN_COUNT:
            raise ValueError("Revisit the personal story before using smaller groups")
        return f'<b>{percent(cell["share"])}</b> <small>{cell["k"]:,} of {cell["n"]:,} authors</small>'

    def row(label, cell, color=""):
        return f'<div class="row {color}"><div>{label}</div><div>{stat(cell)}</div>{bar(cell)}</div>'

    bars = "".join(f'<div class="band"><strong>{esc(level)} {"contribution" if level == "1" else "contributions"}</strong>'
                   + row("Conversation", part[talk]["reports"])
                   + row("Memory", part[memory]["reports"], "rust") + "</div>" for level, part in levels.items())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>When joining in is the hard part · r/SCT</title>
<style>{STYLE.with_name("story.css").read_text(encoding="utf-8")}</style></head>
<body><main>
<header>r/SCT &nbsp; / &nbsp; Personal draft &nbsp; · &nbsp; {esc(site.site["data_from"])} – {esc(site.site["data_to"])}</header>
<h1>When joining in is the hard part</h1>
<p class="lead">Finding the words is one part of a conversation. What else can make it hard to join in?</p>
<p>Members of r/SCT describe finding it hard to respond, keep up or speak up when others are talking. Some also mention trouble putting thoughts into words. Others don’t, though leaving it out doesn’t mean they never have it.</p>
<p>In this Reddit community, {site.cell(talk)["n"]:,} authors said they had or suspected cognitive disengagement syndrome (CDS), formerly called sluggish cognitive tempo. Here’s what came up in their writing.</p>
<section><h2>Where attention meets everyday life</h2>
{row("Poor focus", site.cell("poor focus"))}
{row("Holding on to information", site.cell(memory), "rust")}
{row("Taking part in conversation", site.cell(talk))}
<p class="note">The thin lines show 95% intervals. They leave out labeling errors. For conversation, the lower of precision and recall was {site.content["full_reading"][talk]:.3f}, just below the study’s 0.80 cutoff. Treat the count as approximate.</p>
<p>The studies this project found on joining conversations focused on children. The posts suggest a question for adults. When you go quiet in a group, what is going on?</p></section>
<section><h2>How much did each person write?</h2>
<p>Imagine trying to learn about someone’s life from one comment. If they wrote about sleep, you might learn nothing about their friendships. Now imagine having twenty comments to read.</p>
<figure><figcaption>Share who mentioned each difficulty, grouped by total posts and comments</figcaption>{bars}</figure>
<p>With one contribution, the two difficulties came up about equally often. Among the most frequent contributors, three in four mentioned trouble holding on to information.</p>
<p>These are different groups of people. More writing gives a difficulty more chances to surface. People struggling more may also have more reason to post. The archive can’t tell us how much each explanation matters.</p></section>
<section><h2>One medicine, two ways to count</h2>
<p>Even the definition of a symptom can change the picture. Consider all r/SCT authors who described a CDS outcome while taking atomoxetine, including those who never stated their CDS status.</p>
<aside><strong>Exploratory only.</strong> The AI labels failed the accuracy check and missed a larger share of reports of no improvement than of improvement. These figures can’t establish whether the medicine works.</aside>
{row("Reported improvement", whole["improved"])}
{row("Reported worsening", whole["worsened"], "rust")}
<p>Those counts are nearly even. Now leave out low-activity symptoms such as tiredness. Some authors described only those symptoms, so they drop out of the comparison.</p>
{row("Improvement after exclusions", reduced["improved"])}
{row("Worsening after exclusions", reduced["worsened"], "rust")}
<p><strong>The improvement count barely moved, from {whole["improved"]["k"]} to {reduced["improved"]["k"]}.</strong> The group shrank from {whole["improved"]["n"]} to {reduced["improved"]["n"]} authors. That’s how the share reporting improvement jumped even as the count fell. Both comparisons also include mixed and unchanged reports in their totals.</p></section>
<section><h2>What I’d ask next</h2>
<p class="lead">Think about the last time you wanted to join a conversation but couldn’t. What got in the way?</p>
<p>Ask everyone the same question, including people who posted only once. That would give the quietest contributors the same invitation to describe what happened.</p></section>
<footer>AI models labeled the posts and checked a sample. The same model both labeled and checked the medicine outcomes. No person verified the labels. These are mentions in a self-selected community. No clinician reviewed this draft.
<p><a href="index.html">All findings</a> · <a href="treatments.html#atomoxetine">Medicine tables</a> · <a href="methods.html#rerun">How the labels scored</a></p></footer>
</main></body></html>"""


def render(site: Site) -> dict[str, str]:
    """{file name: page} for the pages that have something to show."""
    bodies = {name: body for name, build_page in BUILDERS.items() if (body := build_page(site))}
    title = esc(site.site.get("title") or "r/SCT study")
    checked_by = {"model": "labeled by an AI model and checked against another, not a person", "model and person": "labeled by an AI model and checked against another, and in part by a person",
                  "person": "labeled by an AI model and checked against one person’s coding"}.get(site.coding("coder_kind"), "labeled by an AI model")
    pages = {}
    for name, body in bodies.items():
        disclosure = {
            "treatments.html": "One AI model labeled medicine use. A second model both labeled and checked symptom changes. Overall ratings and side effects were unchecked.",
            "who.html": "AI labeled these reports. Age, sex, country and other conditions were unchecked.",
            "methods.html": "Checks varied by label. Some results were never checked.",
            "questions.html": "These questions come from self-reports and remain open.",
        }.get(name, f"Counted from what r/SCT authors chose to write, {checked_by}.")
        if name == "treatments.html" and (not site.explore or not site.coding("effects_by") or site.coding("effects_by") != site.coding("coded_by")):
            disclosure = "These reports cannot establish what a medicine caused."
        nav = "".join(f'<li><a href="{n}"{" aria-current=page" if n == name else ""}>{PAGES[n]}</a></li>' for n in bodies)
        pages[name] = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">{'<meta name="robots" content="noindex">' if site.draft else ''}
<title>{'DRAFT: ' if site.draft else ''}{esc(PAGES[name])} | {title}</title><link rel="stylesheet" href="style.css"></head>
<body><a class="skip" href="#main">Skip to the content</a>
{'<p class="draft">DRAFT: not approved, not for sharing. Numbers may be wrong.</p>' if site.draft else ''}
<header class="site"><div class="wrap"><p>{title}</p><nav aria-label="Pages"><ul>{nav}</ul></nav></div></header>
<main class="wrap" id="main"><h1>{esc(PAGES[name])}</h1>
<div class="notice"><p><b>These are self-reports, not medical advice.</b> No clinician has reviewed this site.</p>
<p>Problems like these can have other causes. Ask a clinician about ruling out sleep, mood and thyroid problems, among others.</p></div>
{body}</main>
<footer><div class="wrap">{disclosure} <a href="methods.html">Methods and limits</a></div></footer>
</body></html>
"""
    if site.draft and site.site.get("personal_story"):
        pages["story.html"] = personal_story(site)
    return pages


def build(site: Site, out: Path) -> list[str]:
    pages = render(site)
    out.mkdir(parents=True, exist_ok=True)
    for name in (*PAGES, "story.html"):  # a page that lost its data must not linger from an earlier build
        (out / name).unlink(missing_ok=True)
    for name, page in pages.items():
        (out / name).write_text(page, encoding="utf-8")
    (out / "style.css").write_text(STYLE.read_text(encoding="utf-8"), encoding="utf-8")
    return list(pages)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--results", required=True, type=Path)
    parser.add_argument("--codebook", required=True, type=Path)
    parser.add_argument("--content", required=True, type=Path)
    parser.add_argument("--report", type=Path, help="The pilot's report.json. Without it nothing counts as validated")
    parser.add_argument("--group", type=Path, help='group_accuracy.py\'s file: how "say they have or suspect CDS" did')
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--draft", action="store_true", help="Build in spite of what is missing, with DRAFT on every page")
    args = parser.parse_args()
    toml = lambda path: tomllib.loads(path.read_text(encoding="utf-8"))  # noqa: E731
    site = Site(json.loads(args.results.read_text()), toml(args.codebook), toml(args.content),
                json.loads(args.report.read_text()) if args.report else None, args.draft,
                json.loads(args.group.read_text()) if args.group else None)
    problems = site.problems()
    for problem in problems:
        print(f"- {problem}", file=sys.stderr)
    if problems and not args.draft:
        sys.exit(f"Not built: {len(problems)} thing(s) to fix. --draft builds a marked draft.")
    print(f"{f'DRAFT, {len(problems)} thing(s) to fix: ' if args.draft else ''}wrote {', '.join(build(site, args.out))} to {args.out}")


if __name__ == "__main__":
    main()
