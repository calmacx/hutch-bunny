import json
from typing import Any

import pytest
from pydantic import ValidationError

from hutch_bunny.core.omop import Varcat
from hutch_bunny.core.rquest_models.availability import AvailabilityQuery
from hutch_bunny.core.rquest_models.rule import Rule

pytestmark = pytest.mark.unit


def rule(varcat: str, **overrides: Any) -> dict[str, Any]:
    return {
        "varname": "OMOP",
        "varcat": varcat,
        "type": "TEXT",
        "oper": "=",
        "value": "4046263",
        **overrides,
    }


def availability_payload(
    groups: list[list[dict[str, Any]]], **overrides: Any
) -> dict[str, Any]:
    return {
        "cohort": {
            "groups": [{"rules": rules, "rules_oper": "AND"} for rules in groups],
            "groups_oper": "AND",
        },
        "uuid": "unique_id",
        "owner": "user1",
        "collection": "collection_id",
        "protocol_version": "v2",
        "char_salt": "salt",
        **overrides,
    }


def test_existing_queries_request_no_extra_counts() -> None:
    query = AvailabilityQuery.model_validate(availability_payload([[rule("Specimen")]]))

    assert query.count_units == []


def test_rule_min_occurrences_defaults_to_none() -> None:
    assert Rule(varcat="Specimen").min_occurrences is None


@pytest.mark.parametrize("invalid", [0, -1])
def test_rule_rejects_min_occurrences_below_one(invalid: int) -> None:
    with pytest.raises(ValidationError):
        Rule(varcat="Specimen", min_occurrences=invalid)  # type: ignore[call-arg]


@pytest.mark.parametrize("varcat", ["Specimen", "Condition", "Measurement"])
def test_min_occurrences_is_accepted_on_any_table(varcat: str) -> None:
    query = AvailabilityQuery.model_validate(
        availability_payload([[rule(varcat, min_occurrences=3)]])
    )

    assert query.cohort.groups[0].rules[0].min_occurrences == 3


@pytest.mark.parametrize("varcat", ["Specimen", "Condition", "Drug", "Measurement"])
def test_count_units_accepts_a_table_with_exactly_one_matching_rule(
    varcat: str,
) -> None:
    query = AvailabilityQuery.model_validate(
        availability_payload(
            [[rule(varcat), rule("Observation")]], count_units=[varcat]
        )
    )

    assert query.count_units == [Varcat(varcat)]


def test_count_units_accepts_several_tables() -> None:
    query = AvailabilityQuery.model_validate(
        availability_payload(
            [[rule("Specimen"), rule("Condition")]],
            count_units=["Specimen", "Condition"],
        )
    )

    assert query.count_units == [Varcat.SPECIMEN, Varcat.CONDITION]


@pytest.mark.parametrize("varcat", ["Person", "Location", "Death"])
def test_count_units_rejects_tables_that_cannot_be_counted(varcat: str) -> None:
    payload = availability_payload([[rule(varcat)]], count_units=[varcat])

    with pytest.raises(ValidationError, match="cannot be counted"):
        AvailabilityQuery.model_validate(payload)


def test_count_units_rejects_an_unknown_value() -> None:
    payload = availability_payload([[rule("Specimen")]], count_units=["specimens"])

    with pytest.raises(ValidationError):
        AvailabilityQuery.model_validate(payload)


def test_count_units_rejects_duplicates() -> None:
    payload = availability_payload(
        [[rule("Specimen")]], count_units=["Specimen", "Specimen"]
    )

    with pytest.raises(ValidationError, match="more than once"):
        AvailabilityQuery.model_validate(payload)


def test_count_units_rejects_a_query_with_no_rule_for_that_table() -> None:
    payload = availability_payload([[rule("Condition")]], count_units=["Specimen"])

    with pytest.raises(ValidationError, match="at least one Specimen inclusion rule"):
        AvailabilityQuery.model_validate(payload)


def test_count_units_accepts_a_query_with_several_rules_for_that_table() -> None:
    query = AvailabilityQuery.model_validate(
        availability_payload(
            [[rule("Specimen"), rule("Specimen", value="4000000")]],
            count_units=["Specimen"],
        )
    )

    assert query.count_units == [Varcat.SPECIMEN]


def test_count_units_accepts_an_exclusion_alongside_an_inclusion() -> None:
    query = AvailabilityQuery.model_validate(
        availability_payload(
            [[rule("Specimen"), rule("Specimen", oper="!=", value="4000000")]],
            count_units=["Specimen"],
        )
    )

    assert query.count_units == [Varcat.SPECIMEN]


def test_several_rules_for_a_table_are_allowed_when_no_units_are_requested() -> None:
    query = AvailabilityQuery.model_validate(
        availability_payload(
            [[rule("Specimen"), rule("Specimen", value="4000000")]]
        )
    )

    assert query.count_units == []


def test_count_units_rejects_an_excluded_rule() -> None:
    payload = availability_payload(
        [[rule("Specimen", oper="!=")]], count_units=["Specimen"]
    )

    with pytest.raises(ValidationError, match="inclusion"):
        AvailabilityQuery.model_validate(payload)


@pytest.mark.parametrize(
    "fixture, count_units, min_occurrences",
    [
        ("specimen_count_alongside_persons.json", [Varcat.SPECIMEN], None),
        ("specimen_min_occurrences.json", [], 10),
        ("specimen_count_with_min_occurrences.json", [Varcat.SPECIMEN], 10),
        ("specimen_count_two_rules.json", [Varcat.SPECIMEN], None),
    ],
)
def test_specimen_example_queries_are_valid(
    fixture: str, count_units: list[Varcat], min_occurrences: int | None
) -> None:
    with open(f"tests/queries/availability/{fixture}") as file:
        query = AvailabilityQuery.model_validate(json.load(file))

    assert query.count_units == count_units
    assert query.cohort.groups[0].rules[0].min_occurrences == min_occurrences
