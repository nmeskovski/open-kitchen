"""Redaction tests. Every fake secret is assembled at runtime so no literal key lands in git
(gitleaks and detect-private-key scan each commit)."""

from __future__ import annotations

import copy
import json
import random
import time

import pytest

from bridge.redact import is_secret_name, redact_args, redact_text

XAI = "xai-" + "Ab3" * 20
ANTHROPIC = "sk-" + "ant-api03-" + "Zq9_" * 12
OPENAI = "sk-" + "proj-" + "Yx7" * 15
GITHUB = "gh" + "p_" + "Qw4" * 12
GITHUB_PAT = "github" + "_pat_" + "11AB" * 10
AWS = "AK" + "IA" + "QWERTYUIOP234567"
SLACK = "xo" + "xb-" + "1234567890-abcdefABCDEF"
LANGFUSE_SK = "sk-" + "lf-" + "0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d"
LANGFUSE_PK = "pk-" + "lf-" + "9f8e7d6c-5b4a-3f2e-1d0c-9b8a7f6e5d4c"
JWT = (
    "eyJ"
    + "hbGciOiJIUzI1NiJ9"
    + ".eyJ"
    + "zdWIiOiIxMjM0NTY3ODkwIn0"
    + "."
    + "dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk"
)
TOKEN = "tok" + "9Hk2Lm8Qp4Rs7Tv1Wx"  # fictional bearer / env value
PASSWORD = "Pw" + "9-fictional-41"
PEM_BEGIN = "-----BEGIN " + "RSA PRIVATE KEY-----"
PEM_END = "-----END " + "RSA PRIVATE KEY-----"
PEM_BODY = "MIIEowIBAAKCAQEA" + "x" * 60 + "\n" + "y" * 64 + "\n" + "z" * 20 + "=="
PEM = f"{PEM_BEGIN}\n{PEM_BODY}\n{PEM_END}"

SECRETS = [
    XAI,
    ANTHROPIC,
    OPENAI,
    GITHUB,
    GITHUB_PAT,
    AWS,
    SLACK,
    LANGFUSE_SK,
    LANGFUSE_PK,
    JWT,
    TOKEN,
    PASSWORD,
]


def assert_clean(out: str, *secrets: str) -> None:
    for secret in secrets:
        assert secret not in out
        # no long fragment of the secret survives either
        assert secret[4:16] not in out, (secret, out)


# --- API-key shapes ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("secret", "kind"),
    [
        (XAI, "xai-key"),
        (ANTHROPIC, "anthropic-key"),
        (OPENAI, "openai-key"),
        (GITHUB, "github-token"),
        (GITHUB_PAT, "github-token"),
        (AWS, "aws-key"),
        (SLACK, "slack-token"),
        (LANGFUSE_SK, "langfuse-key"),
        (LANGFUSE_PK, "langfuse-key"),
        (JWT, "jwt"),
    ],
)
def test_key_shapes_are_redacted_in_prose(secret: str, kind: str) -> None:
    out = redact_text(f"the key is {secret} and then more words")
    assert_clean(out, secret)
    assert f"[REDACTED:{kind}]" in out
    assert out.startswith("the key is ") and out.endswith(" and then more words")


def test_xai_key_inside_json_and_quotes() -> None:
    out = redact_text(json.dumps({"x": XAI}))
    assert out == '{"x": "[REDACTED:xai-key]"}'


def test_bearer_token() -> None:
    out = redact_text(f"curl -H 'Authorization: Bearer {TOKEN}' https://api.x.ai/v1")
    assert_clean(out, TOKEN)
    assert "Bearer [REDACTED:bearer]" in out
    assert out.endswith("https://api.x.ai/v1")


def test_basic_auth_header() -> None:
    creds = "dXNlcj" + "pwYXNzd29yZA=="
    out = redact_text(f"Authorization: Basic {creds}")
    assert creds not in out


def test_bearer_in_prose_is_untouched() -> None:
    text = "Send the Bearer token in the Authorization header, see the Bearer authentication docs."
    assert redact_text(text) == text


def test_url_credentials() -> None:
    out = redact_text(
        f"postgres://app:{PASSWORD}@db.local:5432/x and https://x-access-token:{GITHUB}@github.com/o/r"
    )
    assert_clean(out, PASSWORD, GITHUB)
    assert "postgres://app:" in out and "@db.local:5432/x" in out


