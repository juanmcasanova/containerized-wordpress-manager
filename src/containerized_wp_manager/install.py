import os
from enum import Enum
from typing import ClassVar

import click
from docker.client import DockerClient
from rich import box
from rich.console import Console
from rich.live import Live
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from containerized_wp_manager.check import check_environment
from containerized_wp_manager.util.service_containers import (
    build_php_image,
    start_mariadb_container,
    start_nginx_container,
)


class UpdateStatus(Enum):
    NOT_STARTED = 1
    IN_PROGRESS = 2
    FINISHED = 3
    SKIPPED = 4
    FAILED = 5

class InstallEnvironment:
    DISPLAY_NAMES: ClassVar[dict[str, str]] = {
        'directories': 'Create directories',
        'networks': 'Create Docker networks',
        'containers': 'Create Docker containers',
        'images': 'Build Docker images'
    }

    def __init__(self, docker_client: DockerClient):
        self.docker_client = docker_client
        self.checks = check_environment()

        self.tasks = {
            'directories': UpdateStatus.NOT_STARTED,
            'networks': UpdateStatus.NOT_STARTED,
            'containers': UpdateStatus.NOT_STARTED,
            'images': UpdateStatus.NOT_STARTED,
        }
        self.live = Live(self.generate_progress_table(), refresh_per_second=7)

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
                    status = Spinner('dots', text='In progress...')
                case UpdateStatus.FAILED:
                    status = Text('Failed!', style="red")
            table.add_row(self.DISPLAY_NAMES.get(task, task), status)

        return table

    def update_task_status(self, task: str, status: UpdateStatus) -> None:
        self.tasks[task] = status
        self.live.update(self.generate_progress_table())

    def install_environment(self) -> None:
        """Configures everything missing to ensure the environment is right."""
        self.live.start()

        # Always try to create the directory (if it already exists, nothing is lost)
        # TODO: See how we can make sure we have enough permissions
        self.update_task_status('directories', UpdateStatus.IN_PROGRESS)
        try:
            os.makedirs('/opt/containerized-wp-manager', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/tmp/cwpm', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/sites', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/conf', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/certbot', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/certbot/etc', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/certbot/var', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/certbot/log', exist_ok=True)
        except PermissionError:
            self.update_task_status('directories', UpdateStatus.FAILED)
            self.live.stop()
            console = Console()
            console.print('The executing user has no permissions to create the folder /opt/containerized-wp-manager, create it by hand and assign it to the right user.', style='red')
            click.get_current_context().exit(1)
        self.update_task_status('directories', UpdateStatus.FINISHED)

        if not self.checks['networks']['success']:
            self.update_task_status('networks', UpdateStatus.IN_PROGRESS)
            # TODO: We could have one but not the other, we should check
            self.docker_client.networks.create('cwpm-services')
            self.docker_client.networks.create('cwpm-proxy')
            self.update_task_status('networks', UpdateStatus.FINISHED)
        else:
            self.update_task_status('networks', UpdateStatus.SKIPPED)

        if not self.checks['containers']['success']:
            self.update_task_status('containers', UpdateStatus.IN_PROGRESS)
            start_nginx_container(self.docker_client)
            start_mariadb_container(self.docker_client)
            self.update_task_status('containers', UpdateStatus.FINISHED)
        else:
            self.update_task_status('containers', UpdateStatus.SKIPPED)

        # The image build *always* has to be the last task, as it is not compatible with the progress indicator
        if not self.checks['images']['success']:
            self.update_task_status('images', UpdateStatus.IN_PROGRESS)
            self.live.stop()
            build_php_image()
            self.live.start()
            self.update_task_status('images', UpdateStatus.FINISHED)
        else:
            self.update_task_status('images', UpdateStatus.SKIPPED)

        self.live.stop()
