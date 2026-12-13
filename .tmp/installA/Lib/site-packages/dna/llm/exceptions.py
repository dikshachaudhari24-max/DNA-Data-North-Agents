"""Model service failures, kept distinct from application test failures."""

from dna.core.exceptions import DNAError


class ModelError(DNAError):
    pass


class ModelUnavailableError(ModelError):
    pass


class ModelSecurityError(ModelError):
    pass


class ModelResponseError(ModelError):
    pass


class ModelLimitError(ModelError):
    pass
