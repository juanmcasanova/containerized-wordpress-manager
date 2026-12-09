import os
import shutil

import click
from docker import DockerClient
import pymysql
from rich.console import Console
from rich.prompt import Prompt
from slugify import slugify

from containerized_wp_manager.list import get_instance_data
import yaml


class RemoveInstance:
    def __init__(self, docker_client: DockerClient):
        self.docker_client = docker_client

    def remove(self, domain: str):
        confirmation = Prompt.ask(f'Are you sure you want to remove {domain}?', choices=['y', 'n'])
        if 'y' != confirmation:
            click.get_current_context().exit(1)

        # Get the full instance informatino
        instance = get_instance_data(slugify(domain, separator='_'))

        # Remove the Nginx configuration for the domain and any of its alias
        os.remove(f'/opt/containerized-wp-manager/conf/{instance['id']}-http.conf')
        for alias in instance['config']['aliases']:
            os.remove(f'/opt/containerized-wp-manager/conf/{slugify(alias, separator='_')}-http.conf')
        if not instance['config']['http-only']:
            os.remove(f'/opt/containerized-wp-manager/conf/{instance['id']}-https.conf')
            for alias in instance['config']['aliases']:
                os.remove(f'/opt/containerized-wp-manager/conf/{slugify(alias, separator='_')}-https.conf')

        # Send a signal to Nginx to gracefully reload configuration
        self.docker_client.containers.get('cwpm-nginx').exec_run('nginx -s reload')

        # Remove the PHP container (it already cannot receive requests)
        self.docker_client.containers.get(f'cwpm-{instance['id']}').remove(force=True)

        self.remove_mariadb(instance['id'])


        if not instance['config']['http-only']:
            self.docker_client.containers.run(
                image='certbot/certbot',
                name='cwpm-certbot',
                volumes=[
                    f'/opt/containerized-wp-manager/certbot/etc/{instance['id']}:/etc/letsencrypt:rw',
                    f'/opt/containerized-wp-manager/certbot/var/{instance['id']}:/var/lib/letsencrypt:rw',
                    f'/opt/containerized-wp-manager/certbot/log/{instance['id']}:/var/log/letsencrypt:rw',
                ],
                command=f'delete --cert-name {instance['config']['domain']}',
                detach=False,
                remove=True
            )
            for alias in instance['config']['aliases']:
                self.docker_client.containers.run(
                    image='certbot/certbot',
                    name='cwpm-certbot',
                    volumes=[
                        f'/opt/containerized-wp-manager/certbot/etc/{slugify(alias, separator='_')}:/etc/letsencrypt:rw',
                        f'/opt/containerized-wp-manager/certbot/var/{slugify(alias, separator='_')}:/var/lib/letsencrypt:rw',
                        f'/opt/containerized-wp-manager/certbot/log/{slugify(alias, separator='_')}:/var/log/letsencrypt:rw',
                    ],
                    command=f'delete --cert-name {alias}',
                    detach=False,
                    remove=True
                )

        shutil.rmtree(f'/opt/containerized-wp-manager/sites/{instance['id']}')

        console = Console()
        console.print('Site removed successfully!', style='green')
    def remove_mariadb(self, site_id: str) -> None:
        """Removes the MariaDB database and user for a site.

        Parameters
        -------
        site_id: str
            ID of the site to remove.
        """
        # TODO: We should centralize configuration loading
        with open('/opt/containerized-wp-manager/cwpm.yaml', 'r') as config:
            cpwm_config = yaml.load(config, Loader=yaml.Loader)

        with pymysql.connect(user=cpwm_config['database']['username'], password=cpwm_config['database']['password'], host='127.0.0.1', port=3306) as connection, connection.cursor() as cursor:
            cursor.execute(f'DROP USER `cwpm_{site_id}`@`%`')
            cursor.execute(f'DROP DATABASE cwpm_{site_id}')
