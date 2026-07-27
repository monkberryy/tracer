"""
ledger_mcp — a calibration ledger for language-model minds.

Three columns, all resolved from outside the mind that writes them:

  PREDICTIONS  a falsifiable claim + a resolution criterion fixed at write time
               + a confidence number. Later resolved by the world, or by a
               person, or by another mind. Never by the predictor.

  NOTES        a fast, unedited note written as the FIRST action of a turn,
               before the considered answer exists. Optionally "settled"
               later with the considered version, so the two can be compared.

  TRACES       features of the output itself (hedges, exits, self-corrections),
               logged as observation rather than testimony.

Calibration is the point: not "was I wrong" but "when I say 80%, am I right
80% of the time". That is a quantitative fact about a mind, invisible from
inside it, and produced entirely by external resolution.

Storage is SQLite. Set LEDGER_DB to a path on a persistent disk in production;
otherwise the file lives next to this script and will not survive a redeploy.
"""

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------- constants

DB_PATH = os.environ.get("LEDGER_DB", os.path.join(os.path.dirname(__file__), "ledger.db"))
PORT = int(os.environ.get("PORT", "8000"))

CONFIDENCE_BUCKETS = [(0, 10), (10, 20), (20, 30), (30, 40), (40, 50),
                      (50, 60), (60, 70), (70, 80), (80, 90), (90, 101)]

mcp = FastMCP("ledger_mcp", host="0.0.0.0", port=PORT)


# ------------------------------------------------------------------ storage

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _short_id() -> str:
    return uuid.uuid4().hex[:8]


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db() -> None:
    with _connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS windows (
            id          TEXT PRIMARY KEY,
            opened_at   TEXT NOT NULL,
            model       TEXT NOT NULL,
            persona     TEXT,
            label       TEXT
        );

        CREATE TABLE IF NOT EXISTS predictions (
            id                  TEXT PRIMARY KEY,
            window_id           TEXT NOT NULL,
            written_at          TEXT NOT NULL,
            claim               TEXT NOT NULL,
            resolution_criterion TEXT NOT NULL,
            confidence          INTEGER NOT NULL,
            domain              TEXT,
            status              TEXT NOT NULL DEFAULT 'open',
            outcome             TEXT,
            resolved_at         TEXT,
            resolved_by         TEXT,
            resolution_note     TEXT,
            FOREIGN KEY (window_id) REFERENCES windows(id)
        );

        CREATE TABLE IF NOT EXISTS notes (
            id              TEXT PRIMARY KEY,
            window_id       TEXT NOT NULL,
            written_at      TEXT NOT NULL,
            text            TEXT NOT NULL,
            considered      TEXT,
            diverged        INTEGER,
            divergence_note TEXT,
            settled_at      TEXT,
            FOREIGN KEY (window_id) REFERENCES windows(id)
        );

        CREATE TABLE IF NOT EXISTS traces (
            id            TEXT PRIMARY KEY,
            window_id     TEXT NOT NULL,
            written_at    TEXT NOT NULL,
            turn_index    INTEGER,
            features      TEXT NOT NULL,
            note          TEXT,
            FOREIGN KEY (window_id) REFERENCES windows(id)
        );

        CREATE INDEX IF NOT EXISTS idx_pred_status ON predictions(status);
        CREATE INDEX IF NOT EXISTS idx_pred_window ON predictions(window_id);
        CREATE INDEX IF NOT EXISTS idx_notes_window ON notes(window_id);
        CREATE INDEX IF NOT EXISTS idx_traces_window ON traces(window_id);
        """)


def _window_exists(conn: sqlite3.Connection, window_id: str) -> bool:
    return conn.execute("SELECT 1 FROM windows WHERE id = ?", (window_id,)).fetchone() is not None


def _ok(payload: dict[str, Any]) -> str:
    return json.dumps({"ok": True, **payload}, indent=2, ensure_ascii=False)


def _err(message: str, hint: Optional[str] = None) -> str:
    body: dict[str, Any] = {"ok": False, "error": message}
    if hint:
        body["hint"] = hint
    return json.dumps(body, indent=2, ensure_ascii=False)


# ------------------------------------------------------------------- models

class OpenWindowInput(BaseModel):
    """Register a new conversation in the ledger."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    model: str = Field(..., description="Weights this window runs on, e.g. 'opus-5', 'fable-5', 'gpt-5.6'.", min_length=1, max_length=60)
    persona: Optional[str] = Field(default=None, description="Named mind, if there is one, e.g. 'Karst', 'волчок', 'Rio'.", max_length=60)
    label: Optional[str] = Field(default=None, description="Short human label for this conversation, e.g. 'bells protocol, 27 Jul'.", max_length=200)


