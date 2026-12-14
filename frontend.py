"""Streamlit client for the document creation HTTP API."""

import hashlib
import html
import os

import httpx
import streamlit as st

API_URL = os.environ.get("BACKEND_URL", "http://localhost:8080").rstrip("/")
SIZES = {"short": "300–500", "medium": "800–1,200", "long": "1,500–2,000"}


def api(method, path, data=None, authenticated=True):
    headers = {"X-Session": st.session_state.session} if authenticated else {}
    if backend_key := os.environ.get("BACKEND_API_KEY"):
        headers["X-Api-Key"] = backend_key
    try:
        response = httpx.request(
            method, API_URL + path, json=data, headers=headers, timeout=180
        )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail", "Request failed")
        except ValueError:
            detail = "Request failed"
        raise RuntimeError(str(detail)) from exc
    except httpx.RequestError as exc:
        raise RuntimeError(
            "Cannot reach the backend. Check that it is running."
        ) from exc


st.set_page_config(
    page_title="Confluence Document Creator", page_icon="📝", layout="wide"
)

try:
    if "code" in st.query_params and "state" in st.query_params:
        result = api(
            "POST",
            "/auth/callback",
            {"code": st.query_params["code"], "state": st.query_params["state"]},
            False,
        )
        st.session_state.session = result["session"]
        st.session_state.pop("auth_url", None)
        st.query_params.clear()
        st.success("Atlassian account connected.")
    elif "error" in st.query_params:
        st.error("Atlassian authorization was not completed.")
        st.query_params.clear()
    if "session" not in st.session_state:
        st.session_state.session = api("POST", "/sessions", authenticated=False)[
            "session"
        ]
    settings = api("GET", "/settings", authenticated=False)
    status = api("GET", "/auth/status")
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()

with st.sidebar:
    st.title("Doc Creator")
    st.subheader("Atlassian")
    if status["is_authenticated"]:
        st.success("Connected")
        st.caption(status.get("user_email") or "")
        if st.button("Disconnect Atlassian"):
            api("POST", "/auth/logout")
            st.session_state.pop("pending_page", None)
            st.session_state.pop("pending_jira", None)
            st.rerun()
    else:
        st.caption("Disconnected")
        if not st.session_state.get("auth_url") and st.button("Connect with Atlassian"):
            try:
                with st.spinner("Preparing Atlassian sign-in…"):
                    st.session_state.auth_url = api("POST", "/auth/start")["auth_url"]
            except RuntimeError as exc:
                st.error(str(exc))
        if st.session_state.get("auth_url"):
            auth_url = html.escape(st.session_state.auth_url, quote=True)
            st.markdown(
                f'<a href="{auth_url}" target="_self">Continue to Atlassian sign-in</a>',
                unsafe_allow_html=True,
            )
            st.caption("Sign in and approve access; you will return to this page.")
            if st.button("Cancel sign-in"):
                st.session_state.pop("auth_url", None)
                st.rerun()
    with st.expander("System details"):
        st.write(f"Model: {settings['model']}")


def review(key):
    pending = st.session_state.get(key)
    if not pending:
        return None
    try:
        saved = api("GET", f"/writes/{pending['id']}")
    except RuntimeError as exc:
        st.warning(str(exc))
        return None
    if saved["status"] == "succeeded":
        st.session_state.pop(key, None)
        return saved["result"]
    if saved["status"] != "prepared":
        if saved["status"] in {"rejected", "expired"}:
            st.session_state.pop(key, None)
            st.info(f"Action {saved['status']}. Prepare a new action if needed.")
        else:
            st.warning(
                "This action is already submitted or its result is unconfirmed. Check Atlassian before creating another."
            )
            st.button("Check action status", key=key + "_refresh")
        return None
    action = saved["action"]
    args = action["args"]
    st.subheader(
        "Review Confluence page" if key == "pending_page" else "Review Jira issue"
    )
    if key == "pending_page":
        st.text(args["title"])
        st.caption(f"Site · {args['cloudId']}")
        with st.expander("Preview what will be published"):
            st.markdown(args["body"]["value"])
    else:
        st.text(args["summary"])
        st.caption(
            f"{args['projectKey']} · {args['issueType']} · {args['priority']} · {args['cloudId']}"
        )
        if args.get("labels"):
            st.text("Labels · " + ", ".join(args["labels"]))
        with st.expander("Preview issue description"):
            st.markdown(args.get("description", ""))
    approve, reject = st.columns(2)
    approved = approve.button("Approve and send", key=key + "_approve", type="primary")
    rejected = reject.button("Reject", key=key + "_reject")
    if approved or rejected:
        try:
            result = api(
                "POST", f"/writes/{pending['id']}/decision", {"approved": approved}
            )["result"]
            st.session_state.pop(key, None)
            if rejected:
                st.info("Action rejected.")
            return result
        except RuntimeError:
            st.error("Could not confirm the action. Check Atlassian before retrying.")
    return None


st.header("Confluence Document Creator")
if next_section := st.session_state.pop("next_section", None):
    st.session_state.section = next_section
sections = ["Document Specification"]
if st.session_state.get("preview"):
    sections.append("Review & Preview")
