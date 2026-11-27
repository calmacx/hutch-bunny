# Record counting and minimum occurrences (spike/DP-1293)

BUNNY availability queries count persons. This change adds two optional capabilities: asking for record counts alongside the person count, and requiring a minimum number of occurrences. Queries that use neither behave exactly as before.

## Query fields

| Field | Where | Values | Default |
|---|---|---|---|
| `min_occurrences` | `Rule` | integer, at least 1 | none |
| `count_units` | `AvailabilityQuery` | list of tables (`Specimen`, `Condition`, `Drug`, `Measurement`, `Observation`, `Procedure`) | `[]` |

Both fields need agreement with the upstream query schema (RQUEST/Relay) before they can be sent in production. Until then they are exercised by BUNNY's own tests only.

### `min_occurrences`

A rule with `min_occurrences: N` matches persons who have at least N matching rows. It works on any table.

- The per-table queries for the rule are combined with `UNION ALL`, so a person with 2 condition rows and 1 measurement row for the same concept has 3 occurrences.
- The result is grouped by `person_id` with `HAVING count(*) >= N`, and it still returns a person set, so it combines with other rules through the existing INTERSECT and UNION logic.
- Without `min_occurrences` the tables are combined with `UNION`, as before.

"How many people have at least 10 specimen-A samples" is a Specimen rule with `min_occurrences: 10`.

### `count_units`

`count_units` names the extra counts to return **alongside** the person count. The person count is always returned. `count_units: ["Specimen"]` also returns the number of specimen rows: "how many specimen-A samples are there".

- For each table listed, the query must contain at least one inclusion (`=`) rule with that `varcat`. Exclusion rules for the table and rules for other tables may exist and only restrict the cohort. This is checked when the query is parsed.
- A table may be listed only once. `Person`, `Location` and `Death` cannot be counted.
- Each count is the number of rows of that table matching any of its inclusion rules (concept, age, time constraints) whose `person_id` is in the cohort produced by all the groups. A row matched by two rules is counted once, because rows are de-duplicated on the table's record id. `Condition` counts `condition_occurrence` rows, `Drug` counts `drug_exposure` rows, and so on. Cohort membership is still decided by the existing rule logic.
- It can be combined with `min_occurrences`: the cohort then contains only persons meeting the minimum, and the counts are the rows of those persons.

### Which tables may be counted

Counting is limited by the `OMOP_COUNTABLE_VARCATS` setting, a JSON list of table names. It defaults to `["Specimen"]`, so listing any other table in `count_units` raises a `ValueError` when the solver is created. For example, `OMOP_COUNTABLE_VARCATS=["Specimen","Condition"]` also enables counting condition records.

Counting `Specimen` additionally requires `OMOP_SPECIMEN_ENABLED=true`.

## Examples

The concept ID `4046263` is a placeholder for "specimen-A". Each example needs `OMOP_SPECIMEN_ENABLED=true`. They are also in `tests/queries/availability/` as `specimen_count_alongside_persons.json`, `specimen_min_occurrences.json` and `specimen_count_with_min_occurrences.json`, which can be run through the CLI against a database that has specimen data.

### How many people have specimen-A, and how many specimen-A samples are there?

```json
{
  "uuid": "unique_id",
  "owner": "user1",
  "collection": "collection_id",
  "protocol_version": "v2",
  "char_salt": "salt",
  "count_units": ["Specimen"],
  "cohort": {
    "groups": [
      {
        "rules": [
          { "varname": "OMOP", "varcat": "Specimen", "type": "TEXT", "oper": "=", "value": "4046263" }
        ],
        "rules_oper": "AND"
      }
    ],
    "groups_oper": "OR"
  }
}
```

### How many people have at least 10 specimen-A samples?

`count_units` is omitted, so only the person count is returned.

```json
{
  "uuid": "unique_id",
  "owner": "user1",
  "collection": "collection_id",
  "protocol_version": "v2",
  "char_salt": "salt",
  "cohort": {
    "groups": [
      {
        "rules": [
          {
            "varname": "OMOP",
            "varcat": "Specimen",
            "type": "TEXT",
            "oper": "=",
            "value": "4046263",
            "min_occurrences": 10
          }
        ],
        "rules_oper": "AND"
      }
    ],
    "groups_oper": "OR"
  }
}
```

