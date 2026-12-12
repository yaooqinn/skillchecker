"""The JSON Schema formats that host schemas and `schema` rules use beyond the standard ones,
and the validator class that checks them."""
import math
import unicodedata
from collections.abc import Iterator
from fractions import Fraction
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from jsonschema._utils import find_additional_properties
from jsonschema.protocols import Validator
from jsonschema.validators import extend

FORMATS = FormatChecker()


def strip_nfkc(value: object) -> object:
    """A string stripped, then NFKC-normalized, as the Agent Skills reference validator reads a
    name before its checks; any other value as is.
    https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/skills-ref/src/skills_ref/validator.py#L37"""
    return unicodedata.normalize("NFKC", value.strip()) if isinstance(value, str) else value


@FORMATS.checks("agentskills-name")
def _agentskills_name(value: object) -> bool:
    """A name the Agent Skills reference validator accepts: after NFKC normalization, lowercase
    letters and digits of any script and single inner hyphens.
    https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/skills-ref/src/skills_ref/validator.py#L25-L58"""
    if not isinstance(value, str):
        return True  # a type rule reports it
    name = strip_nfkc(value)
    return (bool(name) and name == name.lower() and not name.startswith("-")
            and not name.endswith("-") and "--" not in name
            and all(c.isalnum() or c == "-" for c in name))


@FORMATS.checks("finite")
def _finite(value: object) -> bool:
    """Not NaN or an infinity, which YAML 1.1 reads from .nan and .inf; a parser that keeps
    scalars as text, as VS Code's does, finds no number there."""
    return not isinstance(value, float) or float("-inf") < value < float("inf")


@FORMATS.checks("integer-literal")
def _integer_literal(value: object) -> bool:
    """Not a float: JSON Schema's integer type also takes 2.0, which an integer pattern on the
    scalar's text, as in VS Code, rejects."""
    return not isinstance(value, float)


_JSONSCHEMA_MULTIPLE_OF = Draft202012Validator.VALIDATORS["multipleOf"]
_JSONSCHEMA_ADDITIONAL_PROPERTIES = Draft202012Validator.VALIDATORS["additionalProperties"]


def _multiple_of(validator: Validator, multiple: float, instance: Any,
                 schema: dict) -> Iterator[ValidationError]:
    """jsonschema's multipleOf, which divides in floats. .inf and .nan are a multiple of no
    number, as jsonschema finds under an int multipleOf; under a float one it raises on them. An
    int past the float range, such as YAML's 0x followed by 300 f's, makes it raise
    OverflowError; then the answer is exact, as in jsonschema's own fallback for a quotient past
    the float range. check_schema in config keeps `multiple` finite."""
    if isinstance(instance, float) and not math.isfinite(instance):
        yield ValidationError(f"{instance!r} is not a multiple of {multiple}")
        return
    try:
        yield from list(_JSONSCHEMA_MULTIPLE_OF(validator, multiple, instance, schema))
    except OverflowError:
        if (Fraction(instance) / Fraction(multiple)).denominator != 1:
            yield ValidationError(f"{instance!r} is not a multiple of {multiple}")


def _additional_properties(validator: Any, additional: Any, instance: Any,
                           schema: dict) -> Iterator[ValidationError]:
    """jsonschema's additionalProperties, with a subschema checked on the other keys in the
    mapping's order. jsonschema checks them in a set's order, which follows the hash of each key
    and so of text a finding may hide; that order numbers findings that show alike (see
    model.number). An error under a null key has that key in its path, which jsonschema's
    descend leaves out, as it reads a path of None as no path (#283)."""
    if validator.is_type(instance, "object") and validator.is_type(additional, "object"):
        for extra in find_additional_properties(instance, schema):
            for error in validator.descend(instance[extra], additional, path=extra):
                if extra is None:
                    error.path.appendleft(None)
                yield error
    else:
        yield from _JSONSCHEMA_ADDITIONAL_PROPERTIES(validator, additional, instance, schema)


SchemaValidator = extend(Draft202012Validator, {"multipleOf": _multiple_of,
                                                "additionalProperties": _additional_properties})
