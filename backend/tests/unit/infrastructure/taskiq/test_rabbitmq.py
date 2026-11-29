"""The RabbitMQ broker: what it passes to its connection, and enqueueing from the API process over a real one."""

import asyncio
import inspect
import socket
from contextlib import asynccontextmanager, suppress

import pytest
from aio_pika import connect_robust
from fastapi import FastAPI
from taskiq import AsyncBroker, TaskiqEvents
from taskiq.decor import AsyncTaskiqDecoratedTask
from taskiq.exceptions import SendTaskError
from taskiq.state import TaskiqState
from taskiq_aio_pika import AioPikaBroker
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from src.infrastructure.app_factory import lifespan_factory
from src.infrastructure.config.enums import TaskiqBrokerType
from src.infrastructure.config.settings import settings
from src.infrastructure.taskiq import brokers, lifecycle
from src.infrastructure.taskiq.constants import BROKER_CONNECT_SECONDS, BROKER_RETRY_TASK_NAME
from src.infrastructure.taskiq.health import broker_is_reachable
from src.infrastructure.taskiq.lifecycle import start_broker
from src.wiring.app import LIFECYCLES
from tests.conftest import is_docker_running

RABBITMQ_IMAGE = "rabbitmq:4-alpine"
PUBLISHED_QUEUE = "taskiq"
RETRY_SECONDS = 0.2
CONNECTED_WITHIN_SECONDS = 30
READINESS_TURNS_WITHIN_SECONDS = 30
ATTEMPTS_WITHIN_SECONDS = 5
STARTS_WITHIN_SECONDS = 10


def _ready_container() -> DockerContainer:
    ready = LogMessageWaitStrategy("Server startup complete").with_startup_timeout(180)

    return DockerContainer(RABBITMQ_IMAGE).waiting_for(ready).with_exposed_ports(5672)


def _closed_port() -> int:
    """A port nothing listens on, so a connection to it is refused at once."""
    with socket.socket() as finder:
        finder.bind(("127.0.0.1", 0))

        return int(finder.getsockname()[1])


