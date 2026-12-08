# sheet-mapper

Mapping a customer's spreadsheet export onto your schema by hand takes an engineer most of a day. A model is faster, but when nobody checks its work, a day/month swap imports cleanly and is wrong in every row.

`sheet-mapper` takes a customer's spreadsheet export (CSV or XLSX) and proposes how each column maps onto your product's schema. Each proposal has a confidence, the evidence behind it, and the transform it would apply: a date format, a decimal separator, a unit conversion, a split or a merge. A dry run applies the mapping to every row and reports what would fail. Nothing is imported until a person confirms the mapping. Confirmed mappings are saved per customer and reused on their next export, with a check for headers or formats that changed.

It runs without API keys. The mapping tiers are a deterministic matcher, a local embedding model (all-MiniLM-L6-v2), and an LLM tier that uses a fake provider unless you configure a real endpoint.

## The problem

Every new customer sends exports from a different system. Headers look like `Cust Nm`, `PHONE#`, `Zip/Postal` or `Created (MM/DD)`. There is a title row and a notes row above the header, a totals row at the bottom, blank rows in the middle, and the header repeated at every page break. Dates come in three formats, money as `$1,234.50` in one file and `1.234,50` in the next, yes/no as `Y`, `TRUE`, `1` or `ja`, lengths as `12 ft` or `140 cm`. One column holds a full name or `Austin, TX 78701` and has to be split. Two columns (`Addr 1` and `Addr 2`, or an area code and a number) have to be merged.

Mapping this by hand takes an engineer most of a day per customer. Letting a model do it unchecked is faster, and the failures are quiet: a day/month swap, a weight in grams read as pounds, or a fax number filed as the customer's phone imports cleanly and is wrong in every row.

## The design

```
read -> profile columns -> score (column, target) pairs -> proposals -> review -> dry run -> confirm -> import
```

1. Reader (`reader.py`). The reader finds the header row by looking for a row of distinct text labels about as wide as the data, skipping title and notes rows. It joins group labels from a merged row above the header (`Billing Address` over `Street | City | Zip` becomes `Billing Address City`) and from stacked two-row headers. Blank rows, totals rows, repeated header rows and one-cell note rows are dropped, and each one is recorded with the reason.
2. Profile (`infer.py`). For each column, the profiler measures the share of values that parse as each kind: date (with the format, and a note when day and month can't be told apart), number (the decimal separator is decided by votes from values like `1,234.50`), money with its currency, percent, phone with extensions, email, boolean, unit (`12 ft`, `3.5 m`, or a unit in the header such as `Weight (kg)`), ZIP, US state, `City, ST 12345`, person name (`First Last` or `Last, First`) and identifier codes. Each kind keeps the sample values that matched and the ones that didn't. Those samples are the evidence the reviewer sees.
3. Scoring. Each tier scores every (column, target) pair.
   - Deterministic: header normalization (`Cust Nm` becomes `customer name`, `ADDR2` becomes `address 2`, hints like `(MM/DD)` or `(kg)` are pulled out), a synonym table (`data/synonyms.yaml`) and value-type compatibility. A synonym hit with matching values scores 1.0.
   - Embedding: the header plus three sample values, embedded with all-MiniLM-L6-v2 and compared with each field's description from the schema, weighted by the same type compatibility.
   - LLM: the model gets the field list and each column's samples and must reply with JSON that passes a JSON Schema. Each mapping has to cite sample values, and the cited values have to be in the column. A target name that isn't in the schema is rejected, as is a mapping with no citations. "No match" is a valid answer. A reply that isn't valid JSON gets one retry with the parse error. The model only picks targets. Transforms are always built from the profile, because the profile can be checked against every row.
   - Combined: the score is `max(deterministic, 0.85 x embedding)`, plus 0.1 when both tiers pick the same target. A match only the embedding supports is capped below the high-confidence line.
4. Proposals (`mapping.py`). Proposals come from a greedy one-to-one assignment over the scores, so no field gets two columns and a column doesn't fall back to a weak second choice when its best target is taken. In the deterministic and combined tiers, helper columns such as `Address 2` or `Area Code` merge into the mapped column they belong to. Confidence is high at 0.85 or more and medium at 0.6 or more. Each unmapped column says why: either nothing scored above the threshold, or its best target went to another column. A "no match" never gets more than medium confidence, so a person always looks at what is being left out.
5. Dry run (`dryrun.py`). The dry run applies the mapping to every row and reports the rows that would fail and why; the values it coerced (`$1,234.50` to `1234.5`, `Y` to `true`); values that became empty because they couldn't be parsed; enum misses with a suggested fix (`Shiped`, did you mean `shipped`?); required fields with no column; and the rows the reader dropped. A failure in a required field holds the row back. A failure in an optional field leaves that field empty and is listed as a warning.
6. Review and confirm (`web.py`, `store.py`). A local page lists each source column with its samples, the proposed target, confidence, reasons and transform. The reviewer accepts, changes or skips each proposal, then runs the dry run. Confirming saves the mapping under the customer's name. On the customer's next export, unchanged columns come back already accepted. Renamed columns (same kind of values, similar header), new columns, removed columns and changed formats (a different date format or decimal separator) are flagged for review. `sheetmapper import` refuses to run without a confirmed mapping, and also refuses when the export has drifted from it.

The target schema is one YAML file, `src/sheetmapper/data/crm_schema.yaml`: customers, orders and line items, with types, required fields, enums with aliases, a ZIP pattern, and composites (full name, city/state/ZIP) that split into fields. Pass `--schema` to use your own.

## Quick start

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ui,embed]"     # embed pulls sentence-transformers; the first run downloads the model

