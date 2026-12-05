import io
import logging
from pathlib import Path

import pytest

from oshiya import cli
from oshiya.auth import Credentials, LoginError, load_credentials, store_credentials


def _no_prompt(text: str) -> str:
    raise AssertionError(f"unexpected prompt {text!r}")


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Credentials]]:
    """Replace the registry check with one that accepts and records every login."""
    calls: list[tuple[str, Credentials]] = []

    def fake_verify(registry: str, credentials: Credentials) -> bool:
        calls.append((registry, credentials))
        return True

    monkeypatch.setattr(cli, "verify_credentials", fake_verify)
    return calls


def test_login_with_password_stdin_saves_checked_credentials(verified, tmp_path: Path) -> None:
    """
    Preconditions:
    - The registry check accepts any credentials.
    - Standard input holds a password followed by a newline.
    Steps:
    1. Run "login https://GHCR.io/ -u octocat --password-stdin --authfile <file>".
    Post Conditions:
    - The exit code is 0 and nothing was prompted for.
    - The credentials, without the newline, were checked against ghcr.io and saved
      under the normalized host ghcr.io in the auth file.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"
    argv = ["login", "https://GHCR.io/", "-u", "octocat", "--password-stdin"]
    argv += ["--authfile", str(auth_file)]

    # Act
    code = cli.run(
        argv, stdin=io.StringIO("t0ken\n"), prompt=_no_prompt, prompt_password=_no_prompt
    )

    # Assert
    assert code == 0
    assert verified == [("ghcr.io", Credentials("octocat", "t0ken"))]
    assert load_credentials("ghcr.io", auth_file) == Credentials("octocat", "t0ken")


def test_login_prompts_for_missing_username_and_password(
    verified, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The registry check accepts any credentials.
    - REGISTRY_AUTH_FILE points at a file in a temporary directory.
    - The username and password prompts return fixed answers.
    Steps:
    1. Run "login ghcr.io" with no username or authfile.
    Post Conditions:
    - The exit code is 0, and both prompts were shown.
    - The prompted credentials were saved to the REGISTRY_AUTH_FILE path.
    """
    # Arrange
    auth_file = tmp_path / "env-auth.json"
    monkeypatch.setenv("REGISTRY_AUTH_FILE", str(auth_file))
    prompts: list[str] = []

    def answer(text: str) -> str:
        prompts.append(text)
        return "octocat" if text.startswith("Username") else "hunter2"

    # Act
    code = cli.run(["login", "ghcr.io"], prompt=answer, prompt_password=answer)

    # Assert
    assert code == 0
    assert prompts == ["Username: ", "Password: "]
    assert load_credentials("ghcr.io", auth_file) == Credentials("octocat", "hunter2")


