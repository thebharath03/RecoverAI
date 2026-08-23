"""Single source of truth for the regulatory constants.

Every other module imports these from here. None redefines them.

Sources:
  MAX_ATTEMPTS         - NPCI mandate-retry mandate: 1 original attempt + 3
                          retries, after which the mandate is cancelled.
  MIN_RETRY_GAP_HOURS  - RBI 2026 E-Mandate Framework: no same-day
                          re-presentation of a failed mandate.
  WINDOW_HOURS         - DERIVED, not chosen: MIN_RETRY_GAP_HOURS * (MAX_ATTEMPTS - 1).
                          The last permitted retry can land no later than
                          3 gaps of 24h after the original attempt.
"""

MAX_ATTEMPTS = 4
MIN_RETRY_GAP_HOURS = 24
WINDOW_HOURS = MIN_RETRY_GAP_HOURS * (MAX_ATTEMPTS - 1)

assert WINDOW_HOURS == 72, "WINDOW_HOURS must stay derived from the other two constants"
