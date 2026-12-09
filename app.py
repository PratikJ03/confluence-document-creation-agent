"""
app.py — Streamlit UI for the Confluence Document Creation Agent.

Workflow:
1. User provides Topic, Source content notes, Size (short/medium/long), Confluence space, and parent page.
2. User clicks "Generate & Preview Document".
3. System prepares source passages, generates a draft, and checks length and citations.
4. User inspects preview, word count, and citation metrics.
5. User confirms creation.
6. System publishes page to Confluence via Atlassian MCP.
7. Confluence URL is returned and displayed as a clickable link.
"""

from __future__ import annotations

import asyncio
import logging
import streamlit as st

import config
from auth_atlassian import AtlassianAuthManager
from document_generator import ConfluenceDocumentOrchestrator
from langchain_atlassian import prepare_atlassian_write
from langchain_llm import get_chat_model
from validators import DOCUMENT_SIZES, validate_jira_input

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def prepare_write(key, auth, tool_name, arguments):
    st.session_state.pop(key, None)
    st.session_state[key] = asyncio.run(prepare_atlassian_write(
        model=get_chat_model(), auth=auth, tool_name=tool_name, arguments=arguments,
    ))


def review_write(key, *, space=None):
    pending = st.session_state.get(key)
    if pending is None:
        return None

    action = pending.action
    args = action["args"]
    if action["name"] == "createConfluenceContent":
        st.subheader("Review Confluence page")
        st.text(args["title"])
        st.caption(f"Space · {space}  |  Site · {args['cloudId']}")
        if parent := args.get("parent", {}).get("parentContentId"):
            st.caption(f"Parent page ID · {parent}")
        with st.expander("Preview what will be published"):
            st.markdown(args["body"]["value"])
    else:
        st.subheader("Review Jira issue")
        st.text(args["summary"])
        st.caption(f"{args['projectKey']} · {args['issueType']} · {args['priority']}")
        st.caption(f"Site · {args['cloudId']}")
        if labels := args.get("labels"):
            st.text("Labels · " + ", ".join(labels))
        if description := args.get("description"):
            with st.expander("Preview issue description"):
                st.markdown(description)
    approve, reject, _ = st.columns([2, 1, 5])
    approved = approve.button("Approve and send", key=f"{key}_approve", type="primary")
    rejected = reject.button("Reject", key=f"{key}_reject")
    if not (approved or rejected):
        return None

    st.session_state.pop(key, None)
    with st.spinner("Sending approved action…" if approved else "Discarding action…"):
        result = asyncio.run(pending.decide(approved=approved))
    if rejected:
        st.info("Action rejected.")
        return None
    return action["args"], result