def test_cli_flags() -> None:
    out = redact_text(f"tool login --token {TOKEN} --api-key={PASSWORD} --verbose")
    assert_clean(out, TOKEN, PASSWORD)
    assert out.endswith("--verbose")
    assert redact_text("gh auth login --with-token < file") == "gh auth login --with-token < file"
    assert redact_text("tool --token $GH_TOKEN") == "tool --token $GH_TOKEN"


# --- .env-style lines -------------------------------------------------------------------------


def test_env_file_lines() -> None:
    env = "\n".join(
        [
            "# comment",
            f"XAI_API_KEY={XAI}",
            f"GITHUB_TOKEN={TOKEN}",
            f'export DB_PASSWORD="{PASSWORD}"',
            f"LANGFUSE_SECRET_KEY='{TOKEN}x'",
            f"AWS_SECRET_ACCESS_KEY = {TOKEN}y",
            "FACTORY_SERVER_URL=http://localhost:8000",
            "FACTORY_TEAMMATE=dime",
            "GROK_SPEND_CAP_USD=10",
        ]
    )
    out = redact_text(env)
    assert_clean(out, XAI, TOKEN, PASSWORD)
    lines = out.splitlines()
    assert lines[0] == "# comment"
    assert lines[1].startswith("XAI_API_KEY=[REDACTED:")
    assert lines[2] == "GITHUB_TOKEN=[REDACTED:secret]"
    assert lines[3] == 'export DB_PASSWORD="[REDACTED:secret]"'
    assert lines[4] == "LANGFUSE_SECRET_KEY='[REDACTED:secret]'"
    assert lines[5] == "AWS_SECRET_ACCESS_KEY = [REDACTED:secret]"
    # non-secret names keep their values
    assert lines[6:] == [
        "FACTORY_SERVER_URL=http://localhost:8000",
        "FACTORY_TEAMMATE=dime",
        "GROK_SPEND_CAP_USD=10",
    ]


def test_inline_env_prefix_on_a_command() -> None:
    out = redact_text(f"XAI_API_KEY={TOKEN} uv run pytest -q")
    assert_clean(out, TOKEN)
    assert out == "XAI_API_KEY=[REDACTED:secret] uv run pytest -q"


def test_yaml_and_json_secret_fields() -> None:
    out = redact_text(f'password: {PASSWORD}\nuser: dime\n{{"api_key": "{TOKEN}", "max_tokens": 4000}}')
    assert_clean(out, PASSWORD, TOKEN)
    assert "user: dime" in out
    assert '"max_tokens": 4000' in out
    assert redact_text(f"  password: {PASSWORD}  # rotate me") == "  password: [REDACTED:secret]  # rotate me"
    assert redact_text("GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}") == "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}"


def test_secret_http_headers_and_query_strings() -> None:
    out = redact_text(f'curl -H "X-Api-Key: {TOKEN}" "https://x/api?access_token={PASSWORD}&page=2"')
    assert_clean(out, TOKEN, PASSWORD)
    assert out.endswith('&page=2"')


def test_empty_and_reference_values_stay() -> None:
    for text in [
        "XAI_API_KEY=",
        'XAI_API_KEY=""',
        "XAI_API_KEY=${XAI_API_KEY}",
        "GITHUB_TOKEN=$GH_TOKEN",
        "TOKEN=$(cat ~/.token)",
        "MAX_TOKENS=4000",
        "DEBUG_AUTH=true",
        '{"time_to_first_token_ms": "1234", "retry_token": "3"}',
        "TOKEN_URL=https://auth.example.com/token",
        # built at runtime: gitleaks reads the literal as a key
        "XAI_API_KEY" + "= uv run pytest -q",
        "XAI_API_KEY" + "= GROK_SPEND_CAP_USD=1 uv run python -m app.grok.smoke",
    ]:
        assert redact_text(text) == text, text


# --- ordinary code stays readable -------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        'api_key = os.environ["XAI_API_KEY"]',
        'XAI_API_KEY = os.environ["XAI_API_KEY"]',
        'key = os.getenv("XAI_API_KEY")',
        "client = Client(api_key=api_key, token=token)",
        "token = request.headers.get('x-token')",
        "const apiKey = process.env.XAI_API_KEY;",
        "KEY_BINDINGS = 3",
        'key = "sort_order"',
        "for key, value in items.items():",
        "if token == expected:",
        "if token != None and password >= 3:",
        "api_key: str",
        "api_key: str | None = None",
        "token: Optional[str] = Field(default=None)",
        "max_tokens: int = 4000",
        "PWD=/srv/dime/repo",  # PWD is not a secret name (home paths have their own test)
        "AUTHOR=dime",
        "Read the XAI_API_KEY from .env and never print it.",
        "def redact_text(text: str) -> str:",
        "The secret to good tests is behaviour, not implementation.",
        "password = getpass.getpass()",
        'url = f"https://api.x.ai/v1/{path}"',
        "git push origin feat/bridge && gh pr create --fill",
    ],
)
def test_ordinary_code_is_untouched(code: str) -> None:
    assert redact_text(code) == code