@pytest.mark.parametrize(
    ("argv", "stdin", "message"),
    [
        (["--password-stdin"], "pw\n", "--password-stdin requires --username"),
        (["-u", "octocat", "--password-stdin"], "\n", "a username and password are required"),
    ],
)
def test_login_rejects_missing_input_without_saving(
    verified, tmp_path: Path, caplog, argv: list[str], stdin: str, message: str
) -> None:
    """
    Preconditions:
    - The registry check accepts any credentials.
    - The login arguments leave out the username with --password-stdin, or
      standard input holds an empty password.
    Steps:
    1. Run "login ghcr.io" with those arguments.
    Post Conditions:
    - The exit code is 1 and the problem is logged.
    - The registry was not contacted and no auth file was written.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"

    # Act
    with caplog.at_level(logging.ERROR):
        code = cli.run(
            ["login", "ghcr.io", "--authfile", str(auth_file), *argv],
            stdin=io.StringIO(stdin),
            prompt=_no_prompt,
            prompt_password=_no_prompt,
        )

    # Assert
    assert code == 1
    assert message in caplog.text
    assert verified == []
    assert not auth_file.exists()


def test_login_does_not_save_rejected_credentials(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog
) -> None:
    """
    Preconditions:
    - The registry check rejects the credentials with a LoginError.
    Steps:
    1. Run "login ghcr.io -u octocat --password-stdin" with a password on stdin.
    Post Conditions:
    - The exit code is 1, the rejection is logged, and no auth file was written.
    """

    # Arrange
    def reject(registry: str, credentials: Credentials) -> bool:
        raise LoginError(f"{registry}: invalid username or password")

    monkeypatch.setattr(cli, "verify_credentials", reject)
    auth_file = tmp_path / "auth.json"

    # Act
    with caplog.at_level(logging.ERROR):
        code = cli.run(
            ["login", "ghcr.io", "-u", "octocat", "--password-stdin", "--authfile", str(auth_file)],
            stdin=io.StringIO("wrong\n"),
        )

    # Assert
    assert code == 1
    assert "ghcr.io: invalid username or password" in caplog.text
    assert not auth_file.exists()


def test_login_warns_when_registry_is_anonymous(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog
) -> None:
    """
    Preconditions:
    - The registry check reports that the registry allows anonymous access.
    Steps:
    1. Run "login localhost:5000 -u me --password-stdin" with a password on stdin.
    Post Conditions:
    - The exit code is 0, a warning says the credentials were not checked, and
      the credentials were saved.
    """
    # Arrange
    monkeypatch.setattr(cli, "verify_credentials", lambda registry, credentials: False)
    auth_file = tmp_path / "auth.json"

    # Act
    with caplog.at_level(logging.WARNING):
        code = cli.run(
            [
                "login",
                "localhost:5000",
                "-u",
                "me",
                "--password-stdin",
                "--authfile",
                str(auth_file),
            ],
            stdin=io.StringIO("pw\n"),
        )

    # Assert
    assert code == 0
    assert "allows anonymous access" in caplog.text
    assert load_credentials("localhost:5000", auth_file) == Credentials("me", "pw")


def test_logout_removes_saved_credentials(tmp_path: Path) -> None:
    """
    Preconditions:
    - The auth file holds credentials for ghcr.io and quay.io.
    Steps:
    1. Run "logout GHCR.io --authfile <file>".
    Post Conditions:
    - The exit code is 0; ghcr.io's credentials are gone and quay.io's remain.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"
    store_credentials("ghcr.io", Credentials("a", "b"), auth_file)
    store_credentials("quay.io", Credentials("c", "d"), auth_file)

    # Act
    code = cli.run(["logout", "GHCR.io", "--authfile", str(auth_file)])

    # Assert
    assert code == 0
    assert load_credentials("ghcr.io", auth_file) is None
    assert load_credentials("quay.io", auth_file) == Credentials("c", "d")


def test_logout_fails_when_not_logged_in(tmp_path: Path, caplog) -> None:
    """
    Preconditions:
    - The auth file does not exist.
    Steps:
    1. Run "logout ghcr.io --authfile <file>".
    Post Conditions:
    - The exit code is 1, the log says there is no login for ghcr.io, and the
      auth file was not created.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"

    # Act
    with caplog.at_level(logging.ERROR):
        code = cli.run(["logout", "ghcr.io", "--authfile", str(auth_file)])

    # Assert
    assert code == 1
    assert "Not logged in to ghcr.io" in caplog.text
    assert not auth_file.exists()


@pytest.mark.parametrize("argv", [["login", "ghcr.io/owner/repo"], ["logout", ""]])
def test_commands_reject_invalid_registry(tmp_path: Path, caplog, argv: list[str]) -> None:
    """
    Preconditions:
    - A login or logout command whose registry is not a host name.
    Steps:
    1. Run the command with an auth file in a temporary directory.
    Post Conditions:
    - The exit code is 1 and the log names the invalid registry.
    """
    # Arrange
    argv = [*argv, "--authfile", str(tmp_path / "auth.json")]

    # Act
    with caplog.at_level(logging.ERROR):
        code = cli.run(argv, prompt=_no_prompt, prompt_password=_no_prompt)

    # Assert
    assert code == 1
    assert "invalid registry" in caplog.text


@pytest.mark.parametrize("argv", [[], ["unknown"], ["login"]])
def test_run_exits_with_usage_error_for_bad_arguments(argv: list[str]) -> None:
    """
    Preconditions:
    - Arguments with no command, an unknown command, or a command missing its
      registry argument.
    Steps:
    1. Run the CLI with those arguments.
    Post Conditions:
    - argparse exits with status 2 (usage error).
    """
    # Arrange: handled by parametrize

    # Act / Assert
    with pytest.raises(SystemExit) as excinfo:
        cli.run(argv)
    assert excinfo.value.code == 2
