"""Shared fixtures: a small project with each supported language, and a fake chat API."""

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import structlog

from frugal_mcp.assist.client import OpenAiClient
from frugal_mcp.config import AssistSettings
from frugal_mcp.workspace import Workspace

FILES = {
    "app/__init__.py": "",
    "app/web.py": '''\
from app.urls import build


class Site:
    """Uses build in a docstring."""

    name: str = "x"

    @property
    def home(self) -> str:
        # build is only mentioned here
        return build("home")


def build_all(
    names: list[str],
) -> list[str]:
    return [build(n) for n in names]
''',
    "app/urls.py": "def build(name: str) -> str:\n    return f'/{name}'\n",
    "infra/main.tf": """\
variable "region" {
  type    = string
  default = "us-east-1"
}

locals {
  zone = "${var.region}a" # not var.region here
}

resource "aws_instance" "web" {
  availability_zone = local.zone
}

module "net" {
  source = "./net"
  region = var.region
}

output "web_id" {
  value = aws_instance.web.id
}
""",
    "infra/net/outputs.tf": 'output "vpc_id" {\n  value = 1\n}\n',
    "infra/use.tf": 'provider "aws" {\n  alias = "west"\n}\n\nresource "x" "y" {\n'
    "  vpc      = module.net.vpc_id\n  provider = aws.west\n}\n",
    "infra/prod.tfvars": 'region = "eu-west-1"\n',
    "site.yml": """\
- name: Web servers
  hosts: web
  vars:
    port: 80
  roles:
    - nginx
  tasks:
    - name: Show port
      ansible.builtin.debug:
        msg: "{{ port }}"
""",
    "roles/nginx/tasks/main.yml": """\
- name: Install nginx
  ansible.builtin.package:
    name: nginx
  register: installed
  notify: Restart nginx

- name: Configure
  when: installed is changed
  block:
    - name: Write config
      ansible.builtin.template:
        src: nginx.conf.j2
        dest: /etc/nginx/nginx.conf
      notify:
        - Restart nginx
""",
    "roles/nginx/handlers/main.yml": "- name: Restart nginx\n  service:\n    name: nginx\n",
    "roles/nginx/templates/nginx.conf.j2": "listen {{ port }};\n",
    "README.md": "# Title\n\ntext\n\n## Usage\n\n```sh\n# not a heading\n```\n\n## License\n",
}


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    """A project directory with files in every supported language."""
    root = tmp_path.resolve() / "project"
    for name, content in FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    return Workspace(root)


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep tests away from the developer's own configuration, usage records and keychain."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for name in ("FRUGAL_MCP_CONFIG", "FRUGAL_MCP_WORKSPACE", "FRUGAL_MCP_API_KEY", "PLUGIN_ROOT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("keyring.get_password", lambda service, user: None)
    monkeypatch.setattr("frugal_mcp.assist.client.RETRY_PAUSE", 0.0)
    yield
    # Commands configure logging for the whole process, to a stream that pytest closes.
    structlog.reset_defaults()


def sse(*parts: str, finish: str = "stop") -> httpx.Response:
    """Build a streamed chat completion."""
    events: list[dict[str, Any]] = [{"choices": [{"delta": {"content": part}}]} for part in parts]
    events.append({"choices": [{"delta": {}, "finish_reason": finish}]})
    lines = [f"data: {json.dumps(event)}\n\n" for event in events]
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text="".join([": keep-alive\n\n", *lines, "data: [DONE]\n\n"]),
    )


class FakeChatApi:
    """An OpenAI-compatible API that replies with whatever ``reply`` returns."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []
        self.reply: Callable[[dict[str, Any]], httpx.Response] = lambda body: sse("fine")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        self.requests.append(json.loads(request.content))
        self.headers.append(request.headers)
        return self.reply(self.requests[-1])

    @property
    def transport(self) -> httpx.MockTransport:
        """Transport that routes requests here."""
        return httpx.MockTransport(self)

    def prompts(self) -> list[str]:
        """The user message of each request."""
        return [request["messages"][1]["content"] for request in self.requests]


@pytest.fixture
def chat_api() -> FakeChatApi:
    """A fake chat API."""
    return FakeChatApi()


@pytest.fixture
def settings() -> AssistSettings:
    """Two models, of which only the first accepts images."""
    return AssistSettings.model_validate(
        {
            "base_url": "https://llm.example.com/v1",
            "models": [
                {"name": "large", "context_tokens": 8_000, "vision": True},
                {"name": "small", "context_tokens": 8_000, "extra_body": {"temperature": 0}},
            ],
        }
    )


@pytest.fixture
def client(chat_api: FakeChatApi, settings: AssistSettings) -> OpenAiClient:
    """A client for the fake chat API."""
    return OpenAiClient(settings, lambda: "the-key", chat_api.transport)