sheetmapper profile  eval/test/10_tracksheet_orders.csv
sheetmapper propose  eval/test/10_tracksheet_orders.csv --entity orders --out mapping.json
sheetmapper dryrun   eval/test/10_tracksheet_orders.csv --mapping mapping.json
sheetmapper confirm  eval/test/10_tracksheet_orders.csv --mapping mapping.json --customer acme
sheetmapper import   eval/test/10_tracksheet_orders.csv --customer acme --out records.jsonl
sheetmapper serve    # review page on http://127.0.0.1:8000
```

The example file is a hand-kept sheet with a notes row above the header, blank rows, a `TOTAL` row and a few dates typed in a different format. Part of the `propose` output:

```
Shipped On      -> ship_date      high   0.88  {"op": "parse_date", "format": "%m/%d/%Y"}
                   values: date (format=%m/%d/%Y): 20/21 values, e.g. '03/13/2024', ...; not matching: '2023-04-21'
Amount          -> total_amount   high   1.00  {"op": "parse_number", "decimal": "."}
Internal Note   -> (no match)     low    0.40
                   best match notes (0.60) is already taken by another column
Fax             -> (no match)     medium 0.76
```

and the dry run:

```
36/38 rows would import, 2 fail
      2  order_date: date in a different format
  coerced total_amount: 38 values, e.g. [['$1,083.43', 1083.43], ['$2,812.39', 2812.39]]
  became empty ship_date: 1
```

Without `[embed]`, use `--tier deterministic` or `--embedder hashing` (a character-trigram stand-in the tests use).

To try a real model in the LLM tier, point it at any OpenAI-compatible endpoint (a local server works) and pass `--tier llm --llm endpoint`:

```bash
export SHEETMAPPER_LLM_BASE_URL=http://localhost:11434/v1
export SHEETMAPPER_LLM_MODEL=your-model
export SHEETMAPPER_LLM_API_KEY=...   # only if the server needs one
```

The endpoint is off by default, and it was not used for the results below.

## Results

The eval set is 36 made-up exports. Of these, 32 come from `eval/generate.py` (seed 7) and imitate five fictional source systems. The other 4 were written by hand to include oddities the generator doesn't produce: a `Last, First` client list with a `Client count: 5` footer, a lumber invoice with `8'` and `96 in` lengths and weights in kg, an order export with German headers and a German status value, and a two-row stacked header.

| System | What its exports look like |
|---|---|
| shoplane | web shop admin: snake_case headers, ISO dates, `0.15` discounts, weight in grams |
| kontor | European ERP: semicolons, `dd.mm.yyyy`, `1.234,50`, state names, `Customer Price Group` |
| fieldbook | XLSX workbook: title rows, merged group headers, native Excel dates, ZIPs that lost their leading zero, totals row |
| oldcrm | legacy CRM: `CUST_NM` as `SMITH, JOHN`, two-digit years, `Y/N`, `CITY_ST_ZIP`, split area codes, page-break headers |
| tracksheet | hand-kept sheet: notes row, `$1,234.50`, `12 ft` and `140 cm` in one column, typos, some dates typed differently |

Every file has a gold answer: the target and transform for each of its 415 source columns (344 should map, 71 should not) and the correct imported record for each of its 1,259 data rows. Each script-made file has one to three junk columns (`Fax`, `Last Contacted`, `Internal Note`, `Rep` and so on) that should map to nothing.

```bash
python eval/generate.py --seed 7 --files 32 --out eval/test --hand
sheetmapper eval eval/test --out eval/results/test.json
```

| Tier | Mapping accuracy | No-match recall | High-conf precision (share of columns marked high) | Transform accuracy | Rows correct | Rows silently wrong |
|---|---|---|---|---|---|---|
| deterministic | 89.5% (308/344) | 94.4% (67/71) | 100.0% (258/258; 62.2%) | 99.0% (305/308) | 29.4% (370/1259) | 12.7% (160/1259) |
| embedding | 89.0% (306/344) | 91.5% (65/71) | 100.0% (126/126; 30.4%) | 96.7% (296/306) | 39.9% (502/1259) | 12.0% (151/1259) |
| combined | 93.9% (323/344) | 93.0% (66/71) | 100.0% (280/280; 67.5%) | 99.1% (320/323) | 59.0% (743/1259) | 17.9% (225/1259) |