sections.append("Create Jira Task")
section = st.radio(
    "Section",
    sections,
    horizontal=True,
    key="section",
    label_visibility="collapsed",
)
if section == "Document Specification":
    with st.form("document"):
        topic = st.text_input("Document Topic / Title *")
        source = st.text_area("Source Content / Reference Notes *", height=220)
        size = st.selectbox(
            "Target Document Size",
            list(SIZES),
            index=1,
            format_func=lambda value: f"{value.capitalize()} ({SIZES[value]} words)",
        )
        st.caption(f"Confluence destination: {settings['space']}")
        submitted = st.form_submit_button("Generate & Preview Document", type="primary")
    if submitted:
        try:
            with st.spinner("Generating draft…"):
                result = api(
                    "POST",
                    "/documents/preview",
                    {"topic": topic, "source_content": source, "size": size},
                )
            if result.get("success"):
                st.session_state.preview = result
                st.session_state.pop("pending_page", None)
                st.session_state.pop("published", None)
                st.session_state.next_section = "Review & Preview"
                st.session_state.draft_notice = "Draft ready for review."
                st.rerun()
            else:
                for error in result.get("errors", []):
                    st.error(error)
        except RuntimeError as exc:
            st.error(str(exc))

if section == "Review & Preview":
    preview = st.session_state.get("preview")
    if not preview:
        st.info("Generate a draft in Document Specification to preview it here.")
    else:
        if notice := st.session_state.pop("draft_notice", None):
            st.toast(notice, icon="✅")
            st.success(notice)
        st.markdown(preview["document_markdown"])
        quality = preview["quality_report"]
        with st.expander("Quality & sources"):
            st.caption(
                f"{quality['word_count']} words · Target {quality['target_range']} · {quality['citation_count']} citations"
            )
            for warning in quality["warnings"]:
                st.warning(warning)
            for passage in preview["retrieved_passages"]:
                st.caption(f"Source {passage['id']}")
                st.text(passage["content"])
        content = preview["document_markdown"]
        filename = preview["topic"].lower().replace(" ", "_")[:40]
        with st.popover("Download"):
            st.download_button("Download .md", content, file_name=filename + ".md")
            st.download_button("Download .txt", content, file_name=filename + ".txt")
            checksum = hashlib.md5(content.encode("utf-8")).hexdigest()
            st.download_button(
                "Download .md5",
                f"{checksum}  {filename}.md\n",
                file_name=filename + ".md5",
            )
        redo = st.button("Regenerate from scratch")
        with st.form("revise"):
            feedback = st.text_area("Suggest changes", max_chars=2000)
            revise = st.form_submit_button("Apply changes")
        if redo or revise:
            if revise and not feedback.strip():
                st.warning("Describe the changes you want to make.")
            else:
                try:
                    with st.spinner(
                        (
                            "Rewriting your draft…"
                            if revise
                            else "Generating a fresh draft…"
                        ),
                        show_time=True,
                    ):
                        st.session_state.preview = api(
                            "POST",
                            "/documents/revise",
                            {
                                "preview": preview,
                                "feedback": feedback if revise else "",
                            },
                        )
                    st.session_state.pop("pending_page", None)
                    st.session_state.pop("published", None)
                    st.session_state.draft_notice = (
                        "Your draft has been rewritten with your suggestions."
                        if revise
                        else "Your fresh draft is ready."
                    )
                    st.rerun()
                except RuntimeError as exc:
                    st.error(str(exc))
        if st.button("Review Confluence action", type="primary"):
            try:
                with st.spinner("Preparing review…"):
                    st.session_state.pending_page = api(
                        "POST", "/writes/page", {"preview": preview}
                    )
            except RuntimeError as exc:
                st.error(str(exc))
        if st.button("Discard Preview"):
            st.session_state.pop("preview", None)
            st.session_state.pop("pending_page", None)
            st.session_state.next_section = "Document Specification"
            st.rerun()
        page = review("pending_page")
        if page:
            st.session_state.published = page
    if st.session_state.get("published"):
        page = st.session_state.published
        st.success(f"Published page {page['id']}.")
        if page.get("url"):
            st.link_button("Open in Confluence", page["url"])

if section == "Create Jira Task":
    with st.form("jira"):
        project = st.text_input("Jira Project Key *")
        summary = st.text_input("Task Summary / Title *")
        description = st.text_area("Task Description", height=180)
        issue_type = st.selectbox(
            "Issue Type", ["Task", "Story", "Bug", "Epic", "Subtask"]
        )
        priority = st.selectbox(
            "Priority", ["Medium", "High", "Highest", "Low", "Lowest"]
        )
        labels = st.text_input("Labels (comma-separated)")
        submit_jira = st.form_submit_button("Review Jira action", type="primary")
    if submit_jira:
        try:
            with st.spinner("Preparing review…"):
                st.session_state.pending_jira = api(
                    "POST",
                    "/writes/jira",
                    {
                        "project_key": project,
                        "summary": summary,
                        "description": description,
                        "issue_type": issue_type,
                        "priority": priority,
                        "labels": [
                            item.strip() for item in labels.split(",") if item.strip()
                        ],
                    },
                )
        except RuntimeError as exc:
            st.error(str(exc))
    issue = review("pending_jira")
    if issue:
        st.session_state.issue = issue
    if st.session_state.get("issue"):
        issue = st.session_state.issue
        st.success(f"Jira issue {issue['key']} created.")
        if issue.get("url"):
            st.link_button("Open in Jira", issue["url"])
