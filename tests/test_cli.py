import io
import json
import logging
from pathlib import Path

import pytest

from oshiya import cli
from oshiya.auth import Credentials, LoginError, load_credentials, store_credentials
from oshiya.build import Buildah
from tests.build.conftest import FakeBuildah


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


@pytest.mark.parametrize("argv", [["unknown"], ["login"]])
def test_run_exits_with_usage_error_for_bad_arguments(argv: list[str]) -> None:
    """
    Preconditions:
    - Arguments with an unknown command, or a command missing its registry argument.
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


def test_run_without_a_command_shows_help_listing_commands() -> None:
    """
    Preconditions:
    - No arguments are given.
    Steps:
    1. Run the CLI with no arguments, capturing standard output.
    Post Conditions:
    - The exit code is 2 (usage error).
    - The output is the help screen, naming every sub command.
    """
    # Arrange
    stdout = io.StringIO()

    # Act
    code = cli.run([], stdout=stdout)

    # Assert
    assert code == 2
    for command in ("login", "logout", "inspect", "lock"):
        assert command in stdout.getvalue()


def _write_features(root: Path, features: dict[str, dict], name: str = "oshiya.json") -> Path:
    """Write local features under ``root/.devcontainer`` and a config ``name`` listing "./app"."""
    config_dir = root / ".devcontainer"
    for feature, metadata in features.items():
        (config_dir / feature).mkdir(parents=True)
        (config_dir / feature / "devcontainer-feature.json").write_text(json.dumps(metadata))
    config = config_dir / name
    config.write_text(json.dumps({"image": "debian", "features": {"./app": {"flavor": "x"}}}))
    return config


def test_inspect_prints_dependency_tree_and_install_order(tmp_path: Path) -> None:
    """
    Preconditions:
    - A config file lists the local feature "./app", which depends on "./lib".
    - No registry is involved: both features are local.
    Steps:
    1. Run "inspect <path to the config file>".
    Post Conditions:
    - The exit code is 0.
    - The output holds the tree (lib under app) and the order (lib, then app).
    """
    # Arrange
    config = _write_features(tmp_path, {"app": {"dependsOn": {"./lib": {}}}, "lib": {}})
    out = io.StringIO()

    # Act
    code = cli.run(["inspect", str(config)], stdout=out)

    # Assert
    assert code == 0
    assert out.getvalue() == (
        "Resolved features:\n"
        "  ./app: (local)\n"
        "  ./lib: (local)\n"
        "\n"
        "Dependency tree:\n"
        "./app (flavor=x)\n"
        "    └── dependsOn: ./lib\n"
        "\n"
        "Install order:\n"
        "  1. ./lib\n"
        "  2. ./app (flavor=x)\n"
    )


def test_inspect_finds_default_config_in_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Preconditions:
    - The working directory holds .devcontainer/oshiya.json listing one local feature, and
      a .devcontainer/devcontainer.json that is not valid (it must not be read).
    Steps:
    1. Run "inspect" with no path.
    Post Conditions:
    - The exit code is 0 and the feature is in the output.
    """
    # Arrange
    _write_features(tmp_path, {"app": {}})
    (tmp_path / ".devcontainer" / "devcontainer.json").write_text("{not json")
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()

    # Act
    code = cli.run(["inspect"], stdout=out)

    # Assert
    assert code == 0
    assert "1. ./app (flavor=x)" in out.getvalue()


def test_inspect_without_a_config_reports_where_it_looked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - The working directory holds only .devcontainer/devcontainer.json.
    Steps:
    1. Run "inspect" with no path.
    Post Conditions:
    - The exit code is 1, nothing is printed, and the error names the default path
      .devcontainer/oshiya.json (devcontainer.json is not used as a fallback).
    """
    # Arrange
    _write_features(tmp_path, {"app": {}}, name="devcontainer.json")
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()

    # Act
    with caplog.at_level(logging.ERROR):
        code = cli.run(["inspect"], stdout=out)

    # Assert
    assert code == 1
    assert out.getvalue() == ""
    assert "config file not found: .devcontainer/oshiya.json" in caplog.text


def test_inspect_reports_a_missing_explicit_config(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - The path given on the command line does not exist.
    Steps:
    1. Run "inspect <missing path>".
    Post Conditions:
    - The exit code is 1, nothing is printed, and the error names the path.
    """
    # Arrange
    missing = tmp_path / "nope.json"
    out = io.StringIO()

    # Act
    with caplog.at_level(logging.ERROR):
        code = cli.run(["inspect", str(missing)], stdout=out)

    # Assert
    assert code == 1
    assert out.getvalue() == ""
    assert f"config file not found: {missing}" in caplog.text


