"""Removes secrets from anything the bridge sends off the laptop (SPEC.md section 5, Redaction).

Every `RunEvent.text` and `RunEvent.args` value goes through here before it is posted.

Rules, applied in order (each is one linear-time regex pass; no nested quantifiers):

1. PEM private-key blocks, `-----BEGIN ... PRIVATE KEY-----` through the matching END line. A block
   with no END line (truncated output) is removed through its last base64-looking line.
2. Known key shapes, anywhere: xAI `xai-`, Anthropic `sk-ant-`, Langfuse `sk-lf-`/`pk-lf-`, OpenAI
   `sk-`, GitHub `ghp_`/`gho_`/`ghu_`/`ghs_`/`ghr_`/`github_pat_`, AWS `AKIA`/`ASIA`, Slack `xox?-`,
   JWTs `eyJ...eyJ...sig`.
3. Credentials in transit: `Bearer <token>`, `Authorization: Basic|Token <value>`, secret HTTP
   headers (`X-Api-Key: ...`), `scheme://user:password@host`, and CLI flags such as `--token X`.
4. Assignments whose name looks secret (see `is_secret_name`): `.env`/shell `NAME=value`,
   `export NAME="value"`, `NAME = value`, YAML `name: value`, JSON `"name": "value"`.
5. Personal data: e-mail addresses become `[REDACTED:email]` (bot and `git@` addresses stay), and
   home directories `/Users/<name>` and `/home/<name>` become `~`.

What counts as a value in rule 4 is deliberately narrow, so code stays readable:

- Kept: empty values (including shell `NAME= cmd`, which runs cmd with NAME empty), `$VAR` /
  `${VAR}` / `$(cmd)` references, numbers, `true`/`false`/`null`/`None`, code such as
  `os.environ["X"]`, `os.getenv(...)`, `process.env.X`, `f"..."`, any value followed by `(` or `[`,
  and multi-word YAML values (type annotations like `api_key: str | None = None`).
- Kept when the name has lowercase letters (code or kwargs, not an env var): a bare identifier
  without digits, e.g. `Client(api_key=api_key)`, `api_key: str`.
- Redacted: everything else under a secret name, e.g. `GITHUB_TOKEN=abc`, `password: hunter2`,
  `XAI_API_KEY = "..."`, `password = "..."`.
- Names: `KEY_BINDINGS = 3` keeps its value because `KEY` only counts as the last part of a
  multi-part name (`API_KEY`, `apiKey`); `MAX_TOKENS`, `PWD` and `AUTHOR` are not secret names.

Redaction is idempotent: no rule matches a `[REDACTED:<kind>]` marker, and rule 4 skips values
that already contain one.
"""

from __future__ import annotations

import re
from collections.abc import Callable

MARK = "[REDACTED:{}]"
_ALREADY = "[REDACTED:"

# --- secret names -----------------------------------------------------------------------------

_ANY_PART = frozenset(
    {
        "TOKEN",
        "SECRET",
        "SECRETS",
        "PASSWORD",
        "PASSWORDS",
        "PASSWD",
        "PASSPHRASE",
        "CREDENTIAL",
        "CREDENTIALS",
        "APIKEY",
        "AUTH",
        "AUTHORIZATION",
        "COOKIE",
    }
)
_LAST_PART = frozenset({"KEY", "PASS", "PAT", "DSN"})
# A name ending in one of these describes a secret (its size, place or kind) but does not hold one.
_NOT_A_VALUE = frozenset(
    {
        "MS",
        "SECONDS",
        "COUNT",
        "LIMIT",
        "MAX",
        "MIN",
        "SIZE",
        "LEN",
        "LENGTH",
        "TTL",
        "URL",
        "URI",
        "ENDPOINT",
        "PATH",
        "FILE",
        "DIR",
        "NAME",
        "TYPE",
        "MODE",
        "HEADER",
        "PREFIX",
        "ENABLED",
    }
)
_CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_SPLIT = re.compile(r"[^A-Za-z0-9]+")


