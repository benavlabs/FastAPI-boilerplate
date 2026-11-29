"""What the generated compose files say about running this app behind a proxy.

The templates are rendered with the generator context of catalog spec 6.2, under
``StrictUndefined``: a template that reaches for anything the tool doesn't pass fails here.
"""

import ast
import itertools
import os
import re
import shlex
import subprocess
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

REPO_ROOT = Path(__file__).resolve().parents[2]

CATALOG = tomllib.loads((REPO_ROOT / "blueprint.toml").read_text())

TEMPLATES = Path(__file__).resolve().parents[1] / "templates" / "deploy"

INTERNAL_SUBNET = "172.31.240.0/24"
"""The default of the ``internal_subnet`` param."""

TASKIQ_SERVICES = ("scheduler", "worker")
"""What the taskiq feature puts in ``services``."""

MODES = ("local", "prod", "nginx")

PRODUCTION_MODES = ("prod", "nginx")

APP_CONTAINERS = ("api", "worker", "scheduler")
"""The containers that run the project's code, and so connect to what a choice brings."""

HOST_SETTINGS = {"memcached": "CACHE_MEMCACHED_HOST", "rabbitmq": "TASKIQ_RABBITMQ_HOST"}
"""The setting that points the app at each service an option's value brings."""


def _context(
    features: tuple[str, ...] = ("accounts", "taskiq"),
    services: tuple[str, ...] = TASKIQ_SERVICES,
    options: dict[str, str] | None = None,
    **params: Any,
) -> dict[str, Any]:
    """The spec 6.2 context, as the tool builds it for a generator."""
    return {
        "project": {"name": "example", "slug": "example"},
        "blueprint": {"name": CATALOG["blueprint"]["name"], "version": CATALOG["blueprint"]["version"]},
        "fastro": {"version": "0.1.0"},
        "features": list(features),
        "options": options or {},
        "services": sorted(services),
        "params": {"api_port": 8000, "workers": 4, "internal_subnet": INTERNAL_SUBNET, **params},
        "has": lambda name: name in features,
    }


def _render(template: str, **overrides: Any) -> str:
    environment = Environment(
        loader=FileSystemLoader(TEMPLATES),
        keep_trailing_newline=True,
        undefined=StrictUndefined,
    )

    return environment.get_template(template).render(_context(**overrides))


def _compose(mode: str, **overrides: Any) -> dict:
    return yaml.safe_load(_render(f"{mode}/docker-compose.yml.j2", **overrides))


@pytest.mark.parametrize("mode", ["prod", "nginx"])
def test_the_api_reports_whether_it_is_ready(mode: str):
    """Compose has no way to hold traffic back without one."""
    healthcheck = _compose(mode)["services"]["api"]["healthcheck"]

    assert "/health/ready" in " ".join(healthcheck["test"])


@pytest.mark.parametrize("mode", ["prod", "nginx"])
def test_the_worker_does_not_run_as_root(mode: str):
    """The base stage has no USER, so building the worker from it would run it as root."""
    assert _compose(mode)["services"]["worker"]["build"]["target"] == "prod"


def test_behind_nginx_the_app_is_told_how_many_proxies_it_sits_behind():
    """Without this every client looks like the nginx container, and one attacker locks everyone out."""
    api = _compose("nginx")["services"]["api"]["environment"]

    assert api["TRUSTED_PROXY_HOPS"] == "1"


def test_forwarded_headers_are_trusted_only_from_the_compose_network():
    """With a wildcard, uvicorn reads the leftmost X-Forwarded-For entry, which the client sets."""
    compose = _compose("nginx")

    assert compose["services"]["api"]["environment"]["FORWARDED_ALLOW_IPS"] == INTERNAL_SUBNET
    assert compose["networks"]["default"]["ipam"]["config"] == [{"subnet": INTERNAL_SUBNET}]


def test_nginx_hides_its_version():
    assert "server_tokens off;" in _render("nginx/nginx/default.conf.j2")


def test_the_local_compose_does_not_claim_a_proxy():
    """Nothing sits in front of it, so trusting forwarded headers would let a client forge its IP."""
    api = _compose("local")["services"]["api"]

    assert "TRUSTED_PROXY_HOPS" not in api.get("environment", {})


def test_the_local_compose_publishes_its_databases_to_the_host_only():
    """Every port but the API's is bound to the loopback address, whichever services the choices bring."""
    services = _compose("local", services=(*TASKIQ_SERVICES, *_option_services()))["services"]
    published = {name: service["ports"] for name, service in services.items() if name != "api" and "ports" in service}

    assert published["postgres"] == ["127.0.0.1:5432:5432"]
    assert published["redis"] == ["127.0.0.1:6379:6379"]
    assert set(_option_services()) <= set(published)
    for name, ports in published.items():
        assert all(port.startswith("127.0.0.1:") for port in ports), name


@pytest.mark.parametrize(("mode", "entrypoint"), [("prod", "api"), ("nginx", "nginx")])
def test_a_production_stack_publishes_only_its_entrypoint(mode: str, entrypoint: str):
    """Postgres and Redis, and whatever the choices bring, are reached on the compose network only:
    a published database port is a database on the host's public address."""
    services = _compose(mode, services=(*TASKIQ_SERVICES, *_option_services()))["services"]
    published = {name for name, service in services.items() if "ports" in service}

    assert {"postgres", "redis", *_option_services()} <= set(services)
    assert published == {entrypoint}
    assert [name for name, service in services.items() if "network_mode" in service] == []


def test_nginx_sends_only_the_address_it_saw():
    """A client's own X-Forwarded-For must not reach the app as its address."""
    conf = _render("nginx/nginx/default.conf.j2")

    assert "proxy_set_header X-Forwarded-For $remote_addr;" in conf
    assert "$proxy_add_x_forwarded_for" not in conf


def test_the_compose_network_quotes_the_subnet():
    rendered = _render("nginx/docker-compose.yml.j2")

    assert f'- subnet: "{INTERNAL_SUBNET}"' in rendered


SCHEDULER_COMMAND = "taskiq scheduler src.infrastructure.taskiq.scheduler:scheduler"


@pytest.mark.parametrize("mode", ["local", "prod", "nginx"])
def test_a_project_with_taskiq_gets_one_scheduler(mode: str):
    """Every schedule fires once per scheduler, so the stack runs a single one."""
    scheduler = _compose(mode)["services"]["scheduler"]

    assert SCHEDULER_COMMAND in " ".join(scheduler["command"].split())
    assert "deploy" not in scheduler


@pytest.mark.parametrize("mode", ["local", "prod", "nginx"])
def test_a_project_without_taskiq_gets_neither_worker_nor_scheduler(mode: str):
    services = _compose(mode, features=("accounts",), services=())["services"]

    assert "worker" not in services
    assert "scheduler" not in services
    assert "api" in services


@pytest.mark.parametrize("mode", ["prod", "nginx"])
def test_the_migration_runner_waits_to_be_asked(mode: str):
    """A deploy runs it and only then restarts, so a failed migration leaves the old code serving."""
    migrate = _compose(mode)["services"]["migrate"]

    assert migrate["profiles"] == ["migrate"]
    assert migrate["build"]["target"] == "migrate"


@pytest.mark.parametrize("mode", ["local", "prod", "nginx"])
def test_nothing_depends_on_a_service_behind_a_profile(mode: str):
    """Compose refuses the whole project when a service it starts depends on a profiled one."""
    services = _compose(mode)["services"]
    behind_a_profile = {name for name, service in services.items() if service.get("profiles")}

    for name, service in services.items():
        assert behind_a_profile.isdisjoint(service.get("depends_on", {})), name


