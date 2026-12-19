#!/bin/bash
# Dedicated container, network_mode: none. No production DB settings or writable backup mount.
set -euo pipefail
umask 077
report() {
    printf '%s · %s\n' "$(date -u +'%F %R UTC')" "$1" >/report/last.tmp
    chmod 644 /report/last.tmp
    mv /report/last.tmp /report/last
}
restore() (
    set -euo pipefail
    dir=$(mktemp -d /tmp/restore.XXXXXXXX)
    pid=''
    trap 'if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" || true; fi; rm -rf -- "$dir"' EXIT
    chown mysql:mysql "$dir"
    mariadb-install-db --no-defaults --user=mysql --datadir="$dir/data" --skip-test-db >/dev/null
    mariadbd --no-defaults --user=mysql --datadir="$dir/data" --skip-networking --skip-log-bin \
        --socket="$dir/mysql.sock" --pid-file="$dir/pid" --innodb-buffer-pool-size=128M &
    pid=$!
    sql=(mariadb --no-defaults --protocol=socket --socket="$dir/mysql.sock" --user=root --batch --skip-column-names)
    for _ in {1..60}; do
        if "${sql[@]}" -e 'SELECT 1' >/dev/null 2>&1; then break; fi
        sleep 1
    done
    "${sql[@]}" -e 'CREATE DATABASE restore_check CHARACTER SET utf8mb4'
    gzip -dc -- "$1" | "${sql[@]}" --binary-mode restore_check >/dev/null 2>&1
    "${sql[@]}" restore_check -e 'SELECT COUNT(*) FROM auth_user; SELECT COUNT(*) FROM orgs_organization; SELECT COUNT(*) FROM jobs_job;' >/dev/null
    [[ $("${sql[@]}" restore_check -e 'SELECT COUNT(*) FROM django_migrations') -gt 0 ]]
)
while true; do
    month=$(date -u +%Y%m)
    if [[ $(cat /report/month 2>/dev/null || true) != "$month" ]]; then
        shopt -s nullglob
        copies=(/backups/ikabot_hub_????????_????.sql.gz)
        if (( ${#copies[@]} )); then
            latest=${copies[-1]}
            available=$(df -Pk /tmp | awk 'NR==2 {print $4}')
            size=$(stat -c %s "$latest")
            if (( available * 1024 < size * 8 + 5368709120 )); then
                report "Espaço insuficiente para o ensaio isolado"
            else
                report "Restaurando cópia local em banco temporário"
                set +e
                restore "$latest"
                result=$?
                set -e
                if (( result == 0 )); then
                    report "Restauração validada · $(basename "$latest")"
                    echo "$month" >/report/month
                else
                    report "Falha ao restaurar a cópia local"
                    sleep 82800
                fi
            fi
        else
            report "Nenhuma cópia disponível"
        fi
    fi
    sleep 3600
done
