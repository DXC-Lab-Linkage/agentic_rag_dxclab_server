"""Check CSRF Token"""

import logging
import secrets

from fastapi import HTTPException, Request

from ..utils.constants import (
    REST_API_401_ERROR,
    REST_API_403_ERROR,
    REST_API_500_ERROR,
)


def check_csrf(request: Request):
    """CSRF Token Check Function

    Compares the CSRF Token sent from the front end with the CSRF Token created when the screen was opened and stored in the session.
    Returns an error if they do not match.

    Args:
      request (Request): Http request.

    Raises:
      HTTPException: Returns 401 if the CSRF Token does not exist in the session, and 403 if the CSRF Token does not match.
      Returns 500 otherwise.
    """
    try:
        csrf_ses = request.session.get("csrf_token")
        if not isinstance(csrf_ses, str) or not csrf_ses:
            logging.error("[check_csrf] Session timed out.")
            request.session.clear()
            raise HTTPException(status_code=401, detail=REST_API_401_ERROR)
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            csrf_token = request.headers.get("X-CSRF-Token")
            # Compare in constant time so that the token cannot be guessed from the response time.
            if not csrf_token or not secrets.compare_digest(
                csrf_token.encode("utf-8"), csrf_ses.encode("utf-8")
            ):
                logging.error("[check_csrf] CSRF token invalid.")
                request.session.clear()
                raise HTTPException(status_code=403, detail=REST_API_403_ERROR)
    except HTTPException:
        # 401 and 403 are returned as they are.
        raise
    except Exception as err:
        # Return 500 for all other exceptions
        logging.error(f"[check_csrf] {err} Internal server error.")
        raise HTTPException(status_code=500, detail=REST_API_500_ERROR)
