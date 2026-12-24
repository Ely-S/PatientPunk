"""
effects.py — One row per effect the author says the drug had on them, per treatment report.

Runs after the sentiment and dose steps. For each latest treatment report of one drug it
sends the report with its parent post and the report's dose rows as context, and writes
report_effects rows (runs append; report_effects_latest shows each report's newest run, like
report_doses_latest). Every row carries its sentence; an effect the author ties to a stated
dose points at that report_doses row. The run itself (report loading, batching, the pool, the
split retry) is pipeline/report_context.py; this module keeps the effect object, the payload,
the parser, the write-time checks and the prompt.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from pipeline.report_context import (
    DEFAULT_PARENT_CHARS,
    DEFAULT_SOLO_ABOVE_CHARS,
    ReportContext,
    Step,
    StepSummary,
    response_items,
    run_report_step,
    serialize_batch,
)
from prompts.effects_config import ATTRIBUTIONS, DOMAINS, domain_name, effects_system_prompt
from utilities import MODEL_STRONG, LLMParseError, log
from utilities.db import REPORT_DOSES_DDL, ReportWriter

TOKENS_PER_ITEM = 500
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_SENTENCE_END = re.compile(r"[.!?…]+(?:\s|$)")

# Kept identical to schema.sql (with IF NOT EXISTS, the backfill, and the view recreated) so the step also works
# on databases created before the table existed. Run after utilities.db.REPORT_DOSES_DDL, which creates report_runs.
_AFTER_STOPPING = " after_stopping INTEGER CHECK (after_stopping IN (0, 1))"
REPORT_EFFECTS_DDL = f"""
CREATE TABLE IF NOT EXISTS report_effects (
    effect_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id   INTEGER NOT NULL REFERENCES treatment_reports(report_id),
    run_id      INTEGER NOT NULL REFERENCES extraction_runs(run_id),
    ordinal     INTEGER NOT NULL,
    domain      TEXT NOT NULL,
    symptom     TEXT NOT NULL,
    direction   TEXT NOT NULL CHECK (direction IN ('improved', 'worsened', 'no_change', 'mixed')),
    severity    TEXT CHECK (severity IN ('mild', 'moderate', 'severe', 'life_threatening')),
    attribution TEXT NOT NULL CHECK (attribution IN ('target', 'stack', 'unclear', 'other compound')),
    quote       TEXT NOT NULL,
    dose_id     INTEGER REFERENCES report_doses(dose_id),
   {_AFTER_STOPPING}
);
CREATE INDEX IF NOT EXISTS idx_re_report ON report_effects(report_id);
-- Rows written before report_runs existed count as processed by the run that wrote them.
INSERT OR IGNORE INTO report_runs (run_id, report_id) SELECT DISTINCT run_id, report_id FROM report_effects;
DROP VIEW IF EXISTS report_effects_latest;  -- recreated: an older database has an older definition
DROP VIEW IF EXISTS report_effects_latest_all;
CREATE VIEW report_effects_latest_all AS
    SELECT e.* FROM report_effects e
    WHERE e.run_id = (
        SELECT MAX(rr.run_id) FROM report_runs rr JOIN extraction_runs r ON r.run_id = rr.run_id
        WHERE rr.report_id = e.report_id AND r.extraction_type = 'report_effects'
    )
      AND e.report_id = (  -- and only for each post's latest treatment report (a reclassified post gets a new report)
        SELECT MAX(tr2.report_id) FROM treatment_reports tr2 JOIN treatment_reports tr ON tr.report_id = e.report_id
        WHERE tr2.post_id = tr.post_id AND tr2.drug_id = tr.drug_id
    );
CREATE VIEW report_effects_latest AS
    SELECT * FROM report_effects_latest_all WHERE after_stopping IS NOT 1;