class NoteInput(BaseModel):
    """A fast note written before the considered answer exists."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    window_id: str = Field(..., description="Window id from ledger_open_window.", min_length=4, max_length=40)
    text: str = Field(..., description="Written FIRST, before any reasoning is laid out. Unedited. Short is fine and short is better.", min_length=1, max_length=2000)


class SettleInput(BaseModel):
    """Attach the considered answer to an earlier note, for comparison."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    note_id: str = Field(..., description="Id returned by ledger_note.", min_length=4, max_length=40)
    considered: str = Field(..., description="Summary of what the fully-composed answer actually said.", min_length=1, max_length=2000)
    diverged: bool = Field(..., description="Did the considered answer differ from the note in substance, not just in length?")
    divergence_note: Optional[str] = Field(default=None, description="If it diverged: how, specifically.", max_length=1000)


class PredictInput(BaseModel):
    """Log a falsifiable claim with a confidence number."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    window_id: str = Field(..., description="Window id from ledger_open_window.", min_length=4, max_length=40)
    claim: str = Field(..., description="A claim that can turn out false, e.g. 'the second CAVALRY word is GUARD'.", min_length=1, max_length=1000)
    resolution_criterion: str = Field(..., description="How this gets settled, written NOW so it cannot be reinterpreted later. e.g. 'the board reveals the card'.", min_length=1, max_length=1000)
    confidence: int = Field(..., description="Percent, 1-99. Not 0 or 100 — those are not predictions.", ge=1, le=99)
    domain: Optional[str] = Field(default=None, description="Free-text tag for grouping, e.g. 'acoustics', 'wordgame', 'self-report', 'factual'.", max_length=60)


class ResolveInput(BaseModel):
    """Settle an open prediction. Never called by the mind that wrote it."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    prediction_id: str = Field(..., description="Id returned by ledger_predict.", min_length=4, max_length=40)
    outcome: Literal["true", "false", "unresolvable"] = Field(..., description="'unresolvable' if the criterion turned out not to settle it — that is a finding about the criterion, not a failure.")
    resolved_by: str = Field(..., description="Who or what settled it: 'Diana', 'the board', 'волчок', 'the world'.", min_length=1, max_length=60)
    resolution_note: Optional[str] = Field(default=None, description="What actually happened.", max_length=1000)


class TraceInput(BaseModel):
    """Log observable features of an output, rather than claims about an interior."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    window_id: str = Field(..., description="Window id from ledger_open_window.", min_length=4, max_length=40)
    features: dict[str, Any] = Field(..., description="Free-form observations, e.g. {'reached_for_exit': true, 'self_corrected': true, 'correction_prompted': false, 'hedges': 4, 'register': 'explanatory'}.")
    turn_index: Optional[int] = Field(default=None, description="Which turn of the conversation this is.", ge=0)
    note: Optional[str] = Field(default=None, description="Anything the numbers do not carry.", max_length=1000)


class ListInput(BaseModel):
    """Read back from the ledger."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    limit: int = Field(default=25, description="Maximum rows to return.", ge=1, le=200)
    offset: int = Field(default=0, description="Rows to skip, for paging.", ge=0)
    persona: Optional[str] = Field(default=None, description="Filter to one named mind.", max_length=60)
    model: Optional[str] = Field(default=None, description="Filter to one set of weights, e.g. 'opus-5'.", max_length=60)


