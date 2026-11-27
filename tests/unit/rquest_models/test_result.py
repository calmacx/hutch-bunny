import pytest

from hutch_bunny.core.rquest_models.result import RquestResult

pytestmark = pytest.mark.unit


def result(count: int | dict[str, int]) -> RquestResult:
    return RquestResult(
        status="ok", count=count, collection_id="collection_id", uuid="unique_id"
    )


def test_an_integer_count_is_serialised_unchanged() -> None:
    assert result(40).to_dict()["queryResult"]["count"] == 40  # type: ignore[index]


def test_a_count_per_unit_is_serialised_as_an_object() -> None:
    counts = {"person": 40, "specimen": 150}

    assert result(counts).to_dict()["queryResult"]["count"] == counts  # type: ignore[index]


def test_count_defaults_to_zero() -> None:
    assert RquestResult(status="error", collection_id="c", uuid="u").count == 0