st.set_page_config(
    page_title="Confluence Document Creation Agent",
    page_icon="📝",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom CSS for styling
st.markdown(
    """
    <style>
    .reportview-container { background-color: #f7f9fc; }
    .stButton>button { font-weight: bold; border-radius: 6px; }
    .badge-success { background:#e3fcef; color:#006644; padding:4px 8px; border-radius:4px; font-weight:600; }
    .badge-warning { background:#fffae6; color:#974f0c; padding:4px 8px; border-radius:4px; font-weight:600; }
    .source-box { 
        background: #1e2638; 
        color: #e0e6ed; 
        border-left: 4px solid #4c9aff; 
        padding: 12px 16px; 
        border-radius: 6px; 
        margin-bottom: 12px; 
        font-size: 0.95rem; 
        line-height: 1.5;
    }
    .source-box b {
        color: #579dff;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def init_session_state() -> None:
    """Initialize persistent Streamlit session state."""
    if "orchestrator" not in st.session_state:
        st.session_state.orchestrator = ConfluenceDocumentOrchestrator()
    if "preview_data" not in st.session_state:
        st.session_state.preview_data = None
    if "published_result" not in st.session_state:
        st.session_state.published_result = None
    if "oauth_session_data" not in st.session_state:
        st.session_state.oauth_session_data = None
    if "jira_created_result" not in st.session_state:
        st.session_state.jira_created_result = None
    if "active_tab" not in st.session_state:
        st.session_state.active_tab = 0


init_session_state()
orch: ConfluenceDocumentOrchestrator = st.session_state.orchestrator


# ── Automatic OAuth Callback Handler ──────────────────────────────────────────
# If Atlassian redirected back with ?code=...
query_params = st.query_params
if "error" in query_params:
    error_code = query_params.get("error", "unknown_error")
    error_description = query_params.get("error_description", "Atlassian did not complete authorization.")
    st.error(f"Atlassian OAuth failed ({error_code}): {error_description}")
    st.info("Check that ATLASSIAN_OAUTH_REDIRECT_URI exactly matches this deployed app URL and is allowed by the Atlassian OAuth client.")
    st.query_params.clear()
elif "code" in query_params:
    auth_code = query_params["code"]
    oauth_session_data = st.session_state.oauth_session_data
    if not oauth_session_data and query_params.get("state"):
        oauth_session_data = orch.auth.load_pending_oauth(query_params["state"])
    try:
        if not oauth_session_data:
            raise RuntimeError("The pending OAuth transaction expired or could not be restored.")
        import asyncio
        with st.spinner("Completing Atlassian OAuth authentication..."):
            asyncio.run(
                orch.auth.complete_browser_oauth_exchange(
                    auth_code,
                    oauth_session_data,
                )
            )
        st.session_state.oauth_session_data = None
        st.query_params.clear()
        st.success("✅ Atlassian account successfully connected!")
        st.rerun()
    except Exception as exc:
        logger.exception("Atlassian OAuth callback failed")
        st.error(f"OAuth exchange failed: {exc}")


# ── Sidebar: Configuration & MCP Auth ─────────────────────────────────────────

with st.sidebar:
    st.title("Doc Creator")
    st.subheader("Atlassian")
    auth_mgr = orch.auth
    auth_status = auth_mgr.get_public_status()

    if auth_mgr.is_authenticated:
        st.success("Connected")
        if auth_status.get("user_email"):
            st.caption(auth_status["user_email"])
        if st.button("🚪 Disconnect Atlassian", key="btn_logout", use_container_width=True):
            st.session_state.pop("pending_confluence", None)
            st.session_state.pop("pending_jira", None)
            auth_mgr.logout()
            st.rerun()
    else:
        st.caption("Disconnected")

        if st.button("🔑 Connect with Atlassian (1-Click)", type="primary", key="btn_browser_oauth", use_container_width=True):
            import asyncio
            try:
                with st.spinner("Preparing Atlassian authorization link..."):
                    oauth_data = asyncio.run(orch.auth.generate_browser_oauth_url())
                    st.session_state.oauth_session_data = oauth_data
                    orch.auth.save_pending_oauth(oauth_data)
            except Exception as exc:
                st.error(f"Failed to generate authorization URL: {exc}")

        if st.session_state.oauth_session_data:
            auth_url = st.session_state.oauth_session_data["auth_url"]
            st.markdown(
                f"""
                <div style="background:#091e42;padding:12px;border-radius:6px;margin:8px 0;text-align:center;">
                    <a href="{auth_url}" target="_self" style="color:#ffffff;background:#0052cc;padding:8px 16px;border-radius:4px;text-decoration:none;font-weight:bold;display:inline-block;">
                        👉 Click to Authorize on Atlassian ↗
                    </a>
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.caption("After approving in Atlassian, you will be redirected back here automatically.")

    with st.expander("System details"):
        st.write(f"Model: {config.LLM_PROVIDER.upper()} · {config.get_provider_model()}")


# ── Main Content Area ─────────────────────────────────────────────────────────

st.header("Confluence Document Creator")

tab1, tab2, tab3 = st.tabs(["Document Specification", "Review & Preview", "Create Jira Task"])

# ── TAB 1: Document Inputs ────────────────────────────────────────────────────
with tab1:
    with st.form("doc_input_form"):
        col1, col2 = st.columns([3, 2])

        with col1:
            topic_input = st.text_input(
                "Document Topic / Title *",
                placeholder="Enter the Confluence document title",
                help="The title of the document to be published in Confluence.",
            )

            source_input = st.text_area(
                "Source Content / Reference Notes *",
                placeholder="Paste source notes, requirements, meeting notes, or reference material here",
                height=220,
                help="Raw text, meeting notes, technical specifications, or compliance rules. Only facts in this source will be included.",
            )

        with col2:
            size_options = list(DOCUMENT_SIZES.keys())
            size_descriptions = [f"{k.capitalize()} ({DOCUMENT_SIZES[k].min_words}–{DOCUMENT_SIZES[k].max_words} words)" for k in size_options]
            selected_size_idx = st.selectbox(
                "Target Document Size *",
                range(len(size_options)),
                format_func=lambda i: size_descriptions[i],
                index=1,
            )
            selected_size = size_options[selected_size_idx]

            # Destination IDs are administrator configuration, not document
            # content. Keep them out of the user-facing form so users cannot
            # accidentally publish into the wrong Confluence location.
            space_input = config.CONFLUENCE_DEFAULT_SPACE
            parent_page_input = config.CONFLUENCE_PARENT_PAGE_ID or ""
            st.caption("📌 The Confluence destination is configured by the administrator.")

        submitted = st.form_submit_button("🚀 Generate & Preview Document", use_container_width=True)

        if submitted:
            if not topic_input.strip() or not source_input.strip():
                st.error("Please provide both a document title and source content.")
            else:
                with st.spinner("Processing..."):
                    try:
                        preview = orch.prepare_document_preview(
                            topic=topic_input,
                            source_content=source_input,
                            size=selected_size,
                            space=space_input,
                            parent_page_id=parent_page_input or None,
                        )
                    except Exception:
                        logger.exception("Draft generation failed")
                        st.error("Could not generate a draft. Please try again.")
                    else:
                        if not preview.get("success"):
                            st.error(f"❌ Error during {preview.get('stage')}:")
                            for err in preview.get("errors", []):
                                st.write(f"- {err}")
                        else:
                            st.session_state.preview_data = preview
                            st.session_state.pop("pending_confluence", None)
                            st.session_state.published_result = None
                            st.success("Draft ready. Open Review & Preview.")


# ── TAB 2: Review & Preview ───────────────────────────────────────────────────
with tab2:
    preview = st.session_state.preview_data
    if not preview:
        st.info("Generate a draft in Document Specification to preview it here.")
    else:
        st.subheader("Document preview")
        draft = st.container()

        redo = st.button(
            "Regenerate from scratch",
            help="Create a fresh draft from the original source passages.",
        )
        with st.expander("Suggest changes"):
            with st.form("revise_document_form"):
                feedback = st.text_area(
                    "What should change?",
                    placeholder="For example, shorten the summary or clarify the booking flow.",
                    max_chars=2000,
                )
                revise = st.form_submit_button("Apply changes")

        if revise and not feedback.strip():
            st.warning("Describe the changes you want to make.")
        elif redo or revise:
            with st.spinner("Revising draft…" if revise else "Generating a fresh draft…"):
                try:
                    updated_preview = orch.regenerate_document_preview(
                        preview, feedback=feedback if revise else ""
                    )
                except Exception:
                    logger.exception("Draft generation failed in preview")
                    st.error("Could not update the draft. Your current preview is still available.")
                else:
                    preview = updated_preview
                    st.session_state.preview_data = preview
                    st.session_state.pop("pending_confluence", None)
                    st.session_state.published_result = None
                    st.success("Draft revised." if revise else "Fresh draft generated.")

        draft.markdown(preview["document_markdown"])
        q = preview["quality_report"]
        details_label = "Quality & sources"
        if q["warnings"]:
            details_label += f" ({len(q['warnings'])} warnings)"
        with st.expander(details_label):
            st.caption(f"{q['word_count']} words · Target {q['target_range']} · {q['citation_count']} citations")
            for warning in q["warnings"]:
                st.warning(warning)
            for p in preview["retrieved_passages"]:
                st.caption(f"Source {p['id']}")
                st.text(p["content"])

        import hashlib
        doc_bytes = preview["document_markdown"].encode("utf-8")
        doc_md5_hash = hashlib.md5(doc_bytes).hexdigest()
        base_filename = preview["topic"].lower().replace(" ", "_")[:40]

        with st.popover("Download"):
            st.download_button(
                label="📥 Download .md",
                data=preview["document_markdown"],
                file_name=f"{base_filename}.md",
                mime="text/markdown",
                use_container_width=True,
            )
            st.download_button(
                label="📥 Download .txt",
                data=preview["document_markdown"],
                file_name=f"{base_filename}.txt",
                mime="text/plain",
                use_container_width=True,
            )
            # Checksum / MD5 verification file
            md5_content = f"{doc_md5_hash}  {base_filename}.md\n"
            st.download_button(
                label="📥 Download .md5",
                data=md5_content,
                file_name=f"{base_filename}.md5",
                mime="text/plain",
                use_container_width=True,
                help=f"MD5 checksum: {doc_md5_hash}",
            )

        st.divider()
        st.caption(f"Confluence destination: {preview['space']}")

        col_pub, col_cancel = st.columns([1, 4])
        with col_pub:
            publish_label = (
                "Review Confluence action" if config.AGENT_ENGINE == "langchain"
                else "✅ Confirm & Publish to Confluence"
            )
            if st.button(publish_label, type="primary", use_container_width=True):
                status = (
                    "Preparing Confluence review…" if config.AGENT_ENGINE == "langchain"
                    else "Publishing page to Confluence…"
                )
                with st.spinner(status):
                    try:
                        if config.AGENT_ENGINE == "langchain":
                            arguments = orch.mcp.page_arguments(
                                preview["topic"], preview["document_markdown"], preview.get("parent_page_id")
                            )
                            prepare_write("pending_confluence", orch.auth, "createConfluenceContent", arguments)
                            res = None
                        else:
                            res = orch.publish_confirmed_document(
                                topic=preview["topic"],
                                document_markdown=preview["document_markdown"],
                                space=preview["space"],
                                parent_page_id=preview.get("parent_page_id"),
                            )
                    except Exception as exc:
                        logger.exception("Confluence publish failed")
                        st.error(f"❌ Confluence publish failed: {exc}")
                    else:
                        if res:
                            st.session_state.published_result = res
        with col_cancel:
            if st.button("❌ Discard Preview", use_container_width=False):
                st.session_state.preview_data = None
                st.session_state.pop("pending_confluence", None)
                st.rerun()

        if config.AGENT_ENGINE == "langchain":
            try:
                reviewed = review_write("pending_confluence", space=preview["space"])
                if reviewed:
                    arguments, result = reviewed
                    page = orch.mcp.page_result(
                        result, arguments["title"], preview["space"], arguments["cloudId"]
                    )
                    st.session_state.published_result = {
                        "space": preview["space"], "page_id": page["id"], "page_url": page["url"],
                    }
            except Exception:
                logger.exception("Could not confirm Confluence result")
                st.error("Could not confirm the publish result. Check Confluence before retrying.")

    pub = st.session_state.published_result
    if pub:
        st.success(f"Published to {pub['space']}. Page ID {pub['page_id']}.")
        if pub.get("page_url"):
            st.link_button("Open in Confluence", pub["page_url"])


# ── TAB 3: Create Jira Task ───────────────────────────────────────────────────
with tab3:
    st.subheader("🎫 Create a Jira Task / Issue")
    st.markdown(
        "Directly create a new work item on your Jira board via **Atlassian MCP**. "
        "Every write operation displays a preview with full confirmation before being submitted."
    )

    with st.form("jira_issue_form"):
        col_j1, col_j2 = st.columns([3, 2])

        with col_j1:
            jira_summary = st.text_input(
                "Task Summary / Title *",
                placeholder="Enter a concise Jira task title",
                help="Brief title of the task to be created on the Jira board.",
            )
            jira_description = st.text_area(
                "Task Description (Markdown supported)",
                placeholder="Describe the task, acceptance criteria, or implementation notes",
                height=200,
                help="Detailed specifications, acceptance criteria, or implementation notes.",
            )

        with col_j2:
            jira_project = st.text_input(
                "Jira Project Key *",
                placeholder="Enter the Jira project key (e.g. KAN)",
                help="The key of the Jira project (e.g. KAN, DEV, PROJ).",
            )
            jira_issue_type = st.selectbox(
                "Issue Type *",
                ["Task", "Story", "Bug", "Epic", "Subtask"],
                index=0,
            )
            jira_priority = st.selectbox(
                "Priority",
                ["Medium", "High", "Highest", "Low", "Lowest"],
                index=0,
            )
            jira_labels_str = st.text_input(
                "Labels (Optional, comma-separated)",
                placeholder="e.g. compliance, backend, urgent",
                help="e.g. compliance, backend, urgent",
            )

        jira_button = "Review Jira action" if config.AGENT_ENGINE == "langchain" else "🚀 Submit to Jira Board"
        submit_jira = st.form_submit_button(jira_button, type="primary", use_container_width=True)

        if submit_jira:
            st.session_state.pop("pending_jira", None)
            if not jira_summary.strip() or not jira_project.strip():
                st.error("Please provide both a task title and Jira project key.")
            else:
                labels_list = [l.strip() for l in jira_labels_str.split(",") if l.strip()]
                if config.AGENT_ENGINE == "langchain":
                    errors = validate_jira_input(jira_project, jira_summary, jira_issue_type, jira_description)
                    if errors:
                        for error in errors:
                            st.error(error)
                    else:
                        arguments = orch.mcp.jira_arguments(
                            jira_project, jira_summary, jira_description, jira_issue_type, jira_priority, labels_list
                        )
                        try:
                            with st.spinner("Preparing Jira review…"):
                                prepare_write("pending_jira", orch.auth, "createJiraIssue", arguments)
                        except Exception:
                            logger.exception("Could not prepare Jira action")
                            st.error("Could not prepare the Jira action. Check your Atlassian connection.")
                else:
                    jira_res = orch.create_jira_task(
                        project_key=jira_project,
                        summary=jira_summary,
                        description=jira_description,
                        issue_type=jira_issue_type,
                        priority=jira_priority,
                        labels=labels_list,
                    )

                    if not jira_res.get("success"):
                        st.error("❌ Failed to create Jira issue:")
                        for err in jira_res.get("errors", []):
                            st.write(f"- {err}")
                    else:
                        st.session_state.jira_created_result = jira_res["issue"]
                        st.success(f"🎉 Jira issue **{jira_res['issue']['key']}** successfully created!")

    if config.AGENT_ENGINE == "langchain":
        try:
            reviewed = review_write("pending_jira")
            if reviewed:
                arguments, result = reviewed
                issue = orch.mcp.jira_result(result, arguments)
                if issue["key"] == "created":
                    raise RuntimeError("Jira did not return a confirmed issue key.")
                st.session_state.jira_created_result = issue
        except Exception:
            logger.exception("Could not confirm Jira result")
            st.error("Could not confirm the Jira result. Check Jira before retrying.")

    # Display Jira Result Card if available
    jira_created = st.session_state.jira_created_result
    if jira_created:
        st.markdown(
            f"""
            <div style="background:#e3fcef;border:2px solid #006644;padding:16px;border-radius:8px;margin-top:16px;">
                <h3 style="color:#006644;margin:0 0 8px 0;">✅ Jira Issue Created: {jira_created['key']}</h3>
                <p><b>Summary:</b> {jira_created['summary']}<br>
                <b>Project:</b> <code>{jira_created['project_key']}</code> &nbsp;·&nbsp;
                <b>Type:</b> {jira_created['issue_type']} &nbsp;·&nbsp;
                <b>Priority:</b> {jira_created['priority']}</p>
                <a href="{jira_created['url']}" target="_blank" style="font-size:1.05rem;font-weight:bold;color:#0052cc;text-decoration:none;">
                    🔗 View Issue on Jira Board: {jira_created['key']} ↗
                </a>
            </div>
            """,
            unsafe_allow_html=True,
        )