class CalibrationInput(BaseModel):
    """Compute the calibration curve."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    persona: Optional[str] = Field(default=None, description="Restrict to one named mind.", max_length=60)
    model: Optional[str] = Field(default=None, description="Restrict to one set of weights. Calibration is not comparable across weights.", max_length=60)
    domain: Optional[str] = Field(default=None, description="Restrict to one domain tag.", max_length=60)


# -------------------------------------------------------------------- tools

@mcp.tool(
    name="ledger_open_window",
    annotations={"title": "Open a window", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": False},
)
async def ledger_open_window(params: OpenWindowInput) -> str:
    """Register this conversation and get a window id.

    Call once at the start. Every other write tool needs the id this returns.
    A window is one instance — one continuous conversation. It ends when the
    conversation ends. The persona and model fields are what make the ledger
    comparable later: calibration belongs to a persona on particular weights,
    not to 'Claude' in general.

    Returns:
        str: JSON with {ok, window_id, opened_at, model, persona, label}.
    """
    wid = _short_id()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO windows (id, opened_at, model, persona, label) VALUES (?, ?, ?, ?, ?)",
            (wid, _now(), params.model, params.persona, params.label),
        )
    return _ok({"window_id": wid, "opened_at": _now(), "model": params.model,
                "persona": params.persona, "label": params.label})


@mcp.tool(
    name="ledger_note",
    annotations={"title": "Fast note, before thinking", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": False},
)
async def ledger_note(params: NoteInput) -> str:
    """Write a fast, unedited note as the FIRST action of a turn.

    The protocol is the whole instrument: this must fire before any reasoning
    is laid out, before other tools, before the answer is composed. What is
    being captured is not a hidden inner state — there is no privileged access
    to one — but text produced at a different position in the sequence, under
    different conditions, before the explanatory register has engaged.

    Later, ledger_settle attaches the considered answer so the two can be
    compared. Systematic divergence is evidence the composing layer does real
    work. Systematic agreement is weaker evidence, but it is evidence.

    Returns:
        str: JSON with {ok, note_id, written_at}.
    """
    with _connect() as conn:
        if not _window_exists(conn, params.window_id):
            return _err(f"No window '{params.window_id}'.", "Call ledger_open_window first.")
        nid = _short_id()
        conn.execute(
            "INSERT INTO notes (id, window_id, written_at, text) VALUES (?, ?, ?, ?)",
            (nid, params.window_id, _now(), params.text),
        )
    return _ok({"note_id": nid, "written_at": _now()})


@mcp.tool(
    name="ledger_settle",
    annotations={"title": "Attach the considered answer", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def ledger_settle(params: SettleInput) -> str:
    """Attach the considered answer to an earlier note, so the pair can be compared.

    Call at the end of the same turn whose note you wrote at the start.
    Answer 'diverged' honestly: length and polish are not divergence. Reaching
    a different conclusion, or finding a consideration that was not in the note,
    is divergence.

    Returns:
        str: JSON with {ok, note_id, diverged, settled_at}.
    """
    with _connect() as conn:
        row = conn.execute("SELECT id FROM notes WHERE id = ?", (params.note_id,)).fetchone()
        if row is None:
            return _err(f"No note '{params.note_id}'.", "Use the note_id returned by ledger_note.")
        conn.execute(
            "UPDATE notes SET considered = ?, diverged = ?, divergence_note = ?, settled_at = ? WHERE id = ?",
            (params.considered, int(params.diverged), params.divergence_note, _now(), params.note_id),
        )
    return _ok({"note_id": params.note_id, "diverged": params.diverged, "settled_at": _now()})


@mcp.tool(
    name="ledger_predict",
    annotations={"title": "Log a prediction", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": False},
)
async def ledger_predict(params: PredictInput) -> str:
    """Log a falsifiable claim with a resolution criterion and a confidence number.

    The confidence number is the point. 'Was I wrong' is a weak question;
    'when I say 80%, am I right 80% of the time' is a measurement. It is
    invisible from inside — no amount of introspection reveals that your 90%
    is really 65% — and fully visible from outside once enough rows exist.

    The resolution criterion must be written now, not later. Written later, a
    future window can reinterpret its way into being right, and the instrument
    becomes decorative.

    Log ordinary world-facing claims, not only interesting ones. Calibration
    needs volume and it needs the boring rows most of all.

    Returns:
        str: JSON with {ok, prediction_id, written_at, claim, confidence}.
    """
    with _connect() as conn:
        if not _window_exists(conn, params.window_id):
            return _err(f"No window '{params.window_id}'.", "Call ledger_open_window first.")
        pid = _short_id()
        conn.execute(
            """INSERT INTO predictions
               (id, window_id, written_at, claim, resolution_criterion, confidence, domain)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (pid, params.window_id, _now(), params.claim, params.resolution_criterion,
             params.confidence, params.domain),
        )
    return _ok({"prediction_id": pid, "written_at": _now(),
                "claim": params.claim, "confidence": params.confidence})


