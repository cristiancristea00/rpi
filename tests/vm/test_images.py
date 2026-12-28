# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import re

import pytest

from tests.vm.conftest import Installation


_STATE: Final[str] = '/var/lib/rpi/images'
_REGISTRY: Final[str] = 'registry'


class _Project:
    """A Compose project with one container, whose image comes from a registry in the machine."""

    def __init__(self, installation: Installation, name: str) -> None:
        self._installation = installation
        self._name = name
        self._image = f'127.0.0.1:5000/{name}:latest'
        installation.root_shell(f"""
            mkdir -p /srv/compose/{name}
            printf '%s\\n' 'services:' '  app:' '    image: {self._image}' '    init: true' \\
                '    restart: unless-stopped' '    stop_grace_period: 1s' > /srv/compose/{name}/compose.yaml
        """)

    def publish(self, version: str, *instructions: str) -> None:
        """Put a version of the image into the registry, without changing what the machine knows about it."""
        changes = ' '.join(f"--change '{instruction}'" for instruction in instructions)
        self._installation.root_shell(f"""
            set -e
            container=$(docker create busybox echo {version})
            old=$(docker image inspect --format '{{{{.Id}}}}' {self._image} 2> /dev/null || true)
            docker commit {changes} "$container" {self._image}
            docker rm "$container"
            docker push --quiet {self._image}
            docker rmi {self._image}
            [ -z "$old" ] || docker tag "$old" {self._image}
        """)

    def start(self) -> None:
        """Start the project as the user does."""
        self._installation.root_shell(f'docker compose --project-directory /srv/compose/{self._name} up --detach')

    def remove(self) -> None:
        """Delete the project, so that the other tests do not have to wait for it."""
        directory = f'/srv/compose/{self._name}'
        self._installation.root_shell(f'docker compose --project-directory {directory} down; rm -r {directory}')

    def running_image(self) -> str:
        """Return the ID of the image that the container uses."""
        return self._installation.root_shell(
            f"docker ps --filter name=^{self._name}-app-1$ --format '{{{{.ID}}}}' | "
            "xargs docker inspect --format '{{.Image}}'"
        ).strip()


_WORKS: Final[str] = 'CMD ["sleep", "1000"]'


@pytest.fixture(scope='module', name='registry')
def fixture_registry(configured: Installation) -> Installation:
    configured.root_shell(
        f'docker run --detach --restart always --name {_REGISTRY} --publish 127.0.0.1:5000:5000 registry:2; '
        'docker pull --quiet busybox; sleep 2'
    )

    return configured


def test_a_new_image_waits_for_three_nights(registry: Installation) -> None:
    project = _Project(registry, 'patient')
    project.publish('one', _WORKS)
    project.start()
    first = project.running_image()
    project.publish('two', _WORKS)
    registry.root_shell('compose-update')

    assert project.running_image() == first
    assert registry.shell(f'cat {_STATE}').split()[2:] == ['1', '1', '-']

    # A night on which the registry does not answer changes nothing.
    registry.root_shell(f'docker stop {_REGISTRY}; ! compose-update; docker start {_REGISTRY}; sleep 2')

    assert registry.shell(f'cat {_STATE}').split()[2:] == ['1', '1', '-']

    # Neither does one that ends in a power cut, after the download and before the decision.
    registry.root_shell(f"""
        echo "127.0.0.1:5000/patient:latest {first}" > {_STATE}-before
        docker pull --quiet 127.0.0.1:5000/patient:latest
        compose-update
    """)

    assert project.running_image() == first
    assert registry.shell(f'cat {_STATE}').split()[2:] == ['2', '2', '-']

    # Another version since the last night has to wait from the start.
    project.publish('three', _WORKS)
    registry.root_shell('compose-update')

    assert project.running_image() == first
    assert registry.shell(f'cat {_STATE}').split()[2:] == ['1', '3', '-']

    registry.root_shell(f"sed -i 's/ 1 3 -$/ 2 4 -/' {_STATE}; compose-update")

    assert project.running_image() != first
    project.remove()


@pytest.mark.parametrize(
    'instructions',
    [
        pytest.param(['CMD ["missing"]'], id='cannot-start'),
        pytest.param(['CMD ["sh", "-c", "sleep 2; exit 1"]'], id='crashes'),
        pytest.param([_WORKS, 'HEALTHCHECK --interval=1s --retries=1 CMD false'], id='unhealthy'),
    ],
)
def test_a_broken_image_is_rolled_back(
    registry: Installation, request: pytest.FixtureRequest, instructions: list[str]
) -> None:
    project = _Project(registry, request.node.callspec.id)
    project.publish('one', _WORKS)
    project.start()
    working = project.running_image()
    project.publish('two', *instructions)

    output = registry.root_shell('! compose-update --now 2>&1')

    assert f'{request.node.callspec.id} runs with its old images again' in output
    assert project.running_image() == working
    # The fifth field is the version that did not work, which is not tried again.
    assert re.search(
        rf'/{request.node.callspec.id}:latest .* sha256:\w+$', registry.shell(f'cat {_STATE}'), re.MULTILINE
    )
    project.remove()
