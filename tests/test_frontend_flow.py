from unittest.mock import Mock
from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_generation_opens_review_and_revision_shows_confirmation(monkeypatch):
    preview = {
        "success": True,
        "topic": "Example",
        "document_markdown": "Original draft",
        "quality_report": {
            "word_count": 2,
            "target_range": "300–500",
            "citation_count": 0,
            "warnings": [],
        },
        "retrieved_passages": [],
    }

    def request(method, url, json=None, **kwargs):
        if url.endswith("/sessions"):
            result = {"session": "test-session"}
        elif url.endswith("/settings"):
            result = {"space": "TEST", "model": "test"}
        elif url.endswith("/auth/status"):
            result = {"is_authenticated": False}
        elif url.endswith("/documents/preview"):
            result = preview
        elif url.endswith("/documents/revise"):
            result = {**preview, "document_markdown": "Rewritten draft"}
        else:
            raise AssertionError(url)
        response = Mock()
        response.json.return_value = result
        return response

    monkeypatch.setattr("httpx.request", request)
    app = AppTest.from_file(
        Path(__file__).resolve().parent.parent / "frontend.py"
    ).run()
    assert "Review & Preview" not in app.radio[0].options
    app.text_input[0].set_value("Example")
    app.text_area[0].set_value("Source notes")
    next(
        button for button in app.button if button.label == "Generate & Preview Document"
    ).click().run()
    assert not app.exception
    assert app.radio[0].value == "Review & Preview"
    assert "Review & Preview" in app.radio[0].options
    assert any(item.value == "Original draft" for item in app.markdown)

    app.text_area[0].set_value("Make it clearer")
    next(
        button for button in app.button if button.label == "Apply changes"
    ).click().run()
    assert not app.exception
    assert any(item.value == "Rewritten draft" for item in app.markdown)
    assert any("rewritten with your suggestions" in item.value for item in app.success)
    next(
        button for button in app.button if button.label == "Discard Preview"
    ).click().run()
    assert not app.exception
    assert app.radio[0].value == "Document Specification"
    assert "Review & Preview" not in app.radio[0].options


def test_authorization_link_returns_to_same_tab_and_callback_connects(monkeypatch):
    connected = False

    def request(method, url, json=None, **kwargs):
        nonlocal connected
        if url.endswith("/sessions"):
            result = {"session": "test-session"}
        elif url.endswith("/settings"):
            result = {"space": "TEST", "model": "test"}
        elif url.endswith("/auth/status"):
            result = {"is_authenticated": connected}
        elif url.endswith("/auth/start"):
            result = {
                "auth_url": "https://example.com/authorize?state=test&other=value"
            }
        elif url.endswith("/auth/callback"):
            connected = True
            result = {"session": "test-session"}
        else:
            raise AssertionError(url)
        response = Mock()
        response.json.return_value = result
        return response

    monkeypatch.setattr("httpx.request", request)
    app = AppTest.from_file(
        Path(__file__).resolve().parent.parent / "frontend.py"
    ).run()
    next(
        button for button in app.button if button.label == "Connect with Atlassian"
    ).click().run()
    assert any(
        'target="_self"' in item.value and "&amp;" in item.value
        for item in app.markdown
    )
    app.query_params["code"] = "test-code"
    app.query_params["state"] = "test-state"
    app.run()
    assert not app.exception
    assert any(item.value == "Connected" for item in app.success)


def test_unknown_write_keeps_reference_and_hides_send_button(monkeypatch):
    calls = []
    action = {
        "id": "saved-action",
        "action": {"name": "createJiraIssue", "args": {"summary": "Reviewed"}},
    }

    def request(method, url, json=None, **kwargs):
        calls.append((method, url))
        if url.endswith("/settings"):
            result = {"space": "TEST", "model": "test"}
        elif url.endswith("/auth/status"):
            result = {"is_authenticated": True, "user_email": "user"}
        elif url.endswith("/writes/saved-action"):
            result = {**action, "status": "unknown", "result": None}
        else:
            raise AssertionError(url)
        response = Mock()
        response.json.return_value = result
        return response

    monkeypatch.setattr("httpx.request", request)
    app = AppTest.from_file(Path(__file__).resolve().parent.parent / "frontend.py")
    app.session_state["session"] = "test-session"
    app.session_state["pending_jira"] = action
    app.session_state["section"] = "Create Jira Task"
    app.run()
    assert not app.exception
    assert "Approve and send" not in [button.label for button in app.button]
    assert any("unconfirmed" in item.value for item in app.warning)
    assert app.session_state["pending_jira"]["id"] == "saved-action"
    assert all(method != "POST" for method, url in calls)
