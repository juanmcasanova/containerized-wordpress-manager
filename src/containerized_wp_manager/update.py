from collections.abc import Callable

import docker
from rich.console import Console
from rich.progress import Progress

from containerized_wp_manager.add import start_container
from containerized_wp_manager.install import (
    MARIADB_TAG,
    NGINX_TAG,
    build_php_image,
    start_mariadb_container,
    start_nginx_container,
)
from containerized_wp_manager.list import instance_list


class MaintenanceUpdate:
    docker_client = docker.from_env()

    def update_service_container(self, container_name: str, image: str, callback: Callable[[docker.DockerClient], None]) -> bool:
        """
        Updates a service container if necessary and returns a flag indicating wether the update was performed or not.

        Parameters
        ----------
        container_name: str
            Name of the running container currently in use.
        image: str
            Image tag to check for updates (passing it here allows us to ensure we can change the used tag and it will be updated).
        callback: Callable
            Method to call after removing the old container to update.

        Return
        ------
        bool
            True if the container was recreated with a new image, False if the container was already using the latest
            available image.
        """
        container = self.docker_client.containers.list(filters={'name': container_name}, all=True)[0]
        image_data = self.docker_client.images.get_registry_data(image)

        if container.image is None or image_data.id != container.image.id:
            # Remove the container
            container.stop()
            container.remove()

            # And recreate it (pulling the new image)
            callback(self.docker_client)
            return True

        return False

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

    def update(self, domain: str|None) -> None:
        """Updates the managed Docker containers."""
        with Progress() as progress:
            # Update MariaDB and Nginx Only when there is no specific domain passed
            if domain is None:
                nginx_task = progress.add_task('Updating Nginx container...', total=100)
                self.update_service_container('cwpm-nginx', f'nginx:{NGINX_TAG}', start_nginx_container)
                progress.update(nginx_task, advance=100)

                mariadb_task = progress.add_task('Updating MariaDB container...', total=100)
                self.update_service_container('cwpm-mariadb', f'mariadb:{MARIADB_TAG}', start_mariadb_container)
                # TODO: Should we execute mariadb-upgrade after updating the image?
                progress.update(mariadb_task, advance=100)

        console = Console()
        console.print('Starting the PHP image build...')
        # There seems to be no way of knowing which base image was used, so we always have to build
        build_php_image()

        # Again, we cannot know if the image needed to be rebuilt, so we have to always update the containers
        if domain is None:
            # Recreate all sites with the new image
            instances = instance_list()
            with Progress() as progress:
                sites_task = progress.add_task('Updating sites...', total=sum(1 for x in instances if not x['alias'] and not x['external']))
                for instance in instances:
                    # Ignore aliases or external sites as those cannot be autoupdated (aliases don't really have a container, external sites are unknown)
                    if instance['alias'] or instance['external']:
                        continue

                    self.update_site_container(instance['id'], start_container)
                    progress.update(sites_task, advance=1)
        else:
            with Progress() as progress:
                sites_task = progress.add_task('Updating site...', total=100)

                self.update_site_container(domain, start_container)
                progress.update(sites_task, advance=100)

        console.print('Everything was updated successfully!', style='green')
