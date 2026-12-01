"""Read-only HTTP facade for the standard product REST surface.

One route the read-only registry declares per call, refused redirects, a bounded
streamed body, one retry policy, and an error object that keeps the HTTP status
and a sanitized diagnostic excerpt. The transport is
[atlawire.http.new_session][], which already sends the bearer token and never
resolves a redirect, so this module only adds the per-attempt retry loop and the
JSON/file readers.

The facade deliberately builds no third-party client. ``atlassian-python-api``
was evaluated and removed: see "Why the transport is ours" in README.md.
"""

import hashlib
import json
import math
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal, Self
from urllib.parse import SplitResult, unquote, urlsplit

import requests

from atlawire.file_publication import (
    create_temporary_file,
    discard_temporary_file,
    publish_new_file,
)
from atlawire.http import (
    _TRANSPORT_MESSAGE,
    AtlaWireError,
    _contains_echoed_token,
    _contains_token,
    _echo_needles,
    error_detail,
    new_session,
    normalize_base_url,
    read_encoded_limited,
    reject_credential_echo,
    reject_side_effect_query,
)

__all__ = [
    "SdkRequestError",
    "client_for",
    "download_jira_attachment_content",
    "download_to_file",
    "get_json",
    "get_json_with_status",
    "request_json",
    "request_json_with_status",
]

Product = Literal["jira", "confluence", "bitbucket"]
_MAX_PATH = 2048
_UNSAFE_PATH = re.compile(r"[\\\x00-\x20\x7f?#]")
_ADMIN_SEGMENTS = frozenset(
    {
        "admin",
        "application-properties",
        "applicationrole",
        "audit",
        "auditing",
        "cluster",
        "issuetypescheme",
        "issuesecurityschemes",
        "license",
        "logs",
        "mail-server",
        "notificationscheme",
        "permissions",
        "permissionscheme",
        "priorityschemes",
        "reindex",
        "screens",
        "settings",
        "workflow",
        "workflows",
        "workflowscheme",
    }
)
# The flag-free refusal for an administrative route. `api-get` has no
# --allow-admin, so an administrative segment and a registered admin operation use
# the same message: suggesting a flag the command does not take would be a dead
# end.
ADMIN_REFUSED_MESSAGE = "Administrative REST paths are not supported."
_PRODUCTS = frozenset({"jira", "confluence", "bitbucket"})

# Jira Server 8.22 answers the versioned attachment-content route with 404 for
# attachments the caller can read, while its own attachment metadata advertises
# a same-origin /secure/attachment/ URL. That fallback exists only for the one
# named operation below: the generic transport still accepts registry routes
# only, and the advertised destination is re-derived rather than followed.
_ATTACHMENT_ID = re.compile(r"[1-9][0-9]*")
_ATTACHMENT_NAME_MAX = 255
_ATTACHMENT_FALLBACK_MESSAGE = (
    "The attachment content route was unavailable and the advertised download "
    "location was refused."
)


def _supported_product(product: object) -> str | None:
    """Return the product name only when it is one of the fixed supported names.

    Pre-request errors run before the destination is validated, so an arbitrary
    caller string must not reach structured metadata.
    """
    return product if isinstance(product, str) and product in _PRODUCTS else None


# Shared read budgets, measured on content-decoded bytes read from the stream.
_JSON_LIMIT = 8 * 1024 * 1024
_BINARY_LIMIT = 32 * 1024 * 1024
_BODY_LIMIT = 8 * 1024
_TIMEOUT = (5, 30)
_CHUNK = 64 * 1024

# One retry owner: this adapter. Chosen client defaults, not a measured SLA.
_MAX_ATTEMPTS = 3
_RETRY_BUDGET = 5.0
_RETRY_STATUSES = frozenset({429, 503})
_BACKOFF_SECONDS = (1.0, 2.0)

# One message for every local staging failure: the CLI reports it as JSON.
_LOCAL_WRITE_MESSAGE = "Could not write the destination file."


_TRANSPORT_CLASSIFICATIONS = frozenset({"transport", "timeout"})
_UPSTREAM_CLASSIFICATIONS = frozenset({"invalid_response", "response_too_large"})
# Only categories that describe an arrived response keep the real status.
_STATUS_CATEGORIES = frozenset({"http", "upstream"})


def _error_category(status: int | None, classification: str) -> str | None:
    """Map the adapter classification to the public category without guessing."""
    if classification in _TRANSPORT_CLASSIFICATIONS:
        return "transport"
    if classification in _UPSTREAM_CLASSIFICATIONS:
        return "upstream"
    if status is not None:
        return "http"
    return None


class SdkRequestError(AtlaWireError):
    """One failed library request with the original response preserved."""

    def __init__(
        self,
        *,
        status: int | None,
        code: str,
        classification: str,
        message: str,
        body: str | None,
        content_type: str | None,
        path: str,
        body_truncated: bool = False,
        product: str | None = None,
        method: str | None = None,
        detail: str | None = None,
    ) -> None:
        category = _error_category(status, classification)
        super().__init__(
            message,
            product=product,
            category=category,
            http_status=(
                status
                if category in _STATUS_CATEGORIES and status is not None
                else None
            ),
            method=method,
            path=path,
            detail=detail,
        )
        self.status = status
        self.code = code
        self.classification = classification
        self.message = message
        self.body = body
        self.content_type = content_type
        self.path = path
        self.body_truncated = body_truncated

    def to_dict(self, *, product: str, token: str) -> dict[str, object]:
        body, content_type, parsed = _sanitize_diagnostic(
            self.body, self.content_type, token, self.body_truncated
        )
        return {
            "ok": False,
            "product": product,
            "error": {
                "status": self.status,
                "code": self.code,
                "classification": self.classification,
                "message": self.message,
                "detail": self.detail,
                "path": self.path,
                "content_type": content_type,
                "body": body,
                "body_json": parsed,
                "body_truncated": self.body_truncated,
            },
        }