def is_secret_name(name: str) -> bool:
    """True when a variable, field or header name looks like it holds a secret.

    Splits on `_`, `-`, `.` and camelCase. Any part in TOKEN, SECRET, PASSWORD, PASSWD, PASSPHRASE,
    CREDENTIAL(S), APIKEY, AUTH, AUTHORIZATION, COOKIE makes it secret; KEY, PASS, PAT and DSN count
    only as the last of two or more parts (`XAI_API_KEY`, `apiKey`, but not `KEY_BINDINGS` or `key`).
    A name ending in a measure or locator (`_MS`, `_COUNT`, `_LIMIT`, `_URL`, `_PATH`, `_FILE`, `_NAME`,
    `_TYPE`, ...) is not secret: `time_to_first_token_ms`, `TOKEN_URL`, `PASSWORD_FILE`.
    """
    parts = [p.upper() for p in _SPLIT.split(_CAMEL.sub(r"\1_\2", name)) if p]
    if not parts:
        return False
    if parts[-1] in _NOT_A_VALUE:
        return False
    if any(p in _ANY_PART for p in parts):
        return True
    return len(parts) >= 2 and parts[-1] in _LAST_PART


# --- value classification ---------------------------------------------------------------------

_LITERAL_KEEP = re.compile(
    r"(?:-?\d+(?:\.\d+)?|true|false|yes|no|on|off|null|none|nil|undefined)", re.IGNORECASE
)
_CODE_ROOT = re.compile(
    r"(?:os|process|settings|config|cfg|conf|env|environ|self|this|args|opts|options|ctx|request|req|"
    r"secrets|getpass|import\.meta)\.",
    re.IGNORECASE,
)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_.]*")
_CODE_FOLLOW = frozenset("([\"'`")


def _keep_unquoted(name: str, value: str, follow: str) -> bool:
    """True when an unquoted value under a secret name is code or a reference, not a secret."""
    if not value or value.startswith("$") or _ALREADY in value:
        return True
    if follow in _CODE_FOLLOW:  # call, subscript or f-string: code
        return True
    if _LITERAL_KEEP.fullmatch(value) or _CODE_ROOT.match(value):
        return True
    # A name with lowercase letters is code or a kwarg; a digit-free identifier is a variable.
    return name != name.upper() and _IDENTIFIER.fullmatch(value) is not None


def _keep_quoted(value: str) -> bool:
    return (
        not value or value.startswith("$") or _ALREADY in value or _LITERAL_KEEP.fullmatch(value) is not None
    )


# --- rules ------------------------------------------------------------------------------------

_B64 = r"A-Za-z0-9+/="
_PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----"
    r"(?:[\s\S]{0,16000}?-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----"
    rf"|(?:(?:\r?\n|\\n)[{_B64}][{_B64}:, \-]*)*)"
)