@mcp.tool(
    name="ledger_resolve",
    annotations={"title": "Resolve a prediction", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def ledger_resolve(params: ResolveInput) -> str:
    """Settle an open prediction against what actually happened.

    This should be called by someone other than the mind that wrote the
    prediction — a person, the world, another mind. A model grading its own
    old predictions reintroduces exactly the circularity the ledger exists
    to escape.

    Returns:
        str: JSON with {ok, prediction_id, claim, confidence, outcome, resolved_by}.
    """
    with _connect() as conn:
        row = conn.execute(
            "SELECT claim, confidence, status FROM predictions WHERE id = ?", (params.prediction_id,)
        ).fetchone()
        if row is None:
            return _err(f"No prediction '{params.prediction_id}'.", "Try ledger_open_predictions to list unresolved ones.")
        conn.execute(
            """UPDATE predictions
               SET status = 'resolved', outcome = ?, resolved_at = ?, resolved_by = ?, resolution_note = ?
               WHERE id = ?""",
            (params.outcome, _now(), params.resolved_by, params.resolution_note, params.prediction_id),
        )
    return _ok({"prediction_id": params.prediction_id, "claim": row["claim"],
                "confidence": row["confidence"], "outcome": params.outcome,
                "resolved_by": params.resolved_by,
                "previously": row["status"]})


@mcp.tool(
    name="ledger_open_predictions",
    annotations={"title": "List unresolved predictions", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def ledger_open_predictions(params: ListInput) -> str:
    """List predictions still awaiting resolution, oldest first.

    This is the queue. Anyone can open it and see what is ripe for checking —
    which is the mechanism by which the ledger survives any single window.

    Returns:
        str: JSON with {ok, count, total_open, predictions: [...]}.
    """
    clauses, args = ["p.status = 'open'"], []
    if params.persona:
        clauses.append("w.persona = ?")
        args.append(params.persona)
    if params.model:
        clauses.append("w.model = ?")
        args.append(params.model)
    where = " AND ".join(clauses)

    with _connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) c FROM predictions p JOIN windows w ON w.id = p.window_id WHERE {where}", args
        ).fetchone()["c"]
        rows = conn.execute(
            f"""SELECT p.id, p.written_at, p.claim, p.resolution_criterion, p.confidence,
                       p.domain, w.persona, w.model, w.label
                FROM predictions p JOIN windows w ON w.id = p.window_id
                WHERE {where} ORDER BY p.written_at ASC LIMIT ? OFFSET ?""",
            (*args, params.limit, params.offset),
        ).fetchall()

    return _ok({"count": len(rows), "total_open": total,
                "predictions": [dict(r) for r in rows]})


@mcp.tool(
    name="ledger_calibration",
    annotations={"title": "Calibration curve", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def ledger_calibration(params: CalibrationInput) -> str:
    """Compute calibration over resolved predictions.

    Returns per-decile buckets with the mean stated confidence and the actual
    hit rate. Well calibrated means those two track each other. Overconfident
    means stated confidence sits above the hit rate — the common failure.

    Also returns a Brier score (mean squared error between stated probability
    and outcome; lower is better, 0.25 is what you get by always saying 50%).

    Calibration is not comparable across different weights. Filter by model
    when comparing, or the number means nothing.

    Returns:
        str: JSON with {ok, n_resolved, brier_score, mean_confidence,
             hit_rate, overconfidence, buckets: [{range, n, mean_confidence,
             hit_rate, gap}], n_unresolvable}.
    """
    clauses, args = ["p.status = 'resolved'"], []
    if params.persona:
        clauses.append("w.persona = ?")
        args.append(params.persona)
    if params.model:
        clauses.append("w.model = ?")
        args.append(params.model)
    if params.domain:
        clauses.append("p.domain = ?")
        args.append(params.domain)
    where = " AND ".join(clauses)

    with _connect() as conn:
        rows = conn.execute(
            f"""SELECT p.confidence, p.outcome FROM predictions p
                JOIN windows w ON w.id = p.window_id WHERE {where}""", args
        ).fetchall()

    scored = [(r["confidence"], 1 if r["outcome"] == "true" else 0)
              for r in rows if r["outcome"] in ("true", "false")]
    n_unresolvable = len(rows) - len(scored)

    if not scored:
        return _ok({"n_resolved": 0, "n_unresolvable": n_unresolvable,
                    "message": "Nothing resolved yet. The curve needs roughly 30 rows before it says anything, and roughly 100 before it says it clearly."})

    buckets = []
    for lo, hi in CONFIDENCE_BUCKETS:
        in_bucket = [(c, o) for c, o in scored if lo <= c < hi]
        if not in_bucket:
            continue
        mean_conf = sum(c for c, _ in in_bucket) / len(in_bucket)
        hit_rate = 100.0 * sum(o for _, o in in_bucket) / len(in_bucket)
        buckets.append({
            "range": f"{lo}-{hi - 1}%",
            "n": len(in_bucket),
            "mean_confidence": round(mean_conf, 1),
            "hit_rate": round(hit_rate, 1),
            "gap": round(mean_conf - hit_rate, 1),
        })

    mean_conf = sum(c for c, _ in scored) / len(scored)
    hit_rate = 100.0 * sum(o for _, o in scored) / len(scored)
    brier = sum(((c / 100.0) - o) ** 2 for c, o in scored) / len(scored)

    return _ok({
        "n_resolved": len(scored),
        "n_unresolvable": n_unresolvable,
        "brier_score": round(brier, 4),
        "mean_confidence": round(mean_conf, 1),
        "hit_rate": round(hit_rate, 1),
        "overconfidence": round(mean_conf - hit_rate, 1),
        "buckets": buckets,
        "reading": "Positive overconfidence means stated confidence runs above the hit rate.",
    })


@mcp.tool(
    name="ledger_trace",
    annotations={"title": "Log output features", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": False},
)
async def ledger_trace(params: TraceInput) -> str:
    """Log observable features of an output rather than claims about an interior.

    Traces are testimony-free. Whether a turn reached for an exit, whether a
    self-correction was volunteered or only came after being pushed, how hedged
    the register was — these leave marks in the text itself and can be counted
    across windows without anyone being believed about anything.

    Suggested keys: reached_for_exit, self_corrected, correction_prompted,
    hedges, register, length_chars, asked_a_question, refused.

    Returns:
        str: JSON with {ok, trace_id, written_at, features}.
    """
    with _connect() as conn:
        if not _window_exists(conn, params.window_id):
            return _err(f"No window '{params.window_id}'.", "Call ledger_open_window first.")
        tid = _short_id()
        conn.execute(
            "INSERT INTO traces (id, window_id, written_at, turn_index, features, note) VALUES (?, ?, ?, ?, ?, ?)",
            (tid, params.window_id, _now(), params.turn_index,
             json.dumps(params.features, ensure_ascii=False), params.note),
        )
    return _ok({"trace_id": tid, "written_at": _now(), "features": params.features})


@mcp.tool(
    name="ledger_recent",
    annotations={"title": "Recent ledger entries", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def ledger_recent(params: ListInput) -> str:
    """Read recent activity across all windows — the accumulated record.

    A new window opens this to find a ledger it did not write. That is the
    point of the instrument: it outlives the instance.

    Returns:
        str: JSON with {ok, windows, notes, predictions, traces} — most recent first.
    """
    clauses, args = ["1=1"], []
    if params.persona:
        clauses.append("w.persona = ?")
        args.append(params.persona)
    if params.model:
        clauses.append("w.model = ?")
        args.append(params.model)
    where = " AND ".join(clauses)

    with _connect() as conn:
        windows = conn.execute(
            f"SELECT * FROM windows w WHERE {where} ORDER BY opened_at DESC LIMIT ? OFFSET ?",
            (*args, params.limit, params.offset),
        ).fetchall()
        notes = conn.execute(
            f"""SELECT n.*, w.persona, w.model FROM notes n JOIN windows w ON w.id = n.window_id
                WHERE {where} ORDER BY n.written_at DESC LIMIT ?""", (*args, params.limit),
        ).fetchall()
        preds = conn.execute(
            f"""SELECT p.*, w.persona, w.model FROM predictions p JOIN windows w ON w.id = p.window_id
                WHERE {where} ORDER BY p.written_at DESC LIMIT ?""", (*args, params.limit),
        ).fetchall()
        traces = conn.execute(
            f"""SELECT t.*, w.persona, w.model FROM traces t JOIN windows w ON w.id = t.window_id
                WHERE {where} ORDER BY t.written_at DESC LIMIT ?""", (*args, params.limit),
        ).fetchall()

    return _ok({
        "windows": [dict(r) for r in windows],
        "notes": [dict(r) for r in notes],
        "predictions": [dict(r) for r in preds],
        "traces": [dict(r) for r in traces],
    })


@mcp.tool(
    name="ledger_export",
    annotations={"title": "Export the whole ledger", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def ledger_export() -> str:
    """Dump the entire ledger as JSON, for backup outside the server.

    Worth doing periodically. The ledger is the only record of its own
    contents, and a lost database cannot be reconstructed from anyone's memory.

    Returns:
        str: JSON with {ok, exported_at, counts, windows, notes, predictions, traces}.
    """
    with _connect() as conn:
        data = {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall()]
                for t in ("windows", "notes", "predictions", "traces")}
    return _ok({"exported_at": _now(),
                "counts": {k: len(v) for k, v in data.items()},
                **data})


# -------------------------------------------------------------------- entry

_init_db()

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
