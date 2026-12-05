from dataclasses import dataclass, field
from typing import Any

import pytest
import requests

from oshiya.auth import Credentials, LoginError, verify_credentials

CREDS = Credentials("octocat", "hunter2")
BEARER = 'Bearer realm="https://ghcr.io/token",service="ghcr.io",scope="repository:x:pull"'


@dataclass
class FakeResponse:
    status_code: int
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class FakeSession:
    """Stands in for requests.Session: serves responses by URL and records requests."""

    responses: dict[str, Any] = field(default_factory=dict)  # url -> FakeResponse or list
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.requests.append((url, kwargs))
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return response.pop(0) if isinstance(response, list) else response


def test_verify_credentials_requests_bearer_token_with_credentials() -> None:
    """
    Preconditions:
    - The registry answers /v2/ with 401 and a Bearer challenge that includes a scope.
    - The token endpoint accepts the credentials.
    Steps:
    1. Verify the credentials with verify_credentials.
    Post Conditions:
    - True is returned (the credentials were checked).
    - The token was requested with the challenge's service, no scope, and the
      credentials as HTTP basic auth.
    """
    # Arrange
    session = FakeSession(
        {
            "https://ghcr.io/v2/": FakeResponse(401, {"WWW-Authenticate": BEARER}),
            "https://ghcr.io/token": FakeResponse(200),
        }
    )

    # Act
    checked = verify_credentials("ghcr.io", CREDS, session)

    # Assert
    assert checked is True
    url, kwargs = session.requests[1]
    assert url == "https://ghcr.io/token"
    assert kwargs["params"] == {"service": "ghcr.io"}
    assert kwargs["auth"] == ("octocat", "hunter2")


def test_verify_credentials_retries_v2_for_basic_challenge() -> None:
    """
    Preconditions:
    - A localhost registry answers /v2/ with 401 and a Basic challenge, then 200
      when the credentials are sent.
    Steps:
    1. Verify the credentials with verify_credentials.
    Post Conditions:
    - True is returned.
    - Both requests went to the plain-HTTP /v2/ URL; the second carried the credentials.
    """
    # Arrange
    url = "http://localhost:5000/v2/"
    session = FakeSession(
        {url: [FakeResponse(401, {"WWW-Authenticate": 'Basic realm="r"'}), FakeResponse(200)]}
    )

    # Act
    checked = verify_credentials("localhost:5000", CREDS, session)

    # Assert
    assert checked is True
    assert [u for u, _ in session.requests] == [url, url]
    assert session.requests[1][1]["auth"] == ("octocat", "hunter2")


def test_verify_credentials_reports_anonymous_registry() -> None:
    """
    Preconditions:
    - The registry answers /v2/ with 200 without credentials.
    Steps:
    1. Verify the credentials with verify_credentials.
    Post Conditions:
    - False is returned (nothing to check), after a single request.
    """
    # Arrange
    session = FakeSession({"https://ghcr.io/v2/": FakeResponse(200)})

    # Act
    checked = verify_credentials("ghcr.io", CREDS, session)

    # Assert
    assert checked is False
    assert len(session.requests) == 1


@pytest.mark.parametrize(
    ("responses", "message"),
    [
        (
            {
                "https://ghcr.io/v2/": FakeResponse(401, {"WWW-Authenticate": BEARER}),
                "https://ghcr.io/token": FakeResponse(403),
            },
            "invalid username or password",
        ),
        (
            {
                "https://ghcr.io/v2/": FakeResponse(401, {"WWW-Authenticate": BEARER}),
                "https://ghcr.io/token": FakeResponse(401),
            },
            "invalid username or password",
        ),
        (
            {
                "https://ghcr.io/v2/": FakeResponse(401, {"WWW-Authenticate": BEARER}),
                "https://ghcr.io/token": FakeResponse(500),
            },
            "login check returned HTTP 500",
        ),
        ({"https://ghcr.io/v2/": FakeResponse(404)}, "returned HTTP 404"),
        (
            {"https://ghcr.io/v2/": FakeResponse(401, {"WWW-Authenticate": "Negotiate"})},
            "unsupported auth challenge",
        ),
        (
            {"https://ghcr.io/v2/": FakeResponse(401, {"WWW-Authenticate": 'Bearer service="x"'})},
            "has no realm",
        ),
        ({"https://ghcr.io/v2/": requests.ConnectionError("refused")}, "cannot reach registry"),
    ],
)
def test_verify_credentials_raises_login_error(responses: dict[str, Any], message: str) -> None:
    """
    Preconditions:
    - The registry rejects the credentials, fails, sends an unusable challenge, or
      cannot be reached.
    Steps:
    1. Verify the credentials with verify_credentials.
    Post Conditions:
    - LoginError is raised, naming the registry and the problem.
    """
    # Arrange
    session = FakeSession(responses)

    # Act / Assert
    with pytest.raises(LoginError, match=f"ghcr.io: .*{message}"):
        verify_credentials("ghcr.io", CREDS, session)
