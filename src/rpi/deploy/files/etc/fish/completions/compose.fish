complete --command compose --no-files
complete --command compose --condition 'test (count (commandline -opc)) -eq 1' \
    --arguments '(path basename (path dirname /srv/compose/*/compose.yaml))'
complete --command compose --condition 'test (count (commandline -opc)) -eq 2' \
    --arguments 'config down exec logs ps pull restart start stop up'
