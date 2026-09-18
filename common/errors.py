"""
Shared service error types.

Services raise these when a backing data source fails. The router maps them to
an HTTP status and a JSON body, so a database failure reaches the client as a
graceful error instead of a mangled response.
"""


class ServiceError(Exception):
    """Base class for errors that map to an HTTP response.

    `message` is safe to send to the client. The original exception stays in
    CloudWatch through `logger.exception`, so no internal detail leaks.
    """

    status_code = 500
    default_message = "Internal server error"

    def __init__(self, message: str = None):
        self.message = message or self.default_message
        super().__init__(self.message)


class ServiceUnavailableError(ServiceError):
    """A backing data source is unreachable or failed."""

    status_code = 503
    default_message = "Service temporarily unavailable"
