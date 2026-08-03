"""Streamlit UI — three states: unauthenticated, success, failure."""
from __future__ import annotations

import logging

import streamlit as st

import auth
import config
import graph


_log = logging.getLogger(__name__)


st.set_page_config(page_title="Entra Profile", page_icon="🔐", layout="centered")

# ── Read redirect params (populated by MSAL after sign-in) ────────────────────
params = st.query_params
auth_code: str | None = params.get("code")
auth_state: str | None = params.get("state")
auth_error: str | None = params.get("error")
auth_error_desc: str = params.get("error_description", "")

# ── Process incoming redirect ─────────────────────────────────────────────────
_GENERIC_AUTH_ERROR = "Authentication failed. Please try again or contact your administrator."
_AUTH_CACHE_KEY = "auth_cache_key"

if auth_error:
    _log.warning("Auth redirect error received during sign-in flow")
    st.session_state["sign_in_error"] = _GENERIC_AUTH_ERROR
    st.query_params.clear()
elif auth_code and auth_state:
    result, cache_key = auth.acquire_token(code=auth_code, state=auth_state)
    st.query_params.clear()
    if result is None:
        st.session_state.pop(_AUTH_CACHE_KEY, None)
        st.session_state["sign_in_error"] = (
            "Sign-in session expired or invalid. Please try signing in again."
        )
    elif "error" in result:
        st.session_state.pop(_AUTH_CACHE_KEY, None)
        _log.warning("MSAL token error: %s — %s", result.get("error", "unknown_error"))
        st.session_state["sign_in_error"] = _GENERIC_AUTH_ERROR
    else:
        st.session_state[_AUTH_CACHE_KEY] = cache_key

# ── Route to the correct page ─────────────────────────────────────────────────
claims = auth.get_user_claims(st.session_state.get(_AUTH_CACHE_KEY))

if st.session_state.get("sign_in_error"):
    # ── Failure ───────────────────────────────────────────────────────────────
    st.title("Sign-in failed")
    st.error(st.session_state["sign_in_error"])
    if st.button("Try again"):
        del st.session_state["sign_in_error"]
        st.rerun()

elif not claims:
    # ── Unauthenticated ───────────────────────────────────────────────────────
    st.title("Welcome")
    st.write("Sign in with your company Microsoft account to view your Entra profile.")
    sign_in_url, cache_key = auth.get_authorization_url()
    st.session_state[_AUTH_CACHE_KEY] = cache_key
    st.link_button("Sign in with Microsoft", sign_in_url)

else:
    # ── Authenticated — check group membership, then render profile ───────────
    token = auth.get_graph_token(st.session_state.get(_AUTH_CACHE_KEY))
    if not token:
        st.title("Success")
        st.warning("Signed in, but could not retrieve a Graph token. Try signing in again.")
    else:
        member_ids, member_errors = graph.get_member_group_ids(token)
        if config.AZURE_ENTRA_GROUP_ID not in member_ids:
            # ── Access Denied ─────────────────────────────────────────────────
            st.title("Access Denied")
            st.error(
                "Your account is not a member of the group authorized to use this "
                "application. Contact your administrator if you believe this is an error."
            )
            if member_errors:
                st.caption("Group membership could not be fully verified.")
        else:
            # ── Success — fetch and render profile ─────────────────────────────
            st.title("Success")
            profile = graph.get_profile(token)
            me = profile["me"]

            # Header: photo + name / title / dept
            col_photo, col_name = st.columns([1, 3])
            with col_photo:
                if profile["photo"]:
                    st.image(profile["photo"], width=100)
            with col_name:
                display_name = me.get("displayName") or claims.get("name", "")
                st.subheader(display_name)
                if me.get("jobTitle"):
                    st.write(me["jobTitle"])
                if me.get("department"):
                    st.caption(me["department"])

            st.divider()

            # Key fields
            phone = me.get("mobilePhone") or next(iter(me.get("businessPhones") or []), None)
            key_fields = {
                "Email": me.get("mail") or me.get("userPrincipalName"),
                "Phone": phone,
                "Office": me.get("officeLocation"),
                "Company": me.get("companyName"),
                "Employee ID": me.get("employeeId"),
                "Preferred language": me.get("preferredLanguage"),
            }
            for label, value in key_fields.items():
                if value:
                    st.write(f"**{label}:** {value}")

            # Expandable details: manager, groups, address, account info, on-prem, metadata
            with st.expander("More details"):
                if profile["manager"]:
                    mgr = profile["manager"]
                    mgr_line = mgr.get("displayName", "")
                    if mgr.get("mail"):
                        mgr_line += f" — {mgr['mail']}"
                    st.write(f"**Manager:** {mgr_line}")

                if profile["groups"]:
                    st.write("**Groups:**")
                    for g in profile["groups"]:
                        type_label = g["type"].rsplit(".", 1)[-1] if g["type"] else ""
                        suffix = f" ({type_label})" if type_label else ""
                        display = g["displayName"] or g["id"]
                        st.write(f"- {display}{suffix}")

                addr_fields = {
                    "Street": me.get("streetAddress"),
                    "City": me.get("city"),
                    "State/Province": me.get("state"),
                    "Postal code": me.get("postalCode"),
                    "Country": me.get("country"),
                }
                if any(addr_fields.values()):
                    st.write("**Address:**")
                    for label, val in addr_fields.items():
                        if val:
                            st.write(f"- {label}: {val}")

                extra_str_fields = {
                    "User type": me.get("userType"),
                    "Fax": me.get("faxNumber"),
                    "IM addresses": ", ".join(me["imAddresses"]) if me.get("imAddresses") else None,
                }
                for label, val in extra_str_fields.items():
                    if val:
                        st.write(f"**{label}:** {val}")
                if me.get("accountEnabled") is not None:
                    st.write(f"**Account enabled:** {'Yes' if me['accountEnabled'] else 'No'}")

                on_prem_fields = {
                    "On-prem SAM account": me.get("onPremisesSamAccountName"),
                    "On-prem UPN": me.get("onPremisesUserPrincipalName"),
                    "Last on-prem sync": me.get("onPremisesLastSyncDateTime"),
                }
                for label, val in on_prem_fields.items():
                    if val:
                        st.write(f"**{label}:** {val}")
                if me.get("createdDateTime"):
                    st.write(f"**Account created:** {me['createdDateTime']}")

            # Surfaced errors (partial data)
            if profile["errors"]:
                with st.expander("Some profile data could not be loaded"):
                    for err in profile["errors"]:
                        st.caption(err)

    if st.button("Sign out"):
        auth.sign_out(st.session_state.get(_AUTH_CACHE_KEY))
        for key in list(st.session_state.keys()):
            del st.session_state[key]
        st.rerun()