def _sanitize_diagnostic(
    body: str | None,
    content_type: str | None,
    token: str,
    body_truncated: bool,
) -> tuple[str | None, str | None, object | None]:
    """Return the body, media type and parsed body that are safe to publish.

    The raw scan catches literal and common encoded spellings. A JSON escape can
    hide an ASCII token from that scan, so the decoded document is checked too;
    it is the representation a caller would publish. A media type has no useful
    excerpt, so an echo removes it rather than rewriting it. A truncated excerpt
    cannot be decoded as a whole, so under an active token it is hidden and only
    the truncation flag remains.
    """
    safe_body = _redact(body, token)
    parsed: object | None = None
    if safe_body:
        try:
            parsed = _strict_json(safe_body)
        except ValueError, RecursionError:
            parsed = None
    needles = _echo_needles(token)
    if (
        safe_body is not None
        and token
        and (
            body_truncated
            or (parsed is not None and _contains_echoed_token(parsed, needles))
        )
    ):
        safe_body = "[REDACTED]"
        parsed = None
    if content_type is not None and token and _contains_token(content_type, needles):
        content_type = None
    return safe_body, content_type, parsed


def _redact(value: str | None, token: str) -> str | None:
    """Drop an excerpt that contains any common spelling of the credential.

    The literal, percent-decoded and base64 spellings the shared guard already
    recognizes are rejected whole, so an encoded echo is not published even when
    it is not the exact wire token.
    """
    if value is None or not token:
        return value
    if _contains_token(value, _echo_needles(token)):
        return "[REDACTED]"
    return value


def _non_finite(value: str) -> object:
    """Reject ``NaN``/``Infinity``: neither belongs in a JSON contract."""
    raise ValueError(f"Non-finite JSON value: {value}.")


def _finite_float(value: str) -> float:
    """Reject a JSON number that leaves the finite double range.

    ``json.loads`` maps an overflowing literal such as ``1e999`` to ``inf``
    without consulting ``parse_constant``, which only sees the bare ``NaN`` and
    ``Infinity`` spellings. The float hook is therefore the only place the
    finite-only contract can hold for exponent notation.
    """
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Non-finite JSON value: {value}.")
    return number


def _strict_json(text: str) -> object:
    return json.loads(text, parse_constant=_non_finite, parse_float=_finite_float)


def _classify(status: int | None) -> tuple[str, str]:
    if status is None:
        return "transport_error", "transport"
    if status == 401:
        return "http_401", "authentication"
    if status == 403:
        return "http_403", "authorization"
    if status == 404:
        return "http_404", "not_found"
    if status == 429:
        return "http_429", "rate_limited"
    if 300 <= status < 400:
        return f"http_{status}", "unexpected_redirect"
    if 400 <= status < 500:
        return f"http_{status}", "client_error"
    if 500 <= status < 600:
        return f"http_{status}", "server_error"
    return f"http_{status}", "unexpected_status"


@dataclass(slots=True)
class ApiClient:
    """One product's base URL and read-only bearer session.

    The session is created by [atlawire.http.new_session][], which sends the
    bearer token and never resolves or drains a redirect. ``close`` releases it.

    The session is private by convention, matching the name boundary the removed
    ``ReadOnlyClient`` proxy enforced: no public attribute leads to the raw
    ``request`` verb, so a caller reads through [get_json][], [request_json][]
    or [download_to_file][], and those accept only a route the read-only
    registry declares for this product and method. Python has no private
    attributes, so the operative guarantee remains the read-only token; this
    boundary is the second layer, exactly as before.
    """

    url: str
    _session: requests.Session = field(repr=False)
    product: str

    def close(self) -> None:
        """Release the transport session."""
        self._session.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def client_for(
    product: str,
    base_url: str,
    token: str,
    *,
    allow_http_loopback: bool = False,
) -> ApiClient:
    """Create one read-only client; the caller must close it.

    The product name is validated here because this is the single construction
    point: an unknown name is refused before a session exists, so a caller
    string never reaches the transport.

    ``new_session`` validates the destination, applies the bearer header and
    disables ``trust_env``, so ambient ``netrc``, proxy and CA settings cannot
    alter the explicit transport. It also returns a session that refuses to
    follow or pre-read a redirect.
    """
    if product not in _PRODUCTS:
        raise AtlaWireError("Unknown Atlassian product.", category="validation")
    base = normalize_base_url(base_url, allow_http_loopback=allow_http_loopback)
    session = new_session(
        base,
        token,
        follow_redirects=False,
        trust_env=False,
        timeout=_TIMEOUT[1],
        allow_http_loopback=allow_http_loopback,
    )
    return ApiClient(url=base, _session=session, product=product)


def get_json(
    product: str,
    base_url: str,
    path: str,
    *,
    token: str,
    params: Mapping[str, object] | None = None,
    allow_http_loopback: bool = False,
) -> object:
    """Read one standard non-admin JSON GET through the read-only client."""
    return request_json(
        product,
        base_url,
        path,
        method="GET",
        token=token,
        params=params,
        allow_http_loopback=allow_http_loopback,
    )