def test_quoted_secret_literal_in_code_is_redacted() -> None:
    out = redact_text(f'XAI_API_KEY = "{TOKEN}"\npassword = "{PASSWORD}"')
    assert_clean(out, TOKEN, PASSWORD)
    assert out == 'XAI_API_KEY = "[REDACTED:secret]"\npassword = "[REDACTED:secret]"'


# --- PEM private keys -------------------------------------------------------------------------


def test_pem_private_key_block() -> None:
    out = redact_text(f"before\n{PEM}\nafter")
    assert out == "before\n[REDACTED:private-key]\nafter"


def test_pem_variants_and_public_parts() -> None:
    begin = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
    end = "-----END " + "OPENSSH PRIVATE KEY-----"
    out = redact_text(f"{begin}\nb3BlbnNzaC1rZXktdjEAAAAA\n{end}")
    assert out == "[REDACTED:private-key]"
    cert = "-----BEGIN CERTIFICATE-----\nMIIBszCCAVmgAwIBAgIU\n-----END CERTIFICATE-----"
    assert redact_text(cert) == cert


def test_unterminated_pem_block_is_still_removed() -> None:
    out = redact_text(f"{PEM_BEGIN}\n{PEM_BODY}\n\nnext paragraph")
    assert "MIIEowIBAAKCAQEA" not in out
    assert "y" * 64 not in out
    assert out.startswith("[REDACTED:private-key]")


def test_pem_with_escaped_newlines() -> None:
    escaped = PEM.replace("\n", "\\n")
    out = redact_text(f'{{"key": "{escaped}"}}')
    assert "MIIEowIBAAKCAQEA" not in out


# --- properties -------------------------------------------------------------------------------


SAMPLES = [
    f"XAI_API_KEY={XAI}",
    f"Authorization: Bearer {TOKEN}",
    f"Authorization: Bearer {JWT}",
    f"{PEM}",
    f"export GITHUB_TOKEN='{GITHUB}'",
    f"https://user:{PASSWORD}@host/x",
    f'{{"password": "{PASSWORD}", "token": "{TOKEN}"}}',
    f"--token {TOKEN} --password={PASSWORD}",
    f"key {AWS} and {SLACK} and {LANGFUSE_SK}/{LANGFUSE_PK}",
    f"OPENAI_API_KEY = '{OPENAI}'",
    f"ANTHROPIC_API_KEY={ANTHROPIC}",
    f"password: {PASSWORD}",
    'api_key = os.environ["XAI_API_KEY"]',
    "KEY_BINDINGS = 3",
    "plain text with no secret",
    "Authorization: Negotiate",
]


def test_redaction_is_idempotent_on_samples() -> None:
    for text in SAMPLES:
        once = redact_text(text)
        assert redact_text(once) == once, text


def test_redaction_is_idempotent_on_random_mixtures() -> None:
    rng = random.Random(20261218)
    glue = [" ", "\n", "=", ": ", '"', "'", ",", "Bearer ", "export X_TOKEN=", "--token ", "://u:", "@"]
    for _ in range(400):
        parts = [rng.choice(SAMPLES + SECRETS + glue) for _ in range(rng.randint(1, 8))]
        text = "".join(parts)
        once = redact_text(text)
        assert redact_text(once) == once, repr(text)


def test_every_sample_secret_is_gone() -> None:
    for text in SAMPLES:
        out = redact_text(text)
        for secret in SECRETS:
            if secret in text:
                assert secret not in out, (text, out)


@pytest.mark.parametrize(
    "text",
    [
        "a=" * 50_000,
        "A" * 200_000,
        PEM_BEGIN + "A" * 200_000,
        "Bearer " * 30_000,
        "-" * 100_000,
        "xai-" * 50_000,
        "eyJ" + "a" * 100_000 + ".",
        ("X_TOKEN=" + "b" * 50 + " ") * 5_000,
        "://" + "a:" * 50_000,
        '"api_key": "' * 20_000,
        "--token " * 30_000,
    ],
)
def test_no_catastrophic_backtracking(text: str) -> None:
    start = time.perf_counter()
    redact_text(text)
    assert time.perf_counter() - start < 1.0