@pytest.mark.parametrize("mode", ["local", "prod", "nginx"])
def test_the_database_is_handed_its_credentials_and_nothing_else(mode: str):
    """The image creates the user and database it is handed, so they are the ones the app connects with from
    ``backend/.env``, which every compose command reads; the rest of the file stays out of the container."""
    postgres = _compose(mode)["services"]["postgres"]
    handed = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")

    assert "env_file" not in postgres
    assert _environment(postgres) == {name: _handed_as(mode, name, _core_default(name)) for name in handed}
    assert _read_from_env_file(postgres) == set(handed)


@pytest.mark.parametrize("mode", ["local", "prod", "nginx"])
def test_the_database_probe_reads_the_user_inside_the_container(mode: str):
    """A probe interpolated by compose asks for ``postgres`` whatever ``POSTGRES_USER`` says."""
    probe = " ".join(_compose(mode)["services"]["postgres"]["healthcheck"]["test"])

    assert "$${POSTGRES_USER" in probe


@pytest.mark.parametrize("mode", ["local", "prod", "nginx"])
def test_the_compose_project_is_named_after_the_project(mode: str):
    """The slug is what compose accepts as a project name, and what the nginx upstream is keyed on."""
    assert _compose(mode)["name"] == "example"


def test_the_api_runs_the_workers_the_params_asked_for():
    """``workers`` and ``api_port`` are generator params, so a flag has to reach the template."""
    compose = _compose("prod", workers=7, api_port=9001)

    assert compose["services"]["api"]["environment"]["WORKERS"] == "7"
    assert compose["services"]["api"]["ports"] == ["9001:8000"]


@pytest.mark.parametrize("mode", ["local", "prod", "nginx"])
def test_each_background_service_follows_its_own_entry(mode: str):
    """The blocks are keyed on ``services``, not on the feature, so one without the other works."""
    services = _compose(mode, services=("worker",))["services"]

    assert "worker" in services
    assert "scheduler" not in services


def _option_services() -> list[str]:
    """Every service some option's value brings."""
    return sorted(
        {
            service
            for feature in CATALOG["features"].values()
            for option in feature.get("options", {}).values()
            for services in option.get("services", {}).values()
            for service in services
        }
    )


def _catalog_services(features: tuple[str, ...], options: dict[str, str]) -> set[str]:
    """What spec 6.2 puts in ``services``: each chosen feature's own and its options' for the values chosen."""
    services: set[str] = set()
    for name in features:
        feature = CATALOG["features"][name]
        assert all("services" not in when for when in feature.get("when", [])), f"{name}: read the when's condition"
        services.update(feature.get("services", []))
        for option_name, option in feature.get("options", {}).items():
            chosen = options.get(f"{name}.{option_name}", option["default"])
            services.update(option.get("services", {}).get(chosen, []))

    return services


def _selections() -> Iterator[tuple[tuple[str, ...], dict[str, str]]]:
    """No feature, then each feature that brings services at its defaults and at every value of every option."""
    yield (), {}
    for name, feature in CATALOG["features"].items():
        options = feature.get("options", {})
        if not feature.get("services") and not any(option.get("services") for option in options.values()):
            continue
        yield (name,), {}
        for option_name, option in options.items():
            for choice in option["choices"]:
                yield (name,), {f"{name}.{option_name}": choice}


SELECTIONS = list(_selections())


def _selection_id(features: tuple[str, ...], options: dict[str, str]) -> str:
    return ",".join([*features, *(f"{option}={value}" for option, value in options.items())]) or "none"


def test_some_choice_brings_a_service():
    """The tests built on the list would check nothing if a renamed key left it empty."""
    assert _option_services()


HEADER_NAMES = {
    "api": "API",
    "migrate": "migration",
    "worker": "Taskiq worker",
    "scheduler": "scheduler",
    "postgres": "Postgres",
    "redis": "Redis",
    "memcached": "Memcached",
    "rabbitmq": "RabbitMQ",
    "nginx": "nginx reverse proxy",
}
"""How a compose file's opening comment names each service it may run."""


def _header(rendered: str) -> str:
    return " ".join(line.lstrip("# ") for line in rendered.split("\n\n", 1)[0].splitlines())


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(("features", "options"), SELECTIONS, ids=[_selection_id(*selection) for selection in SELECTIONS])
def test_each_compose_file_says_in_its_opening_comment_what_it_runs(
    mode: str, features: tuple[str, ...], options: dict[str, str]
):
    """The comment lands in every generated project, so it names what that project's file runs and nothing else."""
    services = tuple(sorted(_catalog_services(features, options)))
    rendered = _render(f"{mode}/docker-compose.yml.j2", features=features, options=options, services=services)
    header = _header(rendered)
    running = set(yaml.safe_load(rendered)["services"])

    assert set(HEADER_NAMES) >= running
    for name, words in HEADER_NAMES.items():
        assert (words in header) is (name in running), (name, header)
    assert "\u2014" not in rendered


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(("features", "options"), SELECTIONS, ids=[_selection_id(*selection) for selection in SELECTIONS])
def test_the_compose_runs_the_services_the_catalog_gives_each_choice(
    mode: str, features: tuple[str, ...], options: dict[str, str]
):
    """A service the catalog names that no template renders never starts, and the app waits on it or can't reach it."""
    base = set(_compose(mode, features=(), services=())["services"])
    services = _catalog_services(features, options)
    compose = _compose(mode, features=features, options=options, services=tuple(sorted(services)))

    assert base.isdisjoint(_option_services())
    assert set(compose["services"]) - base == services
    for name, service in compose["services"].items():
        assert set(service.get("depends_on", {})) <= set(compose["services"]), name
        for volume in service.get("volumes", []):
            source = volume.split(":")[0]
            assert source.startswith(".") or source in (compose.get("volumes") or {}), (name, source)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("brought", _option_services())
def test_each_app_container_is_pointed_at_and_waits_for_a_service_a_choice_brings(mode: str, brought: str):
    """The settings default to localhost, which inside a container is the container itself."""
    services = _compose(mode, services=(*TASKIQ_SERVICES, brought))["services"]

    assert services[brought]["healthcheck"]
    for name in APP_CONTAINERS:
        assert services[name]["environment"][HOST_SETTINGS[brought]] == brought, name
        assert services[name]["depends_on"][brought] == {"condition": "service_healthy"}, name


@pytest.mark.parametrize("mode", ["prod", "nginx"])
@pytest.mark.parametrize("brought", _option_services())
def test_a_production_stack_keeps_a_service_a_choice_brings_off_the_host_and_restarts_it(mode: str, brought: str):
    """Neither Memcached nor a broker on the compose network has to be reachable from outside it."""
    service = _compose(mode, services=(*TASKIQ_SERVICES, brought))["services"][brought]

    assert service["restart"] == "unless-stopped"


@pytest.mark.parametrize("mode", MODES)
def test_without_the_choice_no_app_container_names_its_service(mode: str):
    services = _compose(mode)["services"]

    for name in APP_CONTAINERS:
        for brought, setting in HOST_SETTINGS.items():
            assert setting not in services[name]["environment"], name
            assert brought not in services[name]["depends_on"], name


TASKIQ_SETTINGS = REPO_ROOT / "backend" / "src" / "infrastructure" / "taskiq" / "settings.py"

ENV_FILE_FLAG = "--env-file ./backend/.env"
"""What every compose command passes, so compose reads the values a service is handed from ``backend/.env``."""


def _environment(service: dict) -> dict[str, str | None]:
    """A service's environment entries, a valueless one included: compose fills that one from ``--env-file`` too."""
    environment = service.get("environment", {})
    assert isinstance(environment, dict)
    return environment


def _read_from_env_file(service: dict) -> set[str]:
    """Every variable a service's rendered definition has compose read, wherever it sits."""
    return set(re.findall(r"(?<!\$)\$\{(\w+)", yaml.safe_dump(service)))


