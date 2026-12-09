"""Send a validated message to the recorded run."""

from typing import TYPE_CHECKING

from tbhbdev.agent import transport
from tbhbdev.agent.decisions import remote_host
from tbhbdev.agent.decisions.remote import remote_shell
from tbhbdev.agent.driver.decisions.steering import check_send
from tbhbdev.agent.model import Invalid
from tbhbdev.support.terminal import terminal_text

if TYPE_CHECKING:
    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Settings


def send(settings: Settings, run: Run, text: str) -> int:
    name = run.name
    check_send(name, run.request.harness, text)
    script = remote_shell.owned(name) + (
        f"exec {remote_host.program(run.host)} agent send-host {name}\n"
    )
    error = transport.shell(
        settings, run.host, script, transport.Stdin(run.owner, text.encode())
    ).strip()
    if error:
        message = f"{name}: {terminal_text(error)}"
        raise Invalid(message)
    return 0
