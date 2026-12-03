"""Sputnik Climbing API client."""

import re

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_URL = "https://sputnikclimbing.deporsite.net"
AJAX_URL = f"{BASE_URL}/ajax/TInnova_v2/Listado_OcupacionAforo/llamadaAjax/obtenerOcupacion"
TIMEOUT_SECONDS = 15
# Pages that render the CSRF token needed by the occupancy query, tried in order
BOOTSTRAP_PAGES = ("aforo-guindalera", "aforo-alcobendas", "aforo-legazpi")


def _new_session() -> requests.Session:
    """Build a session that retries transient connection failures.

    A fresh session per fetch avoids reusing pooled keep-alive connections that
    the server has silently closed during the idle time between polls, which
    surfaced as 'Connection reset by peer'.
    """
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=1,
        status_forcelist=(502, 503, 504),
        allowed_methods=None,  # the POST is a read-only query, safe to retry
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


class SputnikClimbingAPI:
    """Fetches current occupancy data from Sputnik climbing centers."""

    @staticmethod
    def _get_csrf_token(session: requests.Session) -> str | None:
        """Get a CSRF token (and session cookie) from any center's occupancy page.

        Any of these pages works for the all-centers occupancy query. One of them
        can start failing on its own (aforo-legazpi began returning 500 while still
        rendering a valid token), so the status code is ignored and the first page
        that contains a token is used.
        """
        last_error: Exception | None = None
        for page_path in BOOTSTRAP_PAGES:
            try:
                page = session.get(f"{BASE_URL}/{page_path}", timeout=TIMEOUT_SECONDS)
            except requests.RequestException as err:
                last_error = err
                continue
            csrf = re.search(r'csrf-token" content="([^"]+)"', page.text)
            if csrf:
                return csrf.group(1)
            last_error = requests.HTTPError(
                f"No CSRF token in {page_path} (HTTP {page.status_code})"
            )
        if last_error is not None:
            raise last_error
        return None

    def get_occupancy(self) -> dict | None:
        """Fetch occupancy data for all Sputnik climbing centers."""
        with _new_session() as session:
            token = self._get_csrf_token(session)
            if token is None:
                return None

            # Fetch occupancy data
            resp = session.post(
                AJAX_URL,
                headers={
                    "X-CSRF-TOKEN": token,
                    "X-Requested-With": "XMLHttpRequest",
                },
                timeout=TIMEOUT_SECONDS,
            )
            resp.raise_for_status()

        # Parse response into simple dict, skipping venues with no reported capacity
        return {
            item["Recinto"].replace(" Principal", "").lower(): {
                "current": item["Ocupacion"],
                "max": item["Aforo"],
                "percentage": round(item["Ocupacion"] / item["Aforo"] * 100, 1),
            }
            for item in resp.json()
            if item["Aforo"] > 0
        }
