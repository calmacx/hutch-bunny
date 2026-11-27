from datetime import date
from typing import Any
from unittest.mock import Mock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql

from hutch_bunny.core.db.entities import Specimen
from hutch_bunny.core.omop import Varcat
from hutch_bunny.core.rquest_models.availability import AvailabilityQuery
from hutch_bunny.core.solvers.availability_solver import AvailabilitySolver

pytestmark = pytest.mark.unit

SOLVER_SETTINGS = "hutch_bunny.core.solvers.availability_solver.settings"


def rule(varcat: str, **overrides: Any) -> dict[str, Any]:
    return {
        "varname": "OMOP",
        "varcat": varcat,
        "type": "TEXT",
        "oper": "=",
        "value": "4046263",
        **overrides,
    }


def query_counting(
    count_units: list[str],
    rules: list[dict[str, Any]] | None = None,
    rules_oper: str = "AND",
) -> AvailabilityQuery:
    return AvailabilityQuery.model_validate(
        {
            "cohort": {
                "groups": [
                    {
                        "rules": rules if rules is not None else [rule("Specimen")],
                        "rules_oper": rules_oper,
                    }
                ],
                "groups_oper": "AND",
            },
            "uuid": "unique_id",
            "owner": "user1",
            "collection": "collection_id",
            "protocol_version": "v2",
            "char_salt": "salt",
            "count_units": count_units,
        }
    )


def database_returning(*fetches: tuple[int, ...]) -> Mock:
    connection = Mock()
    connection.execute.return_value.fetchone.side_effect = list(fetches)
    engine = Mock()
    engine.dialect = postgresql.dialect()
    engine.connect.return_value.__enter__ = Mock(return_value=connection)
    engine.connect.return_value.__exit__ = Mock(return_value=False)
    db_client = Mock()
    db_client.engine = engine
    return db_client


def modifiers(threshold: int = 10, nearest: int = 10) -> list[Any]:
    return [
        {"id": "Low Number Suppression", "threshold": threshold},
        {"id": "Rounding", "nearest": nearest},
    ]


def solver_settings(
    countable: list[Varcat] | None = None, specimen_enabled: bool = True
) -> Mock:
    return Mock(
        OMOP_COUNTABLE_VARCATS=countable if countable is not None else [Varcat.SPECIMEN],
        OMOP_SPECIMEN_ENABLED=specimen_enabled,
        OMOP_LOCATION_ENABLED=False,
        OMOP_DEATH_ENABLED=False,
    )