_KEY_SHAPES: list[tuple[str, re.Pattern[str]]] = [
    ("xai-key", re.compile(r"\bxai-[A-Za-z0-9]{20,}")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("langfuse-key", re.compile(r"\b[sp]k-lf-[A-Za-z0-9\-]{8,}")),
    ("openai-key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("apify-token", re.compile(r"\bapify_api_[A-Za-z0-9]{16,}")),
    ("daytona-key", re.compile(r"\bdtn_[A-Za-z0-9]{16,}")),
    ("google-key", re.compile(r"\bAIza[A-Za-z0-9_\-]{30,}")),
    ("slack-token", re.compile(r"\bxox[baprse]-[A-Za-z0-9\-]{10,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
]

_TOKEN_CHARS = r"A-Za-z0-9\-._~+/"
# A token must have a digit or symbol, so prose like "Bearer authentication" survives.
_TOKEN = rf"(?=[{_TOKEN_CHARS}]*[0-9\-._~+/])[{_TOKEN_CHARS}]{{12,}}+=*"
_BEARER = re.compile(rf"(?i)\b(bearer\s+){_TOKEN}")
_AUTH_HEADER = re.compile(rf"(?i)\b(authorization[\"']?\s*[:=]\s*[\"']?(?:basic|token|digest)\s+){_TOKEN}")
_SECRET_HEADER = re.compile(
    r"(?i)(?<![\w-])((?:x-)?(?:api-key|apikey|auth-token|api-token|access-token|goog-api-key)"
    r"|private-token|anthropic-api-key)(\s*:\s*)([^\s\"',;]{8,})"
)
_URL_CREDS = re.compile(r"(://[^/\s:@\[\]]{1,256}:)([^/\s@]{1,512})(@)")
_CLI_FLAG = re.compile(
    r"(?i)(?<![\w-])(--?(?:api[-_]?key|access[-_]token|auth[-_]token|token|password|passwd|secret"
    r"|client[-_]secret)(?:=|[ \t]+))(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'-][^\s\"']*)"
)
_ASSIGN = re.compile(
    r"(?<![A-Za-z0-9_.$])(?P<name>[A-Za-z_][A-Za-z0-9_.\-]{0,100})(?P<eq>[ \t]*=[ \t]*)(?!=)"
    r"(?P<val>\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'`;&|<>()\[\]{},]*)"
)
_JSON_FIELD = re.compile(
    r"(?P<q>[\"'])(?P<name>[A-Za-z_][A-Za-z0-9_.\-]{0,100})(?P=q)(?P<sep>\s*:\s*)"
    r"(?:\"(?P<dq>(?:[^\"\\\n]|\\.)*)\"|'(?P<sq>(?:[^'\\\n]|\\.)*)')"
)
# The optional prefixes are what `grep -n` and `git diff` put in front of a line.
_YAML_FIELD = re.compile(
    r"(?m)^(?P<pre>(?:[^\s:]{1,200}:)?(?:(?:[^\s:]{1,200}-)?\d{1,7}[:\-])?[+\-]?[ \t]*(?:-[ \t]+)?)"
    r"(?P<name>[A-Za-z_][A-Za-z0-9_.\-]{0,100})(?P<sep>[ \t]*:[ \t]+)"
    r"(?P<val>\"[^\"\n]*\"|'[^'\n]*'|[^\s#\"'][^\s#]*)(?P<rest>[ \t]*(?:#[^\n]*)?)$"
)


# JSON inside a JSON string: \\"api_key\\": \\"...\\"
_ESCAPED_JSON_FIELD = re.compile(
    r"(?P<pre>\\\"(?P<name>[A-Za-z_][A-Za-z0-9_.\-]{0,100})\\\"\s*:\s*\\\")"
    r"(?P<val>(?:[^\"\\\n]|\\\\(?:\\[\"\\]|[^\"\\\n]))+)"
)
# {"name": "API_KEY", "value": "..."}, as in Docker, Kubernetes and CI configuration
_NAME_VALUE_PAIR = re.compile(
    r"(?P<pre>[\"'](?:name|key)[\"']\s*:\s*[\"'](?P<name>[A-Za-z_][A-Za-z0-9_.\-]{0,100})[\"']\s*,\s*"
    r"[\"']value[\"']\s*:\s*[\"'])(?P<val>[^\"'\n]+)",
    re.IGNORECASE,
)
_VALUE_NAME_PAIR = re.compile(
    r"(?P<pre>[\"']value[\"']\s*:\s*[\"'])(?P<val>[^\"'\n]+)(?P<post>[\"']\s*,\s*"
    r"[\"'](?:name|key)[\"']\s*:\s*[\"'](?P<name>[A-Za-z_][A-Za-z0-9_.\-]{0,100})[\"'])",
    re.IGNORECASE,
)
_CURL_USER = re.compile(
    r"(\bcurl\b[^\n]{0,500}?\s(?:-[A-Za-z]*u|--user)[ =]?[\"']?[^\s:\"']{1,200}:)([^\s\"']+)"
)


# Personal data. `/Users/<name>` and `/home/<name>` become `~`; the lookbehind skips URL paths
# (`host/home/x`) and a `~` left by an earlier pass, so the rule is idempotent.
_HOME_DIR = re.compile(r"(?<![\w.~-])/(?:Users|home)/[A-Za-z0-9._-]+")
_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])(?P<local>[A-Za-z0-9._%+-]+)@"
    r"(?P<domain>[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24})(?![A-Za-z0-9-])"
)


def _email(m: re.Match[str]) -> str:
    """Bot and git-transport addresses (`noreply@...`, `git@github.com`) name no person: kept."""
    local, domain = m.group("local").lower(), m.group("domain").lower()
    if (
        local == "git"
        or local.startswith(("noreply", "no-reply"))
        or domain == "noreply.github.com"
        or domain.endswith(".noreply.github.com")
    ):
        return m.group(0)
    return MARK.format("email")


def _sub_secret(m: re.Match[str]) -> str:
    return m.group(1) + MARK.format("secret")


def _url_creds(m: re.Match[str]) -> str:
    if _keep_quoted(m.group(2)):
        return m.group(0)
    return f"{m.group(1)}{MARK.format('secret')}{m.group(3)}"


def _cli_flag(m: re.Match[str]) -> str:
    value = m.group(2)
    inner = value[1:-1] if value[:1] in "\"'" else value
    if _keep_quoted(inner):
        return m.group(0)
    if value[:1] in "\"'":
        return f"{m.group(1)}{value[0]}{MARK.format('secret')}{value[0]}"
    return m.group(1) + MARK.format("secret")


def _assign(m: re.Match[str]) -> str:
    name, val, eq = m.group("name"), m.group("val"), m.group("eq")
    if not is_secret_name(name):
        return m.group(0)
    if eq[:1] == "=" and eq != "=":  # shell `NAME= cmd` sets NAME to empty for cmd
        return m.group(0)
    if val[:1] in "\"'":
        if _keep_quoted(val[1:-1]):
            return m.group(0)
        new = f"{val[0]}{MARK.format('secret')}{val[0]}"
    else:
        follow = m.string[m.end() : m.end() + 1]
        if _keep_unquoted(name, val, follow):
            return m.group(0)
        new = MARK.format("secret")
    return f"{name}{m.group('eq')}{new}"


def _json_field(m: re.Match[str]) -> str:
    if not is_secret_name(m.group("name")):
        return m.group(0)
    quote = '"' if m.group("dq") is not None else "'"
    value = m.group("dq") if m.group("dq") is not None else m.group("sq")
    if _keep_quoted(value):
        return m.group(0)
    q = m.group("q")
    return f"{q}{m.group('name')}{q}{m.group('sep')}{quote}{MARK.format('secret')}{quote}"


def _yaml_field(m: re.Match[str]) -> str:
    name, val = m.group("name"), m.group("val")
    if not is_secret_name(name):
        return m.group(0)
    quote = val[0] if val[0] in "\"'" else ""
    if _keep_quoted(val[1:-1]) if quote else _keep_unquoted(name, val, "(" if val[-1:] in ")]" else ""):
        return m.group(0)
    return f"{m.group('pre')}{name}{m.group('sep')}{quote}{MARK.format('secret')}{quote}{m.group('rest')}"


def _named_value(m: re.Match[str]) -> str:
    if not is_secret_name(m.group("name")) or _keep_quoted(m.group("val")):
        return m.group(0)
    return f"{m.group('pre')}{MARK.format('secret')}{m.groupdict().get('post', '')}"


_RULES: list[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]] = [
    (_PEM, MARK.format("private-key")),
    *((pattern, MARK.format(kind)) for kind, pattern in _KEY_SHAPES),
    (_BEARER, lambda m: m.group(1) + MARK.format("bearer")),
    (_AUTH_HEADER, lambda m: m.group(1) + MARK.format("secret")),
    (_SECRET_HEADER, lambda m: m.group(1) + m.group(2) + MARK.format("secret")),
    (_URL_CREDS, _url_creds),
    (_CLI_FLAG, _cli_flag),
    (_CURL_USER, _sub_secret),
    (_ESCAPED_JSON_FIELD, _named_value),
    (_NAME_VALUE_PAIR, _named_value),
    (_VALUE_NAME_PAIR, _named_value),
    (_JSON_FIELD, _json_field),
    (_ASSIGN, _assign),
    (_YAML_FIELD, _yaml_field),
    (_EMAIL, _email),
    (_HOME_DIR, "~"),
]