This ran on an Apple M4, CPU only. The deterministic tier took 0.38 s for all 36 files, the embedding tier 7.9 s including loading the model, and the combined tier 0.9 s with the model already loaded.

What the columns mean:

| Column | Definition |
|---|---|
| Mapping accuracy | columns that should map whose proposed target is the gold target |
| No-match recall | columns that should map to nothing and were left unmapped |
| High-conf precision | of the columns a tier marked high confidence, the share that were right; in brackets, how many columns got that mark |
| Transform accuracy | of the columns with the right target, the share whose transform matches gold on the operation and its key parameter (date format, decimal separator, source unit, name order, merge) |
| Rows correct | data rows whose imported record equals the gold record exactly |
| Rows silently wrong | rows with a wrong or extra value that the dry run raised nothing about |

Rows correct is much lower than column accuracy because one missed column makes every row of that file incomplete. For the combined tier, the 516 rows that weren't correct split into 228 incomplete (every imported value right, some field missing), 225 silently wrong and 63 flagged by the dry run.

The eval accepts every proposal as it stands, with nobody reviewing, so the last two columns show what would happen if you skipped review. In the deterministic, embedding and combined tiers, every column mapped to the wrong target was marked medium or low confidence. For the combined tier, accepting only high-confidence proposals would have imported no wrong target and no wrong transform, and left 32.5% of the columns for a person.

The combined tier maps more columns than either tier alone, which raises rows correct to 59%, up from 29% (deterministic) and 40% (embedding). Some of the extra mappings are wrong, so its silently wrong rows go up too (17.9% against 12.7% for deterministic). All 225 of those rows trace back to the mistakes below, each of which was proposed at medium or low confidence:

- `Fax` columns full of phone numbers went to `phone`, through the rule that maps a column on its values alone when the header doesn't help (3 files).
- `grams_weight` went to `weight_lb` with no conversion, because neither the header nor the values say grams. The proposal's reasons include "no unit given, assuming the stored unit".
- `SHIP_CSZ` (values like `Austin, TX 78701`) went to `ship_city` and `SEQ` to `quantity`, both on the embedding score.
- `Internal Note` went to `notes` in a file with no other notes column.
- `Line 2` was not merged into the street, because it isn't in the synonym table's merge list.

The LLM tier is left out of the table because without an endpoint it runs on a fake provider, whose scores say nothing about how a real model would do (they are in `eval/results/test.json`). The eval run does test its guardrails: the fake provider picks the target whose name is most similar to the header as a string, and was told to break 20% of its replies (malformed JSON), invent a target name in 5% of mappings, and cite a value that isn't in the column in another 5%. The validator rejected or retried 32 of those across the 36 files. To score a real model, point `--llm endpoint` at an OpenAI-compatible server and rerun the eval.

Thresholds, score weights and the rules added after the first run (identifier fields hold code-like values, a column doesn't take a weak second choice, a no-match is never high confidence) were tuned on a separate dev set, `eval/dev` (seed 1, 15 files), whose scores are in `eval/results/dev.json` (combined: 98.6% mapping accuracy, 87.5% rows correct). The test numbers above come from a single run after that tuning. One person wrote both the synonym table and the generator's header variants. The variants were written as plausible exports, not copied from the table, but many headers appear in both, which flatters the deterministic tier on the script-made files. The hand-written files and the German headers show what happens when the two don't overlap.

## Tests

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest
```

The 98 tests run in about a second with no network and no model download (the embedding tests use the trigram stand-in). They cover:

- header-row detection: title and notes rows, merged and stacked group headers, totals, blank, repeated-header and note rows, semicolon and cp1252 files
- inference for each messy format described above, and every transform including splits and merges
- LLM reply validation: malformed JSON, schema violations, invented targets, citations not in the column, retry and giving up
- dry-run report contents
- saved-mapping reuse and drift detection: rename, add, remove, reorder, format change, and `import` refusing on drift
- the review page's API
- the eval metric arithmetic, and that the generator is deterministic and its gold columns match what the reader sees

CI runs them on Python 3.11 and 3.12, plus a smoke run of the eval.

## Limits

- sheet-mapper reads one sheet per file and maps one entity per import, which the user chooses. An export that mixes customers and orders in one sheet has to be split first.
- Header detection looks at the first 25 rows and needs a row of text labels. A sheet with no header row is refused.
- Day/month order comes from the values (any day above 12) or a header hint. When every value reads both ways and there's no hint, the tool assumes US order and says so in the reasons.
- The synonym table, field descriptions and embedding model are English. The German headers in the hand-written file were mostly not mapped.
- Value types are US-centric: phone numbers parse as North American, postal codes as US ZIP codes, states as US states.
- Unit conversion covers length and weight. A unit that only appears as a word inside the header (`grams_weight`) is not detected.
- The review page keeps uploads in memory and has no login. It is meant to run on the reviewer's own machine.
- The eval data is synthetic. Real exports will fail in ways that neither the generator nor the hand-written files cover.

## License

MIT. See [LICENSE](LICENSE).