@pytest.mark.parametrize("mode", MODES)
def test_the_broker_is_handed_its_credentials_and_nothing_else(mode: str):
    """The image creates the user it is handed, so it has to be the one the app logs in as from ``backend/.env``;
    each comes through its own entry, and the rest of the file stays out of the container."""
    rabbitmq = _compose(mode, services=(*TASKIQ_SERVICES, "rabbitmq"))["services"]["rabbitmq"]

    assert "env_file" not in rabbitmq
    assert "entrypoint" not in rabbitmq and "command" not in rabbitmq
    assert _environment(rabbitmq) == {
        "RABBITMQ_DEFAULT_USER": _handed_as(mode, "TASKIQ_RABBITMQ_USER", _setting_default("TASKIQ_RABBITMQ_USER")),
        "RABBITMQ_DEFAULT_PASS": _handed_as(mode, "TASKIQ_RABBITMQ_PASSWORD", _setting_default("TASKIQ_RABBITMQ_PASSWORD")),
        "RABBITMQ_DEFAULT_VHOST": _handed_as(mode, "TASKIQ_RABBITMQ_VHOST", _setting_default("TASKIQ_RABBITMQ_VHOST")),
    }
    assert _read_from_env_file(rabbitmq) == {"TASKIQ_RABBITMQ_USER", "TASKIQ_RABBITMQ_PASSWORD", "TASKIQ_RABBITMQ_VHOST"}


@pytest.mark.parametrize("mode", MODES)
def test_a_compose_command_without_the_environment_file_stops_before_it_starts_anything(mode: str):
    """Without the flag every key would read empty, and Redis would come back up without its password, so the
    file requires a value ``backend/.env.example`` always sets and says what to run instead."""
    compose = _compose(mode)
    required = {
        name: re.fullmatch(r"\$\{(\w+):\?(.+)\}", str(value))
        for name, value in compose.items()
        if name.startswith("x-") and ":?" in str(value)
    }
    shipped = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", (REPO_ROOT / "backend" / ".env.example").read_text(), re.M))

    assert len(required) == 1
    ((_, guard),) = required.items()
    assert guard is not None and guard[1] in shipped
    assert f"docker compose {ENV_FILE_FLAG}" in guard[2]


@pytest.mark.parametrize("mode", MODES)
def test_each_app_container_still_reads_the_whole_environment_file(mode: str):
    """The app's own settings come from all of ``backend/.env``."""
    compose = _compose(mode, services=(*TASKIQ_SERVICES, "rabbitmq"))
    app_containers = [name for name in (*APP_CONTAINERS, "migrate") if name in compose["services"]]

    assert set(app_containers) >= {"api", "worker", "scheduler"}
    assert all(compose["services"][name]["env_file"] == ["./backend/.env"] for name in app_containers)


