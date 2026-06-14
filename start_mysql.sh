#!/usr/bin/env bash
# Start Oracle MySQL on macOS (must run as the _mysql system user via launchd).
set -euo pipefail

PLIST="/Library/LaunchDaemons/com.oracle.oss.mysql.mysqld.plist"
SERVICE="system/com.oracle.oss.mysql.mysqld"
MYSQL_BIN="/usr/local/mysql/bin"

if [ "$(id -u)" -ne 0 ]; then
  osascript -e "do shell script \"$0\" with administrator privileges"
  exit $?
fi

launchctl bootstrap system "$PLIST" 2>/dev/null || launchctl load -w "$PLIST" 2>/dev/null || true
launchctl kickstart -k "$SERVICE"
sleep 4

if "$MYSQL_BIN/mysqladmin" ping -u root -p"${MYSQL_PASSWORD:-SplitMate2024!}" --silent 2>/dev/null; then
  echo "MySQL is running on port 3306."
else
  echo "MySQL service started. If login fails, run: bash fix_mysql.sh"
fi