def get_json_with_status(
    product: str,
    base_url: str,
    path: str,
    *,
    token: str,
    params: Mapping[str, object] | None = None,
    allow_http_loopback: bool = False,
) -> tuple[int, object]:
    """Read one JSON GET and return ``(status, payload)``."""
    return request_json_with_status(
        product,
        base_url,
        path,
        method="GET",
        token=token,
        params=params,
        allow_http_loopback=allow_http_loopback,
    )


def request_json(
    product: str,
    base_url: str,
    path: str,
    *,
    method: str,
    token: str,
    params: Mapping[str, object] | None = None,
    body: Mapping[str, object] | None = None,
    allow_http_loopback: bool = False,
) -> object:
    """Read one standard non-admin JSON endpoint and return its payload."""
    return request_json_with_status(
        product,
        base_url,
        path,
        method=method,
        token=token,
        params=params,
        body=body,
        allow_http_loopback=allow_http_loopback,
    )[1]


def request_json_with_status(
    product: str,
    base_url: str,
    path: str,
    *,
    method: str,
    token: str,
    params: Mapping[str, object] | None = None,
    body: Mapping[str, object] | None = None,
    allow_http_loopback: bool = False,
    allow_admin: bool = False,
) -> tuple[int, object]:
    """Read one declared standard JSON endpoint with its HTTP status.

    Only a route the read-only registry declares for ``product`` and ``method``
    reaches the transport; an undeclared route is refused before any request.
    ``allow_admin`` opens the administrative guard for a call whose registered
    scope is admin; without it the registry refuses such an operation.

    Exactly one route is requested per attempt. Redirects are refused rather
    than followed, the body is read in bounded chunks, and retries are owned
    here: at most three total attempts and five seconds of scheduled waits for
    dropped connections and the two retryable statuses. A TLS certificate
    failure is deterministic and is reported once, without retrying.
    HTTP errors keep their status; a failure without a response has
    ``status=None``, while a body that is interrupted after the status line
    keeps the real status and is reported as a transport error.
    """
    normalized = method.upper()
    if normalized not in {"GET", "POST"}:
        raise AtlaWireError(
            "Only read-only GET and POST are supported.",
            category="validation",
            product=_supported_product(product),
        )
    _require_declared_route(product, normalized, path, allow_admin=allow_admin)
    if normalized == "GET" and body is not None:
        raise AtlaWireError(
            "A GET request cannot carry a JSON body.",
            category="validation",
            product=_supported_product(product),
            method="GET",
        )
    if normalized == "POST" and body is None:
        raise AtlaWireError(
            "A POST request requires a JSON body.",
            category="validation",
            product=_supported_product(product),
            method="POST",
        )
    validated_body = _validated_generic_body(
        product, normalized, path, body, allow_admin=allow_admin
    )

    client = client_for(
        product, base_url, token, allow_http_loopback=allow_http_loopback
    )
    try:
        status, payload = _attempt_loop(
            client,
            normalized,
            path,
            params=_checked_params(params, product=product),
            body=validated_body,
            retryable=normalized == "GET",
            product=product,
        )
    except SdkRequestError as exc:
        exc.body, exc.content_type, _ = _sanitize_diagnostic(
            exc.body, exc.content_type, token, exc.body_truncated
        )
        raise
    finally:
        client.close()
    if payload is not None:
        reject_credential_echo(payload, tokens=(token,))
    return status, payload


def download_to_file(
    product: str,
    base_url: str,
    path: str,
    *,
    token: str,
    destination: str | Path,
    params: Mapping[str, object] | None = None,
    max_bytes: int = _BINARY_LIMIT,
    allow_http_loopback: bool = False,
    allow_admin: bool = False,
) -> tuple[str | None, int, str]:
    """Read one declared bounded read-only response into a file.

    Only a route the read-only registry declares as a GET for ``product`` is
    read; ``allow_admin`` opens a registered admin route. The destination must
    not exist. Bytes are written to an exclusive sibling
    temporary file and published atomically only after a complete, bounded
    read; a destination created during publication is refused, never replaced.
    On any failure the temporary file is removed and nothing is published.
    Only HTTP 200 is a successful file read: 206 is rejected as incomplete
    partial content, every other non-200 status is one ``invalid_response``
    error that keeps the status, and a body interrupted after the status line
    is reported as one transport error that keeps the real status. A request
    that fails before any response is one ``transport_error`` with no status.
    A local staging failure (directory, temporary file, write) is one
    [AtlaWireError][atlawire.http.AtlaWireError] instead of a traceback. A
    successful body or media header that exposes the active bearer is refused
    with the shared generic credential-echo error before anything is written or
    published, and a recognized sign-in page is refused the same way. A failed
    read leaves no published file, receipt or staging name. After a publish that
    already succeeded, removing the staging name is best-effort: if the
    filesystem refuses, the complete destination stays and a ``.part`` name can
    remain.
    """
    target = Path(destination)
    if target.exists():
        raise AtlaWireError(
            "The destination already exists.",
            category="validation",
            product=_supported_product(product),
        )
    _require_declared_route(product, "GET", path, allow_admin=allow_admin)
    if max_bytes < 1:
        raise AtlaWireError(
            "The byte limit must be a positive integer.",
            category="validation",
            product=_supported_product(product),
        )
    client = client_for(
        product, base_url, token, allow_http_loopback=allow_http_loopback
    )
    try:
        return _publish_binary(
            client,
            path,
            token=token,
            max_bytes=max_bytes,
            target=target,
            params=_checked_params(params, product=product),
        )
    finally:
        client.close()