def test_inspect_reports_an_ordering_failure(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - "./app" and "./lib" depend on each other.
    Steps:
    1. Run "inspect <path>".
    Post Conditions:
    - The exit code is 1, nothing is printed, and the error says the dependency is circular.
    """
    # Arrange
    config = _write_features(
        tmp_path,
        {"app": {"dependsOn": {"./lib": {"flavor": "x"}}}, "lib": {"dependsOn": {"./app": {}}}},
    )
    out = io.StringIO()

    # Act
    with caplog.at_level(logging.ERROR):
        code = cli.run(["inspect", str(config)], stdout=out)

    # Assert
    assert code == 1
    assert out.getvalue() == ""
    assert "circular dependency" in caplog.text


def test_build_installs_features_and_commits_the_tag(tmp_path: Path) -> None:
    """
    Preconditions:
    - A config lists the local feature "./app", which has an install.sh.
    - A fake buildah runner stands in for the real one.
    Steps:
    1. Run "build <config> -t out:1 --authfile <file>".
    Post Conditions:
    - The exit code is 0.
    - Buildah created the container with the auth file, installed the feature, and
      committed it as out:1.
    """
    # Arrange
    config = _write_features(tmp_path, {"app": {}})
    (config.parent / "app" / "install.sh").write_text("#!/bin/sh\n")
    fake = FakeBuildah()
    auth_file = tmp_path / "auth.json"

    # Act
    code = cli.run(
        ["build", str(config), "-t", "out:1", "--authfile", str(auth_file)],
        buildah=Buildah(runner=fake),
    )

    # Assert
    assert code == 0
    assert fake.calls[0] == ["buildah", "from", "--authfile", str(auth_file), "debian"]
    assert fake.subcommands() == [
        "from", "inspect", "copy", "run", "config", "config", "config", "config", "commit", "rm",
    ]  # fmt: skip
    assert fake.calls[8] == ["buildah", "commit", "ctr-1", "out:1"]


def test_build_reports_a_buildah_failure_as_an_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - A config lists the local feature "./app"; the fake buildah fails "from".
    Steps:
    1. Run "build <config> -t out:1".
    Post Conditions:
    - The exit code is 1 and the error says buildah from failed.
    """
    # Arrange
    config = _write_features(tmp_path, {"app": {}})
    (config.parent / "app" / "install.sh").write_text("#!/bin/sh\n")
    fake = FakeBuildah(fail_on="from")

    # Act
    with caplog.at_level(logging.ERROR):
        code = cli.run(["build", str(config), "-t", "out:1"], buildah=Buildah(runner=fake))

    # Assert
    assert code == 1
    assert "buildah from failed" in caplog.text


def test_build_passes_keep_on_failure_to_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Preconditions:
    - A config lists the local feature "./app"; build_image is replaced by a recorder.
    Steps:
    1. Run "build <config> -t out:1 --keep-on-failure", then the same without the flag.
    Post Conditions:
    - The recorder saw keep_on_failure True for the first run and False for the second.
    """
    # Arrange
    config = _write_features(tmp_path, {"app": {}})
    (config.parent / "app" / "install.sh").write_text("#!/bin/sh\n")
    seen: list[bool] = []
    monkeypatch.setattr(cli, "build_image", lambda *args: seen.append(args[-1]))

    # Act
    cli.run(["build", str(config), "-t", "out:1", "--keep-on-failure"])
    cli.run(["build", str(config), "-t", "out:1"])

    # Assert
    assert seen == [True, False]