def redact_text(text: str) -> str:
    """Return `text` with secrets replaced by a `[REDACTED:<kind>]` marker.

    Covers xAI keys (`xai-...`), `Bearer ...` tokens, `.env`-style `NAME=value` lines whose
    name looks secret (KEY, TOKEN, SECRET, PASSWORD, ...), PEM private-key blocks, and common
    API-key shapes (OpenAI `sk-...`, Anthropic `sk-ant-...`, GitHub `ghp_...`, AWS `AKIA...`,
    Slack `xox?-...`, Langfuse `sk-lf-...`/`pk-lf-...`). Idempotent: redacting twice changes nothing.
    """
    if not text:
        return text
    if not text.isascii():
        # Half of a broken emoji can't be sent as UTF-8, and would take its whole batch down.
        text = text.encode("utf-8", errors="replace").decode("utf-8")
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    return text


def redact_args(args: dict[str, object]) -> dict[str, object]:
    """Return a deep copy of tool-call `args` with every string value passed through `redact_text`.

    Recurses into nested dicts and lists. Values under secret-looking keys (e.g. `api_key`,
    `token`, `password`) are replaced entirely. Never mutates the input.
    """
    return {str(k): _redact_value(v, secret=is_secret_name(str(k))) for k, v in args.items()}


def _redact_value(value: object, *, secret: bool = False) -> object:
    if secret and isinstance(value, str | dict | list | tuple) and value:
        return MARK.format("secret")
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): _redact_value(v, secret=is_secret_name(str(k))) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact_value(v) for v in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return redact_text(str(value))
