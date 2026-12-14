from integrations.atlassian.auth_atlassian import AtlassianAuthManager, AtlassianAuthSettings


def test_auth_manager_accepts_independent_configuration():
    settings = AtlassianAuthSettings(
        mcp_url="https://example.com/mcp",
        redirect_uri="http://localhost:8501",
        site_url="https://example.atlassian.net",
        user_email="user@example.com",
        cloud_id="cloud-id",
    )
    auth = AtlassianAuthManager(auto_load_saved=False, settings=settings)
    auth._set_loaded_session("token", None, 0, None)

    assert auth.get_auth_header() == {"Authorization": "Bearer token"}
    assert auth.session.cloud_id == "cloud-id"
    assert auth.session.site_url == settings.site_url
