import os

import click
import docker
from rich.console import Console
from rich.progress import Progress

from containerized_wp_manager.check import check_environment
from containerized_wp_manager.util.service_containers import (
    build_php_image,
    start_mariadb_container,
    start_nginx_container,
)


class InstallEnvironment:
    def install_environment(self) -> None:
        """Configures everything missing to ensure the environment is right."""
        docker_client = docker.from_env()
        console = Console()

        checks = check_environment()

        # Always try to create the directory (if it already exists, nothing is lost)
        # TODO: See how we can make sure we have enough permissions
        try:
            os.makedirs('/opt/containerized-wp-manager', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/sites', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/conf', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/certbot', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/certbot/etc', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/certbot/var', exist_ok=True)
            os.makedirs('/opt/containerized-wp-manager/certbot/log', exist_ok=True)
        except PermissionError:
            console.print('The executing user has no permissions to create the folder /opt/containerized-wp-manager, create it by hand and assign it to the right user.', style='red')
            click.get_current_context().exit(1)

        with Progress() as progress:
            if not checks['networks']['success']:
                networks_task = progress.add_task("Creating necessary networks...", total=100)
                # TODO: We could have one but not the other, we should check
                docker_client.networks.list()
                docker_client.networks.create('cwpm-services')
                progress.update(networks_task, advance=50)
                docker_client.networks.create('cwpm-proxy')
                progress.update(networks_task, advance=100)

            if not checks['containers']['success']:
                containers_task = progress.add_task("Creating necessary containers...", total=100)
                start_nginx_container(docker_client)
                progress.update(containers_task, advance=50)
                start_mariadb_container(docker_client)
                progress.update(containers_task, advance=100)

            # The image build *always* has to be the last task, as it is not compatible with the progress indicator
            progress.stop()
            if not checks['images']['success']:
                build_php_image()
