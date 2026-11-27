from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from hutch_bunny.core.omop import Varcat
from hutch_bunny.core.rquest_models.cohort import Cohort
from hutch_bunny.core.rquest_models.rule import Rule

UNCOUNTABLE_VARCATS = {Varcat.PERSON, Varcat.LOCATION, Varcat.DEATH}


class AvailabilityQuery(BaseModel):
    """
    The top-level structure of an Availability Query request.

    Enables the user to query the availability of a cohort in a collection.
    """

    cohort: Cohort
    """
    Cohort of the query, which contains the query groups and their rules.
    """

    uuid: str
    """
    Unique identifier of the query.
    """

    owner: str
    """
    Owner of the query. Not the user itself, but the ID of the connection - default is `user1`.
    """

    collection: str
    """
    Collection of the query. This is the unqiue collection that the query is being run on.
    """

    protocol_version: str
    """
    Protocol version of the query, for example `v2`.
    """

    char_salt: str
    """
    Char salt of the query used for hashing.
    """

    count_units: list[Varcat] = Field(default_factory=list)

    model_config = ConfigDict(
        populate_by_name=True,
        arbitrary_types_allowed=True,
    )

    def counted_rules(self, count_unit: Varcat) -> list[Rule]:
        return [
            rule
            for group in self.cohort.groups
            for rule in group.rules
            if rule.varcat == count_unit and rule.operator == "="
        ]

    @model_validator(mode="after")
    def validate_record_counting(self) -> "AvailabilityQuery":
        if len(set(self.count_units)) != len(self.count_units):
            raise ValueError("count_units must not list a table more than once")

        for count_unit in self.count_units:
            if count_unit in UNCOUNTABLE_VARCATS:
                raise ValueError(f"{count_unit} records cannot be counted")

            if not self.counted_rules(count_unit):
                raise ValueError(
                    f"Counting {count_unit} records requires at least one "
                    f"{count_unit} inclusion rule"
                )

        return self

    @field_validator("cohort", mode="before")
    @classmethod
    def validate_cohort(cls, v: dict[str, str | float | bool]) -> Cohort:
        """Validate and convert the cohort dictionary to a Cohort object.
        This ensures proper nested validation of the entire query structure.

        Args:
            v (dict[str, str | float | bool]): The cohort dictionary to validate, containing groups and their rules

        Returns:
            Cohort: The validated Cohort object with all nested structures validated
        """
        if isinstance(v, dict):
            return Cohort.model_validate(v)
        return v