def _publish_binary(
    client: ApiClient,
    path: str,
    *,
    token: str,
    max_bytes: int,
    target: Path,
    params: dict[str, str | int] | None = None,
) -> tuple[str | None, int, str]:
    """Stage, validate and atomically publish one complete binary body.

    The shared download path and the Jira attachment compatibility fallback use
    this only after their own route checks, so publication rules cannot drift
    between them.
    """
    temporary: Path | None = None
    try:
        temporary = _create_staging_file(target)
        response = _send_binary(
            client,
            path,
            params or {},
            product=client.product,
        )
        try:
            written, digest = _write_binary_body(
                response,
                temporary,
                path,
                max_bytes,
                product=client.product,
                token=token,
            )
        finally:
            response.close()
        content_type = response.headers.get("Content-Type")
        publish_new_file(temporary, target)
        return content_type, written, digest
    except SdkRequestError as exc:
        exc.body, exc.content_type, _ = _sanitize_diagnostic(
            exc.body, exc.content_type, token, exc.body_truncated
        )
        raise
    finally:
        if temporary is not None:
            discard_temporary_file(temporary)


def _create_staging_file(target: Path) -> Path:
    """Create the destination directory and one exclusive staging file."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        return create_temporary_file(target)
    except OSError:
        raise AtlaWireError(_LOCAL_WRITE_MESSAGE) from None


def download_jira_attachment_content(
    base_url: str,
    attachment_id: str,
    *,
    token: str,
    destination: str | Path,
    max_bytes: int = _BINARY_LIMIT,
    allow_http_loopback: bool = False,
) -> tuple[str | None, int, str]:
    """Download one Jira attachment, including a Server 8.22 compatibility path.

    Jira Server 8.22 answers the versioned
    ``/rest/api/2/attachment/{id}/content`` route with 404 for attachments the
    caller can read. Only for that status this named operation reads the
    attachment metadata once and, when it advertises a same-origin
    ``/secure/attachment/{id}/...`` file, downloads that path under the same
    publication and integrity rules. A 401, 403, redirect or transport failure
    is not retried through the fallback, and the advertised URL is re-derived
    rather than followed as given. A fallback download makes at most three
    requests; a direct success still makes one.
    """
    if (
        not isinstance(attachment_id, str)
        or _ATTACHMENT_ID.fullmatch(attachment_id) is None
    ):
        raise AtlaWireError(
            "Expected a positive decimal Jira attachment ID.",
            category="validation",
            product="jira",
        )
    content_path = f"/rest/api/2/attachment/{attachment_id}/content"
    try:
        return download_to_file(
            "jira",
            base_url,
            content_path,
            token=token,
            destination=destination,
            max_bytes=max_bytes,
            allow_http_loopback=allow_http_loopback,
        )
    except SdkRequestError as exc:
        if exc.status != 404:
            raise
    base = normalize_base_url(base_url, allow_http_loopback=allow_http_loopback)
    target = Path(destination)
    if target.exists():
        raise AtlaWireError(
            "The destination already exists.", category="validation", product="jira"
        )
    client = client_for("jira", base, token, allow_http_loopback=allow_http_loopback)
    try:
        relative = _advertised_attachment_path(client, base, attachment_id, token)
        return _publish_binary(
            client, relative, token=token, max_bytes=max_bytes, target=target
        )
    finally:
        client.close()


def _advertised_attachment_path(
    client: ApiClient, base: str, attachment_id: str, token: str
) -> str:
    """Validate metadata and return the fallback path for the requested ID."""
    metadata = _attachment_metadata(client, attachment_id, token=token)
    if not _metadata_identity_matches(base, attachment_id, metadata):
        raise _attachment_fallback_error()
    size = metadata.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise _attachment_fallback_error()
    return _same_origin_attachment_path(base, attachment_id, metadata.get("content"))


def _metadata_identity_matches(
    base: str, attachment_id: str, metadata: dict[str, object]
) -> bool:
    """Tie the metadata document to the requested attachment.

    Jira 8.22 omits ``id`` from this document, so its same-origin ``self`` link
    is the fallback identity signal. A present ``id`` must match; a wrong or
    ill-typed ``id`` is never rescued by a correct ``self``.
    """
    if "id" in metadata:
        identifier = metadata["id"]
        return (
            not isinstance(identifier, bool)
            and isinstance(identifier, (int, str))
            and str(identifier) == attachment_id
        )
    self_link = metadata.get("self")
    if not isinstance(self_link, str) or not self_link or len(self_link) > _MAX_PATH:
        return False
    try:
        target = urlsplit(self_link)
        origin = urlsplit(base)
    except ValueError:
        return False
    expected = f"{origin.path.rstrip('/')}/rest/api/2/attachment/{attachment_id}"
    return _is_same_origin(target, origin) and target.path.rstrip("/") == expected


def _attachment_metadata(
    client: ApiClient, attachment_id: str, *, token: str
) -> dict[str, object]:
    """Read attachment metadata once, without the JSON reader's retries."""
    path = f"/rest/api/2/attachment/{attachment_id}"
    _require_declared_route("jira", "GET", path, allow_admin=False)
    try:
        response = _send(client, "GET", path, params={}, body=None)
    except requests.RequestException:
        raise _attachment_fallback_error() from None
    try:
        if response.status_code != 200:
            raise _attachment_fallback_error()
        try:
            payload = read_encoded_limited(
                response,
                limit=_JSON_LIMIT,
                message="The JSON response exceeds the byte limit.",
            )
        except requests.RequestException, AtlaWireError:
            raise _attachment_fallback_error() from None
    finally:
        response.close()
    try:
        document = _strict_json(payload.decode("utf-8"))
    except UnicodeDecodeError, ValueError, RecursionError:
        raise _attachment_fallback_error() from None
    if not isinstance(document, dict):
        raise _attachment_fallback_error()
    reject_credential_echo(document, tokens=(token,))
    return document


