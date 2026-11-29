import inspect

from shibaclaw.cli.onboard import _ONBOARD_PROVIDERS
from shibaclaw.thinkers.google_gemini_cli_provider import GoogleGeminiCLIThinker


def test_gemini_onboarding_defaults_are_not_shut_down_models():
    rows = {
        name: default_model
        for name, _, _, default_model, _, _ in _ONBOARD_PROVIDERS
        if default_model.startswith(("gemini/", "google_gemini_cli/"))
    }

    assert rows
    assert {"gemini", "google_gemini_cli"} <= rows.keys()
    assert all(
        version not in default_model
        for default_model in rows.values()
        for version in ("gemini-1.5", "gemini-2.0")
    )


def test_google_gemini_cli_default_is_not_a_shut_down_model():
    default_model = inspect.signature(GoogleGeminiCLIThinker).parameters["default_model"].default

    assert not any(version in default_model for version in ("gemini-1.5", "gemini-2.0"))
