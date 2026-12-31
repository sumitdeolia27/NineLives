"""One small interface to a cloud. The laptop and AWS each implement it."""

from ninelives.clouds.base import (
    Cloud,
    CloudError,
    CloudUnreachable,
    Notice,
    Pool,
    Server,
    SpotUnavailable,
)

__all__ = ["Cloud", "CloudError", "CloudUnreachable", "Notice", "Pool", "Server", "SpotUnavailable"]