def _same_origin_attachment_path(
    base: str, attachment_id: str, advertised: object
) -> str:
    """Return the base-origin ``/secure/attachment`` path metadata advertises."""
    if (
        not isinstance(advertised, str)
        or not advertised
        or len(advertised) > _MAX_PATH
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in advertised)
    ):
        # Raw controls must be refused before urlsplit, which silently removes
        # embedded tabs and line breaks and would request a different name.
        raise _attachment_fallback_error()
    try:
        target = urlsplit(advertised)
        origin = urlsplit(base)
    except ValueError:
        raise _attachment_fallback_error() from None
    if not _is_same_origin(target, origin):
        raise _attachment_fallback_error()
    prefix = f"{origin.path.rstrip('/')}/secure/attachment/{attachment_id}/"
    if not target.path.startswith(prefix):
        raise _attachment_fallback_error()
    encoded_name = target.path[len(prefix) :]
    if (
        not encoded_name
        or "/" in encoded_name
        or len(encoded_name) > _ATTACHMENT_NAME_MAX
    ):
        raise _attachment_fallback_error()
    name = _fully_unquoted(encoded_name)
    if (
        name in {"", ".", ".."}
        or any(char in name for char in "/\\?#%")
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in name)
    ):
        raise _attachment_fallback_error()
    return f"/secure/attachment/{attachment_id}/{encoded_name}"


def _is_same_origin(target: SplitResult, origin: SplitResult) -> bool:
    """Compare scheme, host, effective port and credentials; refuse extras."""
    try:
        return (
            target.scheme == origin.scheme
            and (target.hostname or "").lower() == (origin.hostname or "").lower()
            and _effective_port(target) == _effective_port(origin)
            and target.username is None
            and target.password is None
            and not target.query
            and not target.fragment
        )
    except ValueError:
        return False


def _effective_port(parts: SplitResult) -> int:
    if parts.port is not None:
        return parts.port
    return 443 if parts.scheme == "https" else 80


def _attachment_fallback_error() -> AtlaWireError:
    return AtlaWireError(
        _ATTACHMENT_FALLBACK_MESSAGE,
        product="jira",
        category="upstream",
        method="GET",
    )


def _send_binary(
    client: ApiClient,
    path: str,
    params: dict[str, str | int],
    *,
    product: str,
) -> requests.Response:
    """Send one binary GET; a pre-response failure is one transport error.

    The request accepts any media type: a binary route serves an image or a file
    and answers 406 to the JSON ``Accept`` the shared session sends by default.
    """
    try:
        return _send(client, "GET", path, params=params, body=None, accept="*/*")
    except requests.RequestException:
        raise SdkRequestError(
            status=None,
            code="transport_error",
            classification="transport",
            message=_TRANSPORT_MESSAGE,
            body=None,
            content_type=None,
            path=path,
            product=product,
            method="GET",
        ) from None


def _write_binary_body(
    response: requests.Response,
    temporary: Path,
    path: str,
    max_bytes: int,
    *,
    product: str,
    token: str,
) -> tuple[int, str]:
    """Validate the status, then read and write one complete bounded body.

    Before the payload is staged, the decoded bytes and the media header are
    checked against the active bearer. An echo is refused whole, so the
    successful read never writes or publishes a file that would disclose it.
    """
    status = response.status_code
    if 300 <= status < 400:
        raise _error(
            response,
            path=path,
            code=f"http_{status}",
            classification="unexpected_redirect",
            message="The server returned a redirect; it was not followed.",
            product=product,
            method="GET",
        )
    if status >= 400:
        code, classification = _classify(status)
        raise _error(
            response,
            path=path,
            code=code,
            classification=classification,
            message=f"HTTP {status}: request failed.",
            product=product,
            method="GET",
        )
    if status == 206:
        # A partial body is never the complete representation the
        # receipt promises, even when the server chose to send 206
        # without a Range request.
        raise SdkRequestError(
            status=status,
            code="invalid_response",
            classification="partial_content",
            message="HTTP 206: partial content is not a supported read.",
            body=None,
            content_type=response.headers.get("Content-Type"),
            path=path,
            product=product,
            method="GET",
        )
    if status != 200:
        # A file read promises the complete representation; only 200 is one.
        raise SdkRequestError(
            status=status,
            code="invalid_response",
            classification="unexpected_status",
            message=f"HTTP {status}: a file read requires a complete 200 response.",
            body=None,
            content_type=response.headers.get("Content-Type"),
            path=path,
            product=product,
            method="GET",
        )
    try:
        payload = read_encoded_limited(
            response,
            limit=max_bytes,
            message=f"The response exceeds the {max_bytes}-byte limit.",
        )
    except (requests.RequestException, AtlaWireError) as exc:
        if isinstance(exc, requests.RequestException) or exc.category == "transport":
            # Both an interrupted stream and an incomplete gzip member already
            # have a response status; report it without exposing transport details.
            raise SdkRequestError(
                status=status,
                code="transport_error",
                classification="transport",
                message=_TRANSPORT_MESSAGE,
                body=None,
                content_type=response.headers.get("Content-Type"),
                path=path,
                product=product,
                method="GET",
            ) from None
        raise SdkRequestError(
            status=status,
            code="invalid_response",
            classification="response_too_large",
            message=f"The response exceeds the {max_bytes}-byte limit.",
            body=None,
            content_type=response.headers.get("Content-Type"),
            path=path,
            body_truncated=True,
            product=product,
            method="GET",
        ) from None
    _reject_sign_in_page(
        payload,
        response.headers.get("Content-Type"),
        status=status,
        path=path,
        product=product,
    )
    _reject_file_echo(payload, response.headers.get("Content-Type"), token)
    try:
        with temporary.open("wb") as stream:
            stream.write(payload)
    except OSError:
        raise AtlaWireError(_LOCAL_WRITE_MESSAGE) from None
    return len(payload), hashlib.sha256(payload).hexdigest()


