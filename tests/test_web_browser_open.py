from types import SimpleNamespace

from solus.cli import _DEFAULT_VIEW_PACKAGES, _try_open_android_package


def test_default_view_package_is_mnemos_view_only():
    assert _DEFAULT_VIEW_PACKAGES == ("com.cyhoedduss.view",)


def test_try_open_android_package_success():
    calls = []

    class FakeSubprocess:
        @staticmethod
        def run(cmd, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout="Starting: Intent", stderr="")

    assert _try_open_android_package("http://127.0.0.1:8765", "com.cyhoedduss.view", FakeSubprocess) is True
    assert "-p" in calls[0]
    assert "com.cyhoedduss.view" in calls[0]


def test_try_open_android_package_fails_on_error_text():
    class FakeSubprocess:
        @staticmethod
        def run(cmd, **kwargs):
            return SimpleNamespace(
                returncode=0,
                stdout="",
                stderr="Error: Activity not started, unable to resolve Intent",
            )

    assert _try_open_android_package("http://127.0.0.1:8765", "com.cyhoedduss.view", FakeSubprocess) is False