def _pages_that_show_compose_commands() -> list[Path]:
    """Every file a reader runs compose from: each Markdown page but the changelog, what ships to a generated
    project, the deploy templates and ``backend/.env.example``."""
    tracked = subprocess.run(["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout
    return [
        REPO_ROOT / name
        for name in tracked.splitlines()
        if (name.endswith(".md") and name != "docs/changelog.md")
        or name.startswith(("blueprint/overlay/", "blueprint/templates/deploy/"))
        or name == "backend/.env.example"
    ]


@pytest.mark.parametrize("mode", MODES)
def test_each_compose_file_says_in_its_opening_comment_how_to_run_it(mode: str):
    assert f"`docker compose {ENV_FILE_FLAG} ...`" in _header(_render(f"{mode}/docker-compose.yml.j2"))


def test_every_compose_command_reads_the_environment_file():
    """Compose reads the redis and rabbitmq containers' keys from ``backend/.env`` only when told to, so a
    command without the flag starts them without their passwords."""
    bare = [
        (page.relative_to(REPO_ROOT).as_posix(), " ".join(command.split()))
        for page in _pages_that_show_compose_commands()
        for command in re.findall(r"docker[\s-]+compose\s+(?![`\s#]|-\s)(--?[a-z][\w.-]*(?:\s+\S+)?|\S+)", page.read_text())
        if not re.match(rf"{re.escape(ENV_FILE_FLAG)}(?![\w./-])", " ".join(command.split()))
    ]

    assert len(_pages_that_show_compose_commands()) > 10
    assert bare == []


CORE_SETTINGS = REPO_ROOT / "backend" / "src" / "infrastructure" / "config" / "base.py"


def _core_default(name: str) -> str:
    """The default the core settings give ``name``, which the app connects with when ``backend/.env`` leaves it out."""
    (default,) = [
        node.value.value
        for node in ast.walk(ast.parse(CORE_SETTINGS.read_text()))
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == name
        and isinstance(node.value, ast.Constant)
    ]
    assert isinstance(default, str), (name, default)

    return default


REQUIRED_IN_PRODUCTION = ("POSTGRES_PASSWORD", "TASKIQ_RABBITMQ_USER", "TASKIQ_RABBITMQ_PASSWORD")
"""What the ``prod`` and ``nginx`` stacks refuse to start without: a database or broker created with the default
credentials keeps them, and running the right command later doesn't change them."""

ENVIRONMENT_FILE = {"ENVIRONMENT": "production", **dict.fromkeys(REQUIRED_IN_PRODUCTION, "set-in-backend-env")}


def _handed_as(mode: str, name: str, default: str) -> str:
    """How a stack hands ``name``: required in ``prod`` and ``nginx`` where it is a credential, else with its default."""
    if mode in PRODUCTION_MODES and name in REQUIRED_IN_PRODUCTION:
        return f"${{{name}:?set {name} in backend/.env and run compose as docker compose {ENV_FILE_FLAG}}}"
    return f"${{{name}:-{default}}}"


class _Missing(Exception):
    """Compose refusing a file because a required variable has no value."""


def _interpolated(rendered: str, environment: dict[str, str]) -> str:
    """The file as compose interpolates it from ``environment``: ``$$`` is a literal ``$``, ``:-`` and ``-`` fall
    back when the value is empty or unset, and ``:?`` and ``?`` refuse the whole file."""

    def value(match: re.Match[str]) -> str:
        name, operator, word = match[1], match[2] or "", match[3] or ""
        found = environment.get(name)
        empty = found is None or (found == "" and operator.startswith(":"))
        if operator.endswith("?") and empty:
            raise _Missing(f"required variable {name} is missing a value: {word}")
        if operator.endswith("-") and empty:
            return word
        return found or ""

    escaped = rendered.replace("$$", "\0")
    return re.sub(r"\$\{(\w+)(?:(:?[-?])([^}]*))?\}", value, escaped).replace("\0", "$")


@pytest.mark.parametrize("missing", REQUIRED_IN_PRODUCTION)
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_stops_before_it_creates_a_database_or_broker_with_default_credentials(mode: str, missing: str):
    rendered = _render(f"{mode}/docker-compose.yml.j2", services=(*TASKIQ_SERVICES, "rabbitmq"))
    without = {name: value for name, value in ENVIRONMENT_FILE.items() if name != missing}

    with pytest.raises(_Missing, match=rf"{missing} is missing a value: .*backend/\.env.*docker compose {ENV_FILE_FLAG}"):
        _interpolated(rendered, without)
    with pytest.raises(_Missing, match=missing):
        _interpolated(rendered, without | {missing: ""})
    assert yaml.safe_load(_interpolated(rendered, ENVIRONMENT_FILE))["services"]["postgres"]


ENV_EXAMPLE = REPO_ROOT / "backend" / ".env.example"


def _copied_env_example() -> dict[str, str]:
    """What compose reads from a ``backend/.env`` copied from ``backend/.env.example``: its live lines."""
    return dict(line.split("=", 1) for line in ENV_EXAMPLE.read_text().splitlines() if re.match(r"^[A-Z][A-Z0-9_]*=", line))


def test_a_copied_env_example_starts_the_local_stack_and_stops_the_production_ones():
    """A database or broker created with a default keeps it, so the example sets none of the credentials the
    production stacks require: they stop before any volume exists, and the local stack starts on its defaults."""
    copied = _copied_env_example()
    services = (*TASKIQ_SERVICES, "rabbitmq")

    assert not set(REQUIRED_IN_PRODUCTION) & set(copied)
    assert yaml.safe_load(_interpolated(_render("local/docker-compose.yml.j2", services=services), copied))["services"]
    for mode in PRODUCTION_MODES:
        with pytest.raises(_Missing, match=rf"({'|'.join(REQUIRED_IN_PRODUCTION)}) is missing"):
            _interpolated(_render(f"{mode}/docker-compose.yml.j2", services=services), copied)


@pytest.mark.parametrize("name", REQUIRED_IN_PRODUCTION)
def test_the_env_example_shows_each_production_credential_commented_out_under_a_line_that_asks_for_it(name: str):
    lines = ENV_EXAMPLE.read_text().splitlines()
    (number,) = [index for index, line in enumerate(lines) if line == f"# {name}="]
    above = list(itertools.takewhile(lambda line: line.startswith("#"), reversed(lines[:number])))

    default = _core_default(name) if name.startswith("POSTGRES_") else _setting_default(name)

    assert any("production" in line.lower() and "set" in line and default in line for line in above)


def test_the_local_stack_starts_on_the_default_credentials():
    rendered = _render("local/docker-compose.yml.j2", services=(*TASKIQ_SERVICES, "rabbitmq"))

    services = yaml.safe_load(_interpolated(rendered, {"ENVIRONMENT": "development"}))["services"]

    assert services["postgres"]["environment"]["POSTGRES_PASSWORD"] == _core_default("POSTGRES_PASSWORD")
    assert services["rabbitmq"]["environment"]["RABBITMQ_DEFAULT_USER"] == _setting_default("TASKIQ_RABBITMQ_USER")


@pytest.mark.parametrize("mode", MODES)
def test_only_the_credentials_and_the_flag_guard_are_required(mode: str):
    rendered = _render(f"{mode}/docker-compose.yml.j2", services=(*TASKIQ_SERVICES, "rabbitmq"))
    required = set(re.findall(r"(?<!\$)\$\{(\w+):\?", rendered))

    assert required == {"ENVIRONMENT", *(REQUIRED_IN_PRODUCTION if mode in PRODUCTION_MODES else ())}


def _setting_default(name: str) -> str:
    """The default ``TaskiqSettings`` gives ``name``, which the app logs in with when ``backend/.env`` leaves it out."""
    tree = ast.parse(TASKIQ_SETTINGS.read_text())
    (default,) = [
        node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == name
        and isinstance(node.value, ast.Constant)
    ]
    assert isinstance(default, str), (name, default)

    return default


@pytest.mark.parametrize("mode", MODES)
def test_the_broker_keeps_its_queues_across_a_recreate(mode: str):
    """RabbitMQ keeps its data under its node name, which follows the hostname a recreated container would change."""
    compose = _compose(mode, services=(*TASKIQ_SERVICES, "rabbitmq"))
    rabbitmq = compose["services"]["rabbitmq"]

    assert rabbitmq["hostname"] == "rabbitmq"
    assert any(volume.endswith(":/var/lib/rabbitmq") for volume in rabbitmq["volumes"])


DOCKER_PAGE = REPO_ROOT / "docs" / "user-guide" / "configuration" / "docker-setup.md"


def _bringing_choice(service: str) -> str:
    """The ``feature.option=value`` whose value brings ``service``."""
    (choice,) = [
        f"{feature_name}.{option_name}={value}"
        for feature_name, feature in CATALOG["features"].items()
        for option_name, option in feature.get("options", {}).items()
        for value, services in option.get("services", {}).items()
        if service in services
    ]
    return choice


@pytest.mark.parametrize("brought", _option_services())
def test_the_docker_page_names_the_choice_that_brings_each_service_and_shows_none_to_add(brought: str):
    """The generated file already runs it, so a block to paste in would run it twice or differently."""
    page = DOCKER_PAGE.read_text()
    entry = re.search(rf"^### `{brought}`.*?(?=^#)", page, re.M | re.S)
    service = _compose("local", services=(*TASKIQ_SERVICES, brought))["services"][brought]
    volumes = [volume.split(":")[0] for volume in service.get("volumes", [])]

    assert entry is not None
    assert f"`{_bringing_choice(brought)}`" in entry[0]
    assert f"`{service['image']}`" in entry[0]
    assert f"`{HOST_SETTINGS[brought]}={brought}`" in entry[0]
    assert all(f"`{volume}`" in entry[0] for volume in volumes)
    assert not re.search(rf"^```ya?ml\n(?:(?!^```).)*?^\s+{brought}:\s*$", page, re.M | re.S)


def test_the_docker_page_says_how_to_change_the_broker_user_once_it_exists():
    """The image creates the user only in an empty data volume, so a later change to ``backend/.env`` alone
    leaves the app logging in as a user the broker doesn't have."""
    entry = re.search(r"^### `rabbitmq`.*?(?=^#)", DOCKER_PAGE.read_text(), re.M | re.S)

    assert entry is not None
    assert "`rabbitmqctl`" in entry[0]
    assert f"`docker compose {ENV_FILE_FLAG} down -v`" in entry[0]


STRANGE_PASSWORD = "p'w\"q z$x"
"""A password holding a quote of each kind, a space and a dollar sign."""

SESSION_PASSWORD = "SESSION_REDIS_PASSWORD"
"""The one Redis password that may belong to another Redis: ``SESSION_REDIS_URL`` or ``SESSION_REDIS_HOST`` can send
sessions elsewhere, while the stack pins the cache's, the limiter's and the broker's hosts to ``redis``."""

ELSEWHERE = (
    {"SESSION_REDIS_HOST": "sessions.example.com"},
    {"SESSION_REDIS_URL": "rediss://:other@sessions.example.com:6380/0"},
    {"SESSION_REDIS_URL": "rediss://:other@redis.example.com:6380/0"},
)


def _redis_password_settings() -> list[str]:
    """Every ``*_REDIS_PASSWORD`` a backend settings class declares, each one a password the app connects to Redis with."""
    return sorted(
        node.target.id
        for path in (REPO_ROOT / "backend" / "src").rglob("settings.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id.endswith("_REDIS_PASSWORD")
    )


def _stand_ins(tmp_path: Path, reply: str = "PONG") -> dict[str, str]:
    """A ``PATH`` whose ``docker-entrypoint.sh`` prints the arguments it is handed and whose ``redis-cli`` gives ``reply``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "docker-entrypoint.sh").write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
    (bin_dir / "redis-cli").write_text(f"#!/bin/sh\necho {shlex.quote(reply)}\n")
    for stand_in in bin_dir.iterdir():
        stand_in.chmod(0o755)

    return {"PATH": f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin"}


REDIS_FEATURES = ("accounts", "cache", "taskiq")
"""Every feature with a connection to the stack's Redis: sessions and the limiter, the cache, the broker."""


def _redis(mode: str, **overrides: Any) -> dict:
    """The stack's Redis service, for a project with every feature that connects to it unless ``overrides`` say."""
    return _compose(mode, **({"features": REDIS_FEATURES} | overrides))["services"]["redis"]


def _as_compose_hands_it(text: str) -> str:
    """Compose reads ``$$`` as a literal ``$`` and every other ``$`` from the shell that runs it."""
    return text.replace("$$", "$")


def _redis_start(mode: str, tmp_path: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    """Run the stack's Redis entrypoint as the container would, with ``environment`` read from ``backend/.env``."""
    return _redis_start_for(list(REDIS_FEATURES), mode, tmp_path, environment)


def _redis_start_for(
    features: list[str], mode: str, tmp_path: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """The same, for a project that selected ``features``."""
    shell, flag, script = _redis(mode, features=tuple(features))["entrypoint"]

    return subprocess.run(
        [shell, flag, _as_compose_hands_it(script)],
        env=_stand_ins(tmp_path) | environment,
        capture_output=True,
        text=True,
        timeout=10,
    )


BACKENDS = {
    "CACHE_REDIS_PASSWORD": ("cache", "CACHE_BACKEND", "CacheBackend"),
    "RATE_LIMITER_REDIS_PASSWORD": ("auth", "RATE_LIMITER_BACKEND", "RateLimiterBackend"),
    "TASKIQ_REDIS_PASSWORD": ("taskiq", "TASKIQ_BROKER_TYPE", "TaskiqBrokerType"),
    "SESSION_REDIS_PASSWORD": ("auth", "SESSION_BACKEND", "SessionBackend"),
}
"""Each Redis password, with the feature whose settings choose where it connects: the setting and its enum."""

ENUMS = REPO_ROOT / "backend" / "src" / "infrastructure" / "config" / "enums.py"


def _enum_values(enum: str) -> dict[str, str]:
    """Each member of ``enum`` in ``config/enums.py`` with its value."""
    return {
        item.targets[0].id: item.value.value
        for node in ast.walk(ast.parse(ENUMS.read_text()))
        if isinstance(node, ast.ClassDef) and node.name == enum
        for item in node.body
        if isinstance(item, ast.Assign)
        and isinstance(item.targets[0], ast.Name)
        and isinstance(item.value, ast.Constant)
        and isinstance(item.value.value, str)
    }


BACKENDS_ELSEWHERE = [
    (password, setting, value)
    for password, (_, setting, enum) in BACKENDS.items()
    if setting != "SESSION_BACKEND"
    for member, value in _enum_values(enum).items()
    if member != "REDIS"
]
"""Every backend other than Redis each of the cache, the limiter and the broker can choose, with its password."""

REDIS_HANDED = {
    *BACKENDS,
    *(setting for _, setting, _ in BACKENDS.values()),
    "SESSION_REDIS_URL",
    "SESSION_REDIS_HOST",
}
"""What the stack's Redis reads from ``backend/.env``: the passwords, whether each one's feature is on Redis, and
where sessions connect."""


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_redis_is_handed_its_passwords_and_nothing_else(mode: str):
    """Each key comes through its own entry, so the rest of ``backend/.env`` stays out of the container; the
    script reads them escaped, and the image's own entrypoint starts Redis, so it still drops root."""
    redis = _redis(mode)

    assert "env_file" not in redis and "command" not in redis
    assert _environment(redis) == {name: f"${{{name}:-}}" for name in REDIS_HANDED}
    assert _read_from_env_file(redis) == REDIS_HANDED
    assert _handed_for(REDIS_FEATURES) == REDIS_HANDED
    assert set(_redis_password_settings()) <= REDIS_HANDED
    assert redis["entrypoint"][:2] == ["sh", "-c"]


def test_the_local_stack_redis_reads_nothing_from_the_environment_file():
    redis = _redis("local")

    assert "env_file" not in redis and "environment" not in redis
    assert _read_from_env_file(redis) == set()


@pytest.mark.parametrize("name", _redis_password_settings())
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_redis_requires_each_password_the_app_connects_with(mode: str, name: str, tmp_path: Path):
    started = _redis_start(mode, tmp_path, **{name: STRANGE_PASSWORD})

    assert started.returncode == 0, started.stderr
    assert started.stdout.splitlines() == ["redis-server", "--appendonly", "yes", "--requirepass", STRANGE_PASSWORD]


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_redis_takes_the_password_every_connection_shares(mode: str, tmp_path: Path):
    started = _redis_start(mode, tmp_path, **dict.fromkeys(_redis_password_settings(), "s3cret"), SESSION_REDIS_HOST="redis")

    assert started.returncode == 0, started.stderr
    assert started.stdout.splitlines()[-2:] == ["--requirepass", "s3cret"]


@pytest.mark.parametrize("odd_one", _redis_password_settings())
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_redis_refuses_to_start_on_two_passwords(mode: str, odd_one: str, tmp_path: Path):
    """One Redis has one password, so a second one would leave a connection refused at its first command."""
    passwords = dict.fromkeys(_redis_password_settings(), "one") | {odd_one: "another"}

    started = _redis_start(mode, tmp_path, **passwords)

    assert started.returncode != 0
    assert started.stdout == ""
    assert "backend/.env" in started.stderr


SESSION_URLS_ON_THE_STACK = [
    ("redis://:s3cret@redis:6379/2", "s3cret"),
    ("redis://default:s3cret@redis:6379/2", "s3cret"),
    ("redis://:s3cret@redis/2", "s3cret"),
    ("redis://:s3cret@redis?db=2", "s3cret"),
    ("redis://:s3cret@REDIS:6379/2", "s3cret"),
    ("redis://:a@b:c@redis:6379/2", "a@b:c"),
    ("redis://:s3cret@redis#fragment", "s3cret"),
    ("redis://:s3cret@redis:6379/2#fragment", "s3cret"),
]
"""Session URLs on the stack's Redis and the password the client reads from each: up to the last ``@`` and past the
first ``:``, the host matched as the client lowercases it, a database given as a path or a query, and a fragment
the client ignores."""


@pytest.mark.parametrize(("url", "password"), SESSION_URLS_ON_THE_STACK)
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_redis_takes_the_password_of_a_session_url_naming_it(
    mode: str, url: str, password: str, tmp_path: Path
):
    """A ``SESSION_REDIS_URL`` on the host ``redis`` is the stack's own Redis, so its password counts like the rest."""
    alone = _redis_start(mode, tmp_path / "alone", SESSION_REDIS_URL=url)
    shared = _redis_start(mode, tmp_path / "shared", SESSION_REDIS_URL=url, CACHE_REDIS_PASSWORD=password)
    other = _redis_start(mode, tmp_path / "other", SESSION_REDIS_URL=url, CACHE_REDIS_PASSWORD="another")

    assert alone.stdout.splitlines()[-2:] == ["--requirepass", password], alone.stderr
    assert shared.stdout.splitlines()[-2:] == ["--requirepass", password], shared.stderr
    assert other.returncode != 0 and other.stdout == ""


@pytest.mark.parametrize("backend", ["database", "memory"])
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_session_password_left_over_from_redis_sessions_counts_for_nothing(mode: str, backend: str, tmp_path: Path):
    """Sessions kept elsewhere connect to no Redis, so a stale password of theirs is neither required nor refused,
    nor is a stale URL's, however it is written."""
    stale = {"SESSION_BACKEND": backend, "SESSION_REDIS_PASSWORD": "stale"}

    alone = _redis_start(mode, tmp_path / "alone", **stale)
    beside = _redis_start(mode, tmp_path / "beside", **stale, CACHE_REDIS_PASSWORD="s3cret")
    url = _redis_start(mode, tmp_path / "url", SESSION_BACKEND=backend, SESSION_REDIS_URL="redis://:a%40b@redis:6379/2")

    assert alone.returncode == 0, alone.stderr
    assert alone.stdout.splitlines() == ["redis-server", "--appendonly", "yes"]
    assert beside.returncode == 0, beside.stderr
    assert beside.stdout.splitlines()[-2:] == ["--requirepass", "s3cret"]
    assert url.returncode == 0, url.stderr
    assert url.stdout.splitlines() == ["redis-server", "--appendonly", "yes"]


def _backend_default(feature: str, setting: str, enum: str) -> str:
    """The value a feature's settings give ``setting`` when it is unset, read through its enum."""
    settings = ast.parse((REPO_ROOT / "backend" / "src" / "infrastructure" / feature / "settings.py").read_text())
    (member,) = [
        node.value.value.attr
        for node in ast.walk(settings)
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == setting
        and isinstance(node.value, ast.Attribute)
        and isinstance(node.value.value, ast.Attribute)
    ]

    return _enum_values(enum)[member]


@pytest.mark.parametrize(("feature", "setting", "enum"), BACKENDS.values(), ids=lambda value: value)
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_the_stack_redis_reads_each_unset_backend_as_the_app_does(mode: str, feature: str, setting: str, enum: str):
    """The script's fallback is the app's own default, so an unset backend counts a password exactly when the app
    connects that feature to Redis."""
    shell, flag, script = _redis(mode)["entrypoint"]

    assert re.findall(rf"\$\{{{setting}:-(\w+)\}}", _as_compose_hands_it(script)) == [_backend_default(feature, setting, enum)]


@pytest.mark.parametrize(("password", "elsewhere", "backend"), BACKENDS_ELSEWHERE, ids=lambda value: value)
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_password_left_from_a_backend_elsewhere_counts_for_nothing(
    mode: str, password: str, elsewhere: str, backend: str, tmp_path: Path
):
    """A feature in memory, on Memcached, the database or RabbitMQ connects to no Redis, so with sessions kept elsewhere
    too, which would borrow the cache's, a stale password of its own is neither required nor refused."""
    stale = {elsewhere: backend, password: "stale", "SESSION_BACKEND": "database"}
    others = {name: "s3cret" for name in BACKENDS if name not in (password, "SESSION_REDIS_PASSWORD")}

    alone = _redis_start(mode, tmp_path / "alone", **stale)
    beside = _redis_start(mode, tmp_path / "beside", **stale, **others)

    assert alone.returncode == 0, alone.stderr
    assert alone.stdout.splitlines() == ["redis-server", "--appendonly", "yes"]
    assert beside.returncode == 0, beside.stderr
    assert beside.stdout.splitlines()[-2:] == ["--requirepass", "s3cret"]


def _handed_for(features: tuple[str, ...]) -> set[str]:
    """What the stack's Redis reads for a project with ``features``: each setting only of a feature it has, and the
    cache's password with the cache or with accounts, whose sessions borrow it."""
    owners = {
        "cache": {"CACHE_BACKEND"},
        "accounts": {
            "RATE_LIMITER_REDIS_PASSWORD",
            "RATE_LIMITER_BACKEND",
            *(s for s in REDIS_HANDED if s.startswith("SESSION_")),
        },
        "taskiq": {"TASKIQ_REDIS_PASSWORD", "TASKIQ_BROKER_TYPE"},
    }
    handed = set().union(*(owners[feature] for feature in features if feature in owners))
    if {"cache", "accounts"} & set(features):
        handed.add("CACHE_REDIS_PASSWORD")
    return handed


ABSENT_OWNERS = [
    ("TASKIQ_REDIS_PASSWORD", ("accounts", "cache"), "CACHE_REDIS_PASSWORD"),
    ("RATE_LIMITER_REDIS_PASSWORD", ("cache", "taskiq"), "TASKIQ_REDIS_PASSWORD"),
    ("CACHE_REDIS_PASSWORD", ("taskiq",), "TASKIQ_REDIS_PASSWORD"),
]
"""Each password, a selection without the feature that owns it, and a password one of those features does use."""


@pytest.mark.parametrize(("stale", "features", "real"), ABSENT_OWNERS, ids=lambda value: str(value))
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_password_of_a_feature_the_project_does_not_have_counts_for_nothing(
    mode: str, stale: str, features: tuple[str, ...], real: str, tmp_path: Path
):
    """No code connects with it, so it is neither required nor refused, and the stack's Redis is not handed it."""
    alone = _redis_start_for(list(features), mode, tmp_path / "alone", {stale: "stale"})
    beside = _redis_start_for(list(features), mode, tmp_path / "beside", {stale: "stale", real: "s3cret"})
    redis = _redis(mode, features=features)

    assert alone.returncode == 0, alone.stderr
    assert alone.stdout.splitlines() == ["redis-server", "--appendonly", "yes"]
    assert beside.returncode == 0, beside.stderr
    assert beside.stdout.splitlines()[-2:] == ["--requirepass", "s3cret"]
    assert set(_environment(redis) or {}) == _handed_for(features)
    assert stale not in yaml.safe_dump(redis)


SELECTIONS_ON_REDIS = [
    tuple(feature for feature, chosen in zip(REDIS_FEATURES, mask) if chosen)
    for mask in itertools.product((False, True), repeat=len(REDIS_FEATURES))
]
"""Every combination of the features that connect to the stack's Redis."""


@pytest.mark.parametrize("features", SELECTIONS_ON_REDIS, ids=lambda features: "+".join(features) or "none")
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_the_stack_redis_is_handed_exactly_what_the_project_s_features_read(mode: str, features: tuple[str, ...]):
    redis = _redis(mode, features=features)

    assert set(_environment(redis) or {}) == _handed_for(features)
    assert _read_from_env_file(redis) == _handed_for(features)


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_project_with_no_feature_on_redis_hands_its_redis_nothing(mode: str, tmp_path: Path):
    started = _redis_start_for([], mode, tmp_path, {})

    assert "environment" not in _redis(mode, features=())
    assert started.stdout.splitlines() == ["redis-server", "--appendonly", "yes"], started.stderr


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_sessions_borrow_the_cache_s_password_in_a_project_without_the_cache(mode: str, tmp_path: Path):
    """Without the cache feature the password is still the sessions' when they set none of their own, and nothing's
    once sessions are kept elsewhere."""
    on_redis = _redis_start_for(["accounts", "taskiq"], mode, tmp_path / "redis", {"CACHE_REDIS_PASSWORD": "x"})
    elsewhere = _redis_start_for(
        ["accounts", "taskiq"], mode, tmp_path / "database", {"CACHE_REDIS_PASSWORD": "x", "SESSION_BACKEND": "database"}
    )

    assert on_redis.stdout.splitlines()[-2:] == ["--requirepass", "x"], on_redis.stderr
    assert elsewhere.stdout.splitlines() == ["redis-server", "--appendonly", "yes"], elsewhere.stderr


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_sessions_on_redis_take_the_cache_s_password_when_they_set_none_whatever_the_cache_uses(mode: str, tmp_path: Path):
    """``SESSION_REDIS_PASSWORD`` falls back to ``CACHE_REDIS_PASSWORD``, so sessions on Redis connect with the cache's
    password even when the cache itself is on Memcached."""
    started = _redis_start(mode, tmp_path, CACHE_BACKEND="memcached", CACHE_REDIS_PASSWORD="x")

    assert started.returncode == 0, started.stderr
    assert started.stdout.splitlines()[-2:] == ["--requirepass", "x"]


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_sessions_on_redis_by_name_or_by_default_count_their_password(mode: str, tmp_path: Path):
    named = _redis_start(mode, tmp_path / "named", SESSION_BACKEND="redis", SESSION_REDIS_PASSWORD="x")
    unset = _redis_start(mode, tmp_path / "unset", SESSION_REDIS_PASSWORD="x")

    assert named.stdout.splitlines()[-2:] == ["--requirepass", "x"], named.stderr
    assert unset.stdout.splitlines()[-2:] == ["--requirepass", "x"], unset.stderr


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_session_url_naming_a_user_and_no_password_gives_none(mode: str, tmp_path: Path):
    """``user@`` is a username, as the client reads it, not a password."""
    started = _redis_start(mode, tmp_path, SESSION_REDIS_URL="redis://default@redis:6379/2", SESSION_REDIS_PASSWORD="x")

    assert started.returncode == 0, started.stderr
    assert started.stdout.splitlines() == ["redis-server", "--appendonly", "yes"]


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_session_url_on_the_stack_without_credentials_gives_no_password(mode: str, tmp_path: Path):
    """The URL wins over ``SESSION_REDIS_PASSWORD``, so a URL with no credentials leaves sessions without one."""
    started = _redis_start(mode, tmp_path, SESSION_REDIS_URL="redis://redis:6379/2", SESSION_REDIS_PASSWORD="x")

    assert started.returncode == 0, started.stderr
    assert started.stdout.splitlines() == ["redis-server", "--appendonly", "yes"]


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_session_host_naming_the_stack_in_capitals_is_the_stack(mode: str, tmp_path: Path):
    """The client lowercases the host, so ``REDIS`` is the stack's own Redis and the session password counts."""
    started = _redis_start(mode, tmp_path, SESSION_REDIS_HOST="REDIS", SESSION_REDIS_PASSWORD="x")

    assert started.returncode == 0, started.stderr
    assert started.stdout.splitlines()[-2:] == ["--requirepass", "x"]


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_percent_encoded_session_url_password_stops_the_stack_redis(mode: str, tmp_path: Path):
    """The client decodes ``%40`` to ``@`` and the script can't, so it says what to write instead of requiring
    a password the app never sends."""
    started = _redis_start(mode, tmp_path, SESSION_REDIS_URL="redis://:a%40b@redis:6379/2")

    assert started.returncode != 0 and started.stdout == ""
    assert "SESSION_REDIS_HOST=redis" in started.stderr and "SESSION_REDIS_PASSWORD" in started.stderr


@pytest.mark.parametrize("elsewhere", ELSEWHERE, ids=lambda setting: next(iter(setting.values())))
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_redis_leaves_alone_the_password_of_sessions_kept_elsewhere(
    mode: str, elsewhere: dict[str, str], tmp_path: Path
):
    others = {name: "s3cret" for name in _redis_password_settings() if name != SESSION_PASSWORD}

    alone = _redis_start(mode, tmp_path / "alone", **elsewhere, **{SESSION_PASSWORD: "another"})
    beside = _redis_start(mode, tmp_path / "beside", **elsewhere, **others, **{SESSION_PASSWORD: "another"})

    assert alone.returncode == 0, alone.stderr
    assert alone.stdout.splitlines() == ["redis-server", "--appendonly", "yes"]
    assert beside.returncode == 0, beside.stderr
    assert beside.stdout.splitlines()[-2:] == ["--requirepass", "s3cret"]


@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_redis_runs_without_a_password_when_none_is_set(mode: str, tmp_path: Path):
    """A project whose cache, limiter, sessions and broker are all elsewhere still runs the service and sets none."""
    started = _redis_start(mode, tmp_path, **dict.fromkeys(_redis_password_settings(), ""))

    assert started.returncode == 0, started.stderr
    assert started.stdout.splitlines() == ["redis-server", "--appendonly", "yes"]


@pytest.mark.parametrize(
    ("reply", "healthy"),
    [
        ("PONG", True),
        ("NOAUTH Authentication required.", True),
        ("LOADING Redis is loading the dataset in memory", False),
        ("Could not connect to Redis at 127.0.0.1:6379: Connection refused", False),
    ],
)
@pytest.mark.parametrize("mode", PRODUCTION_MODES)
def test_a_production_stack_redis_is_healthy_once_it_answers_with_or_without_a_password(
    mode: str, reply: str, healthy: bool, tmp_path: Path
):
    """A server that asks for the password is up and answering; whether the app gets in is the API's own readiness."""
    kind, probe = _redis(mode)["healthcheck"]["test"]

    checked = subprocess.run(
        ["sh", "-c", _as_compose_hands_it(probe)], env=_stand_ins(tmp_path, reply), capture_output=True, text=True, timeout=10
    )

    assert kind == "CMD-SHELL"
    assert "PASSWORD" not in probe
    assert (checked.returncode == 0) is healthy


def test_the_docker_page_says_where_the_stack_redis_password_comes_from_and_that_it_speaks_plaintext():
    """The ``prod`` and ``nginx`` stacks' Redis requires the password the app connects with and refuses two, the
    ``local`` one requires none; each speaks plaintext on the compose network, while a Redis elsewhere is one to
    reach over TLS."""
    entry = re.search(r"^### `redis`.*?(?=^#)", DOCKER_PAGE.read_text(), re.M | re.S)
    local = _redis("local")

    assert entry is not None
    assert all(f"`{name}`" in entry[0] for name in _redis_password_settings())
    assert all(f"`{mode}`" in entry[0] for mode in (*PRODUCTION_MODES, "local"))
    assert "env_file" not in local and "requirepass" not in yaml.safe_dump(local)
    assert "`backend/.env`" in entry[0]
    assert "`*_REDIS_SSL=false`" in entry[0] and "`*_REDIS_SSL=true`" in entry[0]
    assert "`SESSION_REDIS_URL`" in entry[0] and "`SESSION_REDIS_HOST`" in entry[0]
    assert any(
        "`SESSION_REDIS_URL` on the host `redis`" in part and "password" in part and "percent-encoded" in part
        for part in " ".join(entry[0].split()).split("; ")
    )
    assert "`SESSION_BACKEND=redis`" in entry[0]
    assert all(f"`{setting}`" in entry[0] for _, setting, _ in BACKENDS.values() if setting != "SESSION_BACKEND")
    assert any(
        "`SESSION_REDIS_PASSWORD`" in part and "cache's" in part for part in re.split(r"[;,] ", " ".join(entry[0].split()))
    )
    assert "doesn't have" in " ".join(entry[0].split())


def _docker_page_section(heading: str) -> str:
    return DOCKER_PAGE.read_text().split(f"{heading}\n", 1)[1].split("\n## ", 1)[0]


def test_the_docker_page_names_every_service_the_local_compose_runs_and_describes_each():
    """For a project with taskiq, the one whose stack has the most to describe, all in the sentence
    that lists them."""
    services = _compose("local")["services"]
    intro = " ".join(_docker_page_section("## What `fastro make deploy local` Writes").split()).split(". ", 1)[0]
    reference = _docker_page_section("## Service Reference")

    assert set(services) > set(TASKIQ_SERVICES)
    assert not re.search(r"\b(?:two|three|four|five|six|seven|eight|nine|ten)\b", intro, re.I)
    for name in services:
        assert f"`{name}`" in intro, name
        assert re.search(rf"^### `{name}`", reference, re.M), name


def test_the_docker_page_names_the_stage_the_local_app_containers_build_and_their_source_mount():
    services = _compose("local")["services"]
    intro = " ".join(_docker_page_section("## What `fastro make deploy local` Writes").split()).split(". ", 1)[0]
    stages = {services[name]["build"]["target"] for name in APP_CONTAINERS}

    assert len(stages) == 1
    assert f"built from the `{stages.pop()}` stage" in intro
    assert all("./backend/src:/app/src" in services[name]["volumes"] for name in APP_CONTAINERS)
    assert "source mounted" in intro


def test_the_docker_page_says_a_project_without_taskiq_runs_neither_background_service():
    services = _compose("local", features=("accounts",), services=())["services"]
    section = " ".join(_docker_page_section("## What `fastro make deploy local` Writes").split())
    saying = [sentence for sentence in re.split(r"(?<=[.:])\s", section) if "without taskiq" in sentence]

    assert not set(TASKIQ_SERVICES) & set(services)
    assert len(saying) == 1
    assert all(f"`{name}`" in saying[0] for name in TASKIQ_SERVICES)


def test_the_docker_page_runs_exactly_one_scheduler():
    """Each scheduler fires every schedule, as the compose file's own comment on it says."""
    entry = re.search(r"^### `scheduler`.*?(?=^#)", _docker_page_section("## Service Reference") + "\n#", re.M | re.S)

    assert "Run exactly one" in _render("local/docker-compose.yml.j2")
    assert entry is not None
    assert "exactly one" in entry[0]
    assert "--scale scheduler" not in DOCKER_PAGE.read_text()


@pytest.mark.parametrize("name", TASKIQ_SERVICES)
def test_the_docker_page_gives_each_background_service_the_command_the_compose_runs(name: str):
    command = " ".join(_compose("local")["services"][name]["command"].split())
    entry = re.search(rf"^### `{name}`.*?(?=^#)", _docker_page_section("## Service Reference") + "\n#", re.M | re.S)
    section = " ".join(_docker_page_section("## What `fastro make deploy local` Writes").split())

    assert entry is not None
    assert f"`{command}`" in " ".join(entry[0].split())
    assert f"`{command}`" in section


BACKGROUND_TASKS_PAGE = REPO_ROOT / "docs" / "user-guide" / "background-tasks" / "index.md"


def test_the_background_tasks_page_leaves_the_worker_service_to_fastro_make_deploy():
    """The generated stack already runs the worker and the scheduler, so a service to write by hand
    would run a second one."""
    page = BACKGROUND_TASKS_PAGE.read_text()
    running = page.split("## Running a Worker\n", 1)[1].split("\n## ", 1)[0]

    assert "`fastro make deploy`" in running
    assert not re.search(r"\b(?:add|write|define|create)\b[^.]*\bservice\b", running, re.I)
    assert all(f"`{name}`" in running for name in TASKIQ_SERVICES)
    assert not re.search(r"^```ya?ml\n(?:(?!^```).)*?^\s+(?:worker|scheduler):\s*$", page, re.M | re.S)


PRODUCTION_PAGE = REPO_ROOT / "docs" / "user-guide" / "production.md"

DOCKER_RUN_OPTIONS = {
    "-d": False,
    "--detach": False,
    "--rm": False,
    "-i": False,
    "-t": False,
    "-it": False,
    "--env-file": True,
    "-e": True,
    "--env": True,
    "--name": True,
    "--network": True,
    "--restart": True,
    "-p": True,
    "--publish": True,
    "-v": True,
    "--volume": True,
    "-w": True,
    "--workdir": True,
    "-u": True,
    "--user": True,
}
"""The ``docker run`` options a page may use, and whether each takes a value. ``--target`` is ``docker build``'s."""


def _shell_commands(text: str) -> list[list[str]]:
    """Each command in the page's bash blocks, continuation lines joined, split as the shell would."""
    lines: list[str] = []
    language: str | None = None
    for line in text.splitlines():
        if line.startswith("```"):
            language = line[3:].strip() if language is None else None
        elif language in {"bash", "sh"}:
            lines.append(line)
    joined = "\n".join(lines).replace("\\\n", " ")
    return [shlex.split(line) for line in joined.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def _docker_run(argv: list[str]) -> tuple[list[str], str, list[str]]:
    """The options, the image and the command of a ``docker run``."""
    position = 2
    while argv[position].startswith("-"):
        option = argv[position].split("=", 1)[0]
        assert option in DOCKER_RUN_OPTIONS, argv
        position += 2 if DOCKER_RUN_OPTIONS[option] and "=" not in argv[position] else 1
    command = argv[position + 1 :]
    if command[:2] == ["sh", "-c"]:
        command = shlex.split(command[2])
    return argv[2:position], argv[position], command


def test_the_docker_run_reader_splits_options_image_and_command():
    argv = shlex.split("docker run -d --env-file .env -e A=1 --rm image:1 sh -c 'taskiq worker m:b --workers 4'")

    assert _docker_run(argv) == (
        ["-d", "--env-file", ".env", "-e", "A=1", "--rm"],
        "image:1",
        ["taskiq", "worker", "m:b", "--workers", "4"],
    )
    with pytest.raises(AssertionError):
        _docker_run(shlex.split("docker run --target base image:1"))


def test_every_docker_run_on_the_production_page_runs_what_the_compose_runs():
    """Each one takes only ``docker run``'s options, runs an image the page builds, and a background
    service runs the command the prod compose gives it, from the stage the compose builds it from."""
    commands = _shell_commands(PRODUCTION_PAGE.read_text())
    built = {}
    for argv in commands:
        if argv[:2] == ["docker", "build"]:
            built[argv[argv.index("-t") + 1]] = argv[argv.index("--target") + 1]
    services = _compose("prod")["services"]
    runs = [_docker_run(argv) for argv in commands if argv[:2] == ["docker", "run"]]
    running = set()

    for _, image, command in runs:
        assert image in built, image
        if not command:
            continue
        (name,) = [name for name in TASKIQ_SERVICES if services[name]["command"].split()[:3] == command[:3]]
        assert services[name]["build"]["target"] == built[image], name
        options = {word.split("=", 1)[0] for word in services[name]["command"].split() if word.startswith("-")}
        assert {word.split("=", 1)[0] for word in command if word.startswith("-")} <= options, (name, command)
        running.add(name)

    assert running == set(TASKIQ_SERVICES)


def test_the_production_page_says_what_needs_the_scheduler():
    """Not only the tasks with a ``schedule`` label: the scheduler is what enqueues a delayed retry when it
    is due and the api_keys usage cleanup, so a page asking for it on labels alone loses both."""
    section = PRODUCTION_PAGE.read_text().split("## Running the Background Worker\n", 1)[1].split("\n## ", 1)[0]
    (cleanup,) = re.findall(
        r'^PRUNE_TASK_NAME = "([^"]+)"', (REPO_ROOT / "backend/src/modules/api_keys/tasks.py").read_text(), re.M
    )
    (delay,) = re.findall(r"^\s+(TASKIQ_RETRY_DELAY_\w+):", TASKIQ_SETTINGS.read_text(), re.M)
    prose = " ".join(section.split("```")[0::2])

    assert "`schedule`" in prose
    assert f"`{cleanup}`" in prose
    assert f"`{delay}`" in prose


@pytest.mark.parametrize("page", [DOCKER_PAGE, PRODUCTION_PAGE], ids=lambda page: page.name)
def test_the_docker_and_production_pages_say_why_every_command_reads_the_environment_file(page: Path):
    sentences = " ".join(page.read_text().split()).split(". ")
    saying = [sentence for sentence in sentences if f"`docker compose {ENV_FILE_FLAG} ...`" in sentence]

    assert saying
    assert any(all(f"`{name}`" in sentence for name in ("postgres", "redis", "rabbitmq")) for sentence in saying)


@pytest.mark.parametrize("page", [DOCKER_PAGE, PRODUCTION_PAGE], ids=lambda page: page.name)
def test_the_docker_and_production_pages_warn_that_a_shell_variable_wins_over_the_environment_file(page: Path):
    """Compose takes an exported variable over ``--env-file``, so a container would get a value the app doesn't."""
    sentences = " ".join(page.read_text().split()).split(". ")

    assert any(
        "export" in sentence and "shell" in sentence and "`--env-file`" in sentence and "`ENVIRONMENT`" in sentence
        for sentence in sentences
    )


@pytest.mark.parametrize(("service", "prefix"), [("postgres", "POSTGRES_"), ("rabbitmq", "TASKIQ_RABBITMQ_")])
def test_the_docker_page_says_which_credentials_the_production_stacks_require(service: str, prefix: str):
    entry = re.search(rf"^### `{service}`.*?(?=^#)", DOCKER_PAGE.read_text(), re.M | re.S)
    assert entry is not None
    sentence = next(part for part in " ".join(entry[0].split()).split(". ") if "refuse" in part)
    required = [name for name in REQUIRED_IN_PRODUCTION if name.startswith(prefix)]

    assert required
    assert all(f"`{name}`" in sentence for name in required)
    assert all(f"`{mode}`" in sentence for mode in PRODUCTION_MODES) and "`local`" not in sentence


@pytest.mark.parametrize("container", APP_CONTAINERS)
@pytest.mark.parametrize("mode", MODES)
def test_the_docker_page_s_compose_env_names_the_broker_host_the_file_sets_for_rabbitmq(mode: str, container: str):
    """The matching ``.env`` points the app at the Redis broker; on RabbitMQ the generated file points it itself."""
    section = _docker_page_section("### Matching `.env` for Compose")
    app = _compose(mode, services=(*TASKIQ_SERVICES, "rabbitmq"))["services"][container]["environment"]

    assert app[HOST_SETTINGS["rabbitmq"]] == "rabbitmq"
    assert f"`{HOST_SETTINGS['rabbitmq']}=rabbitmq`" in section and "`docker-compose.yml`" in section
    assert "`taskiq.broker=rabbitmq`" in section and "`taskiq.broker=redis`" in section