_LOGIN_FORM_FIELDS = (
    b'type="password"',
    b"type='password'",
    b'name="os_password"',
    b"name='os_password'",
)


def _reject_sign_in_page(
    payload: bytes,
    content_type: str | None,
    *,
    status: int,
    path: str,
    product: str,
) -> None:
    """Refuse a sign-in page returned in place of the requested bytes.

    An SSO or login proxy can answer a binary route with HTTP 200 and an HTML
    form. Publishing that page would present a login form as a successful
    download. Only an HTML document that also carries a password field is
    treated this way, so a real HTML attachment is still published. The check
    reads a bounded prefix and never echoes page text.
    """
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type not in {"text/html", "application/xhtml+xml"}:
        return
    head = payload[:65536].lower()
    if b"<html" not in head and b"<!doctype html" not in head:
        return
    if not any(field in head for field in _LOGIN_FORM_FIELDS):
        return
    raise SdkRequestError(
        status=status,
        code="login_page",
        classification="authentication",
        message=(
            "The server returned a sign-in page instead of the requested "
            "content; nothing was written."
        ),
        body=None,
        content_type=None,
        path=path,
        product=product,
        method="GET",
    )


def _reject_file_echo(payload: bytes, content_type: str | None, token: str) -> None:
    """Refuse a successful file read that exposes the active bearer.

    Latin-1 is a total, one-code-point-per-byte mapping that preserves every
    ASCII character, so literal and ASCII-encoded token spellings in the decoded
    bytes are visible to the shared guard. The media header is checked as text
    because it is returned in the receipt. ``payload`` is unchanged when the
    guard accepts it.
    """
    reject_credential_echo(payload.decode("latin-1"), tokens=(token,))
    if content_type is not None:
        reject_credential_echo(content_type, tokens=(token,))


def _checked_params(
    params: Mapping[str, object] | None, *, product: str
) -> dict[str, str | int]:
    """Accept only scalar query values, so encoding is predictable."""
    reject_side_effect_query(params, product=product)
    checked: dict[str, str | int] = {}
    for name, value in (params or {}).items():
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise AtlaWireError(
                "Query parameters must be strings or integers.",
                category="validation",
                product=_supported_product(product),
            )
        checked[name] = value
    return checked


def _attempt_loop(
    client: ApiClient,
    method: str,
    path: str,
    *,
    params: dict[str, str | int],
    body: dict[str, object] | None,
    retryable: bool,
    product: str,
) -> tuple[int, object]:
    waited = 0.0
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            response = _send(client, method, path, params=params, body=body)
        except requests.Timeout:
            delay = _pause(attempt, waited, None) if retryable else None
            if delay is None:
                raise SdkRequestError(
                    status=None,
                    code="timeout",
                    classification="timeout",
                    message="Request timed out.",
                    body=None,
                    content_type=None,
                    path=path,
                    product=product,
                    method=method,
                ) from None
            if delay:
                time.sleep(delay)
            waited += delay
            continue
        except requests.exceptions.SSLError:
            # A certificate rejection is deterministic: another attempt cannot
            # turn it into a success, so it is reported once with no status.
            raise SdkRequestError(
                status=None,
                code="transport_error",
                classification="transport",
                message=_TRANSPORT_MESSAGE,
                body=None,
                content_type=None,
                path=path,
                product=product,
                method=method,
            ) from None
        except requests.ConnectionError:
            delay = _pause(attempt, waited, None) if retryable else None
            if delay is None:
                raise SdkRequestError(
                    status=None,
                    code="transport_error",
                    classification="transport",
                    message=_TRANSPORT_MESSAGE,
                    body=None,
                    content_type=None,
                    path=path,
                    product=product,
                    method=method,
                ) from None
            if delay:
                time.sleep(delay)
            waited += delay
            continue
        except requests.RequestException:
            raise SdkRequestError(
                status=None,
                code="transport_error",
                classification="transport",
                message=_TRANSPORT_MESSAGE,
                body=None,
                content_type=None,
                path=path,
                product=product,
                method=method,
            ) from None

        try:
            return _consume(
                response,
                path,
                attempt,
                waited,
                retryable=retryable,
                product=product,
                method=method,
            )
        except _Retry as retry:
            waited = retry.waited
            continue
        finally:
            response.close()

    raise SdkRequestError(  # pragma: no cover - the loop returns or raises
        status=None,
        code="transport_error",
        classification="transport",
        message="Request failed.",
        body=None,
        content_type=None,
        path=path,
        product=product,
        method=method,
    )


class _Retry(Exception):
    """Internal signal: one bounded wait was scheduled and fits the budget."""

    def __init__(self, waited: float) -> None:
        super().__init__("retry")
        self.waited = waited


def _pause(attempt: int, waited: float, retry_after: float | None) -> float | None:
    """Return an allowed delay, or ``None`` when no further attempt fits."""
    if attempt >= _MAX_ATTEMPTS:
        return None
    if retry_after is not None:
        delay = retry_after
    else:
        delay = _BACKOFF_SECONDS[min(attempt - 1, len(_BACKOFF_SECONDS) - 1)]
    if delay < 0 or waited + delay > _RETRY_BUDGET:
        return None
    return delay