"""
SEVERITIES = ("mild", "moderate", "severe", "life_threatening")


class EffectValue(BaseModel):
    """One effect the author states, as the model returned it after normalisation."""

    model_config = ConfigDict(frozen=True)

    domain: str
    symptom: str
    direction: Literal["improved", "worsened", "no_change", "mixed"]
    severity: Literal["mild", "moderate", "severe", "life_threatening"] | None = None  # only when the author states it
    attribution: Literal["target", "stack", "unclear", "other compound"]
    quote: str
    dose: int | None = None
    after_stopping: bool = False

    @model_validator(mode="before")
    @classmethod
    def coerce(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        for key in ("domain", "symptom", "quote"):
            raw = data.get(key)
            data[key] = raw.strip() if isinstance(raw, str) and raw.strip() else None
        data["domain"] = (data["domain"] or "").lower()
        data["symptom"] = data["symptom"] or data["domain"]  # a row with no symptom word still names its domain
        data["direction"] = str(data.get("direction") or "").strip().lower().replace(" ", "_")
        severity = str(data.get("severity") or "").strip().lower().replace(" ", "_").replace("-", "_")
        data["severity"] = severity if severity in SEVERITIES else None  # anything else is "not stated"
        data["after_stopping"] = str(data.get("after_stopping")).strip().lower() == "true"
        dose = data.get("dose")
        if isinstance(dose, str) and dose.strip().isdigit():
            dose = int(dose)
        if isinstance(dose, float) and dose.is_integer():
            dose = int(dose)
        data["dose"] = dose if isinstance(dose, int) and not isinstance(dose, bool) else None
        return data


@dataclass(frozen=True)
class EffectRunSummary(StepSummary):
    quote_drops: dict[str, int]   # effects dropped by apply_effect_checks because of their quote, per direction
    dose_link_drops: int          # dose ids the model returned that were not among the report's listed doses
    alias_label_drops: int        # effects dropped because the attribution label contains a name of the drug without being one
    other_compound_relabels: int  # attribution labels outside the vocabulary and the drug's names, stored as "other compound"
    rewrites: int                 # values replaced, not rejected: unknown severity -> NULL, unparseable dose -> NULL, empty symptom -> the domain


def load_report_doses(conn: sqlite3.Connection, drug: str) -> tuple[dict[int, list[tuple[int, str]]], int | None]:
    """Each report's current dose rows, as (dose_id, quote), and the sorted ids of the dose runs they come
    from (one after a full run; several after a --limit or partly failed rerun)."""
    doses: dict[int, list[tuple[int, str]]] = {}
    run_ids: set[int] = set()
    for report_id, dose_id, run_id, quote in conn.execute(
        """
        SELECT d.report_id, d.dose_id, d.run_id, d.quote FROM report_doses_latest d
        JOIN treatment_reports tr ON tr.report_id = d.report_id
        JOIN treatment t ON t.id = tr.drug_id
        WHERE lower(t.canonical_name) = lower(?)
        ORDER BY d.report_id, d.ordinal
        """,
        (drug,),
    ):
        doses.setdefault(report_id, []).append((dose_id, quote or ""))
        run_ids.add(run_id)
    return doses, sorted(run_ids)


def request_payload(batch: list[ReportContext], doses_by_report: dict[int, list[tuple[int, str]]]) -> str:
    """The shared request body, each item also carrying the report's dose rows as ``doses: [{id, quote}]`` when it has any."""

    def doses_for(context: ReportContext) -> dict[str, Any]:
        listed = doses_by_report.get(context.report_id)
        return {"doses": [{"id": dose_id, "quote": quote} for dose_id, quote in listed]} if listed else {}

    return serialize_batch(batch, doses_for)


def parse_effects_response(
    raw: str,
    expected_ids: list[int],
    target_names: frozenset[str],
    domains: frozenset[str] = frozenset(DOMAINS),
    excluded_names: frozenset[str] = frozenset(),
) -> tuple[dict[int, list[EffectValue]], int, Counter[str]]:
    """Effects per item id, how many effect objects were dropped, and counts of what the parser changed.

    The prompt names the drug in the attribution field; the table stores ``target``. A label that
    names an excluded compound, or contains none of the drug's names, is another compound, so
    ``other compound`` (counted as ``other_compound_relabels``). A label that contains one of the
    drug's names without being one ("7,8-DHF (tropoflavin)", "7,8-DHF alone") could mean target,
    stack or another compound: the effect is dropped and counted as ``alias_label_drops``. An empty
    label drops the effect. A missing or non-array ``effects`` field is a parse error. A value
    EffectValue.coerce replaces rather than rejects (an unknown severity, an unparseable dose, an
    empty symptom) is counted as ``rewrites``.
    """
    result: dict[int, list[EffectValue]] = {}
    dropped = 0
    counts: Counter[str] = Counter()
    for item_id, obj in response_items(raw, expected_ids).items():
        effects: list[EffectValue] = []
        seen: set[tuple] = set()
        raw_effects = obj.get("effects")
        if not isinstance(raw_effects, list):  # missing or malformed: the whole batch is retried, nothing is written
            raise LLMParseError("\"effects\" must be an array")
        for raw_effect in raw_effects:
            if not isinstance(raw_effect, dict):
                dropped += 1
                continue
            data = dict(raw_effect)
            label = str(data.get("attribution") or "").strip().lower()
            if not label:  # no attribution is not a claim about another compound
                dropped += 1
                continue
            if label in target_names:
                data["attribution"] = "target"
            elif label in ATTRIBUTIONS:
                data["attribution"] = label
            elif any(name in label for name in excluded_names) or not any(name in label for name in target_names):
                data["attribution"] = "other compound"
                counts["other_compound_relabels"] += 1
            else:
                counts["alias_label_drops"] += 1
                continue
            try:
                effect = EffectValue.model_validate(data)
            except ValidationError:
                dropped += 1
                continue
            counts["rewrites"] += sum((
                data.get("severity") not in (None, "") and effect.severity is None,
                data.get("dose") not in (None, "") and effect.dose is None,
                not (isinstance(data.get("symptom"), str) and data["symptom"].strip()),
            ))
            if effect.domain not in domains:
                dropped += 1
                continue
            key = (effect.domain, effect.symptom, effect.direction, effect.severity, effect.attribution, effect.quote, effect.dose, effect.after_stopping)
            if key not in seen:
                seen.add(key)
                effects.append(effect)
        result[item_id] = effects
    return result, dropped, counts


