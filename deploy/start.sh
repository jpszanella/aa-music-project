#!/bin/sh
# Start the app in the container. Accounts and sheets live in /data, which must be a volume.
set -eu

if [ -z "${AA_DRUMS_INVITE:-}" ]; then
    echo "Falta a variável AA_DRUMS_INVITE: o código de convite que novas contas vão digitar." >&2
    exit 1
fi
mkdir -p /data
if ! mountpoint -q /data; then
    echo "AVISO: /data não é um volume. Contas e partituras somem na próxima atualização." >&2
fi

# Volumes are mounted as root; the app itself runs as an ordinary user.
chown -R app:app /data
exec setpriv --reuid=app --regid=app --init-groups env HOME=/home/app \
    aa-drums serve --host 0.0.0.0 --port "$PORT" --jobs-dir /data \
    --require-login --behind-proxy --max-jobs 1
