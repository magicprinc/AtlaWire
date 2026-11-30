"""Static, audited registry of fixed read-only Atlassian GET operations.

This module is the deliberately small alternative to a generic REST
passthrough. An operation is registered in code with one stable ID, one product,
one exact GET path template, its documented API version, its expected JSON
shape, and the path arguments and typed query fields the server route accepts.
A caller can select only a registered ID, its declared path arguments, and its
declared query fields; it cannot supply a URL, method, headers, body, or
arbitrary query parameters.

Each [read_operation][atlawire.operations.read_operation] call performs exactly
one GET against the configured instance and returns the decoded JSON unchanged.
No pagination is attempted and no completeness is claimed: an array, or a paged
object carrying ``isLastPage``/``nextPageStart``, is the one response the server
sent, not proof that no further page exists. Query parameters are also declared
in the registry, not passed through: unknown names and malformed values are
rejected before a request, and only the validated mapping is handed to Requests
for its single encoding step. Response ``_links`` are data only and are never
followed, including the ``content`` URL of Jira attachment metadata; binary
downloads are intentionally out of scope until a same-origin/redirect contract
exists.

Bitbucket documents a 204 response when a repository is empty and has no default
branch. Only ``bitbucket.repository.default-branch`` treats that documented
empty result as JSON ``null``; a 200 response containing JSON ``null``, empty
JSON, or malformed JSON is still an error, and no other operation accepts 204.

Documented routes:

* Jira Server 8.22.0 REST API 2:
  https://docs.atlassian.com/software/jira/docs/api/REST/8.22.0/
* Bitbucket Server 5.10.0 REST API 1.0:
  https://docs.atlassian.com/bitbucket-server/rest/5.10.0/bitbucket-rest.html
* Confluence Server 6.6.0 REST API:
  https://docs.atlassian.com/atlassian-confluence/REST/6.6.0/
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote

from atlawire.http import (
    SIDE_EFFECT_QUERY,
    AtlaWireError,
    bearer_session,
    get_json_any,
    get_json_array,
    get_json_object,
    get_json_object_allow_no_content,
    normalize_base_url,
)
from atlawire.sdk import ADMIN_REFUSED_MESSAGE
from atlawire.sdk import (
    download_jira_attachment_content as sdk_download_jira_attachment,
)
from atlawire.sdk import download_to_file as sdk_download_to_file
from atlawire.sdk import request_json_with_status as sdk_request_json_with_status

__all__ = [
    "BINARY_MAX_BYTES",
    "CANONICAL_IDS",
    "OperationShapeError",
    "canonical_operations",
    "describe_operation",
    "list_operations",
    "read_binary",
    "read_operation",
]


class OperationShapeError(AtlaWireError):
    """The server response does not match the registered operation shape.

    It is an execution failure, not a caller-input error, so the CLI maps it to
    exit 1 with ``invalid_response`` rather than to a usage error. ``status`` is
    the received HTTP status when it is known.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        product: str | None = None,
        operation: str | None = None,
    ) -> None:
        super().__init__(
            message,
            product=product,
            operation=operation,
            category="upstream",
            http_status=status,
        )
        self.status = status


type ResponseKind = Literal["object", "array", "json", "binary"]
type FieldKind = Literal["string", "integer", "boolean", "object"]
type QueryKind = Literal["string", "integer"]
type BodyKind = Literal["string", "integer", "integer_array", "string_array", "boolean"]

_UNKNOWN_ID = "Unknown operation ID."
_INVALID_ARGUMENTS = "Expected a mapping of registered path arguments."
_INVALID_QUERY = "The query parameters are invalid."
_INVALID_VALUE = "The {name} path argument is invalid."
_BAD_SHAPE = "Unexpected JSON response shape for operation {operation_id}."
_INVALID_TOKEN = "Missing or invalid bearer token."  # noqa: S105
# A path segment is restricted to unreserved ASCII by the per-operation
# patterns. Reject separators, query/fragment markers, pre-encoded bytes, and
# controls first, so a value can never change the fixed route or be decoded
# twice by an intermediary.
_UNSAFE_SEGMENT = re.compile(r"[%/\\?#\x00-\x20\x7f]")
_UNSAFE_QUERY_TEXT = re.compile(r"[\x00-\x20\x7f-\x9f]")
_UNSAFE_QUERY_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_MAX_ARGUMENT_LENGTH = 255
_MAX_WORKLOG_IDS = 1000
# Jira search accepts at most 200 field names in one body; a name is a JQL field
# id such as `summary`, `customfield_10001`, `*all` or `-description`.
_MAX_FIELD_NAMES = 200
_FIELD_NAME = re.compile(r"[A-Za-z0-9_.*-]+")
BINARY_MAX_BYTES = 32 * 1024 * 1024
_BINARY_TARGET = "This operation writes a file; pass an explicit destination."
_NOT_BINARY = "This operation is not a binary read."
_INVALID_BODY = "The request body is invalid."
_MAX_QUERY_INTEGER = 2**31 - 1
# A generated string parameter is an ordinary documented value: bounded, free of
# controls, and allowed to contain the spaces that search terms need.
_MAX_QUERY_TEXT = 2048
_SAFE_QUERY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")
# A generic escape hatch is only acceptable for a route this registry already
# declares: that route has been audited as a read. An unregistered path can be
# any plugin's or any newer server's route, whose GET may change state, and a
# segment name is not proof otherwise. The refusal names the fix, because a
# caller who needs such a route should declare it rather than reach around this.
_UNDECLARED_ROUTE = (
    "This route is not declared in the read-only registry; add it there with "
    "evidence that it only reads."
)
_ADMIN_REFUSED = "This operation is administrative; pass --allow-admin to read it."
_GENERATED_QUERY_NOTE = "Documented by the deployment's own API description (WADL)."

_JIRA_PROJECT_ID_OR_KEY = re.compile(r"(?:[A-Z][A-Z0-9_]*|[1-9][0-9]*)")
_JIRA_ISSUE_ID_OR_KEY = re.compile(r"(?:[A-Z][A-Z0-9_]*-[1-9][0-9]*|[1-9][0-9]*)")
_JIRA_ATTACHMENT_ID = re.compile(r"[1-9][0-9]*")
_BITBUCKET_PROJECT_KEY = re.compile(r"~?[A-Za-z0-9_][A-Za-z0-9_.-]*")
_BITBUCKET_REPOSITORY_SLUG = re.compile(r"[A-Za-z0-9_.-]+")
_CONFLUENCE_SPACE_KEY = re.compile(r"~?[A-Za-z0-9_][A-Za-z0-9_.-]*")
_FROM_REPO_ID = re.compile(r"[1-9][0-9]*")
_FROM_REPO_PROJECT = re.compile(r"~?[A-Za-z0-9_][A-Za-z0-9_.-]*")
_FROM_REPO_SLUG = re.compile(r"[A-Za-z0-9_.-]+")
_PULL_REQUEST_ID = re.compile(r"[1-9][0-9]*")
# A repository file path served from the route. It may contain slashes, so the
# shared argument check permits them; every segment stays inside the generated
# character class, which the manifest uses for the same template.
_RAW_FILE_PATH = re.compile(r"[A-Za-z0-9_.~\-\/]+")
_FULL_COMMIT_ID = re.compile(r"[0-9A-Fa-f]{40}")
_TASK_ID = re.compile(r"[1-9][0-9]*")
_USER_SLUG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_JIRA_COMMENT_ID = re.compile(r"[1-9][0-9]*")
_JIRA_WORKLOG_ID = re.compile(r"[1-9][0-9]*")
_JIRA_ISSUE_LINK_ID = re.compile(r"[1-9][0-9]*")
_CONFLUENCE_CONTENT_ID = re.compile(r"[1-9][0-9]*")
_CONFLUENCE_CONVERSION_TARGET = re.compile(
    r"(?:storage|view|export_view|styled_view|editor2)"
)

# The initial agent-facing surface. These remain ordinary registry entries:
# the legacy read path and its tests are unchanged.
CANONICAL_IDS = frozenset(
    {
        "bitbucket.repository.get",
        "confluence.space.get",
        "jira.project.get",
    }
)

_MANIFEST_PATH = Path(__file__).with_name("manifest.json")
# Query parameters each deployment documents for a registered route, generated
# from its own WADL by tools/build_query_surface.py.
_QUERY_SURFACE_PATH = _MANIFEST_PATH.with_name("query_params.json")
# Administrative and system reads each deployment exposes, generated from its own
# WADL by tools/build_admin_surface.py.
_ADMIN_SURFACE_PATH = _MANIFEST_PATH.with_name("admin_operations.json")