def compiled(statement: Any) -> str:
    return str(
        statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


def solve(query: AvailabilityQuery, *fetches: tuple[int, ...], **settings: Any) -> Any:
    with patch(SOLVER_SETTINGS, solver_settings(**settings)):
        solver = AvailabilitySolver(database_returning(*fetches), query)
        with patch.object(solver, "_find_concepts", return_value={}):
            return solver.solve_query(modifiers())


def test_counting_a_table_that_is_not_enabled_is_rejected() -> None:
    query = query_counting(["Condition"], [rule("Condition")])

    with (
        patch(SOLVER_SETTINGS, solver_settings()),
        pytest.raises(ValueError, match="Condition.*not enabled"),
    ):
        AvailabilitySolver(database_returning(), query)


def test_every_requested_unit_must_be_enabled() -> None:
    query = query_counting(
        ["Specimen", "Condition"], [rule("Specimen"), rule("Condition")]
    )

    with (
        patch(SOLVER_SETTINGS, solver_settings([Varcat.SPECIMEN])),
        pytest.raises(ValueError, match="Condition.*not enabled"),
    ):
        AvailabilitySolver(database_returning(), query)


def test_counting_a_table_in_the_allowlist_is_accepted() -> None:
    query = query_counting(["Condition"], [rule("Condition")])

    with patch(SOLVER_SETTINGS, solver_settings([Varcat.SPECIMEN, Varcat.CONDITION])):
        AvailabilitySolver(database_returning(), query)


def test_counting_specimens_requires_the_specimen_feature() -> None:
    with (
        patch(SOLVER_SETTINGS, solver_settings(specimen_enabled=False)),
        pytest.raises(ValueError, match="OMOP_SPECIMEN_ENABLED"),
    ):
        AvailabilitySolver(database_returning(), query_counting(["Specimen"]))


def test_requesting_no_units_needs_no_allowlist_or_specimen_feature() -> None:
    with patch(SOLVER_SETTINGS, solver_settings([], specimen_enabled=False)):
        AvailabilitySolver(database_returning(), query_counting([]))


def test_record_count_query_counts_rows_and_distinct_persons_in_the_cohort() -> None:
    query = query_counting(["Specimen"])
    with patch(SOLVER_SETTINGS, solver_settings()):
        solver = AvailabilitySolver(database_returning(), query)
        group_query = solver._build_group_query(query.cohort.groups[0], {})
        statement = solver._construct_record_count_query(
            [group_query], [query.cohort.groups[0].rules[0]]
        )

    sql = compiled(statement)

    assert "count(*)" in sql
    assert "count(DISTINCT" in sql
    assert "specimen.specimen_concept_id = 4046263" in sql
    assert "person_id IN" in sql
    assert "measurement" not in sql


def test_record_count_query_for_another_table_counts_only_that_tables_rows() -> None:
    query = query_counting(["Condition"], [rule("Condition", value="201826")])
    with patch(SOLVER_SETTINGS, solver_settings([Varcat.CONDITION])):
        solver = AvailabilitySolver(database_returning(), query)
        group_query = solver._build_group_query(query.cohort.groups[0], {})
        statement = solver._construct_record_count_query(
            [group_query], [query.cohort.groups[0].rules[0]]
        )

    counted_rows = compiled(statement).split("SELECT count(*)")[1]

    assert "condition_occurrence.condition_concept_id = 201826" in counted_rows
    assert "UNION ALL" not in counted_rows
    assert "measurement" not in counted_rows
    assert "count(DISTINCT" in counted_rows


def test_record_count_query_counts_records_matching_any_of_several_rules() -> None:
    query = query_counting(
        ["Specimen"],
        [rule("Specimen"), rule("Specimen", value="4001225")],
        rules_oper="OR",
    )
    with patch(SOLVER_SETTINGS, solver_settings()):
        solver = AvailabilitySolver(database_returning(), query)
        group_query = solver._build_group_query(query.cohort.groups[0], {})
        statement = solver._construct_record_count_query(
            [group_query], query.cohort.groups[0].rules
        )

    counted_rows = compiled(statement).split("SELECT count(*)")[1]

    assert "specimen.specimen_concept_id = 4046263" in counted_rows
    assert "specimen.specimen_concept_id = 4001225" in counted_rows
    assert "UNION" in counted_rows
    assert "UNION ALL" not in counted_rows


def specimen_record_count(
    specimens: list[tuple[int, int]], counted_values: list[str]
) -> tuple[int, int]:
    engine = create_engine("sqlite://")
    Specimen.__table__.create(engine)
    db_client = Mock()
    db_client.engine = engine
    query = AvailabilityQuery.model_validate(
        {
            "cohort": {
                "groups": [
                    {"rules": [rule("Specimen", value=value)], "rules_oper": "AND"}
                    for value in counted_values
                ],
                "groups_oper": "OR",
            },
            "uuid": "unique_id",
            "owner": "user1",
            "collection": "collection_id",
            "protocol_version": "v2",
            "char_salt": "salt",
            "count_units": ["Specimen"],
        }
    )
    counted_rules = query.counted_rules(Varcat.SPECIMEN)
    with engine.begin() as connection:
        connection.execute(
            Specimen.__table__.insert(),
            [
                {
                    "person_id": person_id,
                    "specimen_concept_id": concept_id,
                    "specimen_type_concept_id": 0,
                    "specimen_date": date(2024, 1, 1),
                }
                for person_id, concept_id in specimens
            ],
        )
        with patch(SOLVER_SETTINGS, solver_settings()):
            solver = AvailabilitySolver(db_client, query)
            group_queries = [
                solver._build_group_query(group, {}) for group in query.cohort.groups
            ]
            statement = solver._construct_record_count_query(
                group_queries, counted_rules
            )
        row = connection.execute(statement).fetchone()
    assert row is not None
    return int(row[0]), int(row[1])


def test_specimens_matching_any_counted_rule_are_all_counted() -> None:
    specimens = [(1, 4046263), (1, 4001225), (2, 4046263), (3, 9999999)]

    assert specimen_record_count(specimens, ["4046263", "4001225"]) == (3, 2)


def test_a_specimen_matched_by_two_rules_is_counted_once() -> None:
    specimens = [(1, 4046263), (2, 4046263)]

    assert specimen_record_count(specimens, ["4046263", "4046263"]) == (2, 2)


def test_exclusion_rules_do_not_add_to_the_record_count() -> None:
    query = query_counting(
        ["Specimen"],
        [rule("Specimen"), rule("Specimen", oper="!=", value="4001225")],
    )
    connection = Mock()
    connection.execute.return_value.fetchone.side_effect = [(40,), (146, 12)]
    db_client = database_returning()
    db_client.engine.connect.return_value.__enter__ = Mock(return_value=connection)

    with patch(SOLVER_SETTINGS, solver_settings()):
        solver = AvailabilitySolver(db_client, query)
        with patch.object(solver, "_find_concepts", return_value={}):
            solver.solve_query(modifiers())

    record_count_statement = connection.execute.call_args_list[1].args[0]
    counted_rows = compiled(record_count_statement).split("SELECT count(*)")[1]

    assert "4046263" in counted_rows
    assert "4001225" not in counted_rows


def test_no_units_returns_the_person_count_as_an_integer() -> None:
    assert solve(query_counting([]), (40,)) == 40


def test_a_requested_unit_is_returned_alongside_the_person_count() -> None:
    result = solve(query_counting(["Specimen"]), (40,), (146, 12))

    assert result == {"person": 40, "specimen": 150}


def test_a_unit_is_suppressed_when_too_few_persons_contribute() -> None:
    result = solve(query_counting(["Specimen"]), (40,), (500, 9))

    assert result == {"person": 40, "specimen": 0}


def test_several_units_are_each_returned_under_their_lower_cased_table_name() -> None:
    query = query_counting(
        ["Specimen", "Condition"], [rule("Specimen"), rule("Condition")]
    )

    result = solve(
        query,
        (40,),
        (146, 12),
        (33, 11),
        countable=[Varcat.SPECIMEN, Varcat.CONDITION],
    )

    assert result == {"person": 40, "specimen": 150, "condition": 30}


def final_count(
    person_ids: list[int], rounding: int, low_number: int
) -> int | None:
    engine = create_engine("sqlite://")
    Specimen.__table__.create(engine)
    db_client = Mock()
    db_client.engine = engine
    with engine.begin() as connection:
        connection.execute(
            Specimen.__table__.insert(),
            [
                {
                    "person_id": person_id,
                    "specimen_concept_id": 4046263,
                    "specimen_type_concept_id": 0,
                    "specimen_date": date(2024, 1, 1),
                }
                for person_id in person_ids
            ],
        )
        with patch(SOLVER_SETTINGS, solver_settings()):
            solver = AvailabilitySolver(db_client, query_counting([]))
            statement = solver._construct_final_query(
                [select(Specimen.person_id)], rounding, low_number
            )
        row = connection.execute(statement).fetchone()
    return None if row is None else int(row[0])


def test_person_count_counts_people_not_records() -> None:
    assert final_count([1] * 5 + [2], rounding=0, low_number=0) == 2


def test_low_number_suppression_counts_people_not_records() -> None:
    assert final_count([1] * 12, rounding=0, low_number=10) is None


def test_min_occurrences_reaches_the_rule_query() -> None:
    query = query_counting([], [rule("Specimen", min_occurrences=10)])
    with patch(SOLVER_SETTINGS, solver_settings()):
        solver = AvailabilitySolver(database_returning(), query)
        rule_query = solver._build_rule_query(query.cohort.groups[0].rules[0])

    assert "HAVING count(*) >= 10" in compiled(rule_query)
