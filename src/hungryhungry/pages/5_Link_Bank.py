"""Add an account, and manage/remove accounts already linked.

No institution name to type when adding - Plaid's own institution search
(inside the window that opens) handles that; the real institution name comes
back from Link's own metadata once you pick one. The only choice here is
bank vs. investment account, because Plaid's API requires a single
link_token to declare its product(s) upfront, and a checking-account bank
and a pure brokerage like Fidelity don't share one - see
plaid_link_server.py's module docstring for why.

When running under the native app shell (scripts/launch_app.py /
hungryhungry.native_app), clicking a button here just drops a small request
file that native_app.py's poll loop picks up and turns into a new native
window - see ipc.py. If Streamlit is somehow running standalone (not via the
native shell), the request file is still written but nothing will be
polling it; docs/architecture.md documents the native shell as the primary
way to run this app.

Two ways to remove an account, deliberately both offered (see
docs/decisions.md): the local "Remove" button revokes via Plaid's API when
it safely can and always hides it from this app immediately, but a lost/
already-invalid access token means it can't always fully revoke on Plaid's
side. The Plaid Portal link is the robust fallback that works regardless of
this app's local state, straight from Plaid's own consumer-facing tools.
"""

import streamlit as st

from hungryhungry import institutions, ipc

st.set_page_config(page_title="Link Bank - HungryHungry")
st.title("Add an Account")

st.write(
    "Opens a separate window to securely log into your bank or brokerage "
    "through Plaid. Works for any institution - search for it there."
)

col1, col2 = st.columns(2)
with col1:
    if st.button("Add a Bank Account", width="stretch"):
        ipc.request_open_link("bank")
        st.success("Opening a window for Plaid Link...")
with col2:
    if st.button("Add an Investment Account", width="stretch"):
        ipc.request_open_link("brokerage")
        st.success("Opening a window for Plaid Link...")

st.divider()
st.subheader("Manage Connections")

st.link_button("Open Plaid Portal", "https://my.plaid.com/")
st.caption(
    "Plaid's own consumer portal - log in with your phone number to see "
    "every connection you've ever made through any Plaid-powered app "
    "(not just this one) and fully revoke access, independent of this "
    "app's local state. The most reliable way to disconnect a bank."
)

st.write("")
st.write("**Linked in this app:**")
linked = institutions.list_linked_institutions()
if not linked:
    st.caption("Nothing linked yet.")
else:
    for inst in linked:
        confirm_key = f"confirm_unlink_{inst['id']}"
        c1, c2, c3 = st.columns([3, 3, 2])
        c1.write(inst["institution_name"])
        c2.caption(
            f"{inst['account_count']} account(s) - last synced: "
            f"{inst['last_synced_at'] or 'never'}"
        )
        if st.session_state.get(confirm_key):
            with c3:
                cc1, cc2 = st.columns(2)
                if cc1.button("Confirm", key=f"do_unlink_{inst['id']}", type="primary"):
                    name = institutions.unlink_institution(inst["id"])
                    st.session_state[confirm_key] = False
                    st.success(f"Removed {name} from this app. Past transactions are kept.")
                    st.rerun()
                if cc2.button("Cancel", key=f"cancel_unlink_{inst['id']}"):
                    st.session_state[confirm_key] = False
                    st.rerun()
        else:
            if c3.button("Remove", key=f"remove_{inst['id']}"):
                st.session_state[confirm_key] = True
                st.rerun()
    st.caption(
        "Removing here revokes via Plaid's API when possible and always "
        "hides it from this app immediately - use Plaid Portal above if "
        "you want to be certain access is fully revoked on Plaid's side."
    )

st.caption(
    "After adding an account, give it a moment then click **Sync Now** on "
    "the Overview page - no restart needed."
)
