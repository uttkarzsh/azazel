import json

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from azazel.gh.client import API, GitHubApp, RepoClient


def mock(target, handler):
    """Swap the HTTP transport, and return the list of requests it receives."""
    seen = []

    def handle(request):
        seen.append(request)
        return handler(request)

    target._http = httpx.Client(
        base_url=API, headers=target._http.headers, transport=httpx.MockTransport(handle)
    )
    return seen


def test_installation_token_is_signed_and_cached():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    app = GitHubApp("123", pem.decode())
    seen = mock(app, lambda _: httpx.Response(201, json={"token": "t1"}))

    assert [app.installation_token(9), app.installation_token(9)] == ["t1", "t1"]
    assert [r.url.path for r in seen] == ["/app/installations/9/access_tokens"]
    token = seen[0].headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(token, key.public_key(), algorithms=["RS256"])
    assert claims["iss"] == "123"
    assert claims["exp"] - claims["iat"] <= 600  # GitHub's maximum


def test_comment_and_labels():
    gh = RepoClient("tok", "me/repo")
    seen = mock(gh, lambda _: httpx.Response(201, json={}))
    gh.comment(4, "hello")
    gh.add_labels(4, ["bug"])
    assert [(r.url.path, json.loads(r.content)) for r in seen] == [
        ("/repos/me/repo/issues/4/comments", {"body": "hello"}),
        ("/repos/me/repo/issues/4/labels", {"labels": ["bug"]}),
    ]
    assert seen[0].headers["authorization"] == "Bearer tok"


@pytest.mark.parametrize(
    ("response", "role"),
    [
        (httpx.Response(200, json={"permission": "write", "role_name": "maintain"}), "maintain"),
        (httpx.Response(200, json={"permission": "read"}), "read"),
        (httpx.Response(404), "none"),
    ],
)
def test_permission(response, role):
    gh = RepoClient("tok", "me/repo")
    mock(gh, lambda _: response)
    assert gh.permission("someone") == role


def test_missing_issue_and_failed_comment_raise():
    gh = RepoClient("tok", "me/repo")
    mock(gh, lambda _: httpx.Response(404))
    with pytest.raises(KeyError):
        gh.get_issue(1)
    with pytest.raises(httpx.HTTPStatusError):
        gh.comment(1, "hi")


def test_search_is_limited_to_issues_in_this_repo():
    gh = RepoClient("tok", "me/repo")
    seen = mock(gh, lambda _: httpx.Response(200, json={"items": [{"number": 1}]}))
    assert gh.search_issues("roman") == [{"number": 1}]
    assert seen[0].url.params["q"] == "repo:me/repo is:issue in:title,body roman"


def test_search_cannot_be_pointed_at_another_repo():
    gh = RepoClient("tok", "me/repo")
    seen = mock(gh, lambda _: httpx.Response(200, json={"items": []}))
    gh.search_issues("ValueError: bad repo:other/secret")
    assert (
        seen[0].url.params["q"]
        == "repo:me/repo is:issue in:title,body ValueError  bad repo other/secret"
    )
