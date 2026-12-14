"""Extract and report on Epicor Kinetic-style ERP data with Python, SQL and DuckDB."""

from .client import (EpicorAuthError, EpicorClient, EpicorConfig, EpicorError, EpicorHTTPError,
                     EpicorRetryError, all_of, odata_literal, where)

__all__ = ["EpicorAuthError", "EpicorClient", "EpicorConfig", "EpicorError", "EpicorHTTPError",
           "EpicorRetryError", "all_of", "odata_literal", "where"]
__version__ = "0.1.0"
