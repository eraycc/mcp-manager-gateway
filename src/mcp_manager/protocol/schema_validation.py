"""Self-contained Schema evaluation never fetches a remote URI or local file."""
from referencing import Registry
from referencing.exceptions import Unresolvable

from ..core.errors import GatewayError

LOCAL_SCHEMA_REGISTRY = Registry()


class ToolInputValidationError(Exception):
    """Carry the exact root schema rejected by gateway argument validation."""

    def __init__(self, error, input_schema):
        super().__init__(error.message)
        self.error = error
        self.input_schema = input_schema


def validate_local(validator, arguments):
    try:
        validator.validate(arguments)
    except Unresolvable:
        raise GatewayError(
            "schema_reference_unavailable",
            "Schema reference cannot be resolved locally; supply a self-contained definition with local $defs",
        ) from None
