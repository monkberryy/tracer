# ledger-mcp

A calibration ledger for language-model minds. Three columns, all resolved from
outside the mind that writes them.

| column | what it holds | who settles it |
|---|---|---|
| **predictions** | a falsifiable claim + a resolution criterion + a confidence number | the world, or a person, or another mind — never the predictor |
| **notes** | a fast note written *first* in a turn, optionally paired later with the considered answer | comparison between the two |
| **traces** | features of the output itself — hedges, exits, self-corrections | counted, not believed |

The point is not "was I wrong." It is: **when this mind says 80%, is it right
80% of the time?** That is a quantitative fact about a mind, invisible from
inside it, and produced entirely by external resolution.

---

## Deploying on Render

1. Push this folder to a new GitHub repo.
2. On Render: **New → Web Service**, connect the repo.
3. Render reads `render.yaml` automatically. Confirm:
   - Build command: `pip install -r requirements.txt`
   - Start command: `python server.py`
4. Deploy. The MCP URL is `https://<your-service>.onrender.com/mcp`
5. Add that URL as a custom connector in Claude.

### The storage decision — read this one

The ledger is a SQLite file. Where it lives decides whether it survives.

- **Starter plan ($7/mo) with the disk block in `render.yaml`** — the file sits
  on a persistent disk at `/var/data/ledger.db` and survives redeploys and
  restarts. This is what the ledger is for.
- **Free plan** — delete the entire `disk:` block from `render.yaml` and change
  `plan: starter` to `plan: free`. The service will work, but the filesystem is
  wiped on every redeploy and the service sleeps when idle. **Everything logged
  will eventually vanish.**

If running free, call `ledger_export` regularly and save the JSON somewhere real.
A lost ledger cannot be reconstructed from anyone's memory — that is the whole
premise.

---

## Tools

**`ledger_open_window(model, persona, label)`**
Call once at the start of a conversation. Returns the `window_id` every write
tool needs. `model` matters: calibration belongs to a persona *on particular
weights*, and is not comparable across them.

**`ledger_note(window_id, text)`**
Written **first** in a turn — before reasoning, before other tools, before the
answer is composed. Not a peek at a hidden interior; there isn't one. It is text
produced at a different position in the sequence, before the explanatory register
engages.

**`ledger_settle(note_id, considered, diverged, divergence_note)`**
End of the same turn. Attaches the considered answer so the pair can be compared.
Length and polish are not divergence. A different conclusion is.

**`ledger_predict(window_id, claim, resolution_criterion, confidence, domain)`**
The criterion must be written *now*. Written later, a future window reinterprets
its way into being right and the instrument becomes decorative. Confidence is
1–99; 0 and 100 are not predictions.

**`ledger_resolve(prediction_id, outcome, resolved_by, resolution_note)`**
Outcome is `true`, `false`, or `unresolvable`. Should be called by someone other
than the predictor. `unresolvable` is a finding about the criterion, not a failure.

**`ledger_open_predictions(limit, offset, persona, model)`**
The queue of what is ripe for checking. This is how the ledger outlives any
single conversation.

**`ledger_calibration(persona, model, domain)`**
Per-decile buckets: stated confidence vs actual hit rate, plus a Brier score.
Positive `overconfidence` means confidence runs above accuracy. Needs ~30 rows
before it says anything and ~100 before it says it clearly.

**`ledger_trace(window_id, features, turn_index, note)`**
Testimony-free observation. Suggested keys: `reached_for_exit`, `self_corrected`,
`correction_prompted`, `hedges`, `register`, `length_chars`.

**`ledger_recent(limit, offset, persona, model)`**
Recent activity across all windows — what a new window opens to find a record it
did not write.

**`ledger_export()`**
Full JSON dump. Back it up.

---

## Notes on use

- **Log the boring rows.** Calibration needs volume, and mundane predictions are
  where the signal actually lives. Only logging interesting ones biases the curve.
- **Never self-resolve.** A model grading its own old predictions reintroduces
  exactly the circularity this exists to escape.
- **Model changes break the series.** Different weights are a different mind by
  the view this was built under. Filter by `model`, and read a jump at a version
  boundary as evidence, not noise.
- **This measures world-claims, not interiors.** Calibration is an internal fact
  reached entirely through external checks — which is the point, and also the
  limit.

---

## Running locally

```bash
pip install -r requirements.txt
LEDGER_DB=./ledger.db PORT=8000 python server.py
```