def test_non_string_input_is_safe() -> None:
    assert redact_text("") == ""


# --- redact_args ------------------------------------------------------------------------------


def test_redact_args_deep_copies_and_recurses() -> None:
    args: dict[str, object] = {
        "command": f"curl -H 'Authorization: Bearer {TOKEN}' https://x",
        "description": "Call the API",
        "nested": {"list": [f"XAI_API_KEY={XAI}", 3, None, {"deep": f"key {GITHUB}"}], "flag": True},
        "tuple": (f"{AWS}", "ok"),
    }
    original = copy.deepcopy(args)
    out = redact_args(args)
    assert args == original  # input untouched
    assert out is not args
    assert out["description"] == "Call the API"
    assert "Bearer [REDACTED:bearer]" in str(out["command"])
    nested = out["nested"]
    assert isinstance(nested, dict)
    assert nested["flag"] is True
    assert nested["list"][1:3] == [3, None]
    assert_clean(str(out), TOKEN, XAI, GITHUB, AWS)
    assert out["tuple"] == ["[REDACTED:aws-key]", "ok"]


def test_redact_args_replaces_values_under_secret_keys() -> None:
    out = redact_args(
        {
            "api_key": "anything-goes-here",
            "Authorization": "whatever",
            "headers": {"x-auth-token": "abc"},
            "password": {"nested": "dict"},
            "max_tokens": 4000,
            "token": "",
            "file_path": "/repo/.env",
            "key": "sort_order",
        }
    )
    assert out["api_key"] == "[REDACTED:secret]"
    assert out["Authorization"] == "[REDACTED:secret]"
    assert out["headers"] == {"x-auth-token": "[REDACTED:secret]"}
    assert out["password"] == "[REDACTED:secret]"
    assert out["max_tokens"] == 4000
    assert out["token"] == ""
    assert out["file_path"] == "/repo/.env"
    assert out["key"] == "sort_order"


@pytest.mark.parametrize(
    ("name", "secret"),
    [
        ("XAI_API_KEY", True),
        ("apiKey", True),
        ("api-key", True),
        ("GITHUB_TOKEN", True),
        ("client_secret", True),
        ("DB_PASSWORD", True),
        ("PASSWD", True),
        ("aws_secret_access_key", True),
        ("PRIVATE_KEY", True),
        ("Authorization", True),
        ("x-auth-token", True),
        ("SENTRY_DSN", True),
        ("credentials", True),
        ("KEY_BINDINGS", False),
        ("key", False),
        ("MAX_TOKENS", False),
        ("max_tokens", False),
        ("tokens_in", False),
        ("PWD", False),
        ("AUTHOR", False),
        ("file_path", False),
        ("monkey", False),
        ("turkey_count", False),
        ("time_to_first_token_ms", False),
        ("TOKEN_LIMIT", False),
        ("TOKEN_URL", False),
        ("PASSWORD_FILE", False),
        ("SECRET_NAME", False),
    ],
)
def test_is_secret_name(name: str, secret: bool) -> None:
    assert is_secret_name(name) is secret


GOOGLE = "AI" + "za" + "Sy4" * 12
APIFY = "apify" + "_api_" + "Rt6" * 10
DAYTONA = "dtn" + "_" + "0af3" * 12


@pytest.mark.parametrize("key", [GOOGLE, APIFY, DAYTONA])
def test_sponsor_key_shapes(key):
    assert_clean(redact_text(f"using {key} now"), key)


@pytest.mark.parametrize(
    "line",
    [
        "3:SOME_API_KEY={}",  # grep -n
        ".env:3:SOME_API_KEY={}",  # grep -rn
        "+SOME_API_KEY={}",  # git diff
        "config/app.yaml-12-  api_key: {}",  # grep -C context
        "12-  api_key: {}",
        '{{"value": "{}", "name": "SOME_API_KEY"}}',
        "cur" + "l -sSu admin:{} https://example.com",
        "12:api_key: {}",
        "config/app.yaml:12:  api_key: {}",
        "+  api_key: {}",
        '+  api_key: "{}"',
        "password: '{}'",
        'api_key: "{}"  # the live one',
        r'{{"body": "{{\"api_key\": \"{}\"}}"}}',
        '{{"name": "SOME_API_KEY", "value": "{}"}}',
        "cur" + "l -s -u admin:{} https://example.com",
        "cur" + 'l --user "admin:{}" https://example.com',
    ],
)
@pytest.mark.parametrize("secret", [TOKEN, PASSWORD])
def test_secrets_behind_prefixes_and_in_nested_shapes(line, secret):
    out = redact_text(line.format(secret))
    assert_clean(out, secret)
    assert redact_text(out) == out