# Selected invocations with synthetic fixture values, in CLI option order.
_EXAMPLE_OPTIONS: dict[str, dict[str, dict[str, object] | str]] = {
    "bitbucket.repository.get": {
        "--params": {"projectKey": "DEMO", "repositorySlug": "example-repository"},
    },
    "bitbucket.repository.raw": {
        "--params": {
            "projectKey": "DEMO",
            "repositorySlug": "example-repository",
            "path": "docs/README.md",
        },
        "--query": {"at": "refs/heads/main"},
        "--out": "demo-readme.md",
    },
    "bitbucket.projects.projectkey.repos.repositoryslug.pull-requests.pullrequestid": {
        "--params": {
            "projectKey": "DEMO",
            "repositorySlug": "example-repository",
            "pullRequestId": "7",
        },
    },
    "confluence.content.id": {"--params": {"id": "12345"}},
    "confluence.search": {
        "--params": {},
        "--query": {"cql": "id = 12345", "limit": 1},
    },
    "confluence.space.get": {"--params": {"spaceKey": "DEMO"}},
    "jira.issue.issueidorkey": {"--params": {"issueIdOrKey": "DEMO-42"}},
    "jira.project.get": {"--params": {"projectIdOrKey": "DEMO"}},
    "jira.search.post": {
        "--params": {},
        "--body": {"jql": "key = DEMO-42", "maxResults": 1, "fields": ["summary"]},
    },
}


@dataclass(frozen=True, slots=True)
class _Field:
    """One required JSON field and the JSON type it must have."""

    name: str
    kind: FieldKind


@dataclass(frozen=True, slots=True)
class _Argument:
    """One accepted path parameter and its local syntax."""

    name: str
    pattern: re.Pattern[str]
    description: str
    # When true the value is a repository-relative path: each segment must
    # match ``pattern``, and segments are encoded individually.
    allow_slash: bool = False


@dataclass(frozen=True, slots=True)
class _QueryField:
    """One explicitly registered query parameter and its local type."""

    name: str
    kind: QueryKind
    required: bool
    description: str
    max_length: int | None = None
    minimum: int | None = None
    maximum: int | None = None
    from_repo: bool = False
    allowed: tuple[str, ...] = ()
    allow_spaces: bool = False
    # Other query fields that must also be present when this one is used.
    depends_on: tuple[str, ...] = ()
    # True when the parameter was merged from the deployment's own WADL rather
    # than written here. The generator reads this to stay idempotent: without it,
    # a second run would treat its own output as a hand-written declaration and
    # silently produce fewer rows.
    generated: bool = False


@dataclass(frozen=True, slots=True)
class _BodyField:
    """One declared JSON body field for a semantic-read POST."""

    name: str
    kind: BodyKind
    required: bool
    description: str
    allowed: tuple[str, ...] = ()
    maximum: int | None = None


@dataclass(frozen=True, slots=True)
class _Operation:
    """One audited fixed read route."""

    id: str
    product: str
    path: str
    description: str
    documented_version: str
    kind: ResponseKind
    required: tuple[_Field, ...]
    item_required: tuple[_Field, ...] = ()
    object_arrays: tuple[str, ...] = ()
    arguments: tuple[_Argument, ...] = ()
    query: tuple[_QueryField, ...] = ()
    query_at_most_one: tuple[str, ...] = ()
    query_at_least_one: tuple[str, ...] = ()
    query_exactly_one: tuple[str, ...] = ()
    null_on_204: bool = False
    method: str = "GET"
    # "read" for the non-administrative surface, "admin" for a route that needs
    # elevated permission or exposes system data. `read` refuses an admin route
    # unless the caller opts in, so nothing administrative is implicit.
    scope: str = "read"
    body: tuple[_BodyField, ...] = ()


_JIRA_VERSION = "Jira Server 8.22.0 REST API 2"
_BITBUCKET_VERSION = "Bitbucket Server 5.10.0 REST API 1.0"
_CONFLUENCE_VERSION = "Confluence Server 6.6.0 REST API"

_COMPARE_QUERY = (
    _QueryField(
        "from",
        "string",
        False,
        "Source commit ID or ref name; Bitbucket uses the default branch when omitted.",
        max_length=_MAX_ARGUMENT_LENGTH,
    ),
    _QueryField(
        "to",
        "string",
        False,
        "Target commit ID or ref name; Bitbucket uses the default branch when omitted.",
        max_length=_MAX_ARGUMENT_LENGTH,
    ),
    _QueryField(
        "fromRepo",
        "string",
        False,
        (
            "Source repository as a positive numeric repository ID or "
            "projectKey/repositorySlug when the source commit is elsewhere."
        ),
        from_repo=True,
    ),
    _QueryField(
        "start",
        "integer",
        False,
        "Zero-based paging start; use the response's nextPageStart for a later page.",
        minimum=0,
        maximum=_MAX_QUERY_INTEGER,
    ),
    _QueryField(
        "limit",
        "integer",
        False,
        "Requested page size; the server may apply a lower hard limit.",
        minimum=1,
        maximum=_MAX_QUERY_INTEGER,
    ),
)

_PAGING_QUERY = (
    _QueryField(
        "start",
        "integer",
        False,
        "Zero-based paging start; use the response's nextPageStart for a later page.",
        minimum=0,
        maximum=_MAX_QUERY_INTEGER,
    ),
    _QueryField(
        "limit",
        "integer",
        False,
        "Requested page size; the server may apply a lower hard limit.",
        minimum=1,
        maximum=_MAX_QUERY_INTEGER,
    ),
)

_PARTICIPANTS_QUERY = (
    _QueryField(
        "direction",
        "string",
        False,
        "Direction relative to the repository: INCOMING or OUTGOING.",
        allowed=("INCOMING", "OUTGOING"),
    ),
    _QueryField(
        "filter",
        "string",
        False,
        "Only users whose username, name, or email contains this value.",
        allow_spaces=True,
    ),
    _QueryField(
        "role",
        "string",
        False,
        "Pull-request role: AUTHOR, REVIEWER, or PARTICIPANT.",
        allowed=("AUTHOR", "REVIEWER", "PARTICIPANT"),
    ),
    *_PAGING_QUERY,
)

_COMMIT_COMMENTS_QUERY = (
    _QueryField(
        "path",
        "string",
        False,
        "Only comments on this repository file path.",
        allow_spaces=True,
    ),
    _QueryField(
        "since",
        "string",
        False,
        "Parent commit or sinceId that anchors the comment range.",
    ),
    *_PAGING_QUERY,
)

_QUERY_EXPAND = _QueryField(
    "expand",
    "string",
    False,
    "Comma-separated expansion names.",
)
_JIRA_PAGING_QUERY = (
    _QueryField(
        "startAt",
        "integer",
        False,
        "Zero-based index of the first result.",
        minimum=0,
        maximum=_MAX_QUERY_INTEGER,
    ),
    _QueryField(
        "maxResults",
        "integer",
        False,
        "Requested page size; the server may apply a lower limit.",
        minimum=1,
        maximum=_MAX_QUERY_INTEGER,
    ),
)
_CONTENT_PAGING_QUERY = (
    _QueryField(
        "start",
        "integer",
        False,
        "Zero-based index of the first result.",
        minimum=0,
        maximum=_MAX_QUERY_INTEGER,
    ),
    _QueryField(
        "limit",
        "integer",
        False,
        "Requested page size; the server may apply a lower limit.",
        minimum=1,
        maximum=_MAX_QUERY_INTEGER,
    ),
)