def _send(
    client: ApiClient,
    method: str,
    path: str,
    *,
    params: dict[str, str | int],
    body: dict[str, object] | None,
    accept: str | None = None,
) -> requests.Response:
    """Send one request through the read-only session, without following it.

    ``accept`` overrides the session's JSON ``Accept`` header for one request. A
    binary route serves an image and answers 406 to a request that asks for JSON,
    so a file read must state what it accepts.
    """
    url = f"{client.url.rstrip('/')}{path}"
    headers: dict[str, str] = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if accept is not None:
        headers["Accept"] = accept
    return client._session.request(
        method,
        url,
        params=params or None,
        data=json.dumps(body) if body is not None else None,
        headers=headers or None,
        timeout=_TIMEOUT,
        allow_redirects=False,
        stream=True,
    )


def _consume(
    response: requests.Response,
    path: str,
    attempt: int,
    waited: float,
    *,
    retryable: bool,
    product: str,
    method: str,
) -> tuple[int, object]:
    """Validate status and return the decoded JSON, or schedule one retry."""
    status = response.status_code
    if 300 <= status < 400:
        raise _error(
            response,
            path=path,
            code=f"http_{status}",
            classification="unexpected_redirect",
            message="The server returned a redirect; it was not followed.",
            product=product,
            method=method,
        )
    if status >= 400:
        delay = (
            _pause(attempt, waited, _retry_after(response))
            if retryable and status in _RETRY_STATUSES
            else None
        )
        if delay is not None:
            if delay:
                time.sleep(delay)
            raise _Retry(waited + delay)
        code, classification = _classify(status)
        raise _error(
            response,
            path=path,
            code=code,
            classification=classification,
            message=f"HTTP {status}: request failed.",
            product=product,
            method=method,
        )

    if status == 206:
        # A partial body is never a complete read, even without a Range header.
        raise SdkRequestError(
            status=status,
            code="invalid_response",
            classification="partial_content",
            message="HTTP 206: partial content is not a supported read.",
            body=None,
            content_type=response.headers.get("Content-Type"),
            path=path,
            product=product,
            method=method,
        )

    try:
        payload = _read_limited(response, _JSON_LIMIT)
    except _TooLarge:
        # The success body is already over budget; do not keep reading a
        # diagnostic excerpt from the remainder of that same body.
        raise SdkRequestError(
            status=status,
            code="invalid_response",
            classification="response_too_large",
            message=f"The JSON response exceeds the {_JSON_LIMIT}-byte limit.",
            body=None,
            content_type=response.headers.get("Content-Type"),
            path=path,
            body_truncated=True,
            product=product,
            method=method,
        ) from None
    except AtlaWireError:
        # A truncated or undecodable gzip member: the shared reader already
        # kept the diagnostic generic.
        raise SdkRequestError(
            status=status,
            code="transport_error",
            classification="transport",
            message=_TRANSPORT_MESSAGE,
            body=None,
            content_type=response.headers.get("Content-Type"),
            path=path,
            product=product,
            method=method,
        ) from None
    except requests.RequestException:
        # The status line arrived but the body did not: the request is neither a
        # success nor an HTTP-status failure, so keep the real status and report
        # one sanitized transport error.
        raise SdkRequestError(
            status=status,
            code="transport_error",
            classification="transport",
            message=_TRANSPORT_MESSAGE,
            body=None,
            content_type=response.headers.get("Content-Type"),
            path=path,
            product=product,
            method=method,
        ) from None
    if not payload:
        if status == 204:
            # Documented no-content: the caller decides whether this route
            # allows it. A 200 with an empty body stays an error.
            return status, None
        raise _error(
            response,
            path=path,
            code="invalid_response",
            classification="invalid_response",
            message="The response body is empty; JSON was expected.",
            product=product,
            method=method,
        )
    try:
        return status, _strict_json(payload.decode("utf-8"))
    except UnicodeDecodeError, ValueError, RecursionError:
        body, truncated = _excerpt(payload)
        raise SdkRequestError(
            status=status,
            code="invalid_response",
            classification="invalid_response",
            message="The response body is not valid JSON.",
            body=body,
            content_type=response.headers.get("Content-Type"),
            path=path,
            body_truncated=truncated,
            product=product,
            method=method,
        ) from None


def _excerpt(payload: bytes) -> tuple[str, bool]:
    """Return a bounded diagnostic excerpt of bytes already read."""
    truncated = len(payload) > _BODY_LIMIT
    raw = payload[:_BODY_LIMIT]
    try:
        return raw.decode("utf-8"), truncated
    except UnicodeDecodeError:
        return raw.decode("latin-1"), truncated


class _TooLarge(Exception):
    pass


def _read_limited(response: requests.Response, limit: int) -> bytes:
    """Read content-decoded bytes under ``limit`` and validate a gzip member.

    The shared reader owns the gzip-trailer check, so a truncated member is a
    transport failure instead of a plausible prefix. An oversize body keeps the
    local ``_TooLarge`` signal, which lets the caller classify it without
    matching diagnostic text.
    """
    try:
        return read_encoded_limited(
            response,
            limit=limit,
            message=f"The JSON response exceeds the {limit}-byte limit.",
        )
    except AtlaWireError as exc:
        if exc.category == "transport":
            raise
        raise _TooLarge from None