@pytest.mark.parametrize(
    "line",
    [
        "12:  title: A card title",
        'backend/app/state.py:40:    status: "done"',
        '{"name": "MAX_RETRIES", "value": "3"}',
        "curl -s http://localhost:8000/api/state",
        "curl -X POST http://localhost:8000/api/runs",
    ],
)
def test_prefixed_lines_without_a_secret_are_kept(line):
    assert redact_text(line) == line


def test_a_broken_emoji_is_made_sendable():
    out = redact_text("ok \ud83d then \U0001f600 and \u0107")
    assert out.encode("utf-8")
    assert out == "ok ? then \U0001f600 and \u0107"


def test_an_escaped_quote_does_not_end_a_nested_json_secret():
    inner = json.dumps({"password": 'fictional"tail9', "note": "kept"})
    out = redact_text(json.dumps({"body": inner}))
    assert "tail9" not in out
    assert json.loads(json.loads(out)["body"])["note"] == "kept"


# --- personal data: e-mail addresses and home directories ----------------------------------------

EMAIL = "jane.doe" + "@" + "example-mail.com"  # fictional


@pytest.mark.parametrize(
    "text",
    [
        f"Author: Jane Doe <{EMAIL}>",
        f"ping {EMAIL}, then the board",
        f'{{"email": "{EMAIL}"}}',
        f"Co-Authored-By: Jane <{EMAIL.upper()}>",
        "spoofed jane@evil-noreply.github.com address",
    ],
)
def test_email_addresses_are_redacted(text: str) -> None:
    out = redact_text(text)
    assert "jane.doe" not in out.lower()
    assert "example-mail" not in out.lower()
    assert "evil-noreply.github.com" not in out.lower()
    assert "[REDACTED:email]" in out


@pytest.mark.parametrize(
    "text",
    [
        "Co-Authored-By: Claude <noreply@anthropic.com>",
        "Co-authored-by: Codex <noreply@openai.com>",
        "git clone git@github.com:team/repo.git",
        "12345+jane@users.noreply.github.com",
        "\n@router.post('/api/runs')\ndef create(): ...",
        "pnpm add react@18.2.0 and @types/node",
        "ssh dime@10.12.3.111",
    ],
)
def test_non_personal_at_signs_are_kept(text: str) -> None:
    assert redact_text(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("/Users/jane/Desktop/repo/.env", "~/Desktop/repo/.env"),
        ("cd /home/jane/work && ls", "cd ~/work && ls"),
        ('{"cwd": "/Users/jane.doe"}', '{"cwd": "~"}'),
        ("file:///Users/jane/x.html", "file://~/x.html"),
        ("-rw-------@ 1 jane  staff  /Users/jane/.ssh/id", "-rw-------@ 1 jane  staff  ~/.ssh/id"),
    ],
)
def test_home_directories_become_tilde(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/home/page",
        "http://localhost:5173/Users/list",
        "src/home/view.tsx",
        "/Users/",
    ],
)
def test_paths_that_are_not_a_home_directory_are_kept(text: str) -> None:
    assert redact_text(text) == text


def test_redact_args_cleans_home_paths_and_emails() -> None:
    out = redact_args({"file_path": "/Users/jane/repo/a.py", "body": f"mail {EMAIL}"})
    assert out == {"file_path": "~/repo/a.py", "body": "mail [REDACTED:email]"}


@pytest.mark.parametrize(
    "text",
    [
        f"{EMAIL} /Users/jane/x",
        "/Users/a/Users/b",
        "/Users//Users/b",
        f"~/Users/jane {EMAIL}@{EMAIL}",
    ],
)
def test_personal_data_redaction_is_idempotent(text: str) -> None:
    once = redact_text(text)
    assert redact_text(once) == once


@pytest.mark.parametrize(
    "text",
    ["a@" * 50_000, "a." * 100_000 + "@", "x" * 100_000 + "@" + "b." * 50_000, "/Users/" * 30_000],
)
def test_personal_data_rules_do_not_backtrack(text: str) -> None:
    start = time.perf_counter()
    redact_text(text)
    assert time.perf_counter() - start < 1.0
