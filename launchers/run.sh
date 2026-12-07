#!/usr/bin/env bash
# Start the Control Board GUI. Next to a development checkout (../jobmarketintel) it uses that project's data folder
# (../jobmarketintel/.jmi_dev); otherwise it uses the installed system's data folder.
. "$(dirname "$0")/common.sh"
[ -x "$ROOT/.venv/bin/jmi-control" ] || { echo "First start: running setup."; JMI_NO_PAUSE=1 bash "$ROOT/launchers/setup.sh"; }
ARGS=()
PROJECT="$(cd "$ROOT/.." && pwd)/jobmarketintel"
if [ -z "${JMI_HOME:-}" ] && [ -f "$PROJECT/backend/manage.py" ]; then
  export JMI_HOME="$PROJECT/.jmi_dev"
  [ -f "$JMI_HOME/config/config.toml" ] || ARGS+=(--project "$PROJECT")
  echo "Using development project $PROJECT (data: $JMI_HOME)"
fi
step "Starting the Control Board (this window can stay in the background)"
"$ROOT/.venv/bin/jmi-control" "${ARGS[@]}" "$@"
