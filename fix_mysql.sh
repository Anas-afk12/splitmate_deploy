#!/usr/bin/env bash
# Reset MySQL root password and start the Oracle MySQL service on macOS.
set -euo pipefail

MYSQL_ROOT="${MYSQL_ROOT:-SplitMate2024!}"
MYSQL_BIN="/usr/local/mysql/bin"
PLIST="/Library/LaunchDaemons/com.oracle.oss.mysql.mysqld.plist"
SERVICE="system/com.oracle.oss.mysql.mysqld"

echo "==> Stopping any running MySQL instances …"
launchctl bootout "$SERVICE" 2>/dev/null || true
pkill -9 mysqld 2>/dev/null || true
sleep 2

echo "==> Starting MySQL in recovery mode …"
mkdir -p /usr/local/mysql/tmp
chown _mysql:_mysql /usr/local/mysql/tmp
export TMPDIR=/usr/local/mysql/tmp

"$MYSQL_BIN/mysqld" \
  --user=_mysql \
  --datadir=/usr/local/mysql/data \
  --basedir=/usr/local/mysql \
  --tmpdir=/usr/local/mysql/tmp \
  --skip-grant-tables \
  --skip-networking \
  --pid-file=/usr/local/mysql/data/recovery.pid \
  --socket=/tmp/mysql-recovery.sock \
  --log-error=/usr/local/mysql/data/recovery.err &

sleep 8

for i in $(seq 1 15); do
  if [ -S /tmp/mysql-recovery.sock ]; then
    break
  fi
  sleep 1
done

if [ ! -S /tmp/mysql-recovery.sock ]; then
  echo "ERROR: Recovery MySQL did not start. Check /usr/local/mysql/data/recovery.err"
  exit 1
fi

echo "==> Resetting root password …"
"$MYSQL_BIN/mysql" --socket=/tmp/mysql-recovery.sock -u root <<SQL
FLUSH PRIVILEGES;
ALTER USER 'root'@'localhost' IDENTIFIED BY '${MYSQL_ROOT}';
FLUSH PRIVILEGES;
SQL

echo "==> Stopping recovery instance …"
if [ -f /usr/local/mysql/data/recovery.pid ]; then
  kill "$(cat /usr/local/mysql/data/recovery.pid)" 2>/dev/null || true
fi
pkill -f mysql-recovery.sock 2>/dev/null || true
sleep 3

echo "==> Starting MySQL service (as _mysql user) …"
launchctl bootstrap system "$PLIST" 2>/dev/null || launchctl load -w "$PLIST" 2>/dev/null || true
launchctl kickstart -k "$SERVICE"
sleep 5

echo "==> Testing connection …"
"$MYSQL_BIN/mysql" -u root -p"${MYSQL_ROOT}" -e "SELECT VERSION() AS mysql_version;"
echo "==> MySQL is ready."