### How many people have at least 10 specimen-A samples, and how many samples do they have?

Both fields together: the cohort is the persons with at least 10 samples, and the specimen count is the specimen rows of those persons.

```json
{
  "uuid": "unique_id",
  "owner": "user1",
  "collection": "collection_id",
  "protocol_version": "v2",
  "char_salt": "salt",
  "count_units": ["Specimen"],
  "cohort": {
    "groups": [
      {
        "rules": [
          {
            "varname": "OMOP",
            "varcat": "Specimen",
            "type": "TEXT",
            "oper": "=",
            "value": "4046263",
            "min_occurrences": 10
          }
        ],
        "rules_oper": "AND"
      }
    ],
    "groups_oper": "OR"
  }
}
```

## Response

The response is the usual availability result. The shape of `queryResult.count` depends on the query:

- **No `count_units`**: `count` is an integer, the person count, exactly as before.
- **With `count_units`**: `count` is an object with the person count and one entry per requested table. The keys are `person` and the lower-cased table name.

Without `count_units`:

```json
{
  "uuid": "unique_id",
  "status": "ok",
  "collection_id": "collection_id",
  "message": "",
  "protocolVersion": "v2",
  "queryResult": {
    "count": 40,
    "datasetCount": 1,
    "files": []
  }
}
```

With `count_units: ["Specimen"]`:

```json
{
  "uuid": "unique_id",
  "status": "ok",
  "collection_id": "collection_id",
  "message": "",
  "protocolVersion": "v2",
  "queryResult": {
    "count": { "person": 40, "specimen": 150 },
    "datasetCount": 1,
    "files": []
  }
}
```

Disclosure control is applied to each count as described below. Here 40 people matched, and 146 specimen rows from 12 contributing people became 150. If fewer distinct people than the low-number threshold contributed specimen rows, `specimen` would be `0`.

### Errors

- A query that fails validation (for example `count_units: ["Specimen"]` with no Specimen rule), or that lists a table not in `OMOP_COUNTABLE_VARCATS`, is rejected before it runs. The reason is logged by BUNNY, but no result is sent back upstream, so the requester sees no response for it.
- A failure while the query is running returns `status: "error"` with `count: 0`.

### Daphne API

The Daphne API (`spike/DP-1293`) sends `count_units: ["Specimen"]` when its `query-record-counting` flag is on and the query has at least one Specimen inclusion rule. It stores `count.person` as the result count and the other counts in `result.metadata.record_counts`.

## Specimen rules

A rule with `varcat: Specimen` now targets the `specimen` table only. Previously it matched the same concept in any clinical table. If `OMOP_SPECIMEN_ENABLED` is off, a Specimen rule matches no one, as Death and Location rules do.

## Disclosure control

Low-number suppression and rounding were designed for person counts. A record count of 10 could be one person with 10 records, so suppressing on the record count would under-protect.

For each table in `count_units` (`record_count_filters` in `core/obfuscation.py`):

1. If the number of distinct persons contributing rows is below the low-number threshold, the result is 0.
2. Otherwise the record count is rounded to the rounding target.

The record count itself is never compared with the low-number threshold.

The `person` count is always `count(DISTINCT person_id)`, and its low-number suppression uses that same distinct count. Every rule query also returns each person once. A person with many matching records is therefore counted once and never pushes a cohort past the threshold. See [specimen-person-count-overcount.md](../specimen-person-count-overcount.md) for the bug this fixed.

### Points for the disclosure owners

- `min_occurrences` lets a researcher change N and compare results (N against N+1) to learn how many persons have exactly N occurrences. Rounding blunts this but does not remove it.
- A record count combined with a person count gives a rough average number of records per person.
- Enabling more tables in `OMOP_COUNTABLE_VARCATS` widens both of the above, which is why it is off by default.
- These are disclosure-control questions that may have data protection implications under regulations such as GDPR. This document is not legal advice, so the data protection owners should review it before the fields are enabled for real collections.

## Not in scope

- Record counts in Distribution results.
- Constraints on specimen `quantity`, unit, anatomic site or disease status.
- Looking up the concept's domain to choose the table to count. The table comes from the counted table name only (proof of concept).
- `min_occurrences` still counts occurrences across every table the rule is unioned over.
- Adding `specimen` to the startup required-tables check. Death and Location are not checked there either, and Snowflake has its own implementation.
