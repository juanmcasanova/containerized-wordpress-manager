import os
import secrets
import shutil
import string
import subprocess
import sys
from time import sleep, time

import docker
import pymysql
import yaml

MARIADB_TAG: str = '12.3'
NGINX_TAG: str = '1.31'
PHP_TAG: str = '8.5-fpm-alpine'

class ContainerTimeoutException(Exception):
    """Exception raised when a container takes too long to become healthy."""

def start_nginx_container(docker_client: docker.DockerClient, _: bool = True) -> None:
    """Starts the Nginx container and copies the default configuration needed for it to the right place."""
    shutil.copy2(f'{os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}/resources/nginx-default.conf', '/opt/containerized-wp-manager/conf/000-default.conf')
    docker_client.images.pull(f'nginx:{NGINX_TAG}')
    docker_client.containers.run(
        image=f'nginx:{NGINX_TAG}',
        detach=True,
        name='cwpm-nginx',
        volumes=[
            '/opt/containerized-wp-manager/conf:/etc/nginx/conf.d:ro',
            '/opt/containerized-wp-manager/sites:/var/www/html:ro',
            '/opt/containerized-wp-manager/certbot/etc:/etc/ssl/certbot:ro',
        ],
        ports={'80/tcp': 80, '443/tcp': 443},
        restart_policy={"Name": 'always'},
        network='cwpm-proxy'
    )

def start_mariadb_container(docker_client: docker.DockerClient, first_config: bool = True) -> None:
    """Starts the MariaDB container."""
    docker_client.images.pull(f'mariadb:{MARIADB_TAG}')

    environment = {}
    root_password = ''
    cwpm_password = ''
    if first_config:
        allowed_chars = '|+-.,;:?=)(=%&$~·#@'
        alphabet = string.ascii_letters + string.digits + allowed_chars
        while True:
            root_password = ''.join(secrets.choice(alphabet) for _ in range(14))
            if (any(c.islower() for c in root_password)
                    and any(c.isupper() for c in root_password)
                    and any(c.isdigit() for c in root_password)
                    and any(c in '|+-.,;:?=)(=%&$~·#@' for c in root_password)):
                break
        while True:
            cwpm_password = ''.join(secrets.choice(alphabet) for _ in range(14))
            if (any(c.islower() for c in cwpm_password)
                    and any(c.isupper() for c in cwpm_password)
                    and any(c.isdigit() for c in cwpm_password)
                    and any(c in '|+-.,;:?=)(=%&$~·#@' for c in cwpm_password)):
                break

        environment = {
            'MARIADB_ROOT_PASSWORD': root_password,
            'MARIADB_USER': 'cwpm',
            'MARIADB_PASSWORD': cwpm_password
        }

    container = docker_client.containers.run(
        image=f'mariadb:{MARIADB_TAG}',
        detach=True,
        name='cwpm-mariadb',
        volumes=['/opt/containerized-wp-manager/mariadb:/var/lib/mysql:Z'],
        ports={'3306/tcp': 3306},
        restart_policy={"Name": 'always'},
        network='cwpm-services',
        environment=environment,
        healthcheck={
            # This is the configuration recommended by MariaDB:
            # https://mariadb.com/docs/server/server-management/automated-mariadb-deployment-and-administration/docker-and-mariadb/using-healthcheck-sh
            'test': ['CMD', 'healthcheck.sh', '--connect', '--innodb_initialized'],
            'start_period': 10000000000,
            'interval': 10000000000,
            'timeout': 5000000000,
            'retries': 3
        }
    )

    if first_config:
        health = ''
        start_time = time()
        while health != 'healthy':
            sleep(1)
            health = docker_client.containers.get(container.id or '').health
            # The timeout is mainly here to ensure we don't wait forever
            if time() - start_time >= 120:
                raise ContainerTimeoutException('Timeout reached while waiting for the MariaDB container!')

        # Grant all privileges to the CWPM user so we can create new users, new databases, etc
        with pymysql.connect(user='root', password=root_password, host='127.0.0.1', port=3306) as connection, connection.cursor() as cursor:
            cursor.execute('GRANT ALL PRIVILEGES ON *.* TO `cwpm`@`%` WITH GRANT OPTION')

        # Save the user password so it can actually be used
        with open('/opt/containerized-wp-manager/cwpm.yaml', 'w') as config:
            yaml.dump({'database': {'username': 'cwpm', 'password': cwpm_password, 'root_password': root_password}}, config)

def build_php_image() -> None:
    """Builds the shared PHP image that will be used in every site."""
    # TODO: docker-py is not compatible with BuildKit: https://github.com/docker/docker-py/issues/2230
    #       https://github.com/aio-libs/aiodocker seems to be
    subprocess.run(['docker', 'buildx', 'build', '-t', 'cwpm-php-fpm', f'{os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}/resources/php-image', '--no-cache', '--pull', '--build-arg', f'BASE_PHP={PHP_TAG}'], stdout=sys.stdout, stderr=sys.stderr, check=True)