@asynccontextmanager
async def _silent_port():
    """A port that accepts a connection and never says anything, as a wedged broker does."""
    held = []

    async def hold(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        held.append(writer)
        with suppress(Exception):
            await reader.read()

    server = await asyncio.start_server(hold, "127.0.0.1", 0)
    try:
        yield int(server.sockets[0].getsockname()[1])
    finally:
        for writer in held:
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()

        server.close()
        await server.wait_closed()


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        with suppress(Exception):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
    finally:
        writer.close()


@asynccontextmanager
async def _held_port():
    """A port this test listens on from start to finish, so no other process can take it.

    It closes every connection it accepts until the ``forward_to`` it yields names where the broker came up, and
    from then on carries each connection there: the app keeps the one address it was given, and the broker's own
    port is whatever Docker maps.
    """
    broker: dict[str, tuple[str, int]] = {}
    pipes: set[asyncio.Task[None]] = set()

    def forward_to(host: str, port: int) -> None:
        broker["at"] = (host, port)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if "at" not in broker:
            writer.close()
            return
        try:
            upstream_reader, upstream_writer = await asyncio.open_connection(*broker["at"])
        except OSError:
            writer.close()
            return
        for task in (
            asyncio.create_task(_pipe(reader, upstream_writer)),
            asyncio.create_task(_pipe(upstream_reader, writer)),
        ):
            pipes.add(task)
            task.add_done_callback(pipes.discard)

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield int(server.sockets[0].getsockname()[1]), forward_to
    finally:
        server.close()
        running = list(pipes)
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        await asyncio.wait_for(server.wait_closed(), 5)


def _broker_pointed_at(monkeypatch, host: str, port: int) -> AsyncBroker:
    """The broker this project builds for RabbitMQ, as the wiring's lifecycle sees it."""
    monkeypatch.setattr(brokers.settings, "TASKIQ_BROKER_TYPE", TaskiqBrokerType.RABBITMQ.value)
    monkeypatch.setattr(brokers.settings, "TASKIQ_RABBITMQ_HOST", host)
    monkeypatch.setattr(brokers.settings, "TASKIQ_RABBITMQ_PORT", port)
    monkeypatch.setattr(lifecycle, "BROKER_RETRY_SECONDS", RETRY_SECONDS)

    broker = brokers.create_default_broker()
    monkeypatch.setattr(brokers, "default_broker", broker)

    return broker


def _task(broker: AsyncBroker, name: str) -> AsyncTaskiqDecoratedTask:
    @broker.task(task_name=name)
    async def enqueued() -> None:
        pass

    return enqueued


def _app_lifespan():
    return lifespan_factory(settings, create_tables_on_startup=False, lifecycles=LIFECYCLES)


def _counted_client_events(broker: AsyncBroker, until: int) -> tuple[dict[str, int], asyncio.Event]:
    """Stub client handlers, counting the startups and shutdowns the broker runs them for."""
    runs = {"startup": 0, "shutdown": 0}
    counted = asyncio.Event()

    async def record_startup(state: TaskiqState) -> None:
        runs["startup"] += 1

    async def record_shutdown(state: TaskiqState) -> None:
        runs["shutdown"] += 1
        if runs["shutdown"] >= until:
            counted.set()

    broker.add_event_handler(TaskiqEvents.CLIENT_STARTUP, record_startup)
    broker.add_event_handler(TaskiqEvents.CLIENT_SHUTDOWN, record_shutdown)

    return runs, counted


def _retries_running() -> list[asyncio.Task]:
    return [task for task in asyncio.all_tasks() if task.get_name() == BROKER_RETRY_TASK_NAME]


async def _drained_task_names(queue: str) -> set[str]:
    """The task names waiting in ``queue``, taking them off it."""
    names = set()
    connection = await connect_robust(brokers.settings.TASKIQ_BROKER_URL)
    async with connection:
        channel = await connection.channel()
        declared = await channel.get_queue(queue, ensure=True)
        while (message := await declared.get(no_ack=True, fail=False)) is not None:
            names.add(str(message.headers["task_name"]))

    return names


async def _readiness_turns(ready: bool) -> None:
    """Wait until the broker's readiness check answers ``ready``, within a bounded wait."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + READINESS_TURNS_WITHIN_SECONDS
    while True:
        try:
            await broker_is_reachable()
            answered = True
        except ConnectionError:
            answered = False

        if answered == ready:
            return

        assert loop.time() < deadline, f"readiness never answered {'ready' if ready else 'unavailable'}"
        await asyncio.sleep(0.05)


async def _kiq_once_connected(task: AsyncTaskiqDecoratedTask):
    """Enqueue as soon as the retry has connected, giving up after a bounded wait."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + CONNECTED_WITHIN_SECONDS
    while True:
        try:
            return await task.kiq()
        except SendTaskError:
            if loop.time() >= deadline:
                raise
            await asyncio.sleep(RETRY_SECONDS)


@pytest.fixture(scope="module", autouse=True)
def docker_required():
    if not is_docker_running():
        pytest.skip("Docker is required, but not running")


@pytest.fixture(scope="module")
def rabbitmq():
    """A RabbitMQ broker of this module's own, accepting connections."""
    with _ready_container() as container:
        yield container


@pytest.fixture
async def rabbitmq_broker(rabbitmq, monkeypatch):
    broker = _broker_pointed_at(monkeypatch, rabbitmq.get_container_host_ip(), int(rabbitmq.get_exposed_port(5672)))

    yield broker

    await broker.shutdown()


def test_the_broker_passes_the_connect_timeout_and_nothing_else_to_the_connection(monkeypatch):
    """A keyword ``AioPikaBroker`` doesn't declare is forwarded to the AMQP connection instead.

    Nested under a ``connection_kwargs`` key of its own, the timeout reaches
    ``connect_robust`` as an argument it ignores, and the attempt stays unbounded.
    """
    monkeypatch.setattr(brokers.settings, "TASKIQ_BROKER_TYPE", TaskiqBrokerType.RABBITMQ.value)

    broker = brokers.create_default_broker()

    assert isinstance(broker, AioPikaBroker)
    assert broker._conn_kwargs == {"timeout": BROKER_CONNECT_SECONDS}
    assert "timeout" in inspect.signature(connect_robust).parameters


async def test_a_broker_nothing_connected_is_unavailable(monkeypatch):
    """No lifespan has opened the broker in this process, which is what the check reports on."""
    monkeypatch.setattr(brokers.settings, "TASKIQ_BROKER_TYPE", TaskiqBrokerType.RABBITMQ.value)

    with pytest.raises(ConnectionError):
        await broker_is_reachable()


async def test_an_enqueue_while_the_app_runs_reaches_the_broker(rabbitmq_broker: AsyncBroker):
    """The message waits in the queue a worker of this project reads."""
    task = _task(rabbitmq_broker, "tests.enqueued_while_running")
    lifespan = _app_lifespan()

    async with lifespan(FastAPI()):
        kicked = await task.kiq()

    assert kicked.task_id
    assert "tests.enqueued_while_running" in await _drained_task_names(PUBLISHED_QUEUE)


async def test_the_broker_is_closed_when_the_app_stops(rabbitmq_broker: AsyncBroker):
    task = _task(rabbitmq_broker, "tests.enqueued_after_shutdown")
    lifespan = _app_lifespan()

    async with lifespan(FastAPI()):
        assert await task.kiq()

    with pytest.raises(SendTaskError):
        await task.kiq()


async def test_readiness_reports_the_connection_the_running_app_holds(rabbitmq_broker: AsyncBroker):
    """Ready while the app runs, unavailable once it has stopped."""
    lifespan = _app_lifespan()

    async with lifespan(FastAPI()):
        await broker_is_reachable()

    with pytest.raises(ConnectionError):
        await broker_is_reachable()


@pytest.mark.filterwarnings("ignore::ResourceWarning")
async def test_readiness_follows_a_connection_the_server_dropped(rabbitmq, rabbitmq_broker: AsyncBroker):
    """A connection RabbitMQ closed reads as unavailable until aio-pika has reconnected."""
    lifespan = _app_lifespan()

    async with lifespan(FastAPI()):
        await broker_is_reachable()

        dropped = rabbitmq.exec(["rabbitmqctl", "close_all_connections", "readiness test"])
        assert dropped.exit_code == 0, dropped.output

        await _readiness_turns(ready=False)
        await _readiness_turns(ready=True)


async def test_a_worker_process_leaves_the_broker_to_the_taskiq_cli(rabbitmq_broker: AsyncBroker):
    """The worker's own startup opens the connection; the app's would open a second one."""
    task = _task(rabbitmq_broker, "tests.enqueued_from_a_worker")
    rabbitmq_broker.is_worker_process = True

    await start_broker()

    with pytest.raises(SendTaskError):
        await task.kiq()


class TestABrokerThatAcceptsAndSaysNothing:
    """A wedged broker takes the connection and never finishes the handshake."""

    async def test_an_attempt_gives_up_at_the_bound(self, monkeypatch):
        """Nothing else ends it: the socket stays open and the server answers nothing."""
        async with _silent_port() as port:
            _broker_pointed_at(monkeypatch, "127.0.0.1", port)
            loop = asyncio.get_running_loop()
            started = loop.time()

            error = await lifecycle._connection_error()

            assert isinstance(error, TimeoutError)
            assert loop.time() - started < BROKER_CONNECT_SECONDS + ATTEMPTS_WITHIN_SECONDS

    async def test_the_app_starts_and_the_retry_takes_over(self, monkeypatch):
        """Startup used to wait on this one for as long as the broker stayed silent."""
        async with _silent_port() as port:
            _broker_pointed_at(monkeypatch, "127.0.0.1", port)
            lifespan = _app_lifespan()
            loop = asyncio.get_running_loop()
            started = loop.time()

            async with lifespan(FastAPI()):
                assert loop.time() - started < STARTS_WITHIN_SECONDS
                assert len(_retries_running()) == 1
                with pytest.raises(ConnectionError):
                    await broker_is_reachable()


class TestABrokerThatIsDownAtStartup:
    """The broker is an informational dependency: the API serves without it."""

    async def test_the_app_starts_and_only_the_enqueue_fails(self, monkeypatch):
        broker = _broker_pointed_at(monkeypatch, "127.0.0.1", _closed_port())
        task = _task(broker, "tests.enqueued_while_down")
        lifespan = _app_lifespan()

        async with lifespan(FastAPI()):
            with pytest.raises(SendTaskError):
                await task.kiq()

    async def test_the_retry_connects_once_the_broker_comes_up(self, monkeypatch):
        async with _held_port() as (port, forward_to):
            broker = _broker_pointed_at(monkeypatch, "127.0.0.1", port)
            task = _task(broker, "tests.enqueued_after_a_retry")
            lifespan = _app_lifespan()

            async with lifespan(FastAPI()):
                with _ready_container() as rabbitmq:
                    forward_to(rabbitmq.get_container_host_ip(), int(rabbitmq.get_exposed_port(5672)))
                    kicked = await _kiq_once_connected(task)

        assert kicked.task_id

    async def test_a_failed_attempt_closes_what_its_startup_opened(self, monkeypatch):
        """Both failed attempts ran the base startup work, and each one was closed again."""
        broker = _broker_pointed_at(monkeypatch, "127.0.0.1", _closed_port())
        runs, two_attempts = _counted_client_events(broker, until=2)
        lifespan = _app_lifespan()

        async with lifespan(FastAPI()):
            await asyncio.wait_for(two_attempts.wait(), ATTEMPTS_WITHIN_SECONDS)

            assert runs["startup"] == runs["shutdown"] == 2

    async def test_readiness_reports_it_unavailable_while_the_retry_runs(self, monkeypatch):
        _broker_pointed_at(monkeypatch, "127.0.0.1", _closed_port())
        lifespan = _app_lifespan()

        async with lifespan(FastAPI()):
            with pytest.raises(ConnectionError):
                await broker_is_reachable()

    async def test_the_retry_stops_with_the_app(self, monkeypatch):
        _broker_pointed_at(monkeypatch, "127.0.0.1", _closed_port())
        lifespan = _app_lifespan()

        async with lifespan(FastAPI()):
            assert len(_retries_running()) == 1

        assert _retries_running() == []