def _read_excerpt(response: requests.Response) -> tuple[str | None, bool]:
    """Return a bounded diagnostic excerpt and whether the body was cut."""
    chunks: list[bytes] = []
    total = 0
    truncated = False
    try:
        for chunk in response.iter_content(chunk_size=_CHUNK):
            room = _BODY_LIMIT - total
            if room <= 0 or len(chunk) > room:
                chunks.append(chunk[:room])
                truncated = True
                break
            chunks.append(chunk)
            total += len(chunk)
    except requests.RequestException:
        return None, truncated
    try:
        return b"".join(chunks).decode("utf-8"), truncated
    except UnicodeDecodeError:
        return b"".join(chunks).decode("latin-1"), truncated


def _retry_after(response: requests.Response) -> float | None:
    header = response.headers.get("Retry-After")
    if not header:
        return None
    value = header.strip()
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        parsed = parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return max(0.0, (parsed - datetime.now(UTC)).total_seconds())


def _request_token(response: requests.Response) -> tuple[str, ...]:
    """Return the bearer credential this response's request carried, if any.

    The message is hardened against echoing the credential, and this layer has no
    session object, so the value is read back from the prepared request instead
    of being threaded through every call site.
    """
    request = getattr(response, "request", None)
    headers = getattr(request, "headers", None)
    if not isinstance(headers, Mapping):
        return ()
    value = headers.get("Authorization")
    if not isinstance(value, str):
        return ()
    scheme, separator, token = value.partition(" ")
    if not separator or scheme.lower() != "bearer":
        return ()
    stripped = token.strip()
    return (stripped,) if stripped else ()


def _error(
    response: requests.Response,
    *,
    path: str,
    code: str,
    classification: str,
    message: str,
    product: str,
    method: str,
) -> SdkRequestError:
    body, truncated = _read_excerpt(response)
    if not truncated and body is not None and body.endswith("\n"):
        body = body.rstrip("\n")
    reason: str | None = None
    if message == f"HTTP {response.status_code}: request failed." and body is not None:
        # The typed transport records the documented reason for a rejected
        # request; this layer must not be less useful than the one above it.
        # `error_detail` is the shared, redacted parser, so no body text that is
        # not a documented error field survives, and the message stays generic.
        reason = error_detail(body, tokens=_request_token(response)) or None
    return SdkRequestError(
        status=response.status_code,
        code=code,
        classification=classification,
        message=message,
        body=body,
        detail=reason,
        content_type=response.headers.get("Content-Type"),
        path=path,
        body_truncated=truncated,
        product=product,
        method=method,
    )


def _fully_unquoted(path: str) -> str:
    """Decode every percent-encoding layer until the spelling stops changing.

    ``requests`` normalises a URL with ``requote_uri``, which leaves unreserved
    bytes (letters, digits, ``-._~``) literal. ``%61dmin`` therefore reaches the
    server as ``admin`` and encoded ``..`` as a traversal segment. Decoding to a
    fixed point before the route checks mirrors that normalisation for every
    layer, including double encoding. Each changing pass shortens the string, so
    the loop terminates within the original path length.
    """
    decoded = path
    while True:
        next_value = unquote(decoded)
        if next_value == decoded:
            return decoded
        decoded = next_value


def _require_declared_route(
    product: str, method: str, path: str, *, allow_admin: bool
) -> None:
    """Refuse a route the read-only registry does not declare.

    The registry owns the audited product/method/path decision and the
    administrative scope; this facade only applies it to its public entry points.
    The import is local because [atlawire.operations][] imports this module.
    """
    from atlawire.operations import require_declared_route

    require_declared_route(product, method, path, allow_admin=allow_admin)


def _validated_generic_body(
    product: str,
    method: str,
    path: str,
    body: Mapping[str, object] | None,
    *,
    allow_admin: bool,
) -> dict[str, object] | None:
    """Return the body the selected operation declares, or refuse it locally.

    The registry also decides which operation a path means, so a POST body is
    checked against the same contract the named reader enforces. A GET returns
    ``None``; its body was refused by the caller. The import stays local for the
    same reason as [_require_declared_route][].
    """
    from atlawire.operations import validate_generic_body

    return validate_generic_body(product, method, path, body, allow_admin=allow_admin)


def _validate_path(
    path: object,
    *,
    product: str | None = None,
    allow_admin: bool = False,
    admin_segments: bool = True,
) -> None:
    """Refuse an unsafe standard REST path, and optionally an admin segment.

    The registry gate runs the mechanical checks first with
    ``admin_segments=False`` because a registered file route can carry a word
    like ``settings`` in caller data; the registry's scope decides there.
    """
    if (
        not isinstance(path, str)
        or not path.startswith("/rest/")
        or len(path) > _MAX_PATH
        or "//" in path
        or _UNSAFE_PATH.search(path)
    ):
        raise AtlaWireError(
            "Expected a safe standard REST path.",
            category="validation",
            product=_supported_product(product),
        )
    decoded_segments = _fully_unquoted(path).split("/")
    if any(segment in {".", ".."} for segment in decoded_segments):
        raise AtlaWireError(
            "Expected a safe standard REST path.",
            category="validation",
            product=_supported_product(product),
        )
    if (
        admin_segments
        and not allow_admin
        and any(segment in _ADMIN_SEGMENTS for segment in decoded_segments)
    ):
        # The message stays stable and flag-free: `api-get` has no --allow-admin,
        # so suggesting it there would be wrong. The registry uses the same
        # refusal for a registered admin operation whose path has no such segment.
        raise AtlaWireError(
            ADMIN_REFUSED_MESSAGE,
            category="validation",
            product=_supported_product(product),
        )