_OPERATIONS: dict[str, _Operation] = {
    operation.id: operation
    for operation in (
        _Operation(
            id="jira.attachment.content",
            product="jira",
            path="/rest/api/2/attachment/{id}/content",
            description=(
                "Download one Jira attachment's content to an explicit destination. "
                "If the versioned content route answers 404, one metadata read may "
                "locate the same-origin file the server advertises."
            ),
            documented_version=_JIRA_VERSION,
            kind="binary",
            required=(),
            arguments=(
                _Argument(
                    "id",
                    _JIRA_ATTACHMENT_ID,
                    "Positive decimal Jira attachment ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.attachment.expand.raw",
            product="jira",
            path="/rest/api/2/attachment/{id}/expand/raw",
            description=(
                "Read the raw expanded content of one Jira attachment; writes "
                "bytes to an explicit destination."
            ),
            documented_version=_JIRA_VERSION,
            kind="binary",
            required=(),
            arguments=(
                _Argument(
                    "id",
                    _JIRA_ATTACHMENT_ID,
                    "Positive decimal Jira attachment ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.avatar.system",
            product="jira",
            path="/rest/api/2/avatar/{type}/system",
            description="Read one system avatar image as bytes.",
            documented_version=_JIRA_VERSION,
            kind="binary",
            required=(),
            arguments=(
                _Argument(
                    "type",
                    re.compile(r"(?:project|user)"),
                    "Avatar type: project or user.",
                ),
            ),
        ),
        _Operation(
            id="bitbucket.hooks.avatar",
            product="bitbucket",
            path="/rest/api/1.0/hooks/{hookKey}/avatar",
            description="Read one Bitbucket hook avatar image as bytes.",
            documented_version=_BITBUCKET_VERSION,
            kind="binary",
            required=(),
            arguments=(
                _Argument(
                    "hookKey",
                    re.compile(r"[A-Za-z0-9._-]+"),
                    "Bitbucket hook key.",
                ),
            ),
        ),
        _Operation(
            id="bitbucket.project.avatar",
            product="bitbucket",
            path="/rest/api/1.0/projects/{projectKey}/avatar.png",
            description="Read one Bitbucket project avatar image as bytes.",
            documented_version=_BITBUCKET_VERSION,
            kind="binary",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
            ),
        ),
        _Operation(
            id="bitbucket.repository.archive",
            product="bitbucket",
            path=("/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}/archive"),
            description=("Download a repository archive to an explicit destination."),
            documented_version=_BITBUCKET_VERSION,
            kind="binary",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    "Bitbucket project key.",
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
            ),
        ),
        _Operation(
            id="bitbucket.repository.raw",
            product="bitbucket",
            path=(
                "/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}"
                "/raw/{path:.*}"
            ),
            description="Download one repository file at a revision as raw bytes.",
            documented_version=_BITBUCKET_VERSION,
            kind="binary",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    "Bitbucket project key.",
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
                # The server reads the file path from the route, not from a query
                # parameter: `/raw` alone answers 400 "The parameter 'path' is
                # required", while `/raw/dir/file` serves the file.
                _Argument(
                    "path",
                    _RAW_FILE_PATH,
                    "Repository file path, which may contain slashes.",
                    allow_slash=True,
                ),
            ),
        ),
        _Operation(
            id="jira.search.post",
            product="jira",
            path="/rest/api/2/search",
            description=(
                "Search Jira issues with JQL through the documented read-only "
                "POST; does not change any issue."
            ),
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
            method="POST",
            body=(
                _BodyField(
                    "jql",
                    "string",
                    True,
                    "JQL query text; the server evaluates it as a search.",
                ),
                _BodyField(
                    "startAt",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _BodyField(
                    "maxResults",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _BodyField(
                    "fields",
                    "string_array",
                    False,
                    "Issue field names to return, such as summary or customfield_10001.",
                ),
                _BodyField(
                    "validateQuery",
                    "boolean",
                    False,
                    "Ask Jira to validate the JQL before answering.",
                ),
            ),
        ),
        _Operation(
            id="jira.worklog.list",
            product="jira",
            path="/rest/api/2/worklog/list",
            description="List worklogs for up to 1000 worklog IDs in one read.",
            documented_version=_JIRA_VERSION,
            kind="array",
            required=(),
            method="POST",
            body=(
                _BodyField(
                    "ids",
                    "integer_array",
                    True,
                    "Worklog IDs whose entries are returned (at most 1000).",
                ),
            ),
        ),
        _Operation(
            id="confluence.content.convert",
            product="confluence",
            path="/rest/api/contentbody/convert/{to}",
            description=(
                "Convert stored content to another representation; returns "
                "the converted text and does not modify the content."
            ),
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            method="POST",
            arguments=(
                _Argument(
                    "to",
                    _CONFLUENCE_CONVERSION_TARGET,
                    "Target representation.",
                ),
            ),
            body=(
                _BodyField(
                    "value",
                    "string",
                    True,
                    "Content to convert.",
                ),
                _BodyField(
                    "representation",
                    "string",
                    True,
                    "Representation of value.",
                    allowed=(
                        "storage",
                        "view",
                        "export_view",
                        "styled_view",
                        "editor2",
                    ),
                ),
            ),
        ),
        _Operation(
            id="bitbucket.project.get",
            product="bitbucket",
            path="/rest/api/1.0/projects/{projectKey}",
            description="Get one Bitbucket project by key.",
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
            ),
        ),
        _Operation(
            id="bitbucket.repository.compare-changes",
            product="bitbucket",
            path=(
                "/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}"
                "/compare/changes"
            ),
            description=(
                "Get one page of file changes available from one Bitbucket "
                "commit but not another."
            ),
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
            ),
            query=_COMPARE_QUERY,
        ),
        _Operation(
            id="bitbucket.repository.compare-commits",
            product="bitbucket",
            path=(
                "/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}"
                "/compare/commits"
            ),
            description=(
                "Get one page of commits accessible from one Bitbucket commit "
                "but not another."
            ),
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
            ),
            query=_COMPARE_QUERY,
        ),
        _Operation(
            id="bitbucket.repository.commit-comments",
            product="bitbucket",
            path=(
                "/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}"
                "/commits/{commitId}/comments"
            ),
            description="Get one page of comments on a Bitbucket commit.",
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
                _Argument(
                    "commitId",
                    _FULL_COMMIT_ID,
                    "Full 40-character Bitbucket commit ID.",
                ),
            ),
            query=_COMMIT_COMMENTS_QUERY,
        ),
        _Operation(
            id="bitbucket.repository.forks",
            product="bitbucket",
            path=("/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}/forks"),
            description="Get one page of direct forks of a Bitbucket repository.",
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
            ),
            query=_PAGING_QUERY,
        ),
        _Operation(
            id="bitbucket.repository.participants",
            product="bitbucket",
            path=(
                "/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}"
                "/participants"
            ),
            description=(
                "Get one page of pull-request participants for a Bitbucket repository."
            ),
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
            ),
            query=_PARTICIPANTS_QUERY,
        ),
        _Operation(
            id="bitbucket.repository.pull-request-activity",
            product="bitbucket",
            path=(
                "/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}"
                "/pull-requests/{pullRequestId}/activities"
            ),
            description="Get one page of activity for a Bitbucket pull request.",
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
                _Argument(
                    "pullRequestId",
                    _PULL_REQUEST_ID,
                    "Positive numeric Bitbucket pull-request ID.",
                ),
            ),
            query=_PAGING_QUERY,
        ),
        _Operation(
            id="bitbucket.repository.related",
            product="bitbucket",
            path=("/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}/related"),
            description=(
                "Get one page of repositories related to a Bitbucket repository."
            ),
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
            ),
            query=_PAGING_QUERY,
        ),
        _Operation(
            id="bitbucket.profile.recent-repositories",
            product="bitbucket",
            path="/rest/api/1.0/profile/recent/repos",
            description=(
                "List one page of repositories recently accessed by the "
                "authenticated Bitbucket user."
            ),
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            query=_PAGING_QUERY,
        ),
        _Operation(
            id="bitbucket.task.get",
            product="bitbucket",
            path="/rest/api/1.0/tasks/{taskId}",
            description=("Get one Bitbucket task visible to the authenticated user."),
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "taskId",
                    _TASK_ID,
                    "Positive numeric Bitbucket task ID.",
                ),
            ),
        ),
        _Operation(
            id="bitbucket.user.get",
            product="bitbucket",
            path="/rest/api/1.0/users/{userSlug}",
            description="Get one Bitbucket user by slug.",
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "userSlug",
                    _USER_SLUG,
                    "Bitbucket user slug.",
                ),
            ),
        ),
        _Operation(
            id="bitbucket.users.list",
            product="bitbucket",
            path="/rest/api/1.0/users",
            description=(
                "List one page of Bitbucket users visible to the authenticated user."
            ),
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            query=_PAGING_QUERY,
        ),
        _Operation(
            id="bitbucket.repository.default-branch",
            product="bitbucket",
            path=(
                "/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}"
                "/branches/default"
            ),
            description="Get a Bitbucket repository's configured default branch.",
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            null_on_204=True,
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
            ),
        ),
        _Operation(
            id="bitbucket.repository.get",
            product="bitbucket",
            path="/rest/api/1.0/projects/{projectKey}/repos/{repositorySlug}",
            description=(
                "Get one Bitbucket repository by project key and repository slug."
            ),
            documented_version=_BITBUCKET_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectKey",
                    _BITBUCKET_PROJECT_KEY,
                    (
                        "Bitbucket project key, optionally prefixed with ~ "
                        "for a personal project."
                    ),
                ),
                _Argument(
                    "repositorySlug",
                    _BITBUCKET_REPOSITORY_SLUG,
                    "Bitbucket repository slug.",
                ),
            ),
        ),
        _Operation(
            id="confluence.space.get",
            product="confluence",
            path="/rest/api/space/{spaceKey}",
            description="Get one Confluence space by key.",
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "spaceKey",
                    _CONFLUENCE_SPACE_KEY,
                    (
                        "Confluence space key, optionally prefixed with ~ "
                        "for a personal space."
                    ),
                ),
            ),
        ),
        _Operation(
            id="jira.attachment.get",
            product="jira",
            path="/rest/api/2/attachment/{id}",
            description=(
                "Get Jira attachment metadata without downloading its content."
            ),
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(_Field("size", "integer"),),
            arguments=(
                _Argument(
                    "id",
                    _JIRA_ATTACHMENT_ID,
                    "Positive decimal Jira attachment ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.issue.votes",
            product="jira",
            path="/rest/api/2/issue/{issueIdOrKey}/votes",
            description="Get the votes on one Jira issue.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(_Field("votes", "integer"), _Field("hasVoted", "boolean")),
            object_arrays=("voters",),
            arguments=(
                _Argument(
                    "issueIdOrKey",
                    _JIRA_ISSUE_ID_OR_KEY,
                    "Jira issue key or positive numeric issue ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.issue.watchers",
            product="jira",
            path="/rest/api/2/issue/{issueIdOrKey}/watchers",
            description="Get the watchers of one Jira issue.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(_Field("watchCount", "integer"),),
            object_arrays=("watchers",),
            arguments=(
                _Argument(
                    "issueIdOrKey",
                    _JIRA_ISSUE_ID_OR_KEY,
                    "Jira issue key or positive numeric issue ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.project.components",
            product="jira",
            path="/rest/api/2/project/{projectIdOrKey}/components",
            description="List a Jira project's components.",
            documented_version=_JIRA_VERSION,
            kind="array",
            required=(),
            item_required=(_Field("isAssigneeTypeValid", "boolean"),),
            arguments=(
                _Argument(
                    "projectIdOrKey",
                    _JIRA_PROJECT_ID_OR_KEY,
                    "Jira project key or positive numeric project ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.project.get",
            product="jira",
            path="/rest/api/2/project/{projectIdOrKey}",
            description="Get one Jira project by key or numeric ID.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectIdOrKey",
                    _JIRA_PROJECT_ID_OR_KEY,
                    "Jira project key or positive numeric project ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.project.versions",
            product="jira",
            path="/rest/api/2/project/{projectIdOrKey}/versions",
            description="List a Jira project's versions.",
            documented_version=_JIRA_VERSION,
            kind="array",
            required=(),
            item_required=(),
            arguments=(
                _Argument(
                    "projectIdOrKey",
                    _JIRA_PROJECT_ID_OR_KEY,
                    "Jira project key or positive numeric project ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.mypermissions.get",
            product="jira",
            path="/rest/api/2/mypermissions",
            description="Get the authenticated Jira user's permissions, optionally scoped to one project or issue.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
            query=(
                _QueryField("projectKey", "string", False, "Project key scope."),
                _QueryField(
                    "projectId",
                    "integer",
                    False,
                    "Project ID scope.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField("issueKey", "string", False, "Issue key scope."),
                _QueryField(
                    "issueId",
                    "integer",
                    False,
                    "Issue ID scope.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
            ),
            query_at_most_one=("projectKey", "projectId", "issueKey", "issueId"),
        ),
        _Operation(
            id="jira.user.get",
            product="jira",
            path="/rest/api/2/user",
            description="Get one Jira user by username or user key.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(_Field("active", "boolean"),),
            query=(
                _QueryField("username", "string", False, "Jira username."),
                _QueryField("key", "string", False, "Jira user key."),
            ),
            query_at_least_one=("username", "key"),
        ),
        _Operation(
            id="jira.user.assignable-search",
            product="jira",
            path="/rest/api/2/user/assignable/search",
            description="List one page of users assignable to a Jira project or issue.",
            documented_version=_JIRA_VERSION,
            kind="array",
            required=(),
            item_required=(_Field("active", "boolean"),),
            query=(
                _QueryField("username", "string", False, "Username search text."),
                _QueryField(
                    "project",
                    "string",
                    False,
                    "Jira project key for create-mode assignment.",
                ),
                _QueryField(
                    "issueKey",
                    "string",
                    False,
                    "Jira issue key for edit-mode assignment.",
                ),
                _QueryField(
                    "startAt",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "maxResults",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "actionDescriptorId",
                    "integer",
                    False,
                    "Jira action descriptor ID.",
                    depends_on=("issueKey",),
                ),
            ),
            query_at_least_one=("project", "issueKey"),
        ),
        _Operation(
            id="jira.field.list",
            product="jira",
            path="/rest/api/2/field",
            description="List all Jira fields visible to the authenticated user.",
            documented_version=_JIRA_VERSION,
            kind="array",
            required=(),
        ),
        _Operation(
            id="jira.project.statuses",
            product="jira",
            path="/rest/api/2/project/{projectIdOrKey}/statuses",
            description="List Jira issue types and their valid statuses for a project.",
            documented_version=_JIRA_VERSION,
            kind="array",
            required=(),
            item_required=(_Field("subtask", "boolean"),),
            arguments=(
                _Argument(
                    "projectIdOrKey",
                    _JIRA_PROJECT_ID_OR_KEY,
                    "Jira project key or positive numeric project ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.project.roles",
            product="jira",
            path="/rest/api/2/project/{projectIdOrKey}/role",
            description="List Jira project role names and detail URLs.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "projectIdOrKey",
                    _JIRA_PROJECT_ID_OR_KEY,
                    "Jira project key or positive numeric project ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.issue.comment.get",
            product="jira",
            path="/rest/api/2/issue/{issueIdOrKey}/comment/{id}",
            description="Get one comment on a Jira issue.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "issueIdOrKey",
                    _JIRA_ISSUE_ID_OR_KEY,
                    "Jira issue key or positive numeric issue ID.",
                ),
                _Argument(
                    "id",
                    _JIRA_COMMENT_ID,
                    "Positive numeric Jira comment ID.",
                ),
            ),
            query=(
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
            ),
        ),
        _Operation(
            id="jira.issue.worklog.get",
            product="jira",
            path="/rest/api/2/issue/{issueIdOrKey}/worklog/{id}",
            description="Get one worklog entry for a Jira issue.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "issueIdOrKey",
                    _JIRA_ISSUE_ID_OR_KEY,
                    "Jira issue key or positive numeric issue ID.",
                ),
                _Argument(
                    "id",
                    _JIRA_WORKLOG_ID,
                    "Positive numeric Jira worklog ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.issue-link.get",
            product="jira",
            path="/rest/api/2/issueLink/{linkId}",
            description="Get one Jira issue link by ID.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "linkId",
                    _JIRA_ISSUE_LINK_ID,
                    "Positive numeric Jira issue link ID.",
                ),
            ),
        ),
        _Operation(
            id="jira.filter.favourites",
            product="jira",
            path="/rest/api/2/filter/favourite",
            description="List the authenticated Jira user's favourite filters.",
            documented_version=_JIRA_VERSION,
            kind="array",
            required=(),
            query=(
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
            ),
        ),
        _Operation(
            id="jira.jql.autocomplete",
            product="jira",
            path="/rest/api/2/jql/autocompletedata",
            description="Get Jira JQL autocomplete field, function, and word data.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
        ),
        _Operation(
            id="jira.dashboard.list",
            product="jira",
            path="/rest/api/2/dashboard",
            description="List one page of Jira dashboards visible to the user.",
            documented_version=_JIRA_VERSION,
            kind="object",
            required=(),
            query=(
                _QueryField(
                    "filter", "string", False, "Known filter values: favourite or my."
                ),
                _QueryField(
                    "startAt",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "maxResults",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
            ),
        ),
        _Operation(
            id="confluence.content.by-title",
            product="confluence",
            path="/rest/api/content",
            description="Find Confluence pages by exact title, optionally in a space.",
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            query=(
                _QueryField(
                    "title",
                    "string",
                    True,
                    "Exact Confluence page title.",
                    allow_spaces=True,
                ),
                _QueryField("spaceKey", "string", False, "Confluence space key."),
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
                _QueryField(
                    "start",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "limit",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
            ),
        ),
        _Operation(
            id="confluence.content.search",
            product="confluence",
            path="/rest/api/content/search",
            description="Search Confluence content with one CQL expression.",
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            query=(
                _QueryField(
                    "cql", "string", True, "Confluence CQL query.", allow_spaces=True
                ),
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
                _QueryField(
                    "start",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "limit",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
            ),
        ),
        _Operation(
            id="confluence.space.content",
            product="confluence",
            path="/rest/api/space/{spaceKey}/content",
            description="List one page of content in a Confluence space.",
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "spaceKey",
                    _CONFLUENCE_SPACE_KEY,
                    "Confluence space key, optionally prefixed with ~ for a personal space.",
                ),
            ),
            query=(
                _QueryField(
                    "depth",
                    "string",
                    False,
                    "Content depth: all or root.",
                    allowed=("all", "root"),
                ),
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
                _QueryField(
                    "start",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "limit",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
            ),
        ),
        _Operation(
            id="confluence.content.properties",
            product="confluence",
            path="/rest/api/content/{id}/property",
            description="List one page of Confluence content property entries.",
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "id",
                    _CONFLUENCE_CONTENT_ID,
                    "Positive numeric Confluence content ID.",
                ),
            ),
            query=(
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
                _QueryField(
                    "start",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "limit",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
            ),
        ),
        _Operation(
            id="confluence.content.attachments",
            product="confluence",
            path="/rest/api/content/{id}/child/attachment",
            description="List one page of Confluence attachments on content.",
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "id",
                    _CONFLUENCE_CONTENT_ID,
                    "Positive numeric Confluence content ID.",
                ),
            ),
            query=(
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
                _QueryField(
                    "start",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "limit",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "filename",
                    "string",
                    False,
                    "Only attachments with this exact filename.",
                    allow_spaces=True,
                ),
                _QueryField(
                    "mediaType",
                    "string",
                    False,
                    "Only attachments with this media type.",
                ),
            ),
        ),
        _Operation(
            id="confluence.content.children",
            product="confluence",
            path="/rest/api/content/{id}/child",
            description="Get one page of direct Confluence content children.",
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            arguments=(
                _Argument(
                    "id",
                    _CONFLUENCE_CONTENT_ID,
                    "Positive numeric Confluence content ID.",
                ),
            ),
            query=(
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
                _QueryField(
                    "parentVersion",
                    "integer",
                    False,
                    "Content version whose children are requested.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "start",
                    "integer",
                    False,
                    "Zero-based index of the first result.",
                    minimum=0,
                    maximum=_MAX_QUERY_INTEGER,
                ),
                _QueryField(
                    "limit",
                    "integer",
                    False,
                    "Requested page size; the server may apply a lower limit.",
                    minimum=1,
                    maximum=_MAX_QUERY_INTEGER,
                ),
            ),
        ),
        _Operation(
            id="confluence.user.get",
            product="confluence",
            path="/rest/api/user",
            description="Get one Confluence user by key or username.",
            documented_version=_CONFLUENCE_VERSION,
            kind="object",
            required=(),
            query=(
                _QueryField("key", "string", False, "Confluence user key."),
                _QueryField("username", "string", False, "Confluence username."),
                _QueryField(
                    "expand", "string", False, "Comma-separated expansion names."
                ),
            ),
            query_exactly_one=("key", "username"),
        ),
    )
}


def _manifest_entries() -> list[dict[str, object]]:
    """Load the generated read manifest; a broken package is a fatal error.

    Falling back to an empty list would silently shrink the advertised registry
    from 202 operations to the hand-written remainder, so a missing or malformed
    packaged manifest is reported instead.
    """
    try:
        document = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
    except OSError, ValueError:
        raise AtlaWireError(
            "The packaged read manifest is missing or invalid.",
            category="validation",
        ) from None
    entries = document.get("operations") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise AtlaWireError(
            "The packaged read manifest is missing or invalid.",
            category="validation",
        ) from None
    return entries


def _manifest_operation(entry: dict[str, object]) -> _Operation | None:
    """Convert one manifest row into a registry operation, or skip it."""
    operation_id = entry.get("id")
    product = entry.get("product")
    method = entry.get("method")
    path = entry.get("path")
    if (
        not isinstance(operation_id, str)
        or product not in {"jira", "confluence", "bitbucket"}
        or method not in {"GET", "POST"}
        or not isinstance(path, str)
        or not path.startswith("/rest/")
    ):
        return None
    raw_arguments = entry.get("arguments")
    if not isinstance(raw_arguments, list):
        return None
    arguments: list[_Argument] = []
    for raw in raw_arguments:
        if not isinstance(raw, dict):
            return None
        name = raw.get("name")
        pattern = raw.get("pattern")
        description = raw.get("description", "")
        if not isinstance(name, str) or not isinstance(pattern, str):
            return None
        try:
            compiled = re.compile(pattern)
        except re.error:
            return None
        arguments.append(
            _Argument(
                name,
                compiled,
                str(description),
                allow_slash=bool(raw.get("allow_slash")),
            )
        )
    kind = entry.get("kind", "json")
    if kind not in {"json", "object", "array"}:
        return None
    return _Operation(
        id=operation_id,
        product=str(product),
        path=path,
        description=str(entry.get("description", "Read one endpoint.")),
        documented_version=str(entry.get("documented_version", "")),
        kind=cast(ResponseKind, kind),
        required=(),
        arguments=tuple(arguments),
        method=str(method),
    )


def _install_manifest_operations() -> int:
    """Merge generated routes that are not already hand-written."""
    routes = {(op.product, op.method, op.path) for op in _OPERATIONS.values()}
    added = 0
    for entry in _manifest_entries():
        operation = _manifest_operation(entry)
        if operation is None or operation.id in _OPERATIONS:
            continue
        key = (operation.product, operation.method, operation.path)
        if key in routes:
            continue
        _OPERATIONS[operation.id] = operation
        routes.add(key)
        added += 1
    return added


def _query_surface() -> dict[str, object]:
    """Load the packaged query surface; a broken package is a fatal error.

    Silently returning an empty mapping would shrink every advertised parameter
    list back to the hand-written subset without saying so, which is the failure
    this file exists to prevent.
    """
    try:
        document = json.loads(_QUERY_SURFACE_PATH.read_text(encoding="utf-8"))
    except OSError, ValueError:
        raise AtlaWireError(
            "The packaged query surface is missing or invalid.",
            category="validation",
        ) from None
    operations = document.get("operations") if isinstance(document, dict) else None
    if not isinstance(operations, dict):
        raise AtlaWireError(
            "The packaged query surface is missing or invalid.",
            category="validation",
        ) from None
    return operations


def _documented_field(name: object, kind: object) -> _QueryField | None:
    """Build one generated query field, or ``None`` when the row is malformed."""
    if not isinstance(name, str) or not name or len(name) > 64:
        return None
    if not _SAFE_QUERY_NAME.fullmatch(name):
        return None
    if kind not in {"integer", "string"}:
        return None
    if kind == "integer":
        # The server's own default may be negative (diffs default to -1), so no
        # lower bound is imposed here; the server owns that rule.
        return _QueryField(
            name,
            "integer",
            False,
            _GENERATED_QUERY_NOTE,
            maximum=_MAX_QUERY_INTEGER,
            generated=True,
        )
    return _QueryField(
        name,
        "string",
        False,
        _GENERATED_QUERY_NOTE,
        max_length=_MAX_QUERY_TEXT,
        allow_spaces=True,
        generated=True,
    )


def _install_documented_query() -> int:
    """Add every server-documented query parameter a route does not declare.

    A hand-written declaration always wins: it can carry constraints the WADL
    does not state (an enum, a path-shaped value, "one of these" rules), and a
    generated row must never loosen one.
    """
    added = 0
    for operation_id, rows in _query_surface().items():
        operation = (
            _OPERATIONS.get(operation_id) if isinstance(operation_id, str) else None
        )
        if operation is None or not isinstance(rows, list):
            continue
        known = {field.name for field in operation.query}
        extra: list[_QueryField] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            field = _documented_field(row.get("name"), row.get("type"))
            if field is None or field.name in known:
                continue
            known.add(field.name)
            extra.append(field)
        if extra:
            _OPERATIONS[operation.id] = replace(
                operation, query=operation.query + tuple(extra)
            )
            added += len(extra)
    return added


def _admin_surface() -> dict[str, object]:
    """Load the packaged admin surface; a broken package is a fatal error."""
    try:
        document = json.loads(_ADMIN_SURFACE_PATH.read_text(encoding="utf-8"))
    except OSError, ValueError:
        raise AtlaWireError(
            "The packaged admin surface is missing or invalid.",
            category="validation",
        ) from None
    if not isinstance(document, dict) or not isinstance(
        document.get("operations"), list
    ):
        raise AtlaWireError(
            "The packaged admin surface is missing or invalid.",
            category="validation",
        )
    return document


def _admin_operation(row: Mapping[str, object]) -> _Operation | None:
    """Build one admin operation, or ``None`` when the row is malformed."""
    operation_id = row.get("id")
    product = row.get("product")
    path = row.get("path")
    method = row.get("method")
    if (
        not isinstance(operation_id, str)
        or product not in wadl_products()
        or method != "GET"
        or not isinstance(path, str)
        or not path.startswith("/rest/")
    ):
        return None
    arguments: list[_Argument] = []
    raw_arguments = row.get("arguments")
    if raw_arguments is not None and not isinstance(raw_arguments, list):
        return None
    for raw in raw_arguments or []:
        if not isinstance(raw, dict):
            return None
        name = raw.get("name")
        pattern = raw.get("pattern")
        if not isinstance(name, str) or not isinstance(pattern, str):
            return None
        try:
            compiled = re.compile(pattern)
        except re.error:
            return None
        arguments.append(
            _Argument(
                name,
                compiled,
                str(raw.get("description") or f"Path value for {name}."),
                bool(raw.get("allow_slash")),
            )
        )
    query: list[_QueryField] = []
    raw_query = row.get("query")
    if raw_query is not None and not isinstance(raw_query, list):
        return None
    for raw in raw_query or []:
        if not isinstance(raw, dict):
            continue
        field = _documented_field(raw.get("name"), raw.get("type"))
        if field is not None:
            query.append(field)
    return _Operation(
        id=operation_id,
        product=str(product),
        path=path,
        description=str(row.get("description") or "Administrative read."),
        documented_version=str(row.get("documented_version") or ""),
        kind="json",
        required=(),
        arguments=tuple(arguments),
        query=tuple(query),
        scope="admin",
    )


def wadl_products() -> frozenset[str]:
    """Return the products this registry serves."""
    return frozenset({"jira", "confluence", "bitbucket"})


def _install_admin_operations() -> int:
    """Merge the generated admin reads; a route we already serve is skipped."""
    routes = {(op.product, op.method, op.path) for op in _OPERATIONS.values()}
    added = 0
    for row in _admin_surface()["operations"]:  # type: ignore[union-attr]
        if not isinstance(row, dict):
            continue
        operation = _admin_operation(row)
        if operation is None or operation.id in _OPERATIONS:
            continue
        key = (operation.product, operation.method, operation.path)
        if key in routes:
            continue
        _OPERATIONS[operation.id] = operation
        routes.add(key)
        added += 1
    return added


# Parameters a live deployment refuses to answer without, and the exclusion rules
# it enforces. Neither can come from the WADL: it carries no `required` attribute
# at all, so every generated field is optional, and it states no "one of these"
# rule. Recorded once here, after every installer, so a route from the manifest or
# from the admin surface is covered as well as a hand-written one.
_CONFIRMED_REQUIRED: dict[str, tuple[str, ...]] = {
    "bitbucket.admin.groups.more-members": ("context",),
    "bitbucket.admin.groups.more-non-members": ("context",),
    "bitbucket.admin.users.more-members": ("context",),
    "bitbucket.admin.users.more-non-members": ("context",),
    "bitbucket.projects.projectkey.repos.repositoryslug.changes": ("until",),
    "bitbucket.projects.projectkey.repos.repositoryslug.diff.path": ("until",),
    "bitbucket.projects.projectkey.repos.repositoryslug"
    ".pull-requests.pullrequestid.comments": ("path",),
    "bitbucket.repository.commit-comments": ("path",),
    "confluence.search": ("cql",),
}
# The deployment answers 400 "Only one query param of key or username is required"
# when both are sent, so exactly one of them is mandatory.
_CONFIRMED_EXACTLY_ONE: dict[str, tuple[str, ...]] = {
    "confluence.user.memberof": ("key", "username"),
}
_CONFIRMED_FIELD_NOTE = (
    "Required by the deployment; it answers a request without this parameter with 400."
)


def _apply_confirmed_query() -> int:
    """Mark the parameters this deployment enforces as required.

    A field the registry does not declare at all is added: a route nobody can call
    because its mandatory parameter is unknown is not usable, and silently
    omitting it would hide that. Existing fields keep their position, so the
    advertised order does not change.
    """
    changed = 0
    for operation_id, names in _CONFIRMED_REQUIRED.items():
        operation = _OPERATIONS.get(operation_id)
        if operation is None:
            continue
        present = {field.name for field in operation.query}
        query = tuple(
            replace(field, required=True) if field.name in names else field
            for field in operation.query
        )
        added = tuple(
            _QueryField(
                name,
                "string",
                True,
                _CONFIRMED_FIELD_NOTE,
                max_length=_MAX_QUERY_TEXT,
                allow_spaces=True,
            )
            for name in names
            if name not in present
        )
        _OPERATIONS[operation_id] = replace(operation, query=query + added)
        changed += 1
    for operation_id, names in _CONFIRMED_EXACTLY_ONE.items():
        operation = _OPERATIONS.get(operation_id)
        if operation is None:
            continue
        _OPERATIONS[operation_id] = replace(operation, query_exactly_one=names)
        changed += 1
    return changed


_install_manifest_operations()
_install_documented_query()
_install_admin_operations()
_apply_confirmed_query()


def list_operations() -> list[dict[str, object]]:
    """Describe every registered operation without reading any credential.

    The result is a fresh, JSON-serializable list sorted by stable operation ID.
    Each entry exposes the product, fixed GET path, one-line description,
    documented version, expected JSON shape, accepted path arguments, and
    declared typed query fields. ``query_documented`` is ``True`` when at least
    one query field is declared and ``None`` when none is: ``None`` means the
    route's query surface has not been reconciled with the versioned reference
    yet, so it is neither a promise that parameters exist nor proof that the
    route takes none. A ``False`` would mean verified as parameter-free, and no
    operation carries that verdict yet. Either way ``read`` rejects every query
    value for such an operation, so an ad-hoc documented parameter has to go
    through ``api-get``.
    """
    return [_describe(_OPERATIONS[key]) for key in sorted(_OPERATIONS)]


def _describe(operation: _Operation) -> dict[str, object]:
    return {
        "id": operation.id,
        "product": operation.product,
        "method": operation.method,
        "path": operation.path,
        "description": operation.description,
        "documented_version": operation.documented_version,
        "scope": operation.scope,
        "response": {
            "kind": operation.kind,
            "required": [_field(field) for field in operation.required],
            "items_required": [_field(field) for field in operation.item_required],
            "optional_object_arrays": list(operation.object_arrays),
            "null_on_204": operation.null_on_204,
        },
        "arguments": [
            {
                "name": argument.name,
                "type": "string",
                "pattern": argument.pattern.pattern,
                "max_length": _MAX_ARGUMENT_LENGTH,
                "allow_slash": argument.allow_slash,
                "description": argument.description,
            }
            for argument in operation.arguments
        ],
        "query_rules": {
            "at_most_one": list(operation.query_at_most_one),
            "at_least_one": list(operation.query_at_least_one),
            "exactly_one": list(operation.query_exactly_one),
        },
        "body": [
            {
                "name": field.name,
                "type": field.kind,
                "required": field.required,
                "description": field.description,
                "enum": list(field.allowed),
                "maximum": field.maximum,
            }
            for field in operation.body
        ],
        "query": [
            {
                "name": field.name,
                "type": field.kind,
                "required": field.required,
                "description": field.description,
                "max_length": field.max_length,
                "minimum": field.minimum,
                "maximum": field.maximum,
                "format": (
                    "repository-id-or-project-key/repository-slug"
                    if field.from_repo
                    else None
                ),
                "enum": list(field.allowed),
                "source": "server-wadl" if field.generated else "atlawire",
            }
            for field in operation.query
        ],
        "query_documented": True if operation.query else None,
    }


def _field(field: _Field) -> dict[str, str]:
    return {"name": field.name, "type": field.kind}


def _command(operation: _Operation) -> list[str]:
    """Return the canonical CLI words for one registered operation."""
    return ["atlawire", "read", operation.id]


def _example(operation: _Operation) -> dict[str, object]:
    """Show a synthetic example when one is maintained for this operation."""
    options = _EXAMPLE_OPTIONS.get(operation.id)
    if options is None:
        return {
            "note": (
                "Use --params for path arguments, --query and --body for "
                "declared inputs, and --out for a binary response."
            )
        }
    argv = _command(operation)
    for flag, value in options.items():
        encoded = (
            value
            if isinstance(value, str)
            else json.dumps(value, separators=(",", ":"))
        )
        argv.extend((flag, encoded))
    return {"argv": argv}


def describe_operation(operation_id: object) -> dict[str, object]:
    """Return one operation's full offline description.

    Raises [AtlaWireError][atlawire.http.AtlaWireError] for an unknown ID so a
    caller can map it without echoing the submitted value.
    """
    operation = _operation(operation_id)
    described = _describe(operation)
    described["command"] = _command(operation)
    described["example"] = _example(operation)
    return described


def canonical_operations() -> list[dict[str, object]]:
    """Return compact descriptions of the canonical agent-facing reads."""
    return [
        {
            "id": operation_id,
            "product": _OPERATIONS[operation_id].product,
            "description": _OPERATIONS[operation_id].description,
            "command": _command(_OPERATIONS[operation_id]),
            "example": _example(_OPERATIONS[operation_id]),
        }
        for operation_id in sorted(CANONICAL_IDS)
    ]


def _segments(path: str) -> list[str]:
    """Split a route into segments, keeping a trailing wildcard as one segment."""
    return path.strip("/").split("/")


def _is_placeholder(segment: str) -> bool:
    """True for a documented parameter, including a `{path:.*}` wildcard."""
    return segment.startswith("{") and segment.endswith("}")


def _matches_declared(declared: str, actual: str) -> bool:
    """True when a real request path matches one registry path.

    A registry parameter is a hole, not a fixed word: `{projectIdOrKey}` accepts
    `AB`. A trailing `{path:.*}` wildcard also absorbs any remaining segments,
    which is how the file routes serve `dir/file.txt`. Every literal segment is
    compared case-insensitively, so `/admin` can never pass as `/projects`.
    """
    declared_segments = _segments(declared)
    actual_segments = _segments(actual)
    for index, declared_segment in enumerate(declared_segments):
        if _is_placeholder(declared_segment):
            if declared_segment.endswith(":.*}"):
                return (
                    index == len(declared_segments) - 1 and len(actual_segments) > index
                )
            if index >= len(actual_segments):
                return False
            continue
        if index >= len(actual_segments):
            return False
        if declared_segment.lower() != actual_segments[index].lower():
            return False
    return len(actual_segments) == len(declared_segments)


def _declared_matches(product: str, method: str, path: str) -> list[_Operation]:
    """Return every registered operation whose product, method and path match."""
    wanted_method = method.upper()
    return [
        operation
        for operation in _OPERATIONS.values()
        if operation.product == product
        and operation.method == wanted_method
        and _matches_declared(operation.path, path)
    ]


def _declared_specificity(operation: _Operation) -> int:
    """Return how many path segments of the declared template are parameters."""
    return sum(_is_placeholder(segment) for segment in _segments(operation.path))


def select_declared_operation(
    product: str, method: str, path: str, *, allow_admin: bool
) -> _Operation:
    """Return the one declared operation a concrete path means.

    A literal template wins over a template with a parameter in the same
    position, so `/rest/api/2/issue/createmeta` is the fixed route and not the
    issue-key read. Remaining ties are accepted only when they declare the same
    request body: otherwise the caller cannot know which contract applies, and
    guessing would validate a body against the wrong operation.
    """
    if not isinstance(path, str):
        raise AtlaWireError(
            "Expected a safe standard REST path.",
            product=product,
            category="validation",
            method=method.upper(),
        )
    matches = _declared_matches(product, method, path)
    if not matches:
        raise AtlaWireError(
            _UNDECLARED_ROUTE,
            product=product,
            category="validation",
            method=method.upper(),
            path=path,
        )
    if any(operation.scope == "admin" for operation in matches) and not allow_admin:
        raise AtlaWireError(
            ADMIN_REFUSED_MESSAGE,
            product=product,
            category="validation",
            method=method.upper(),
        )
    best = min(_declared_specificity(operation) for operation in matches)
    finalists = [
        operation for operation in matches if _declared_specificity(operation) == best
    ]
    signatures = {
        tuple((field.name, field.kind) for field in operation.body)
        for operation in finalists
    }
    if len(signatures) > 1:
        raise AtlaWireError(
            "More than one declared operation matches this route with different "
            "request contracts; use the operation's own reader.",
            product=product,
            category="validation",
            method=method.upper(),
            path=path,
        )
    return min(finalists, key=lambda operation: operation.id)


def validate_generic_body(
    product: str, method: str, path: str, body: object, *, allow_admin: bool
) -> dict[str, object] | None:
    """Validate a generic POST body against the operation the route means.

    The generic Python facade and `api-request` keep their names and response
    shapes, but a semantic POST now carries exactly the declared body: an extra
    field is refused locally instead of being forwarded to the server, and the
    operation-specific types and limits apply. GET routes have no body here.
    """
    operation = select_declared_operation(
        product, method, path, allow_admin=allow_admin
    )
    if operation.method != "POST":
        return None
    if not isinstance(body, Mapping):
        raise _invalid(_INVALID_BODY, operation)
    return _validated_body(operation, body)


def require_declared_route(
    product: str, method: str, path: str, *, allow_admin: bool
) -> None:
    """Refuse a route the registry does not declare for this product and method.

    This is the one gate behind both generic entry points, so neither can reach a
    route the read-only audit never examined. Parameters are compared by position,
    not by value, so a real key satisfies a documented placeholder. A matched
    operation whose scope is ``admin`` is refused unless ``allow_admin`` is true;
    ``read`` keeps its own flagged message. An unmatched path still runs the
    transport's segment check first, so an administrative-looking path answers
    with the refusal a caller already knows (`api-get` has no ``--allow-admin``
    flag, and a registry hint would be a dead end there).

    The registry decides first because a registered file route carries caller
    text after its wildcard: `.../raw/config/settings/default.ini` is an ordinary
    file whose name happens to contain an administrative word, and refusing it
    would break the declared binary read.
    """
    from atlawire.sdk import _validate_path  # local: avoids a circular import

    wanted_method = method.upper()
    # The mechanical checks run before matching, so a non-string or unsafe path
    # reports its existing validation error instead of failing inside the
    # matcher. The segment denylist is deferred: the registry scope is precise,
    # and a registered file route can carry an administrative word in caller
    # data.
    _validate_path(path, product=product, allow_admin=allow_admin, admin_segments=False)
    matches = [
        operation
        for operation in _OPERATIONS.values()
        if operation.product == product
        and operation.method == wanted_method
        and _matches_declared(operation.path, path)
    ]
    if matches:
        if any(operation.scope == "admin" for operation in matches) and not allow_admin:
            raise AtlaWireError(
                ADMIN_REFUSED_MESSAGE,
                product=product,
                category="validation",
                method=wanted_method,
            )
        return
    # An unmatched path keeps the familiar administrative refusal ahead of the
    # undeclared-route error.
    _validate_path(path, product=product, allow_admin=allow_admin)
    raise AtlaWireError(
        _UNDECLARED_ROUTE,
        product=product,
        category="validation",
        method=wanted_method,
        path=path,
    )


def _invalid(message: str, operation: _Operation) -> AtlaWireError:
    """Build one argument-validation error for a known registered operation."""
    return AtlaWireError(
        message,
        product=operation.product,
        operation=operation.id,
        category="validation",
    )


def _validated_body(
    operation: _Operation, body: Mapping[str, object] | None
) -> dict[str, object] | None:
    """Accept only declared body fields with their documented types."""
    if operation.method == "GET":
        if body is not None:
            raise _invalid(_INVALID_BODY, operation)
        return None
    if not isinstance(body, Mapping) or not operation.body:
        raise _invalid(_INVALID_BODY, operation)
    declared = {field.name: field for field in operation.body}
    if any(not isinstance(name, str) or name not in declared for name in body):
        raise _invalid(_INVALID_BODY, operation)
    validated: dict[str, object] = {}
    for field in operation.body:
        if field.name not in body:
            if field.required:
                raise _invalid(_INVALID_BODY, operation)
            continue
        value = body[field.name]
        if field.kind == "integer":
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or (field.maximum is not None and value > field.maximum)
                or value < 0
            ):
                raise _invalid(_INVALID_BODY, operation)
        elif field.kind == "integer_array":
            if (
                not isinstance(value, list)
                or not value
                or len(value) > _MAX_WORKLOG_IDS
                or any(
                    not isinstance(item, int) or isinstance(item, bool) or item < 1
                    for item in value
                )
            ):
                raise _invalid(_INVALID_BODY, operation)
        elif field.kind == "string_array":
            if (
                not isinstance(value, list)
                or not value
                or len(value) > _MAX_FIELD_NAMES
                or any(
                    not isinstance(item, str) or _FIELD_NAME.fullmatch(item) is None
                    for item in value
                )
            ):
                raise _invalid(_INVALID_BODY, operation)
        elif field.kind == "boolean":
            if not isinstance(value, bool):
                raise _invalid(_INVALID_BODY, operation)
        elif (
            not isinstance(value, str)
            or not value
            or (field.allowed and value not in field.allowed)
            or any(ord(char) < 0x20 and ord(char) not in (9, 10, 13) for char in value)
        ):
            raise _invalid(_INVALID_BODY, operation)
        validated[field.name] = value
    return validated


def read_binary(
    operation_id: str,
    base_url: str,
    *,
    token: str,
    arguments: Mapping[str, object],
    destination: str,
    max_bytes: int = BINARY_MAX_BYTES,
    allow_http_loopback: bool = False,
    query: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Stream one registered binary read into ``destination``.

    ``query`` carries the operation's declared query fields. They are validated
    against the registry and forwarded to the request: an archive's ``format``,
    a raw file's ``at`` revision, or an avatar's ``s`` size changes the bytes the
    server returns, so dropping them would publish a different file than the
    caller asked for while still reporting success.

    ``jira.attachment.content`` adds one compatibility step: when the versioned
    content route answers 404, the SDK reads that attachment's metadata once and
    may download the same-origin ``/secure/attachment/`` file it advertises. The
    advertised origin, deployment context, attachment ID and filename are
    re-validated, and the fallback makes at most three requests in total. Every
    other operation keeps the single registered route.

    The destination must not exist. Nothing is published on failure, and the
    returned receipt describes the complete file that was written.
    """
    operation = _operation(operation_id)
    if operation.kind != "binary":
        raise _invalid(_NOT_BINARY, operation)
    if not isinstance(destination, str) or not destination:
        raise _invalid(_BINARY_TARGET, operation)
    path = _render_path(operation, arguments)
    params = _validated_query(operation, query)
    base = normalize_base_url(base_url, allow_http_loopback=allow_http_loopback)
    if not isinstance(token, str):
        raise AtlaWireError(
            _INVALID_TOKEN,
            category="credentials",
            product=operation.product,
            operation=operation.id,
        )
    if operation.id == "jira.attachment.content":
        # Jira Server 8.22 may answer the versioned content route with 404 while
        # its metadata advertises a same-origin /secure/attachment file. The SDK
        # keeps that compatibility path scoped to this one named operation.
        content_type, written, digest = sdk_download_jira_attachment(
            base,
            str(arguments["id"]),
            token=token,
            destination=destination,
            max_bytes=max_bytes,
            allow_http_loopback=allow_http_loopback,
        )
    else:
        content_type, written, digest = sdk_download_to_file(
            operation.product,
            base,
            path,
            token=token,
            destination=destination,
            params=params or None,
            max_bytes=max_bytes,
            allow_http_loopback=allow_http_loopback,
        )
    return {
        "path": destination,
        "bytes": written,
        "sha256": digest,
        "content_type": content_type,
    }


def read_operation(
    operation_id: str,
    base_url: str,
    *,
    token: str,
    arguments: Mapping[str, object],
    query: Mapping[str, object] | None = None,
    body: Mapping[str, object] | None = None,
    allow_http_loopback: bool = False,
    use_library: bool = False,
    allow_admin: bool = False,
) -> dict[str, object] | list[object] | None:
    """Execute exactly one registered fixed GET and return its raw JSON.

    Only ``operation_id``, the registered path arguments, and declared typed
    query fields are accepted. The destination is the supplied base URL joined
    with the operation's fixed path; the bearer token is sent only in the
    ``Authorization`` header. Unknown query names and malformed query values are
    rejected before any request. There is no arbitrary query string, body,
    caller-selected header, or link following. Exactly one request is made; no
    pagination or completeness is claimed.

    A response of the wrong top-level JSON kind, or an array with a non-object
    entry or an entry missing a documented required field, raises
    [AtlaWireError][atlawire.http.AtlaWireError] instead of returning a partial
    or silently reduced document. Only the Bitbucket default-branch operation
    maps its documented 204 to ``None``; a 200 JSON ``null`` remains an error.
    Unknown IDs are rejected before any request. An operation whose ``scope`` is
    ``admin`` is refused unless ``allow_admin`` is true: the route is read-only,
    but the deployment decides whether the caller may see it, and asking for it
    must be deliberate.
    """
    operation = _operation(operation_id)
    if operation.kind == "binary":
        # The nature of the operation, not the caller's input, decides this, so the
        # refusal comes before any argument or query validation: a caller who asks
        # for a file through the JSON reader gets the same answer either way. A
        # binary route serves bytes and answers 406 to the JSON Accept this reader
        # sends, which turned a working route into a transport error.
        raise AtlaWireError(
            "This operation returns a binary body; use read_binary or "
            "'read <id> --out <path>'.",
            category="validation",
            product=operation.product,
            operation=operation.id,
        )
    if operation.scope == "admin" and not allow_admin:
        raise AtlaWireError(
            _ADMIN_REFUSED,
            product=operation.product,
            operation=operation.id,
            category="validation",
        )
    path = _render_path(operation, arguments)
    params = _validated_query(operation, query)
    payload_body = _validated_body(operation, body)
    base = normalize_base_url(base_url, allow_http_loopback=allow_http_loopback)
    if not isinstance(token, str):
        raise AtlaWireError(
            _INVALID_TOKEN,
            category="credentials",
            product=operation.product,
            operation=operation.id,
        )
    url = f"{base}{path}"
    # A semantic-read POST can only go through the shared request builder, which
    # is what carries a body and the audited method list. A caller that did not
    # ask for the library still gets it for a POST instead of a dead end.
    if use_library or operation.method != "GET":
        status, payload = sdk_request_json_with_status(
            operation.product,
            base,
            path,
            method=operation.method,
            token=token,
            params=params,
            body=payload_body,
            allow_http_loopback=allow_http_loopback,
            allow_admin=operation.scope == "admin",
        )
        no_content = status == 204 and payload is None
    else:
        status = None
        with bearer_session(token, product=operation.product) as session:
            if operation.kind == "json":
                payload = get_json_any(session, url, params=params)
            elif operation.kind == "array":
                payload = get_json_array(session, url, params=params)
            elif operation.null_on_204:
                payload = get_json_object_allow_no_content(session, url, params=params)
            else:
                payload = get_json_object(session, url, params=params)
        # The strict helper returns None only for its documented 204.
        no_content = operation.null_on_204 and payload is None
    if payload is None:
        if no_content and operation.null_on_204:
            return None
        # A 200 whose body is JSON null is a shape error; the status, not the
        # value, decides whether the route may return null.
        raise _shape_error(operation, status)
    _validate_response(operation, payload, status)
    return cast(dict[str, object] | list[object], payload)


def _operation(operation_id: object) -> _Operation:
    if not isinstance(operation_id, str):
        raise AtlaWireError(_UNKNOWN_ID, category="unknown_operation")
    operation = _OPERATIONS.get(operation_id)
    if operation is None:
        raise AtlaWireError(_UNKNOWN_ID, category="unknown_operation")
    return operation


def _render_path(operation: _Operation, arguments: Mapping[str, object]) -> str:
    if not isinstance(arguments, Mapping):
        raise _invalid(_INVALID_ARGUMENTS, operation)
    expected = tuple(argument.name for argument in operation.arguments)
    try:
        provided = set(arguments)
    except TypeError:
        raise _invalid(_INVALID_ARGUMENTS, operation) from None
    if provided != set(expected):
        names = ", ".join(expected)
        raise _invalid(
            f"Expected exactly the registered path arguments: {names}.", operation
        )
    rendered = {
        argument.name: _segment(argument, arguments[argument.name], operation=operation)
        for argument in operation.arguments
    }
    # Replace explicitly: a repository-relative placeholder is written as
    # ``{path:.*}``, which is not a Python format field.
    path = operation.path
    for name, value in rendered.items():
        path = path.replace("{" + name + "}", value)
        path = path.replace("{" + name + ":.*}", value)
    if "{" in path:
        raise AtlaWireError("The registered route has an unresolved placeholder.")
    return path


def _segment(argument: _Argument, value: object, *, operation: _Operation) -> str:
    if not isinstance(value, str) or not value or len(value) > _MAX_ARGUMENT_LENGTH:
        raise _invalid(_INVALID_VALUE.format(name=argument.name), operation)
    parts = value.split("/") if argument.allow_slash else [value]
    if any(
        not part
        or part in {".", ".."}
        or _UNSAFE_SEGMENT.search(part)
        or argument.pattern.fullmatch(part) is None
        for part in parts
    ):
        raise _invalid(_INVALID_VALUE.format(name=argument.name), operation)
    # The accepted patterns already contain only unreserved ASCII, so this is
    # a single, idempotent encoding step rather than a second escape of an
    # already-encoded or escaped value.
    return "/".join(quote(part, safe="") for part in parts)


def _validated_query(
    operation: _Operation, query: Mapping[str, object] | None
) -> dict[str, str | int]:
    """Return only declared, typed query fields or raise one generic error."""
    if query is None:
        supplied: dict[str, object] = {}
    elif isinstance(query, Mapping):
        try:
            supplied = dict(query)
        except TypeError:
            raise _invalid(_INVALID_QUERY, operation) from None
    else:
        raise _invalid(_INVALID_QUERY, operation)
    fields = {field.name: field for field in operation.query}
    if any(
        not isinstance(name, str)
        or name not in fields
        or name.lower() in SIDE_EFFECT_QUERY
        for name in supplied
    ):
        raise _invalid(_INVALID_QUERY, operation)
    present = set(supplied)
    if sum(name in present for name in operation.query_at_most_one) > 1:
        raise _invalid(_INVALID_QUERY, operation)
    if (
        operation.query_at_least_one
        and sum(name in present for name in operation.query_at_least_one) < 1
    ):
        raise _invalid(_INVALID_QUERY, operation)
    if (
        operation.query_exactly_one
        and sum(name in present for name in operation.query_exactly_one) != 1
    ):
        raise AtlaWireError(
            "Pass exactly one of these query parameters: "
            + ", ".join(operation.query_exactly_one)
            + ".",
            category="validation",
            product=operation.product,
            operation=operation.id,
        )
    validated: dict[str, str | int] = {}
    for field in operation.query:
        if field.name not in supplied:
            if field.required:
                # Name the parameter: the deployment would have answered 400 with
                # its own message, so a generic error would be less useful than
                # the one this check replaces.
                raise AtlaWireError(
                    f"The {field.name} query parameter is required.",
                    category="validation",
                    product=operation.product,
                    operation=operation.id,
                )
            continue
        if any(name not in present for name in field.depends_on):
            raise _invalid(_INVALID_QUERY, operation)
        validated[field.name] = _query_value(
            field, supplied[field.name], operation=operation
        )
    return validated


def _query_value(
    field: _QueryField, value: object, *, operation: _Operation
) -> str | int:
    if field.kind == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            raise _invalid(_INVALID_QUERY, operation)
        if field.minimum is not None and value < field.minimum:
            raise _invalid(_INVALID_QUERY, operation)
        if field.maximum is not None and value > field.maximum:
            raise _invalid(_INVALID_QUERY, operation)
        return value
    if not isinstance(value, str):
        raise _invalid(_INVALID_QUERY, operation)
    unsafe = _UNSAFE_QUERY_CONTROL if field.allow_spaces else _UNSAFE_QUERY_TEXT
    if (
        not value
        or (field.max_length is not None and len(value) > field.max_length)
        or unsafe.search(value)
        or any(0xD800 <= ord(char) <= 0xDFFF for char in value)
        or (field.allowed and value not in field.allowed)
    ):
        raise _invalid(_INVALID_QUERY, operation)
    if field.from_repo and not _valid_from_repo(value):
        raise _invalid(_INVALID_QUERY, operation)
    return value


def _valid_from_repo(value: str) -> bool:
    """Accept a positive repository ID or one projectKey/repositorySlug pair."""
    if _FROM_REPO_ID.fullmatch(value):
        return True
    project, separator, slug = value.partition("/")
    return not (
        not separator
        or not project
        or not slug
        or "/" in slug
        or _FROM_REPO_PROJECT.fullmatch(project) is None
        or _FROM_REPO_SLUG.fullmatch(slug) is None
        or slug in {".", ".."}
    )


def _validate_response(
    operation: _Operation, value: object, status: int | None = None
) -> None:
    if operation.kind == "json":
        return
    if operation.kind == "array":
        if not isinstance(value, list):
            raise _shape_error(operation, status)
        for entry in value:
            if not isinstance(entry, dict):
                raise _shape_error(operation, status)
            _require_fields(entry, operation.item_required, operation, status)
        return
    if not isinstance(value, dict):
        raise _shape_error(operation, status)
    _require_fields(value, operation.required, operation, status)
    for name in operation.object_arrays:
        nested = value.get(name)
        if nested is None:
            continue
        if not isinstance(nested, list) or any(
            not isinstance(entry, dict) for entry in nested
        ):
            raise _shape_error(operation, status)


def _require_fields(
    value: dict[str, object],
    fields: tuple[_Field, ...],
    operation: _Operation,
    status: int | None = None,
) -> None:
    for field in fields:
        if not _matches(value.get(field.name), field.kind):
            raise _shape_error(operation, status)


def _matches(value: object, kind: FieldKind) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    return isinstance(value, dict)


def _shape_error(operation: _Operation, status: int | None = None) -> AtlaWireError:
    return OperationShapeError(
        _BAD_SHAPE.format(operation_id=operation.id),
        status=status,
        product=operation.product,
        operation=operation.id,
    )
