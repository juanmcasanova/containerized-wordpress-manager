ARG BASE_PHP

FROM php:${BASE_PHP}

ADD --chmod=0755 https://github.com/mlocati/docker-php-extension-installer/releases/latest/download/install-php-extensions /usr/local/bin/

RUN apk update \
    && apk upgrade --no-cache \
    # https://make.wordpress.org/hosting/handbook/server-environment/#php-extensions
    && install-php-extensions apcu curl dom exif fileinfo gd igbinary imagick intl json hash mbstring mysqli opcache openssl timezonedb xml zip \
    # PHP configuration
    && mv "$PHP_INI_DIR/php.ini-production" "$PHP_INI_DIR/php.ini"\
    # Cleanup
    && apk cache purge \
    && rm /usr/local/bin/install-php-extensions

# Copy custom PHP configurations
COPY php.ini $PHP_INI_DIR/conf.d/custom-php.ini
