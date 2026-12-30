import html
import hmac
import os
import streamlit as st


def _get_app_password() -> str:
    try:
        if "APP_PASSWORD" in st.secrets:
            return str(st.secrets["APP_PASSWORD"]).strip()
    except Exception:
        pass
    return os.getenv("APP_PASSWORD", "").strip()


def require_login() -> None:
    expected = _get_app_password()
    if not expected:
        st.error("APP_PASSWORD set nahi hai. .env ya Streamlit secrets mein add karo.")
        st.stop()

    if st.session_state.get("auth_ok"):
        return

    st.markdown("### AgencyFlow Login")
    with st.form("login_form"):
        entered = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Login")

    if submitted:
        if hmac.compare_digest(entered, expected):
            st.session_state["auth_ok"] = True
            st.rerun()
        st.error("Wrong password.")

    st.stop()

    def safe_html(value) -> str:
        return html.escape(str(value or ""))