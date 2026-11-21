from collections.abc import Callable
from enum import Enum
from typing import ClassVar

import docker
from docker.client import DockerClient
from rich import box
from rich.console import Console
from rich.live import Live
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from containerized_wp_manager.add import start_container
from containerized_wp_manager.install import (
    MARIADB_TAG,
    NGINX_TAG,
    build_php_image,
    start_mariadb_container,
    start_nginx_container,
)
from containerized_wp_manager.list import instance_list


class UpdateStatus(Enum):
    NOT_STARTED = 1
    IN_PROGRESS = 2
    FINISHED = 3
    SKIPPED = 4

class MaintenanceUpdate:
    DISPLAY_NAMES: ClassVar[dict[str, str]] = {
        'nginx': 'nginx container',
        'mariadb': 'MariaDB container',
        'php-image': 'PHP-FPM image'
    }

    docker_client: DockerClient = docker.from_env()

    def __init__(self):
        self.progress_table = None

        # Per-container status
        self.tasks = {
            'nginx': UpdateStatus.NOT_STARTED,
            'mariadb': UpdateStatus.NOT_STARTED,
            'php-image': UpdateStatus.NOT_STARTED,
        }
        # Ignore aliases or external sites as those cannot be autoupdated (aliases don't really have a container, external sites are unknown)
        # TODO: The filter should probably be done in the instance_list method
        self.instances = [instance for instance in instance_list() if not instance['alias'] and not instance['external']]
        for instance in self.instances:
            self.tasks[f'site-{instance['id']}'] = UpdateStatus.NOT_STARTED

    def generate_progress_table(self) -> Table:
        """
        Generates the updated progress table based on the current status of all tasks.

        Return
        ------
        Table
            Rich table to render.
        """
        table = Table(box=box.MINIMAL)
        table.add_column('Task')
        table.add_column('Progress', justify='center')

        for task in self.tasks:
            status = None
            match self.tasks[task]:
                case UpdateStatus.NOT_STARTED:
                    status = Text('Not started...', style="yellow")
                case UpdateStatus.FINISHED:
                    status = Text('Finished!', style="green")
                case UpdateStatus.SKIPPED:
                    status = Text('Skipped!', style="green")
                case UpdateStatus.IN_PROGRESS:
                    status = Spinner('dots', text='Updating...')
            table.add_row(self.DISPLAY_NAMES.get(task, task), status)

        return table

    def update_service_container(self, live: Live, service_id: str, image: str, callback: Callable[[docker.DockerClient], None]) -> None:
        """
        Updates a service container if necessary and returns a flag indicating wether the update was performed or not.

        Parameters
        ----------
        live: Live
            Rich live display to based on the task status.
        service_id: str
            ID of the service to update.
        image: str
            Image tag to check for updates (passing it here allows us to ensure we can change the used tag and it will be updated).
        callback: Callable
            Method to call after removing the old container to update.
        """
        self.tasks[service_id] = UpdateStatus.IN_PROGRESS
        live.update(self.generate_progress_table())
        container = self.docker_client.containers.list(filters={'name': f'cwpm-{service_id}'}, all=True)[0]
        image_data = self.docker_client.images.get_registry_data(image)

        if container.image is None or image_data.id != container.image.id:
            # Remove the container
            container.stop()
            container.remove()

            # And recreate it (pulling the new image)
            callback(self.docker_client)

            self.tasks[service_id] = UpdateStatus.FINISHED

        self.tasks[service_id] = UpdateStatus.SKIPPED
        live.update(self.generate_progress_table())

    def update_site_container(self, id: str, callback: Callable[[docker.DockerClient], None]) -> None:
        """
        Updates a service container if necessary and returns a flag indicating wether the update was performed or not.

        Parameters
        ----------
        id: str
            ID of the instance to update.
        callback: Callable
            Method to call after removing the old container to update.
        """
        container = self.docker_client.containers.list(filters={'name': f'cwpm-{id}'}, all=True)[0]

        # Remove the container
        container.stop()
        container.remove()

        # And recreate it (using the new image)
        callback(id, self.docker_client)

    def update(self) -> None:
        """Updates the managed Docker containers."""
        with Live(self.generate_progress_table(), refresh_per_second=7) as live:
            # Update MariaDB and Nginx
            self.update_service_container(live, 'nginx', f'nginx:{NGINX_TAG}', start_nginx_container)
            self.update_service_container(live, 'mariadb', f'mariadb:{MARIADB_TAG}', start_mariadb_container)
            # TODO: Should we execute mariadb-upgrade after updating the image?

            self.tasks['php-image'] = UpdateStatus.IN_PROGRESS
            live.update(self.generate_progress_table())
            live.stop()
            # There seems to be no way of knowing which base image was used, so we always have to build
            build_php_image()
            live.start()
            self.tasks['php-image'] = UpdateStatus.FINISHED
            live.update(self.generate_progress_table())

            # Again, we cannot know if the image needed to be rebuilt, so we have to always update the containers
            for instance in self.instances:
                self.tasks[f'site-{instance['id']}'] = UpdateStatus.IN_PROGRESS
                live.update(self.generate_progress_table())
                self.update_site_container(instance['id'], start_container)
                self.tasks[f'site-{instance['id']}'] = UpdateStatus.FINISHED
                live.update(self.generate_progress_table())

        console = Console()
        console.print('Everything was updated successfully!', style='green')
