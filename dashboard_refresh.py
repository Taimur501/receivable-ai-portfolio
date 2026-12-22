"""Explicit dashboard action for refreshing the local receivables snapshot."""

from threading import Lock

import streamlit as st

from scripts import sqlite_etl

REFRESH_BUTTON_KEY = "dashboard-refresh-data"
_PENDING_KEY = "dashboard-refresh-requested"
_RESULT_KEY = "dashboard-refresh-result"
_IMPORT_LOCK = Lock()
AUTHORIZATION_FAILURES = (
    "Google consent needed.",
    "Google sign-in failed.",
    "Google client changed.",
    "Google authorization expired.",
    "Google sign-in expired.",
    "Unexpected Google permissions.",
)


def _request_refresh():
    st.session_state[_PENDING_KEY] = True


def _refresh():
    if not _IMPORT_LOCK.acquire(blocking=False):
        return "busy"
    try:
        # The existing ETL returns only after verification, logging and commit.
        sqlite_etl.run("live")
    except sqlite_etl.ImportFailure as exc:
        if str(exc).startswith(
            tuple(
                f"Failed at extraction. {message}" for message in AUTHORIZATION_FAILURES
            )
        ):
            return "authorization"
        return "failed"
    except Exception:
        # Dependency and database errors can include private configuration or data.
        return "failed"
    finally:
        _IMPORT_LOCK.release()
    return "committed"


def show_refresh_control():
    slot = st.empty()
    if st.session_state.pop(_PENDING_KEY, False):
        slot.button(
            "Refresh data",
            key=f"{REFRESH_BUTTON_KEY}-busy",
            disabled=True,
            type="primary",
            width="stretch",
        )
        with st.spinner("Refreshing the local copy from Google Sheets…"):
            st.session_state[_RESULT_KEY] = _refresh()

    slot.button(
        "Refresh data",
        key=REFRESH_BUTTON_KEY,
        on_click=_request_refresh,
        help="Reads Google Sheets into the local copy only when clicked.",
        type="primary",
        width="stretch",
    )
    result = refresh_result()
    if result == "authorization":
        st.error(
            "Google Sheets authorization is required. The previous import remains available if one exists."
        )
        st.code(".venv/bin/python -m scripts.check_sheets --authorize", language="bash")
    elif result == "failed":
        st.error(
            "Data refresh failed. The dashboard will read the last successful local import if available."
        )
    elif result == "busy":
        st.info("A data refresh is already in progress.")


def refresh_result():
    return st.session_state.get(_RESULT_KEY)


def dismiss_refresh_success():
    if refresh_result() == "committed":
        st.session_state.pop(_RESULT_KEY)