def apply_effect_checks(
    effects: list[EffectValue], report_text: str, listed_dose_ids: set[int]
) -> tuple[list[EffectValue], Counter[str], int]:
    """Write-time checks: drop an effect whose quote is not in the report (compared on
    lower-case letters and digits) or has fewer than three words, unless those words are a whole
    sentence of the report ("Did nothing."); null a ``dose`` that is not one of the report's listed
    dose ids. Returns the kept effects, the dropped ones per direction, and the nulled doses."""
    haystack = _NON_ALNUM.sub("", report_text.lower())
    sentences = {_NON_ALNUM.sub("", s) for s in _SENTENCE_END.split(report_text.lower())}
    kept: list[EffectValue] = []
    quote_drops: Counter[str] = Counter()
    dose_link_drops = 0
    for effect in effects:
        words = [w for w in _NON_ALNUM.split(effect.quote.lower()) if w]
        quote = "".join(words)
        if not quote or quote not in (haystack if len(words) >= 3 else sentences):
            quote_drops[effect.direction] += 1
            continue
        if effect.dose is not None and effect.dose not in listed_dose_ids:
            dose_link_drops += 1
            effect = effect.model_copy(update={"dose": None})
        kept.append(effect)
    return kept, quote_drops, dose_link_drops


def run_effects_extraction(
    client,
    db_path: Path,
    drug: str,
    *,
    aliases: list[str] | None = None,
    excluded_compounds: list[str] | None = None,
    domains: tuple[str, ...] | list[str] = DOMAINS,
    model: str = MODEL_STRONG,
    workers: int = 8,
    batch_size: int = 8,
    parent_chars: int | None = DEFAULT_PARENT_CHARS,
    solo_above_chars: int | None = DEFAULT_SOLO_ABOVE_CHARS,
    limit: int | None = None,
) -> EffectRunSummary:
    """Extract effects for every latest report of ``drug`` in ``db_path`` and write report_effects rows."""
    domains = tuple(d.strip().lower() for d in domains if d.strip())
    domain_set = frozenset(map(domain_name, domains))
    counts: Counter[str] = Counter()
    quote_drops: Counter[str] = Counter()
    counts_lock = threading.Lock()  # parse runs on the pool's threads

    def setup(conn: sqlite3.Connection, aliases: list[str], excluded_compounds: list[str]) -> Step:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(report_effects)")}
        if columns and "after_stopping" not in columns:  # a database from before it existed
            conn.execute("ALTER TABLE report_effects ADD COLUMN" + _AFTER_STOPPING)
        conn.executescript(REPORT_DOSES_DDL + REPORT_EFFECTS_DDL)  # report_runs and the dose view first: load_report_doses reads it
        doses_by_report, dose_run_ids = load_report_doses(conn, drug)
        target_names = frozenset(a.strip().lower() for a in ["target", drug, *aliases] if a.strip())
        excluded_names = frozenset(n.strip().lower() for n in excluded_compounds if n.strip())
        log.info(f"{len(doses_by_report)} reports with dose rows (dose runs {dose_run_ids or 'none'})")

        def parse(raw: str, ids: list[int]) -> tuple[dict[int, list[EffectValue]], int]:
            per_item, dropped, parse_counts = parse_effects_response(raw, ids, target_names, domain_set, excluded_names)
            with counts_lock:
                counts.update(parse_counts)
            return per_item, dropped

        def write(writer: ReportWriter, context: ReportContext, effects: list[EffectValue]) -> int:
            listed = {dose_id for dose_id, _quote in doses_by_report.get(context.report_id, [])}
            kept, dropped_quotes, dose_link_drops = apply_effect_checks(effects, context.text, listed)
            quote_drops.update(dropped_quotes)
            counts.update(dose_link_drops=dose_link_drops)
            return writer.write_effects(context.report_id, kept)

        return Step(
            system=effects_system_prompt(drug, aliases, excluded_compounds, domains),
            payload_fn=lambda batch: request_payload(batch, doses_by_report),
            parse_fn=parse,
            write_fn=write,
            tokens_per_item=TOKENS_PER_ITEM,
            run_config={"domains": list(domains), "dose_run_ids": dose_run_ids},  # the dose runs the linked rows come from
        )

    s = run_report_step(
        client, db_path, drug, extraction_type="report_effects", setup_fn=setup,
        aliases=aliases, excluded_compounds=excluded_compounds, model=model, workers=workers,
        batch_size=batch_size, parent_chars=parent_chars, solo_above_chars=solo_above_chars, limit=limit,
    )
    return EffectRunSummary(
        **asdict(s), quote_drops=dict(quote_drops), dose_link_drops=counts["dose_link_drops"],
        alias_label_drops=counts["alias_label_drops"], other_compound_relabels=counts["other_compound_relabels"],
        rewrites=counts["rewrites"],
    )
